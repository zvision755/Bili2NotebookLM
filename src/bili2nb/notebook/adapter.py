"""NotebookAdapter: the ONLY module that talks to notebooklm-py (unofficial SDK).

Everything the SDK raises is mapped to a stable Bili2nbError code. Business code must
not import `notebooklm` directly.
"""

from __future__ import annotations

import asyncio
import contextlib
import os
import random
import threading
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any, TypeVar

from bili2nb.errors import Bili2nbError
from bili2nb.i18n import t as tr
from bili2nb.joblog import describe_exc, sanitize
from bili2nb.notebook import sdk_compat
from bili2nb.retry import RETRYABLE

T = TypeVar("T")
NOTEBOOK_URL = "https://notebooklm.google.com/notebook/{id}"
MAX_TITLE_LEN = 100
_STUCK = {"PREPARING", "ERROR"}  # only these may ever be deleted by our own cleanup
_USABLE = {"READY", "PROCESSING"}  # PREPARING = registered but bytes not yet accepted

# Read-only calls (sources.list / notebooks.get) are idempotent, so a dropped connection is
# retried INSIDE the adapter. Live (2026-11-15): on a 170+ source notebook a single list succeeds
# only ~10-20 % of the time and takes 3-10 s, so 6 attempts (waits 1,2,4,8,15 s + jitter) give
# ~60 % per call; the importer's own 8-attempt backoff around the whole step multiplies that.
READ_ATTEMPTS = 6
READ_BASE_DELAY = 1.0
READ_MAX_DELAY = 15.0
READ_DELAY_SCALE = 1.0  # tests set 0 so retries do not sleep

# A drop while the registration response is read (no `source_id` on the error) can only leave an
# unfinished PREPARING stub: the file bytes are sent in a LATER stage of the same call, so nothing
# usable can appear. Look briefly (list lag), do not poll the full reconcile window for it.
# Only a look, not a guarantee: whatever it cannot settle is carried to the NEXT attempt as a persisted
# suspicion, and no new registration of that file happens before the cloud was read successfully.
REGISTER_RECONCILE_SEC = 30.0

# curl_cffi errors that mean "the exchange broke on the wire, the server may have acted". They are
# OSError subclasses but NOT httpx/SDK errors: the SDK's curl transport converts failures only up
# to the response headers; a cut while the BODY streams (live: `curl: (56) Connection closed
# abruptly`) reaches us raw. Deliberately a short allow-list, not all of curl's RequestException
# (invalid URL / closed session / bad impersonation are caller bugs, not lost responses).
_CURL_NET_NAMES = ("ConnectionError", "Timeout", "IncompleteRead", "ChunkedEncodingError", "ProxyError")


def notebook_url(notebook_id: str) -> str:
    return NOTEBOOK_URL.format(id=notebook_id)


def make_title(video_title: str) -> str:
    t = " ".join((video_title or "").split()) or "Untitled"
    title = f"{tr('B站｜', 'Bilibili | ')}{t}"
    return title if len(title) <= MAX_TITLE_LEN else title[: MAX_TITLE_LEN - 1] + "…"


@dataclass(frozen=True)
class SourceInfo:
    id: str
    title: str | None
    status: str  # READY / PROCESSING / ERROR / PREPARING / UNKNOWN


_fresh_lock = threading.Lock()
_fresh_depth = 0
_fresh_orig_init = None


@contextlib.contextmanager
def _fresh_connections():
    """Force a brand-new TCP connection for every request made by SDK clients created inside.

    Live finding (Gate 4): libcurl silently RE-SENDS a POST when a *reused* keep-alive
    connection dies without a response. Google often processes the request and then drops the
    connection, so non-idempotent calls were executed twice (duplicate empty notebooks 2 s
    apart; a stuck twin source registered with every upload). `FRESH_CONNECT`+`FORBID_REUSE`
    remove that hidden retry; `scripts/probe_curl_post_retry.py` demonstrates 2 POSTs -> 1.

    Scope (V1.1): only `CurlCffiAsyncClient` instances CREATED while the block is active get
    the options (through the SDK's own `session_factory` hook). curl_cffi itself is not
    patched, so any other curl_cffi user in the process is unaffected. The patch is reference-
    counted under a lock: nested or concurrent blocks restore the original exactly once.
    """
    global _fresh_depth, _fresh_orig_init
    try:
        import curl_cffi.requests as cr
        from curl_cffi import CurlOpt
        from notebooklm import _curl_cffi_transport as transport
    except ImportError:  # httpx transport / SDK without curl_cffi: nothing to control here
        yield
        return
    cls = transport.CurlCffiAsyncClient
    with _fresh_lock:
        if _fresh_depth == 0:
            orig = cls.__init__

            def fresh_session(**kw):
                opts = dict(kw.pop("curl_options", None) or {})
                opts.update({CurlOpt.FRESH_CONNECT: 1, CurlOpt.FORBID_REUSE: 1})
                return cr.AsyncSession(curl_options=opts, **kw)

            def init(self, *a, **kw):
                if kw.get("session_factory") is None:  # an explicit caller factory always wins
                    kw["session_factory"] = fresh_session
                orig(self, *a, **kw)

            _fresh_orig_init = orig
            cls.__init__ = init
        _fresh_depth += 1
    try:
        yield
    finally:
        with _fresh_lock:
            _fresh_depth -= 1
            if _fresh_depth == 0:
                cls.__init__ = _fresh_orig_init
                _fresh_orig_init = None


def _sdk():
    import notebooklm  # imported lazily so convert never needs it

    return notebooklm


def net_errors() -> tuple[type[BaseException], ...]:
    """Errors that mean "the response may have been lost": the operation might have succeeded."""
    import httpx

    nl = _sdk()
    return (nl.NetworkError, nl.ServerError, TimeoutError, httpx.RequestError, *_curl_net_errors())


def _curl_net_errors() -> tuple[type[BaseException], ...]:
    """curl_cffi network exception classes; () when curl_cffi is not importable (httpx transport)."""
    try:
        from curl_cffi.requests import exceptions as ce
    except ImportError:
        return ()
    return tuple(c for n in _CURL_NET_NAMES if isinstance(c := getattr(ce, n, None), type))


def needs_cloud_check(exc: BaseException) -> bool:
    """True for every failure the outer loop will retry (the very same test: `map_sdk_error`'s code is
    in `retry.RETRYABLE`). After such a failure of a REGISTRATION the server may have acted, so the
    cloud must be checked before anything is registered again. Derived from the mapping instead of a
    second list of exception names: the two can never disagree (2026-11-16: a name list let other
    curl errors be retried blindly, producing a duplicate source). Login failures, a missing local file
    and programming errors map to non-retryable codes and are not in it."""
    return map_sdk_error(exc, default="UPLOAD_FAILED").code in RETRYABLE


def map_sdk_error(exc: BaseException, *, default: str) -> Bili2nbError:
    """Translate an SDK/network exception into a Bili2nbError (no secrets in message)."""
    if isinstance(exc, Bili2nbError):
        return exc
    nl = _sdk()
    name = type(exc).__name__
    if isinstance(exc, (nl.AuthError, nl.AuthExtractionError, FileNotFoundError)):
        return Bili2nbError(
            "AUTH_REQUIRED",
            tr("NotebookLM 未登录或会话已失效。请运行: bili2nb auth login",
               "Not signed in to NotebookLM, or the session has expired. Run: bili2nb auth login"),
            detail=name,
        )
    if isinstance(exc, nl.RateLimitError):
        return Bili2nbError("RATE_LIMITED", tr("NotebookLM 限流，请稍后重试。", "NotebookLM is rate-limiting requests. Try again later."), detail=name)
    if isinstance(exc, (nl.SourceTimeoutError, nl.WaitTimeoutError)):
        return Bili2nbError("SOURCE_NOT_READY", tr("等待来源处理完成超时。", "Timed out waiting for the source to finish processing."), detail=name)
    if isinstance(exc, nl.SourceProcessingError):
        return Bili2nbError("SOURCE_NOT_READY", tr("NotebookLM 报告来源处理失败。", "NotebookLM reported that source processing failed."), detail=name)
    if isinstance(exc, (*net_errors(), OSError)):
        return Bili2nbError("NETWORK_ERROR", tr("网络或服务端错误。", "Network or server error."),
                            detail=describe_exc(exc))  # class + short message + cause chain, sanitized
    return Bili2nbError(default, tr(f"NotebookLM 调用失败 ({name})", f"NotebookLM call failed ({name})"), detail=name)


class NotebookAdapter:
    def __init__(self, storage_path: str | None = None, profile: str | None = None):
        self._storage_path = storage_path
        self._profile = profile
        # Source ids THIS process registered/observed as stuck and could not delete yet. Callers
        # (the importer) persist them in the job record via `drain_orphans()`.
        self._pending_orphans: set[str] = set()
        # Optional sink for secret-free diagnostics (the importer points it at the per-job log).
        self.log_hook: Callable[[str], None] | None = None
        # Called with (notebook id, records) whenever the unresolved-registration records change; the
        # importer saves them in the job so a NEW process (bili2nb retry) still knows about them.
        self.suspect_hook: Callable[[str, list[dict]], None] | None = None
        # notebook id -> last full source list this adapter read (kept current incrementally by
        # our own adds/deletes). One big list read per run instead of one per uploaded file.
        self._src_cache: dict[str, list] = {}
        # notebooks whose post-upload twin check failed or found nothing: skipped for the run
        self._twin_off: set[str] = set()
        # notebook id -> [(file names, ids that existed before the failed registration)]. A
        # registration whose response was lost, and whose cloud state we could not read afterwards,
        # may have left a PREPARING stub we cannot name yet. The next successful fresh read deletes
        # exactly: stuck + one of those names + NOT in that baseline (it appeared after our attempt).
        self._suspects: dict[str, list[tuple[frozenset, frozenset]]] = {}

    # -- idempotent reads with their own retry ------------------------------
    async def _read(self, what: str, fn, attempts: int = READ_ATTEMPTS):
        """Run an idempotent read; retry network-class failures with a short backoff. Every
        failure goes to the job log. The last error propagates unchanged (-> NETWORK_ERROR)."""
        errs = (*net_errors(), OSError)
        for i in range(attempts):
            try:
                return await fn()
            except errs as exc:
                final = i == attempts - 1
                self._note(f"{what}: read attempt {i + 1}/{attempts} failed ({describe_exc(exc)})"
                           f"{'' if final else ' - retrying'}")
                if final:
                    raise
                delay = min(READ_MAX_DELAY, READ_BASE_DELAY * 2**i) * (1 + random.random() * 0.2)
                await asyncio.sleep(delay * READ_DELAY_SCALE)
        raise AssertionError("unreachable")

    async def _list(self, client, notebook_id, attempts: int = READ_ATTEMPTS):
        """Fresh sources.list with retry; also refreshes the cache."""
        items = await self._read("sources.list", lambda: client.sources.list(notebook_id), attempts)
        self._src_cache[notebook_id] = list(items)
        return items

    def _cache_drop(self, notebook_id, ids) -> None:
        cached = self._src_cache.get(notebook_id)
        if cached is not None:
            self._src_cache[notebook_id] = [s for s in cached if s.id not in set(ids)]

    def has_suspects(self, notebook_id: str) -> bool:
        return bool(self._suspects.get(notebook_id))

    def export_suspects(self, notebook_id: str) -> list[dict]:
        """JSON-friendly records of registrations whose outcome is unknown (file names + the source
        ids that existed before). Nothing sensitive: the importer stores them in the job record."""
        return [{"names": sorted(n), "baseline": sorted(b)} for n, b in self._suspects.get(notebook_id, ())]

    def restore_suspects(self, notebook_id: str, records) -> None:
        """Load records a previous process saved (see `export_suspects`). Malformed ones are ignored."""
        for r in records or ():
            try:
                self._add_suspect(notebook_id, frozenset(r["names"]), frozenset(r["baseline"]))
            except (KeyError, TypeError):
                continue
        if records:
            self._note(f"restored {len(self._suspects.get(notebook_id, ()))} unresolved registration record(s) "
                       "from the job; the cloud is read before anything is registered again")

    def _add_suspect(self, notebook_id, names: frozenset, baseline: frozenset) -> None:
        cur = self._suspects.setdefault(notebook_id, [])
        for i, (n, b) in enumerate(cur):
            if n == names:  # same file again: an id is evidence if it is new vs ANY earlier baseline
                cur[i] = (n, b & baseline)
                return
        cur.append((names, baseline))

    def _match_suspects(self, notebook_id, names) -> list[tuple[frozenset, frozenset]]:
        return [e for e in self._suspects.get(notebook_id, ()) if e[0] & set(names)]

    def _set_suspects(self, notebook_id, *, resolve=(), add=None) -> None:
        """Remove resolved records, add a new one, and tell the persistence hook (one call)."""
        cur = [e for e in self._suspects.get(notebook_id, ()) if e not in resolve]
        if cur:
            self._suspects[notebook_id] = cur
        else:
            self._suspects.pop(notebook_id, None)
        if add is not None:
            self._add_suspect(notebook_id, *add)
        hook = self.suspect_hook
        if hook is not None:
            try:
                hook(notebook_id, self.export_suspects(notebook_id))
            except Exception as exc:  # noqa: BLE001 - a store problem must not hide the real error
                self._note(f"could not persist the unresolved registration record ({describe_exc(exc)})")

    def _suspect_evidence(self, entries, sources) -> set[str]:
        """Ids in a FRESH list that are provably products of our failed registration attempts."""
        out: set[str] = set()
        for names, baseline in entries:
            out |= {s.id for s in sources if s.id not in baseline and s.title in names}
        return out

    def _note(self, msg: str) -> None:
        hook = self.log_hook
        if hook is not None:
            with contextlib.suppress(Exception):  # diagnostics must never change behaviour
                hook(sanitize(msg, 600))

    def drain_orphans(self) -> list[str]:
        """Hand over (and forget) the ids of our own stuck sources that still need deleting."""
        out = sorted(self._pending_orphans)
        self._pending_orphans.clear()
        return out

    @property
    def account_key(self) -> str:
        """Which saved NotebookLM profile this adapter uses (idempotency scope)."""
        return self._profile or os.environ.get("NOTEBOOKLM_PROFILE") or "default"

    def _client(self, **overrides):
        nl = _sdk()
        # Live finding (2026-11-08): the default httpx transport gets "Server disconnected"
        # on NotebookLM upload endpoints; the SDK's curl_cffi transport (browser TLS
        # fingerprint, PoC-grade in the SDK) uploads fine. User can override via env.
        os.environ.setdefault("NOTEBOOKLM_TRANSPORT", "curl_cffi")
        return nl.NotebookLMClient.from_storage(
            path=self._storage_path, profile=self._profile, **overrides
        )

    def _run(
        self,
        coro_factory: Callable[[Any], Awaitable[T]],
        *,
        default: str,
        client_kwargs: dict | None = None,
        fresh: bool = False,
    ) -> T:
        async def go() -> T:
            async with self._client(**(client_kwargs or {})) as client:
                return await coro_factory(client)

        try:
            if fresh:  # non-idempotent writes: no hidden transport-level re-send
                with _fresh_connections():
                    return asyncio.run(go())
            return asyncio.run(go())
        except KeyboardInterrupt:
            raise
        except Exception as exc:
            raise map_sdk_error(exc, default=default) from exc

    # -- auth -------------------------------------------------------------
    def check_auth(self) -> int:
        """Really call NotebookLM (read-only list). Returns number of notebooks."""

        async def op(client):
            return len(await client.notebooks.list())

        return self._run(op, default="AUTH_REQUIRED")

    def source_limit(self) -> tuple[int, str]:
        """Per-notebook source quota of THIS account -> (limit, origin).

        origin "server": read from NotebookLM (public `settings.get_account_limits()`); "default":
        the server gave no usable number, so the conservative documented free-tier value is used
        (which can only make the planner merge MORE, never exceed a real quota)."""
        from bili2nb.planner import DEFAULT_SOURCE_LIMIT

        async def op(client):
            return (await client.settings.get_account_limits()).source_limit

        value = self._run(op, default="NETWORK_ERROR")
        if isinstance(value, int) and not isinstance(value, bool) and value > 0:
            return value, "server"
        return DEFAULT_SOURCE_LIMIT, "default"

    # -- notebooks / sources ---------------------------------------------
    def create_notebook(self, title: str, *, reconcile_sec: float = 20.0) -> str:
        """Create a notebook. Creation is NOT idempotent, so if the response is lost
        (network/server error) we look for a NEW notebook with this title before failing,
        and never auto-retry an ambiguous create (that could make duplicate notebooks)."""

        sdk_compat.require("create_notebook")  # stop BEFORE any cloud write if the SDK changed

        async def op(client):
            before = {n.id for n in await client.notebooks.list()}
            try:
                return (await client.notebooks.create(title)).id
            except net_errors() as exc:
                deadline = time.monotonic() + reconcile_sec
                while True:
                    new = [n for n in await client.notebooks.list()
                           if n.id not in before and n.title == title]
                    if new:
                        return new[0].id
                    if time.monotonic() >= deadline:
                        break
                    await asyncio.sleep(3.0)
                raise Bili2nbError(
                    "NOTEBOOK_CREATE_FAILED",
                    tr("创建笔记本时连接中断，且未发现新笔记本。为避免重复建本不会自动重试；"
                       "请先在 NotebookLM 确认没有同名新笔记本，再用 retry 重试。",
                       "The connection dropped while creating the notebook and no new notebook was found. "
                       "To avoid creating duplicates it is not retried automatically; first check in NotebookLM "
                       "that there is no new notebook with the same name, then use retry."),
                    detail=type(exc).__name__,
                ) from exc

        # Live Gate 3 incident: the SDK's own server-error auto-retry re-sent this
        # non-idempotent create and produced a DUPLICATE notebook. Disable it here.
        return self._run(op, default="NOTEBOOK_CREATE_FAILED",
                         client_kwargs={"server_error_max_retries": 0}, fresh=True)

    def notebook_exists(self, notebook_id: str) -> bool:
        async def op(client):
            got = await self._read("notebooks.get", lambda: client.notebooks.get_or_none(notebook_id))
            return got is not None

        return self._run(op, default="NETWORK_ERROR")

    def upload_file(
        self,
        notebook_id: str,
        path: Path,
        title: str | None = None,
        *,
        reconcile_sec: float = 90.0,
        owned=(),
        taken=(),
    ) -> str:
        """Upload one file WITHOUT waiting for processing; returns the source id.

        Idempotent + reconciling (observed live: the server often accepts a file but the HTTP
        response is dropped, so the SDK raises NetworkError although the source exists):
          1. if a usable source with the same filename/title already exists, reuse it;
          2. on a network-class error, look the source up (up to `reconcile_sec`) before ever
             re-uploading. This method itself never loops: it makes ONE add_file attempt.

        Deleting stuck sources (PREPARING/ERROR) requires OWNERSHIP EVIDENCE, never just a
        matching name (a same-named source may be the user's own):
          * ids in `owned` (recorded in the job from an earlier attempt) or in this adapter's
            pending list; and/or
          * sources that appeared DURING this call (not in the pre-call snapshot), carry our
            file name/title, and are stuck; and/or
          * the id the SDK attached to its exception (`source_id`).
        READY/PROCESSING sources are never deleted.

        `taken` = ids of sources this job already assigned to OTHER items. They are never reused
        as "this file's earlier upload": every part of a multi-part video uploads a file with the
        same name (audio.m4a / keyframes.pdf), and the display-title rename does not reliably
        stick, so a bare name match would swallow the next part's upload (live, 2026-11-10).
        """
        sdk_compat.require("upload_file")  # stop BEFORE any cloud write if the SDK changed
        names = {path.name} | ({title} if title else set())
        owned_ids = {*owned, *self._pending_orphans}
        taken_ids = set(taken)

        async def op(client):
            if os.environ.get("BILI2NB_CHUNKED_UPLOAD", "1") != "0":
                from .chunked_upload import install_chunked_upload

                install_chunked_upload(client)  # raises SDK_INCOMPATIBLE instead of degrading
            matched = self._match_suspects(notebook_id, names)
            try:
                before = await self._before_list(client, notebook_id, names, owned_ids, taken_ids)
            except Exception as lexc:
                if matched and needs_cloud_check(lexc):
                    # The cloud may already hold this file (an earlier registration was lost) and we cannot
                    # look: registering again could duplicate it. Stop; the job keeps the record.
                    self._note(f"upload {path.name}: cloud may already hold this file (an earlier registration "
                               f"was lost) and the source list cannot be read ({describe_exc(lexc)}); "
                               "not registering it again until it can be checked")
                    raise Bili2nbError(
                        "NETWORK_ERROR",
                        tr("上次上传的响应丢失，云端可能已经有这个文件，但现在读不到来源列表。为避免重复上传，"
                           "先不再上传；稍后重试会先核对云端。也可以先在 NotebookLM 里确认是否已有该文件。",
                           "The response of the previous upload was lost, so the cloud may already hold this file, "
                           "but the source list cannot be read right now. To avoid a duplicate nothing is uploaded; "
                           "retry later and the cloud is checked first. You can also check NotebookLM for the file."),
                        detail=sanitize(f"{describe_exc(lexc)} possible_residue=1"),
                    ) from lexc
                raise
            before_ids = {s.id for s in before}
            # (1) leftovers we can PROVE are ours from earlier attempts (recorded ids, or stubs that
            # appeared after a registration of ours whose outcome we could not verify)
            fresh_evidence = {s.id for s in before if s.id not in taken_ids and s.status.name in _USABLE
                              and s.id in self._suspect_evidence(matched, before)}
            suspect_ids = self._suspect_evidence(matched, before)
            if suspect_ids:
                self._note(f"upload {path.name}: earlier dropped registration left {sorted(suspect_ids)} "
                           "(checked in a fresh read of the cloud)")
            deleted0, _failed0 = await self._delete_owned(client, notebook_id, before, owned_ids | suspect_ids)
            if deleted0:
                self._note(f"upload {path.name}: removing unfinished source(s) left by an earlier "
                           f"dropped registration {sorted(deleted0)}")
            usable = sorted((s for s in before
                             if s.id not in taken_ids and s.title in names and s.status.name in _USABLE),
                            key=lambda s: s.id not in fresh_evidence)  # what our own attempt left comes first
            if usable:
                if len(usable) > 1 and fresh_evidence:
                    self._note(f"upload {path.name}: more than one usable source with this name {[s.id for s in usable]}; "
                               "using the one the earlier attempt left, nothing is deleted - please check NotebookLM")
                elif fresh_evidence:
                    self._note(f"upload {path.name}: the earlier dropped registration had in fact landed "
                               f"({usable[0].id}); claimed it instead of uploading again")
                self._set_suspects(notebook_id, resolve=matched)
                return usable[0].id
            # Record BEFORE the registration: a crash / Ctrl+C / kill mid-call leaves the record for the next run
            inflight = (frozenset(names), frozenset(before_ids))
            self._set_suspects(notebook_id, resolve=matched, add=inflight)
            try:
                src = await client.sources.add_file(notebook_id, path, title=title, wait=False)
            except Exception as exc:
                if not needs_cloud_check(exc):  # rejected / login / local problem: nothing is in flight
                    self._set_suspects(notebook_id, resolve=[inflight])
                    raise
                self._src_cache.pop(notebook_id, None)  # outcome unknown: re-read the cloud
                cause = describe_exc(exc)
                self._note(f"upload {path.name}: connection lost ({cause}); looking for what landed")
                # Everything below is cleanup/diagnosis: a failure here must NEVER mask `exc`
                # (the original NETWORK_ERROR is what the caller retries on).
                found = None
                try:
                    window = reconcile_sec if getattr(exc, "source_id", None) else min(
                        reconcile_sec, REGISTER_RECONCILE_SEC)
                    found = await self._reconcile(client, notebook_id, names, before_ids, window)
                except Exception as rexc:  # noqa: BLE001
                    self._note(f"upload {path.name}: reconcile failed ({describe_exc(rexc)})")
                if found is not None and found.status.name in _USABLE:
                    self._note(f"upload {path.name}: the registration had landed ({found.id}); claimed it")
                    self._set_suspects(notebook_id, resolve=[inflight])
                    return found.id
                evidence = {getattr(exc, "source_id", None)} - {None}
                listed = True
                try:
                    now = await self._list(client, notebook_id, 3)
                except Exception as lexc:  # noqa: BLE001 - best effort
                    now, listed = [], False
                    self._note(f"upload {path.name}: sources.list failed ({describe_exc(lexc)})")
                evidence |= {s.id for s in now if s.id not in before_ids and s.title in names}
                if found is not None:  # a stuck match reconcile saw (PREPARING/ERROR) is ours too
                    evidence.add(found.id)
                deleted, failed = await self._delete_owned(client, notebook_id, now, evidence)
                # Provably ours (SDK-attached id / seen by reconcile) but never deleted because we
                # could not list or delete: remember it so the importer persists it as an orphan.
                unlisted = {i for i in evidence if i not in deleted and i not in failed}
                if not listed:
                    self._pending_orphans |= unlisted
                    # We could not even read the cloud: a stub we cannot name may exist. The record made
                    # before the call stays (and is persisted): the next attempt - in this process or a
                    # later `retry` - reads the cloud first and registers nothing until it has.
                    self._note(f"upload {path.name}: possible residue in the cloud could not be "
                               "checked; it is verified before this file is registered again")
                elif deleted or failed:
                    self._set_suspects(notebook_id, resolve=[inflight])  # what it left is handled
                else:
                    # Read fine, nothing of ours visible yet. The listing can lag behind the server, so
                    # the record stays: the next attempt makes one more fresh read before registering.
                    self._note(f"upload {path.name}: nothing visible in the cloud yet; "
                               "it is read once more before this file is registered again")
                self._note(f"upload {path.name}: cleanup deleted={sorted(deleted)} "
                           f"could_not_delete={sorted(failed)} unverified={sorted(unlisted)}")
                if failed:
                    raise Bili2nbError(
                        "UPLOAD_FAILED",
                        tr("上传未完成（服务端断开连接，留下未能清理的未完成来源）。已避免重复上传；请使用 retry 重试。",
                           "The upload did not finish (the server dropped the connection and left unfinished sources "
                           "that could not be cleaned up). Duplicate uploads were avoided; use retry."),
                        detail=sanitize(f"{cause} orphan_source_ids={','.join(sorted(failed))}"),
                        extra={"orphan_source_ids": sorted(failed)},
                    ) from exc
                if not listed:
                    raise Bili2nbError(
                        "NETWORK_ERROR", tr("上传时连接中断，且无法核对云端残留；已记下可疑来源，重试时会先核对、清理，核对不了就不会再上传。",
                                        "The connection dropped during upload and the cloud could not be checked; this was recorded, and a retry checks and cleans first and uploads nothing until it can."),
                        detail=sanitize(f"{cause} possible_residue=1"
                                        + (f" orphan_pending={','.join(sorted(unlisted))}" if unlisted else "")),
                    ) from exc
                if deleted:
                    raise Bili2nbError(
                        "NETWORK_ERROR", tr("上传时连接中断；已清理该次留下的未完成来源，可安全重试。",
                                        "The connection dropped during upload; the unfinished sources it left were cleaned up, so retrying is safe."),
                        detail=sanitize(f"{cause} orphan_deleted={','.join(sorted(deleted))}"),
                    ) from exc
                # Nothing of ours visible: repeating is allowed, after one more fresh read (kept record).
                raise Bili2nbError(
                    "NETWORK_ERROR", tr("上传时连接中断，云端暂未看到该文件；重试前会再核对一次。",
                                    "The connection dropped during upload and the cloud does not show the file yet; it is checked once more before retrying."),
                    detail=cause,
                ) from exc
            # (KeyboardInterrupt / kill: the record made before the call stays for the next run)
            self._set_suspects(notebook_id, resolve=[inflight])  # registered and answered: nothing in doubt
            # Live: each upload leaves an extra stuck registration (same name) behind. It is ours
            # because it appeared during THIS call.
            # Best effort, SINGLE attempt. Skipped for the rest of the run after one failure (huge
            # notebooks) or after the first check that finds no twin; the end-of-run sweep covers
            # stubs by exact name. It keeps running only while it keeps finding twins.
            if notebook_id not in self._twin_off:
                try:
                    after = await self._list(client, notebook_id, 1)
                except Exception as lexc:  # noqa: BLE001
                    self._twin_off.add(notebook_id)
                    self._note(f"upload {path.name}: twin check skipped for this run ({describe_exc(lexc)})")
                else:
                    twins = {s.id for s in after if s.id not in before_ids and s.id != src.id
                             and s.title in names}
                    if not twins:  # this server leaves none now: stop re-reading for the run
                        self._twin_off.add(notebook_id)
                    with contextlib.suppress(Exception):
                        await self._delete_owned(client, notebook_id, after, twins)
            elif all(hasattr(src, a) for a in ("id", "title", "status")):
                self._src_cache.setdefault(notebook_id, []).append(src)
            else:
                self._src_cache.pop(notebook_id, None)
            return src.id

        return self._run(op, default="UPLOAD_FAILED", fresh=True)

    async def _before_list(self, client, notebook_id, names, owned_ids, taken_ids):
        """The pre-upload snapshot. Reuses this run's cached list (read once at the start, kept
        current by our own adds/deletes) EXCEPT when freshness matters for safety: we may delete
        owned stuck sources (their status must be current, READY is never deleted), or a not-taken
        same-name source is cached as not usable (it may have become READY)."""
        cached = self._src_cache.get(notebook_id)
        if (cached is None or owned_ids or notebook_id in self._suspects
                or any(s.id not in taken_ids and s.title in names and s.status.name not in _USABLE
                       for s in cached)):
            return await self._list(client, notebook_id)
        return list(cached)

    async def _delete_owned(self, client, notebook_id, sources, owned_ids) -> tuple[list[str], list[str]]:
        """Delete stuck (PREPARING/ERROR) sources whose id is in `owned_ids`. Never touches
        READY/PROCESSING or anything else. Returns (deleted, failed); failed ids are remembered
        in `_pending_orphans` so they can be persisted and retried. Cleanup never raises."""
        deleted: list[str] = []
        failed: list[str] = []
        for s in sources:
            if s.id not in owned_ids or s.status.name not in _STUCK:
                continue
            try:
                await client.sources.delete(notebook_id, s.id)
                deleted.append(s.id)
                self._cache_drop(notebook_id, [s.id])
                self._pending_orphans.discard(s.id)
            except Exception:  # noqa: BLE001 - best effort, but remember it
                failed.append(s.id)
                self._pending_orphans.add(s.id)
        return deleted, failed

    def cleanup_owned(self, notebook_id: str, source_ids) -> list[str]:
        """Delete recorded orphans of this job that are STILL stuck. Returns the ids that remain
        (could not be deleted). Ids that vanished or became READY/PROCESSING are dropped, not deleted."""
        ids = set(source_ids)
        if not ids:
            return []
        sdk_compat.require("cleanup_owned")

        async def op(client):
            sources = await self._list(client, notebook_id)
            _, failed = await self._delete_owned(client, notebook_id, sources, ids)
            return failed

        return self._run(op, default="NETWORK_ERROR", fresh=True)

    async def _reconcile(self, client, notebook_id, names, known, window_sec):
        """Poll for a NEW source matching the filename/title; wait out PREPARING briefly. A failed
        read inside the window is tried again until the window ends (a huge notebook lists slowly and
        unreliably); if NO read ever succeeded the last error is raised (the caller treats the cloud as
        unreadable)."""
        deadline = time.monotonic() + window_sec
        found = None
        reads, last = 0, None
        while True:
            try:
                items = await self._list(client, notebook_id, 3)
            except Exception as exc:
                if not needs_cloud_check(exc):
                    raise
                last = exc
                self._note(f"reconcile: source list unreadable ({describe_exc(exc)})")
            else:
                reads += 1
                for s in items:
                    if s.id not in known and s.title in names and (
                        found is None or s.status.name in _USABLE
                    ):
                        found = s  # prefer a usable match over a stuck twin (live: 2 new per attempt)
                if found is not None and found.status.name in _USABLE:
                    return found
            if time.monotonic() >= deadline:
                if reads == 0 and last is not None:
                    raise last
                return found
            await asyncio.sleep(3.0)

    def list_sources(self, notebook_id: str) -> list[SourceInfo]:
        async def op(client):
            return [
                SourceInfo(s.id, s.title, s.status.name)
                for s in await self._list(client, notebook_id)
            ]

        return self._run(op, default="NETWORK_ERROR")

    def finalize_sources(self, notebook_id: str, titles: dict[str, str]) -> tuple[list[str], list[str]]:
        """After READY: check what is REALLY in the notebook and apply the display titles.

        `titles` maps source id -> wanted title. Returns (missing, untitled): ids that are not in
        the cloud at all, and ids still carrying another title after a best-effort rename (the
        server often keeps the file name; harmless for content, so it is only a warning). Only
        sources this job recorded are renamed; nothing is ever deleted here."""

        async def op(client):
            have = {s.id: s for s in await self._list(client, notebook_id)}
            missing = sorted(i for i in titles if i not in have)
            for sid, want in titles.items():
                if sid in have and have[sid].title != want:
                    with contextlib.suppress(Exception):  # cosmetic; reported via `untitled`
                        await client.sources.rename(notebook_id, sid, want)
            now = {s.id: s for s in await self._list(client, notebook_id)}
            untitled = sorted(i for i, want in titles.items() if i in now and now[i].title != want)
            return missing, untitled

        return self._run(op, default="NETWORK_ERROR")

    def sweep_stuck_stubs(self, notebook_id: str, keep_ids, file_names) -> list[str]:
        """Delete stuck (PREPARING/ERROR) registrations left behind by a dropped upload that a
        later attempt could not prove were ours (live V-4, 2026-11-10: one `P113-P117_audio.m4a`
        stub survived a retried upload and stayed PREPARING, counting against the source quota).

        Ownership evidence = the cloud title is EXACTLY the local file name this job uploaded
        (merged-group and staged per-part names are unique to the job) AND the source is stuck
        AND it is not one of the ids the job recorded. READY/PROCESSING and everything else are
        never touched. Best effort: never raises; returns the ids actually deleted."""
        keep, names = set(keep_ids), set(file_names)
        if not names:
            return []

        async def op(client):
            deleted: list[str] = []
            # the one full read of the run: its result also seeds the upload snapshot cache
            for s in await self._list(client, notebook_id):
                if s.id in keep or s.title not in names or s.status.name not in _STUCK:
                    continue
                with contextlib.suppress(Exception):
                    await client.sources.delete(notebook_id, s.id)
                    deleted.append(s.id)
                    self._cache_drop(notebook_id, [s.id])
            return deleted

        try:
            out = self._run(op, default="NETWORK_ERROR")
        except Exception as exc:  # noqa: BLE001 - quota hygiene must not fail the run
            self._note(f"sweep: skipped ({describe_exc(exc)})")
            return []
        self._note(f"sweep: removed {len(out)} stuck stub(s) {sorted(out)}")
        return out

    def wait_ready(self, notebook_id: str, source_id: str, timeout: float = 600.0) -> SourceInfo:
        """Block until the source is READY; raises SOURCE_NOT_READY on error/timeout."""

        async def op(client):
            s = await client.sources.wait_until_ready(notebook_id, source_id, timeout=timeout)
            return SourceInfo(s.id, s.title, s.status.name)

        info = self._run(op, default="SOURCE_NOT_READY")
        if info.status != "READY":
            raise Bili2nbError("SOURCE_NOT_READY", tr(f"来源状态为 {info.status}，不是 READY。", f"Source status is {info.status}, not READY."))
        return info
