from __future__ import annotations

import json
import os
import signal
import sys
from enum import Enum
from pathlib import Path

import click
import typer
from typer.core import TyperGroup

from bili2nb import config
from bili2nb.bilibili.parser import normalize_input
from bili2nb.errors import RETRYABLE_BY_AGENT, Bili2nbError
from bili2nb.i18n import ZH, get_lang, t


def ensure_utf8_streams() -> None:
    """Never crash on Chinese/emoji output: Windows pipes default to a legacy code page (GBK...).

    Real consoles keep their own encoding (only made lenient); redirected streams become UTF-8."""
    for name in ("stdout", "stderr"):
        stream = getattr(sys, name, None)
        enc = (getattr(stream, "encoding", "") or "").lower().replace("-", "")
        if stream is None or not hasattr(stream, "reconfigure") or enc == "utf8":
            continue
        try:
            if stream.isatty():
                stream.reconfigure(errors="replace")
            else:
                stream.reconfigure(encoding="utf-8", errors="replace")
        except (OSError, ValueError):
            pass


_GROUP_FLAGS = {"--help", "--install-completion", "--show-completion", "--version", "-V"}


_TERMINATION_SIGNALS = [n for n in ("SIGTERM", "SIGHUP", "SIGBREAK") if hasattr(signal, n)]


def _install_termination_handlers():
    """SIGTERM (an Agent's timeout / `kill`), SIGHUP (a dropped SSH session) and Windows' Ctrl-Break behave like
    Ctrl-C: they raise KeyboardInterrupt, so the commands take their normal INTERRUPTED path (temp files removed,
    job checkpoint saved, exit code 130, `retry` works) instead of dying with a half-written state.
    Returns a function that restores the previous handlers. Does nothing outside the main thread."""
    previous: dict = {}

    def raise_interrupt(signum, frame):
        raise KeyboardInterrupt

    for name in _TERMINATION_SIGNALS:
        try:
            sig = getattr(signal, name)
            previous[sig] = signal.signal(sig, raise_interrupt)
        except (ValueError, OSError):  # not the main thread / not settable here
            continue

    def restore() -> None:
        for sig, handler in previous.items():
            try:
                signal.signal(sig, handler)
            except (ValueError, OSError):
                pass

    return restore


class _DefaultImportGroup(TyperGroup):
    """yt-dlp style: `bili2notebooklm <URL|BV号> [options]` == `bili2notebooklm run ...`.

    If the first argument is not a known sub-command (or a group-level flag), it is treated
    as the arguments of `run` (convert, then optional merge, then optional upload; since 2026-11-16 this is
    no longer `import`). Known sub-commands are never hijacked.
    """

    def main(self, *args, **kwargs):
        ensure_utf8_streams()
        restore = _install_termination_handlers()
        try:
            return super().main(*args, **kwargs)
        finally:
            restore()

    def parse_args(self, ctx, args):
        if args and args[0] not in self.commands and args[0] not in _GROUP_FLAGS:
            args = ["run", *args]
        return super().parse_args(ctx, args)


_JSON_HELP = t("只在 stdout 输出一个 JSON 对象。", "Single JSON object on stdout.")
_URL_HELP = t("B站视频链接或 BV 号（bilibili.com 或 b23.tv）",
              "Bilibili video URL or BV number (bilibili.com or b23.tv)")
_FRAMES_HELP = t("关键帧模式。", "Keyframe mode.")
_BROWSER_HELP = t("默认：自动使用本机已装的 Chrome / Edge；也可明确写 chrome / msedge；"
                  "chromium 要下载约 170 MB（只在你指定时才下载）。",
                  "Default: your installed Chrome / Edge (auto-detected). Or chrome / msedge explicitly; "
                  "chromium downloads ~170 MB (only if you ask).")


def _fold_long_cjk_help() -> None:
    """Chinese has no spaces, so Rich sees a long help sentence as one huge word and, in a table cell, cuts it
    with an ellipsis. Make Typer's help Text fold instead (wrap anywhere). Best effort: if Typer's internals
    differ, help is merely wrapped less nicely, never broken."""
    try:
        from rich.text import Text
        from typer import rich_utils

        original = rich_utils._make_rich_text

        def folding(*args, **kwargs):
            res = original(*args, **kwargs)
            if isinstance(res, Text):
                res.overflow = "fold"
            return res

        rich_utils._make_rich_text = folding
    except Exception:  # noqa: BLE001, S110
        pass


if get_lang() == ZH:
    _fold_long_cjk_help()

app = typer.Typer(
    cls=_DefaultImportGroup,
    help=t("B站视频 -> 音频 + 关键帧 PDF，可直接拖进 NotebookLM、腾讯 ima 等知识库。\n\n"
           "最常用：bili2notebooklm <B站链接 或 BV号>。先在本地转换（不需要登录），得到按播放顺序命名、"
           "可直接上传的文件夹 <BV号>-upload；之后在终端里会依次问你：要不要合并分P（文件超过来源上限时用，"
           "合并结果放在其中的 merged 子文件夹）、要不要自动上传到 NotebookLM（默认不上传；登录只在你选择自动上传时才需要）。"
           "多P视频推荐手动上传：更快、不会卡住。\n\n"
           "只想转换：bili2notebooklm convert <链接>；明确要自动上传：bili2notebooklm import <链接>。\n\n"
           "多P（分P）视频默认处理全部分P；用 ?p=N 或 --part（8、8-27、1,3,5、1-3,7）只选一部分。",
           "Bilibili video -> audio + keyframe PDF, ready to drag into NotebookLM, Tencent ima or any other "
           "knowledge base.\n\n"
           "Most common: bili2notebooklm <Bilibili URL or BV id>. It converts locally first (no login) into a "
           "ready-to-upload folder <BV>-upload named in playback order, then asks in the terminal whether to merge "
           "parts (for when there are more files than the source limit; the result goes into its merged "
           "subfolder) and whether to upload to NotebookLM automatically (default: no; you only sign in if you "
           "choose automatic upload). For multi-part videos uploading by hand is recommended: faster and it "
           "does not get stuck.\n\n"
           "Only convert: bili2notebooklm convert <URL>; explicitly upload automatically: "
           "bili2notebooklm import <URL>.\n\n"
           "Multi-part videos: all parts are processed unless you pick some with ?p=N or "
           "--part (8, 8-27, 1,3,5, 1-3,7)."),
    no_args_is_help=True,
)
auth_app = typer.Typer(help=t("NotebookLM 登录相关。", "NotebookLM authentication."), no_args_is_help=True)
app.add_typer(auth_app, name="auth", short_help=t("NotebookLM 登录相关。", "NotebookLM authentication."))


def _version_callback(value: bool) -> None:
    if value:
        from bili2nb import buildinfo

        typer.echo(buildinfo.version_line())
        raise typer.Exit()


@app.callback()
def _root(
    version: bool = typer.Option(
        False, "--version", "-V", callback=_version_callback, is_eager=True,
        help=t("显示版本和构建信息后退出。", "Show the version and build, then exit."),
    ),
):
    # No docstring on purpose: the Typer(help=...) text above is the group's help.
    pass


def _fail(err: Bili2nbError, as_json: bool) -> typer.Exit:
    if as_json:
        out = {"status": "failed", "error_code": err.code, "exit_code": err.exit_code,
               "retryable": err.code in RETRYABLE_BY_AGENT, "message": err.message}
        out.update(err.extra)
        sys.stdout.write(json.dumps(out, ensure_ascii=False) + "\n")
    else:
        typer.echo(f"[{err.code}] {err.message}", err=True)
        for k in ("job_id", "notebook_url", "retry_hint"):
            if k in err.extra:
                typer.echo(f"  {k}: {err.extra[k]}", err=True)
        if err.extra.get("manual_upload_hint"):
            typer.echo(f"  {err.extra['manual_upload_hint']}", err=True)
    return typer.Exit(err.exit_code)


def _require_tools_first(as_json: bool) -> None:
    """ffmpeg/ffprobe are checked BEFORE anything else (login pre-check, login offer, setup, job creation):
    a missing tool must be the first thing the user hears, not the last."""
    from bili2nb.media import audio

    try:
        audio.require_tools()
    except Bili2nbError as e:
        raise _fail(e, as_json) from None


_WAIT_HELP = t("另一个 bili2nb 进程正在处理同一个视频时，最多等待多少秒（默认 0 = 立即报 BUSY，退出码 29）。",
               "How many seconds to wait if another bili2nb process is working on the same video "
               "(default 0 = fail at once with BUSY, exit code 29).")


def _hold_video(url: str, wait: float, command: str, as_json: bool) -> None:
    """Take the per-video lock for the rest of this command (released when the command ends, however it ends)."""
    from bili2nb import locking

    cm = locking.lock_for_url(url, wait=wait, command=command)
    try:
        cm.__enter__()
    except Bili2nbError as e:
        raise _fail(e, as_json) from None
    except KeyboardInterrupt:
        raise _fail(Bili2nbError("INTERRUPTED", t("已中断（还在等另一个进程）。", "Interrupted (still waiting for the other process).")),
                    as_json) from None
    ctx = click.get_current_context(silent=True)
    if ctx is None:
        cm.__exit__(None, None, None)
    else:
        ctx.call_on_close(lambda: cm.__exit__(None, None, None))


def _make_store():
    from bili2nb.jobs.db import JobStore

    return JobStore()


def _setup_flow(work_dir: Path | None, browser: str | None, login: bool | None, as_json: bool) -> dict:
    """Choose the work dir and (optionally) log in to Google. `login=None` means ask."""
    interactive_dir = work_dir is None and not as_json  # --json NEVER prompts: it keeps the current directory
    if interactive_dir:
        current = config.data_dir()
        typed = typer.prompt(t("工作目录（存放任务记录和临时文件，回车使用默认）",
                            "Work directory (job records and temp files; press Enter for the default)"),
                          default=str(current))
        work_dir = Path(typed.strip() or str(current))
    chosen = config.save_work_dir(work_dir if work_dir is not None else config.data_dir())
    if not as_json:
        typer.echo(t(f"工作目录: {chosen}", f"Work directory: {chosen}"))
        if os.environ.get("BILI2NB_HOME"):
            typer.echo(t("  注意：环境变量 BILI2NB_HOME 已设置，它会优先于这里的设置。",
                         "  Note: the BILI2NB_HOME environment variable is set and takes precedence over this."), err=True)
    from bili2nb import upload_support

    state = "skipped"
    if login is None and not upload_support.available():
        login = False  # nothing to log in to: the optional upload components are not installed
        if not as_json:
            typer.echo(t("未安装自动上传组件，跳过 Google 登录（转换、合并不需要它）。以后要用：" + upload_support.INSTALL_HINT,
                         "The automatic-upload components are not installed, so the Google sign-in is skipped (convert "
                         "and merge do not need it). To add it later: " + upload_support.INSTALL_HINT))
    if login is None and not as_json:
        login = typer.confirm(t("现在打开浏览器登录 Google（登录状态只保存在本机，不会经过本工具）？",
                               "Open a browser to sign in to Google now (the session stays on this computer and never passes through this tool)?"), default=True)
    if login:
        _interactive_login(browser, interactive=not as_json and _is_tty())
        state = "done"
    return {"status": "ok", "work_dir": str(chosen), "login": state}


def _run_setup_wizard() -> None:
    _setup_flow(None, None, None, False)


def _ensure_setup(interactive: bool) -> None:
    """First run in a real terminal: guide the user once. Never prompts non-interactively."""
    if interactive and not config.is_configured():
        typer.echo(t("首次使用：先做一次简单设置。", "First run: a quick one-time setup."))
        _run_setup_wizard()


def _is_tty() -> bool:
    return sys.stdin.isatty() and sys.stdout.isatty()


def _interactive_login(browser: str | None, *, interactive: bool) -> None:
    """The ONE login entry point (setup / auth login / AUTH_REQUIRED offer): same default everywhere."""
    from bili2nb import upload_support
    from bili2nb.notebook import auth

    upload_support.require()
    auth.login_with_fallback(
        browser, interactive=interactive, confirm=lambda msg: typer.confirm(msg, default=False)
    )


def _make_importer():
    from bili2nb import upload_support
    from bili2nb.importer import Importer
    from bili2nb.jobs.db import JobStore
    from bili2nb.notebook.adapter import NotebookAdapter

    upload_support.require()
    return Importer(JobStore(), NotebookAdapter())


def _require_upload_after_convert(res: dict, as_json: bool) -> None:
    """The upload components are optional. The convert phase already ran (it never needs them), so when they are
    missing the failure still hands the Agent the folder it can upload by hand."""
    from bili2nb import upload_support

    try:
        upload_support.require()
    except Bili2nbError as e:
        for k in ("upload_dir", "upload_dir_url", "upload_files"):
            if res.get(k):
                e.extra[k] = res[k]
        raise _fail(e, as_json) from None


def _with_login_offer(fn, as_json: bool):
    """Run fn(); on AUTH_REQUIRED offer a one-time login ONLY in an interactive terminal."""
    try:
        return fn()
    except Bili2nbError as e:
        interactive = sys.stdin.isatty() and sys.stdout.isatty() and not as_json
        if e.code != "AUTH_REQUIRED" or not interactive:
            raise
        typer.echo(f"[AUTH_REQUIRED] {e.message}", err=True)
        if not typer.confirm(t("现在打开浏览器登录 Google？", "Open a browser to sign in to Google now?"), default=True):
            raise
        _interactive_login(None, interactive=True)
        return fn()  # preflight runs before any download, so re-running is safe


@app.command(
    "setup",
    short_help=t("首次设置：选择工作目录并登录 Google（只需一次）。",
                 "First-time setup: work directory and Google sign-in (once)."),
    help=t("首次设置：选择工作目录并登录 Google（只需一次）。",
           "First-time setup: choose the work directory and log in to Google (once)."),
)
def setup(
    work_dir: Path = typer.Option(None, "--work-dir", help=t("工作目录（给出后不再询问）。",
                                                            "Work directory (skips the prompt).")),
    browser: str = typer.Option(None, help=_BROWSER_HELP),
    no_login: bool = typer.Option(False, "--no-login", help=t("不打开 Google 登录。", "Do not open the Google login.")),
    as_json: bool = typer.Option(False, "--json", help=_JSON_HELP),
):
    try:
        res = _setup_flow(work_dir, browser, False if no_login else None, as_json)
    except Bili2nbError as e:
        raise _fail(e, as_json) from None
    if as_json:
        sys.stdout.write(json.dumps(res, ensure_ascii=False) + "\n")


@app.command(
    "doctor",
    short_help=t("检查本机环境（Python、ffmpeg、依赖、登录），不做任何改动。",
                 "Check this computer (Python, ffmpeg, libraries, login). Changes nothing."),
    help=t("检查本机：Python、ffmpeg、依赖库、工作目录、Google 登录。不做任何改动。",
           "Check this computer: Python, ffmpeg, libraries, work dir, Google login. Changes nothing."),
)
def doctor_cmd(
    online: bool = typer.Option(False, "--online", help=t("另外真实调用一次 NotebookLM（只读）。",
                                                         "Also make one real, read-only NotebookLM call.")),
    as_json: bool = typer.Option(False, "--json", help=_JSON_HELP),
):
    from bili2nb import doctor

    report = doctor.run_checks(online=online)
    if as_json:
        sys.stdout.write(json.dumps(report, ensure_ascii=False) + "\n")
    else:
        typer.echo(f"bili2nb doctor — {report['platform']}")
        tag = {"ok": "[ OK ]", "warn": "[WARN]", "fail": "[FAIL]"}
        for c in report["checks"]:
            typer.echo(f"{tag[c['status']]} {c['name']:<18} {c['detail']}")
            if c["hint"] and c["status"] != "ok":
                typer.echo(t(f"       修复: {c['hint']}", f"       Fix: {c['hint']}"))
        typer.echo({"ok": t("结果：全部正常。", "Result: all good."),
                    "warn": t("结果：可以使用，但有提示项（见 WARN）。", "Result: usable, but see the WARN items."),
                    "fail": t("结果：有必须修复的问题（见 FAIL）。", "Result: problems that must be fixed (see FAIL).")}[report["status"]])
    code = doctor.exit_code(report)
    if code:
        raise typer.Exit(code)


@auth_app.command(
    "login",
    short_help=t("一次性的 Google 登录（在浏览器窗口里由你自己登录）。",
                 "One-time Google sign-in in a browser window (you sign in yourself)."),
    help=t("一次性的 Google 登录：在浏览器窗口里由你自己登录。",
           "One-time interactive Google sign-in in a browser window (you sign in yourself)."),
)
def auth_login(browser: str = typer.Option(None, help=_BROWSER_HELP)):
    try:
        _interactive_login(browser, interactive=_is_tty())
    except Bili2nbError as e:
        raise _fail(e, False)
    typer.echo("Login finished. Verify with: bili2nb auth check", err=True)


@auth_app.command(
    "check",
    short_help=t("用一次真实的（只读）NotebookLM 调用检查已保存的登录。",
                 "Verify the saved session with one real (read-only) NotebookLM call."),
    help=t("用一次真实的（只读）NotebookLM 调用检查已保存的登录。",
           "Verify the saved session by making a real (read-only) NotebookLM call."),
)
def auth_check(as_json: bool = typer.Option(False, "--json", help=_JSON_HELP)):
    from bili2nb import upload_support
    from bili2nb.notebook.adapter import NotebookAdapter

    try:
        upload_support.require()
        n = NotebookAdapter().check_auth()
    except Bili2nbError as e:
        raise _fail(e, as_json)
    if as_json:
        sys.stdout.write(json.dumps({"status": "ok", "notebook_count": n}) + "\n")
    else:
        typer.echo(f"Auth OK (account has {n} notebooks).")


_PART_HELP = t(
    "只处理多 P 视频的这些分 P：8、范围 8-27、列表 1,3,5，或两者混用 1-3,7。链接里的 ?p=N 优先。",
    "Only these parts (P) of a multi-part video: 8, a range 8-27, a list 1,3,5, or both 1-3,7. "
    "A ?p=N in the URL wins.")
_ALL_PARTS = t(" 默认：全部分 P。", " Default: ALL parts.")
_OUTPUT_ROOT_HELP = t("输出根目录（默认：应用数据目录）。", "Output root dir (default: app data dir).")
_AUDIO_ONLY_HELP = t("只要音频（等同于 --frames none）。", "Audio only (same as --frames none).")


class Frames(str, Enum):
    auto = "auto"
    slides = "slides"
    scene = "scene"
    none = "none"


@app.command(
    "convert",
    short_help=t("本地转换（无需登录）：音频 + 关键帧 PDF，整理成可直接上传的文件夹。",
                 "Convert locally (no login): audio + keyframe PDF in a ready-to-upload folder."),
    help=t("本地转换（核心功能，无需登录）：每个分 P 的音频 + 关键帧 PDF，并整理成一个可直接拖进 NotebookLM、"
           "腾讯 ima 或其它知识库的文件夹 <输出目录>/<BV号>-upload/（每个分 P 一个音频 + 一个 PDF，文件名自带分 P 序号和标题）。"
           "自动上传（import）是可选的；文件超过来源数量上限时用 prepare 合并（结果放进其中的 merged 子文件夹）。",
           "Convert locally (the core feature, no login): per part audio + keyframe PDF, plus ONE ready-to-upload "
           "folder <output>/<BV>-upload/ (one audio + one PDF per part, named with the part number and title) to "
           "drag into NotebookLM, Tencent ima or any other knowledge base. Automatic upload (import) is "
           "optional; when there are more files than a source limit use prepare to merge them (the result goes into "
           "its merged subfolder)."),
)
def convert(
    url: str = typer.Argument(..., help=_URL_HELP),
    frames: Frames = typer.Option(Frames.auto, "--frames", help=_FRAMES_HELP),
    output: Path = typer.Option(None, "--output", help=_OUTPUT_ROOT_HELP),
    part: str = typer.Option(
        None, "--part", metavar="SPEC", help=_PART_HELP + _ALL_PARTS
    ),
    audio_only: bool = typer.Option(False, "--audio-only", help=_AUDIO_ONLY_HELP),
    no_upload_folder: bool = typer.Option(
        False, "--no-upload-folder",
        help=t("不生成可直接上传的文件夹 <BV号>-upload（默认会生成）。",
               "Do not build the ready-to-upload folder <BV>-upload (built by default).")),
    as_json: bool = typer.Option(False, "--json", help=_JSON_HELP),
    wait: float = typer.Option(0.0, "--wait", min=0.0, metavar="SECONDS", help=_WAIT_HELP),
):
    from bili2nb import uploadfolder as uf
    from bili2nb.batch import convert_parts
    from bili2nb.config import default_output_root

    _require_tools_first(as_json)
    _hold_video(url, wait, "convert", as_json)
    try:
        res = convert_parts(
            normalize_input(url), output_root=output, frames_mode=frames.value, part=part,
            audio_only=audio_only,
        )
    except KeyboardInterrupt:
        raise _fail(Bili2nbError("INTERRUPTED", t("已中断，临时文件已清理，未生成不完整的产物。",
                                                       "Interrupted. Temp files were removed; no incomplete output was left behind.")), as_json)
    except Bili2nbError as e:
        raise _fail(e, as_json)
    uf.attach_to_convert_result(res, (output or default_output_root()).expanduser(), enabled=not no_upload_folder)
    if as_json:
        sys.stdout.write(json.dumps(res, ensure_ascii=False) + "\n")
        return
    _print_convert(res, with_folder=True)


def _print_convert(res: dict, *, with_folder: bool) -> None:
    if "parts" not in res:  # single-part legacy shape
        res = {**res, "parts": [res], "part_count": 1}
    typer.echo(f"OK  {res['video_title']}  ({len(res['parts'])}/{res['part_count']} part(s))")
    typer.echo(f"  output : {res['output_dir']}")
    for r in res["parts"]:
        tag = "  (reused)" if r.get("reused") else ""
        typer.echo(f"  P{r['part']:<3} {r['audio']['file']}  {r['audio']['bytes'] / 1e6:.1f} MB{tag}")
        v = r["visual"]
        if v["status"] == "ok":
            typer.echo(f"       keyframes.pdf  {v['pages']} pages  {v['pdf_bytes'] / 1e6:.1f} MB")
        else:
            typer.echo(f"       visual : {v['status']} - {v.get('reason', '')}")
    for w in res.get("warnings", []):
        typer.echo(f"  warning: {w}")
    if with_folder and res.get("upload_dir"):  # LAST: the folder path, then its file:// link
        _print_folder(res)


def _print_folder(res: dict) -> None:
    from bili2nb import uploadfolder as uf

    typer.echo("\n".join(uf.summary_lines(
        {"files": res["upload_files"], "upload_dir": res["upload_dir"], "upload_dir_url": res["upload_dir_url"]},
        tty=_is_tty())))


@app.command(
    "prepare",
    short_help=t("无需登录：转换后把相邻分 P 合并进 merged 子文件夹，自己拖进 NotebookLM。",
                 "No login: convert, then merge adjacent parts into the merged subfolder to drag in yourself."),
    help=t("无需登录：转换后，上传文件夹 <BV号>-upload 的根目录保留全部分 P 的单集文件（原样不动），"
           "合并出来的文件（只含被合并过的）放进其中的 merged 子文件夹，使文件数不超过来源上限；"
           "结尾会告诉你先传 merged 里的几个文件，再从哪个分 P 开始传根目录的文件。"
           "分 P 不多、不需要合并时，直接用 convert 就够了。",
           "No login: after converting, the root of the upload folder <BV>-upload keeps every part's own file "
           "(untouched) and the merged files (only the parts that were merged) go into its merged subfolder so "
           "the file count stays within the source limit; at the end it tells you to upload the files in merged "
           "first and then the root files starting at which part. When you do not need merging, convert is "
           "enough."),
)
def prepare_cmd(
    url: str = typer.Argument(..., help=_URL_HELP),
    frames: Frames = typer.Option(Frames.auto, "--frames", help=_FRAMES_HELP),
    output: Path = typer.Option(None, "--output", help=_OUTPUT_ROOT_HELP),
    part: str = typer.Option(None, "--part", metavar="SPEC", help=_PART_HELP + _ALL_PARTS),
    audio_only: bool = typer.Option(False, "--audio-only", help=_AUDIO_ONLY_HELP),
    source_limit: str = typer.Option(
        None, "--source-limit", metavar="N",
        help=t("上传时最多放多少个来源（默认 50 = NotebookLM 免费账号）；merged 里的文件加上根目录里没被合并的文件不会超过它。",
               "Max number of sources to upload (default 50 = free NotebookLM account); the files in merged plus "
               "the root files that were not merged stay within it.")),
    max_file_mb: str = typer.Option(
        None, "--max-file-mb", metavar="N",
        help=t("单个文件最大多少 MB（默认 190；NotebookLM 自己的上限是 200）。",
               "Max size of one file in MB (default 190; NotebookLM's own limit is 200).")),
    merge_sources: bool = typer.Option(
        False, "--merge-sources",
        help=t("尽量合并成最少的文件（受单文件大小上限限制）。",
               "Merge parts into as FEW files as the size limit allows.")),
    as_json: bool = typer.Option(False, "--json", help=_JSON_HELP),
    wait: float = typer.Option(0.0, "--wait", min=0.0, metavar="SECONDS", help=_WAIT_HELP),
):
    from bili2nb import prepare as prep

    _require_tools_first(as_json)
    _hold_video(url, wait, "prepare", as_json)
    try:
        limit = prep.validate_source_limit(source_limit if source_limit is not None else prep.DEFAULT_SOURCE_LIMIT)
        max_bytes = prep.parse_max_file_mb(max_file_mb)
        res = prep.prepare_upload(
            normalize_input(url), output_root=output, frames_mode=frames.value, part=part,
            audio_only=audio_only, source_limit=limit, max_file_bytes=max_bytes, merge=merge_sources)
    except KeyboardInterrupt:
        raise _fail(Bili2nbError("INTERRUPTED", t("已中断，临时文件已清理，未生成不完整的产物。",
                                                       "Interrupted. Temp files were removed; no incomplete output was left behind.")), as_json)
    except Bili2nbError as e:
        raise _fail(e, as_json)
    if as_json:
        sys.stdout.write(json.dumps(res, ensure_ascii=False) + "\n")
        return
    typer.echo(prep.render_summary(res, tty=_is_tty()))


def _print_job(res: dict) -> None:
    typer.echo(f"{res['status'].upper()}  job {res['job_id']}  [{res['stage']}]  {res['video_title']}")
    if res.get("notebook_url"):
        typer.echo(f"  notebook : {res['notebook_url']}")
    if res.get("parts"):
        plan = res.get("upload_plan", {})
        typer.echo(f"  parts    : {res['part_count']}  plan: {plan.get('strategy')}  "
                   f"(account source limit {plan.get('source_limit')}, {plan.get('limit_origin')})")
        for p in res["parts"]:
            typer.echo(f"    P{p['part']:<3} {p['convert']:<8} {p['title']}")
        for src in res.get("sources", []):
            ready = "READY" if src["ready"] else ("uploaded" if src["source_id"] else "pending")
            typer.echo(f"  source   : {src['title']}  {src['source_id'] or '-'}  {ready}")
    else:
        for kind, sid in res.get("source_ids", {}).items():
            ready = "READY" if res.get("source_ready", {}).get(kind) else "not ready"
            typer.echo(f"  source   : {kind:<5} {sid}  {ready}")
    typer.echo(f"  mode     : {res['mode']}  ({res['source_count']} source(s))"
               + ("  [reused existing]" if res.get("reused") else ""))
    for k in ("audio_path", "pdf_path"):
        if k in res:
            typer.echo(f"  {k:<9}: {res[k]}")
    cl = res.get("cleanup") or {}
    if cl.get("status") == "done":
        from bili2nb.importer import human_bytes
        kept = len(cl.get("kept_other_parts") or [])
        typer.echo(t(f"  cleaned  : 已核对云端并清理本地文件，释放 {human_bytes(cl['freed_bytes'])}"
                     + (f"（保留其它分 P：{kept} 个）" if kept else ""),
                     f"  cleaned  : cloud verified, local files removed, freed {human_bytes(cl['freed_bytes'])}"
                     + (f" (kept {kept} other part(s))" if kept else "")))
    elif cl.get("status") == "failed_verify":
        typer.echo(t("  cleaned  : 云端核对未通过，本地文件已保留", "  cleaned  : cloud check failed, local files kept"))
    if res.get("error_code"):
        typer.echo(f"  error    : {res['error_code']} - {res.get('error_message')}")
        if res.get("error_detail"):
            typer.echo(t("  detail   : ", "  detail   : ") + str(res["error_detail"]))
    if res.get("upload_dir") and res.get("status") != "completed":
        typer.echo(t("  手动上传 : ", "  by hand  : ") + t(
            f"可以把文件夹 {res['upload_dir']} 里的文件拖进 NotebookLM", f"drag the files in {res['upload_dir']} into NotebookLM"))
    if res.get("log_path"):
        typer.echo(t("  log      : ", "  log      : ") + str(res["log_path"]))
    for w in res.get("warnings", []):
        typer.echo(f"  warning  : {w}")
    typer.echo(f"  timings  : {res.get('timings_sec')}")


def _emit(res: dict, as_json: bool) -> None:
    if as_json:
        sys.stdout.write(json.dumps(res, ensure_ascii=False) + "\n")
    else:
        _print_job(res)


def _guard(fn, as_json: bool):
    try:
        return _with_login_offer(fn, as_json)
    except KeyboardInterrupt:
        raise _fail(Bili2nbError("INTERRUPTED", t("已中断。", "Interrupted.")), as_json) from None
    except Bili2nbError as e:
        raise _fail(e, as_json) from None


def _convert_phase(url: str, *, frames: str, output: Path | None, part: str | None, audio_only: bool,
                   as_json: bool) -> dict:
    """Local convert (+ the flat upload folder). Needs NO login and never imports any login code. Raises
    typer.Exit (after printing) on failure. A seam on purpose: `import` runs it BEFORE the login check."""
    from bili2nb import uploadfolder as uf
    from bili2nb.batch import convert_parts
    from bili2nb.config import default_output_root

    try:
        res = convert_parts(normalize_input(url), output_root=output, frames_mode=frames, part=part,
                            audio_only=audio_only)
    except KeyboardInterrupt:
        raise _fail(Bili2nbError("INTERRUPTED", t("已中断，临时文件已清理，未生成不完整的产物。",
                                                       "Interrupted. Temp files were removed; no incomplete output was left behind.")), as_json) from None
    except Bili2nbError as e:
        raise _fail(e, as_json) from None
    uf.attach_to_convert_result(res, (output or default_output_root()).expanduser())
    return res


def _multi_part_warning(n_parts: int) -> str:
    return t(f"提醒：这个视频有 {n_parts} 个分 P。多 P 视频建议手动上传：把上传文件夹里的文件直接拖进 NotebookLM 网页，"
             "更快，也不会卡住或重复上传；自动上传在分 P 多时容易反复断线。",
             f"Heads-up: this video has {n_parts} parts. For multi-part videos uploading by hand is recommended: "
             "drag the files from the upload folder into the NotebookLM web page, which is faster and does not get "
             "stuck or upload twice; automatic upload often drops the connection when there are many parts.")


def _confirm_multi_part_upload(n_parts: int, interactive: bool) -> bool:
    """Warn before automatic upload of several parts. Interactive: ask again (default no). Otherwise the user
    already explicitly asked for the upload (--upload / import), so print the warning and go on."""
    if n_parts <= 1:
        return True
    typer.echo(_multi_part_warning(n_parts), err=True)
    if not interactive:
        return True
    return typer.confirm(t("仍要自动上传吗？", "Upload automatically anyway?"), default=False)


def _upload_job(*, url, frames, output, part, audio_only, keep_files, force_new, merge_sources, source_limit,
                as_json) -> dict:
    """Login pre-check (inside the importer, with the one-time login offer) and the existing upload flow.
    Converted files are reused from the cache; nothing is converted twice."""
    def go():
        return _make_importer().run(
            normalize_input(url), frames_mode=frames, part=part, audio_only=audio_only,
            output=str(output) if output else None, keep_files=keep_files, force_new=force_new,
            merge_sources=merge_sources, source_limit=source_limit,
        )

    return _guard(go, as_json)


DEFAULT_MERGE_LIMIT = 300  # NotebookLM per-notebook source limit of the paid plans; the prompt lets you change it


def _prompt_number(label: str, default: str, validate):
    """Ask until the answer passes `validate` (which raises Bili2nbError with a readable message)."""
    while True:
        raw = typer.prompt(label, default=default).strip()
        try:
            return validate(raw)
        except Bili2nbError as e:
            typer.echo(e.message, err=True)


def _decide_merge(n_files: int, n_parts: int, *, merge: bool | None, source_limit: str | None,
                  max_file_mb: str | None, interactive: bool) -> tuple[bool, str | None, str | None]:
    """(do merge, source limit text, max file MB text). Parameters that were given are never asked again."""
    from bili2nb import prepare as prep

    explicit = merge is not None or source_limit is not None or max_file_mb is not None
    if merge is False or n_files <= 1 or n_parts <= 1:  # a single part has nothing to merge with
        return False, None, None
    if explicit:
        return True, source_limit, max_file_mb
    if not interactive:
        return False, None, None
    typer.echo(t(f"当前上传文件夹里有 {n_files} 个文件。", f"The upload folder currently holds {n_files} file(s)."))
    if n_files <= DEFAULT_MERGE_LIMIT:
        typer.echo(t(f"没有超过 NotebookLM 每个笔记本 {DEFAULT_MERGE_LIMIT} 个来源的上限，无需合并。",
                     f"That does not exceed NotebookLM's {DEFAULT_MERGE_LIMIT} sources per notebook, so no merging is needed."))
        if not typer.confirm(t("仍要合并成更少的文件吗？", "Merge into fewer files anyway?"), default=False):
            return False, None, None
    elif not typer.confirm(t(f"超过了 {DEFAULT_MERGE_LIMIT} 个来源的上限，要把相邻分 P 合并吗？",
                             f"That is over the {DEFAULT_MERGE_LIMIT}-source limit. Merge adjacent parts?"), default=True):
        return False, None, None
    limit = source_limit
    if limit is None:
        limit = str(_prompt_number(t("最多多少个来源（回车用默认值）", "Max number of sources (Enter for the default)"),
                                   str(DEFAULT_MERGE_LIMIT), prep.validate_source_limit))
    if max_file_mb is None:
        max_file_mb = str(_prompt_number(t("单个文件最多多少 MB（回车用默认值）", "Max MB per file (Enter for the default)"),
                                         "190", lambda v: (prep.parse_max_file_mb(v), v)[1]))
    return True, limit, max_file_mb


@app.command(
    "run",
    short_help=t("默认流程：转换（无需登录）→ 可选合并 → 可选自动上传。", "Default flow: convert (no login) -> optional merge -> optional upload."),
    help=t("默认流程（直接写 bili2notebooklm <链接> 就是它）：1）本地转换，不需要登录，得到上传文件夹 <BV号>-upload；"
           "2）问你要不要合并分 P（只在终端里问；合并结果放进其中的 merged 子文件夹，根目录的单集文件原样保留）；"
           "3）问你要不要自动上传到 NotebookLM（默认不上传，登录只在你选择上传时才检查）。"
           "已经用参数给出的选择不再询问；非交互运行（管道、--json）只转换，不合并也不上传，除非参数明确要求。",
           "Default flow (just write bili2notebooklm <URL>): 1) convert locally, no login, into the upload folder "
           "<BV>-upload; 2) ask whether to merge parts (terminal only; the result goes into its merged subfolder "
           "and the per-part files in the root stay as they are); 3) ask whether to upload to NotebookLM "
           "automatically (default: no; the login is only checked if you choose to upload). Choices already "
           "given as options are not asked again; a non-interactive run (pipe, --json) only converts and "
           "neither merges nor uploads unless options explicitly say so."),
)
def run_cmd(
    url: str = typer.Argument(..., help=_URL_HELP),
    frames: Frames = typer.Option(Frames.auto, "--frames", help=_FRAMES_HELP),
    output: Path = typer.Option(None, "--output", help=_OUTPUT_ROOT_HELP),
    part: str = typer.Option(None, "--part", metavar="SPEC", help=_PART_HELP + _ALL_PARTS),
    audio_only: bool = typer.Option(False, "--audio-only", help=_AUDIO_ONLY_HELP),
    merge: bool = typer.Option(
        None, "--merge/--no-merge",
        help=t("合并 / 不合并相邻分 P（结果放进上传文件夹里的 merged 子文件夹）。不写就在终端里问。",
               "Merge / do not merge adjacent parts (the result goes into the merged subfolder of the upload "
               "folder). Omit it to be asked in the terminal.")),
    source_limit: str = typer.Option(
        None, "--source-limit", metavar="N",
        help=t("合并时最多多少个来源（默认 300）。给了它就视为要合并。",
               "Max number of sources when merging (default 300). Giving it means you want to merge.")),
    max_file_mb: str = typer.Option(
        None, "--max-file-mb", metavar="N",
        help=t("合并时单个文件最多多少 MB（默认 190；NotebookLM 自己的上限是 200）。给了它就视为要合并。",
               "Max MB per file when merging (default 190; NotebookLM's own limit is 200). Giving it means you want to merge.")),
    upload: bool = typer.Option(
        None, "--upload/--no-upload",
        help=t("自动上传 / 不上传到 NotebookLM（需要登录 Google）。不写就在终端里问（默认不上传）。",
               "Upload / do not upload to NotebookLM automatically (needs a Google sign-in). Omit it to be asked "
               "in the terminal (default: no).")),
    keep_files: bool = typer.Option(False, "--keep-files", help=t("上传成功后保留本地音频和 PDF。", "Keep local audio/PDF after a successful upload.")),
    force_new: bool = typer.Option(False, "--force-new", help=t("上传时为这个视频再建一个笔记本。", "When uploading, create another notebook for this video.")),
    merge_sources: bool = typer.Option(
        False, "--merge-sources",
        help=t("仅自动上传时：把相邻分 P 合并成尽量少的来源（与 import 的同名参数相同）。",
               "Only for automatic upload: merge consecutive parts into the fewest sources (same as import's option).")),
    as_json: bool = typer.Option(False, "--json", help=_JSON_HELP),
    wait: float = typer.Option(0.0, "--wait", min=0.0, metavar="SECONDS", help=_WAIT_HELP),
):
    from bili2nb import prepare as prep
    from bili2nb import uploadfolder as uf

    interactive = _is_tty() and not as_json
    _require_tools_first(as_json)
    _hold_video(url, wait, "run", as_json)
    try:
        if merge is False and (source_limit is not None or max_file_mb is not None):
            raise Bili2nbError("INVALID_URL", t("--no-merge 不能和 --source-limit / --max-file-mb 同时使用。",
                                                "--no-merge cannot be combined with --source-limit / --max-file-mb."))
        if source_limit is not None:
            prep.validate_source_limit(source_limit)
        prep.parse_max_file_mb(max_file_mb)
    except Bili2nbError as e:
        raise _fail(e, as_json) from None

    # 1. convert locally: no login check, no first-run setup question
    res = _convert_phase(url, frames=frames.value, output=output, part=part, audio_only=audio_only, as_json=as_json)
    n_parts = len(res.get("parts") or [1])
    if not as_json:
        _print_convert(res, with_folder=False)

    # 2. optional merge into <BV>-upload/merged
    out_root = (output or config.default_output_root()).expanduser()
    merged: dict = {"merged_dir": None, "merged_files": [], "merged_count": 0}
    n_files = len(res.get("upload_files") or [])
    if res.get("upload_dir"):
        do_merge, lim_text, mb_text = _decide_merge(
            n_files, n_parts, merge=merge, source_limit=source_limit, max_file_mb=max_file_mb, interactive=interactive)
        if do_merge:
            try:
                limit = prep.validate_source_limit(lim_text if lim_text is not None else DEFAULT_MERGE_LIMIT)
                merged = prep.merge_upload_folder(
                    out_root, res["video_id"], res["video_title"], res.get("part_count") or n_parts,
                    source_limit=limit, max_file_bytes=prep.parse_max_file_mb(mb_text),
                    merge=n_files <= limit, log=lambda m: typer.echo(m, err=True),
                    current=[p for p in (uf.part_from_result(r, res["video_title"]) for r in res.get("parts") or [])
                             if p])
            except Bili2nbError as e:
                raise _fail(e, as_json) from None
            merged["part_count"] = res.get("part_count") or n_parts
            if not as_json:
                lines = prep.guidance_lines(merged) or [t(
                    f"没有需要合并的分 P（{n_files} 个文件已不超过上限 {limit}）。",
                    f"Nothing to merge ({n_files} file(s) are already within the limit of {limit}).")]
                typer.echo("\n".join(lines))
                if merged["merged_dir"]:
                    typer.echo(t("合并文件夹：", "Merged folder: ") + merged["merged_dir"])

    # 3. optional upload (the ONLY place that may touch login code)
    if upload is None:
        want_upload = interactive and typer.confirm(
            t("要现在自动上传到 NotebookLM 吗？（需要先登录 Google；不上传的话直接手动拖文件即可）",
              "Upload to NotebookLM automatically now? (needs a Google sign-in; otherwise just drag the files in by hand)"),
            default=False)
    else:
        want_upload = upload
    if want_upload and not _confirm_multi_part_upload(n_parts, interactive):
        want_upload = False
    job = None
    if want_upload:
        _require_upload_after_convert(res, as_json)
        _ensure_setup(interactive)
        job = _upload_job(url=url, frames=frames.value, output=output, part=part, audio_only=audio_only,
                          keep_files=keep_files, force_new=force_new, merge_sources=merge_sources,
                          source_limit=source_limit, as_json=as_json)
    if as_json:
        extra = {"merged": bool(merged["merged_count"]), "merged_dir": merged["merged_dir"],
                 "merged_file_count": merged["merged_count"],
                 "merged_files": [f["name"] for f in merged["merged_files"]], "uploaded": job is not None}
        # after an upload the object is the import job (as `import --json` prints it); otherwise the convert result
        out = {**job, **extra} if job is not None else {**res, **extra}
        if job is not None:
            for k in ("upload_dir", "upload_dir_url"):
                out.setdefault(k, res.get(k))
        sys.stdout.write(json.dumps(out, ensure_ascii=False, default=str) + "\n")
        return
    if job is not None:
        _print_job(job)
    elif res.get("upload_dir"):
        _print_folder(res)


@app.command(
    "import",
    short_help=t("明确要自动上传：转换后新建 NotebookLM 笔记本并上传，等到 READY。",
                 "Explicit automatic upload: convert, create a NotebookLM notebook, upload, wait until READY."),
    help=t("明确要自动上传：先本地转换（不需要登录），再检查登录、新建 NotebookLM 笔记本并上传，等到 READY"
           "（需要先登录一次 Google）。这个命令不会再问要不要合并或上传；多 P 视频会先给出手动上传更稳的提醒。"
           "只想要可直接上传的文件夹时用 convert（无需登录）；上传失败时也可以从 <BV号>-upload 文件夹手动上传。",
           "Explicit automatic upload: convert locally first (no login), then check the login, create a NEW "
           "NotebookLM notebook, upload and wait until READY (needs a one-time Google sign-in). It does not ask "
           "about merging or uploading; for multi-part videos it first warns that uploading by hand is more "
           "reliable. Use convert (no login) when you only want the ready-to-upload folder; if an upload fails you "
           "can also upload by hand from the <BV>-upload folder."),
)
def import_(
    url: str = typer.Argument(..., help=_URL_HELP),
    frames: Frames = typer.Option(Frames.auto, "--frames", help=_FRAMES_HELP),
    output: Path = typer.Option(None, "--output", help=t("把导入的文件保留在这个目录下。", "Keep imported files under this dir.")),
    part: str = typer.Option(
        None, "--part", metavar="SPEC", help=_PART_HELP + t(" 默认：全部分 P，放进同一个笔记本。", " Default: ALL parts, one notebook.")
    ),
    audio_only: bool = typer.Option(False, "--audio-only", help=t("只作为音频来源（不要 PDF）。", "Audio source only (no PDF).")),
    keep_files: bool = typer.Option(False, "--keep-files", help=t("成功后保留本地音频和 PDF。", "Keep local audio/PDF after success.")),
    force_new: bool = typer.Option(
        False, "--force-new", help=t("为这个视频再建一个笔记本（恰好一个，包含完整的分 P）。",
               "Create another notebook for this video (exactly one, with the full part set).")
    ),
    merge_sources: bool = typer.Option(
        False, "--merge-sources",
        help=t("仅多 P：把相邻分 P 合并成尽量少的来源（音频和 PDF 各按每组不超过 190 MiB 合并），"
               "即使账号的来源上限允许每个分 P 一个来源。默认：每个分 P 一个来源，超出上限才合并。"
               "不改变任务标识：同一选择的已有导入会被复用；要重新合并导入请加 --force-new。",
               "Multi-part only: merge consecutive parts into the FEWEST sources (audio and PDF each in "
               "groups of <=190 MiB) even if the account's source limit would allow one source per part. "
               "Default: one source per part, merged only when over the limit. Does not change the job key: "
               "an existing import of the same selection is reused; add --force-new to redo it merged."),
    ),
    source_limit: str = typer.Option(
        None, "--source-limit", metavar="N",
        help=t("测试用：按账号每个笔记本最多 N 个来源（N >= 2）来规划，例如 --source-limit 50 可预演免费账号"
               "合并分 P 的情形。只会比真实上限更严格；不改变任务标识（同一选择的已有导入会被复用）。",
               "Testing aid: plan as if the account allowed at most N sources per notebook (N >= 2), e.g. "
               "--source-limit 50 to rehearse a free account's limit when merging parts. Only ever stricter than "
               "the real limit; does not change the job key (an existing import of the same selection is reused)."),
    ),
    as_json: bool = typer.Option(False, "--json", help=_JSON_HELP),
    wait: float = typer.Option(0.0, "--wait", min=0.0, metavar="SECONDS", help=_WAIT_HELP),
):
    from bili2nb import planner

    _require_tools_first(as_json)
    _hold_video(url, wait, "import", as_json)
    try:
        planner.parse_source_limit(source_limit)  # a bad value fails before any download
    except Bili2nbError as e:
        raise _fail(e, as_json) from None
    interactive = _is_tty() and not as_json
    # conversion needs no login: it comes FIRST; the login check and the setup question come after it
    res = _convert_phase(url, frames=frames.value, output=output, part=part, audio_only=audio_only, as_json=as_json)
    if not _confirm_multi_part_upload(len(res.get("parts") or [1]), interactive):
        typer.echo(t("已取消自动上传；转换好的文件在上传文件夹里，可手动拖进 NotebookLM：",
                     "Automatic upload cancelled; the converted files are in the upload folder, drag them into NotebookLM by hand:"))
        if res.get("upload_dir"):
            _print_folder(res)
        return
    _require_upload_after_convert(res, as_json)
    _ensure_setup(interactive)
    _emit(_upload_job(url=url, frames=frames.value, output=output, part=part, audio_only=audio_only,
                      keep_files=keep_files, force_new=force_new, merge_sources=merge_sources,
                      source_limit=source_limit, as_json=as_json), as_json)


_JOB_ID_HELP = t("任务 ID", "Job id")


@app.command(
    "status",
    short_help=t("显示任务已保存的结果。", "Show the persisted result of a job."),
    help=t("显示任务已保存的结果。", "Show the persisted result of a job."),
)
def status(job_id: str = typer.Argument(..., help=_JOB_ID_HELP),
           as_json: bool = typer.Option(False, "--json", help=_JSON_HELP)):
    from bili2nb.importer import job_to_dict
    from bili2nb.jobs.db import JobStore

    job = JobStore().get(job_id)
    if job is None:
        raise _fail(Bili2nbError("JOB_NOT_FOUND", t(f"找不到任务 {job_id}。用 `bili2nb jobs` 查看。",
                                                f"Job {job_id} not found. Run `bili2nb jobs` to list jobs.")), as_json)
    res = job_to_dict(job)
    res["log_path"] = str(JobStore().path.parent / "logs" / f"{job.job_id}.log")
    _emit(res, as_json)


@app.command(
    "artifacts",
    short_help=t("只读：列出某个视频已转换好的文件（绝对路径），用于改用别的方式手动上传。",
                 "Read-only: list the already converted files of a video (absolute paths) to upload them another way."),
    help=t("只读、离线、不需要登录：列出某个视频已经转换完成的每个分 P 的音频和 PDF（绝对路径、大小）、"
           "可直接上传的文件夹 <BV号>-upload 里的文件，以及 merged 子文件夹里的合并文件。"
           "自动上传太慢或失败时，用它拿到全部文件路径，改用别的方式（例如浏览器）传到 NotebookLM，不需要重新转换。"
           "转换时用了 --output 的话，这里也要用同一个 --output。没有找到已转换的分 P 时退出码 31（NO_ARTIFACTS）。",
           "Read-only, offline, no login: list every part's converted audio and PDF (absolute paths, sizes), the files "
           "in the ready-to-upload folder <BV>-upload and the merged files in its merged subfolder. When the "
           "automatic upload is slow or failed, use this to get every file path and upload them to NotebookLM some "
           "other way (for example a browser) without converting again. If you converted with --output, pass the "
           "same --output here. Exit code 31 (NO_ARTIFACTS) when no converted part is found."),
)
def artifacts_cmd(
    url: str = typer.Argument(..., help=_URL_HELP),
    output: Path = typer.Option(None, "--output", help=_OUTPUT_ROOT_HELP),
    part: str = typer.Option(None, "--part", metavar="SPEC", help=_PART_HELP + t(
        " 默认：磁盘上已转换的全部分 P（会随多次转换累积）；指定后只列这些分 P 及其对应的上传/合并文件。",
        " Default: every part converted on disk (it accumulates over runs); with a selection only those parts "
        "and the upload/merged files built from them are listed.")),
    as_json: bool = typer.Option(False, "--json", help=_JSON_HELP),
):
    from bili2nb import artifacts as art
    from bili2nb import selection
    from bili2nb.bilibili.parser import parse_url

    try:
        ref = parse_url(normalize_input(url))
        video_id = ref.video_id
        wanted = [ref.part] if ref.part else (selection.parse_part_spec(part) if part is not None else None)
        res = art.collect((output or config.default_output_root()), video_id, wanted)
    except Bili2nbError as e:
        raise _fail(e, as_json) from None
    if as_json:
        sys.stdout.write(json.dumps(res, ensure_ascii=False) + "\n")
        return
    typer.echo(f"{res['video_id']}  {res['video_title']}  ({len(res['parts'])} part(s) converted)")
    if res["missing_parts"]:
        typer.echo(t(f"  未转换的分 P：{res['missing_parts']}", f"  Not converted: parts {res['missing_parts']}"), err=True)
    for p in res["parts"]:
        typer.echo(f"  P{p['part']:<3} {p['audio_path']}")
        if p["pdf_path"]:
            typer.echo(f"       {p['pdf_path']}")
    if res["upload_dir"]:
        typer.echo(t("上传文件夹：", "Upload folder: ") + res["upload_dir"])
    if res["merged_dir"]:
        typer.echo(t("合并文件夹：", "Merged folder: ") + res["merged_dir"])


@app.command(
    "verify",
    short_help=t("只读：核对任务记录的来源是否真的都在云端笔记本里。",
                 "Read-only: check that the sources a job recorded are really in the cloud notebook."),
    help=t("只读：读取一次云端来源列表，核对任务记录的每个来源是否都在笔记本里、状态是否 READY。"
           "不写入、不上传、不改名。全部正常退出码 0；缺失或损坏退出码 22（UPLOAD_FAILED），还在处理中退出码 23"
           "（SOURCE_NOT_READY，稍后再核对）。云端比记录多出来的来源只列在 unrecorded 里，不算问题。需要登录。",
           "Read-only: read the cloud source list once and check that every source the job recorded is in the "
           "notebook and READY. Writes, uploads and renames nothing. Exit 0 when all is well; 22 (UPLOAD_FAILED) "
           "when something is missing or damaged; 23 (SOURCE_NOT_READY) when sources are still processing (check "
           "again later). Sources in the cloud that the job did not record are only listed under unrecorded. "
           "Needs a sign-in."),
)
def verify_cmd(job_id: str = typer.Argument(..., help=_JOB_ID_HELP),
               as_json: bool = typer.Option(False, "--json", help=_JSON_HELP)):
    from bili2nb import verify as vf
    from bili2nb.notebook.adapter import NotebookAdapter

    job = _make_store().get(job_id)
    if job is None:
        raise _fail(Bili2nbError("JOB_NOT_FOUND", t(f"找不到任务 {job_id}。用 `bili2nb jobs` 查看。",
                                                f"Job {job_id} not found. Run `bili2nb jobs` to list jobs.")), as_json)
    try:
        from bili2nb import upload_support

        upload_support.require()
        res = vf.verify_job(job, NotebookAdapter(), log=lambda m: typer.echo(m, err=True))
    except Bili2nbError as e:
        raise _fail(e, as_json) from None
    code = None
    if res["status"] != "ok":
        code = "UPLOAD_FAILED" if (res["missing"] or res["error"] or not res["sources"]) else "SOURCE_NOT_READY"
        res["error_code"] = code
        res["exit_code"] = Bili2nbError(code, "").exit_code
        res["retryable"] = code in RETRYABLE_BY_AGENT
    if as_json:
        sys.stdout.write(json.dumps(res, ensure_ascii=False) + "\n")
    else:
        typer.echo(f"{res['status'].upper()}  job {res['job_id']}  {res['ready_sources']}/{res['expected_sources']} "
                   f"source(s) READY  {res['notebook_url']}")
        for r in res["sources"]:
            typer.echo(f"  {r['state']:<9} {r['title']}")
        if res["unrecorded"]:
            typer.echo(t(f"  云端另有 {len(res['unrecorded'])} 个任务没记录的来源（不算问题）。",
                         f"  The notebook also has {len(res['unrecorded'])} source(s) this job did not record (not a problem)."))
    if code:
        raise typer.Exit(res["exit_code"])


@app.command(
    "retry",
    short_help=t("从上一个检查点继续失败或中断的任务。", "Resume a failed/interrupted job from its last checkpoint."),
    help=t("从上一个检查点继续失败或中断的任务（不会重复创建笔记本或来源）。",
           "Resume a failed/interrupted job from its last checkpoint (no duplicate notebook/sources)."),
)
def retry(job_id: str = typer.Argument(..., help=_JOB_ID_HELP),
          as_json: bool = typer.Option(False, "--json", help=_JSON_HELP),
          wait: float = typer.Option(0.0, "--wait", min=0.0, metavar="SECONDS", help=_WAIT_HELP)):
    _require_tools_first(as_json)
    try:
        job = _make_store().get(job_id)
    except Exception:  # noqa: BLE001 - an unreadable job store is reported by the retry itself
        job = None
    if job is not None and job.video_id:
        _hold_video(job.video_id, wait, "retry", as_json)
    _emit(_guard(lambda: _make_importer().retry(job_id), as_json), as_json)


@app.command(
    "jobs",
    short_help=t("列出本地任务历史（最新的在前）。", "List local job history (newest first)."),
    help=t("列出本地任务历史（最新的在前）。", "List local job history (newest first)."),
)
def jobs(limit: int = typer.Option(20, "--limit", min=1, help=t("最多显示多少个任务。", "Max jobs to show.")),
         as_json: bool = typer.Option(False, "--json", help=t("只在 stdout 输出一个 JSON 数组。",
                                                              "Single JSON array on stdout."))):
    from bili2nb.importer import job_to_dict
    rows = _make_store().list(limit)
    if as_json:
        sys.stdout.write(json.dumps([job_to_dict(j) for j in rows], ensure_ascii=False) + "\n")
        return
    if not rows:
        typer.echo("(no jobs yet)")
    for j in rows:
        typer.echo(f"{j.job_id}  {j.status:<11} {j.stage:<16} {(j.notebook_id or '-')[:8]:<9} "
                   f"{(j.video_title or '')[:40]}")


def _clean_one_locked(store, job, root: Path, job_id: str | None, entry: dict) -> dict | None:
    """Delete one job's files while holding that video's lock, after re-reading the store: a `convert`/`import`
    that started since the preview must never lose its files. Returns the cleanup result, or None (and sets
    `entry["skipped"]`) when the video is busy or the job stopped being a candidate."""
    import contextlib

    from bili2nb import cleanup as cl
    from bili2nb import locking
    from bili2nb.bilibili.parser import canonical_video_id

    vid = job.video_id or (job.video_key or "").split("_")[0]
    lock = locking.video_lock(canonical_video_id(vid), command="clean") if vid else contextlib.nullcontext()
    try:
        with lock:
            fresh = store.list(1_000_000)
            now = next((p for p in cl.plan_clean(fresh, root, job_id=job_id or job.job_id) if p["job_id"] == job.job_id), None)
            if job_id is None and (now is None or now["skipped"] or not now["removed"]):
                entry["skipped"] = (now or {}).get("skipped") or t("任务状态已变化，不再需要清理。",
                                                                    "The job changed in the meantime; nothing to clean.")
                return None
            if now is not None and now["skipped"]:
                entry["skipped"] = now["skipped"]
                return None
            cur = next(j for j in fresh if j.job_id == job.job_id)
            return cl.cleanup_job_files(cur, root, protect=cl.protected_dirs(fresh, {cur.job_id}, root))
    except Bili2nbError as e:
        if e.code != "BUSY":
            raise
        entry["skipped"] = t("另一个 bili2nb 进程正在处理这个视频，没有清理。",
                             "Another bili2nb process is working on this video; not cleaned.")
        return None


@app.command(
    "clean",
    short_help=t("清理已完成或已放弃的导入任务留下的本地文件（默认只预览）。",
                 "Free leftover local files of finished/abandoned import jobs (preview unless --yes)."),
    help=t("清理已完成或已放弃的导入任务留下的本地文件（默认只预览，加 --yes 才真正删除）。\n\n"
           "会列出被更新任务取代的失败/中断任务，以及文件还留在磁盘上的已完成任务。不会动正在运行的任务、"
           "最新的失败任务（retry 要用它；除非你直接写出它的任务 ID），也不会动用 --keep-files / --output "
           "保留的文件。<BV号>-upload 文件夹里来自被清理分 P 的文件也会一并删除"
           "（只限 bili2nb 自己生成的，你放进去的文件不会动）。",
           "Free leftover local files of finished/abandoned import jobs (preview unless --yes).\n\n"
           "Lists failed/interrupted jobs that a newer job replaced, and completed jobs whose files are still on "
           "disk. Never touches running jobs, the newest failed job (`retry` needs it) unless you name its id, "
           "or anything kept via --keep-files / --output. The flat <BV>-upload folder's files that came from the "
           "removed parts go too (only files bili2nb wrote there; your own files in it are never touched)."),
)
def clean(
    job_id: str = typer.Argument(None, help=t("只清理这个任务（也允许清理最新的失败任务；见本帮助的说明）。",
                                              "Only this job (also allows the newest failed job; see --help).")),
    yes: bool = typer.Option(False, "--yes", help=t("真正删除。默认只列出（预览）。",
                                                   "Really delete. Default: only list (preview).")),
    dry_run: bool = typer.Option(False, "--dry-run", help=t("只预览、不删除（这就是默认行为；不能与 --yes 同用）。",
                                                           "Preview only, delete nothing (this is the default; "
                                                           "cannot be combined with --yes).")),
    as_json: bool = typer.Option(False, "--json", help=_JSON_HELP),
):
    if dry_run and yes:
        raise typer.BadParameter(
            t("--dry-run 只预览、不删除，--yes 才真正删除，两者不能同时使用；没有删除任何东西。",
              "--dry-run only previews and --yes really deletes, so they cannot be combined; nothing was deleted."),
            param_hint="'--dry-run' / '--yes'")
    from bili2nb import cleanup as cl
    from bili2nb.config import default_output_root
    from bili2nb.importer import human_bytes

    store = _make_store()
    jobs_all = store.list(1_000_000)
    root = default_output_root()
    try:
        entries = cl.plan_clean(jobs_all, root, job_id=job_id)
    except KeyError:
        raise _fail(Bili2nbError("JOB_NOT_FOUND", t(f"找不到任务 {job_id}。用 `bili2nb jobs` 查看。",
                                                f"Job {job_id} not found. Run `bili2nb jobs` to list jobs.")), as_json) from None
    freed = 0
    if yes:
        by_id = {j.job_id: j for j in jobs_all}
        for e in entries:
            if e["skipped"] or not e["removed"]:
                continue
            j = by_id[e["job_id"]]
            res = _clean_one_locked(store, j, root, job_id, e)
            if res is None:
                continue  # busy, or no longer a candidate once the video was locked: `e["skipped"]` says why
            e.update(removed=res["removed"], freed_bytes=res["freed_bytes"], warnings=res["warnings"],
                     kept_other_parts=res["kept_other_parts"], upload_files_removed=res["upload_files_removed"])
            freed += res["freed_bytes"]
            if res["status"] == "done":
                store.update(j.job_id, files_cleaned=True)
        total = freed
    else:
        total = sum(e["size_bytes"] for e in entries)
    if as_json:
        sys.stdout.write(json.dumps({"dry_run": not yes, "total_bytes": total, "jobs": entries},
                                    ensure_ascii=False) + "\n")
        return
    if not entries:
        typer.echo(t("没有可清理的本地文件。", "No local files to clean."))
        return
    for e in entries:
        note = f"  [{e['skipped']}]" if e["skipped"] else ""
        size = e.get("freed_bytes", e["size_bytes"])
        typer.echo(f"{e['job_id']}  {e['status']:<11} {human_bytes(size):>10}  {(e['video'] or '')[:40]}{note}")
        if e.get("upload_files_removed"):
            typer.echo(t(f"  同时删除了上传文件夹里对应的 {e['upload_files_removed']} 个文件（仅限 bili2nb 自己生成的，其它文件不动）。",
                         f"  Also removed {e['upload_files_removed']} matching file(s) from the upload folder "
                         "(only files bili2nb wrote; anything else is left alone)."))
        for w in e.get("warnings", []):
            typer.echo(f"  warning: {w}")
    if yes:
        typer.echo(t(f"已清理，释放 {human_bytes(total)}。", f"Cleaned, freed {human_bytes(total)}."))
    else:
        typer.echo(t(f"可释放 {human_bytes(total)}。这是预览；加 --yes 才会真正删除。",
                     f"Can free {human_bytes(total)}. This is a preview; add --yes to actually delete."))
