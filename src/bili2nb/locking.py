"""Per-video advisory lock: two bili2nb processes must never convert / merge / upload the same BV at once.

An OS file lock (`fcntl.flock` on POSIX, `msvcrt.locking` on Windows) lives in `<work dir>/locks/<BV>.lock`.
The OS releases it when the process dies (crash, SIGKILL, power loss), so there are never stale locks to clean.
Fail fast by default (`wait=0`): an Agent gets error code BUSY (exit 29) with the holder's pid instead of a hang;
`wait=N` polls for up to N seconds. The lock file only holds the pid / command for diagnostics.
"""

from __future__ import annotations

import contextlib
import os
import re
import time
from collections.abc import Iterator
from pathlib import Path

from bili2nb import config
from bili2nb.errors import Bili2nbError
from bili2nb.i18n import t

_os_open = os.open  # raw file descriptor, binary: no text encoding involved

try:  # POSIX
    import fcntl
except ImportError:  # Windows
    fcntl = None  # type: ignore[assignment]
try:
    import msvcrt
except ImportError:
    msvcrt = None  # type: ignore[assignment]

POLL_SECONDS = 0.5

#: Windows byte-range locks are mandatory: a locked range cannot be read by another process. The diagnostics
#: (`pid=... command=...`) live at the start of the file, so the lock sits far beyond them (`msvcrt.locking` may lock
#: past the end of the file) and a BUSY process can still read who holds it. POSIX `flock` locks the whole file and
#: is advisory, so it is unaffected.
_WIN_LOCK_OFFSET = 1 << 20


def lock_dir() -> Path:
    env = os.environ.get("BILI2NB_LOCK_DIR")  # tests / sandboxes
    return Path(env) if env else config.data_dir() / "locks"


def _try_lock(fd: int) -> bool:
    try:
        if fcntl is not None:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        else:
            os.lseek(fd, _WIN_LOCK_OFFSET, os.SEEK_SET)
            msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)  # type: ignore[union-attr]
        return True
    except OSError:
        return False


def _unlock(fd: int) -> None:
    with contextlib.suppress(OSError):
        if fcntl is not None:
            fcntl.flock(fd, fcntl.LOCK_UN)
        else:
            os.lseek(fd, _WIN_LOCK_OFFSET, os.SEEK_SET)
            msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)  # type: ignore[union-attr]


def _holder(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8", errors="replace").strip()[:200]
    except OSError:
        return ""


@contextlib.contextmanager
def video_lock(video_id: str, *, wait: float = 0.0, command: str = "") -> Iterator[None]:
    """Hold the lock of one video for the duration of the block. Raises BUSY (exit 29) if another bili2nb
    process holds it for longer than `wait` seconds."""
    safe = re.sub(r"[^A-Za-z0-9_.-]", "_", video_id)[:64] or "video"
    d = lock_dir()
    d.mkdir(parents=True, exist_ok=True)
    path = d / f"{safe}.lock"
    fd = _os_open(path, os.O_RDWR | os.O_CREAT, 0o600)
    deadline = time.monotonic() + max(0.0, wait)
    try:
        while not _try_lock(fd):
            if time.monotonic() >= deadline:
                holder = _holder(path)
                raise Bili2nbError(
                    "BUSY",
                    t(f"另一个 bili2nb 进程正在处理同一个视频（{video_id}）。等它结束，或用 --wait 秒数 等待。",
                      f"Another bili2nb process is already working on this video ({video_id}). "
                      "Wait for it to finish, or pass --wait SECONDS to wait for it."),
                    extra={"video_id": video_id, "lock_holder": holder, "retry_hint": "wait and run the same command again"},
                )
            time.sleep(POLL_SECONDS)
        with contextlib.suppress(OSError):  # diagnostics only
            os.ftruncate(fd, 0)
            os.lseek(fd, 0, os.SEEK_SET)
            os.write(fd, f"pid={os.getpid()} command={command}".encode())
        try:
            yield
        finally:
            _unlock(fd)
    finally:
        os.close(fd)


def lock_for_url(url: str, *, wait: float = 0.0, command: str = "") -> contextlib.AbstractContextManager[None]:
    """Lock by the video id found in `url` (a URL or a BV/av id). If the id cannot be derived here (bad URL, a
    b23.tv link without network) no lock is taken: the command's own validation reports the real problem."""
    from bili2nb.bilibili.parser import canonical_video_id, normalize_input, parse_url

    try:
        video_id = canonical_video_id(parse_url(normalize_input(url)).video_id)
    except Exception:  # noqa: BLE001
        return contextlib.nullcontext()
    return video_lock(video_id, wait=wait, command=command)
