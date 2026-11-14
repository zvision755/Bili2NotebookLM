"""`bili2nb prepare`: build ONE flat folder of upload-ready files for dragging into NotebookLM by hand.

Login-free by design: this module (and everything it imports) never touches `bili2nb.notebook`,
`notebooklm`, the jobs database or any login state.

Flow: convert the selected parts locally (cached, shared with `convert`) -> plan with the same planner
`import` uses (per part when it fits, else aligned balanced groups) -> write the files, with readable,
unique, playback-ordered names, into `<output root>/<BV>-upload/`.

The folder is a SIBLING of `<BV>/` on purpose: `clean`, the batch manifest and cache lookups only look
inside `<BV>/`, so they can never mistake it for a part folder, and a later `import` ignores it.
Files in it are hardlinks to (or copies of) the per-part cache, or freshly merged files; never symlinks,
so deleting any of them cannot damage the cache. A small hidden manifest records which files are ours:
a rerun removes exactly those and never an unknown file.
"""

from __future__ import annotations

import json
import math
import os
import re
import secrets
import shutil
import time
from collections.abc import Callable
from pathlib import Path

from bili2nb import batch, planner
from bili2nb.bilibili.parser import safe_name
from bili2nb.config import default_output_root
from bili2nb.errors import Bili2nbError
from bili2nb.i18n import t
from bili2nb.media import frames as frames_mod
from bili2nb.media import merge as merge_mod
from bili2nb.planner import GROUP_MAX_BYTES, MB

UPLOAD_MANIFEST = ".bili2nb-upload.json"
NOTEBOOKLM_FILE_LIMIT_MB = 200
DEFAULT_SOURCE_LIMIT = planner.DEFAULT_SOURCE_LIMIT
_TITLE_LEN = 40


def _stderr(msg: str) -> None:
    import sys

    print(msg, file=sys.stderr, flush=True)


# ------------------------------------------------------------------------------ option parsing
def validate_source_limit(value) -> int:
    text = str(value).strip()
    if isinstance(value, bool) or not re.fullmatch(r"\d+", text) or int(text) < 1:
        raise Bili2nbError("INVALID_URL", t(f"--source-limit {value!s} 无效：需要不小于 1 的整数（例如 --source-limit 50）。",
                                            f"--source-limit {value!s} is invalid: use an integer of at least 1 (e.g. --source-limit 50)."))
    return int(text)


def parse_max_file_mb(value) -> int:
    """`--max-file-mb`: a number in (0, 200]; None = the planner's safety value (190 MiB)."""
    if value is None:
        return GROUP_MAX_BYTES
    try:
        mb = float(str(value).strip())
    except ValueError:
        mb = math.nan
    if not math.isfinite(mb) or mb <= 0 or mb > NOTEBOOKLM_FILE_LIMIT_MB:
        raise Bili2nbError("INVALID_URL", t(f"--max-file-mb {value!s} 无效：需要大于 0 且不超过 {NOTEBOOKLM_FILE_LIMIT_MB} 的数字。",
                                            f"--max-file-mb {value!s} is invalid: use a number above 0 and at most {NOTEBOOKLM_FILE_LIMIT_MB}."))
    return max(1, int(mb * MB))


# ------------------------------------------------------------------------------------- naming
def _label(parts: list[int], width: int) -> str:
    def p(n: int) -> str:
        return f"P{n:0{width}d}"

    if len(parts) == 1:
        return p(parts[0])
    if parts == list(range(parts[0], parts[0] + len(parts))):
        return f"{p(parts[0])}-{p(parts[-1])}"
    if len(parts) <= 3:
        return "+".join(p(n) for n in parts)
    return f"{p(parts[0])}-{p(parts[-1])} ({len(parts)})"


def _file_name(parts: list[int], width: int, title: str, ext: str) -> str:
    return f"{_label(parts, width)} {safe_name(title, _TITLE_LEN)}{ext}"


def _hardlink_or_copy(src: Path, dst: Path) -> None:
    try:
        os.link(src, dst)
    except OSError:
        shutil.copy2(src, dst)


# ------------------------------------------------------------------------------- our manifest
def _read_ours(up: Path) -> list[str]:
    try:
        doc = json.loads((up / UPLOAD_MANIFEST).read_text(encoding="utf-8"))
        files = doc.get("files", [])
    except (OSError, ValueError, AttributeError):
        return []
    return [n for n in files if isinstance(n, str) and n and n == Path(n).name and not n.startswith(".")]


def _remove_ours(up: Path) -> None:
    for name in _read_ours(up):
        f = up / name
        if f.is_file() or f.is_symlink():
            f.unlink(missing_ok=True)


def _free_name(up: Path, name: str, taken: set[str]) -> str:
    """Never overwrite a file we do not own: pick `name (2)` instead."""
    if name not in taken and not (up / name).exists() and not (up / name).is_symlink():
        return name
    stem, ext = os.path.splitext(name)
    i = 2
    while True:
        cand = f"{stem} ({i}){ext}"
        if cand not in taken and not (up / cand).exists() and not (up / cand).is_symlink():
            return cand
        i += 1


# ----------------------------------------------------------------------------------- main API
def _part_files(results: list[dict], series: str) -> list[planner.PartFiles]:
    files = []
    for r in results:
        audio = Path(r["audio_path"])
        pdf = r.get("pdf_path") if r.get("visual", {}).get("status") == "ok" else None
        pdf_size = Path(pdf).stat().st_size if pdf and Path(pdf).is_file() else 0
        files.append(planner.PartFiles(
            r["part"], (r.get("part_title") or series), float(r.get("duration_sec") or 0), str(audio),
            audio.stat().st_size, pdf if pdf_size else None, pdf_size))
    return files


def _infeasible_hint(e: Bili2nbError) -> Bili2nbError:
    hint = t(" 也可以用 --source-limit 调高上限（需与你的账号实际额度相符）。",
             " You can also raise --source-limit (it must match what your account really allows).")
    return Bili2nbError(e.code, e.message + hint, detail=e.detail, extra=e.extra)


def prepare_upload(
    url: str,
    *,
    output_root: Path | None = None,
    frames_mode: str = "auto",
    part: int | str | None = None,
    audio_only: bool = False,
    source_limit: int = DEFAULT_SOURCE_LIMIT,
    max_file_bytes: int | None = None,
    merge: bool = False,
    log: Callable[[str], None] = _stderr,
    plan_fn=None,
    convert_fn=None,
    sleep: Callable[[float], None] = time.sleep,
    backoff_base: float = 2.0,
) -> dict:
    source_limit = validate_source_limit(source_limit)
    max_bytes = GROUP_MAX_BYTES if max_file_bytes is None else max_file_bytes
    out_root = (output_root or default_output_root()).expanduser().absolute()
    res = batch.convert_parts(
        url, output_root=out_root, frames_mode=frames_mode, part=part, audio_only=audio_only, log=log,
        plan_fn=plan_fn, convert_fn=convert_fn, sleep=sleep, backoff_base=backoff_base)
    results = res["parts"]
    series = res["video_title"]
    video_id = res["video_id"]
    total = res["part_count"]
    width = max(3, len(str(total)))
    parts = _part_files(results, series)
    by_part = {p.part: p for p in parts}

    try:
        plan = planner.plan_uploads(parts, limit=source_limit, video_title=series, total_parts=total,
                                    limit_origin="override", group_max=max_bytes, merge=merge)
    except Bili2nbError as e:
        raise (_infeasible_hint(e) if e.code == "UPLOAD_PLAN_INFEASIBLE" else e) from None
    for it in plan["items"]:
        if not it["merge"] and it["bytes"] > max_bytes:
            raise _infeasible_hint(Bili2nbError(
                "UPLOAD_PLAN_INFEASIBLE",
                t(f"P{it['parts'][0]} 的{'音频' if it['kind'] == 'audio' else 'PDF'}单个文件就有 {it['bytes'] / MB:.1f} MB，"
                  f"超过单文件上限 {max_bytes / MB:.1f} MB，无法再拆分。请调高 --max-file-mb 或用 --part 排除该分 P。",
                  f"The {it['kind']} file of P{it['parts'][0]} alone is {it['bytes'] / MB:.1f} MB, over the "
                  f"per-file limit of {max_bytes / MB:.1f} MB and cannot be split. Raise --max-file-mb or leave "
                  "that part out with --part.")))

    up = out_root / f"{video_id}-upload"
    created_dir = not up.exists()
    up.mkdir(parents=True, exist_ok=True)
    staging = up / f".staging-{secrets.token_hex(3)}"
    staging.mkdir()
    staged: list[tuple[str, dict]] = []  # (staged file name, file entry)
    try:
        audio_at: dict[int, tuple[str, float]] = {}
        items = sorted(plan["items"], key=lambda i: i["kind"] != "audio")  # audio first: PDFs refer to it
        for it in items:
            members = it["parts"]
            title = series if it["merge"] else (by_part[members[0]].title or series)
            ext = Path(it["path"]).suffix if not it["merge"] else (".m4a" if it["kind"] == "audio" else ".pdf")
            name = _file_name(members, width, title, ext)
            if not it["merge"]:
                dst = staging / name
                _hardlink_or_copy(Path(it["path"]), dst)
                final = name
            elif it["kind"] == "audio":
                log(t(f"合并音频：{_label(members, width)}", f"Merging audio: {_label(members, width)}"))
                m = merge_mod.merge_audio([Path(by_part[n].audio_path) for n in members], staging / name,
                                          max_bytes=max_bytes)
                final = m.path.name
                for n, off in zip(members, m.offsets, strict=True):
                    audio_at[n] = (final, off)
            else:
                log(t(f"合并 PDF：{_label(members, width)}", f"Merging PDF: {_label(members, width)}"))
                notes = []
                for n in members:
                    if n in audio_at:
                        fname, off = audio_at[n]
                        notes.append(t(f"P{n:0{width}d} 在音频《{fname}》中从 {frames_mod.hms(off)} 开始",
                                       f"P{n:0{width}d} starts at {frames_mod.hms(off)} in audio \"{fname}\""))
                labels = [f"P{n:0{width}d} | {by_part[n].title}" for n in members]
                merge_mod.merge_pdfs([Path(by_part[n].pdf_path) for n in members], labels, staging / name,
                                     title=series, note_lines=notes, max_bytes=max_bytes)
                final = name
            staged.append((final, {"kind": it["kind"], "parts": list(members)}))

        _remove_ours(up)  # only now: a failed build above leaves the previous folder content intact
        entries, taken = [], set()
        for name, meta in sorted(staged, key=lambda s: s[0]):
            target = _free_name(up, name, taken)
            taken.add(target)
            os.replace(staging / name, up / target)
            entries.append({"name": target, "path": str(up / target), "bytes": (up / target).stat().st_size, **meta})
        entries.sort(key=lambda e: e["name"])
        doc = {"schema": 1, "video_id": video_id, "files": [e["name"] for e in entries]}
        tmp = up / f".{UPLOAD_MANIFEST}.{secrets.token_hex(3)}.tmp"
        tmp.write_text(json.dumps(doc, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, up / UPLOAD_MANIFEST)
    except BaseException:
        if created_dir and not _read_ours(up):
            shutil.rmtree(up, ignore_errors=True)
        raise
    finally:
        shutil.rmtree(staging, ignore_errors=True)

    warnings = list(res.get("warnings", []))
    if any(r.get("visual", {}).get("status") != "ok" for r in results) and not audio_only and frames_mode != "none":
        warnings.append(t("部分分 P 没有关键帧 PDF（只有音频）。", "Some parts have no keyframe PDF (audio only)."))
    return {
        "status": "ok", "video_id": video_id, "video_title": series, "selection": res["selection"],
        "output_dir": str(out_root / video_id), "upload_dir": str(up), "upload_dir_url": up.as_uri(),
        "source_limit": source_limit, "max_file_bytes": max_bytes, "strategy": plan["strategy"],
        "total_bytes": sum(e["bytes"] for e in entries), "files": entries, "warnings": warnings,
    }


# ------------------------------------------------------------------------------------ output
def _size(n: int) -> str:
    return f"{n / MB:.1f} MB" if n >= MB else f"{n / 1024:.1f} KB"


def render_summary(res: dict, *, tty: bool) -> str:
    """Human summary. The folder (path, then file:// URL) comes LAST, each on its own line, so a terminal
    can Cmd/Ctrl-click it. OSC 8 escape codes are only added for a real terminal."""
    n = len(res["files"])
    total = sum(f["bytes"] for f in res["files"])
    lines = [
        f"OK  {res['video_title']}",
        t(f"  共 {n} 个文件 / 上限 {res['source_limit']}，合计 {_size(total)}（单文件上限 {_size(res['max_file_bytes'])}）",
          f"  {n} file(s) / limit {res['source_limit']}, {_size(total)} in total (max {_size(res['max_file_bytes'])} per file)"),
    ]
    lines += [f"    {f['name']}   {_size(f['bytes'])}" for f in res["files"]]
    lines += [f"  warning: {w}" for w in res.get("warnings", [])]
    lines.append(t("下一步：打开 NotebookLM，新建笔记本，把下面文件夹里的文件拖进去（可先删掉不想要的）。",
                   "Next: open NotebookLM, create a notebook and drag the files from the folder below into it "
                   "(delete any you do not want first)."))
    lines.append(t("上传文件夹（按住 Cmd/Ctrl 点击链接可打开）：", "Upload folder (Cmd/Ctrl-click the link to open it):"))
    lines.append(res["upload_dir"])
    url = res["upload_dir_url"]
    lines.append(f"\x1b]8;;{url}\x1b\\{url}\x1b]8;;\x1b\\" if tty else url)
    return "\n".join(lines)
