"""Login delegation. Credentials stay in notebooklm-py's own profile dir (never in the project).

V1.2.1: the default login browser is the user's own SYSTEM browser (Chrome / Edge, detected from
well-known local paths - no network). Playwright's bundled Chromium (~170 MB download) is only used
when the user asks for it (`--browser chromium`) or explicitly agrees after no system browser was
found; we never download it silently. `--browser chrome|msedge` stay as explicit choices.

Every login starts from a FRESH isolated browser profile. A persistent profile that still holds a
previous Google session makes the SDK see a SID at once, capture it within seconds and close the
window with an incomplete cookie set (verified on a real Mac: no `__Secure-1PSIDTS`; retries / heals
/ re-capture on that profile did not help, a brand-new profile worked first time). The old profile is
renamed aside (`browser_profile.bili2nb-old`), never deleted until the new login is verified.

Login also never destroys an existing good login: the SDK would overwrite a working
`storage_state.json` with whatever it captured. We snapshot that file first, validate the result
(cookie NAMES only; values are never read into messages or logs) and restore the snapshot unless the
capture is complete.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
from collections.abc import Callable
from pathlib import Path

from bili2nb.errors import Bili2nbError
from bili2nb.i18n import t

BROWSERS = ("chromium", "chrome", "msedge")
CHROMIUM_DOWNLOAD_MB = 170  # approximate; shown to the user before the one-time download
INSTALL_TIMEOUT_SEC = 1800
BACKUP_SUFFIX = ".bili2nb-bak"

# The SDK's own Tier-1 rule (notebooklm._auth.cookie_policy.MINIMUM_REQUIRED_COOKIES, 0.8.6).
# Imported when possible so we follow the SDK; this literal is only the fallback.
_FALLBACK_REQUIRED_COOKIES = frozenset({"SID", "__Secure-1PSIDTS"})

OLD_PROFILE_SUFFIX = ".bili2nb-old"  # the ONLY directory name we ever rename-to / delete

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


def _tee(cmd) -> subprocess.CompletedProcess:
    """Run `cmd` with stdin on the terminal; echo its output live AND keep it (stdout+stderr merged).

    The login child needs the terminal for stdin only; its output is plain lines, so piping it is safe.
    PYTHONUNBUFFERED keeps the live output as prompt as when it inherited the terminal.
    """
    env = dict(os.environ, PYTHONUNBUFFERED="1")
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, env=env)
    chunks: list[bytes] = []

    def pump() -> None:
        assert proc.stdout is not None
        for raw in iter(proc.stdout.readline, b""):
            chunks.append(raw)
            try:
                sys.stdout.write(raw.decode("utf-8", "replace"))
                sys.stdout.flush()
            except (OSError, ValueError):
                pass

    th = threading.Thread(target=pump, daemon=True)
    th.start()
    try:
        rc = proc.wait()
    except BaseException:  # Ctrl-C: do not leave the login browser process behind
        proc.kill()
        raise
    th.join(timeout=5)
    return subprocess.CompletedProcess(cmd, rc, b"".join(chunks).decode("utf-8", "replace"))


def _run(cmd, **kw) -> subprocess.CompletedProcess:
    """Single seam for subprocesses (tests replace it; nothing else here spawns processes)."""
    if kw.pop("tee", False):
        return _tee(cmd)
    return subprocess.run(cmd, check=False, **kw)


_sleep = time.sleep  # injectable pause between login retries (tests replace it)

# Chromium navigation errors that mean "the network path to Google failed". ERR_ABORTED is NOT one
# (a benign redirect race). Only the transient ones are retried automatically.
TRANSIENT_NET_CODES = frozenset({
    "ERR_CONNECTION_CLOSED", "ERR_CONNECTION_RESET", "ERR_EMPTY_RESPONSE",
    "ERR_NETWORK_CHANGED", "ERR_TIMED_OUT", "ERR_CONNECTION_TIMED_OUT",
})
NET_CODES = TRANSIENT_NET_CODES | frozenset({
    "ERR_CONNECTION_REFUSED", "ERR_NAME_NOT_RESOLVED", "ERR_INTERNET_DISCONNECTED",
    "ERR_PROXY_CONNECTION_FAILED", "ERR_TUNNEL_CONNECTION_FAILED", "ERR_SSL_PROTOCOL_ERROR",
})
LOGIN_RETRY_PAUSES = (2, 4)  # seconds before extra attempt 2 and 3
_NET_RE = re.compile(r"net::(ERR_[A-Z0-9_]+)(?:\s+at\s+(?:[a-z][a-z0-9+.-]*://)?([^/\s?#:]+))?", re.IGNORECASE)


def detect_network_failure(output: str | None) -> tuple[str, str | None] | None:
    """(code, host) of the first known network navigation failure in the child's output, else None.

    Only the code and the bare host are returned - never the path or query string.
    """
    for m in _NET_RE.finditer(output or ""):
        code = m.group(1).upper()
        if code in NET_CODES:
            return code, (m.group(2).lower() if m.group(2) else None)
    return None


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
    return t("推荐：安装 Chrome 或 Edge 后重新运行 `bili2nb auth login`（会自动使用系统浏览器，无需下载内核）。",
             "Recommended: install Chrome or Edge, then run `bili2nb auth login` again "
             "(it uses the system browser automatically; no browser download needed).")


def install_chromium() -> None:
    """One-time Chromium download with visible progress. Re-running resumes/retries safely."""
    _say(
        t(f"正在下载浏览器组件 Chromium（约 {CHROMIUM_DOWNLOAD_MB} MB，只下载一次）。\n"
          "它存放在 Playwright 的用户级缓存目录，不会改动你已有的 Chrome / Edge / Safari 及其设置。",
          f"Downloading the Chromium browser component (about {CHROMIUM_DOWNLOAD_MB} MB, one time only).\n"
          "It is stored in Playwright's per-user cache and does not touch your existing Chrome / Edge / Safari or their settings.")
    )
    try:
        rc = _run([sys.executable, "-m", "playwright", "install", "chromium"],
                  timeout=INSTALL_TIMEOUT_SEC).returncode  # inherits the terminal: progress is shown
    except subprocess.TimeoutExpired:
        rc = -1
    if rc != 0:
        raise Bili2nbError(
            "AUTH_REQUIRED",
            t("Chromium 下载失败（多半是网络问题）。可直接重新运行 `bili2nb auth login --browser chromium` 重试；"
              "若所在网络需要代理，请先设置环境变量 HTTPS_PROXY；",
              "The Chromium download failed (most likely a network problem). Run "
              "`bili2nb auth login --browser chromium` again to retry; "
              "if your network needs a proxy, set the HTTPS_PROXY environment variable first. ") + _alternatives(),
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


def browser_profile_dir() -> Path:
    """The SDK's isolated login browser profile for the active profile."""
    from notebooklm import paths

    return paths.get_browser_profile_dir(os.environ.get("NOTEBOOKLM_PROFILE") or None)


class ProfileSwap:
    """Give one login a fresh browser profile; keep the old one aside until the login is verified.

    Safety: we only ever rename/delete `<live>` (the SDK's own browser_profile, on failure) and
    `<live>.bili2nb-old` (our name). Both must be real directories, not symlinks, directly inside the
    resolved profile directory. Anything else - e.g. a user-made `browser_profile.old` - is never touched.
    """

    def __init__(self, live: Path):
        self.live = Path(live)
        self.old = self.live.with_name(self.live.name + OLD_PROFILE_SUFFIX)
        self.moved = False

    def _check(self) -> None:
        try:
            parent = self.live.parent.resolve()
            ok = self.old.name == self.live.name + OLD_PROFILE_SUFFIX and self.live.name not in ("", ".", "..")
            for p in (self.live, self.old):
                if p.is_symlink() or (p.exists() and not p.is_dir()) or p.parent.resolve() != parent:
                    ok = False
        except (OSError, RuntimeError):
            ok = False
        if not ok:
            raise Bili2nbError(
                "AUTH_REQUIRED",
                t("登录用的浏览器目录不是普通目录（是符号链接或位置异常），为安全起见没有改动任何东西。"
                  "请检查 ~/.notebooklm/profiles 下的 browser_profile，或联系维护者。",
                  "The browser folder used for sign-in is not a regular directory (a symlink or an odd location), "
                  "so nothing was changed, for safety. Check browser_profile under ~/.notebooklm/profiles, "
                  "or contact the maintainer."),
                extra={"reason": "unsafe_browser_profile"},
            )

    def _rmtree(self, p: Path) -> None:
        self._check()
        if p.exists():
            shutil.rmtree(p)

    def begin(self, *, login_ok: bool) -> None:
        """Recover a leftover from a crashed run, then move the current profile aside.

        Leftover rule: a `.bili2nb-old` exists only if an earlier run died before finishing. Put it
        back when the current `browser_profile` is missing or there is no complete login on disk
        (`login_ok` False); otherwise the earlier run did finish its login, so just drop it.
        """
        self._check()
        if self.old.exists():
            if not self.live.exists() or not login_ok:
                self._rmtree(self.live)
                self.old.rename(self.live)
            else:
                self._rmtree(self.old)
        if self.live.exists():
            self.live.rename(self.old)
            self.moved = True

    def restore(self) -> None:
        """Login failed: discard the half-made profile and bring the previous one back."""
        if not self.moved:
            return
        self._rmtree(self.live)
        self.old.rename(self.live)
        self.moved = False

    def commit(self) -> None:
        """Login verified: the previous profile is no longer needed."""
        if self.moved:
            self._rmtree(self.old)
            self.moved = False


def _network_error(guard: StorageGuard, code: str, host: str | None) -> Bili2nbError:
    where = host or "accounts.google.com"
    kept = (t("此前保存的登录状态保持不变。", "Your previous login is unchanged.") if guard.existed
            else t("没有保存任何登录状态。", "Nothing was saved."))
    return Bili2nbError(
        "AUTH_REQUIRED",
        t(f"浏览器已经正常打开，但连接 Google 登录主机 {where} 时网络失败了（{code}）。{kept}"
          "请检查：这台电脑能否在全新的/访客浏览器窗口里打开 https://accounts.google.com ；"
          "如果你用了代理或 VPN，它必须对所有程序生效（系统代理或 TUN 模式），"
          "只给浏览器装的扩展不行——登录窗口和 bili2nb 自己都是独立联网的。"
          "确认后重新运行 `bili2nb auth login`。",
          f"The browser opened fine, but the connection to Google's sign-in host {where} failed ({code}). {kept} "
          "Please check: can this computer open https://accounts.google.com in a fresh / guest browser window? "
          "If you use a proxy or VPN, it must cover all programs (system proxy or TUN mode), not just a "
          "browser extension - the login window and bili2nb itself each connect on their own. "
          "Then run `bili2nb auth login` again."),
        extra={"reason": "login_network_error", "net_code": code, "net_host": where},
    )


def _incomplete_error(guard: StorageGuard, detail: str) -> Bili2nbError:
    kept = (t("原有登录状态保持不变。", "Your previous login is unchanged.") if guard.existed
            else t("本次没有保存任何登录状态。", "No login was saved this time."))
    return Bili2nbError(
        "AUTH_REQUIRED",
        t(f"登录没有完成（{detail}），{kept}"
          "请重新运行 `bili2nb auth login`；登录页出现后请完成登录，并等待 NotebookLM 首页完整显示，"
          "不要手动关闭窗口。若窗口自己关了，先退出所有 Chrome / Edge 窗口再试。",
          f"Sign-in did not complete ({detail}). {kept} "
          "Run `bili2nb auth login` again; when the sign-in page appears, finish signing in and wait until the "
          "NotebookLM home page is fully shown, and do not close the window by hand. If the window closes by "
          "itself, quit all Chrome / Edge windows first and retry."),
        extra={"reason": "login_not_completed"},
    )


def run_login(browser: str | None = None, timeout_sec: int = 300) -> None:
    """Run the SDK's interactive browser login in a fresh profile. The USER signs in; we never see cookies.

    `browser=None` means "the system browser"; with none installed this raises (it never downloads
    Chromium on its own - that needs `--browser chromium` or the consent in `login_with_fallback`).

    Flow: snapshot storage_state.json -> move the old browser profile aside -> SDK login (fresh
    profile) -> require the SDK's cookie set -> commit (drop old profile + snapshot). Any failure
    (incomplete capture, closed browser, timeout, Ctrl-C) restores both the old login and old profile.
    """
    if browser is None:
        browser = default_browser()
        if browser is None:
            raise Bili2nbError(
                "AUTH_REQUIRED",
                t(f"没有找到 Chrome 或 Edge。请先安装其一；或明确指定 `--browser chromium` 下载 Playwright Chromium"
                  f"（约 {CHROMIUM_DOWNLOAD_MB} MB）。",
                  "Chrome or Edge was not found. Install one of them, or explicitly pass `--browser chromium` "
                  f"to download Playwright Chromium (about {CHROMIUM_DOWNLOAD_MB} MB)."),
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
    attempts = len(LOGIN_RETRY_PAUSES) + 1
    for n in range(1, attempts + 1):
        try:
            _login_attempt(cmd, timeout_sec)
            return
        except Bili2nbError as e:
            code = e.extra.get("net_code")
            if code not in TRANSIENT_NET_CODES or n == attempts:
                raise
            _say(t(f"到 Google 登录页的连接被中断了（{code}）。正在重试（{n + 1}/{attempts}）……",
                   f"The connection to Google's sign-in page was cut ({code}). Retrying ({n + 1}/{attempts})..."))
            _sleep(LOGIN_RETRY_PAUSES[n - 1])


def _login_attempt(cmd: list[str], timeout_sec: int) -> None:
    """One whole login attempt with its own storage snapshot and fresh profile (see run_login)."""
    guard = StorageGuard(storage_path())
    guard.snapshot()  # also recovers a storage backup left by a crashed run
    swap = ProfileSwap(browser_profile_dir())
    try:
        swap.begin(login_ok=not missing_cookies(guard.path))
        res = _run(cmd, tee=True)  # stdin = terminal (interactive); output shown live and captured
        rc = res.returncode
        if rc != 0:  # closed / launch failure / timeout / network failure
            net = detect_network_failure(getattr(res, "stdout", None))
            if net:
                raise _network_error(guard, *net)
            raise _incomplete_error(
                guard, t(f"exit {rc}：浏览器被关闭，或在 {timeout_sec} 秒内没有完成 Google 登录，或浏览器没能启动",
                      f"exit {rc}: the browser was closed, sign-in to Google was not finished within {timeout_sec} s, or the browser did not start"))
        missing = missing_cookies(guard.path)
        if missing:
            raise _incomplete_error(guard, t("没有拿到完整的登录 Cookie：缺少 " + "、".join(missing),
                                             "the login cookies are incomplete; missing: " + ", ".join(missing)))
    except BaseException:  # incl. Ctrl-C: never leave a half-made login or profile behind
        try:
            guard.restore()
        finally:
            swap.restore()
        raise
    guard.discard()
    swap.commit()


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
        t("没有找到系统浏览器（Chrome 或 Edge）。推荐先安装其中之一，然后重新运行 `bili2nb auth login`。\n"
          f"也可以明确同意下载 Playwright Chromium（约 {CHROMIUM_DOWNLOAD_MB} MB，只下载一次）。",
          "No system browser (Chrome or Edge) was found. Install one of them, then run `bili2nb auth login` again.\n"
          f"Or explicitly agree to download Playwright Chromium (about {CHROMIUM_DOWNLOAD_MB} MB, one time only).")
    )
    if not interactive:
        raise Bili2nbError(
            "AUTH_REQUIRED",
            msg.replace("\n", " ") + t(" 非交互模式不会自动下载；要下载请显式运行 "
                                      "`bili2nb auth login --browser chromium`。",
                                      " Non-interactive mode never downloads automatically; to download, run "
                                      "`bili2nb auth login --browser chromium` explicitly."),
            extra={"reason": "no_system_browser"},
        )
    _say(msg)
    if not confirm(t(f"现在下载 Playwright Chromium（约 {CHROMIUM_DOWNLOAD_MB} MB）并用它登录？",
                     f"Download Playwright Chromium (about {CHROMIUM_DOWNLOAD_MB} MB) and sign in with it now?")):
        raise Bili2nbError(
            "AUTH_REQUIRED", t("已取消。请安装 Chrome 或 Edge 后重新运行 `bili2nb auth login`。",
                           "Cancelled. Install Chrome or Edge, then run `bili2nb auth login` again."),
            extra={"reason": "no_system_browser"},
        )
    run_login("chromium", timeout_sec=timeout_sec)
