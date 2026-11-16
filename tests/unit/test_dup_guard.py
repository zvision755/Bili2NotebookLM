"""2026-11-16: no retry of an upload may register the same file twice.

Invariant under test: while the cloud cannot be shown to be free of a leftover from an earlier
attempt, no new registration of the same file is made. Fakes only - NOT verified against the real
NotebookLM."""

from __future__ import annotations

import random
from pathlib import Path
from types import SimpleNamespace as NS

import notebooklm as nl
import pytest
from curl_cffi.requests import exceptions as ce

from bili2nb.errors import Bili2nbError
from bili2nb.jobs.db import JobStore
from bili2nb.notebook import adapter as ad
from bili2nb.retry import RETRYABLE, with_backoff

RAW = "Failed to perform, curl: (56) Connection closed abruptly."
NAME = "P07_audio.m4a"


def _src(id, title, status="READY"):
    return NS(id=id, title=title, status=NS(name=status))


class Cloud:
    """A notebook. add_file always lands ONE source (status `land_status`) and then raises `exc`
    (a lost response) when scripted; `list_fail(n)` makes the n-th list call raise."""

    def __init__(self, items=(), script=(), list_fail=None, land_status="PREPARING"):
        self.items, self.deleted, self.added = list(items), [], []
        self.script, self.list_fail, self.calls = list(script), list_fail, 0
        self.land_status, self.n = land_status, 0

    def same_name(self, name=NAME):
        return [s for s in self.items if s.title == name]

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
        self.n += 1
        exc = self.script.pop(0) if self.script else None
        if exc is None:
            s = _src(f"new{self.n}", path.name, "PROCESSING")
            self.items.append(s)
            return s
        self.items.append(_src(f"lost{self.n}", path.name, self.land_status))
        raise exc


def _adapter(cloud, *, twin_off=True):
    a = ad.NotebookAdapter()

    class C:
        sources = cloud

        async def __aenter__(self):
            return self

        async def __aexit__(self, *x):
            return False

    a._client = lambda **kw: C()
    a.notes = []
    a.log_hook = a.notes.append
    if twin_off:
        a._twin_off.add("nb")
    return a


def _up(a, name=NAME, **kw):
    kw.setdefault("reconcile_sec", 0)
    return a.upload_file("nb", Path("/x") / name, **kw)


# ---------------------------------------------------------------- gap 1: one source of truth
def _all_exceptions():
    out = [ce.RequestException("x"), ce.HTTPError("x"), ce.InvalidURL("x"), ce.SessionClosed("x")]
    out += [cls("x") for cls in set(ce.CODE2ERROR.values())]
    out += [nl.NetworkError("x"), nl.ServerError("x"), nl.RateLimitError("x"), nl.AuthError("x"),
            TimeoutError("x"), ConnectionResetError("x"), PermissionError("x"), FileNotFoundError("x"),
            OSError("x"), RuntimeError("x"), ValueError("x")]
    return out


@pytest.mark.parametrize("exc", _all_exceptions(), ids=lambda e: type(e).__name__)
def test_reconcile_decision_equals_retry_decision(exc):
    """Whatever the outer loop will retry (map_sdk_error code in RETRYABLE) is verified first."""
    retried = ad.map_sdk_error(exc, default="UPLOAD_FAILED").code in RETRYABLE
    assert ad.needs_cloud_check(exc) == retried
    cloud = Cloud(script=[exc])
    a = _adapter(cloud)
    with pytest.raises(Bili2nbError) as ei:
        _up(a)
    assert (ei.value.code in RETRYABLE) == retried
    if retried:  # stub the lost registration left was found and cleaned, or remembered
        assert cloud.deleted == ["lost1"] and cloud.calls >= 2
    else:
        assert cloud.deleted == [] and not a.has_suspects("nb")


def test_auth_and_rejected_file_errors_are_not_treated_as_lost_responses():
    assert not ad.needs_cloud_check(nl.AuthError("x"))
    assert not ad.needs_cloud_check(FileNotFoundError("gone"))
    assert not ad.needs_cloud_check(RuntimeError("boom"))


# ---------------------------------------------------------------- gap 2: persisted suspicion
def test_unreadable_cloud_after_drop_is_persisted_and_survives_a_new_process():
    cloud = Cloud(script=[ce.HTTPError("x")], list_fail=lambda n: n >= 2)  # only the first read works
    store: dict = {}
    a = _adapter(cloud)
    a.suspect_hook = lambda nb, recs: store.__setitem__(nb, recs)
    with pytest.raises(Bili2nbError):
        _up(a)
    assert store["nb"] and store["nb"][0]["names"] == [NAME]  # persisted, JSON-friendly
    # --- new process: fresh adapter, cloud readable again, record restored from the job
    cloud.list_fail = None
    b = _adapter(cloud)
    b.suspect_hook = lambda nb, recs: store.__setitem__(nb, recs)
    b.restore_suspects("nb", store["nb"])
    assert _up(b) == "new2"
    assert cloud.deleted == ["lost1"] and [s.id for s in cloud.same_name()] == ["new2"]
    assert not store["nb"]  # cleared once the cloud was read and handled
    assert any("earlier dropped registration" in n for n in b.notes)


def test_registration_in_flight_is_recorded_before_the_call_so_a_killed_run_is_covered():
    class Killed(BaseException):
        pass

    store: dict = {}
    cloud = Cloud(script=[Killed()])
    a = _adapter(cloud)
    a.suspect_hook = lambda nb, recs: store.__setitem__(nb, recs)
    with pytest.raises(Killed):
        _up(a)
    assert store["nb"]  # nothing to clean it up in-process, but the next run knows
    b = _adapter(cloud)
    b.restore_suspects("nb", store["nb"])
    assert _up(b) == "new2" and cloud.deleted == ["lost1"]


def test_successful_upload_leaves_no_record():
    store: dict = {}
    cloud = Cloud()
    a = _adapter(cloud)
    a.suspect_hook = lambda nb, recs: store.__setitem__(nb, recs)
    assert _up(a) == "new1"
    assert not store.get("nb") and not a.has_suspects("nb")


def test_job_store_persists_suspects_and_migrates_old_databases(tmp_path):
    import sqlite3

    path = tmp_path / "jobs.sqlite"
    st = JobStore(path)
    j = st.create(video_key="k", account_key="a", mode="auto", url="u", options={})
    assert j.suspects == []
    rec = [{"names": [NAME], "baseline": ["a", "b"]}]
    st.update(j.job_id, suspects=rec)
    assert JobStore(path).get(j.job_id).suspects == rec
    c = sqlite3.connect(path)  # an older database without the column
    c.execute("ALTER TABLE jobs DROP COLUMN suspects")
    c.commit()
    c.close()
    assert JobStore(path).get(j.job_id).suspects == []


# ---------------------------------------------------------------- gap 3: claiming
def test_lost_response_but_source_is_already_processing_is_claimed_across_processes():
    cloud = Cloud(script=[ce.IncompleteRead("x")], list_fail=lambda n: n >= 2, land_status="PROCESSING")
    store: dict = {}
    a = _adapter(cloud)
    a.suspect_hook = lambda nb, recs: store.__setitem__(nb, recs)
    with pytest.raises(Bili2nbError):
        _up(a)
    cloud.list_fail = None
    b = _adapter(cloud)
    b.restore_suspects("nb", store["nb"])
    assert _up(b) == "lost1" and cloud.added == [NAME]  # claimed, NOT uploaded again
    assert cloud.deleted == []


def test_claim_prefers_the_source_that_appeared_after_the_attempt_and_skips_taken_ones():
    old_user = _src("mine", NAME, "READY")  # same name, owned by another item of the job (`taken`)
    cloud = Cloud([old_user], script=[ce.ConnectionError(RAW, 56)], list_fail=lambda n: n in (2, 3, 4, 5, 6, 7),
                  land_status="READY")
    a = _adapter(cloud)
    with pytest.raises(Bili2nbError):
        _up(a, taken=("mine",))
    cloud.list_fail = None
    assert _up(a, taken=("mine",)) == "lost1"  # ours, not the user's
    assert cloud.deleted == [] and cloud.added == [NAME]


def test_taken_sources_are_never_claimed_or_deleted():
    t = _src("t1", NAME, "PREPARING")  # another item of the job already owns it
    cloud = Cloud([t], script=[ce.ConnectionError(RAW, 56)])
    a = _adapter(cloud)
    with pytest.raises(Bili2nbError):
        _up(a, taken=("t1",))
    assert "t1" not in cloud.deleted


def test_several_usable_copies_are_not_deleted_but_logged():
    cloud = Cloud([_src("a", NAME, "READY"), _src("b", NAME, "READY")])
    a = _adapter(cloud)
    a.restore_suspects("nb", [{"names": [NAME], "baseline": []}])
    assert _up(a) in ("a", "b") and cloud.deleted == [] and cloud.added == []
    assert any("more than one" in n for n in a.notes)


# ---------------------------------------------------------------- gap 4: never blind-upload
def test_unreadable_cloud_blocks_every_new_registration_across_all_outer_retries(monkeypatch):
    monkeypatch.setattr(ad, "READ_DELAY_SCALE", 0.0)
    cloud = Cloud(script=[ce.ConnectionError(RAW, 56)], list_fail=lambda n: n >= 2)
    a = _adapter(cloud)
    with pytest.raises(Bili2nbError) as ei:
        with_backoff(lambda: _up(a), "upload", log=lambda m: None, sleep=lambda s: None,
                     base=0, jitter=lambda: 0)
    assert ei.value.code == "NETWORK_ERROR"
    assert cloud.added == [NAME]  # the single, first registration - 7 retries, zero blind re-uploads
    assert len(cloud.same_name()) == 1
    assert any("cloud may already hold" in n or "云端" in n for n in a.notes)


def test_reconcile_survives_a_transient_list_failure_inside_its_window(monkeypatch):
    monkeypatch.setattr(ad, "READ_DELAY_SCALE", 0.0)
    monkeypatch.setattr(ad.asyncio, "sleep", _fast_sleep)
    cloud = Cloud(script=[ce.ConnectionError(RAW, 56)], land_status="READY",
                  list_fail=lambda n: 2 <= n <= 5)  # reads after the drop fail for a while
    a = _adapter(cloud)
    assert _up(a, reconcile_sec=30) == "lost1"
    assert cloud.added == [NAME]


async def _fast_sleep(s):
    return None


def test_a_clean_run_reads_the_source_list_once_and_adds_no_record_reads():
    cloud = Cloud()
    a = _adapter(cloud, twin_off=False)
    for i in range(6):
        _up(a, name=f"f{i}.m4a")
    assert cloud.calls == 2  # one snapshot + the single twin check, as before; nothing new


# ---------------------------------------------------------------- end to end
@pytest.mark.parametrize("seed", range(8))
def test_many_disconnects_never_leave_more_than_one_same_name_source(seed, monkeypatch):
    monkeypatch.setattr(ad, "READ_DELAY_SCALE", 0.0)
    monkeypatch.setattr(ad.asyncio, "sleep", _fast_sleep)
    rng = random.Random(seed)
    excs = [lambda: ce.ConnectionError(RAW, 56), lambda: ce.HTTPError("h2"), lambda: ce.Timeout("t"),
            lambda: nl.NetworkError("n"), lambda: nl.ServerError("s"), lambda: OSError("o"),
            lambda: ce.IncompleteRead("r")]
    cloud = Cloud(land_status="PREPARING")
    cloud.script = [rng.choice(excs)() if rng.random() < 0.7 else None for _ in range(40)]
    cloud.list_fail = lambda n: rng.random() < 0.5
    store: dict = {}

    def fresh_adapter():
        a = _adapter(cloud)
        a.suspect_hook = lambda nb, recs: store.__setitem__(nb, recs)
        a.restore_suspects("nb", store.get("nb", []))
        return a

    sid, a = None, fresh_adapter()
    for attempt in range(60):
        if attempt % 7 == 3:
            a = fresh_adapter()  # a new process picks the persisted record up
        try:
            sid = _up(a)
            break
        except Bili2nbError as e:
            assert e.code == "NETWORK_ERROR"
        assert len(cloud.same_name()) <= 1, (seed, attempt)
    if sid is not None:
        assert [s.id for s in cloud.same_name()] == [sid]
    assert len(cloud.same_name()) <= 1


# ---------------------------------------------------------------- importer: single-part and retry share it
def test_importer_persists_records_and_a_retry_hands_them_back_before_uploading(tmp_path, monkeypatch):
    from tests.unit.test_import_jobs import Env, FakeNotebookLM

    monkeypatch.setenv("BILI2NB_HOME", str(tmp_path / "home"))

    class Guarded(FakeNotebookLM):
        suspect_hook = None
        restored = None

        def restore_suspects(self, nb, recs):
            self.restored = (nb, list(recs))

        def upload_file(self, nb, path, title=None, *, owned=()):
            if self.suspect_hook:
                rec = [{"names": [Path(path).name], "baseline": ["b1"]}]
                self.suspect_hook(nb, rec)  # registration in flight
                if self.upload_failures.get(Path(path).name):
                    raise self.upload_failures[Path(path).name].pop(0)  # response lost: record stays
                sid = super().upload_file(nb, path, title, owned=owned)
                self.suspect_hook(nb, [])  # answered: record cleared
                return sid
            return super().upload_file(nb, path, title, owned=owned)

    env = Env(tmp_path)
    env.nlm = Guarded()
    env.nlm.upload_failures = {"audio.m4a": [Bili2nbError("NETWORK_ERROR", "x") for _ in range(8)]}
    with pytest.raises(Bili2nbError):
        env.run()
    job = env.store.list()[0]
    assert job.suspects == [{"names": ["audio.m4a"], "baseline": ["b1"]}]  # survives the process
    env.nlm = Guarded()  # new process
    env.nlm.account_key = "default"
    env.nlm.notebooks = {job.notebook_id: {}}
    env.importer().retry(job.job_id)
    assert env.nlm.restored == (job.notebook_id, job.suspects)  # handed back BEFORE the first upload
    assert env.store.get(job.job_id).suspects == [] and env.store.get(job.job_id).status == "completed"
