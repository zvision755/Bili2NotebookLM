"""Secret-free diagnostics: sanitized error descriptions and a per-job append-only log.

`describe_exc` keeps the REAL cause of a network failure (exception class, a short message and
the `__cause__`/`__context__` chain, e.g. a libcurl error number) so `bili2nb status` is useful.
Everything that reaches `error_detail` or the log file goes through `sanitize` first: no cookies,
auth headers, tokens, or full URLs (query strings / long path ids are dropped), and it is capped.
"""

from __future__ import annotations

import contextlib
import re
import time
from collections.abc import Callable
from pathlib import Path

MAX_DETAIL = 300

_URL = re.compile(r"(https?|wss?)://([^\s/?#'\"<>]+)([^\s'\"<>]*)")
_HEADER = re.compile(
    r"(?i)\b(cookie|set-cookie|authorization|proxy-authorization|x-goog-[\w-]*|x-upload[\w-]*)\b"
    r"\s*[:=]\s*(?:bearer\s+)?[^\s;,]+(?:;\s*[^\s;]+)*")
_KV = re.compile(
    r"(?i)\b(sid|hsid|ssid|apisid|sapisid|__secure-[\w-]+|sidcc|psid\w*|access_token|refresh_token|"
    r"token|key|upload_id|upload_protocol|secret|password|sig|signature)\b\s*[=:]\s*[^\s;,&'\"]+")
_BEARER = re.compile(r"(?i)\bbearer\s+[\w.~+/=-]+")


def _url_repl(m: re.Match) -> str:
    # keep scheme + host only: query strings and path ids can carry upload tokens
    return f"{m.group(1)}://{m.group(2)}/…"


def sanitize(text: object, limit: int = MAX_DETAIL) -> str:
    s = " ".join(str(text).split())
    s = _HEADER.sub(lambda m: f"{m.group(1)}=<redacted>", s)
    s = _BEARER.sub("Bearer <redacted>", s)
    s = _URL.sub(_url_repl, s)
    s = _KV.sub(lambda m: f"{m.group(1)}=<redacted>", s)
    return s if len(s) <= limit else s[: limit - 1] + "…"


def describe_exc(exc: BaseException, limit: int = MAX_DETAIL, max_depth: int = 4) -> str:
    """`Class: message <- CauseClass: message …` (sanitized, capped)."""
    parts: list[str] = []
    seen: set[int] = set()
    cur: BaseException | None = exc
    while cur is not None and id(cur) not in seen and len(parts) < max_depth:
        seen.add(id(cur))
        msg = " ".join(str(cur).split())
        parts.append(f"{type(cur).__name__}: {msg}" if msg else type(cur).__name__)
        cur = cur.__cause__ or (None if cur.__suppress_context__ else cur.__context__)
    return sanitize(" <- ".join(parts), limit)


def log_path(work_dir: Path, job_id: str) -> Path:
    return Path(work_dir) / "logs" / f"{job_id}.log"


class JobLog:
    """Append-only `<work_dir>/logs/<job_id>.log`. Never raises (diagnostics must not fail a job)."""

    def __init__(self, path: Path, now: Callable[[], float] = time.time):
        self.path = Path(path)
        self._now = now

    def write(self, msg: str) -> None:
        with contextlib.suppress(Exception):
            self.path.parent.mkdir(parents=True, exist_ok=True)
            stamp = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(self._now()))
            with self.path.open("a", encoding="utf-8") as f:
                f.write(f"{stamp} {sanitize(msg, 1000)}\n")
