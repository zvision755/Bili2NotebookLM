"""Which build of bili2nb is this? `bili2nb --version` and `bili2nb doctor` print the answer.

The package version comes from the installed metadata (pyproject.toml is the only place that
holds the number). The *build* (short commit, commit date, dirty marker) comes from, in order:

1. ``_build_info.json`` stamped into the package by ``scripts/make_release.sh`` (git-ignored; it
   only exists in the release zips and in wheels built from them);
2. git, when running from a source checkout with no stamp (short timeout, never fatal);
3. nothing: the line then says "unknown build".

Everything here is offline, read-only and must never raise.
"""

from __future__ import annotations

import json
import subprocess
import sys
from importlib import metadata
from pathlib import Path

from bili2nb.i18n import t

STAMP_NAME = "_build_info.json"
_PKG_DIR = Path(__file__).resolve().parent
_GIT_TIMEOUT = 3


def package_version() -> str:
    try:
        return metadata.version("bili2nb")
    except metadata.PackageNotFoundError:
        return "unknown"


def _clean(value: object) -> str:
    text = value if isinstance(value, str) else ""
    text = text.strip()
    return text if text and len(text) <= 64 and text.isprintable() else ""


def read_stamp() -> dict | None:
    """The stamp written at release-build time, or None when absent / unreadable / empty."""
    try:
        data = json.loads((_PKG_DIR / STAMP_NAME).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict):
        return None
    commit = _clean(data.get("commit"))
    if not commit:
        return None
    return {"commit": commit, "date": _clean(data.get("date")), "dirty": data.get("dirty") is True}


def _git(root: Path, *args: str) -> str | None:
    kwargs: dict = {}
    if sys.platform == "win32":
        kwargs["creationflags"] = 0x08000000  # CREATE_NO_WINDOW
    try:
        r = subprocess.run(
            ["git", *args], cwd=root, capture_output=True, text=True, encoding="utf-8",
            errors="replace", timeout=_GIT_TIMEOUT, stdin=subprocess.DEVNULL, check=False, **kwargs,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    return r.stdout.strip() if r.returncode == 0 else None


def read_git() -> dict | None:
    """Ask git, but only when this very file sits in a git source checkout of bili2nb.

    A package installed into some other repository's virtualenv must not report that repo's commit."""
    top = _git(_PKG_DIR, "rev-parse", "--show-toplevel")
    if not top:
        return None
    try:
        if (Path(top).resolve() / "src" / "bili2nb" / "buildinfo.py") != Path(__file__).resolve():
            return None
    except OSError:
        return None
    commit = _clean(_git(Path(top), "rev-parse", "--short", "HEAD"))
    if not commit:
        return None
    date = _clean(_git(Path(top), "show", "-s", "--format=%cs", "HEAD"))
    dirty = bool(_git(Path(top), "status", "--porcelain", "--untracked-files=no"))
    return {"commit": commit, "date": date, "dirty": dirty}


def build() -> dict | None:
    return read_stamp() or read_git()


def describe() -> dict:
    """{'version', 'commit', 'date', 'dirty', 'source': 'stamp'|'git'|'none', 'line'} for the CLI."""
    stamp = read_stamp()
    info, source = (stamp, "stamp") if stamp else (read_git(), "git")
    if info is None:
        source = "none"
    version = package_version()
    if info is None:
        inner = t("未知构建", "unknown build")
        commit = date = None
        dirty = False
    else:
        commit, date, dirty = info["commit"], info["date"], info["dirty"]
        inner = commit + ("-dirty" if dirty else "")
        if date:
            inner += f", {date}"
    return {
        "version": version, "commit": commit, "date": date or None, "dirty": dirty,
        "source": source, "line": f"bili2nb {version} ({inner})",
    }


def version_line() -> str:
    return describe()["line"]
