"""2026-11-15: the connection drops while the file REGISTRATION (ADD_SOURCE_FILE) response is being
read. The SDK's curl_cffi stream wrapper does not convert a mid-body failure, so the adapter sees a
RAW curl_cffi ConnectionError (an OSError, not httpx/SDK). Fakes only - NOT verified against the real
NotebookLM."""

from __future__ import annotations

import sys
from pathlib import Path
from types import SimpleNamespace as NS

import notebooklm as nl
import pytest
from curl_cffi.requests import exceptions as ce

from bili2nb.errors import Bili2nbError
from bili2nb.notebook import adapter as ad

RAW = "Failed to perform, curl: (56) Connection closed abruptly."


def _src(id, title, status="READY"):
    return NS(id=id, title=title, status=NS(name=status))


class Sources:
    """add_file pops scripted behaviours: an exception to raise (optionally after leaving the
    given sources in the cloud) or None for success."""

    def __init__(self, items=(), script=(), list_fail=None):
        self.items, self.deleted, self.added, self.calls = list(items), [], [], 0
        self.script = list(script)
        self.list_fail = list_fail  # callable(calls) -> bool: this list call fails

    async def list(self, nb):
        self.calls += 1
        if self.list_fail and self.list_fail(self.calls):
            raise ce.ConnectionError(RAW, 56)
        return list(self.items)

    async def delete(self, nb, sid):
        self.deleted.append(sid)
        self.items = [x for x in self.items if x.id != sid]

    async def add_file(self, nb, path, title=None, wait=False):
        self.added.append(path.name)
        step = self.script.pop(0) if self.script else None
        if step is None:
            s = _src(f"new{len(self.added)}", path.name, "PROCESSING")
            self.items.append(s)
            return s
        exc, leave = step
        self.items.extend(leave)
        raise exc


def _adapter(fake):
    a = ad.NotebookAdapter()

    class C:
        sources = fake

        async def __aenter__(self):
            return self

        async def __aexit__(self, *x):
            return False

    a._client = lambda **kw: C()
    a.notes = []
    a.log_hook = a.notes.append
    a._twin_off.add("nb")  # keep list calls out of the way
    return a


def _up(a, name="P07_audio.m4a", **kw):
    kw.setdefault("reconcile_sec", 0)
    return a.upload_file("nb", Path("/x") / name, **kw)


# -- A: the raw curl error is a network error everywhere net_errors() is used ----------------
def test_raw_curl_errors_are_network_errors():
    errs = ad.net_errors()
    assert isinstance(ce.ConnectionError(RAW, 56), errs)
    assert isinstance(ce.Timeout("t"), errs) and isinstance(ce.IncompleteRead("r"), errs)
    assert not isinstance(PermissionError("disk"), errs)  # a local OSError is NOT a lost response
    assert not isinstance(ce.InvalidURL("bad"), errs)


def test_net_errors_degrade_without_curl_cffi(monkeypatch):
    monkeypatch.setitem(sys.modules, "curl_cffi", None)
    monkeypatch.setitem(sys.modules, "curl_cffi.requests", None)
    errs = ad.net_errors()
    assert nl.NetworkError in errs and not any(e.__module__.startswith("curl_cffi") for e in errs)


def test_raw_curl_error_maps_to_retryable_network_error_with_cause():
    err = ad.map_sdk_error(ce.ConnectionError(RAW, 56), default="UPLOAD_FAILED")
    assert err.code == "NETWORK_ERROR" and "curl: (56)" in err.detail


# -- B: registration dropped -> verify the cloud, never leave a stub, never double-upload ----
def test_registration_drop_leaves_stub_it_is_logged_and_cleaned_before_raising():
    stub = _src("stub1", "P07_audio.m4a", "PREPARING")
    fake = Sources([_src("old", "other.m4a")], [(ce.ConnectionError(RAW, 56), [stub])])
    a = _adapter(fake)
    with pytest.raises(Bili2nbError) as ei:
        _up(a)
    assert ei.value.code == "NETWORK_ERROR" and "orphan_deleted=stub1" in ei.value.detail
    assert fake.deleted == ["stub1"] and fake.added == ["P07_audio.m4a"]
    assert any("connection lost" in n and "curl: (56)" in n for n in a.notes)


def test_registration_drop_then_retry_in_same_run_uploads_exactly_once():
    stub = _src("stub1", "P07_audio.m4a", "PREPARING")
    fake = Sources([], [(ce.ConnectionError(RAW, 56), [stub])])
    a = _adapter(fake)
    with pytest.raises(Bili2nbError):
        _up(a)
    assert _up(a) == "new2"  # the retry (what with_backoff does) succeeds with a clean cloud
    assert [s.id for s in fake.items] == ["new2"] and fake.deleted == ["stub1"]


def test_registration_drop_but_usable_source_already_in_cloud_is_claimed_not_reuploaded():
    landed = _src("ok1", "P07_audio.m4a", "READY")
    fake = Sources([], [(ce.ConnectionError(RAW, 56), [landed])])
    a = _adapter(fake)
    assert _up(a) == "ok1"
    assert fake.added == ["P07_audio.m4a"] and fake.deleted == []  # one attempt, nothing deleted


def test_registration_drop_never_deletes_what_it_cannot_prove_it_created():
    pre_stuck = _src("u1", "P07_audio.m4a", "PREPARING")  # existed BEFORE this call: not ours
    ready = _src("u2", "P07_audio.m4a", "ERROR")
    other = _src("x1", "unrelated.m4a", "PREPARING")
    fake = Sources([pre_stuck, ready, other], [(ce.ConnectionError(RAW, 56), [])])
    a = _adapter(fake)
    with pytest.raises(Bili2nbError) as ei:
        _up(a)
    assert ei.value.code == "NETWORK_ERROR" and fake.deleted == []


# -- B: even the verification read fails: remember the possible residue ----------------------
def test_registration_drop_and_list_also_fails_remembers_possible_residue_and_cleans_next_try():
    stub = _src("stub1", "P07_audio.m4a", "PREPARING")
    fail_after_first = {"on": False}
    fake = Sources([_src("old", "other.m4a")], [(ce.ConnectionError(RAW, 56), [stub])],
                   list_fail=lambda n: fail_after_first["on"])
    a = _adapter(fake)
    # the first (before) read works; everything after the failed registration cannot be read
    orig_add = fake.add_file

    async def add_then_break(*args, **kw):
        fail_after_first["on"] = True
        return await orig_add(*args, **kw)

    fake.add_file = add_then_break
    with pytest.raises(Bili2nbError) as ei:
        _up(a)
    assert ei.value.code == "NETWORK_ERROR"
    assert "possible_residue=1" in ei.value.detail  # not the "cloud did not receive it" claim
    assert fake.deleted == [] and a.has_suspects("nb")
    assert any("possible residue" in n for n in a.notes)
    fail_after_first["on"] = False  # network recovers: next attempt cleans, then uploads once
    assert _up(a) == "new2"
    assert fake.deleted == ["stub1"] and not a.has_suspects("nb")


def test_suspect_cleanup_still_respects_the_before_baseline_and_status():
    pre = _src("u1", "P07_audio.m4a", "PREPARING")  # was there before the failed registration
    stub = _src("stub1", "P07_audio.m4a", "PREPARING")
    ready_new = _src("r1", "P07_audio.m4a", "READY")
    fake = Sources([pre], [(ce.ConnectionError(RAW, 56), [stub])], list_fail=lambda n: n in (2, 3, 4, 5, 6, 7, 8))
    a = _adapter(fake)
    with pytest.raises(Bili2nbError):
        _up(a)
    fake.list_fail = None
    fake.items.append(ready_new)  # became usable meanwhile
    assert _up(a) == "r1"  # claimed, no second upload
    assert fake.deleted == ["stub1"] and fake.added == ["P07_audio.m4a"]


# -- C: unchanged behaviour for non-network errors --------------------------------------------
def test_non_network_error_is_not_reconciled_or_cleaned():
    fake = Sources([], [(RuntimeError("boom"), [_src("s", "P07_audio.m4a", "PREPARING")])])
    a = _adapter(fake)
    with pytest.raises(Bili2nbError) as ei:
        _up(a)
    assert ei.value.code == "UPLOAD_FAILED"
    assert fake.deleted == [] and fake.calls == 1  # only the pre-upload snapshot
    assert not a.has_suspects("nb")


# -- create_notebook shares net_errors(): a raw curl drop must reconcile, never be auto-retried --
def test_create_notebook_raw_curl_drop_reconciles_instead_of_creating_a_duplicate():
    class Notebooks:
        def __init__(self):
            self.items, self.created = [], 0

        async def list(self):
            return list(self.items)

        async def create(self, title):
            self.created += 1
            self.items.append(NS(id="nb9", title=title))
            raise ce.ConnectionError(RAW, 56)  # server made it, the response body was cut

    nbs = Notebooks()
    a = ad.NotebookAdapter()

    class C:
        notebooks = nbs

        async def __aenter__(self):
            return self

        async def __aexit__(self, *x):
            return False

    a._client = lambda **kw: C()
    assert a.create_notebook("T", reconcile_sec=5) == "nb9" and nbs.created == 1
