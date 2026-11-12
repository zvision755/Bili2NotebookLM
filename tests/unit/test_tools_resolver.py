"""ffmpeg/ffprobe resolution: PATH first, then bili2nb's private tools directory (one resolver)."""

from __future__ import annotations

import os
import shutil
import stat

import pytest

from bili2nb import doctor
from bili2nb.bilibili import downloader
from bili2nb.media import audio, tools


def _fake(dirpath, *names):
    dirpath.mkdir(parents=True, exist_ok=True)
    for n in names:
        f = dirpath / (n + (".exe" if os.name == "nt" else ""))
        f.write_text("#!/bin/sh\necho 'fake 1.0'\n")
        f.chmod(f.stat().st_mode | stat.S_IXUSR)


@pytest.fixture
def priv(tmp_path, monkeypatch):
    d = tmp_path / "private-tools"
    monkeypatch.setenv("BILI2NB_TOOLS_DIR", str(d))
    return d


def test_default_tools_dir_is_under_the_users_home(monkeypatch, tmp_path):
    monkeypatch.delenv("BILI2NB_TOOLS_DIR", raising=False)
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    assert tools.tools_dir() == tmp_path / ".local" / "share" / "bili2nb" / "tools"


def test_path_wins_over_the_private_dir(priv, monkeypatch, tmp_path):
    _fake(priv, "ffmpeg", "ffprobe")
    monkeypatch.setattr(shutil, "which", lambda n, *a, **k: f"/usr/bin/{n}")
    assert tools.find_tool("ffmpeg") == ("/usr/bin/ffmpeg", "PATH")
    assert tools.ffmpeg_location() is None  # yt-dlp finds it on PATH by itself


def test_private_dir_is_the_fallback(priv, monkeypatch):
    _fake(priv, "ffmpeg", "ffprobe")
    monkeypatch.setattr(shutil, "which", lambda n, *a, **k: None)
    path, where = tools.find_tool("ffprobe")
    assert where == "private" and path.startswith(str(priv))
    assert tools.missing_tools() == []
    assert tools.ffmpeg_location() == str(priv)
    assert audio.require_tools() is None


def test_neither_place_means_missing(priv, monkeypatch):
    monkeypatch.setattr(shutil, "which", lambda n, *a, **k: None)
    assert tools.find_tool("ffmpeg") is None
    assert tools.missing_tools() == ["ffmpeg", "ffprobe"]
    assert tools.tool_path("ffmpeg") == "ffmpeg"  # bare name: fails the same way as before
    assert tools.ffmpeg_location() is None


def test_a_non_executable_file_in_the_private_dir_is_ignored(priv, monkeypatch):
    priv.mkdir(parents=True)
    (priv / "ffmpeg").write_text("x")
    (priv / "ffmpeg").chmod(0o644)
    monkeypatch.setattr(shutil, "which", lambda n, *a, **k: None)
    if os.name != "nt":
        assert tools.find_tool("ffmpeg") is None


def test_media_commands_run_the_resolved_path(priv, monkeypatch):
    _fake(priv, "ffmpeg", "ffprobe")
    monkeypatch.setattr(shutil, "which", lambda n, *a, **k: None)
    seen = {}

    def fake_run(cmd, **kw):
        seen["cmd"] = cmd
        import subprocess

        return subprocess.CompletedProcess(cmd, 0, "", "")

    monkeypatch.setattr(audio.subprocess, "run", fake_run)
    audio._run(["ffmpeg", "-version"], 5)
    assert seen["cmd"][0].startswith(str(priv)) and seen["cmd"][1:] == ["-version"]


def test_yt_dlp_is_told_where_a_private_ffmpeg_is(priv, monkeypatch):
    _fake(priv, "ffmpeg", "ffprobe")
    monkeypatch.setattr(shutil, "which", lambda n, *a, **k: None)
    assert downloader._opts()["ffmpeg_location"] == str(priv)
    monkeypatch.setattr(shutil, "which", lambda n, *a, **k: "/usr/bin/" + n)
    assert "ffmpeg_location" not in downloader._opts()


def test_doctor_says_which_copy_is_used(priv, monkeypatch, lang_en):
    _fake(priv, "ffmpeg", "ffprobe")
    monkeypatch.setattr(shutil, "which", lambda n, *a, **k: None)
    rows = {c["name"]: c for c in doctor._ffmpeg_checks()}
    assert rows["ffmpeg"]["status"] == "ok" and "private tools folder" in rows["ffmpeg"]["detail"]
    monkeypatch.setattr(shutil, "which", lambda n, *a, **k: "/opt/x/" + n)
    rows = {c["name"]: c for c in doctor._ffmpeg_checks()}
    assert "from PATH: /opt/x/ffmpeg" in rows["ffmpeg"]["detail"]


def test_doctor_hint_when_missing_is_per_os(priv, monkeypatch, lang_en):
    monkeypatch.setattr(shutil, "which", lambda n, *a, **k: None)
    monkeypatch.setattr("sys.platform", "darwin")
    row = next(c for c in doctor._ffmpeg_checks() if c["name"] == "ffmpeg")
    assert row["status"] == "fail" and "re-run the installer" in row["hint"] and "brew install ffmpeg" in row["hint"]
