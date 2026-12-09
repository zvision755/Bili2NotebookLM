"""`bili2nb artifacts`: what is already converted for a video, as absolute paths. Offline and read-only.

This is the hand-off for an Agent whose automatic upload is slow or failed: it asks for the files here and drags
them into NotebookLM by any other means (for example a browser skill), without converting again. It never
downloads, converts, merges, uploads or changes anything, and needs no login."""

from __future__ import annotations

from pathlib import Path

from bili2nb import layout
from bili2nb import uploadfolder as uf
from bili2nb.errors import Bili2nbError
from bili2nb.i18n import t


def _part_rows(out_root: Path, video_id: str) -> tuple[list[dict], str]:
    """Every COMPLETE converted part of `video_id` (manifest says complete and its files exist), by part number."""
    candidates: list[Path] = []
    batch = out_root / video_id
    if batch.is_dir():
        candidates += sorted(p for p in batch.iterdir() if p.is_dir() and not p.is_symlink())
    candidates += sorted(p for p in out_root.glob(f"{video_id}_*") if p.is_dir() and not p.is_symlink())  # V1.1 folders
    by_part: dict[int, tuple[str, dict]] = {}
    title = ""
    for d in candidates:
        m = layout.read_manifest(d)
        if m is None or m.get("video_id") != video_id or not isinstance(m.get("part"), int):
            continue
        audio = d / m["audio"]["file"]
        visual = m.get("visual") or {}
        pdf = d / "keyframes.pdf" if visual.get("status") == "ok" else None
        row = {
            "part": m["part"], "title": m.get("part_title") or m.get("video_title") or "", "cid": m.get("cid"),
            "duration_sec": m.get("duration_sec"), "dir": str(d),
            "audio_path": str(audio), "audio_bytes": audio.stat().st_size,
            "pdf_path": str(pdf) if pdf and pdf.is_file() else None,
            "pdf_bytes": pdf.stat().st_size if pdf and pdf.is_file() else 0,
            "visual": visual.get("status"), "frames_mode": (m.get("options") or {}).get("frames_mode"),
        }
        stamp = str(m.get("created_at") or "")
        if m["part"] not in by_part or stamp >= by_part[m["part"]][0]:  # newest conversion of a part wins
            by_part[m["part"]] = (stamp, row)
        title = title or m.get("video_title") or ""
    return [by_part[n][1] for n in sorted(by_part)], title


def _within(entry_parts, wanted: set[int]) -> bool:
    return isinstance(entry_parts, list) and bool(entry_parts) and set(entry_parts) <= wanted


def collect(out_root: Path, video_id: str, parts: list[int] | None = None) -> dict:
    """What is converted for `video_id` under `out_root`. `parts=None` means EVERY converted part found on disk
    (it accumulates over several runs); otherwise only those parts, and the upload-folder and merged files are
    limited to the ones built only from them. `missing_parts` names the requested parts that are not converted.
    Raises NO_ARTIFACTS when nothing complete is found."""
    out_root = Path(out_root).expanduser().absolute()
    parts_all, title = _part_rows(out_root, video_id)
    wanted = set(parts) if parts else None
    parts = [p for p in parts_all if wanted is None or p["part"] in wanted]
    missing_parts = sorted(wanted - {p["part"] for p in parts}) if wanted else []
    if not parts:
        raise Bili2nbError(
            "NO_ARTIFACTS",
            t(f"在 {out_root} 里没有找到 {video_id} 已转换完成的分 P。先运行 `bili2nb convert {video_id}`"
              "（如果转换时用了 --output，这里也要用同一个 --output）。",
              f"No completed converted part of {video_id} under {out_root}. Run `bili2nb convert {video_id}` first "
              "(and pass the same --output you converted with)."),
            extra={"video_id": video_id, "output_root": str(out_root)})
    up = uf.upload_dir_for(out_root, video_id)
    upload_ok = up.is_dir()
    merged_dir = up / uf.MERGED_DIRNAME
    merged = [{"name": e["name"], "path": str(merged_dir / e["name"]), "bytes": (merged_dir / e["name"]).stat().st_size,
               "kind": e["kind"], "parts": e["parts"]}
              for e in (uf._merged_entries(up) if upload_ok else []) if (merged_dir / e["name"]).is_file()]
    root_files = uf.root_entries(up) if upload_ok else []
    if wanted is not None:
        merged = [m for m in merged if _within(m["parts"], wanted)]
        root_files = [f for f in root_files if _within(f["parts"], wanted)]
    return {
        "status": "ok", "video_id": video_id, "video_title": title, "output_root": str(out_root),
        "output_dir": str(out_root / video_id),
        "selection": sorted(wanted) if wanted else None, "missing_parts": missing_parts,
        "part_numbers": [p["part"] for p in parts], "parts": parts,
        "total_bytes": sum(p["audio_bytes"] + p["pdf_bytes"] for p in parts),
        "upload_dir": str(up) if upload_ok else None,
        "upload_dir_url": up.as_uri() if upload_ok else None,
        "upload_files": root_files,
        "merged_dir": str(merged_dir) if merged else None,
        "merged_files": merged,
    }
