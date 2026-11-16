"""2026-11-16: `bili2nb <URL>` = convert (no login) -> optional merge into `<BV>-upload/merged` -> optional upload.

Everything here is offline: a fake downloader / converter that leaves a REAL cache behind, fake audio/PDF merging
and a fake importer. None of it is evidence about the real NotebookLM (nothing here logs in or uploads)."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest
from typer.testing import CliRunner

from bili2nb import batch, cli, prepare
from bili2nb import uploadfolder as uf
from bili2nb.bilibili import downloader as dl
from bili2nb.errors import Bili2nbError
from bili2nb.media import merge as merge_mod
from tests.unit.test_upload_folder import BV, URL, Fake

pytestmark = pytest.mark.real_convert_phase
runner = CliRunner()


@pytest.fixture
def env(tmp_path, monkeypatch):
    """Factory: `env(n)` -> Fake with n parts wired into the downloader/pipeline, plus tty + importer fakes."""
    monkeypatch.setenv("BILI2NB_HOME", str(tmp_path / "home"))
    monkeypatch.setattr("shutil.which", lambda n, *a, **k: "/usr/bin/" + n)

    def merge_audio(files, out, *, max_bytes):
        data = b"".join(Path(f).read_bytes() for f in files)
        Path(out).write_bytes(data)
        return merge_mod.AudioMerge(Path(out), "copy", 60.0 * len(files), len(data), [60.0 * i for i in range(len(files))])

    def merge_pdfs(pdfs, labels, out, *, title, note_lines, max_bytes):
        data = b"".join(Path(f).read_bytes() for f in pdfs)
        Path(out).write_bytes(data)
        return merge_mod.PdfMerge(Path(out), 3 * len(pdfs), len(data))

    monkeypatch.setattr(merge_mod, "merge_audio", merge_audio)
    monkeypatch.setattr(merge_mod, "merge_pdfs", merge_pdfs)

    class E:
        def __init__(self):
            self.calls: list = []
            self.events: list = []

        def make(self, n=6):
            f = Fake(tmp_path, n=n)
            monkeypatch.setattr(dl, "plan_parts", f.plan)
            monkeypatch.setattr(batch.pipeline, "convert", f.convert)
            self.fake = f
            return f

        def interactive(self, value=True):
            monkeypatch.setattr(cli, "_is_tty", lambda: value)

        def importer(self):
            outer = self

            class Imp:
                def run(self, url, **kw):
                    outer.events.append("importer.run")
                    outer.calls.append((url, kw))
                    return {"status": "completed", "job_id": "j1", "stage": "done", "video_title": "t",
                            "mode": "frames:auto", "source_count": 2, "timings_sec": {}}

            monkeypatch.setattr(cli, "_make_importer", lambda: Imp())
            monkeypatch.setattr(cli, "_ensure_setup", lambda interactive: outer.events.append("setup"))

    return E()


def out_args(f):
    return ["--output", str(f.out)]


def root_names(up: Path) -> list[str]:
    return sorted(p.name for p in up.iterdir() if p.is_file() and not p.name.startswith("."))


def merged_names(up: Path) -> list[str]:
    d = up / "merged"
    return sorted(p.name for p in d.iterdir()) if d.is_dir() else []


# ------------------------------------------------------------------ no login, no setup, no login modules
def test_bare_url_never_checks_login_or_setup_or_imports_login_code(env, monkeypatch):
    f = env.make(3)

    def boom(*a, **k):
        pytest.fail("the default flow touched login / setup / the job store")

    for name in ("_ensure_setup", "_make_importer", "_interactive_login", "_run_setup_wizard", "_make_store"):
        monkeypatch.setattr(cli, name, boom)
    for mod in [m for m in sys.modules if m.startswith(("bili2nb.notebook", "notebooklm", "bili2nb.importer"))]:
        monkeypatch.delitem(sys.modules, mod)
    env.interactive(True)
    r = runner.invoke(cli.app, [URL, *out_args(f)], input="n\nn\n")  # skip merge question, skip upload question
    assert r.exit_code == 0, r.output
    assert not [m for m in sys.modules if m.startswith(("bili2nb.notebook", "notebooklm"))], "login code was imported"
    assert str(f.up) in r.output  # the folder path is printed
    assert len(root_names(f.up)) == 6 and not (f.up / "merged").exists()


def test_first_run_is_not_sent_to_setup_or_login(env, monkeypatch):
    f = env.make(2)
    from bili2nb import config
    monkeypatch.delenv("BILI2NB_HOME")
    monkeypatch.setattr(config, "is_configured", lambda: False)
    monkeypatch.setattr(config, "data_dir", lambda: f.tmp / "data")
    (f.tmp / "data").mkdir(exist_ok=True)
    monkeypatch.setattr(cli.typer, "confirm", lambda *a, **k: pytest.fail("asked something"))
    r = runner.invoke(cli.app, [URL, "--no-merge", "--no-upload", *out_args(f)])
    assert r.exit_code == 0, r.output


# ------------------------------------------------------------------ interactive questions
def test_interactive_skip_merge_and_skip_upload(env):
    f = env.make(6)
    env.importer()
    env.interactive()
    r = runner.invoke(cli.app, [URL, *out_args(f)], input="n\nn\n")
    assert r.exit_code == 0, r.output
    assert "12" in r.output and "无需合并" in r.output  # the current file count is shown
    assert not (f.up / "merged").exists() and env.events == []
    assert r.output.rstrip().splitlines()[-2] == str(f.up.absolute())


def test_interactive_merge_uses_defaults_with_enter(env):
    f = env.make(6)
    env.importer()
    env.interactive()
    # fits in 300, user insists on merging; Enter, Enter = 300 sources / 190 MB; then skip upload
    r = runner.invoke(cli.app, [URL, *out_args(f)], input="y\n\n\nn\n")
    assert r.exit_code == 0, r.output
    names = merged_names(f.up)
    assert len(names) == 2 and all(n.startswith("P001-P006") for n in names)  # fewest: one audio + one pdf
    assert len(root_names(f.up)) == 12  # root untouched
    assert env.events == []


def test_interactive_over_limit_merges_only_what_is_needed(env):
    f = env.make(10)
    env.importer()
    env.interactive()
    r = runner.invoke(cli.app, [URL, *out_args(f)], input="y\n14\n190\nn\n")  # 20 files > 14
    assert r.exit_code == 0, r.output
    m = merged_names(f.up)
    assert 0 < len(m) <= 14 and len(root_names(f.up)) == 20
    assert not any(n in m for n in root_names(f.up))  # nothing un-merged was copied into merged/


def test_a_bad_number_is_asked_again(env):
    f = env.make(4)
    env.interactive()
    r = runner.invoke(cli.app, [URL, *out_args(f)], input="y\nabc\n300\n190\nn\n")
    assert r.exit_code == 0, r.output
    assert "--source-limit" in r.output and len(merged_names(f.up)) == 2


def test_interactive_choose_upload_confirms_multi_part_warning_first(env):
    f = env.make(3)
    env.importer()
    env.interactive()
    r = runner.invoke(cli.app, [URL, *out_args(f)], input="n\ny\ny\n")
    assert r.exit_code == 0, r.output
    assert "多 P" in r.output and "手动上传" in r.output  # the warning
    assert env.events == ["setup", "importer.run"]  # setup/login check only AFTER everything else
    assert env.calls[0][1]["output"] == str(f.out)


def test_multi_part_warning_declined_means_no_login_no_upload(env):
    f = env.make(3)
    env.importer()
    env.interactive()
    r = runner.invoke(cli.app, [URL, *out_args(f)], input="n\ny\nn\n")  # upload yes, then "anyway?" no
    assert r.exit_code == 0, r.output
    assert env.events == []
    assert str(f.up) in r.output


def test_single_part_upload_has_no_warning(env):
    f = env.make(1)
    env.importer()
    env.interactive()
    r = runner.invoke(cli.app, [URL, *out_args(f)], input="y\n")  # 2 files: no merge question; upload yes
    assert r.exit_code == 0, r.output
    assert "手动上传" not in r.output and env.events == ["setup", "importer.run"]


# ------------------------------------------------------------------ preset options: no question
def test_presets_ask_nothing(env, monkeypatch):
    f = env.make(6)
    env.importer()
    env.interactive()
    monkeypatch.setattr(cli.typer, "confirm", lambda *a, **k: pytest.fail("asked"))
    monkeypatch.setattr(cli.typer, "prompt", lambda *a, **k: pytest.fail("asked"))
    r = runner.invoke(cli.app, [URL, "--merge", "--no-upload", *out_args(f)])
    assert r.exit_code == 0, r.output
    assert len(merged_names(f.up)) == 2 and env.events == []


def test_source_limit_or_max_file_mb_alone_means_merge(env):
    f = env.make(6)
    env.interactive()
    r = runner.invoke(cli.app, [URL, "--source-limit", "6", "--no-upload", *out_args(f)])
    assert r.exit_code == 0, r.output
    assert merged_names(f.up) and len(root_names(f.up)) == 12


def test_no_merge_conflicts_with_merge_options(env):
    f = env.make(2)
    r = runner.invoke(cli.app, [URL, "--no-merge", "--source-limit", "5", *out_args(f)])
    assert r.exit_code == 10


def test_upload_flag_skips_the_question_but_still_warns_for_multi_part(env, monkeypatch):
    f = env.make(3)
    env.importer()
    env.interactive()
    r = runner.invoke(cli.app, [URL, "--no-merge", "--upload", *out_args(f)], input="y\n")  # only the warning confirm
    assert r.exit_code == 0, r.output
    assert env.events == ["setup", "importer.run"] and "手动上传" in r.output


# ------------------------------------------------------------------ non-interactive
def test_non_interactive_only_converts(env, monkeypatch):
    f = env.make(6)
    env.importer()
    monkeypatch.setattr(cli.typer, "confirm", lambda *a, **k: pytest.fail("asked"))
    monkeypatch.setattr(cli.typer, "prompt", lambda *a, **k: pytest.fail("asked"))
    env.interactive(False)
    r = runner.invoke(cli.app, [URL, *out_args(f)])
    assert r.exit_code == 0, r.output
    assert len(root_names(f.up)) == 12 and not (f.up / "merged").exists() and env.events == []


def test_json_has_folder_merge_and_upload_fields(env):
    f = env.make(6)
    env.importer()
    env.interactive(True)  # a terminal, but --json must never ask
    r = runner.invoke(cli.app, [URL, "--json", *out_args(f)])
    assert r.exit_code == 0, r.output
    obj = json.loads(r.stdout)
    assert obj["upload_dir"] == str(f.up.absolute()) and obj["upload_dir_url"].startswith("file://")
    assert obj["merged"] is False and obj["merged_dir"] is None and obj["merged_file_count"] == 0
    assert obj["uploaded"] is False and env.events == []


def test_json_with_merge_flag_reports_merged_dir_and_count(env):
    f = env.make(6)
    env.interactive(False)
    r = runner.invoke(cli.app, [URL, "--json", "--merge", "--source-limit", "6", *out_args(f)])
    assert r.exit_code == 0, r.output
    obj = json.loads(r.stdout)
    assert obj["merged"] is True and obj["merged_dir"] == str(f.up.absolute() / "merged")
    assert obj["merged_file_count"] == len(obj["merged_files"]) == len(merged_names(f.up)) > 0
    assert obj["uploaded"] is False


def test_json_with_upload_flag_uploads_and_says_so(env):
    f = env.make(1)
    env.importer()
    env.interactive(False)
    r = runner.invoke(cli.app, [URL, "--json", "--upload", *out_args(f)])
    assert r.exit_code == 0, r.output
    obj = json.loads(r.stdout)
    assert obj["uploaded"] is True and obj["job_id"] == "j1" and obj["upload_dir"] and env.events == ["setup", "importer.run"]


def test_non_interactive_json_merge_failure_is_a_clean_error(env):
    f = env.make(4)
    env.interactive(False)
    r = runner.invoke(cli.app, [URL, "--json", "--merge", "--source-limit", "1", *out_args(f)])
    assert r.exit_code != 0 and json.loads(r.stdout)["error_code"] == "UPLOAD_PLAN_INFEASIBLE"
    assert len(root_names(f.up)) == 8  # the converted files are still all there


# ------------------------------------------------------------------ merged/ contents and guidance
def test_185_parts_limit_300_merges_the_first_70_parts_in_pairs(env):
    f = env.make(185)
    env.importer()
    env.interactive()
    r = runner.invoke(cli.app, [URL, *out_args(f)], input="y\n300\n190\nn\n")  # 370 files > 300
    assert r.exit_code == 0, r.output
    assert "370" in r.output
    m = merged_names(f.up)
    assert len(m) == 70 and sum(n.endswith(".m4a") for n in m) == 35 and sum(n.endswith(".pdf") for n in m) == 35
    assert m[0].startswith("P001-P002 ") and m[-1].startswith("P069-P070 ")
    assert len(root_names(f.up)) == 370  # root: every single file, names unchanged
    # the guidance: merged first, then from P071 in the root; counts add up to the limit
    assert "P071" in r.output and "70 个文件" in r.output and "230 个文件" in r.output and "300" in r.output
    assert "P001-P070" in r.output


def test_guidance_numbers_and_non_prefix_case():
    res = {"merged_count": 70, "merged_parts": list(range(1, 71)), "remaining_parts": list(range(71, 186)),
           "remaining_file_count": 230, "upload_total_count": 300, "source_limit": 300, "part_count": 185}
    text = "\n".join(prepare.guidance_lines(res))
    assert "P071" in text and "P185" in text and "70" in text and "230" in text and "300" in text
    odd = {**res, "merged_parts": [3, 4, 5, 6], "remaining_parts": [1, 2, 7, 8], "remaining_file_count": 8,
           "merged_count": 4, "upload_total_count": 12, "part_count": 8}
    text = "\n".join(prepare.guidance_lines(odd))
    assert "P001-P002" in text and "P007-P008" in text  # lists the runs instead of "from P..."
    assert prepare.guidance_lines({**res, "merged_count": 0}) == []
    allm = {**res, "remaining_parts": [], "remaining_file_count": 0, "upload_total_count": 70}
    assert "merged/" in "\n".join(prepare.guidance_lines(allm))


def test_remerge_with_other_parameters_leaves_no_old_files(env):
    f = env.make(6)
    env.interactive(False)
    runner.invoke(cli.app, [URL, "--merge", "--source-limit", "6", *out_args(f)])
    first = merged_names(f.up)
    (f.up / "merged" / "我的备注.txt").write_text("mine", encoding="utf-8")
    r = runner.invoke(cli.app, [URL, "--merge", "--source-limit", "8", *out_args(f)])
    assert r.exit_code == 0, r.output
    second = merged_names(f.up)
    assert "我的备注.txt" in second  # a user's own file is never removed
    ours = [n for n in second if n != "我的备注.txt"]
    manifest = json.loads((f.up / uf.UPLOAD_MANIFEST).read_text(encoding="utf-8"))
    assert sorted(manifest["merged"]["files"]) == sorted(ours)  # tracked in the manifest
    assert not (set(first) - set(ours)) & set(second)  # no stale file from the first merge
    assert len(root_names(f.up)) == 12


def test_merge_that_needs_no_merging_clears_an_old_merged_folder(env):
    f = env.make(6)
    env.interactive(False)
    runner.invoke(cli.app, [URL, "--merge", *out_args(f)])
    assert (f.up / "merged").is_dir()
    r = runner.invoke(cli.app, [URL, "--merge", "--source-limit", "300", "--max-file-mb", "1", *out_args(f)])
    assert r.exit_code == 0, r.output  # files are tiny but the 1 MB cap still lets parts merge: just check no crash
    uf.write_merged(f.up, BV, lambda staging: [])
    assert not (f.up / "merged").exists()


def test_clean_helpers_know_merged_files(env):
    f = env.make(6)
    env.interactive(False)
    runner.invoke(cli.app, [URL, "--merge", "--source-limit", "4", *out_args(f)])
    assert merged_names(f.up)
    n_root, n_merged = len(root_names(f.up)), len(merged_names(f.up))
    assert uf.remove_entries(f.up, f.out, parts=None) == n_root + n_merged
    assert not f.up.exists()  # manifest, merged/ and the folder are all gone


def test_clean_keeps_users_files_in_merged_and_the_folder(env):
    f = env.make(6)
    env.interactive(False)
    runner.invoke(cli.app, [URL, "--merge", *out_args(f)])
    (f.up / "merged" / "keep.txt").write_text("x", encoding="utf-8")
    uf.remove_entries(f.up, f.out, parts=None)
    assert (f.up / "merged" / "keep.txt").exists() and not any(p.suffix in (".m4a", ".pdf") for p in (f.up / "merged").iterdir())


# ------------------------------------------------------------------ import: convert first, login after
def test_import_converts_before_the_login_check(monkeypatch, tmp_path):
    monkeypatch.setenv("BILI2NB_HOME", str(tmp_path / "home"))
    monkeypatch.setattr("shutil.which", lambda n, *a, **k: "/usr/bin/" + n)
    events: list[str] = []
    monkeypatch.setattr(cli, "_convert_phase", lambda *a, **k: events.append("convert") or {
        "parts": [{}], "part_count": 1, "upload_dir": None, "upload_files": []})
    monkeypatch.setattr(cli, "_ensure_setup", lambda interactive: events.append("setup"))

    class Imp:
        def run(self, *a, **k):
            events.append("login-check+import")
            return {"status": "completed", "job_id": "j", "stage": "done", "video_title": "t", "mode": "m",
                    "source_count": 2, "timings_sec": {}}

    monkeypatch.setattr(cli, "_make_importer", lambda: Imp())
    r = runner.invoke(cli.app, ["import", URL, "--json"])
    assert r.exit_code == 0, r.output
    assert events == ["convert", "setup", "login-check+import"]


def test_import_auth_error_comes_after_a_finished_conversion(env, monkeypatch):
    f = env.make(2)
    seen: list[str] = []
    real = batch.pipeline.convert
    monkeypatch.setattr(batch.pipeline, "convert", lambda *a, **k: (seen.append("convert"), real(*a, **k))[1])

    class Imp:
        def run(self, *a, **k):
            seen.append("auth")
            raise Bili2nbError("AUTH_REQUIRED", "need login")

    monkeypatch.setattr(cli, "_make_importer", lambda: Imp())
    monkeypatch.setattr(cli, "_ensure_setup", lambda interactive: None)
    r = runner.invoke(cli.app, ["import", URL, "--json", *out_args(f)])
    assert r.exit_code == 20 and seen == ["convert", "convert", "auth"]
    assert len(root_names(f.up)) == 4  # the converted files are there for a manual upload


def test_import_multi_part_warns_and_asks_in_a_terminal(env):
    f = env.make(3)
    env.importer()
    env.interactive()
    r = runner.invoke(cli.app, ["import", URL, *out_args(f)], input="n\n")
    assert r.exit_code == 0, r.output
    assert "手动上传" in r.output and env.events == []  # declined: no login, no upload
    r = runner.invoke(cli.app, ["import", URL, *out_args(f)], input="y\n")
    assert env.events == ["setup", "importer.run"]


def test_import_non_interactive_prints_the_warning_and_goes_on(env):
    f = env.make(3)
    env.importer()
    env.interactive(False)
    r = runner.invoke(cli.app, ["import", URL, "--json", *out_args(f)])
    assert r.exit_code == 0, r.output
    assert "手动上传" in r.stderr and env.events == ["setup", "importer.run"]
    assert json.loads(r.stdout)["job_id"] == "j1"


def test_import_never_asks_about_merging(env, monkeypatch):
    f = env.make(2)
    env.importer()
    env.interactive()
    r = runner.invoke(cli.app, ["import", URL, *out_args(f)], input="y\n")
    assert r.exit_code == 0 and not (f.up / "merged").exists()


# ------------------------------------------------------------------ prepare: same layout
def test_prepare_uses_merged_subfolder_and_keeps_the_root(env):
    f = env.make(6)
    r = runner.invoke(cli.app, ["prepare", URL, "--source-limit", "4", *out_args(f)])
    assert r.exit_code == 0, r.output
    assert len(root_names(f.up)) == 12 and len(merged_names(f.up)) == 4
    assert "merged/" in r.output and "P001-P003" in r.output
    assert "上传顺序" in r.output or "合并完成" in r.output


def test_default_flow_and_prepare_share_the_same_merged_result(env):
    f = env.make(6)
    env.interactive(False)
    runner.invoke(cli.app, [URL, "--merge", "--source-limit", "4", *out_args(f)])
    a = merged_names(f.up)
    runner.invoke(cli.app, ["prepare", URL, "--source-limit", "4", *out_args(f)])
    assert merged_names(f.up) == a


# ------------------------------------------------------------------ help
def test_run_help_is_listed_and_the_root_help_describes_the_new_flow():
    out = runner.invoke(cli.app, ["--help"]).output
    assert "run" in out and "convert" in out
    assert "…" not in out
    assert "merged" in runner.invoke(cli.app, ["run", "--help"]).output


def test_the_default_group_still_routes_to_run(env):
    f = env.make(1)
    env.interactive(False)
    r = runner.invoke(cli.app, [URL, "--json", *out_args(f)])
    assert r.exit_code == 0 and "uploaded" in json.loads(r.stdout)
    r = runner.invoke(cli.app, ["--json", "--no-upload", URL, *out_args(f)])  # options first, yt-dlp style
    assert r.exit_code == 0, r.output
