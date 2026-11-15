"""2026-11-15 read-resilience (fakes only, NOT verified against real NotebookLM): idempotent reads
retry inside the adapter, the source list is read once per run, and ownership rules are intact."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace as NS

import notebooklm as nl
import pytest

from bili2nb.errors import Bili2nbError
from bili2nb.notebook import adapter as ad


def _src(id, title, status="READY"):
    return NS(id=id, title=title, status=NS(name=status))


class Sources:
    def __init__(self, items=(), fail_first=0, fail_all=False):
        self.items, self.calls, self.deleted, self.added = list(items), 0, [], []
        self.fail_first, self.fail_all = fail_first, fail_all

    async def list(self, nb):
        self.calls += 1
        if self.fail_all or self.calls <= self.fail_first:
            raise nl.NetworkError("curl: (56) Connection closed abruptly")
        return list(self.items)

    async def delete(self, nb, sid):
        self.deleted.append(sid)
        self.items = [x for x in self.items if x.id != sid]

    async def add_file(self, nb, path, title=None, wait=False):
        s = _src(f"new{len(self.added)}", path.name, "PROCESSING")
        self.added.append(path.name)
        self.items.append(s)
        return s


def _adapter(fake, notebooks=None):
    a = ad.NotebookAdapter()
    nbs = notebooks

    class C:
        sources = fake
        notebooks = nbs

        async def __aenter__(self):
            return self

        async def __aexit__(self, *x):
            return False

    a._client = lambda **kw: C()
    a.notes = []
    a.log_hook = a.notes.append
    return a


def _up(a, name, **kw):
    return a.upload_file("nb", Path("/x") / name, **kw)


def test_list_retries_until_it_succeeds_and_logs_each_failure():
    fake = Sources(fail_first=3)
    a = _adapter(fake)
    assert _up(a, "P01_audio.m4a") == "new0"
    assert fake.calls >= 4
    assert sum("read attempt" in n and "curl: (56)" in n for n in a.notes) == 3


def test_list_always_failing_stays_retryable_network_error_with_cause():
    fake = Sources(fail_all=True)
    a = _adapter(fake)
    with pytest.raises(Bili2nbError) as ei:
        _up(a, "P01_audio.m4a")
    assert ei.value.code == "NETWORK_ERROR" and "curl: (56)" in ei.value.detail
    assert fake.calls == ad.READ_ATTEMPTS and fake.added == []  # nothing was uploaded


def test_list_is_read_once_per_run_not_once_per_file():
    fake = Sources()
    a = _adapter(fake)
    for i in range(1, 6):
        _up(a, f"P{i:02d}_audio.m4a", taken=())
    # 1 initial read + one twin check (finds nothing -> disabled); never one per file
    assert fake.calls <= 2 and len(fake.added) == 5


def test_twin_check_failure_is_skipped_for_the_rest_of_the_run():
    fake = Sources()
    a = _adapter(fake)
    _up(a, "P01_audio.m4a")  # call 1 ok (before), call 2 twin check (finds none -> disabled)
    a._twin_off.clear()
    fake.fail_all = True
    _up(a, "P02_audio.m4a")  # cached before; twin check fails once -> disabled
    c = fake.calls
    _up(a, "P03_audio.m4a")
    assert fake.calls == c and len(fake.added) == 3
    assert any("twin check skipped" in n for n in a.notes)


def test_existing_unrecorded_cloud_source_is_reused_not_reuploaded():
    # P86 keyframes.pdf landed in the cloud but the job never recorded its id
    fake = Sources([_src("c86", "P86_keyframes.pdf"), _src("c85", "P85_keyframes.pdf")])
    a = _adapter(fake)
    assert _up(a, "P86_keyframes.pdf", taken=("c85",)) == "c86"
    assert fake.added == []
    # a source recorded for ANOTHER item is never reused as this file's upload
    assert _up(a, "P85_keyframes.pdf", taken=("c85", "c86")) == "new0"


def test_name_only_match_never_deletes_and_ready_is_never_deleted():
    fake = Sources([_src("u1", "P01_audio.m4a", "ERROR"), _src("u2", "P01_audio.m4a", "READY")])
    a = _adapter(fake)
    _up(a, "P01_audio.m4a", taken=("u2",))  # not owned, name matches: untouched
    assert fake.deleted == []
    # owned + READY: still never deleted
    fake2 = Sources([_src("o1", "P01_audio.m4a", "READY")])
    a2 = _adapter(fake2)
    assert _up(a2, "P01_audio.m4a", owned=("o1",)) == "o1"
    assert fake2.deleted == []


def test_owned_stuck_source_is_deleted_using_a_fresh_read_not_the_cache():
    fake = Sources([_src("o1", "P01_audio.m4a", "ERROR")])
    a = _adapter(fake)
    a._src_cache["nb"] = [_src("o1", "P01_audio.m4a", "READY")]  # stale cache must not hide status
    _up(a, "P01_audio.m4a", owned=("o1",))
    assert fake.deleted == ["o1"] and fake.calls >= 1


def test_sweep_retries_reads_seeds_cache_and_only_deletes_stuck_exact_names():
    fake = Sources([_src("s1", "P02_audio.m4a", "PREPARING"), _src("s2", "P02_audio.m4a", "READY"),
                    _src("s3", "other.m4a", "ERROR")], fail_first=2)
    a = _adapter(fake)
    assert a.sweep_stuck_stubs("nb", [], {"P02_audio.m4a"}) == ["s1"]
    assert fake.calls == 3 and fake.deleted == ["s1"]
    calls = fake.calls
    _up(a, "P09_audio.m4a")  # shares the sweep's read: no new list before the add
    assert fake.calls <= calls + 1


def test_sweep_that_cannot_read_is_best_effort():
    a = _adapter(Sources(fail_all=True))
    assert a.sweep_stuck_stubs("nb", [], {"P02_audio.m4a"}) == []
    assert any("sweep: skipped" in n for n in a.notes)


def test_notebook_exists_retries():
    n = {"c": 0}

    class NB:
        async def get_or_none(self, i):
            n["c"] += 1
            if n["c"] < 3:
                raise nl.NetworkError("curl: (56)")
            return NS(id=i)

    a = _adapter(Sources(), NB())
    assert a.notebook_exists("nb") is True and n["c"] == 3
