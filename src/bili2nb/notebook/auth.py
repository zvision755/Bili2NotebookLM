"""Login delegation. Credentials stay in notebooklm-py's own profile dir (never in the project).

V1.2.1: the default login browser is the user's own SYSTEM browser (Chrome / Edge, detected from
well-known local paths - no network). Playwright's bundled Chromium (~170 MB download) is only used
when the user asks for it (`--browser chromium`) or explicitly agrees after no system browser was
found; we never download it silently. `--browser chrome|msedge` stay as explicit choices.

Login never destroys an existing good login: the SDK persists whatever Google cookies it saw at the
moment the app host showed a SID - even without `__Secure-1PSIDTS` - and would overwrite a working
`storage_state.json`. We snapshot that file first, validate the result (cookie NAMES only; values are
never read into messages or logs) and restore the snapshot unless the capture is complete.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import time
from collections.abc import Callable
from pathlib import Path

from bili2nb.errors import Bili2nbError

BROWSERS = ("chromium", "chrome", "msedge")
CHROMIUM_DOWNLOAD_MB = 170  # approximate; shown to the user before the one-time download
INSTALL_TIMEOUT_SEC = 1800
BACKUP_SUFFIX = ".bili2nb-bak"

# The SDK's own Tier-1 rule (notebooklm._auth.cookie_policy.MINIMUM_REQUIRED_COOKIES, 0.8.6).
# Imported when possible so we follow the SDK; this literal is only the fallback.
_FALLBACK_REQUIRED_COOKIES = frozenset({"SID", "__Secure-1PSIDTS"})

# Completing a capture that has SID but no __Secure-1PSIDTS. The SDK's heal is ONE
# `POST accounts.google.com/RotateCookies` made from the saved cookies; it only fires when SID and a
# secondary binding (OSID, or APISID+SAPISID) are already saved. Bounded: few tries, short gaps.
HEAL_ATTEMPTS = 3
HEAL_INTERVAL_SEC = 5.0
HEAL_BUDGET_SEC = 60.0
HEAL_CALL_TIMEOUT_SEC = 60
MAX_RECAPTURES = 1  # extra SDK login runs on the SAME browser profile when heal cannot apply

_PROBE = (
    "import os, sys\n"
    "from playwright.sync_api import sync_playwright\n"
    "with sync_playwright() as p:\n"
    "    path = p.chromium.executable_path\n"
    "    sys.stdout.write('PRESENT' if path and os.path.exists(path) else 'MISSING')\n"
)


def default_browser() -> str | None:
    """First installed system browser in this OS's preference order, or None (never Chromium)."""
    found = system_browsers()
    return found[0] if found else None


def _run(cmd, **kw) -> subprocess.CompletedProcess:
    """Single seam for subprocesses (tests replace it; nothing else here spawns processes)."""
    return subprocess.run(cmd, check=False, **kw)


def chromium_installed() -> bool:
    """Is Playwright's bundled Chromium already downloaded? (Probed in a child process.)"""
    try:
        r = _run([sys.executable, "-c", _PROBE], capture_output=True, text=True, encoding="utf-8",
                 errors="replace", timeout=60)
    except (OSError, subprocess.TimeoutExpired):
        return False
    return r.returncode == 0 and "PRESENT" in (r.stdout or "")


def _browser_executables() -> list[tuple[str, str]]:
    """(name, executable path) in PREFERENCE order. Same locations Playwright's `chrome` / `msedge`
    channels resolve, so "detected" really means "the login can launch it". Local checks only."""
    if sys.platform == "darwin":
        return [
            ("chrome", "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"),
            ("msedge", "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge"),
        ]
    if sys.platform.startswith("win"):
        roots = [os.environ.get(k) for k in ("LOCALAPPDATA", "ProgramFiles", "ProgramFiles(x86)")]
        out: list[tuple[str, str]] = []
        for name, parts in (
            ("msedge", ("Microsoft", "Edge", "Application", "msedge.exe")),
            ("chrome", ("Google", "Chrome", "Application", "chrome.exe")),
        ):
            out += [(name, os.path.join(r, *parts)) for r in roots if r]
        return out
    return [
        ("chrome", "/opt/google/chrome/chrome"),
        ("msedge", "/opt/microsoft/msedge/msedge"),
    ]


def system_browsers() -> list[str]:
    """Installed system browsers, best first (macOS/Linux: chrome, msedge; Windows: msedge, chrome)."""
    found: list[str] = []
    for name, path in _browser_executables():
        if name not in found and os.path.exists(path):
            found.append(name)
    return found


def _say(msg: str) -> None:
    print(msg, file=sys.stderr, flush=True)


def _alternatives() -> str:
    return "推荐：安装 Chrome 或 Edge 后重新运行 `bili2nb auth login`（会自动使用系统浏览器，无需下载内核）。"


def install_chromium() -> None:
    """One-time Chromium download with visible progress. Re-running resumes/retries safely."""
    _say(
        f"正在下载浏览器组件 Chromium（约 {CHROMIUM_DOWNLOAD_MB} MB，只下载一次）。\n"
        "它存放在 Playwright 的用户级缓存目录，不会改动你已有的 Chrome / Edge / Safari 及其设置。"
    )
    try:
        rc = _run([sys.executable, "-m", "playwright", "install", "chromium"],
                  timeout=INSTALL_TIMEOUT_SEC).returncode  # inherits the terminal: progress is shown
    except subprocess.TimeoutExpired:
        rc = -1
    if rc != 0:
        raise Bili2nbError(
            "AUTH_REQUIRED",
            "Chromium 下载失败（多半是网络问题）。可直接重新运行 `bili2nb auth login --browser chromium` 重试；"
            "若所在网络需要代理，请先设置环境变量 HTTPS_PROXY；" + _alternatives(),
            detail=f"playwright install chromium exit {rc}",
            extra={"reason": "browser_download_failed"},
        )


# ----------------------------------------------------------------- storage protection
def storage_path() -> Path:
    """The active profile's storage_state.json (same resolution as `bili2nb doctor`)."""
    from notebooklm import paths

    return paths.get_storage_path(os.environ.get("NOTEBOOKLM_PROFILE") or None)


def required_cookies() -> frozenset[str]:
    try:
        from notebooklm._auth.cookie_policy import MINIMUM_REQUIRED_COOKIES

        return frozenset(MINIMUM_REQUIRED_COOKIES)
    except (ImportError, AttributeError):  # private import; the literal is the 0.8.6 value
        return _FALLBACK_REQUIRED_COOKIES


def cookie_names(path: Path) -> set[str]:
    """Names of cookies with a non-empty value in a storage_state file. Values are never kept."""
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        rows = data.get("cookies", []) if isinstance(data, dict) else []
    except (OSError, ValueError):
        rows = []
    return {
        r["name"] for r in rows
        if isinstance(r, dict) and isinstance(r.get("name"), str)
        and isinstance(r.get("value"), str) and r["value"]
    }


def missing_cookies(path: Path) -> list[str]:
    """Names of required cookies absent (or empty) in a storage_state file."""
    return sorted(required_cookies() - cookie_names(path))


def can_heal(names: set[str]) -> bool:
    """Would the SDK's RotateCookies heal even fire? (SDK rule: SID + OSID, or SID + APISID + SAPISID.)

    Without these it declines BEFORE any network call, so retrying it is pointless.
    """
    if "SID" not in names:
        return False
    try:
        from notebooklm._auth.cookie_policy import _has_rotatable_secondary_binding

        return bool(_has_rotatable_secondary_binding(set(names)))
    except (ImportError, AttributeError):  # private import; same rule as SDK 0.8.6
        return "OSID" in names or {"APISID", "SAPISID"} <= names


def _chmod600(path: Path) -> None:
    try:
        os.chmod(path, 0o600)
    except OSError:  # Windows / odd filesystems: best effort
        pass


class StorageGuard:
    """Snapshot storage_state.json before a login; restore it unless the new capture is complete."""

    def __init__(self, path: Path):
        self.path = Path(path)
        self.backup = self.path.with_name(self.path.name + BACKUP_SUFFIX)
        self.existed = False

    def snapshot(self) -> None:
        # A backup left by a crashed earlier run is the last good state if the main file is bad.
        if self.backup.exists():
            if not self.path.exists() or missing_cookies(self.path):
                os.replace(self.backup, self.path)
                _chmod600(self.path)
            else:
                self.backup.unlink()
        self.existed = self.path.exists()
        if self.existed:
            shutil.copyfile(self.path, self.backup)
            _chmod600(self.backup)

    def restore(self) -> None:
        if self.existed:
            if self.backup.exists():
                os.replace(self.backup, self.path)  # atomic; keeps the original bytes
                _chmod600(self.path)
        elif self.path.exists():
            self.path.unlink()  # there was no login before; do not leave an unusable one

    def discard(self) -> None:
        self.backup.unlink(missing_ok=True)


def _incomplete_error(guard: StorageGuard, detail: str) -> Bili2nbError:
    kept = ("原有登录状态保持不变。" if guard.existed
            else "本次没有保存任何登录状态。")
    return Bili2nbError(
        "AUTH_REQUIRED",
        f"登录没有完成（{detail}），{kept}"
        "请重新运行 `bili2nb auth login`：登录后请让浏览器停在 NotebookLM 页面几秒、不要手动关闭窗口；"
        "若窗口自己关了，先退出所有 Chrome / Edge 窗口再试。" + _alternatives(),
        extra={"reason": "login_not_completed"},
    )


_sleep = time.sleep  # seams for tests
_monotonic = time.monotonic


def _heal_saved_state(path: Path) -> bool:
    """Bounded attempts to complete a saved capture via the SDK (`notebooklm auth refresh`).

    This goes online (Google RotateCookies). Output is captured and discarded: only fixed messages
    are shown, never anything the SDK printed.
    """
    cmd = [sys.executable, "-m", "notebooklm", "auth", "refresh", "--quiet"]
    deadline = _monotonic() + HEAL_BUDGET_SEC
    for i in range(1, HEAL_ATTEMPTS + 1):
        _say(f"正在补全登录凭据…（第 {i}/{HEAL_ATTEMPTS} 次）")
        try:
            _run(cmd, capture_output=True, text=True, timeout=HEAL_CALL_TIMEOUT_SEC)
        except (OSError, subprocess.TimeoutExpired):
            pass
        if not missing_cookies(path):
            return True
        if i == HEAL_ATTEMPTS or _monotonic() + HEAL_INTERVAL_SEC >= deadline:
            break
        _sleep(HEAL_INTERVAL_SEC)
    return False


def run_login(browser: str | None = None, timeout_sec: int = 300) -> None:
    """Run the SDK's interactive browser login. The USER signs in; we never see the cookies.

    `browser=None` means "the system browser"; with none installed this raises (it never downloads
    Chromium on its own - that needs `--browser chromium` or the consent in `login_with_fallback`).

    What the SDK saves is only a CANDIDATE until it has the required cookies. If __Secure-1PSIDTS is
    missing: run the SDK heal when it can apply; otherwise re-run the SDK login once on the same
    browser profile (it keeps the Google session). Only a still-incomplete result restores the
    snapshot of the previous login.
    """
    if browser is None:
        browser = default_browser()
        if browser is None:
            raise Bili2nbError(
                "AUTH_REQUIRED",
                f"没有找到 Chrome 或 Edge。请先安装其一；或明确指定 `--browser chromium` 下载 Playwright Chromium"
                f"（约 {CHROMIUM_DOWNLOAD_MB} MB）。",
                extra={"reason": "no_system_browser"},
            )
    if browser not in BROWSERS:
        raise Bili2nbError("INTERNAL", f"unsupported browser: {browser}")
    if browser == "chromium" and not chromium_installed():
        install_chromium()
    cmd = [
        sys.executable, "-m", "notebooklm", "login",
        "--browser", browser, "--browser-timeout", str(timeout_sec),
    ]
    guard = StorageGuard(storage_path())
    guard.snapshot()
    try:
        for attempt in range(MAX_RECAPTURES + 1):
            rc = _run(cmd).returncode  # inherits the terminal (interactive)
            if rc != 0:  # closed / launch failure / timeout: nothing to complete
                guard.restore()
                raise _incomplete_error(
                    guard, f"exit {rc}：浏览器没能启动、被关闭，或在 {timeout_sec} 秒内没有完成 Google 登录")
            missing = missing_cookies(guard.path)
            if not missing:
                break
            if can_heal(cookie_names(guard.path)) and _heal_saved_state(guard.path):
                break
            if attempt < MAX_RECAPTURES:
                _say("登录凭据还不完整；浏览器 profile 里已保留 Google 会话，正在用同一个浏览器再捕获一次…")
                continue
            guard.restore()
            raise _incomplete_error(guard, "没有拿到完整的登录 Cookie：缺少 " + "、".join(missing))
    except BaseException:  # incl. Ctrl-C: never leave a half-written login behind
        if missing_cookies(guard.path):
            guard.restore()  # no-op when already restored
        else:
            guard.discard()
        raise
    guard.discard()


def login_with_fallback(
    browser: str | None,
    *,
    interactive: bool,
    confirm: Callable[[str], bool],
    timeout_sec: int = 300,
) -> None:
    """Pick the login browser. Explicit choice wins; else the system browser; else ask (never silent)."""
    if browser is not None or default_browser() is not None:
        run_login(browser, timeout_sec=timeout_sec)
        return
    msg = (
        "没有找到系统浏览器（Chrome 或 Edge）。推荐先安装其中之一，然后重新运行 `bili2nb auth login`。\n"
        f"也可以明确同意下载 Playwright Chromium（约 {CHROMIUM_DOWNLOAD_MB} MB，只下载一次）。"
    )
    if not interactive:
        raise Bili2nbError(
            "AUTH_REQUIRED",
            msg.replace("\n", " ") + " 非交互模式不会自动下载；要下载请显式运行 "
            "`bili2nb auth login --browser chromium`。",
            extra={"reason": "no_system_browser"},
        )
    _say(msg)
    if not confirm(f"现在下载 Playwright Chromium（约 {CHROMIUM_DOWNLOAD_MB} MB）并用它登录？"):
        raise Bili2nbError(
            "AUTH_REQUIRED", "已取消。请安装 Chrome 或 Edge 后重新运行 `bili2nb auth login`。",
            extra={"reason": "no_system_browser"},
        )
    run_login("chromium", timeout_sec=timeout_sec)
