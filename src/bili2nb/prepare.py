"""`bili2nb prepare`: build ONE flat folder of upload-ready files for dragging into NotebookLM by hand.

Login-free by design: this module (and everything it imports) never touches `bili2nb.notebook`,
`notebooklm`, the jobs database or any login state.

Flow: convert the selected parts locally (cached, shared with `convert`) -> the root of
`<output root>/<BV>-upload/` gets every part's own audio + PDF (readable, unique, playback-ordered names)
-> plan with the same planner `import` uses (per part when it fits, else aligned balanced groups) and write
ONLY the merged files into `<BV>-upload/merged/`. The root is never changed by merging (2026-11-16 layout).

The folder is a SIBLING of `<BV>/` on purpose: `clean`, the batch manifest and cache lookups only look
inside `<BV>/`, so they can never mistake it for a part folder, and a later `import` ignores it.
Files in it are hardlinks to (or copies of) the per-part cache, or freshly merged files; never symlinks,
so deleting any of them cannot damage the cache. A small hidden manifest records which files are ours:
a rerun removes exactly those and never an unknown file.
"""

from __future__ import annotations

import math
import re
import time
from collections.abc import Callable
from pathlib import Path

from bili2nb import batch, planner
from bili2nb import uploadfolder as uf
from bili2nb.config import default_output_root
from bili2nb.errors import Bili2nbError
from bili2nb.i18n import t
from bili2nb.media import frames as frames_mod
from bili2nb.media import merge as merge_mod
from bili2nb.planner import GROUP_MAX_BYTES, MB

UPLOAD_MANIFEST = uf.UPLOAD_MANIFEST
NOTEBOOKLM_FILE_LIMIT_MB = 200
DEFAULT_SOURCE_LIMIT = planner.DEFAULT_SOURCE_LIMIT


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


def plan_merge(parts: list[planner.PartFiles], *, series: str, total_parts: int, source_limit: int,
               max_bytes: int, merge: bool) -> dict:
    """The upload plan for `parts` (same planner `import` uses). Raises UPLOAD_PLAN_INFEASIBLE BEFORE any file
    is written. `merge=True` merges into the fewest files even when the parts already fit the limit."""
    try:
        plan = planner.plan_uploads(parts, limit=source_limit, video_title=series, total_parts=total_parts,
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
    return plan


def folder_parts(out_root: Path, video_id: str, series: str,
                 current: list[uf.UploadPart] | None = None) -> list[planner.PartFiles]:
    """The parts currently in the upload folder's root (= every part of the BV converted OK in the cache,
    overlaid with `current`, the parts the caller just produced)."""
    out = []
    for p in uf.gather_parts(out_root, video_id, series, current or []):
        pdf = p.pdf_path if p.pdf_path is not None and p.pdf_path.is_file() else None
        out.append(planner.PartFiles(
            p.part, p.title or series, 0.0, str(p.audio_path), p.audio_path.stat().st_size,
            str(pdf) if pdf else None, pdf.stat().st_size if pdf else 0))
    return out


def merge_summary(plan: dict, parts: list[planner.PartFiles], merged_files: list[dict], *, source_limit: int) -> dict:
    """What the user needs to know to upload by hand: which parts were merged, which single-part files in the
    root still have to go, and the counts (merged files + remaining root files <= the limit)."""
    merged_parts = sorted({n for it in plan["items"] if it["merge"] for n in it["parts"]})
    gone = set(merged_parts)
    remaining = [p for p in parts if p.part not in gone]
    remaining_files = sum(1 + (1 if p.pdf_path else 0) for p in remaining)
    return {"merged_count": len(merged_files), "merged_parts": merged_parts,
            "remaining_parts": [p.part for p in remaining], "remaining_file_count": remaining_files,
            "upload_total_count": len(merged_files) + remaining_files, "source_limit": source_limit}


def write_merge(out_root: Path, video_id: str, series: str, total_parts: int, parts: list[planner.PartFiles],
                plan: dict, *, max_bytes: int, source_limit: int,
                log: Callable[[str], None] = _stderr) -> dict:
    """Write ONLY the merged files of `plan` into `<BV>-upload/merged/` (replacing the old ones). The root is
    not touched. A plan without merges clears an older `merged/`."""
    by_part = {p.part: p for p in parts}
    width = uf.number_width(max([total_parts or 0, *by_part]))
    up = uf.upload_dir_for(out_root, video_id)

    def build(staging: Path) -> list[tuple[str, dict]]:
        staged: list[tuple[str, dict]] = []
        audio_at: dict[int, tuple[str, float]] = {}
        items = sorted((i for i in plan["items"] if i["merge"]), key=lambda i: i["kind"] != "audio")
        for it in items:
            members = it["parts"]
            ext = ".m4a" if it["kind"] == "audio" else ".pdf"
            name = uf.file_name(members, width, series, ext)
            lab = uf.label(members, width)
            if it["kind"] == "audio":
                log(t(f"合并音频：{lab}", f"Merging audio: {lab}"))
                m = merge_mod.merge_audio([Path(by_part[n].audio_path) for n in members], staging / name,
                                          max_bytes=max_bytes)
                final = m.path.name
                for n, off in zip(members, m.offsets, strict=True):
                    audio_at[n] = (final, off)
            else:
                log(t(f"合并 PDF：{lab}", f"Merging PDF: {lab}"))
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
        return staged

    entries = uf.write_merged(up, video_id, build)
    return {"merged_dir": str(up / uf.MERGED_DIRNAME) if entries else None, "merged_files": entries,
            **merge_summary(plan, parts, entries, source_limit=source_limit)}


def merge_upload_folder(out_root: Path, video_id: str, series: str, total_parts: int, *, source_limit: int,
                        max_file_bytes: int | None = None, merge: bool = False,
                        current: list[uf.UploadPart] | None = None,
                        log: Callable[[str], None] = _stderr) -> dict:
    """Merge adjacent parts of an ALREADY BUILT upload folder (see `uf.build_unmerged`) into `merged/`."""
    max_bytes = GROUP_MAX_BYTES if max_file_bytes is None else max_file_bytes
    out_root = Path(out_root).expanduser().absolute()
    parts = folder_parts(out_root, video_id, series, current)
    plan = plan_merge(parts, series=series, total_parts=total_parts, source_limit=source_limit,
                      max_bytes=max_bytes, merge=merge)
    res = write_merge(out_root, video_id, series, total_parts, parts, plan, max_bytes=max_bytes,
                      source_limit=source_limit, log=log)
    return {**res, "strategy": plan["strategy"], "max_file_bytes": max_bytes}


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
    parts = _part_files(results, series)
    plan_merge(parts, series=series, total_parts=total, source_limit=source_limit, max_bytes=max_bytes,
               merge=merge)  # fail BEFORE any folder is written

    # root: every converted part, one audio + one PDF each (never changed by merging)
    uf.attach_to_convert_result(res, out_root)
    if not res.get("upload_dir"):
        raise Bili2nbError("MEDIA_ERROR", res.get("upload_dir_error") or t("没能生成上传文件夹。",
                                                                            "Could not build the upload folder."))
    current = [p for p in (uf.part_from_result(r, series) for r in results) if p]
    merged = merge_upload_folder(out_root, video_id, series, total, source_limit=source_limit,
                                 max_file_bytes=max_bytes, merge=merge, current=current, log=log)
    up = Path(res["upload_dir"])
    root_files = uf.root_entries(up)
    warnings = list(res.get("warnings", []))
    if any(r.get("visual", {}).get("status") != "ok" for r in results) and not audio_only and frames_mode != "none":
        warnings.append(t("部分分 P 没有关键帧 PDF（只有音频）。", "Some parts have no keyframe PDF (audio only)."))
    return {
        "status": "ok", "video_id": video_id, "video_title": series, "selection": res["selection"],
        "output_dir": str(out_root / video_id), "upload_dir": str(up), "upload_dir_url": up.as_uri(),
        "part_count": total, "source_limit": source_limit, "max_file_bytes": max_bytes, "strategy": merged["strategy"],
        "total_bytes": sum(e["bytes"] for e in root_files) + sum(e["bytes"] for e in merged["merged_files"]),
        "files": root_files, "merged_dir": merged["merged_dir"], "merged_files": merged["merged_files"],
        "merged_count": merged["merged_count"], "merged_parts": merged["merged_parts"],
        "remaining_parts": merged["remaining_parts"], "remaining_file_count": merged["remaining_file_count"],
        "upload_total_count": merged["upload_total_count"], "warnings": warnings,
    }


def guidance_lines(res: dict) -> list[str]:
    """How to upload after merging: the merged files first, then the root files from the first unmerged part.
    Empty when nothing was merged. `res` needs merged_count / merged_parts / remaining_parts /
    remaining_file_count / upload_total_count / source_limit and the video's part count."""
    if not res.get("merged_count"):
        return []
    width = uf.number_width(max([res.get("part_count") or 0, *res["merged_parts"], *res["remaining_parts"]]))
    mp = res["merged_parts"]
    rem = res["remaining_parts"]
    n, m, total, limit = res["merged_count"], res["remaining_file_count"], res["upload_total_count"], res["source_limit"]
    lines = [t(f"合并完成：merged/ 里有 {n} 个文件，已合并了 {uf.runs_text(mp, width)}（共 {len(mp)} 个分 P）。",
               f"Merged: merged/ holds {n} file(s), covering {uf.runs_text(mp, width)} ({len(mp)} parts).")]
    if not rem:
        lines.append(t(f"上传：把 merged/ 里的 {n} 个文件全部拖进 NotebookLM 即可（不超过上限 {limit}）。"
                       "根目录里的单集文件不用再传（内容已包含在合并文件里）。",
                       f"Upload: drag all {n} file(s) in merged/ into NotebookLM (within the limit of {limit}). "
                       "The per-part files in the folder root are not needed (their content is in the merged files)."))
        return lines
    first, last = rem[0], rem[-1]
    contiguous_tail = rem == list(range(first, last + 1)) and first > max(mp)
    where = (t(f"从 P{first:0{width}d} 开始（到 P{last:0{width}d}）", f"starting at P{first:0{width}d} (up to P{last:0{width}d})")
             if contiguous_tail else uf.runs_text(rem, width))
    lines.append(t(f"上传顺序：先把 merged/ 里的 {n} 个文件拖进 NotebookLM；再从上传文件夹的根目录{where}的"
                   f"{m} 个文件接着拖进去。两处合计 {total} 个，不超过上限 {limit}。"
                   f"根目录里 {uf.runs_text(mp, width)} 的单集文件不用再传（已包含在合并文件里）。",
                   f"Upload order: first drag the {n} file(s) in merged/ into NotebookLM; then, from the root of the "
                   f"upload folder, the {m} file(s) {where}. {total} files in total, within the limit of {limit}. "
                   f"The root files of {uf.runs_text(mp, width)} are not needed (already inside the merged files)."))
    return lines


# ------------------------------------------------------------------------------------ output
_size = uf.size_text


def render_summary(res: dict, *, tty: bool) -> str:
    """Human summary. The folder (path, then file:// URL) comes LAST, each on its own line, so a terminal
    can Cmd/Ctrl-click it. OSC 8 escape codes are only added for a real terminal."""
    n = len(res["files"])
    total = sum(f["bytes"] for f in res["files"])
    lines = [
        f"OK  {res['video_title']}",
        t(f"  上传文件夹根目录：{n} 个单集文件（全部分 P，原样保留），合计 {_size(total)}",
          f"  Folder root: {n} per-part file(s) (all parts, kept as they are), {_size(total)} in total"),
    ]
    lines += [f"    {f['name']}   {_size(f['bytes'])}" for f in res["files"]]
    merged = res.get("merged_files") or []
    if merged:
        lines.append(t(f"  merged/：{len(merged)} 个合并文件（单文件上限 {_size(res['max_file_bytes'])}）",
                       f"  merged/: {len(merged)} merged file(s) (max {_size(res['max_file_bytes'])} per file)"))
        lines += [f"    merged/{f['name']}   {_size(f['bytes'])}" for f in merged]
    else:
        lines.append(t(f"  不需要合并：{n} 个文件未超过上限 {res['source_limit']}，直接把根目录的文件拖进去即可。",
                       f"  No merging needed: {n} file(s) are within the limit of {res['source_limit']}; just drag the "
                       "files in the folder root."))
    lines += [f"  warning: {w}" for w in res.get("warnings", [])]
    lines += guidance_lines(res)
    lines.append(t("下一步：打开 NotebookLM，新建笔记本，按上面的说明把下面文件夹里的文件拖进去。",
                   "Next: open NotebookLM, create a notebook and drag the files from the folder below into it "
                   "as described above."))
    lines.append(t("上传文件夹（按住 Cmd/Ctrl 点击链接可打开）：", "Upload folder (Cmd/Ctrl-click the link to open it):"))
    lines.append(res["upload_dir"])
    url = res["upload_dir_url"]
    lines.append(f"\x1b]8;;{url}\x1b\\{url}\x1b]8;;\x1b\\" if tty else url)
    return "\n".join(lines)
