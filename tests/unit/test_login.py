"""V1.2.1 login: system browser by default (never a silent Chromium download); every login uses a
FRESH isolated browser profile (old one renamed aside, restored on failure); a failed or incomplete
login never overwrites an existing good storage_state.json.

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
NO_TS = {"cookies": [{"name": "SID", "value": "x"}]}  # what the SDK saved in the real failure: no PSIDTS


@pytest.fixture
def store(tmp_path, monkeypatch):
    path = tmp_path / "storage_state.json"
    monkeypatch.setattr(auth, "storage_path", lambda: path)
    return path


def _write(path, data):
    path.write_text(json.dumps(data), encoding="utf-8")
    os.chmod(path, 0o600)


@pytest.fixture(autouse=True)
def bp(tmp_path, monkeypatch):
    """The (fake) SDK browser profile: <tmp>/profiles/default/browser_profile."""
    live = tmp_path / "profiles" / "default" / "browser_profile"
    live.parent.mkdir(parents=True)
    monkeypatch.setattr(auth, "browser_profile_dir", lambda: live)
    return live


def _make_profile(path, marker):
    path.mkdir(parents=True, exist_ok=True)
    (path / "marker").write_text(marker, encoding="utf-8")


def _marker(path):
    return (path / "marker").read_text(encoding="utf-8") if (path / "marker").exists() else None


@pytest.fixture
def calls(monkeypatch, store, bp):
    """Record every subprocess. `effect()` simulates what an SDK login run does (default: a fresh
    browser profile appears and a complete login is saved)."""

    def good():
        assert _marker(bp) is None  # the SDK must be handed an EMPTY profile
        _make_profile(bp, "NEW")
        _write(store, GOOD)

    rec: dict = {"cmds": [], "rcs": [], "outs": [], "effect": good}

    def fake_run(cmd, **kw):
        rec["cmds"].append(list(cmd))
        if rec["effect"] and "login" in cmd:
            rec["effect"]()
        rc = rec["rcs"].pop(0) if rec["rcs"] else 0
        out = rec["outs"].pop(0) if rec["outs"] else ""
        return subprocess.CompletedProcess(cmd, rc, out)

    monkeypatch.setattr(auth, "_run", fake_run)
    monkeypatch.setattr(auth, "_sleep", lambda s: rec.setdefault("sleeps", []).append(s))
    return rec


def _is_install(cmd):
    return cmd[-4:] == ["-m", "playwright", "install", "chromium"]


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


# ----------------------------------------------------------------- fresh browser profile per login
def _old(bp):
    return bp.with_name(bp.name + auth.OLD_PROFILE_SUFFIX)


def test_login_runs_in_a_fresh_profile_and_drops_the_old_one_after_success(calls, store, bp):
    _make_profile(bp, "OLD-SESSION")
    _write(store, GOOD)
    auth.run_login("chrome")  # the default effect asserts the SDK saw an EMPTY profile
    assert _marker(bp) == "NEW" and not _old(bp).exists()


def test_failed_login_restores_old_profile_and_old_login(calls, store, bp):
    _make_profile(bp, "OLD-SESSION")
    _write(store, GOOD)
    before = store.read_bytes()

    def bad():
        _make_profile(bp, "HALF-MADE")
        _write(store, NO_TS)

    calls["effect"] = bad
    with pytest.raises(Bili2nbError) as ei:
        auth.run_login("chrome")
    assert _marker(bp) == "OLD-SESSION" and not _old(bp).exists() and store.read_bytes() == before
    assert "登录页出现后请完成登录" in ei.value.message and "原有登录状态保持不变" in ei.value.message


def test_closed_browser_restores_old_profile(calls, store, bp):
    _make_profile(bp, "OLD-SESSION")
    _write(store, GOOD)
    calls["rcs"] = [1]
    with pytest.raises(Bili2nbError):
        auth.run_login("chrome")
    assert _marker(bp) == "OLD-SESSION" and not _old(bp).exists()


def test_ctrl_c_restores_old_profile_and_login(monkeypatch, store, bp):
    _make_profile(bp, "OLD-SESSION")
    _write(store, GOOD)
    before = store.read_bytes()

    def interrupted(cmd, **kw):
        _make_profile(bp, "HALF-MADE")
        _write(store, NO_TS)
        raise KeyboardInterrupt

    monkeypatch.setattr(auth, "_run", interrupted)
    with pytest.raises(KeyboardInterrupt):
        auth.run_login("chrome")
    assert _marker(bp) == "OLD-SESSION" and not _old(bp).exists() and store.read_bytes() == before


def test_first_ever_login_has_no_old_profile_to_restore(calls, store, bp):
    calls["effect"] = lambda: (_make_profile(bp, "NEW"), _write(store, NO_TS))
    with pytest.raises(Bili2nbError):
        auth.run_login("chrome")
    assert not store.exists() and not _old(bp).exists()


def test_old_profile_name_collision_only_deletes_our_own_name(calls, store, bp):
    _make_profile(bp, "CURRENT")
    _make_profile(_old(bp), "STALE-OURS")
    _write(store, GOOD)  # a complete login exists, so the stale one is just dropped
    auth.run_login("chrome")
    assert _marker(bp) == "NEW" and not _old(bp).exists()


def test_leftover_old_profile_is_restored_when_current_is_missing(store, bp):
    _make_profile(_old(bp), "OLD-SESSION")  # crashed right after the rename
    swap = auth.ProfileSwap(bp)
    swap.begin(login_ok=True)
    assert swap.moved and _marker(_old(bp)) == "OLD-SESSION" and not bp.exists()  # restored, then moved aside again


def test_leftover_old_profile_is_restored_when_there_is_no_complete_login(store, bp):
    _make_profile(_old(bp), "OLD-SESSION")
    _make_profile(bp, "HALF-MADE")  # the crashed run's partial profile
    swap = auth.ProfileSwap(bp)
    swap.begin(login_ok=False)
    assert _marker(_old(bp)) == "OLD-SESSION" and not bp.exists()
    swap.restore()
    assert _marker(bp) == "OLD-SESSION" and not _old(bp).exists()


def test_leftover_old_profile_is_dropped_when_a_complete_login_exists(store, bp):
    _make_profile(_old(bp), "OLD-SESSION")
    _make_profile(bp, "FINISHED-LOGIN")
    swap = auth.ProfileSwap(bp)
    swap.begin(login_ok=True)
    assert _marker(_old(bp)) == "FINISHED-LOGIN"  # current moved aside as the new "old"; leftover gone


def test_user_made_directories_are_never_touched(calls, store, bp):
    mine = bp.with_name("browser_profile.old")  # the user renamed one by hand
    _make_profile(mine, "USERS-OWN")
    _make_profile(bp, "OLD-SESSION")
    _write(store, GOOD)
    for effect_ok in (True, False):
        if not effect_ok:
            calls["effect"] = lambda: (_make_profile(bp, "X"), _write(store, NO_TS))
            with pytest.raises(Bili2nbError):
                auth.run_login("chrome")
        else:
            auth.run_login("chrome")
        assert _marker(mine) == "USERS-OWN"


def test_symlinked_profile_is_refused_and_nothing_is_changed(calls, store, bp, tmp_path):
    outside = tmp_path / "elsewhere"
    _make_profile(outside, "PRECIOUS")
    try:
        bp.symlink_to(outside, target_is_directory=True)
    except (OSError, NotImplementedError):
        pytest.skip("symlinks unavailable")
    _write(store, GOOD)
    with pytest.raises(Bili2nbError) as ei:
        auth.run_login("chrome")
    assert ei.value.extra["reason"] == "unsafe_browser_profile" and not calls["cmds"]
    assert _marker(outside) == "PRECIOUS" and bp.is_symlink()


def test_symlinked_old_name_is_refused(calls, store, bp, tmp_path):
    outside = tmp_path / "elsewhere"
    _make_profile(outside, "PRECIOUS")
    try:
        _old(bp).symlink_to(outside, target_is_directory=True)
    except (OSError, NotImplementedError):
        pytest.skip("symlinks unavailable")
    with pytest.raises(Bili2nbError):
        auth.run_login("chrome")
    assert _marker(outside) == "PRECIOUS" and not calls["cmds"]


def test_profile_path_that_escapes_its_directory_is_refused(tmp_path):
    a, b = tmp_path / "x" / "a", tmp_path / "x" / "b"
    a.mkdir(parents=True)
    b.mkdir()
    swap = auth.ProfileSwap(a / "browser_profile")
    swap.old = b / ("browser_profile" + auth.OLD_PROFILE_SUFFIX)  # resolves into a different directory
    with pytest.raises(Bili2nbError) as ei:
        swap.begin(login_ok=True)
    assert ei.value.extra["reason"] == "unsafe_browser_profile"


def test_profile_swap_output_never_contains_cookie_values(calls, store, bp, capsys):
    secret = "SUPERSECRETVALUE123"
    _make_profile(bp, "OLD")
    calls["effect"] = lambda: (_make_profile(bp, "N"), _write(store, {"cookies": [{"name": "SID", "value": secret}]}))
    with pytest.raises(Bili2nbError) as ei:
        auth.run_login("chrome")
    out = capsys.readouterr()
    assert secret not in out.err + out.out + ei.value.message + (ei.value.detail or "")


# ----------------------------------------------------------------- network failure while navigating
def _net_out(code="ERR_CONNECTION_CLOSED", host="accounts.google.com"):
    return (
        f"Unexpected error: Page.goto: net::{code} at https://{host}/ServiceLogin?continue=https%3A%2F%2Fnotebook.google.com%2F\n"
        "Call log:\n  - navigating to \"https://accounts.google.com/ServiceLogin?x=1\"\n"
        "This may be a bug. Please report at https://github.com/teng-lin/notebooklm-py/issues\n"
    )


def test_detect_network_failure_code_and_host_only():
    assert auth.detect_network_failure(_net_out()) == ("ERR_CONNECTION_CLOSED", "accounts.google.com")
    assert auth.detect_network_failure("x net::ERR_NAME_NOT_RESOLVED y") == ("ERR_NAME_NOT_RESOLVED", None)
    assert auth.detect_network_failure("Page.goto: net::ERR_ABORTED at https://a.b/c") is None
    assert auth.detect_network_failure("") is None and auth.detect_network_failure(None) is None
    for c in ("ERR_CONNECTION_REFUSED", "ERR_PROXY_CONNECTION_FAILED", "ERR_TUNNEL_CONNECTION_FAILED",
              "ERR_SSL_PROTOCOL_ERROR", "ERR_INTERNET_DISCONNECTED", "ERR_EMPTY_RESPONSE",
              "ERR_NETWORK_CHANGED", "ERR_TIMED_OUT", "ERR_CONNECTION_TIMED_OUT", "ERR_CONNECTION_RESET"):
        assert auth.detect_network_failure(f"net::{c} at https://h.example/p") == (c, "h.example")


def test_transient_failure_then_success_retries_once(calls, store, bp, capsys):
    good = calls["effect"]
    n = {"i": 0}

    def eff():
        n["i"] += 1
        if n["i"] == 1:
            _make_profile(bp, "HALF")
        else:
            good()

    calls["effect"] = eff
    calls["rcs"] = [2, 0]
    calls["outs"] = [_net_out()]
    auth.run_login("chrome")
    assert len([c for c in calls["cmds"] if "login" in c]) == 2
    assert calls["sleeps"] == [2]
    assert "ERR_CONNECTION_CLOSED" in capsys.readouterr().err
    assert missing_ok(store) and _marker(bp) == "NEW"


def missing_ok(store):
    return not auth.missing_cookies(store)


def test_transient_three_times_gives_network_message_and_keeps_old_login(calls, store, bp):
    _write(store, GOOD)
    _make_profile(bp, "OLD")
    before = store.read_bytes()
    calls["effect"] = lambda: _make_profile(bp, "HALF")
    calls["rcs"] = [2, 2, 2]
    calls["outs"] = [_net_out()] * 3
    with pytest.raises(Bili2nbError) as ei:
        auth.run_login("chrome")
    e = ei.value
    assert e.code == "AUTH_REQUIRED" and e.extra["reason"] == "login_network_error"
    assert len([c for c in calls["cmds"] if "login" in c]) == 3 and calls["sleeps"] == [2, 4]
    assert "ERR_CONNECTION_CLOSED" in e.message and "accounts.google.com" in e.message
    assert "此前保存的登录状态保持不变" in e.message and "TUN" in e.message
    assert "安装 Chrome" not in e.message and "ServiceLogin" not in e.message and "continue=" not in e.message
    assert store.read_bytes() == before and _marker(bp) == "OLD"


def test_non_transient_network_code_no_retry(calls, store):
    calls["rcs"] = [2]
    calls["outs"] = [_net_out("ERR_CONNECTION_REFUSED", "accounts.google.com")]
    with pytest.raises(Bili2nbError) as ei:
        auth.run_login("chrome")
    assert len([c for c in calls["cmds"] if "login" in c]) == 1 and not calls.get("sleeps")
    assert ei.value.extra["net_code"] == "ERR_CONNECTION_REFUSED" and "ERR_CONNECTION_REFUSED" in ei.value.message


@pytest.mark.parametrize("out", ["", "Login timed out\n", "Page.goto: net::ERR_ABORTED at https://accounts.google.com/x\n"])
def test_user_caused_or_aborted_exit_no_retry_generic_message(calls, store, out):
    calls["rcs"] = [1]
    calls["outs"] = [out]
    with pytest.raises(Bili2nbError) as ei:
        auth.run_login("chrome")
    assert len([c for c in calls["cmds"] if "login" in c]) == 1 and not calls.get("sleeps")
    assert ei.value.extra["reason"] == "login_not_completed"
    assert "没有保存任何登录状态" in ei.value.message and "安装 Chrome" not in ei.value.message


def test_network_message_english_has_no_cjk_and_no_query(calls, store, lang_en):
    calls["rcs"] = [2]
    calls["outs"] = [_net_out("ERR_NAME_NOT_RESOLVED")]
    with pytest.raises(Bili2nbError) as ei:
        auth.run_login("chrome")
    m = ei.value.message
    assert not any("\u4e00" <= ch <= "\u9fff" for ch in m)
    assert "ERR_NAME_NOT_RESOLVED" in m and "accounts.google.com" in m and "continue=" not in m
    assert "install Chrome" not in m


def test_retry_line_english(calls, store, lang_en, capsys):
    calls["rcs"] = [2, 0]
    calls["outs"] = [_net_out()]
    auth.run_login("chrome")
    assert "Retrying (2/3)" in capsys.readouterr().err
