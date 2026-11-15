"""2026-11-14 upload-failure fixes (unit-tested with fakes only; NOT verified against real NotebookLM):
guarded reconcile/cleanup, start-of-upload stub sweep, sanitized root cause, per-job log, new backoff."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace as NS

import notebooklm as nl
import pytest

from bili2nb import retry
from bili2nb.errors import Bili2nbError
from bili2nb.joblog import JobLog, describe_exc, sanitize
from bili2nb.jobs.db import COMPLETED
from bili2nb.notebook import adapter as ad
from tests.unit.test_cleanup import run_default
from tests.unit.test_multi_import import URL, Env


def _src(id, title, status):
    return NS(id=id, title=title, status=NS(name=status))


# ------------------------------------------------------------------ sanitize / describe_exc
def test_sanitize_drops_cookies_tokens_query_strings_and_caps_length():
    raw = ("Cookie: SID=abc; __Secure-1PSID=zzz  Authorization: Bearer ya29.SECRET "
           "POST https://notebooklm.google.com/upload/_/?authuser=0&upload_id=TOKEN123&x=1 failed "
           "access_token=AAA " + "x" * 600)
    out = sanitize(raw)
    for secret in ("abc", "zzz", "ya29", "TOKEN123", "AAA", "authuser", "upload_id"):
        assert secret not in out
    assert "notebooklm.google.com" in out and len(out) <= 300


def test_describe_exc_keeps_cause_chain_with_curl_error_number():
    inner = OSError("Failed to perform, curl: (56) Recv failure: Connection was reset. "
                    "See https://curl.se/libcurl/c/libcurl-errors.html first for more details.")
    try:
        try:
            raise inner
        except OSError as e:
            raise nl.NetworkError("upload failed https://x.googleusercontent.com/u?upload_id=SECRET") from e
    except nl.NetworkError as outer:
        d = describe_exc(outer)
    assert d.startswith("NetworkError:") and "curl: (56)" in d and "SECRET" not in d and "<-" in d
    assert len(d) <= 300


def test_map_sdk_error_network_detail_has_class_and_cause():
    try:
        try:
            raise OSError("curl: (35) TLS connect error")
        except OSError as e:
            raise nl.NetworkError("boom") from e
    except nl.NetworkError as exc:
        err = ad.map_sdk_error(exc, default="X")
    assert err.code == "NETWORK_ERROR" and "NetworkError" in err.detail and "curl: (35)" in err.detail
    print("SAMPLE error_detail:", err.detail)


def test_joblog_appends_timestamped_sanitized_lines_and_never_raises(tmp_path):
    jl = JobLog(tmp_path / "logs" / "j1.log", now=lambda: 0.0)
    jl.write("upload failed Cookie: SID=abc https://h.example/p?token=T")
    jl.write("second")
    lines = (tmp_path / "logs" / "j1.log").read_text(encoding="utf-8").splitlines()
    assert len(lines) == 2 and lines[0][:4].isdigit() and "abc" not in lines[0] and "token=T" not in lines[0]
    blocked = tmp_path / "file"
    blocked.write_text("x")
    JobLog(blocked / "sub" / "x.log").write("no raise")  # parent is a file: swallowed


# ------------------------------------------------------------------ retry schedule
def test_backoff_schedule_doubles_caps_at_30_and_jitter_is_injectable():
    assert retry.MAX_ATTEMPTS == 8
    assert [retry.backoff_delay(i, 2.0, lambda: 0.0) for i in range(7)] == [2, 4, 8, 16, 30, 30, 30]
    assert retry.backoff_delay(0, 2.0, lambda: 0.2) == pytest.approx(2.4)


def test_with_backoff_reports_events_with_detail():
    events, sleeps, n = [], [], {"n": 0}

    def fn():
        n["n"] += 1
        if n["n"] < 3:
            raise Bili2nbError("NETWORK_ERROR", "m", detail="NetworkError <- curl: (56)")
        return "ok"

    assert retry.with_backoff(fn, "upload X", log=lambda m: None, sleep=sleeps.append, base=2.0,
                              jitter=lambda: 0.0, on_event=events.append) == "ok"
    assert sleeps == [2.0, 4.0]
    assert any("attempt 1/8 failed: NETWORK_ERROR - NetworkError <- curl: (56)" in e for e in events)
    assert any("retry 2/7 in 4.0s" in e for e in events)


# ------------------------------------------------------------------ adapter: guarded reconcile
class Sources:
    """list() can be told to fail on chosen call numbers; add_file drops after registering a stub."""

    def __init__(self, fail_list_on=(), drop_exc=None, delete_fails=False):
        self.items, self.deleted, self.calls = [], [], 0
        self.fail_list_on, self.delete_fails = set(fail_list_on), delete_fails
        self.drop_exc = drop_exc or nl.NetworkError("Server disconnected")

    async def list(self, nb):
        self.calls += 1
        if self.calls in self.fail_list_on or "all" in self.fail_list_on:
            raise nl.NetworkError("list dropped")
        return list(self.items)

    async def delete(self, nb, sid):
        if self.delete_fails:
            raise nl.NetworkError("delete dropped")
        self.deleted.append(sid)
        self.items = [x for x in self.items if x.id != sid]

    async def add_file(self, nb, path, title=None, wait=False):
        self.items.append(_src("stub1", path.name, "PREPARING"))
        raise self.drop_exc


def _upload(fake, adapter=None):
    a = adapter or ad.NotebookAdapter()

    class C:
        sources = fake

        async def __aenter__(self):
            return self

        async def __aexit__(self, *x):
            return False

    a._client = lambda **kw: C()
    return a, (lambda: a.upload_file("nb", Path("/x/P34_audio.m4a"), reconcile_sec=0.0))


def test_reconcile_failure_still_deletes_our_stuck_stub_and_original_error_propagates():
    fake = Sources(fail_list_on={2, 3, 4})  # call 1 = before; 2-4 = every attempt inside _reconcile
    a, go = _upload(fake)
    notes = []
    a.log_hook = notes.append
    with pytest.raises(Bili2nbError) as ei:
        go()
    assert ei.value.code == "NETWORK_ERROR" and "orphan_deleted=stub1" in ei.value.detail
    assert fake.deleted == ["stub1"] and a.drain_orphans() == []
    assert any("reconcile failed" in n for n in notes)


def test_listing_fails_everywhere_sdk_source_id_goes_to_pending_orphans_and_stays_retryable():
    exc = nl.NetworkError("Server disconnected")
    exc.source_id = "stub1"
    fake = Sources(fail_list_on=set(range(2, 40)), drop_exc=exc)
    a, go = _upload(fake)
    with pytest.raises(Bili2nbError) as ei:
        go()
    assert ei.value.code == "NETWORK_ERROR" and "orphan_pending=stub1" in ei.value.detail
    assert fake.deleted == []
    assert a.drain_orphans() == ["stub1"]  # the importer persists these in the job record


def test_delete_failure_after_reconcile_failure_is_remembered_as_orphan():
    fake = Sources(fail_list_on={2, 3, 4}, delete_fails=True)
    a, go = _upload(fake)
    with pytest.raises(Bili2nbError) as ei:
        go()
    assert ei.value.code == "UPLOAD_FAILED" and ei.value.extra["orphan_source_ids"] == ["stub1"]
    assert a.drain_orphans() == ["stub1"]


def test_network_error_detail_from_upload_carries_cause_and_no_secret():
    drop = nl.NetworkError("POST https://u.example/up?upload_id=SECRET1 reset")
    fake2 = Sources(drop_exc=drop)

    async def no_stub(nb, path, title=None, wait=False):
        raise drop

    fake2.add_file = no_stub
    _a2, go2 = _upload(fake2)
    with pytest.raises(Bili2nbError) as ei:
        go2()
    assert ei.value.code == "NETWORK_ERROR" and "NetworkError" in ei.value.detail
    assert "SECRET1" not in ei.value.detail and "upload_id" not in ei.value.detail


# ------------------------------------------------------------------ importer: start sweep + log
@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("BILI2NB_HOME", str(tmp_path / "home"))
    return Env(tmp_path)


def test_start_of_upload_sweeps_with_same_evidence_as_finalize_and_job_log_is_written(env):
    calls = []

    def sweep(nb, keep_ids, names):
        calls.append((set(keep_ids), set(names)))
        return ["stubX"] if len(calls) == 1 else []

    env.nlm.sweep_stuck_stubs = sweep
    res = run_default(env)
    assert res["status"] == COMPLETED and len(calls) == 2  # start of upload + finalize
    start_keep, start_names = calls[0]
    fin_keep, fin_names = calls[1]
    assert start_keep == set() and start_names == fin_names and fin_keep  # same names; keep = recorded ids
    assert {"P01_audio.m4a", "P01_keyframes.pdf"} <= start_names
    log = env.store.path.parent / "logs" / f"{res['job_id']}.log"
    text = log.read_text(encoding="utf-8")
    assert "sweep (start of upload): removed 1" in text and "run started" in text
    assert "COMPLETED" in text and "Step 3/4" in text or "阶段 3/4" in text


def test_sweep_failure_at_start_never_fails_the_run(env):
    def boom(nb, keep, names):
        raise RuntimeError("cloud down")

    env.nlm.sweep_stuck_stubs = boom
    assert run_default(env)["status"] == COMPLETED


def test_failed_job_stores_cause_in_error_detail_and_log(env):
    err = Bili2nbError("NETWORK_ERROR", "m", detail="NetworkError: reset <- OSError: curl: (56) Recv failure")
    env.nlm.title_failures["P01｜第1集｜音频"] = [err] * 20
    with pytest.raises(Bili2nbError) as ei:
        env.importer().run(URL, output=None)
    job = env.store.get(ei.value.extra["job_id"])
    assert job.error_detail and "curl: (56)" in job.error_detail
    text = Path(ei.value.extra["log_path"]).read_text(encoding="utf-8")
    assert "attempt 1/8 failed: NETWORK_ERROR - NetworkError: reset <- OSError: curl: (56)" in text
    assert "run FAILED: NETWORK_ERROR" in text and "retry 1/7 in" in text
