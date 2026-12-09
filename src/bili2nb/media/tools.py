"""Where ffmpeg / ffprobe live: PATH first, then bili2nb's private per-user tools directory.

The macOS installer downloads static ffmpeg/ffprobe builds into that private directory when the
computer has none (no Homebrew needed). This module is the ONE place that resolves the tools, so
the media code, yt-dlp and `bili2nb doctor` always agree.
"""

from __future__ import annotations

import os
import shutil
import sys
from pathlib import Path

TOOL_NAMES = ("ffmpeg", "ffprobe")


def tools_dir() -> Path:
    """Private tools directory (same location the installer uses). `BILI2NB_TOOLS_DIR` overrides it."""
    override = os.environ.get("BILI2NB_TOOLS_DIR")
    if override:
        return Path(override).expanduser()
    return Path.home() / ".local" / "share" / "bili2nb" / "tools"


def _private(name: str) -> str | None:
    cand = tools_dir() / (name + (".exe" if sys.platform.startswith("win") else ""))
    if cand.is_file() and os.access(cand, os.X_OK):
        return str(cand)
    return None


def find_tool(name: str) -> tuple[str, str] | None:
    """(path, "PATH" | "private") for `name`, or None when neither place has it. PATH wins."""
    on_path = shutil.which(name)
    if on_path:
        return on_path, "PATH"
    priv = _private(name)
    if priv:
        return priv, "private"
    return None


def tool_path(name: str) -> str:
    """Executable to run: the resolved path, or the bare name (so a missing tool fails as before)."""
    found = find_tool(name)
    return found[0] if found else name


def missing_tools() -> list[str]:
    return [n for n in TOOL_NAMES if find_tool(n) is None]


def ffmpeg_location() -> str | None:
    """Directory to hand to yt-dlp (`ffmpeg_location`), only when ffmpeg is NOT on PATH."""
    found = find_tool("ffmpeg")
    if found and found[1] == "private":
        return str(Path(found[0]).parent)
    return None
