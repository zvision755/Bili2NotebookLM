"""`convert` (and `import`) end with a flat, upload-ready folder `<output>/<BV>-upload/`; `clean` keeps it honest.

Offline: the downloader and the per-part converter are fakes that leave a REAL cache behind (per-part folders
with a complete manifest.json), because the cumulative view is built from that cache."""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest
from typer.testing import CliRunner

from bili2nb import batch, cli, layout, prepare
from bili2nb import uploadfolder as uf
from bili2nb.bilibili import downloader as dl
from bili2nb.bilibili.downloader import VideoInfo
from bili2nb.media import merge as merge_mod

runner = CliRunner()
BV = "BV1GJ411x7h7"
URL = f"https://www.bilibili.com/video/{BV}"
KB = 1024


class Fake:
    def __init__(self, tmp, n=6, titles=None, with_pdf=True):
        self.tmp, self.n, self.with_pdf = tmp, n, with_pdf
        self.titles = titles or {}
        self.infos = [VideoInfo(BV, str(1000 + i), i, f"系列 (P{i})", "u", 60.0, f"{URL}?p={i}", n,
                                self.titles.get(i, f"第{i}集"), "系列") for i in range(1, n + 1)]
        self.converted: list[int] = []

    @property
    def out(self) -> Path:
        return self.tmp / "out"

    @property
    def up(self) -> Path:
        return self.out / f"{BV}-upload"

    def plan(self, ref, selection=None):
        want = selection if selection is not None else (None if ref.part is None else [ref.part])
        return [i for i in self.infos if want is None or i.part in want]

    def convert(self, url, *, output_root, frames_mode, part, audio_only, log, info=None):
        self.converted.append(info.part)
        d = Path(output_root) / info.video_id / layout.part_dirname(info.part, info.part_title, info.part_count)
        d.mkdir(parents=True, exist_ok=True)
        (d / "audio.m4a").write_bytes(b"A" * 10 * KB + bytes([info.part]))
        visual = {"status": "skipped", "reason": "audio-only"}
        res = {"status": "ok", "video_title": info.series_title, "part_title": info.part_title, "part": info.part,
               "cid": info.cid, "video_id": info.video_id, "duration_sec": 60.0, "output_dir": str(d),
               "audio_path": str(d / "audio.m4a"), "warnings": [], "audio": {"file": "audio.m4a", "bytes": 10 * KB}}
        if self.with_pdf and not audio_only and frames_mode != "none":
            (d / "keyframes.pdf").write_bytes(b"P" * 4 * KB + bytes([info.part]))
            res["pdf_path"] = str(d / "keyframes.pdf")
            visual = {"status": "ok", "pages": 3, "pdf_bytes": 4 * KB}
        res["visual"] = visual
        (d / "manifest.json").write_text(json.dumps({
            "schema": 1, "complete": True, "video_id": info.video_id, "cid": info.cid, "part": info.part,
            "part_title": info.part_title, "video_title": info.title, "duration_sec": 60.0,
            "created_at": f"2026-11-15T10:00:{info.part % 60:02d}+00:00", "audio": res["audio"],
            "visual": visual, "options": {"frames_mode": frames_mode}}), encoding="utf-8")
        return res


@pytest.fixture
def fake(tmp_path, monkeypatch):
    f = Fake(tmp_path)
    monkeypatch.setattr(dl, "plan_parts", f.plan)
    monkeypatch.setattr(batch.pipeline, "convert", f.convert)
    monkeypatch.setenv("BILI2NB_HOME", str(tmp_path / "home"))
    monkeypatch.setattr("shutil.which", lambda n, *a, **k: "/usr/bin/" + n)
    return f


def convert(f, *args):
    r = runner.invoke(cli.app, ["convert", URL, "--output", str(f.out), *args])
    assert r.exit_code == 0, r.output
    return r


def listing(up: Path) -> list[str]:
    return sorted(p.name for p in up.iterdir() if not p.name.startswith("."))


# ------------------------------------------------------------------------------ naming / order
def test_convert_builds_one_audio_and_one_pdf_per_part_named_in_playback_order(fake):
    convert(fake)
    assert listing(fake.up) == sorted(
        [f"P00{i} 第{i}集.m4a" for i in range(1, 7)] + [f"P00{i} 第{i}集.pdf" for i in range(1, 7)])
    # the nested cache is untouched
    assert (fake.out / BV / "P01_第1集" / "audio.m4a").is_file()
    assert (fake.out / BV / "manifest.json").is_file()


def test_numbers_are_zero_padded_to_three_digits_so_p9_sorts_before_p10_and_p113(tmp_path, monkeypatch):
    f = Fake(tmp_path, n=120)
    monkeypatch.setattr(dl, "plan_parts", f.plan)
    monkeypatch.setattr(batch.pipeline, "convert", f.convert)
    monkeypatch.setenv("BILI2NB_HOME", str(tmp_path / "home"))
    monkeypatch.setattr("shutil.which", lambda n, *a, **k: "/usr/bin/" + n)
    convert(f, "--part", "9-10,113")
    names = listing(f.up)
    assert names == ["P009 第9集.m4a", "P009 第9集.pdf", "P010 第10集.m4a", "P010 第10集.pdf",
                     "P113 第113集.m4a", "P113 第113集.pdf"]
    assert names == sorted(names)


def test_single_part_video_works_too(tmp_path, monkeypatch):
    f = Fake(tmp_path, n=1)
    monkeypatch.setattr(dl, "plan_parts", f.plan)
    monkeypatch.setattr(batch.pipeline, "convert", f.convert)
    monkeypatch.setenv("BILI2NB_HOME", str(tmp_path / "home"))
    monkeypatch.setattr("shutil.which", lambda n, *a, **k: "/usr/bin/" + n)
    r = convert(f)
    assert listing(f.up) == ["P001 第1集.m4a", "P001 第1集.pdf"]
    assert r.stdout.rstrip("\n").splitlines()[-2] == str(f.up.absolute())


def test_windows_unsafe_characters_in_titles_never_reach_the_file_names(tmp_path, monkeypatch):
    f = Fake(tmp_path, n=2, titles={1: 'a/b\\c:d*e?f"g<h>i|j', 2: "结尾是点. "})
    monkeypatch.setattr(dl, "plan_parts", f.plan)
    monkeypatch.setattr(batch.pipeline, "convert", f.convert)
    monkeypatch.setenv("BILI2NB_HOME", str(tmp_path / "home"))
    monkeypatch.setattr("shutil.which", lambda n, *a, **k: "/usr/bin/" + n)
    convert(f)
    names = listing(f.up)
    assert len(names) == 4
    for n in names:
        assert not set('/\\:*?"<>|') & set(n) and not n.endswith((" ", ".")) and n.startswith("P00")
    assert "P001 a_b_c_d_e_f_g_h_i_j.m4a" in names


# ----------------------------------------------------------------------- hardlinks, copy fallback
def test_files_are_hardlinks_of_the_cache(fake):
    convert(fake)
    for i in (1, 6):
        cache = fake.out / BV / f"P0{i}_第{i}集"
        assert os.stat(fake.up / f"P00{i} 第{i}集.m4a").st_ino == os.stat(cache / "audio.m4a").st_ino
        assert os.stat(fake.up / f"P00{i} 第{i}集.pdf").st_ino == os.stat(cache / "keyframes.pdf").st_ino


def test_hardlink_failure_falls_back_to_copy(fake, monkeypatch):
    def nolink(*a, **k):
        raise OSError("cross-device link")

    monkeypatch.setattr(os, "link", nolink)
    convert(fake)
    f = fake.up / "P002 第2集.m4a"
    cache = fake.out / BV / "P02_第2集" / "audio.m4a"
    assert f.read_bytes() == cache.read_bytes() and os.stat(f).st_ino != os.stat(cache).st_ino
    assert len(listing(fake.up)) == 12


def test_deleting_either_side_never_damages_the_other(fake):
    convert(fake)
    (fake.up / "P001 第1集.m4a").unlink()
    assert (fake.out / BV / "P01_第1集" / "audio.m4a").read_bytes().startswith(b"A")
    (fake.out / BV / "P02_第2集" / "audio.m4a").unlink()
    assert (fake.up / "P002 第2集.m4a").read_bytes().startswith(b"A")


# ------------------------------------------------------------------------------------ cumulative
def test_two_partial_runs_leave_every_part_in_the_folder(fake):
    convert(fake, "--part", "1-3")
    assert len(listing(fake.up)) == 6
    r = convert(fake, "--part", "4-6")
    assert listing(fake.up) == sorted(
        [f"P00{i} 第{i}集.m4a" for i in range(1, 7)] + [f"P00{i} 第{i}集.pdf" for i in range(1, 7)])
    assert "12 file(s)" in r.stdout or "12 个文件" in r.stdout
    manifest = json.loads((fake.up / uf.UPLOAD_MANIFEST).read_text(encoding="utf-8"))
    assert len(manifest["files"]) == 12 and manifest["mode"] == "per_part"


def test_a_rerun_with_all_parts_cached_gives_the_same_folder(fake):
    convert(fake)
    before = listing(fake.up)
    convert(fake, "--part", "2")
    assert listing(fake.up) == before  # the rerun of one part does not drop the other five


def test_a_part_that_is_not_converted_ok_is_not_listed(fake):
    convert(fake, "--part", "1-3")
    (fake.out / BV / "P02_第2集" / "audio.m4a").unlink()  # cache damaged: no longer converted OK
    convert(fake, "--part", "5")
    assert listing(fake.up) == ["P001 第1集.m4a", "P001 第1集.pdf", "P003 第3集.m4a", "P003 第3集.pdf",
                                "P005 第5集.m4a", "P005 第5集.pdf"]


def test_audio_only_parts_have_no_pdf(tmp_path, monkeypatch):
    f = Fake(tmp_path, n=3)
    monkeypatch.setattr(dl, "plan_parts", f.plan)
    monkeypatch.setattr(batch.pipeline, "convert", f.convert)
    monkeypatch.setenv("BILI2NB_HOME", str(tmp_path / "home"))
    monkeypatch.setattr("shutil.which", lambda n, *a, **k: "/usr/bin/" + n)
    convert(f, "--audio-only")
    assert listing(f.up) == ["P001 第1集.m4a", "P002 第2集.m4a", "P003 第3集.m4a"]


def test_a_part_without_a_pdf_among_parts_with_one(fake):
    convert(fake, "--part", "1-2")
    convert(fake, "--part", "3", "--audio-only")
    names = listing(fake.up)
    assert "P003 第3集.m4a" in names and "P003 第3集.pdf" not in names and "P002 第2集.pdf" in names


# ------------------------------------------------------------------- prepare <-> convert ownership
@pytest.fixture
def fake_merge(monkeypatch):
    def merge_audio(files, out, *, max_bytes):
        out = Path(out)
        data = b"".join(Path(f).read_bytes() for f in files)
        out.write_bytes(data)
        return merge_mod.AudioMerge(out, "copy", 60.0 * len(files), len(data), [60.0 * i for i in range(len(files))])

    def merge_pdfs(pdfs, labels, out, *, title, note_lines, max_bytes):
        out = Path(out)
        data = b"".join(Path(f).read_bytes() for f in pdfs)
        out.write_bytes(data)
        return merge_mod.PdfMerge(out, 3 * len(pdfs), len(data))

    monkeypatch.setattr(merge_mod, "merge_audio", merge_audio)
    monkeypatch.setattr(merge_mod, "merge_pdfs", merge_pdfs)


def _prepare(f, **kw):
    return prepare.prepare_upload(URL, output_root=f.out, log=lambda m: None, plan_fn=f.plan,
                                  convert_fn=f.convert, sleep=lambda s: None, backoff_base=1.0, **kw)


def test_prepare_keeps_the_root_and_puts_only_merged_files_in_merged(fake, fake_merge):
    _prepare(fake, source_limit=4)
    assert len(listing(fake.up)) == 13 and "merged" in listing(fake.up)  # 12 per-part files + the folder
    assert not any(n.startswith("P001-") for n in listing(fake.up))
    merged = sorted(p.name for p in (fake.up / "merged").iterdir())
    assert len(merged) == 4 and all(n.startswith(("P001-P003", "P004-P006")) for n in merged)
    convert(fake)  # a plain convert never touches merged/
    assert sorted(p.name for p in (fake.up / "merged").iterdir()) == merged
    assert len(listing(fake.up)) == 13
    _prepare(fake, source_limit=4)  # re-merging gives the same set, not a doubled one
    assert sorted(p.name for p in (fake.up / "merged").iterdir()) == merged


def test_prepare_per_part_and_convert_agree_on_names(fake):
    _prepare(fake)
    a = listing(fake.up)
    convert(fake)
    assert listing(fake.up) == a and "merged" not in a


# ------------------------------------------------------------------------- never touch unknown files
def test_unknown_user_files_are_never_removed_or_overwritten(fake):
    fake.up.mkdir(parents=True)
    (fake.up / "我的笔记.txt").write_text("keep me", encoding="utf-8")
    (fake.up / "P001 第1集.m4a").write_bytes(b"USER FILE WITH OUR NAME")
    convert(fake, "--part", "1-2")
    assert (fake.up / "我的笔记.txt").read_text(encoding="utf-8") == "keep me"
    assert (fake.up / "P001 第1集.m4a").read_bytes() == b"USER FILE WITH OUR NAME"
    assert (fake.up / "P001 第1集 (2).m4a").read_bytes().startswith(b"A")
    convert(fake, "--part", "3")  # a rebuild removes only what the manifest lists
    assert (fake.up / "我的笔记.txt").exists() and (fake.up / "P001 第1集.m4a").read_bytes().startswith(b"USER")
    assert "P003 第3集.m4a" in listing(fake.up)


def test_a_symlink_or_directory_with_our_name_is_not_followed_or_deleted(fake, tmp_path):
    convert(fake, "--part", "1")
    victim = tmp_path / "precious.txt"
    victim.write_text("precious", encoding="utf-8")
    (fake.up / "P001 第1集.m4a").unlink()
    (fake.up / "P001 第1集.m4a").symlink_to(victim)
    convert(fake, "--part", "2")
    assert victim.read_text(encoding="utf-8") == "precious"  # the (replaced) link was only unlinked


def test_a_forged_manifest_cannot_point_outside_the_folder(fake, tmp_path):
    victim = tmp_path / "victim.txt"
    victim.write_text("x", encoding="utf-8")
    fake.up.mkdir(parents=True)
    (fake.up / uf.UPLOAD_MANIFEST).write_text(
        json.dumps({"files": [f"../{victim.name}", str(victim), ".hidden", "ok.txt"]}), encoding="utf-8")
    (fake.up / "ok.txt").write_text("y", encoding="utf-8")
    convert(fake, "--part", "1")
    assert victim.read_text(encoding="utf-8") == "x" and not (fake.up / "ok.txt").exists()


# -------------------------------------------------------------------------------- never fail convert
def test_a_folder_build_failure_warns_and_still_exits_zero_with_the_nested_output_intact(fake, monkeypatch):
    def boom(*a, **k):
        raise PermissionError("denied")

    monkeypatch.setattr(uf, "hardlink_or_copy", boom)
    r = convert(fake, "--part", "1-2")
    assert "PermissionError" in r.output and "warning" in r.output
    assert not fake.up.exists()  # a failed first build leaves no half folder
    assert (fake.out / BV / "P01_第1集" / "audio.m4a").is_file()
    j = convert(fake, "--part", "1-2", "--json")
    doc = json.loads(j.stdout)
    assert doc["status"] == "ok" and doc["upload_dir"] is None and doc["upload_files"] == []
    assert "PermissionError" in doc["upload_dir_error"]


def test_a_failed_rebuild_keeps_the_previous_folder_content(fake, monkeypatch):
    convert(fake, "--part", "1-2")
    before = listing(fake.up)
    monkeypatch.setattr(uf, "hardlink_or_copy", lambda *a, **k: (_ for _ in ()).throw(OSError("disk")))
    convert(fake, "--part", "3")
    assert listing(fake.up) == before
    assert not [p for p in fake.up.iterdir() if p.name.startswith(".staging")]


def test_no_upload_folder_flag(fake):
    r = convert(fake, "--no-upload-folder")
    assert not fake.up.exists() and f"{BV}-upload" not in r.stdout
    doc = json.loads(convert(fake, "--no-upload-folder", "--json").stdout)
    assert doc["upload_dir"] is None and doc["upload_files"] == []


# ------------------------------------------------------------------------------------- output / JSON
def test_text_mode_ends_with_count_size_then_path_then_file_url(fake, tmp_path):
    out = tmp_path / "输出 目录"
    fake.tmp = tmp_path / "x"
    r = runner.invoke(cli.app, ["convert", URL, "--output", str(out), "--part", "1-2"])
    assert r.exit_code == 0, r.output
    lines = r.stdout.rstrip("\n").splitlines()
    up = (out / f"{BV}-upload").absolute()
    assert lines[-2] == str(up) and lines[-1] == up.as_uri() and "%20" in lines[-1]
    assert "4 个文件" in lines[-3] and "KB" in lines[-3]
    assert "\x1b" not in r.stdout


def test_json_keeps_the_existing_fields_and_adds_the_folder(fake):
    doc = json.loads(convert(fake, "--part", "1-2", "--json").stdout)
    assert {"status", "video_id", "video_title", "selection", "part_count", "parts", "warnings",
            "output_dir"} <= set(doc)
    assert doc["upload_dir"] == str((fake.out / f"{BV}-upload").absolute())
    assert doc["upload_dir_url"] == Path(doc["upload_dir"]).as_uri()
    assert doc["upload_total_bytes"] == sum(f["bytes"] for f in doc["upload_files"]) > 0
    assert {f["name"] for f in doc["upload_files"]} == set(listing(fake.up))
    assert set(doc["upload_files"][0]) >= {"name", "path", "bytes", "kind", "parts"}


def test_english_text_has_no_cjk_of_its_own(lang_en):
    text = "\n".join(uf.summary_lines({"files": [{"bytes": 5}], "upload_dir": "/x/BV-upload",
                                       "upload_dir_url": "file:///x/BV-upload"}, tty=False))
    assert not any("一" <= c <= "鿿" for c in text)
    assert "knowledge base" in text


# ------------------------------------------------------------------------------------------- clean
def test_clean_removes_only_our_files_when_the_batch_is_gone_and_keeps_unknown_ones(fake, tmp_path):
    convert(fake, "--part", "1-2")
    (fake.up / "我的笔记.txt").write_text("keep", encoding="utf-8")
    n = uf.remove_entries(fake.up, fake.out, parts=None)
    assert n == 4 and listing(fake.up) == ["我的笔记.txt"]
    assert not (fake.up / uf.UPLOAD_MANIFEST).exists()
    assert (fake.out / BV / "P01_第1集" / "audio.m4a").is_file()  # the cache is not clean's business here


def test_clean_drops_the_whole_folder_when_nothing_else_is_in_it(fake):
    convert(fake, "--part", "1-2")
    assert uf.remove_entries(fake.up, fake.out, parts=None) == 4
    assert not fake.up.exists()


def test_clean_partial_removes_only_entries_whose_parts_were_all_removed(fake, fake_merge):
    convert(fake)
    assert uf.remove_entries(fake.up, fake.out, parts={1, 2}) == 4
    assert listing(fake.up) == sorted(
        [f"P00{i} 第{i}集.m4a" for i in range(3, 7)] + [f"P00{i} 第{i}集.pdf" for i in range(3, 7)])
    # a merged file that spans a removed and a kept part stays
    _prepare(fake, source_limit=4)
    assert uf.remove_entries(fake.up, fake.out, parts={1, 2}) == 4  # the root files of P1, P2 only
    assert len(list((fake.up / "merged").iterdir())) == 4
    assert uf.remove_entries(fake.up, fake.out, parts={1, 2, 3}) == 2 + 2  # P003 root files + merged P001-P003


def test_clean_ignores_a_folder_that_is_a_symlink_or_outside_the_root(fake, tmp_path):
    convert(fake, "--part", "1")
    elsewhere = tmp_path / "elsewhere"
    fake.up.rename(elsewhere)
    fake.up.symlink_to(elsewhere)
    assert uf.remove_entries(fake.up, fake.out, parts=None) == 0 and len(listing(elsewhere)) == 2
    assert uf.remove_entries(elsewhere, fake.out, parts=None) == 0


def test_job_clean_removes_the_matching_upload_files(tmp_path, monkeypatch):
    from tests.unit.test_cleanup import root, run_default
    from tests.unit.test_multi_import import Env

    monkeypatch.setenv("BILI2NB_HOME", str(tmp_path / "home"))
    env = Env(tmp_path)
    # a finished import in the default output root cleans its parts AND the folder built before the upload
    res = run_default(env)
    assert res["status"] == "completed" and res["cleanup"]["status"] == "done"
    assert not (root(env) / f"{BV}-upload").exists() and res["cleanup"]["upload_files_removed"] == 6
    assert not (root(env) / BV).exists()


def test_job_clean_keeps_files_for_other_parts_and_unknown_files(tmp_path, monkeypatch):
    from tests.unit.test_cleanup import root, run_default, user_part
    from tests.unit.test_multi_import import Env

    monkeypatch.setenv("BILI2NB_HOME", str(tmp_path / "home"))
    env = Env(tmp_path)
    batch_dir = root(env) / BV
    other = user_part(batch_dir, 9)  # a part `convert` made earlier, not part of the import
    # the user's earlier `convert` folder: our file for that part + the user's own note
    up = root(env) / f"{BV}-upload"
    up.mkdir(parents=True)
    (up / "P009 别的.m4a").write_bytes(b"mine" * 50)
    (up / "我的笔记.txt").write_text("keep", encoding="utf-8")
    (up / uf.UPLOAD_MANIFEST).write_text(json.dumps({
        "schema": 1, "video_id": BV, "files": ["P009 别的.m4a"],
        "entries": [{"name": "P009 别的.m4a", "kind": "audio", "parts": [9]}]}), encoding="utf-8")
    res = run_default(env)
    assert res["cleanup"]["status"] == "done" and other.is_dir()
    names = listing(up)
    assert "P009 别的.m4a" in names and "我的笔记.txt" in names
    assert not [n for n in names if n.startswith(("P001", "P002", "P003"))]


def test_import_builds_the_folder_before_uploading_and_keeps_it_when_files_are_kept(tmp_path, monkeypatch):
    from tests.unit.test_cleanup import run_default
    from tests.unit.test_multi_import import Env

    monkeypatch.setenv("BILI2NB_HOME", str(tmp_path / "home"))
    env = Env(tmp_path)
    seen = {}
    env.nlm.upload_hook = lambda title: seen.setdefault("up", (tmp_path / "home" / "output" / f"{BV}-upload").is_dir())
    res = run_default(env, keep_files=True)
    assert seen["up"] is True and res["upload_dir"].endswith(f"{BV}-upload")
    up = Path(res["upload_dir"])
    assert len(listing(up)) == 6
    assert len([m for m in env.logs if str(up) in m]) == 1  # the path is mentioned once in the log


def test_a_failed_upload_names_the_folder_in_the_error_and_status(tmp_path, monkeypatch):
    from bili2nb.errors import Bili2nbError
    from tests.unit.test_multi_import import Env

    monkeypatch.setenv("BILI2NB_HOME", str(tmp_path / "home"))
    env = Env(tmp_path)
    env.nlm.upload_hook = lambda title: (_ for _ in ()).throw(Bili2nbError("UPLOAD_FAILED", "boom"))
    with pytest.raises(Bili2nbError) as ei:
        env.importer().run(URL, output=None)
    up = tmp_path / "home" / "output" / f"{BV}-upload"
    assert ei.value.extra["upload_dir"] == str(up) and str(up) in ei.value.extra["manual_upload_hint"]
    from bili2nb.importer import job_to_dict
    d = job_to_dict(env.store.get(ei.value.extra["job_id"]))
    assert d["upload_dir"] == str(up)


def test_a_folder_problem_never_fails_an_import(tmp_path, monkeypatch):
    from tests.unit.test_cleanup import run_default
    from tests.unit.test_multi_import import Env

    monkeypatch.setenv("BILI2NB_HOME", str(tmp_path / "home"))
    monkeypatch.setattr(uf, "hardlink_or_copy", lambda *a, **k: (_ for _ in ()).throw(OSError("disk")))
    res = run_default(Env(tmp_path), keep_files=True)
    assert res["status"] == "completed" and "upload_dir" not in res


def test_module_never_imports_notebook_code():
    import subprocess
    import sys

    code = ("import sys, bili2nb.uploadfolder;"
            "print([m for m in sys.modules if m == 'notebooklm' or m == 'bili2nb.notebook'])")
    out = subprocess.run([sys.executable, "-I", "-c", code], check=False, capture_output=True, text=True,
                         encoding="utf-8", errors="replace",
                         env={**os.environ, "PYTHONPATH": str(Path(uf.__file__).parents[1])})
    assert out.stdout.strip() == "[]", out.stdout + out.stderr


# ----------------------------------------------------------- the manifest is hidden on Windows (fake attribute API)
class FakeWinAttrs:
    """Stands in for kernel32 Get/SetFileAttributesW, and for the Windows rule that REPLACING an existing
    hidden file fails (opening one for writing raises PermissionError there)."""

    HIDDEN, ARCHIVE, INVALID = 0x2, 0x20, 0xFFFFFFFF

    def __init__(self, monkeypatch, *, broken=False):
        self.attrs: dict[str, int] = {}
        self.broken = broken
        self.calls = 0
        real_replace = os.replace

        def strict_replace(src, dst, *a, **k):
            if self.attrs.get(str(dst), 0) & self.HIDDEN:
                raise PermissionError(13, "Access is denied (hidden destination)", str(dst))
            real_replace(src, dst, *a, **k)
            self.attrs[str(dst)] = self.attrs.pop(str(src), self.ARCHIVE)

        monkeypatch.setattr(uf.os, "replace", strict_replace)
        monkeypatch.setattr(uf, "_file_attrs", lambda: (self.get, self.set))

    def get(self, p):
        self.calls += 1
        if self.broken:
            raise OSError("boom")
        return self.attrs.get(str(p), self.ARCHIVE) if os.path.exists(p) else self.INVALID

    def set(self, p, value):
        if self.broken:
            raise OSError("boom")
        self.attrs[str(p)] = value
        return True

    def hidden(self, path) -> bool:
        return bool(self.attrs.get(str(path), 0) & self.HIDDEN)


def test_set_hidden_sets_and_clears_only_the_hidden_bit(tmp_path):
    f = tmp_path / "x.json"
    f.write_text("{}")
    attrs = {str(f): 0x20}
    api = (lambda p: attrs[p], lambda p, v: attrs.__setitem__(p, v) or True)
    assert uf.set_hidden(f, True, api=api) is True and attrs[str(f)] == 0x22
    assert uf.set_hidden(f, False, api=api) is True and attrs[str(f)] == 0x20
    attrs[str(f)] = 0x2  # nothing but HIDDEN: clearing must not write 0 (not a valid attribute value)
    assert uf.set_hidden(f, False, api=api) and attrs[str(f)] == 0x80


def test_set_hidden_is_best_effort_and_a_noop_off_windows(tmp_path):
    f = tmp_path / "x.json"
    f.write_text("{}")

    def boom(*_):
        raise OSError("nope")

    assert uf.set_hidden(f, True, api=(boom, boom)) is False
    assert uf.set_hidden(f, True, api=(lambda p: 0xFFFFFFFF, boom)) is False  # INVALID_FILE_ATTRIBUTES
    assert uf.set_hidden(tmp_path / "missing", True, api=(lambda p: 0xFFFFFFFF, boom)) is False
    if os.name != "nt":
        assert uf.set_hidden(f, True) is False  # no kernel32: nothing happens, nothing raises


def test_convert_hides_the_manifest_and_a_rerun_can_rewrite_the_hidden_file(fake, monkeypatch):
    win = FakeWinAttrs(monkeypatch)
    convert(fake, "--part", "1")
    manifest = fake.up / uf.UPLOAD_MANIFEST
    assert win.hidden(manifest)
    convert(fake, "--part", "2")  # rewrites an existing HIDDEN manifest: the strict replace must not trip
    assert win.hidden(manifest) and len(uf.read_ours(fake.up)) == 4


def test_a_folder_made_by_the_old_build_gets_its_unhidden_manifest_hidden(fake, monkeypatch):
    convert(fake, "--part", "1")  # no attribute API here: the manifest is a plain, visible file
    win = FakeWinAttrs(monkeypatch)
    assert not win.hidden(fake.up / uf.UPLOAD_MANIFEST)
    convert(fake, "--part", "1")
    assert win.hidden(fake.up / uf.UPLOAD_MANIFEST)


def test_prepare_hides_the_manifest_too(fake, fake_merge, monkeypatch):
    win = FakeWinAttrs(monkeypatch)
    _prepare(fake, source_limit=4)
    assert win.hidden(fake.up / uf.UPLOAD_MANIFEST)


def test_clean_still_reads_rewrites_and_deletes_a_hidden_manifest(fake, fake_merge, monkeypatch):
    win = FakeWinAttrs(monkeypatch)
    convert(fake)
    manifest = fake.up / uf.UPLOAD_MANIFEST
    assert win.hidden(manifest)
    assert uf.remove_entries(fake.up, fake.out, parts={1, 2}) == 4  # partial: rewrites the hidden manifest
    assert win.hidden(manifest) and len(uf.read_ours(fake.up)) == 8
    assert uf.remove_entries(fake.up, fake.out, parts=None) == 8  # full: deletes it and the folder
    assert not fake.up.exists()


def test_a_broken_attribute_api_never_fails_convert(fake, monkeypatch):
    FakeWinAttrs(monkeypatch, broken=True)
    r = convert(fake, "--part", "1")
    assert "warning" not in r.output.lower() and (fake.up / uf.UPLOAD_MANIFEST).is_file()
    assert len(listing(fake.up)) == 2
