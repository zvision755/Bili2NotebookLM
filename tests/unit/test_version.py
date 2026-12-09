"""`bili2nb --version` and the build line in `bili2nb doctor`: offline, read-only, three-way resolution."""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path
from typing import ClassVar

import pytest
from typer.testing import CliRunner

from bili2nb import buildinfo, cli, config, doctor

runner = CliRunner()
REPO = Path(buildinfo.__file__).resolve().parents[2]


@pytest.fixture
def iso(monkeypatch, tmp_path):
    monkeypatch.setattr(config, "default_data_dir", lambda: tmp_path / "default")
    monkeypatch.delenv("BILI2NB_HOME", raising=False)
    return tmp_path


@pytest.fixture
def stamp_dir(monkeypatch, tmp_path):
    """Point the stamp lookup at an empty temp folder; tests write _build_info.json there."""
    d = tmp_path / "pkg"
    d.mkdir()
    monkeypatch.setattr(buildinfo, "_PKG_DIR", d)
    return d


def write_stamp(d: Path, **kw):
    (d / buildinfo.STAMP_NAME).write_text(json.dumps(kw), encoding="utf-8")


def fake_git(monkeypatch, answers: dict, top: Path | None = REPO):
    """Replace the git subprocess: `answers` maps the first args to stdout; None = git failed."""
    def _git(root, *args):
        if args[:2] == ("rev-parse", "--show-toplevel"):
            return None if top is None else str(top)
        if args[:2] == ("rev-parse", "--short"):
            return answers.get("commit")
        if args[0] == "show":
            return answers.get("date")
        if args[0] == "status":
            return answers.get("status", "")
        raise AssertionError(args)

    monkeypatch.setattr(buildinfo, "_git", _git)


# ------------------------------------------------------------------ the three resolution branches
def test_stamp_wins_over_git(stamp_dir, monkeypatch):
    write_stamp(stamp_dir, commit="abc1234", date="2026-11-12", dirty=False)
    fake_git(monkeypatch, {"commit": "ffffff0", "date": "2000-01-01"})
    d = buildinfo.describe()
    assert d["source"] == "stamp" and d["commit"] == "abc1234"
    assert d["line"] == f"bili2nb {buildinfo.package_version()} (abc1234, 2026-11-12)"


def test_stamp_dirty_marker(stamp_dir):
    write_stamp(stamp_dir, commit="abc1234", date="2026-11-12", dirty=True)
    assert buildinfo.describe()["line"].endswith("(abc1234-dirty, 2026-11-12)")


@pytest.mark.parametrize("content", ["not json", "[]", '{"commit": ""}', '{"date": "2026-01-01"}',
                                     '{"commit": 5}'])
def test_broken_stamp_is_ignored(stamp_dir, monkeypatch, content):
    (stamp_dir / buildinfo.STAMP_NAME).write_text(content, encoding="utf-8")
    fake_git(monkeypatch, {"commit": "9f8e7d6", "date": "2026-02-03"})
    d = buildinfo.describe()
    assert d["source"] == "git" and d["commit"] == "9f8e7d6"


def test_git_fallback_when_no_stamp(stamp_dir, monkeypatch):
    fake_git(monkeypatch, {"commit": "9f8e7d6", "date": "2026-02-03", "status": ""})
    d = buildinfo.describe()
    assert d["source"] == "git"
    assert d["line"] == f"bili2nb {buildinfo.package_version()} (9f8e7d6, 2026-02-03)"


def test_git_fallback_marks_dirty(stamp_dir, monkeypatch):
    fake_git(monkeypatch, {"commit": "9f8e7d6", "date": "2026-02-03", "status": " M src/x.py"})
    assert "(9f8e7d6-dirty, 2026-02-03)" in buildinfo.describe()["line"]


def test_git_missing_gives_unknown_build_zh(stamp_dir, monkeypatch):
    def boom(*a, **k):
        raise FileNotFoundError("git")

    monkeypatch.setattr(buildinfo.subprocess, "run", boom)
    d = buildinfo.describe()
    assert d["source"] == "none" and d["commit"] is None
    assert d["line"] == f"bili2nb {buildinfo.package_version()} (未知构建)"


def test_git_timeout_never_fails(stamp_dir, monkeypatch):
    def slow(*a, **k):
        raise subprocess.TimeoutExpired("git", 3)

    monkeypatch.setattr(buildinfo.subprocess, "run", slow)
    assert buildinfo.describe()["source"] == "none"


def test_unknown_build_english(stamp_dir, monkeypatch, lang_en):
    fake_git(monkeypatch, {}, top=None)
    assert buildinfo.version_line() == f"bili2nb {buildinfo.package_version()} (unknown build)"


def test_git_of_some_other_repo_is_not_used(stamp_dir, monkeypatch, tmp_path):
    """Installed into a virtualenv that lives inside an unrelated repository: do not report its commit."""
    fake_git(monkeypatch, {"commit": "badbad0", "date": "2026-01-01"}, top=tmp_path / "other-repo")
    d = buildinfo.describe()
    assert d["source"] == "none" and d["commit"] is None


@pytest.mark.skipif(shutil.which("git") is None or not (REPO / ".git").exists(), reason="needs a git checkout")
def test_real_git_in_this_checkout():
    if (Path(buildinfo.__file__).parent / buildinfo.STAMP_NAME).exists():
        pytest.skip("a build stamp is present in this tree (built from a release zip)")
    d = buildinfo.describe()
    assert d["source"] == "git"
    head = subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=REPO, capture_output=True,
                          text=True, encoding="utf-8", errors="replace", check=True).stdout.strip()
    assert d["commit"] == head


def test_version_comes_from_installed_metadata(monkeypatch):
    monkeypatch.setattr(buildinfo.metadata, "version", lambda name: "9.8.7")
    assert buildinfo.package_version() == "9.8.7"

    def missing(name):
        raise buildinfo.metadata.PackageNotFoundError(name)

    monkeypatch.setattr(buildinfo.metadata, "version", missing)
    assert buildinfo.package_version() == "unknown"


def test_package_version_matches_pyproject():
    import tomllib

    declared = tomllib.loads((REPO / "pyproject.toml").read_text(encoding="utf-8"))["project"]["version"]
    assert buildinfo.package_version() == declared
    import bili2nb

    assert bili2nb.__version__ == declared


# ------------------------------------------------------------------ the command
def test_version_flag_prints_one_line_and_exits_0(stamp_dir):
    write_stamp(stamp_dir, commit="abc1234", date="2026-11-12", dirty=False)
    for flag in ("--version", "-V"):
        r = runner.invoke(cli.app, [flag])
        assert r.exit_code == 0, r.output
        assert r.output == f"bili2nb {buildinfo.package_version()} (abc1234, 2026-11-12)\n"


def test_version_does_not_route_to_import_or_touch_anything(stamp_dir, iso, monkeypatch):
    called = []
    monkeypatch.setattr(cli, "_make_importer", lambda: called.append("importer"))
    monkeypatch.setattr(cli, "_make_store", lambda: called.append("store"))
    monkeypatch.setattr(cli, "_require_tools_first", lambda *a, **k: called.append("tools"))
    before = sorted(p.name for p in iso.rglob("*"))
    r = runner.invoke(cli.app, ["--version"])
    assert r.exit_code == 0 and "No such option" not in r.output
    assert called == []
    assert sorted(p.name for p in iso.rglob("*")) == before  # no job db, no config, nothing created


def test_version_works_without_ffmpeg(stamp_dir, monkeypatch):
    monkeypatch.setattr(doctor.shutil, "which", lambda *a, **k: None)
    monkeypatch.setenv("PATH", "")
    r = runner.invoke(cli.app, ["--version"])
    assert r.exit_code == 0 and r.output.startswith("bili2nb ")


def test_version_in_english_and_chinese_unknown_build(stamp_dir, monkeypatch):
    fake_git(monkeypatch, {}, top=None)
    monkeypatch.setenv("BILI2NB_LANG", "en")
    assert "(unknown build)" in runner.invoke(cli.app, ["--version"]).output
    monkeypatch.setenv("BILI2NB_LANG", "zh")
    assert "(未知构建)" in runner.invoke(cli.app, ["--version"]).output


def test_help_lists_version_option():
    from tests.conftest import plain

    out = plain(runner.invoke(cli.app, ["--help"]).output)
    assert "--version" in out and "-V" in out


class _FakeImporter:
    calls: ClassVar[list] = []

    def run(self, url, **kw):
        _FakeImporter.calls.append((url, kw))
        return {"status": "completed", "notebook_url": "https://notebooklm.google.com/notebook/x",
                "reused": False, "source_count": 2, "job_id": "j1"}


def test_bare_url_and_options_still_route_to_import(iso, monkeypatch):
    _FakeImporter.calls = []
    monkeypatch.setattr(cli, "_make_importer", lambda: _FakeImporter())
    r = runner.invoke(cli.app, ["BV1VV4y1V7Pz", "--upload", "--json"])
    assert r.exit_code == 0, r.output
    assert _FakeImporter.calls[0][0] == "https://www.bilibili.com/video/BV1VV4y1V7Pz"
    r = runner.invoke(cli.app, ["--json", "--upload", "--keep-files", "BV1VV4y1V7Pz"])
    assert r.exit_code == 0 and _FakeImporter.calls[1][1]["keep_files"] is True


def test_subcommands_still_work(iso):
    r = runner.invoke(cli.app, ["doctor", "--json"])
    assert r.exit_code in (0, 13, 1)
    assert json.loads(r.output)["checks"]


# ------------------------------------------------------------------ doctor
def test_doctor_shows_the_same_line_text_and_json(iso, stamp_dir):
    write_stamp(stamp_dir, commit="abc1234", date="2026-11-12", dirty=False)
    line = f"bili2nb {buildinfo.package_version()} (abc1234, 2026-11-12)"
    c = {x["name"]: x for x in doctor.run_checks()["checks"]}
    assert c["bili2nb"]["status"] == "ok" and c["bili2nb"]["detail"] == line
    assert c["bili2nb"]["build"]["commit"] == "abc1234" and c["bili2nb"]["build"]["source"] == "stamp"
    r = runner.invoke(cli.app, ["doctor"])
    assert line in r.output
    r = runner.invoke(cli.app, ["doctor", "--json"])
    names = {x["name"]: x for x in json.loads(r.output)["checks"]}
    assert names["bili2nb"]["detail"] == line


def test_doctor_unknown_build_is_ok_not_a_warning(iso, stamp_dir, monkeypatch, lang_en):
    fake_git(monkeypatch, {}, top=None)
    c = {x["name"]: x for x in doctor.run_checks()["checks"]}
    assert c["bili2nb"]["status"] == "ok" and c["bili2nb"]["detail"].endswith("(unknown build)")
