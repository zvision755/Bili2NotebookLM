"""ffprobe/ffmpeg helpers: verify, keep-or-remux-or-transcode, size/duration checks."""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

from bili2nb.config import KEEP_AUDIO, MAX_UPLOAD_BYTES
from bili2nb.errors import Bili2nbError
from bili2nb.i18n import t
from bili2nb.media import tools


def ffmpeg_install_hint() -> str:
    """What to do when ffmpeg/ffprobe are missing, for this OS (a full sentence, no trailing period)."""
    if sys.platform == "darwin":
        return t("请重新运行安装器（双击 install.command，或运行 sh install.sh），它会自动下载 ffmpeg，无需 Homebrew；"
                 "也可以改用 brew install ffmpeg",
                 "re-run the installer (double-click install.command, or run sh install.sh): it downloads ffmpeg "
                 "for you, no Homebrew needed; alternatively run brew install ffmpeg")
    if sys.platform.startswith("win"):
        return t("运行 winget install ffmpeg（装完请重新打开终端）", "run winget install ffmpeg (then reopen the terminal)")
    return t("用系统包管理器安装 ffmpeg（如 apt install ffmpeg），或重新运行安装脚本 sh install.sh",
             "install ffmpeg with your package manager (e.g. apt install ffmpeg), or re-run sh install.sh")


def require_tools() -> None:
    missing = tools.missing_tools()
    if missing:
        raise Bili2nbError(
            "TOOL_MISSING", t(f"缺少系统工具: {', '.join(missing)}。{ffmpeg_install_hint()}",
                          f"Missing system tool(s): {', '.join(missing)}. {ffmpeg_install_hint()}")
        )


def _run(cmd: list[str], timeout: int) -> subprocess.CompletedProcess:
    if cmd and cmd[0] in tools.TOOL_NAMES:
        cmd = [tools.tool_path(cmd[0]), *cmd[1:]]  # PATH first, then bili2nb's private tools directory
    try:
        return subprocess.run(
            cmd, capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=timeout, check=False
        )
    except subprocess.TimeoutExpired as exc:
        raise Bili2nbError("MEDIA_ERROR", t(f"{cmd[0]} 超时。", f"{cmd[0]} timed out.")) from exc
    except FileNotFoundError as exc:
        raise Bili2nbError("TOOL_MISSING", t(f"找不到 {cmd[0]}。", f"{cmd[0]} was not found.")) from exc


def probe(path: Path) -> dict:
    r = _run(
        ["ffprobe", "-v", "error", "-show_format", "-show_streams", "-of", "json", str(path)], 60
    )
    if r.returncode != 0:
        raise Bili2nbError("MEDIA_ERROR", t("ffprobe 无法读取媒体文件。", "ffprobe could not read the media file."), detail=r.stderr[-200:])
    return json.loads(r.stdout)


def audio_stream(info: dict) -> dict | None:
    return next((s for s in info.get("streams", []) if s.get("codec_type") == "audio"), None)


def decode_check(path: Path) -> None:
    """Full decode to null: proves the file is complete and decodable."""
    r = _run(["ffmpeg", "-v", "error", "-i", str(path), "-vn", "-f", "null", "-"], 900)
    if r.returncode != 0 or r.stderr.strip():
        raise Bili2nbError("MEDIA_ERROR", t("音频解码校验失败（文件可能不完整）。", "Audio decode check failed (the file may be incomplete)."), detail=r.stderr[-200:])


def transcode_aac(src: Path, dst: Path, bitrate: str) -> None:
    r = _run(
        ["ffmpeg", "-v", "error", "-y", "-i", str(src), "-vn", "-c:a", "aac", "-b:a", bitrate,
         "-movflags", "+faststart", str(dst)],
        3600,
    )
    if r.returncode != 0:
        raise Bili2nbError("MEDIA_ERROR", t("ffmpeg 转码失败。", "ffmpeg transcoding failed."), detail=r.stderr[-200:])


@dataclass
class AudioResult:
    path: Path
    codec: str
    duration: float
    size: int
    action: str  # kept | transcoded | transcoded_for_size


def prepare_audio(src: Path, out_dir: Path, expected_duration: float) -> AudioResult:
    """Return a verified NotebookLM-compatible audio file in out_dir (named audio.<ext>)."""
    require_tools()
    info = probe(src)
    st = audio_stream(info)
    if st is None:
        raise Bili2nbError("MEDIA_ERROR", t("下载的文件没有音频流。", "The downloaded file has no audio stream."))
    codec = st.get("codec_name", "")
    out_dir.mkdir(parents=True, exist_ok=True)
    action = "kept"
    if codec in KEEP_AUDIO and src.stat().st_size <= MAX_UPLOAD_BYTES:
        dst = out_dir / f"audio{KEEP_AUDIO[codec]}"
        shutil.move(str(src), dst)
    else:
        dst = out_dir / "audio.m4a"
        reason = "transcoded"
        bitrate = "192k"
        if codec in KEEP_AUDIO:  # too large: lower bitrate to fit, never truncate
            reason, bitrate = "transcoded_for_size", "96k"
        transcode_aac(src, dst, bitrate)
        action = reason
        src.unlink(missing_ok=True)
    final = probe(dst)
    dur = float(final["format"].get("duration", 0))
    tol = max(2.0, 0.01 * expected_duration)
    if abs(dur - expected_duration) > tol:
        raise Bili2nbError(
            "MEDIA_ERROR",
            t(f"音频时长 {dur:.1f}s 与视频 {expected_duration:.1f}s 差异超过 {tol:.1f}s（疑似截断）。",
              f"Audio duration {dur:.1f}s differs from the video's {expected_duration:.1f}s by more than {tol:.1f}s (probably truncated)."),
        )
    size = dst.stat().st_size
    if size > MAX_UPLOAD_BYTES:
        raise Bili2nbError(
            "MEDIA_ERROR",
            t(f"音频 {size / 1e6:.0f} MB 超过 NotebookLM 单文件 200 MB 上限；V1 不会截断或分割音频。",
              f"The audio is {size / 1e6:.0f} MB, over NotebookLM's 200 MB per-file limit; V1 never truncates or splits audio."),
        )
    decode_check(dst)
    return AudioResult(dst, codec, dur, size, action)
