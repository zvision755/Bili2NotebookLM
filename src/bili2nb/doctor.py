"""`bili2nb doctor`: read-only environment check with a fix hint for every problem.

Nothing here changes anything or touches the network unless `online=True` (which makes one
real, read-only NotebookLM call).
"""

from __future__ import annotations

import os
import platform
import shutil
import subprocess
import sys
import tempfile
from importlib import metadata
from pathlib import Path

from bili2nb import config, upload_support
from bili2nb.i18n import t
from bili2nb.media import audio, pdf, tools
from bili2nb.notebook import auth, sdk_compat

MIN_PYTHON = (3, 11)
EXPECTED_NOTEBOOKLM_PY = "0.8.6"
MIN_FREE_GB = 5.0
REQUIRED_FAIL_EXIT = {"ffmpeg": 13, "ffprobe": 13}  # TOOL_MISSING; anything else fails with 1


def _check(name: str, status: str, detail: str = "", hint: str = "") -> dict:
    return {"name": name, "status": status, "detail": detail, "hint": hint}


def _installed_dists() -> set[str]:
    return {(d.metadata["Name"] or "").lower() for d in metadata.distributions()}


def _is_writable(path: Path) -> bool:
    try:
        path.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=path, prefix=".doctor-", delete=True):
            pass
        return True
    except OSError:
        return False


def _storage_path() -> Path:
    from notebooklm import paths

    return paths.get_storage_path(os.environ.get("NOTEBOOKLM_PROFILE") or None)


def _tool_version(exe: str) -> str:
    try:
        out = subprocess.run(
            [exe, "-version"], capture_output=True, text=True, encoding="utf-8",
            errors="replace", timeout=15, check=False,
        ).stdout
        return (out.splitlines() or [""])[0][:80]
    except (OSError, subprocess.SubprocessError):
        return ""


def _build_check() -> dict:
    """The same one-line build identity as `bili2nb --version` (offline, read-only)."""
    from bili2nb import buildinfo

    info = buildinfo.describe()
    # Never a warning: an unknown build (e.g. installed straight from a GitHub archive) is normal.
    return _check("bili2nb", "ok", info["line"]) | {"build": {
        k: info[k] for k in ("version", "commit", "date", "dirty", "source")}}


def _ffmpeg_checks() -> list[dict]:
    out = []
    for exe in ("ffmpeg", "ffprobe"):
        found = tools.find_tool(exe)
        if found:
            path, where = found
            shown = _tool_version(path) or path
            where_txt = t(f"（来自 PATH：{path}）", f" (from PATH: {path})") if where == "PATH" else \
                t(f"（来自 bili2nb 私有工具目录：{path}）", f" (from bili2nb's private tools folder: {path})")
            out.append(_check(exe, "ok", shown + where_txt))
        else:
            out.append(_check(exe, "fail", t("未找到", "not found"),
                              t(f"需要 ffmpeg（已含 ffprobe）：{audio.ffmpeg_install_hint()}",
                                f"ffmpeg is required (it includes ffprobe): {audio.ffmpeg_install_hint()}")))
    return out


def run_checks(online: bool = False) -> dict:
    checks: list[dict] = []
    vi = tuple(sys.version_info)
    py = ".".join(str(x) for x in vi[:3])
    if vi[:2] < MIN_PYTHON:
        checks.append(_check("python", "fail", py, t("需要 Python ≥ 3.11；用 uv tool install 安装时 uv 会自动准备合适版本",
                                                "Python 3.11 or newer is required; uv prepares a suitable version when you use uv tool install")))
    else:
        checks.append(_check("python", "ok", py))

    checks.append(_build_check())
    checks += _ffmpeg_checks()

    try:
        import yt_dlp

        checks.append(_check("yt-dlp", "ok", t(f"{yt_dlp.version.__version__}（作为 Python 库使用，无需单独的 yt-dlp 命令）",
                                                f"{yt_dlp.version.__version__} (used as a Python library; no separate yt-dlp command needed)")))
    except ImportError:
        checks.append(_check("yt-dlp", "fail", t("未安装", "not installed"),
                             t("重新安装：uv tool install --force . --overrides overrides.txt",
                               "Reinstall: uv tool install --force . --overrides overrides.txt")))

    dists = _installed_dists()
    if "opencv-python" in dists and "opencv-python-headless" in dists:
        checks.append(_check(
            "opencv", "warn",
            t("同时装了 opencv-python 和 opencv-python-headless（共用 cv2 目录，可能冲突）",
              "Both opencv-python and opencv-python-headless are installed (they share the cv2 folder and may conflict)"),
            t("按 README 重装：uv tool install --force . --overrides overrides.txt",
              "Reinstall as the README says: uv tool install --force . --overrides overrides.txt"),
        ))
    else:
        try:
            import cv2

            checks.append(_check("opencv", "ok", f"cv2 {cv2.__version__}"))
        except ImportError:
            checks.append(_check("opencv", "fail", t("无法导入 cv2", "cannot import cv2"),
                                 t("重新安装：uv tool install --force . --overrides overrides.txt",
                                   "Reinstall: uv tool install --force . --overrides overrides.txt")))

    with_upload = upload_support.available()
    if with_upload:
        try:
            ver = metadata.version("notebooklm-py")
            if ver == EXPECTED_NOTEBOOKLM_PY:
                checks.append(_check("notebooklm-py", "ok", ver))
            else:
                checks.append(_check("notebooklm-py", "warn", ver,
                                     t(f"本项目只验证过 {EXPECTED_NOTEBOOKLM_PY}，其他版本可能不兼容",
                                       f"Only {EXPECTED_NOTEBOOKLM_PY} has been verified; other versions may be incompatible")))
        except metadata.PackageNotFoundError:
            checks.append(_check("notebooklm-py", "fail", t("未安装", "not installed"), t("重新安装本工具", "Reinstall this tool")))

        problems = sdk_compat.check()
        if problems:
            checks.append(_check("sdk-compat", "fail", "；".join(problems),
                                 t("保持 notebooklm-py==0.8.6（uv tool install --force . --overrides overrides.txt）；"
                                   "不要手动升级 SDK。详见 docs/SDK_PRIVATE_API.md",
                                   "Keep notebooklm-py==0.8.6 (uv tool install --force . --overrides overrides.txt); "
                                   "do not upgrade the SDK by hand. See docs/SDK_PRIVATE_API.md")))
        else:
            checks.append(_check("sdk-compat", "ok", t(f"私有接口检查通过（已验证版本 {sdk_compat.PINNED_SDK}）", f"private-API check passed (verified version {sdk_compat.PINNED_SDK})")))

    else:
        checks.append(_check("upload-components", "ok", t(
            "未安装（可选）：转换、合并、artifacts 不需要；自动上传和 Google 登录要它。安装：" + upload_support.INSTALL_HINT,
            "not installed (optional): convert, merge and artifacts do not need it; automatic upload and the Google login do. "
            "To add it: " + upload_support.INSTALL_HINT),
            t("需要时安装：", "To add it: ") + upload_support.INSTALL_HINT))

    if pdf.cjk_font_embedded():
        checks.append(_check("pdf-font", "ok", t(f"中文字体将嵌入 PDF（{pdf.FONT}）", f"a CJK font will be embedded in the PDF ({pdf.FONT})")))
    else:
        checks.append(_check(
            "pdf-font", "warn", t("没找到可嵌入的中文字体", "no embeddable CJK font found"),
            t("PDF 封面中文在 NotebookLM 预览里可能乱码；用环境变量 BILI2NB_PDF_FONT 指定一个 .ttf 字体文件",
              "Chinese text on the PDF cover may look garbled in NotebookLM's preview; set BILI2NB_PDF_FONT to a .ttf font file"),
        ))

    wd = config.data_dir()
    if not _is_writable(wd):
        checks.append(_check("work-dir", "fail", t(f"{wd} 不可写", f"{wd} is not writable"),
                                 t("用 bili2nb setup --work-dir <可写目录> 换一个位置",
                                   "Pick another location: bili2nb setup --work-dir <writable folder>")))
    else:
        free_gb = shutil.disk_usage(wd).free / 1e9
        if free_gb < MIN_FREE_GB:
            checks.append(_check("work-dir", "warn", t(f"{wd}（剩余 {free_gb:.1f} GB）", f"{wd} ({free_gb:.1f} GB free)"),
                                 t("磁盘空间偏少，长视频可能不够；换个目录或清理空间",
                                   "Low disk space; long videos may not fit. Use another folder or free up space")))
        else:
            checks.append(_check("work-dir", "ok", t(f"{wd}（剩余 {free_gb:.0f} GB）", f"{wd} ({free_gb:.0f} GB free)")))

    if with_upload:
        storage = _storage_path()
        if storage.exists():
            checks.append(_check("google-login", "ok", t("本机已有登录状态（只检查文件是否存在，未联网）",
                                           "a saved login exists on this computer (only checks that the file exists; no network)")))
        else:
            checks.append(_check("google-login", "warn", t("尚未登录 Google", "not signed in to Google"),
                                 t("运行：bili2nb setup（或 bili2nb auth login）。未登录时 convert 仍可用，import 不可用",
                                   "Run: bili2nb setup (or bili2nb auth login). Without a login, convert still works but import does not")))

        system = auth.system_browsers()
        if system:
            checks.append(_check("login-browser", "ok", t(f"检测到系统浏览器：{'、'.join(system)}（登录默认使用 {system[0]}，无需下载）",
                                             f"system browser found: {', '.join(system)} (sign-in uses {system[0]} by default; nothing to download)")))
        else:
            checks.append(_check(
                "login-browser", "warn", t("没有检测到系统浏览器（Chrome / Edge）", "no system browser found (Chrome / Edge)"),
                t(f"请安装 Chrome 或 Edge；或登录时明确同意下载 Playwright Chromium（约 {auth.CHROMIUM_DOWNLOAD_MB} MB）：bili2nb auth login --browser chromium",
                  f"Install Chrome or Edge, or explicitly agree to download Playwright Chromium (about {auth.CHROMIUM_DOWNLOAD_MB} MB): bili2nb auth login --browser chromium"),
            ))

    if online and not with_upload:
        checks.append(_check("notebooklm-online", "warn", t("未安装上传组件，无法联网检查", "upload components not installed; cannot check online"),
            t("先安装：", "Install first: ") + upload_support.INSTALL_HINT))
    elif online:
        from bili2nb.errors import Bili2nbError
        from bili2nb.notebook.adapter import NotebookAdapter

        try:
            n = NotebookAdapter().check_auth()
            checks.append(_check("notebooklm-online", "ok", t(f"已连通 NotebookLM，账号下有 {n} 个笔记本", f"connected to NotebookLM; the account has {n} notebook(s)")))
        except Bili2nbError as e:
            checks.append(_check("notebooklm-online", "warn", f"{e.code}: {e.message}", t("AUTH_REQUIRED 时请运行 bili2nb auth login；其他错误检查网络", "For AUTH_REQUIRED run bili2nb auth login; for other errors check your network")))

    statuses = {c["status"] for c in checks}
    overall = "fail" if "fail" in statuses else "warn" if "warn" in statuses else "ok"
    return {
        "status": overall,
        "platform": f"{platform.system()} {platform.release()} ({platform.machine()})",
        "checks": checks,
    }


def exit_code(report: dict) -> int:
    codes = [REQUIRED_FAIL_EXIT.get(c["name"], 1) for c in report["checks"] if c["status"] == "fail"]
    return max(codes) if codes else 0
