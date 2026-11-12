"""A missing ffmpeg/ffprobe is reported FIRST: before setup, the login pre-check/offer and job creation."""

from __future__ import annotations

import json
import shutil
import sys

import pytest
from typer.testing import CliRunner

from bili2nb import cli
from bili2nb.media import audio

runner = CliRunner()
URL = "https://www.bilibili.com/video/BV1VV4y1V7Pz"

COMMANDS = [["import", URL], [URL], ["convert", URL], ["retry", "job123"]]


@pytest.fixture
def nothing_else_may_run(monkeypatch):
    """ffmpeg is missing, and any step that comes after the tool check fails the test."""
    monkeypatch.setattr(shutil, "which", lambda n, *a, **k: None)

    def boom(*a, **k):
        pytest.fail("ran before the ffmpeg/ffprobe check")

    for name in ("_ensure_setup", "_make_importer", "_interactive_login", "_run_setup_wizard", "_make_store"):
        monkeypatch.setattr(cli, name, boom)
    from bili2nb import batch

    monkeypatch.setattr(batch, "convert_parts", boom)
    monkeypatch.setattr(cli.typer, "confirm", boom)


@pytest.mark.parametrize("argv", COMMANDS, ids=["import", "bare-url", "convert", "retry"])
def test_missing_tools_fail_first_with_tool_missing(nothing_else_may_run, argv):
    r = runner.invoke(cli.app, argv)
    assert r.exit_code == 13, r.output
    assert "[TOOL_MISSING]" in r.output and "缺少系统工具: ffmpeg, ffprobe" in r.output


@pytest.mark.parametrize("argv", COMMANDS, ids=["import", "bare-url", "convert", "retry"])
def test_missing_tools_json_has_the_error_code(nothing_else_may_run, argv):
    r = runner.invoke(cli.app, [*argv, "--json"])
    assert r.exit_code == 13
    out = json.loads(r.stdout.strip().splitlines()[-1])
    assert out["status"] == "failed" and out["error_code"] == "TOOL_MISSING"


def test_tools_present_lets_the_command_continue(monkeypatch):
    monkeypatch.setattr(shutil, "which", lambda n, *a, **k: "/usr/bin/" + n)
    called = []
    monkeypatch.setattr(cli, "_ensure_setup", lambda interactive: called.append("setup"))

    class Imp:
        def run(self, *a, **k):
            called.append("run")
            return {"status": "ready", "job_id": "j", "stage": "done", "video_title": "t"}

    monkeypatch.setattr(cli, "_make_importer", lambda: Imp())
    r = runner.invoke(cli.app, ["import", URL, "--json"])
    assert r.exit_code == 0, r.output
    assert called == ["setup", "run"]


@pytest.mark.parametrize(("plat", "zh", "en"), [
    ("darwin", ["重新运行安装器", "install.command", "无需 Homebrew", "brew install ffmpeg"],
     ["re-run the installer", "install.command", "no Homebrew needed", "brew install ffmpeg"]),
    ("win32", ["winget install ffmpeg", "重新打开终端"], ["winget install ffmpeg", "reopen the terminal"]),
    ("linux", ["apt install ffmpeg", "sh install.sh"], ["apt install ffmpeg", "sh install.sh"]),
])
def test_remedy_text_per_os_in_both_languages(monkeypatch, plat, zh, en):
    monkeypatch.setattr(sys, "platform", plat)
    monkeypatch.setattr(shutil, "which", lambda n, *a, **k: None)
    for lang, needles in (("zh", zh), ("en", en)):
        monkeypatch.setenv("BILI2NB_LANG", lang)
        with pytest.raises(Exception) as e:
            audio.require_tools()
        msg = e.value.message
        assert msg.startswith("缺少系统工具: ffmpeg, ffprobe。" if lang == "zh" else "Missing system tool(s): ffmpeg, ffprobe. ")
        for n in needles:
            assert n in msg, (plat, lang, n, msg)
