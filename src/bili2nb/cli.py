from __future__ import annotations

import json
import os
import sys
from enum import Enum
from pathlib import Path

import typer
from typer.core import TyperGroup

from bili2nb import config
from bili2nb.bilibili.parser import normalize_input
from bili2nb.errors import Bili2nbError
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


class _DefaultImportGroup(TyperGroup):
    """yt-dlp style: `bili2notebooklm <URL|BV号> [options]` == `bili2notebooklm import ...`.

    If the first argument is not a known sub-command (or a group-level flag), it is treated
    as the arguments of `import`. Known sub-commands are never hijacked.
    """

    def main(self, *args, **kwargs):
        ensure_utf8_streams()
        return super().main(*args, **kwargs)

    def parse_args(self, ctx, args):
        if args and args[0] not in self.commands and args[0] not in _GROUP_FLAGS:
            args = ["import", *args]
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
           "核心：bili2notebooklm convert <B站链接 或 BV号>（本地完成，无需登录）得到一个按播放顺序命名、"
           "可直接上传的文件夹 <BV号>-upload。\n\n"
           "可选：bili2notebooklm <B站链接 或 BV号>（即 import）自动新建 NotebookLM 笔记本并上传"
           "（先登录一次 Google，首次运行会引导设置）。需要合并分P以满足来源数量上限时用 prepare。\n\n"
           "多P（分P）视频默认处理全部分P；用 ?p=N 或 --part（8、8-27、1,3,5、1-3,7）只选一部分。",
           "Bilibili video -> audio + keyframe PDF, ready to drag into NotebookLM, Tencent ima or any other "
           "knowledge base.\n\n"
           "Core: bili2notebooklm convert <Bilibili URL or BV id> (all local, no login) gives a ready-to-upload "
           "folder <BV>-upload named in playback order.\n\n"
           "Optional: bili2notebooklm <Bilibili URL or BV id> (that is import) creates a NotebookLM notebook and "
           "uploads automatically (sign in to Google once; the first run guides you through setup). Use prepare "
           "to merge parts to fit a source limit.\n\n"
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
        out = {"status": "failed", "error_code": err.code, "message": err.message}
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


def _make_store():
    from bili2nb.jobs.db import JobStore

    return JobStore()


def _setup_flow(work_dir: Path | None, browser: str | None, login: bool | None, as_json: bool) -> dict:
    """Choose the work dir and (optionally) log in to Google. `login=None` means ask."""
    interactive_dir = work_dir is None
    if interactive_dir:
        current = config.data_dir()
        typed = typer.prompt(t("工作目录（存放任务记录和临时文件，回车使用默认）",
                            "Work directory (job records and temp files; press Enter for the default)"),
                          default=str(current))
        work_dir = Path(typed.strip() or str(current))
    chosen = config.save_work_dir(work_dir)
    if not as_json:
        typer.echo(t(f"工作目录: {chosen}", f"Work directory: {chosen}"))
        if os.environ.get("BILI2NB_HOME"):
            typer.echo(t("  注意：环境变量 BILI2NB_HOME 已设置，它会优先于这里的设置。",
                         "  Note: the BILI2NB_HOME environment variable is set and takes precedence over this."), err=True)
    state = "skipped"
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
    from bili2nb.notebook import auth

    auth.login_with_fallback(
        browser, interactive=interactive, confirm=lambda msg: typer.confirm(msg, default=False)
    )


def _make_importer():
    from bili2nb.importer import Importer
    from bili2nb.jobs.db import JobStore
    from bili2nb.notebook.adapter import NotebookAdapter

    return Importer(JobStore(), NotebookAdapter())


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
    from bili2nb.notebook.adapter import NotebookAdapter

    try:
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
           "自动上传（import）是可选的；需要合并文件以满足来源数量上限时用 prepare。",
           "Convert locally (the core feature, no login): per part audio + keyframe PDF, plus ONE ready-to-upload "
           "folder <output>/<BV>-upload/ (one audio + one PDF per part, named with the part number and title) to "
           "drag into NotebookLM, Tencent ima or any other knowledge base. Automatic upload (import) is "
           "optional; use prepare to merge files to fit a source limit."),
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
):
    from bili2nb import uploadfolder as uf
    from bili2nb.batch import convert_parts
    from bili2nb.config import default_output_root

    _require_tools_first(as_json)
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
    if res.get("upload_dir"):  # LAST: the folder path, then its file:// link
        typer.echo("\n".join(uf.summary_lines(
            {"files": res["upload_files"], "upload_dir": res["upload_dir"], "upload_dir_url": res["upload_dir_url"]},
            tty=_is_tty())))


@app.command(
    "prepare",
    short_help=t("无需登录：把分 P 合并到不超过来源上限，放进一个文件夹。",
                 "No login: merge parts to fit a source limit, in one folder."),
    help=t("无需登录：把分 P 合并成不超过来源数量上限的文件，放进一个文件夹自己拖进 NotebookLM。"
           "分 P 不多、不需要合并时，直接用 convert 就有逐 P 的可上传文件夹。",
           "No login: merge parts into at most as many files as a source limit allows and put them in ONE folder "
           "to drag into NotebookLM yourself. When you do not need merging, convert already leaves a per-part "
           "ready-to-upload folder."),
)
def prepare_cmd(
    url: str = typer.Argument(..., help=_URL_HELP),
    frames: Frames = typer.Option(Frames.auto, "--frames", help=_FRAMES_HELP),
    output: Path = typer.Option(None, "--output", help=_OUTPUT_ROOT_HELP),
    part: str = typer.Option(None, "--part", metavar="SPEC", help=_PART_HELP + _ALL_PARTS),
    audio_only: bool = typer.Option(False, "--audio-only", help=_AUDIO_ONLY_HELP),
    source_limit: str = typer.Option(
        None, "--source-limit", metavar="N",
        help=t("上传文件夹里最多放多少个文件（默认 50 = NotebookLM 免费账号）。",
               "Max number of files in the upload folder (default 50 = free NotebookLM account).")),
    max_file_mb: str = typer.Option(
        None, "--max-file-mb", metavar="N",
        help=t("单个文件最大多少 MB（默认 190；NotebookLM 自己的上限是 200）。",
               "Max size of one file in MB (default 190; NotebookLM's own limit is 200).")),
    merge_sources: bool = typer.Option(
        False, "--merge-sources",
        help=t("尽量合并成最少的文件（受单文件大小上限限制）。",
               "Merge parts into as FEW files as the size limit allows.")),
    as_json: bool = typer.Option(False, "--json", help=_JSON_HELP),
):
    from bili2nb import prepare as prep

    _require_tools_first(as_json)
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


@app.command(
    "import",
    short_help=t("可选：自动新建 NotebookLM 笔记本并上传，等到 READY。",
                 "Optional: create a NotebookLM notebook, upload and wait until READY."),
    help=t("可选：转换后自动新建 NotebookLM 笔记本并上传，等到 READY（需要先登录一次 Google）。"
           "只想要可直接上传的文件夹时用 convert（无需登录）；上传失败时也可以从 <BV号>-upload 文件夹手动上传。",
           "Optional: convert, then create a NEW NotebookLM notebook, upload and wait until READY (needs a one-time "
           "Google sign-in). Use convert (no login) when you only want the ready-to-upload folder; if an upload "
           "fails you can also upload by hand from the <BV>-upload folder."),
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
):
    _require_tools_first(as_json)
    _ensure_setup(sys.stdin.isatty() and sys.stdout.isatty() and not as_json)

    def go():
        return _make_importer().run(
            normalize_input(url), frames_mode=frames.value, part=part, audio_only=audio_only,
            output=str(output) if output else None, keep_files=keep_files, force_new=force_new,
            merge_sources=merge_sources, source_limit=source_limit,
        )

    _emit(_guard(go, as_json), as_json)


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
    "retry",
    short_help=t("从上一个检查点继续失败或中断的任务。", "Resume a failed/interrupted job from its last checkpoint."),
    help=t("从上一个检查点继续失败或中断的任务（不会重复创建笔记本或来源）。",
           "Resume a failed/interrupted job from its last checkpoint (no duplicate notebook/sources)."),
)
def retry(job_id: str = typer.Argument(..., help=_JOB_ID_HELP),
          as_json: bool = typer.Option(False, "--json", help=_JSON_HELP)):
    _require_tools_first(as_json)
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
            res = cl.cleanup_job_files(j, root, protect=cl.protected_dirs(jobs_all, {j.job_id}, root))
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
