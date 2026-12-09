"""With BILI2NB_LANG=en no Chinese may reach the user (video titles supplied by the test excepted)."""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys

import pytest
from typer.testing import CliRunner

from bili2nb import cli
from bili2nb.errors import Bili2nbError
from bili2nb.i18n import has_cjk
from bili2nb.jobs.db import FAILED, JobStore
from tests.conftest import plain
from tests.unit.test_import_jobs import Env

runner = CliRunner()
TITLES = ("测试视频", "作者", "视频A", "视频B")  # supplied by the tests themselves, never translated


def assert_english(text: str):
    for title in TITLES:
        text = text.replace(title, "")
    found = re.findall("[一-鿿]+", text)
    assert not found, f"CJK in English output: {found[:3]}\n{text[:400]}"


@pytest.fixture(autouse=True)
def english(monkeypatch, tmp_path):
    monkeypatch.setenv("BILI2NB_LANG", "en")
    monkeypatch.setenv("BILI2NB_HOME", str(tmp_path / "home"))


def run(*args, **kw):
    r = runner.invoke(cli.app, list(args), **kw)
    return r, plain(r.output)


# ---------------------------------------------------------------- --help (resolved at import: fresh process)
HELP_CMDS = [[], ["import"], ["convert"], ["setup"], ["doctor"], ["auth"], ["auth", "login"], ["auth", "check"],
             ["status"], ["retry"], ["jobs"], ["clean"]]


@pytest.mark.parametrize("cmd", HELP_CMDS, ids=lambda c: " ".join(c) or "root")
def test_help_is_english_in_a_fresh_process(cmd, tmp_path):
    env = {**os.environ, "BILI2NB_LANG": "en", "BILI2NB_HOME": str(tmp_path / "h"), "NO_COLOR": "1",
           "COLUMNS": "200", "PYTHONUTF8": "1"}
    p = subprocess.run([sys.executable, "-I", "-m", "bili2nb", *cmd, "--help"], capture_output=True,
                       text=True, encoding="utf-8", env=env, timeout=60, check=False)
    assert p.returncode == 0, p.stderr
    assert "Usage" in p.stdout
    assert_english(p.stdout)


def test_help_in_chinese_keeps_todays_text(tmp_path):
    env = {**os.environ, "BILI2NB_LANG": "zh", "BILI2NB_HOME": str(tmp_path / "h"), "NO_COLOR": "1",
           "COLUMNS": "200", "PYTHONUTF8": "1"}
    p = subprocess.run([sys.executable, "-I", "-m", "bili2nb", "--help"], capture_output=True, text=True,
                       encoding="utf-8", env=env, timeout=60, check=False)
    assert "B站链接 或 BV号" in p.stdout and "分P" in p.stdout


# ---------------------------------------------------------------- doctor / setup / clean
def test_doctor_is_english():
    r, out = run("doctor")
    assert r.exit_code in (0, 1, 2) and "bili2nb doctor" in out and "Result:" in out
    assert_english(out)


def test_doctor_json_checks_are_english():
    r, out = run("doctor", "--json")
    assert_english(out)
    assert {"status", "checks"} <= set(json.loads(r.stdout))


def test_setup_no_login_is_english(tmp_path):
    r, out = run("setup", "--work-dir", str(tmp_path / "w"), "--no-login")
    assert r.exit_code == 0 and "Work directory:" in out
    assert_english(out)


def test_setup_interactive_prompts_are_english(tmp_path, monkeypatch):
    monkeypatch.setattr(cli, "_interactive_login", lambda *a, **k: None)
    r, out = run("setup", input=f"{tmp_path / 'w'}\nn\n")
    assert r.exit_code == 0 and "Work directory" in out and "sign in to Google" in out
    assert_english(out)


def _add_job(tmp, name, status, superseded=True):
    store = JobStore(tmp / "home" / "jobs.sqlite")
    j = store.create(video_key=f"BV_{name}", account_key="a", mode="auto", url="u", options={},
                     video_id=f"BV{name}", video_title=f"视频{name}")
    d = tmp / "home" / "output" / f"BV{name}" / "P01_x"
    d.mkdir(parents=True, exist_ok=True)
    (d / "audio.m4a").write_bytes(b"z" * 1000)
    store.update(j.job_id, status=status, superseded=superseded, output_dir=str(d.parent),
                 parts=[{"part": 1, "dir": str(d)}])
    return j.job_id


def test_clean_is_english(tmp_path):
    _add_job(tmp_path, "A", FAILED)
    r, out = run("clean")
    assert r.exit_code == 0 and "preview" in out
    assert_english(out)
    r, out = run("clean", "--yes")
    assert "Cleaned, freed" in out
    assert_english(out)
    r, out = run("clean")
    assert "No local files to clean." in out


def test_clean_unknown_job_error_is_english():
    r, out = run("clean", "nope")
    assert r.exit_code != 0 and "not found" in out
    assert_english(out)


# ---------------------------------------------------------------- convert / import (mocked pipeline)
def test_convert_summary_is_english(monkeypatch):
    from bili2nb import batch

    res = {"video_title": "测试视频", "part_count": 1, "output_dir": "/o", "warnings": ["w"],
           "parts": [{"part": 1, "audio": {"file": "a.m4a", "bytes": 10}, "visual": {
               "status": "ok", "pages": 3, "pdf_bytes": 20}}]}
    monkeypatch.setattr(batch, "convert_parts", lambda *a, **k: res)
    r, out = run("convert", "BV1VV4y1V7Pz")
    assert r.exit_code == 0 and "OK" in out
    assert_english(out)


def test_convert_invalid_input_error_is_english():
    r, out = run("convert", "https://example.com/x")
    assert r.exit_code == 10 and "INVALID_URL" in out
    assert_english(out)


def test_convert_bad_part_spec_error_with_hint_is_english():
    r, out = run("convert", "BV1VV4y1V7Pz", "--part", "0")
    assert r.exit_code == 10 and "Accepted forms" in out
    assert_english(out)
    r, out = run("convert", "BV1VV4y1V7Pz", "--part", "5-2")
    assert "backwards" in out
    assert_english(out)


class _Importer:
    def __init__(self, result=None, error=None):
        self.result, self.error = result, error

    def run(self, url, **kw):
        if self.error:
            raise self.error
        return self.result


def test_import_success_is_english(monkeypatch):
    res = {"status": "completed", "job_id": "j1", "stage": "done", "video_title": "测试视频",
           "notebook_url": "https://notebooklm.google.com/notebook/x", "reused": False, "source_count": 2,
           "mode": "auto", "warnings": ["w"], "cleanup": {"status": "done", "freed_bytes": 5},
           "audio_path": "/a", "pdf_path": "/p"}
    monkeypatch.setattr(cli, "_make_importer", lambda: _Importer(res))
    r, out = run("import", "BV1VV4y1V7Pz")
    assert r.exit_code == 0 and "COMPLETED" in out and "cloud verified" in out
    assert_english(out)


def test_import_failure_with_remedy_is_english(monkeypatch):
    from bili2nb.notebook import adapter

    err = adapter.map_sdk_error(adapter._sdk().AuthError("x"), default="UPLOAD_FAILED")
    err.extra["retry_hint"] = "bili2nb retry j1"
    monkeypatch.setattr(cli, "_make_importer", lambda: _Importer(error=err))
    r, out = run("import", "BV1VV4y1V7Pz")
    assert r.exit_code != 0 and "AUTH_REQUIRED" in out and "bili2nb auth login" in out
    assert_english(out)


def test_import_auth_required_remedy_is_english(monkeypatch):
    from bili2nb.notebook import auth

    monkeypatch.setattr(auth, "default_browser", lambda: None)
    with pytest.raises(Bili2nbError) as e:
        auth.login_with_fallback(None, interactive=False, confirm=lambda m: False)
    assert e.value.code == "AUTH_REQUIRED"
    assert "Chrome or Edge" in e.value.message and "bili2nb auth login" in e.value.message
    assert_english(e.value.message)


def test_real_importer_logs_warnings_and_errors_are_english(tmp_path):
    env = Env(tmp_path)
    res = env.run(audio_only=True)
    assert res["status"] == "completed"
    assert_english("\n".join(env.logs + res["warnings"]))
    assert any("Step 1/4" in line for line in env.logs)
    # a second run reuses the notebook and says so in English
    env.logs.clear()
    env.run(audio_only=True)
    assert any("already imported" in line for line in env.logs)
    assert_english("\n".join(env.logs))
    with pytest.raises(Bili2nbError) as e:
        env.importer().retry("missing")
    assert_english(e.value.message)


def test_chinese_stays_chinese(monkeypatch, tmp_path):
    monkeypatch.setenv("BILI2NB_LANG", "zh")
    env = Env(tmp_path)
    env.run(audio_only=True)
    assert any(has_cjk(line) for line in env.logs)


def test_json_keys_and_error_codes_do_not_depend_on_language(monkeypatch, tmp_path):
    out = {}
    for lang in ("en", "zh"):
        monkeypatch.setenv("BILI2NB_LANG", lang)
        r = runner.invoke(cli.app, ["convert", "https://example.com/x", "--json"])
        d = json.loads(r.stdout)
        out[lang] = (r.exit_code, d["status"], d["error_code"], sorted(d))
    assert out["en"] == out["zh"]

