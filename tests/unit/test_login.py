"""V1.2.1 login: system browser by default (never a silent Chromium download); a failed or
incomplete login never overwrites an existing good storage_state.json.

Nothing here starts a browser, touches the network or reads real Google credentials. Cookie files
are synthetic and live in tmp_path.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys

import pytest

from bili2nb import doctor
from bili2nb.errors import Bili2nbError
from bili2nb.notebook import auth

GOOD = {"cookies": [{"name": "SID", "value": "x"}, {"name": "__Secure-1PSIDTS", "value": "y"}]}
NO_TS = {"cookies": [{"name": "SID", "value": "x"}]}  # SID only: no secondary binding
# The real failure seen on a Mac: 5 cookies, no PSIDTS and no OSID/APISID/SAPISID.
REAL_FAIL = {"cookies": [{"name": n, "value": "v"} for n in ("OTZ", "SID", "__Secure-1PSID", "__Secure-3PSID", "HSID")]}
HEALABLE = {"cookies": [{"name": n, "value": "v"} for n in ("SID", "OSID", "__Secure-1PSID")]}  # binding, no PSIDTS


@pytest.fixture
def store(tmp_path, monkeypatch):
    path = tmp_path / "storage_state.json"
    monkeypatch.setattr(auth, "storage_path", lambda: path)
    return path


def _write(path, data):
    path.write_text(json.dumps(data), encoding="utf-8")
    os.chmod(path, 0o600)


@pytest.fixture(autouse=True)
def _no_sleep(monkeypatch):
    monkeypatch.setattr(auth, "_sleep", lambda s: None)


@pytest.fixture
def calls(monkeypatch, store):
    """Record every subprocess. `effect()` simulates what an SDK login run writes (default: a complete
    login); `heal_effect()` / `heal_rcs` simulate `notebooklm auth refresh` (the SDK heal)."""
    rec: dict = {"cmds": [], "rcs": [], "effect": lambda: _write(store, GOOD),
                 "heal_effect": None, "heal_rcs": []}

    def fake_run(cmd, **kw):
        rec["cmds"].append(list(cmd))
        if "refresh" in cmd:
            assert kw.get("capture_output") is True  # SDK output is never shown
            if rec["heal_effect"]:
                rec["heal_effect"]()
            return subprocess.CompletedProcess(cmd, rec["heal_rcs"].pop(0) if rec["heal_rcs"] else 0)
        if rec["effect"] and "login" in cmd:
            rec["effect"]()
        rc = rec["rcs"].pop(0) if rec["rcs"] else 0
        return subprocess.CompletedProcess(cmd, rc)

    monkeypatch.setattr(auth, "_run", fake_run)
    return rec


def _is_install(cmd):
    return cmd[-4:] == ["-m", "playwright", "install", "chromium"]


def _refresh_cmds(rec):
    return [c for c in rec["cmds"] if "refresh" in c]


def _login_cmds(rec):
    return [c for c in rec["cmds"] if "notebooklm" in c and "login" in c]


def _browser_of(cmd):
    return cmd[cmd.index("--browser") + 1]


def _fake_fs(monkeypatch, present):
    """Pretend exactly these executable paths exist."""
    monkeypatch.setattr(auth.os.path, "exists", lambda p: p in present)


# ----------------------------------------------------------------- detection
@pytest.mark.parametrize("plat, both, expected", [
    ("darwin", ["/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
                "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge"], ["chrome", "msedge"]),
    ("linux", ["/opt/google/chrome/chrome", "/opt/microsoft/msedge/msedge"], ["chrome", "msedge"]),
])
def test_detection_order_chrome_first_on_mac_and_linux(monkeypatch, plat, both, expected):
    monkeypatch.setattr(sys, "platform", plat)
    _fake_fs(monkeypatch, set(both))
    assert auth.system_browsers() == expected and auth.default_browser() == "chrome"
    _fake_fs(monkeypatch, {both[1]})
    assert auth.default_browser() == "msedge"


def test_detection_order_edge_first_on_windows(monkeypatch):
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setenv("LOCALAPPDATA", "L")
    monkeypatch.setenv("ProgramFiles", "P")
    monkeypatch.delenv("ProgramFiles(x86)", raising=False)
    edge = os.path.join("P", "Microsoft", "Edge", "Application", "msedge.exe")
    chrome = os.path.join("L", "Google", "Chrome", "Application", "chrome.exe")
    _fake_fs(monkeypatch, {edge, chrome})
    assert auth.system_browsers() == ["msedge", "chrome"]
    _fake_fs(monkeypatch, {chrome})
    assert auth.default_browser() == "chrome"


@pytest.mark.parametrize("plat", ["darwin", "win32", "linux"])
def test_no_system_browser_means_no_default(monkeypatch, plat):
    monkeypatch.setattr(sys, "platform", plat)
    _fake_fs(monkeypatch, set())
    assert auth.system_browsers() == [] and auth.default_browser() is None


# ----------------------------------------------------------------- browser selection
def test_default_login_uses_system_browser_and_never_probes_or_downloads_chromium(calls, monkeypatch):
    monkeypatch.setattr(auth, "default_browser", lambda: "msedge")
    monkeypatch.setattr(auth, "chromium_installed", lambda: pytest.fail("must not probe chromium"))
    auth.login_with_fallback(None, interactive=True, confirm=lambda m: pytest.fail("must not ask"))
    (cmd,) = _login_cmds(calls)
    assert _browser_of(cmd) == "msedge" and not any(_is_install(c) for c in calls["cmds"])


def test_explicit_system_browsers_are_passed_through(calls, monkeypatch):
    monkeypatch.setattr(auth, "chromium_installed", lambda: pytest.fail("must not probe chromium"))
    for b in ("chrome", "msedge"):
        calls["cmds"].clear()
        auth.run_login(b)
        assert _browser_of(_login_cmds(calls)[0]) == b


def test_explicit_chromium_downloads_when_missing_with_progress_and_size(calls, monkeypatch, capsys):
    state = {"installed": False}
    monkeypatch.setattr(auth, "chromium_installed", lambda: state["installed"])
    real = auth._run

    def run(cmd, **kw):
        if _is_install(cmd):
            state["installed"] = True
            assert "capture_output" not in kw and kw.get("timeout") == 1800  # visible, 30 min
        return real(cmd, **kw)

    monkeypatch.setattr(auth, "_run", run)
    auth.run_login("chromium")
    assert ["install" if _is_install(c) else "login" for c in calls["cmds"]] == ["install", "login"]
    assert "170" in capsys.readouterr().err


def test_chromium_download_failure_is_actionable_and_never_logs_in(calls, monkeypatch):
    monkeypatch.setattr(auth, "chromium_installed", lambda: False)
    calls["rcs"] = [1]
    with pytest.raises(Bili2nbError) as ei:
        auth.run_login("chromium")
    e = ei.value
    assert e.code == "AUTH_REQUIRED" and e.extra["reason"] == "browser_download_failed"
    assert "HTTPS_PROXY" in e.message and "Chrome" in e.message and not _login_cmds(calls)


def test_run_login_without_browser_and_none_installed_raises_without_downloading(calls, monkeypatch):
    monkeypatch.setattr(auth, "default_browser", lambda: None)
    with pytest.raises(Bili2nbError) as ei:
        auth.run_login(None)
    assert ei.value.extra["reason"] == "no_system_browser" and not calls["cmds"]


def test_no_system_browser_non_interactive_errors_and_never_downloads(calls, monkeypatch):
    monkeypatch.setattr(auth, "default_browser", lambda: None)
    with pytest.raises(Bili2nbError) as ei:
        auth.login_with_fallback(None, interactive=False, confirm=lambda m: pytest.fail("must not ask"))
    e = ei.value
    assert e.extra["reason"] == "no_system_browser" and "--browser chromium" in e.message
    assert not calls["cmds"]


def test_no_system_browser_interactive_asks_and_declining_downloads_nothing(calls, monkeypatch, capsys):
    monkeypatch.setattr(auth, "default_browser", lambda: None)
    asked = []
    with pytest.raises(Bili2nbError):
        auth.login_with_fallback(None, interactive=True, confirm=lambda m: asked.append(m) or False)
    assert len(asked) == 1 and "170" in asked[0] and not calls["cmds"]
    err = capsys.readouterr().err
    assert "Chrome" in err and "Edge" in err and "170" in err


def test_no_system_browser_interactive_consent_runs_chromium_path(calls, monkeypatch):
    monkeypatch.setattr(auth, "default_browser", lambda: None)
    state = {"installed": False}
    monkeypatch.setattr(auth, "chromium_installed", lambda: state["installed"])
    real = auth._run

    def run(cmd, **kw):
        if _is_install(cmd):
            state["installed"] = True
        return real(cmd, **kw)

    monkeypatch.setattr(auth, "_run", run)
    auth.login_with_fallback(None, interactive=True, confirm=lambda m: True)
    assert [("install" if _is_install(c) else _browser_of(c)) for c in calls["cmds"]] == ["install", "chromium"]


def test_unknown_browser_is_rejected(calls):
    with pytest.raises(Bili2nbError) as ei:
        auth.run_login("firefox")
    assert ei.value.code == "INTERNAL" and not calls["cmds"]


def test_login_timeout_is_forwarded(calls):
    auth.run_login("chrome", timeout_sec=123)
    assert _login_cmds(calls)[0][_login_cmds(calls)[0].index("--browser-timeout") + 1] == "123"


# ----------------------------------------------------------------- storage protection
def test_required_cookies_follow_the_sdk_rule():
    assert auth.required_cookies() == {"SID", "__Secure-1PSIDTS"}


def test_incomplete_capture_restores_the_previous_good_login(calls, store):
    _write(store, GOOD)
    before = store.read_bytes()
    calls["effect"] = lambda: _write(store, NO_TS)  # what the SDK did in the real failure
    with pytest.raises(Bili2nbError) as ei:
        auth.run_login("chrome")
    e = ei.value
    assert e.code == "AUTH_REQUIRED" and e.extra["reason"] == "login_not_completed"
    assert "原有登录状态保持不变" in e.message and "__Secure-1PSIDTS" in e.message
    assert "bili2nb auth login" in e.message
    assert store.read_bytes() == before
    assert oct(store.stat().st_mode & 0o777) == oct(0o600) if os.name != "nt" else True
    assert not store.with_name(store.name + auth.BACKUP_SUFFIX).exists()


def test_nonzero_exit_keeps_previous_login_even_if_file_was_touched(calls, store):
    _write(store, GOOD)
    before = store.read_bytes()
    calls["effect"] = lambda: _write(store, {"cookies": []})
    calls["rcs"] = [1]  # browser closed before login finished
    with pytest.raises(Bili2nbError) as ei:
        auth.run_login("chrome")
    assert "原有登录状态保持不变" in ei.value.message and store.read_bytes() == before


def test_first_login_that_is_incomplete_leaves_no_file(calls, store):
    calls["effect"] = lambda: _write(store, NO_TS)
    with pytest.raises(Bili2nbError) as ei:
        auth.run_login("chrome")
    assert not store.exists() and "没有保存任何登录状态" in ei.value.message


def test_complete_capture_replaces_state_and_removes_backup(calls, store):
    _write(store, NO_TS)
    calls["effect"] = lambda: _write(store, GOOD)
    auth.run_login("chrome")
    assert missing_none(store) and not store.with_name(store.name + auth.BACKUP_SUFFIX).exists()


def missing_none(path):
    return auth.missing_cookies(path) == []


def test_ctrl_c_during_login_restores_previous_login(monkeypatch, store):
    _write(store, GOOD)
    before = store.read_bytes()

    def interrupted(cmd, **kw):
        _write(store, NO_TS)
        raise KeyboardInterrupt

    monkeypatch.setattr(auth, "_run", interrupted)
    with pytest.raises(KeyboardInterrupt):
        auth.run_login("chrome")
    assert store.read_bytes() == before


def test_stale_backup_from_a_crashed_run_is_recovered(store):
    backup = store.with_name(store.name + auth.BACKUP_SUFFIX)
    _write(backup, GOOD)
    _write(store, NO_TS)  # the bad file the crash left behind
    guard = auth.StorageGuard(store)
    guard.snapshot()
    assert auth.missing_cookies(store) == [] and guard.existed


def test_messages_and_errors_never_contain_cookie_values(calls, store):
    secret = "SUPERSECRETVALUE123"
    calls["effect"] = lambda: _write(store, {"cookies": [{"name": "SID", "value": secret}]})
    with pytest.raises(Bili2nbError) as ei:
        auth.run_login("chrome")
    e = ei.value
    assert secret not in e.message and secret not in (e.detail or "") and secret not in json.dumps(e.extra)


def test_unreadable_or_garbage_state_counts_as_incomplete(store):
    assert auth.missing_cookies(store) == ["SID", "__Secure-1PSIDTS"]
    store.write_text("not json", encoding="utf-8")
    assert auth.missing_cookies(store) == ["SID", "__Secure-1PSIDTS"]
    _write(store, {"cookies": [{"name": "SID", "value": ""}, {"name": "__Secure-1PSIDTS", "value": "y"}]})
    assert auth.missing_cookies(store) == ["SID"]


# ----------------------------------------------------------------- doctor
def test_doctor_reports_detected_system_browser(monkeypatch):
    monkeypatch.setattr(auth, "system_browsers", lambda: ["chrome", "msedge"])
    monkeypatch.setattr(auth, "chromium_installed", lambda: pytest.fail("doctor must not probe chromium"))
    c = next(c for c in doctor.run_checks()["checks"] if c["name"] == "login-browser")
    assert c["status"] == "ok" and "chrome" in c["detail"] and "Chromium" not in c["detail"]


def test_doctor_warns_only_when_no_system_browser(monkeypatch):
    monkeypatch.setattr(auth, "system_browsers", list)
    c = next(c for c in doctor.run_checks()["checks"] if c["name"] == "login-browser")
    assert c["status"] == "warn" and "Chrome" in c["detail"] and "170" in c["hint"]


# ----------------------------------------------------------------- candidate -> heal / recapture
def test_can_heal_follows_the_sdk_precondition():
    assert auth.can_heal({"SID", "OSID"}) and auth.can_heal({"SID", "APISID", "SAPISID"})
    assert not auth.can_heal({"SID"}) and not auth.can_heal({"OSID"})
    assert not auth.can_heal({"OTZ", "SID", "__Secure-1PSID", "__Secure-3PSID", "HSID"})  # the real capture


def test_heal_success_commits_the_new_state(calls, store, capsys):
    _write(store, GOOD)
    calls["effect"] = lambda: _write(store, HEALABLE)  # SDK saved SID + binding, no PSIDTS
    calls["heal_effect"] = lambda: _write(store, GOOD)  # RotateCookies minted it
    auth.run_login("chrome")
    assert auth.missing_cookies(store) == [] and len(_login_cmds(calls)) == 1 and len(_refresh_cmds(calls)) == 1
    assert "正在补全登录凭据" in capsys.readouterr().err
    assert not store.with_name(store.name + auth.BACKUP_SUFFIX).exists()


def test_heal_is_retried_a_bounded_number_of_times_then_old_state_is_restored(calls, store):
    _write(store, GOOD)
    before = store.read_bytes()
    calls["effect"] = lambda: _write(store, HEALABLE)
    calls["heal_rcs"] = [1, 1, 1, 1, 1]
    with pytest.raises(Bili2nbError) as ei:
        auth.run_login("chrome")
    assert len(_refresh_cmds(calls)) == auth.HEAL_ATTEMPTS * (auth.MAX_RECAPTURES + 1)
    assert "原有登录状态保持不变" in ei.value.message and store.read_bytes() == before


def test_heal_succeeding_on_a_later_attempt(calls, store):
    calls["effect"] = lambda: _write(store, HEALABLE)
    n = {"i": 0}

    def heal():
        n["i"] += 1
        if n["i"] == 3:
            _write(store, GOOD)

    calls["heal_effect"] = heal
    auth.run_login("chrome")
    assert len(_refresh_cmds(calls)) == 3 and auth.missing_cookies(store) == []


def test_heal_total_time_is_bounded(calls, store, monkeypatch):
    clock = {"t": 0.0}
    monkeypatch.setattr(auth, "_monotonic", lambda: clock["t"])
    monkeypatch.setattr(auth, "_sleep", lambda s: clock.__setitem__("t", clock["t"] + 100))
    calls["effect"] = lambda: _write(store, HEALABLE)
    with pytest.raises(Bili2nbError):
        auth.run_login("chrome")
    assert len(_refresh_cmds(calls)) < auth.HEAL_ATTEMPTS * (auth.MAX_RECAPTURES + 1)


def test_unhealable_capture_is_recaptured_once_without_pointless_heal(calls, store, capsys):
    """The real failure: SID but no OSID/APISID -> the SDK heal would decline offline, so don't call it."""
    runs = {"n": 0}

    def effect():
        runs["n"] += 1
        _write(store, REAL_FAIL if runs["n"] == 1 else GOOD)  # 2nd run reuses the browser session

    calls["effect"] = effect
    auth.run_login("chrome")
    assert len(_login_cmds(calls)) == 2 and not _refresh_cmds(calls)
    assert auth.missing_cookies(store) == [] and "再捕获一次" in capsys.readouterr().err


def test_recapture_is_bounded_and_old_state_is_restored(calls, store):
    _write(store, GOOD)
    before = store.read_bytes()
    calls["effect"] = lambda: _write(store, REAL_FAIL)
    with pytest.raises(Bili2nbError) as ei:
        auth.run_login("chrome")
    assert len(_login_cmds(calls)) == auth.MAX_RECAPTURES + 1 and not _refresh_cmds(calls)
    assert store.read_bytes() == before and "__Secure-1PSIDTS" in ei.value.message


def test_first_login_heal_failure_leaves_no_incomplete_file(calls, store):
    calls["effect"] = lambda: _write(store, HEALABLE)
    with pytest.raises(Bili2nbError) as ei:
        auth.run_login("chrome")
    assert not store.exists() and "没有保存任何登录状态" in ei.value.message


def test_closed_browser_is_not_recaptured(calls, store):
    _write(store, GOOD)
    calls["rcs"] = [1]
    with pytest.raises(Bili2nbError):
        auth.run_login("chrome")
    assert len(_login_cmds(calls)) == 1


def test_heal_and_recapture_output_never_contains_cookie_values(calls, store, capsys):
    secret = "SUPERSECRETVALUE123"
    secret_state = {"cookies": [{"name": "SID", "value": secret}, {"name": "OSID", "value": secret}]}
    calls["effect"] = lambda: _write(store, secret_state)
    with pytest.raises(Bili2nbError) as ei:
        auth.run_login("chrome")
    out = capsys.readouterr()
    assert secret not in out.err + out.out + ei.value.message + (ei.value.detail or "")
