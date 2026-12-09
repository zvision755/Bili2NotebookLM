"""The CI smoke script itself must be able to FAIL (a check that cannot fail proves nothing)."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest

from bili2nb import upload_support

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "ci_smoke.py"
CMD = [sys.executable, "-m", "bili2nb"]

#: The full smoke expectations (SDK checks, AUTH_REQUIRED) only hold where the optional upload components are installed.
needs_upload = pytest.mark.skipif(not upload_support.available(),
                                  reason="this environment has no upload components (core-only)")


@pytest.fixture(scope="module")
def smoke():
    spec = importlib.util.spec_from_file_location("ci_smoke", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_smoke_passes_against_the_dev_environment(smoke):
    # a full environment gets the full expectations, a core-only one (CI job `core-only`) the core-only ones
    assert smoke.run(CMD, core_only=not upload_support.available()) == []


@needs_upload
def test_wrong_expected_exit_code_is_reported_as_a_failure(smoke):
    problems = smoke.run(CMD, expect_auth_exit=21)  # deliberately wrong: real code is 20
    assert problems and any("exit" in p.lower() and "20" in p for p in problems)


@needs_upload
def test_cli_exit_code_of_the_script_is_nonzero_on_failure(smoke, capsys):
    assert smoke.main(["--cmd", " ".join(CMD), "--expect-auth-exit", "21"]) == 1
    assert smoke.main(["--cmd", " ".join(CMD)]) == 0


def test_stdout_pollution_is_detected(smoke):
    assert smoke.parse_json_stdout("x", "{\"a\": 1}\n") == {"a": 1}
    for bad in ("progress...\n{\"a\": 1}\n", "{\"a\": 1}\nextra\n", "", "not json\n", "[1]\n{\"a\":1}\n"):
        with pytest.raises(smoke.SmokeFailure):
            smoke.parse_json_stdout("x", bad)


def test_credential_like_text_in_output_is_detected(smoke):
    for leak in ("SAPISID=abc", "Set-Cookie: x", "__Secure-1PSID=zzz", "ya29.token", "Cookie: a=b"):
        with pytest.raises(smoke.SmokeFailure):
            smoke.assert_no_secrets("cmd", leak)
    smoke.assert_no_secrets("cmd", "AUTH_REQUIRED 需要重新登录")


def test_required_doctor_checks_must_be_ok_but_login_may_warn(smoke):
    ok = {"status": "warn", "checks": [{"name": n, "status": "ok"} for n in smoke.REQUIRED_DOCTOR_OK]
          + [{"name": "google-login", "status": "warn"}, {"name": "login-browser", "status": "warn"}]}
    assert smoke.doctor_problems(ok) == []
    broken = {"status": "warn", "checks": [dict(c) for c in ok["checks"]]}
    broken["checks"][0]["status"] = "warn"
    assert smoke.doctor_problems(broken)
    missing = {"status": "ok", "checks": ok["checks"][1:]}
    assert smoke.doctor_problems(missing)


def test_bare_python_in_cmd_means_the_interpreter_running_the_script(smoke):
    """Live CI failure (Windows): a bare `python` was resolved to the runner's system Python, which
    does not have bili2nb installed. `python` must mean sys.executable (the uv venv interpreter)."""
    assert smoke.resolve_cmd(["python", "-m", "bili2nb"]) == [sys.executable, "-m", "bili2nb"]
    assert smoke.resolve_cmd(["python3", "-m", "bili2nb"]) == [sys.executable, "-m", "bili2nb"]
    assert smoke.resolve_cmd(["bili2nb"]) == ["bili2nb"]  # a launcher is resolved through PATH
    assert smoke.resolve_cmd(["/abs/python", "-m", "x"]) == ["/abs/python", "-m", "x"]  # explicit path kept


# ------------------------------------------------------------------ core-only (the DEFAULT install, no upload components)
#: Starts bili2nb in an interpreter where the optional upload components cannot be imported or found (the same trick as
#: tests/unit/test_optional_upload.py), i.e. what a default `uv tool install .` gives.
CORE_ONLY_CMD = [sys.executable, "-c",
                 ("import sys; sys.modules['notebooklm'] = None; sys.modules['playwright'] = None; "
                  "from bili2nb.cli import app; app()")]


def test_core_only_smoke_passes_without_the_upload_components(smoke):
    assert smoke.run(CORE_ONLY_CMD, core_only=True) == []
    assert smoke.main(["--cmd", f'"{sys.executable}" -c "{CORE_ONLY_CMD[2]}"', "--core-only"]) == 0


def test_split_command_strips_the_quotes_windows_leaves_in_place(smoke):
    code = "import sys; sys.modules['x'] = None; print(1)"
    text = r'"C:\Program Files\Python312\python.exe" -c "' + code + '" --flag'
    assert smoke.split_command(text, windows=True) == [r"C:\Program Files\Python312\python.exe", "-c", code, "--flag"]
    assert smoke.split_command(r"C:\Python\python.exe -m bili2nb", windows=True) == [r"C:\Python\python.exe", "-m", "bili2nb"]
    assert smoke.split_command('"/usr/bin/my python" -c "print(1)"', windows=False) == ["/usr/bin/my python", "-c", "print(1)"]
    assert smoke.split_command("bili2nb", windows=True) == ["bili2nb"]


def test_core_only_smoke_cannot_pass_when_the_upload_components_are_installed(smoke):
    """The check must be able to FAIL: a full environment answers `auth check` with AUTH_REQUIRED (20), not 32."""
    if not upload_support.available():
        pytest.skip("this environment itself is core-only")
    problems = smoke.run(CMD, core_only=True)
    assert problems and any("auth check" in p and "32" in p for p in problems)


def test_the_full_smoke_cannot_pass_on_a_core_only_install(smoke):
    problems = smoke.run(CORE_ONLY_CMD)  # full expectations (SDK checks, AUTH_REQUIRED) against an install without them
    assert any("notebooklm-py" in p for p in problems) and any("auth check" in p for p in problems)


def test_core_only_doctor_requires_the_upload_components_check_not_the_sdk_checks(smoke):
    checks = [{"name": n, "status": "ok"} for n in smoke.REQUIRED_DOCTOR_OK_CORE]
    assert smoke.doctor_problems({"checks": checks}, core_only=True) == []
    assert "notebooklm-py" not in smoke.REQUIRED_DOCTOR_OK_CORE and "sdk-compat" not in smoke.REQUIRED_DOCTOR_OK_CORE
    assert smoke.doctor_problems({"checks": checks[1:]}, core_only=True)  # a missing required check is a problem
    assert smoke.doctor_problems({"checks": checks}, core_only=False)  # the full run wants the SDK checks
