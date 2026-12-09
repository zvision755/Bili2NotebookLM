"""The flat, upload-ready folder `<output root>/<BV>-upload/` shared by `convert`, `import` and `prepare`.

    <output>/<BV>/P113_<title>/{audio.m4a, keyframes.pdf, manifest.json}   the nested CACHE (never touched here)
    <output>/<BV>-upload/P113 <part title>.m4a, P113 <part title>.pdf      the flat folder to drag in by hand

The folder is a SIBLING of `<BV>/` on purpose: `clean`, the batch manifest and cache lookups only look inside
`<BV>/`, so they can never mistake it for a part folder. Files in it are hardlinks to (or copies of) the
cache, or freshly merged files (`prepare`); never symlinks, so deleting either side cannot damage the other.
A small hidden manifest (`.bili2nb-upload.json`) records which files are OURS: a rebuild removes exactly
those and never an unknown file, and a file we do not own is never overwritten (`name (2)` instead).
"Hidden" is the leading dot everywhere, plus FILE_ATTRIBUTE_HIDDEN on Windows (best effort, so selecting
and dragging the folder's visible files never drags the manifest along).

Layout (since 2026-11-16): the ROOT always holds the UNMERGED set: one audio (+ one PDF when the part has one)
per part, cumulative over every part of the BV that is currently converted OK in the cache (written by
`convert` / `import` / `prepare` through `build_unmerged`). The optional subfolder `merged/` holds ONLY files
that were produced by merging several parts (written by `write_merged`); the root is never changed by a merge.
Merged files are recorded in the same hidden manifest (key "merged"), so a re-merge removes exactly the old
ones, and `clean` removes them together with the rest of what we wrote.

Login-free: nothing here imports `bili2nb.notebook` or touches the jobs database or any login state.
"""

from __future__ import annotations

import json
import os
import secrets
import shutil
import sys
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from bili2nb import layout
from bili2nb.bilibili.parser import safe_name
from bili2nb.i18n import t

UPLOAD_MANIFEST = ".bili2nb-upload.json"
MERGED_DIRNAME = "merged"
MB = 1024 * 1024
_TITLE_LEN = 40


def upload_dir_for(out_root: Path, video_id: str) -> Path:
    return Path(out_root) / f"{video_id}-upload"


def number_width(total: int) -> int:
    """Same rule everywhere: at least 3 digits, so file names sort in playback order up to P999 (and beyond)."""
    return max(3, len(str(total)))


# ------------------------------------------------------------------------------------- naming
def label(parts: list[int], width: int) -> str:
    def p(n: int) -> str:
        return f"P{n:0{width}d}"

    if len(parts) == 1:
        return p(parts[0])
    if parts == list(range(parts[0], parts[0] + len(parts))):
        return f"{p(parts[0])}-{p(parts[-1])}"
    if len(parts) <= 3:
        return "+".join(p(n) for n in parts)
    return f"{p(parts[0])}-{p(parts[-1])} ({len(parts)})"


def runs_text(parts: list[int], width: int) -> str:
    """`P001-P070, P075` for any sorted part list (consecutive runs of 2+ become `Pa-Pb`)."""
    runs: list[str] = []
    i = 0
    while i < len(parts):
        j = i
        while j + 1 < len(parts) and parts[j + 1] == parts[j] + 1:
            j += 1
        runs.append(f"P{parts[i]:0{width}d}" if i == j else f"P{parts[i]:0{width}d}-P{parts[j]:0{width}d}")
        i = j + 1
    return ", ".join(runs)


def file_name(parts: list[int], width: int, title: str, ext: str) -> str:
    return f"{label(parts, width)} {safe_name(title, _TITLE_LEN)}{ext}"


def hardlink_or_copy(src: Path, dst: Path) -> None:
    try:
        os.link(src, dst)
    except OSError:
        shutil.copy2(src, dst)


# ----------------------------------------------------------------------- hidden attribute (Windows)
_FILE_ATTRIBUTE_HIDDEN = 0x2
_FILE_ATTRIBUTE_NORMAL = 0x80
_INVALID_FILE_ATTRIBUTES = 0xFFFFFFFF


def _file_attrs():
    """`(get, set)` = kernel32 Get/SetFileAttributesW on Windows, None everywhere else (or if unavailable)."""
    if sys.platform != "win32":
        return None
    try:
        import ctypes
        from ctypes import wintypes

        k32 = ctypes.WinDLL("kernel32", use_last_error=True)  # type: ignore[attr-defined]
        k32.GetFileAttributesW.argtypes = [wintypes.LPCWSTR]
        k32.GetFileAttributesW.restype = wintypes.DWORD
        k32.SetFileAttributesW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD]
        k32.SetFileAttributesW.restype = wintypes.BOOL
        return k32.GetFileAttributesW, k32.SetFileAttributesW
    except Exception:  # noqa: BLE001 - best effort, never break the run
        return None


def set_hidden(path: Path, hidden: bool = True, *, api=None) -> bool:
    """Set or clear FILE_ATTRIBUTE_HIDDEN on `path` (other attribute bits kept). Windows only: elsewhere, or
    on any failure, nothing happens and it returns False. Never raises. `api` = `(get, set)` for tests."""
    try:
        api = api or _file_attrs()
        if api is None:
            return False
        get, set_ = api
        cur = int(get(str(path)))
        if cur == _INVALID_FILE_ATTRIBUTES:
            return False
        new = (cur | _FILE_ATTRIBUTE_HIDDEN) if hidden else (cur & ~_FILE_ATTRIBUTE_HIDDEN)
        if new == cur:
            return True
        return bool(set_(str(path), new or _FILE_ATTRIBUTE_NORMAL))  # 0 is not a settable value
    except Exception:  # noqa: BLE001
        return False


# ------------------------------------------------------------------------------- our manifest
def _read_doc(up: Path) -> dict:
    try:
        doc = json.loads((up / UPLOAD_MANIFEST).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return doc if isinstance(doc, dict) else {}


def read_ours(up: Path) -> list[str]:
    """File names this tool wrote into `up` (basename only, never hidden): the only files it may remove."""
    files = _read_doc(up).get("files", [])
    if not isinstance(files, list):
        return []
    return [n for n in files if isinstance(n, str) and n and n == Path(n).name and not n.startswith(".")]


def remove_ours(up: Path) -> None:
    for name in read_ours(up):
        f = up / name
        if f.is_file() or f.is_symlink():
            f.unlink(missing_ok=True)


def _merged_entries(up: Path) -> list[dict]:
    """The merged-file entries recorded in the manifest (valid basenames only, never hidden)."""
    block = _read_doc(up).get("merged")
    items = block.get("entries") if isinstance(block, dict) else None
    out = []
    for e in items if isinstance(items, list) else []:
        n = e.get("name") if isinstance(e, dict) else None
        if isinstance(n, str) and n and n == Path(n).name and not n.startswith("."):
            out.append({"name": n, "kind": e.get("kind"), "parts": e.get("parts")})
    return out


def read_merged(up: Path) -> list[str]:
    """File names this tool wrote into `up/merged/` (basename only)."""
    return [e["name"] for e in _merged_entries(up)]


def _write_manifest(up: Path, video_id: str, mode: str, entries: list[dict],
                    merged: list[dict] | None = None) -> None:
    doc = {"schema": 1, "video_id": video_id, "mode": mode, "files": [e["name"] for e in entries],
           "entries": [{"name": e["name"], "kind": e.get("kind"), "parts": e.get("parts")} for e in entries]}
    if merged:
        doc["merged"] = {"dir": MERGED_DIRNAME, "files": [e["name"] for e in merged],
                         "entries": [{"name": e["name"], "kind": e.get("kind"), "parts": e.get("parts")}
                                     for e in merged]}
    tmp = up / f".{UPLOAD_MANIFEST}.{secrets.token_hex(3)}.tmp"
    tmp.write_text(json.dumps(doc, ensure_ascii=False, indent=2), encoding="utf-8")
    target = up / UPLOAD_MANIFEST
    set_hidden(target, False)  # Windows refuses to replace/overwrite a HIDDEN file; (re)hidden right below
    os.replace(tmp, target)
    set_hidden(target, True)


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


# --------------------------------------------------------------------------------- the writer
def write_folder(up: Path, video_id: str, build: Callable[[Path], list[tuple[str, dict]]], *,
                 mode: str) -> list[dict]:
    """Build the files in a staging dir inside `up` (`build(staging)` returns `[(file name, meta)]`, meta =
    {"kind": "audio"|"pdf", "parts": [..]}), then swap them in: only NOW are our previous files removed, so a
    failed build leaves the previous folder content intact. Returns the entries
    `{"name","path","bytes","kind","parts"}` sorted by name."""
    created_dir = not up.exists()
    up.mkdir(parents=True, exist_ok=True)
    kept_merged = _merged_entries(up)  # a root rewrite never touches (or forgets) the merged files
    staging = up / f".staging-{secrets.token_hex(3)}"
    staging.mkdir()
    try:
        staged = build(staging)
        remove_ours(up)
        entries, taken = [], set()
        for name, meta in sorted(staged, key=lambda s: s[0]):
            target = _free_name(up, name, taken)
            taken.add(target)
            os.replace(staging / name, up / target)
            entries.append({"name": target, "path": str(up / target), "bytes": (up / target).stat().st_size, **meta})
        entries.sort(key=lambda e: e["name"])
        _write_manifest(up, video_id, mode, entries, kept_merged)
        return entries
    except BaseException:
        if created_dir and not read_ours(up) and not kept_merged:
            shutil.rmtree(up, ignore_errors=True)
        raise
    finally:
        shutil.rmtree(staging, ignore_errors=True)


def write_merged(up: Path, video_id: str, build: Callable[[Path], list[tuple[str, dict]]]) -> list[dict]:
    """(Re)write `up/merged/`: `build(staging)` returns `[(file name, meta)]` (meta = {"kind", "parts"}); only
    after it succeeded are the previous merged files (ours only) removed, so a failed build changes nothing.
    An empty result clears the merged files and drops the folder. The root files are never touched.
    Returns the entries `{"name","path","bytes","kind","parts"}` sorted by name."""
    up.mkdir(parents=True, exist_ok=True)
    staging = up / f".staging-{secrets.token_hex(3)}"
    staging.mkdir()
    mdir = up / MERGED_DIRNAME
    try:
        staged = build(staging)
        for name in read_merged(up):  # ours only; a file the user put in merged/ stays
            f = mdir / name
            if f.is_file() or f.is_symlink():
                f.unlink(missing_ok=True)
        entries, taken = [], set()
        if staged:
            mdir.mkdir(exist_ok=True)
        for name, meta in sorted(staged, key=lambda s: s[0]):
            target = _free_name(mdir, name, taken)
            taken.add(target)
            os.replace(staging / name, mdir / target)
            entries.append({"name": target, "path": str(mdir / target),
                            "bytes": (mdir / target).stat().st_size, **meta})
        if not staged:
            try:
                mdir.rmdir()  # only when empty
            except OSError:
                pass
        doc = _read_doc(up)
        root = [{"name": e["name"], "kind": e.get("kind"), "parts": e.get("parts")}
                for e in doc.get("entries", []) if isinstance(e, dict) and isinstance(e.get("name"), str)]
        _write_manifest(up, video_id, str(doc.get("mode") or "per_part"), root, entries)
        return entries
    finally:
        shutil.rmtree(staging, ignore_errors=True)


def root_entries(up: Path) -> list[dict]:
    """The root files of the folder as `{"name","path","bytes","kind","parts"}` (from our manifest; existing only)."""
    out = []
    for e in _read_doc(up).get("entries", []):
        n = e.get("name") if isinstance(e, dict) else None
        if isinstance(n, str) and (up / n).is_file():
            out.append({"name": n, "path": str(up / n), "bytes": (up / n).stat().st_size,
                        "kind": e.get("kind"), "parts": e.get("parts")})
    return sorted(out, key=lambda e: e["name"])


# ------------------------------------------------------------------- the unmerged (per part) set
@dataclass(frozen=True)
class UploadPart:
    part: int
    title: str
    audio_path: Path
    pdf_path: Path | None = None


def part_from_result(r: dict, series: str) -> UploadPart | None:
    """From a `pipeline.convert` result (or any dict with part / part_title / audio_path / pdf_path / visual)."""
    try:
        n = int(r["part"])
        audio = Path(r["audio_path"])
    except (KeyError, TypeError, ValueError):
        return None
    pdf = r.get("pdf_path") if (r.get("visual") or {}).get("status") == "ok" else None
    return UploadPart(n, r.get("part_title") or series, audio, Path(pdf) if pdf else None)


def _cached_parts(out_root: Path, video_id: str, series: str) -> list[tuple[str, UploadPart]]:
    """Every part of this BV that is currently converted OK in the cache: (created_at, part)."""
    batch = Path(out_root) / video_id
    found: list[tuple[str, UploadPart]] = []
    try:
        subs = sorted(p for p in batch.iterdir() if p.is_dir() and not p.is_symlink())
    except OSError:
        return found
    for d in subs:
        m = layout.read_manifest(d)  # complete AND its files really exist
        if m is None or m.get("video_id") != video_id or not isinstance(m.get("part"), int):
            continue
        pdf = d / "keyframes.pdf" if (m.get("visual") or {}).get("status") == "ok" else None
        found.append((str(m.get("created_at") or ""),
                      UploadPart(m["part"], m.get("part_title") or series, d / m["audio"]["file"], pdf)))
    return found


def gather_parts(out_root: Path, video_id: str, series: str, current: list[UploadPart]) -> list[UploadPart]:
    """Cumulative view: the cache scan, overlaid with the parts this run just produced (those win)."""
    by_part: dict[int, UploadPart] = {}
    for _, p in sorted(_cached_parts(out_root, video_id, series), key=lambda x: x[0]):  # newest wins
        by_part[p.part] = p
    for p in current:
        by_part[p.part] = p
    return [by_part[n] for n in sorted(by_part) if by_part[n].audio_path.is_file()]


def build_unmerged(out_root: Path, video_id: str, *, series_title: str, total_parts: int | None,
                   current: list[UploadPart]) -> dict:
    """Write `<out_root>/<BV>-upload/` with one audio (+ one PDF) per converted part. Raises on failure;
    callers that must not fail use `try_build_unmerged`."""
    out_root = Path(out_root).expanduser().absolute()
    parts = gather_parts(out_root, video_id, series_title, current)
    if not parts:
        raise ValueError("no converted part to put in the upload folder")
    width = number_width(max([total_parts or 0, *(p.part for p in parts)]))
    up = upload_dir_for(out_root, video_id)

    def build(staging: Path) -> list[tuple[str, dict]]:
        staged = []
        for p in parts:
            name = file_name([p.part], width, p.title, p.audio_path.suffix or ".m4a")
            hardlink_or_copy(p.audio_path, staging / name)
            staged.append((name, {"kind": "audio", "parts": [p.part]}))
            if p.pdf_path is not None and p.pdf_path.is_file():
                name = file_name([p.part], width, p.title, ".pdf")
                hardlink_or_copy(p.pdf_path, staging / name)
                staged.append((name, {"kind": "pdf", "parts": [p.part]}))
        return staged

    entries = write_folder(up, video_id, build, mode="per_part")
    return {"upload_dir": str(up), "upload_dir_url": up.as_uri(), "files": entries,
            "total_bytes": sum(e["bytes"] for e in entries)}


def try_build_unmerged(out_root: Path, video_id: str, *, series_title: str, total_parts: int | None,
                       current: list[UploadPart]) -> tuple[dict | None, str | None]:
    """Never raises (except KeyboardInterrupt): `(result, None)` or `(None, warning text)`. A problem with this
    convenience folder must never turn a successful convert/import into a failure."""
    try:
        return build_unmerged(out_root, video_id, series_title=series_title, total_parts=total_parts,
                              current=current), None
    except Exception as exc:  # noqa: BLE001
        return None, t(f"没能生成可直接上传的文件夹（{type(exc).__name__}）；分 P 文件夹里的音频和 PDF 完好，可手动整理。",
                       f"Could not build the ready-to-upload folder ({type(exc).__name__}); the audio and PDFs in the "
                       "part folders are intact and can be collected by hand.")


def attach_to_convert_result(res: dict, out_root: Path, *, enabled: bool = True) -> dict | None:
    """`convert`: build the folder for the parts of `res` (plus every other converted part of the BV) and add
    `upload_dir`, `upload_dir_url`, `upload_total_bytes`, `upload_files` to `res` (existing keys untouched).
    On failure or `enabled=False` those keys are null/empty (+ `upload_dir_error` on failure and a warning);
    never raises. Returns the build result or None."""
    res.update(upload_dir=None, upload_dir_url=None, upload_total_bytes=0, upload_files=[])
    if not enabled or not res.get("video_id"):
        return None
    series = res.get("video_title") or ""
    current = [p for p in (part_from_result(r, series) for r in res.get("parts") or [res]) if p]
    built, warn = try_build_unmerged(out_root, res["video_id"], series_title=series,
                                     total_parts=res.get("part_count"), current=current)
    if built is None:
        res["upload_dir_error"] = warn
        res["warnings"] = [*res.get("warnings", []), warn]
        return None
    res.update(upload_dir=built["upload_dir"], upload_dir_url=built["upload_dir_url"],
               upload_total_bytes=built["total_bytes"], upload_files=built["files"])
    return built


# ------------------------------------------------------------------------------------ for `clean`
def _inside(path: Path, root: Path) -> Path | None:
    try:
        if path.is_symlink():
            return None
        real = path.resolve(strict=False)
        real.relative_to(root)
    except (OSError, ValueError):
        return None
    return None if real == root else real


def remove_entries(up: Path, root: Path, *, parts: set[int] | None) -> int:
    """Remove files WE wrote into `up` and nothing else. `parts=None`: all of ours. Otherwise only entries whose
    parts are all in `parts` (a manifest without per-entry parts is left alone). Drops the manifest and the
    folder once nothing of ours is left and the folder is empty. Returns the number of files removed; never
    raises for filesystem problems."""
    real = _inside(up, Path(root).expanduser().resolve(strict=False))
    if real is None or not real.is_dir():
        return 0
    doc = _read_doc(real)
    ours = read_ours(real)
    mdir = real / MERGED_DIRNAME
    merged = [] if mdir.is_symlink() else _merged_entries(real)
    if parts is None:
        victims = set(ours)
        merged_victims = {e["name"] for e in merged}
    else:
        entries = doc.get("entries")
        if not isinstance(entries, list):
            return 0
        victims = {e["name"] for e in entries
                   if isinstance(e, dict) and e.get("name") in ours and isinstance(e.get("parts"), list)
                   and e["parts"] and set(e["parts"]) <= parts}
        # same rule as the root: only merged files whose parts were ALL removed (one spanning a kept part stays)
        merged_victims = {e["name"] for e in merged
                          if isinstance(e.get("parts"), list) and e["parts"] and set(e["parts"]) <= parts}
    removed = 0
    for name in sorted(victims):
        f = real / name
        try:
            if f.is_file() or f.is_symlink():
                f.unlink()
                removed += 1
        except OSError:
            victims.discard(name)
    for name in sorted(merged_victims):
        f = mdir / name
        try:
            if f.is_file() or f.is_symlink():
                f.unlink()
                removed += 1
        except OSError:
            merged_victims.discard(name)
    left = [n for n in ours if n not in victims or (real / n).exists()]
    merged_left = [e for e in merged if e["name"] not in merged_victims or (mdir / e["name"]).exists()]
    try:
        if not merged_left:
            try:
                mdir.rmdir()  # only succeeds when empty: files the user put there keep the folder
            except OSError:
                pass
        if left or merged_left:
            kept = [e for e in (doc.get("entries") or []) if isinstance(e, dict) and e.get("name") in left]
            _write_manifest(real, str(doc.get("video_id") or ""), str(doc.get("mode") or ""),
                            kept or [{"name": n} for n in left], merged_left)
        else:
            (real / UPLOAD_MANIFEST).unlink(missing_ok=True)
            for stray in real.glob(f".{UPLOAD_MANIFEST}.*.tmp"):
                stray.unlink(missing_ok=True)
            real.rmdir()  # only succeeds when empty: files the user put there keep the folder
    except OSError:
        pass
    return removed


# ----------------------------------------------------------------------------------- for output
def size_text(n: int) -> str:
    return f"{n / MB:.1f} MB" if n >= MB else f"{n / 1024:.1f} KB"


def summary_lines(res: dict, *, tty: bool) -> list[str]:  # res: {"files", "upload_dir", "upload_dir_url"}
    """File count and size, then the folder path and its file:// URL LAST (each on its own line, so a terminal
    can Cmd/Ctrl-click it; OSC 8 escapes only for a real terminal)."""
    n = len(res["files"])
    total = sum(f["bytes"] for f in res["files"])
    url = res["upload_dir_url"]
    return [
        t(f"可直接上传的文件夹：{n} 个文件，合计 {size_text(total)}（每个分 P 一个音频 + 一个 PDF；"
          "可拖进 NotebookLM、腾讯 ima 或其它知识库）：",
          f"Ready-to-upload folder: {n} file(s), {size_text(total)} in total (one audio + one PDF per part; "
          "drag them into NotebookLM, Tencent ima or any other knowledge base):"),
        res["upload_dir"],
        f"\x1b]8;;{url}\x1b\\{url}\x1b]8;;\x1b\\" if tty else url,
    ]


def find_for_job(output_dir: str | None, video_id: str | None) -> Path | None:
    """The upload folder that belongs to an import job's output, if it exists (for error / status hints)."""
    if not output_dir or not video_id:
        return None
    d = Path(output_dir).expanduser()
    root = d.parent if d.name == video_id else (d.parent.parent if d.parent.name == video_id else d.parent)
    up = upload_dir_for(root, video_id)
    return up if (up / UPLOAD_MANIFEST).is_file() else None
