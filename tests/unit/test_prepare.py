"""`bili2nb prepare`: login-free "prepare the upload folder, drag the files in by hand" mode."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
from typer.testing import CliRunner

from bili2nb import batch, cli, prepare
from bili2nb.bilibili.downloader import VideoInfo
from bili2nb.errors import Bili2nbError
from bili2nb.media import merge as merge_mod

runner = CliRunner()
BV = "BV1GJ411x7h7"
URL = f"https://www.bilibili.com/video/{BV}"
KB = 1024


def _infos(n):
    return [VideoInfo(BV, str(1000 + i), i, f"系列 (P{i})", "u", 60.0, f"{URL}?p={i}", n, f"第{i}集", "系列")
            for i in range(1, n + 1)]


class Fake:
    """Offline stand-ins for the downloader and the per-part converter (real manifest shape)."""

    def __init__(self, tmp, n=3, audio=10 * KB, pdf=4 * KB, with_pdf=True):
        self.tmp, self.n, self.audio, self.pdf, self.with_pdf = tmp, n, audio, pdf, with_pdf
        self.infos = _infos(n)
        self.calls = []

    def plan(self, ref, selection=None):
        want = selection if selection is not None else (None if ref.part is None else [ref.part])
        return [i for i in self.infos if want is None or i.part in want]

    def convert(self, url, *, output_root, frames_mode, part, audio_only, log, info=None):
        self.calls.append(info.part)
        d = Path(output_root) / info.video_id / f"P{info.part:02d}_x"
        d.mkdir(parents=True, exist_ok=True)
        (d / "audio.m4a").write_bytes(b"A" * self.audio + bytes([info.part]))
        res = {"status": "ok", "video_title": info.title, "part_title": info.part_title, "part": info.part,
               "duration_sec": info.duration, "output_dir": str(d), "audio_path": str(d / "audio.m4a"),
               "cid": info.cid, "warnings": [], "audio": {"file": "audio.m4a", "bytes": self.audio},
               "visual": {"status": "skipped"}}
        if self.with_pdf and not audio_only:
            (d / "keyframes.pdf").write_bytes(b"P" * self.pdf + bytes([info.part]))
            res["pdf_path"] = str(d / "keyframes.pdf")
            res["visual"] = {"status": "ok", "pages": 3, "pdf_bytes": self.pdf}
        return res

    def run(self, **kw):
        kw.setdefault("part", None)
        return prepare.prepare_upload(
            URL, output_root=self.tmp / "out", frames_mode="auto", log=lambda m: None,
            plan_fn=self.plan, convert_fn=self.convert, sleep=lambda s: None, backoff_base=1.0, **kw)


@pytest.fixture
def fake(tmp_path):
    return Fake(tmp_path)


@pytest.fixture
def fake_merge(monkeypatch):
    """Merging without ffmpeg: concatenate bytes; offsets are 60 s apart."""
    def merge_audio(files, out, *, max_bytes):
        out = Path(out)
        data = b"".join(Path(f).read_bytes() for f in files)
        assert len(data) <= max_bytes
        out.write_bytes(data)
        return merge_mod.AudioMerge(out, "copy", 60.0 * len(files), len(data), [60.0 * i for i in range(len(files))])

    def merge_pdfs(pdfs, labels, out, *, title, note_lines, max_bytes):
        out = Path(out)
        data = b"".join(Path(f).read_bytes() for f in pdfs)
        out.write_bytes(data)
        return merge_mod.PdfMerge(out, 3 * len(pdfs), len(data))

    monkeypatch.setattr(merge_mod, "merge_audio", merge_audio)
    monkeypatch.setattr(merge_mod, "merge_pdfs", merge_pdfs)


def names(res):
    """The ROOT files of the upload folder (every part's own file; merging never changes them)."""
    return [f["name"] for f in res["files"]]


def mnames(res):
    """The files in merged/ (only files that were produced by merging)."""
    return [f["name"] for f in res["merged_files"]]


# ------------------------------------------------------------------------------------ planning
def test_fits_gives_one_audio_and_one_pdf_per_part(fake):
    res = fake.run()
    assert res["strategy"] == "per_part" and res["source_limit"] == 50 and res["merged_files"] == []
    assert res["merged_dir"] is None and not (Path(res["upload_dir"]) / "merged").exists()
    assert [(f["kind"], f["parts"]) for f in res["files"]] == [
        ("audio", [1]), ("pdf", [1]), ("audio", [2]), ("pdf", [2]), ("audio", [3]), ("pdf", [3])]


def test_exceeding_the_count_gives_aligned_groups_within_the_limit(tmp_path, fake_merge):
    f = Fake(tmp_path, n=6)
    res = f.run(source_limit=4)
    assert res["strategy"] == "merged" and len(res["merged_files"]) <= 4
    assert len(res["files"]) == 12  # the root keeps ALL per-part files
    audio = [x["parts"] for x in res["merged_files"] if x["kind"] == "audio"]
    pdf = [x["parts"] for x in res["merged_files"] if x["kind"] == "pdf"]
    assert audio == pdf == [[1, 2, 3], [4, 5, 6]]  # aligned, balanced
    assert "P001-P003" in res["merged_files"][0]["name"]


def test_source_limit_above_50_is_allowed(tmp_path):
    res = Fake(tmp_path, n=30).run(source_limit=300)
    assert res["strategy"] == "per_part" and len(res["files"]) == 60 and res["source_limit"] == 300


def test_source_limit_below_50_is_respected(tmp_path, fake_merge):
    res = Fake(tmp_path, n=10).run(source_limit=6)
    assert res["upload_total_count"] <= 6 and res["strategy"] == "merged"
    assert res["merged_count"] + res["remaining_file_count"] == res["upload_total_count"]


def test_max_file_size_forces_more_groups(tmp_path, fake_merge):
    f = Fake(tmp_path, n=6, audio=10 * KB)
    big = f.run(source_limit=2, max_file_bytes=200 * KB)
    small = Fake(tmp_path / "b", n=6, audio=10 * KB).run(source_limit=12, max_file_bytes=25 * KB, merge=True)
    assert len(big["merged_files"]) == 2
    assert len([x for x in small["merged_files"] if x["kind"] == "audio"]) >= 3
    assert all(x["bytes"] <= 25 * KB for x in small["merged_files"])


def test_merge_sources_makes_as_few_files_as_possible(tmp_path, fake_merge):
    res = Fake(tmp_path, n=4).run(merge=True)
    assert res["strategy"] == "merged" and len(mnames(res)) == 2 and len(res["files"]) == 8


def test_infeasible_fails_before_any_upload_folder_and_mentions_the_options(tmp_path):
    f = Fake(tmp_path, n=4)
    with pytest.raises(Bili2nbError) as e:
        f.run(source_limit=1)
    assert e.value.code == "UPLOAD_PLAN_INFEASIBLE"
    assert "--part" in e.value.message and "--source-limit" in e.value.message
    assert not list((tmp_path / "out").glob("*-upload"))


def test_a_single_file_over_the_max_size_is_infeasible(tmp_path):
    with pytest.raises(Bili2nbError) as e:
        Fake(tmp_path, n=1).run(max_file_bytes=KB)
    assert e.value.code == "UPLOAD_PLAN_INFEASIBLE"
    assert not list((tmp_path / "out").glob("*-upload"))


@pytest.mark.parametrize("v", [0, -3, "x", "0", "1.5"])
def test_source_limit_must_be_a_positive_integer(v):
    with pytest.raises(Bili2nbError) as e:
        prepare.validate_source_limit(v)
    assert e.value.code == "INVALID_URL"


@pytest.mark.parametrize("v", ["0", "-1", "201", "abc", "nan"])
def test_max_file_mb_rejects_bad_values(v):
    with pytest.raises(Bili2nbError):
        prepare.parse_max_file_mb(v)


def test_max_file_mb_default_and_values():
    from bili2nb import planner
    assert prepare.parse_max_file_mb(None) == planner.GROUP_MAX_BYTES
    assert prepare.parse_max_file_mb("200") == 200 * 1024 * 1024
    assert prepare.parse_max_file_mb("0.5") == 512 * KB


# -------------------------------------------------------------------------------------- folder
def test_upload_folder_is_flat_sibling_with_ordered_unique_names(fake):
    res = fake.run()
    up = Path(res["upload_dir"])
    assert up == (fake.tmp / "out" / f"{BV}-upload").absolute()
    assert sorted(p.name for p in up.iterdir() if not p.name.startswith(".")) == sorted(names(res))
    assert names(res) == sorted(names(res)) and len(set(names(res))) == 6
    assert names(res)[0] == "P001 第1集.m4a" and names(res)[1] == "P001 第1集.pdf"
    assert res["output_dir"] == str(fake.tmp / "out" / BV)


def test_names_are_windows_safe_and_short(tmp_path):
    f = Fake(tmp_path, n=1)
    f.infos[0] = VideoInfo(BV, "1", 1, 'a: b/c*?"<>|' + "长" * 200, "u", 60.0, URL, 1, 'x:y*"z' + "长" * 200, "系列")
    res = f.run()
    for n in names(res):
        assert not set('<>:"/\\|?*') & set(n) and len(n) <= 80 and not n.endswith((" ", "."))


def test_files_are_real_not_symlinks_and_deleting_one_keeps_the_cache(fake):
    res = fake.run()
    up = Path(res["upload_dir"])
    assert all(not p.is_symlink() and p.is_file() for p in up.iterdir())
    cache = fake.tmp / "out" / BV / "P01_x"
    (up / names(res)[0]).unlink()
    assert (cache / "audio.m4a").is_file() and (cache / "keyframes.pdf").is_file()


def test_rerun_with_other_options_removes_only_our_stale_files(tmp_path, fake_merge):
    f = Fake(tmp_path, n=4)
    first = f.run()
    up = Path(first["upload_dir"])
    (up / "我的笔记.txt").write_text("mine", encoding="utf-8")
    assert first["merged_files"] == []
    second = f.run(source_limit=2)
    left = {p.name for p in up.iterdir()}
    assert "我的笔记.txt" in left and "merged" in left
    assert names(second) == names(first)  # the root is the same every time
    assert len(second["merged_files"]) == 2
    third = f.run(source_limit=4)  # other options: the old merged files are gone, not mixed with the new ones
    assert sorted(p.name for p in (up / "merged").iterdir()) == sorted(mnames(third))
    assert not set(mnames(second)) & set(mnames(third)) or mnames(second) == mnames(third)
    f.run()  # nothing to merge any more: merged/ disappears
    assert not (up / "merged").exists()


def test_rerun_never_overwrites_a_foreign_file_with_the_same_name(fake):
    res = fake.run()
    up = Path(res["upload_dir"])
    first = names(res)[0]
    manifest = up / prepare.UPLOAD_MANIFEST
    manifest.unlink()  # we no longer know that file is ours
    (up / first).unlink()
    (up / first).write_text("foreign", encoding="utf-8")
    res2 = fake.run()
    assert (up / first).read_text(encoding="utf-8") == "foreign"
    assert len(res2["files"]) == 6 and first not in names(res2)


def test_merged_file_uses_real_extension_and_a_range_name(tmp_path, fake_merge):
    res = Fake(tmp_path, n=13).run(source_limit=2)
    assert mnames(res)[0].startswith("P001-P013 ") and mnames(res)[0].endswith(".m4a")
    assert mnames(res)[1].endswith(".pdf")
    assert all((Path(res["upload_dir"]) / "merged" / n).is_file() for n in mnames(res))
    assert all((Path(res["upload_dir"]) / n).is_file() for n in names(res)) and len(names(res)) == 26


def test_audio_only_has_no_pdfs_and_allows_limit_one(tmp_path):
    res = Fake(tmp_path, n=1).run(audio_only=True, source_limit=1)
    assert [f["kind"] for f in res["files"]] == ["audio"]


def test_upload_folder_does_not_confuse_clean_or_a_later_import(fake):
    from bili2nb import layout
    res = fake.run()
    batch_dir = fake.tmp / "out" / BV
    assert Path(res["upload_dir"]).parent == batch_dir.parent
    assert not (batch_dir / "upload").exists()
    info = fake.infos[0]
    assert layout.resolve_part_dir(fake.tmp / "out", info) == batch_dir / layout.part_dirname(1, "第1集", 3)
    assert (batch_dir / "manifest.json").is_file()
    assert sorted(p.name for p in batch_dir.iterdir()) == ["P01_x", "P02_x", "P03_x", "manifest.json"]


# -------------------------------------------------------------------------------------- output
@pytest.fixture
def cli_fake(tmp_path, monkeypatch):
    f = Fake(tmp_path)
    real = batch.convert_parts
    monkeypatch.setattr(batch, "convert_parts",
                        lambda url, **kw: real(url, **{**kw, "plan_fn": f.plan, "convert_fn": f.convert,
                                                       "sleep": lambda s: None, "backoff_base": 1.0}))
    monkeypatch.setenv("BILI2NB_HOME", str(tmp_path / "home"))
    monkeypatch.setattr("shutil.which", lambda n, *a, **k: "/usr/bin/" + n)
    return f


def test_last_lines_are_path_then_file_url_with_spaces_and_chinese(cli_fake, tmp_path):
    out = tmp_path / "输出 目录"
    r = runner.invoke(cli.app, ["prepare", URL, "--output", str(out)])
    assert r.exit_code == 0, r.output
    lines = r.stdout.rstrip("\n").splitlines()
    up = (out / f"{BV}-upload").absolute()
    assert lines[-2] == str(up) and lines[-1] == up.as_uri()
    assert "%20" in lines[-1] and "%E8%BE%93" in lines[-1]
    assert "\x1b" not in r.stdout
    assert "NotebookLM" in "\n".join(lines[:-2])  # the next-step line
    assert "第1集" in r.stdout and "上限 50" in r.stdout


def test_osc8_hyperlink_only_on_a_tty(cli_fake, tmp_path, monkeypatch):
    res = cli_fake.run(source_limit=50)
    text = prepare.render_summary(res, tty=True)
    assert "\x1b]8;;" + res["upload_dir_url"] in text
    assert "\x1b" not in prepare.render_summary(res, tty=False)


def test_json_shape_has_no_notebook_fields_and_no_escape_codes(cli_fake, tmp_path):
    r = runner.invoke(cli.app, ["prepare", URL, "--output", str(tmp_path / "o"), "--json"])
    assert r.exit_code == 0, r.output
    doc = json.loads(r.stdout)
    assert {"output_dir", "upload_dir", "upload_dir_url", "source_limit", "max_file_bytes", "strategy",
            "files"} <= set(doc)
    assert set(doc["files"][0]) >= {"name", "path", "bytes", "kind", "parts"}
    assert doc["upload_dir_url"] == Path(doc["upload_dir"]).as_uri()
    assert not [k for k in doc if "notebook" in k.lower()] and "\x1b" not in r.stdout


def test_cli_rejects_bad_limits(cli_fake, tmp_path):
    for opt in (["--source-limit", "0"], ["--max-file-mb", "201"], ["--max-file-mb", "0"]):
        r = runner.invoke(cli.app, ["prepare", URL, "--output", str(tmp_path / "o"), *opt])
        assert r.exit_code == 10, (opt, r.output)


def test_english_text_has_no_cjk_of_its_own(lang_en):
    res = {"video_title": "Video", "strategy": "per_part", "source_limit": 50, "max_file_bytes": 1,
           "upload_dir": "/x/BV-upload", "upload_dir_url": "file:///x/BV-upload", "warnings": [],
           "files": [{"name": "P001 t.m4a", "bytes": 5, "kind": "audio", "parts": [1], "path": "/x"}]}
    text = prepare.render_summary(res, tty=False)
    assert not any("一" <= c <= "鿿" for c in text)


# --------------------------------------------------------------------------------- no login
def test_works_with_login_and_notebook_modules_poisoned_and_leaves_the_jobs_db_alone(
        cli_fake, tmp_path, monkeypatch):
    for mod in ("notebooklm", "bili2nb.notebook"):
        monkeypatch.setitem(sys.modules, mod, None)  # `import` of either now raises ImportError
    monkeypatch.setenv("HOME", str(tmp_path / "nohome"))
    monkeypatch.setenv("USERPROFILE", str(tmp_path / "nohome"))

    def boom(*a, **k):
        pytest.fail("prepare touched login or the jobs DB")

    for name in ("_make_store", "_make_importer", "_ensure_setup", "_interactive_login", "_run_setup_wizard"):
        monkeypatch.setattr(cli, name, boom)
    r = runner.invoke(cli.app, ["prepare", URL, "--output", str(tmp_path / "o")])
    assert r.exit_code == 0, r.output
    home = tmp_path / "home"
    assert not list(home.rglob("*.db")) and not list(home.rglob("*.sqlite*"))
    assert not (tmp_path / "nohome").exists()


def test_prepare_module_never_imports_notebook_code():
    code = ("import sys, bili2nb.prepare, bili2nb.cli;"
            "bad=[m for m in sys.modules if m=='notebooklm' or m.startswith('notebooklm.') or m=='bili2nb.notebook'];"
            "print(bad)")
    out = subprocess.run([sys.executable, "-I", "-c", code], check=False, capture_output=True, text=True,
                         encoding="utf-8", errors="replace",
                         env={**os.environ, "PYTHONPATH": str(Path(prepare.__file__).parents[1])})
    assert out.stdout.strip() == "[]", out.stdout + out.stderr


def test_missing_ffmpeg_is_reported_first(monkeypatch):
    monkeypatch.setattr("shutil.which", lambda n, *a, **k: None)

    def boom(*a, **k):
        pytest.fail("ran before the ffmpeg/ffprobe check")

    monkeypatch.setattr(batch, "convert_parts", boom)
    monkeypatch.setattr(prepare, "prepare_upload", boom)
    r = runner.invoke(cli.app, ["prepare", URL])
    assert r.exit_code == 13 and "[TOOL_MISSING]" in r.output
    j = runner.invoke(cli.app, ["prepare", URL, "--json"])
    assert json.loads(j.stdout.strip().splitlines()[-1])["error_code"] == "TOOL_MISSING"
