"""2026-12-09 Agent-Ready finish: per-video lock (BUSY), SIGTERM/SIGHUP == Ctrl-C, `artifacts`, `verify`, and the
machine-readable failure fields. Everything is offline (fake downloader/converter/adapter); none of it is evidence
about the real Bilibili or NotebookLM."""

from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import textwrap
import threading
import time
from typing import ClassVar

import pytest
from typer.testing import CliRunner

from bili2nb import batch, cli, locking
from bili2nb import uploadfolder as uf
from bili2nb.bilibili import downloader as dl
from bili2nb.errors import EXIT_CODES, Bili2nbError
from bili2nb.jobs.db import JobStore
from bili2nb.notebook.adapter import SourceInfo
from tests.unit.test_upload_folder import BV, URL, Fake

pytestmark = pytest.mark.real_convert_phase
runner = CliRunner()
posix_only = pytest.mark.skipif(sys.platform.startswith("win"), reason="POSIX signals")


def rewrite_manifest(up, doc: dict) -> None:
    """Replace the manifest the way the product does (temp file + `os.replace`): on Windows the manifest carries the
    hidden attribute, and opening a hidden file for writing in place fails with PermissionError."""
    target = up / uf.UPLOAD_MANIFEST
    tmp = up / (uf.UPLOAD_MANIFEST + ".tmp")
    tmp.write_text(json.dumps(doc), encoding="utf-8")
    os.replace(tmp, target)


@pytest.fixture
def fake(tmp_path, monkeypatch):
    f = Fake(tmp_path, n=3)
    monkeypatch.setattr(dl, "plan_parts", f.plan)
    monkeypatch.setattr(batch.pipeline, "convert", f.convert)
    monkeypatch.setenv("BILI2NB_HOME", str(tmp_path / "home"))
    monkeypatch.setattr("shutil.which", lambda n, *a, **k: "/usr/bin/" + n)
    return f


def convert_json(f, *args, expect=0):
    r = runner.invoke(cli.app, ["convert", URL, "--output", str(f.out), "--json", *args])
    assert r.exit_code == expect, r.output
    return json.loads(r.stdout.strip().splitlines()[-1])


# ------------------------------------------------------------------------------------------- the lock
def test_lock_is_exclusive_per_video_and_released_afterwards():
    with locking.video_lock(BV):
        with pytest.raises(Bili2nbError) as e, locking.video_lock(BV):
            pass
        assert e.value.code == "BUSY" and e.value.exit_code == 29 == EXIT_CODES["BUSY"]
        assert "pid=" in e.value.extra["lock_holder"]
        with locking.video_lock("BV1other00000"):  # another video is independent
            pass
    with locking.video_lock(BV):  # released
        pass


def test_lock_wait_gets_the_lock_when_the_holder_finishes():
    got = []

    def hold():
        with locking.video_lock(BV):
            time.sleep(0.6)

    th = threading.Thread(target=hold)
    th.start()
    time.sleep(0.2)
    t0 = time.monotonic()
    with locking.video_lock(BV, wait=5):
        got.append(time.monotonic() - t0)
    th.join()
    assert 0.2 < got[0] < 4


def test_lock_wait_times_out_with_busy():
    with locking.video_lock(BV):
        t0 = time.monotonic()
        with pytest.raises(Bili2nbError) as e, locking.video_lock(BV, wait=1.0):
            pass
        assert e.value.code == "BUSY" and time.monotonic() - t0 >= 0.9


def test_lock_is_an_os_lock_across_processes_and_dies_with_its_holder(tmp_path):
    code = textwrap.dedent(f"""
        import sys, time
        from bili2nb import locking
        with locking.video_lock({BV!r}, command="child"):
            print("held", flush=True)
            time.sleep(60)
    """)
    env = {**os.environ, "BILI2NB_LOCK_DIR": os.environ["BILI2NB_LOCK_DIR"]}
    child = subprocess.Popen([sys.executable, "-c", code], stdout=subprocess.PIPE, text=True, encoding="utf-8", env=env)
    try:
        assert child.stdout.readline().strip() == "held"
        with pytest.raises(Bili2nbError) as e, locking.video_lock(BV):
            pass
        assert e.value.code == "BUSY" and "command=child" in e.value.extra["lock_holder"]
        child.kill()  # SIGKILL: no cleanup code runs, the OS must still free the lock
        child.wait(timeout=10)
        with locking.video_lock(BV):
            pass
    finally:
        child.kill()
        child.wait(timeout=10)


def test_convert_while_another_process_holds_the_video_is_busy_json(fake):
    with locking.video_lock(BV, command="other"):
        out = convert_json(fake, expect=29)
    assert out["status"] == "failed" and out["error_code"] == "BUSY" and out["exit_code"] == 29
    assert out["retryable"] is True and out["video_id"] == BV and "other" in out["lock_holder"]
    assert fake.converted == []  # nothing ran
    assert convert_json(fake)["status"] == "ok"  # lock released: the same command works


def test_other_commands_take_the_lock_too(fake):
    for cmd in (["import", URL], ["prepare", URL], ["run", URL, "--no-upload"]):
        with locking.video_lock(BV):
            r = runner.invoke(cli.app, [*cmd, "--output", str(fake.out), "--json"])
        assert r.exit_code == 29, (cmd, r.output)
        assert json.loads(r.stdout)["error_code"] == "BUSY"


def test_retry_takes_the_job_video_lock(fake, monkeypatch):
    store = JobStore()
    job = store.create(video_key=f"{BV}_1", account_key="a", mode="auto", url=URL, options={}, video_id=BV)
    monkeypatch.setattr(cli, "_make_importer", lambda: pytest.fail("must not start while locked"))
    with locking.video_lock(BV):
        r = runner.invoke(cli.app, ["retry", job.job_id, "--json"])
    assert r.exit_code == 29 and json.loads(r.stdout)["error_code"] == "BUSY"


def test_unparseable_url_takes_no_lock_and_keeps_its_own_error(fake):
    r = runner.invoke(cli.app, ["convert", "https://example.com/x", "--output", str(fake.out), "--json"])
    assert r.exit_code == 10 and json.loads(r.stdout)["error_code"] == "INVALID_URL"


# ------------------------------------------------------------------------------- failure JSON fields
@pytest.mark.parametrize("code,retry", [("INVALID_URL", False), ("AUTH_REQUIRED", False), ("NETWORK_ERROR", True),
                                        ("RATE_LIMITED", True), ("UPLOAD_FAILED", True), ("DISK_FULL", False),
                                        ("UPLOAD_PLAN_INFEASIBLE", False), ("INTERRUPTED", True)])
def test_failure_json_has_exit_code_and_retryable(code, retry):
    assert (code in cli.RETRYABLE_BY_AGENT) is retry
    r = runner.invoke(cli.app, ["status", "no-such-job", "--json"])
    assert r.exit_code == 30
    out = json.loads(r.stdout)
    assert out["error_code"] == "JOB_NOT_FOUND" and out["exit_code"] == 30 and out["retryable"] is False


# ------------------------------------------------------------------------------------------ signals
@posix_only
@pytest.mark.parametrize("sig", [signal.SIGTERM, getattr(signal, "SIGHUP", signal.SIGTERM)])  # no SIGHUP on Windows; the test is posix_only anyway
def test_termination_signals_become_keyboard_interrupt_and_are_restored(sig):
    before = signal.getsignal(sig)
    restore = cli._install_termination_handlers()
    try:
        with pytest.raises(KeyboardInterrupt):
            os.kill(os.getpid(), sig)
            time.sleep(1)
    finally:
        restore()
    assert signal.getsignal(sig) == before


@posix_only
def test_sigterm_during_convert_is_the_normal_interrupted_path(fake, monkeypatch):
    def killed(*a, **k):
        os.kill(os.getpid(), signal.SIGTERM)
        time.sleep(1)

    monkeypatch.setattr(batch.pipeline, "convert", killed)
    r = runner.invoke(cli.app, ["convert", URL, "--output", str(fake.out), "--json"])
    assert r.exit_code == 130
    out = json.loads(r.stdout)
    assert out["error_code"] == "INTERRUPTED" and out["exit_code"] == 130 and out["retryable"] is True
    assert signal.getsignal(signal.SIGTERM) in (signal.SIG_DFL, signal.default_int_handler, None) or callable(
        signal.getsignal(signal.SIGTERM))


# --------------------------------------------------------------------------------------- artifacts
def test_av_and_bv_forms_of_one_video_share_one_lock(fake):
    # Regression: the lock used to be keyed by whatever text the caller wrote, so av170001 and its BV twin did not collide.
    from bili2nb.bilibili.parser import av_to_bv, canonical_video_id

    assert av_to_bv(170001) == "BV17x411w7KC" and canonical_video_id("av170001") == "BV17x411w7KC"
    assert canonical_video_id("BV17x411w7KC") == "BV17x411w7KC"
    for held, wanted in (("https://www.bilibili.com/video/av170001", "BV17x411w7KC"),
                         ("BV17x411w7KC", "https://www.bilibili.com/video/av170001/?p=2"), ("av170001", "BV17x411w7KC")):
        with locking.lock_for_url(held):
            with pytest.raises(Bili2nbError) as e, locking.lock_for_url(wanted):
                pass
            assert e.value.code == "BUSY"


def test_a_command_given_the_av_form_is_busy_while_the_bv_form_is_locked(fake):
    with locking.video_lock("BV17x411w7KC"):
        r = runner.invoke(cli.app, ["convert", "av170001", "--output", str(fake.out), "--json"])
    assert r.exit_code == 29 and json.loads(r.stdout)["error_code"] == "BUSY"


def test_artifacts_lists_converted_files_offline(fake):
    done = convert_json(fake)
    r = runner.invoke(cli.app, ["artifacts", BV, "--output", str(fake.out), "--json"])
    assert r.exit_code == 0, r.output
    a = json.loads(r.stdout)
    assert a["status"] == "ok" and a["video_id"] == BV and a["part_numbers"] == [1, 2, 3]
    assert a["upload_dir"] == done["upload_dir"] and a["upload_dir_url"].startswith("file://")
    for p in a["parts"]:
        assert os.path.isabs(p["audio_path"]) and os.path.isfile(p["audio_path"]) and p["audio_bytes"] > 0
        assert os.path.isfile(p["pdf_path"]) and p["pdf_bytes"] > 0 and p["visual"] == "ok"
    assert [f["name"] for f in a["upload_files"]] == sorted(f["name"] for f in done["upload_files"])
    assert all(os.path.isfile(f["path"]) for f in a["upload_files"])
    assert a["merged_dir"] is None and a["merged_files"] == []
    assert a["total_bytes"] == sum(p["audio_bytes"] + p["pdf_bytes"] for p in a["parts"])


def test_artifacts_works_while_the_video_is_locked_and_changes_nothing(fake):
    convert_json(fake)
    before = sorted(str(p) for p in fake.out.rglob("*"))
    with locking.video_lock(BV):
        r = runner.invoke(cli.app, ["artifacts", URL, "--output", str(fake.out), "--json"])
    assert r.exit_code == 0 and sorted(str(p) for p in fake.out.rglob("*")) == before


def test_artifacts_ignores_incomplete_parts_and_reports_visual_skipped(fake):
    convert_json(fake, "--audio-only")
    d2 = fake.out / BV / "P02_第2集"
    m = json.loads((d2 / "manifest.json").read_text(encoding="utf-8"))
    m["complete"] = False
    (d2 / "manifest.json").write_text(json.dumps(m), encoding="utf-8")
    a = json.loads(runner.invoke(cli.app, ["artifacts", BV, "--output", str(fake.out), "--json"]).stdout)
    assert a["part_numbers"] == [1, 3] and all(p["pdf_path"] is None and p["visual"] == "skipped" for p in a["parts"])


def test_artifacts_lists_merged_files(fake):
    convert_json(fake)
    up = fake.up
    (up / "merged").mkdir()
    (up / "merged" / "P001-P003 系列.m4a").write_bytes(b"M" * 100)
    doc = json.loads((up / uf.UPLOAD_MANIFEST).read_text(encoding="utf-8"))
    doc["merged"] = {"dir": "merged", "files": ["P001-P003 系列.m4a"],
                     "entries": [{"name": "P001-P003 系列.m4a", "kind": "audio", "parts": [1, 2, 3]}]}
    rewrite_manifest(up, doc)
    a = json.loads(runner.invoke(cli.app, ["artifacts", BV, "--output", str(fake.out), "--json"]).stdout)
    assert a["merged_dir"] == str(up / "merged") and a["merged_files"][0]["bytes"] == 100
    assert a["merged_files"][0]["parts"] == [1, 2, 3]


def test_artifacts_without_a_conversion_is_no_artifacts_exit_31(fake):
    r = runner.invoke(cli.app, ["artifacts", BV, "--output", str(fake.out), "--json"])
    out = json.loads(r.stdout)
    assert r.exit_code == 31 == EXIT_CODES["NO_ARTIFACTS"]
    assert out["error_code"] == "NO_ARTIFACTS" and out["retryable"] is False and out["video_id"] == BV
    r = runner.invoke(cli.app, ["artifacts", "https://example.com/video/x", "--json"])
    assert r.exit_code == 10


def test_artifacts_plain_text_output(fake):
    convert_json(fake)
    r = runner.invoke(cli.app, ["artifacts", BV, "--output", str(fake.out)])
    assert r.exit_code == 0 and str(fake.up) in r.stdout and "P1" in r.stdout


def test_artifacts_part_selection_limits_parts_upload_files_and_merged_files(fake):
    # Regression: `artifacts` used to list every part ever converted, whatever the caller selected.
    convert_json(fake)
    r = runner.invoke(cli.app, ["artifacts", BV, "--output", str(fake.out), "--part", "1,3", "--json"])
    assert r.exit_code == 0, r.output
    a = json.loads(r.stdout)
    assert a["part_numbers"] == [1, 3] and a["selection"] == [1, 3] and a["missing_parts"] == []
    assert a["upload_files"] and all(set(f["parts"]) <= {1, 3} for f in a["upload_files"])
    assert len(a["upload_files"]) == 4 and a["total_bytes"] == sum(p["audio_bytes"] + p["pdf_bytes"] for p in a["parts"])
    everything = json.loads(runner.invoke(cli.app, ["artifacts", BV, "--output", str(fake.out), "--json"]).stdout)
    assert everything["selection"] is None and everything["part_numbers"] == [1, 2, 3] and len(everything["upload_files"]) == 6


def test_artifacts_part_in_the_url_selects_one_part_and_unconverted_parts_are_reported(fake):
    convert_json(fake)
    a = json.loads(runner.invoke(cli.app, ["artifacts", f"{URL}?p=2", "--output", str(fake.out), "--json"]).stdout)
    assert a["part_numbers"] == [2] and all(f["parts"] == [2] for f in a["upload_files"])
    a = json.loads(runner.invoke(cli.app, ["artifacts", BV, "--output", str(fake.out), "--part", "1,9", "--json"]).stdout)
    assert a["part_numbers"] == [1] and a["missing_parts"] == [9]
    r = runner.invoke(cli.app, ["artifacts", BV, "--output", str(fake.out), "--part", "9", "--json"])
    assert r.exit_code == 31 and json.loads(r.stdout)["error_code"] == "NO_ARTIFACTS"


def test_artifacts_merged_files_follow_the_selection(fake):
    convert_json(fake)
    up = fake.up
    (up / "merged").mkdir()
    (up / "merged" / "P001-P003 series.m4a").write_bytes(b"M" * 100)
    doc = json.loads((up / uf.UPLOAD_MANIFEST).read_text(encoding="utf-8"))
    doc["merged"] = {"dir": "merged", "files": ["P001-P003 series.m4a"],
                     "entries": [{"name": "P001-P003 series.m4a", "kind": "audio", "parts": [1, 2, 3]}]}
    rewrite_manifest(up, doc)

    def merged(*spec):
        r = runner.invoke(cli.app, ["artifacts", BV, "--output", str(fake.out), *spec, "--json"])
        return json.loads(r.stdout)

    assert [m["name"] for m in merged("--part", "1-3")["merged_files"]] == ["P001-P003 series.m4a"]
    partial = merged("--part", "1,2")  # the merged file also holds part 3, which was not selected
    assert partial["merged_files"] == [] and partial["merged_dir"] is None
    assert [m["name"] for m in merged()["merged_files"]] == ["P001-P003 series.m4a"]


# ------------------------------------------------------------------------------------------ failure extras
def test_failure_and_interrupt_extras_carry_the_manual_upload_files(fake):
    from bili2nb.importer import Importer

    convert_json(fake)
    job = JobStore().create(video_key=f"{BV}_1", account_key="a", mode="auto", url=URL, options={}, video_id=BV)
    job = JobStore().update(job.job_id, output_dir=str(fake.out / BV / "P01_第1集"))
    extra: dict = {}
    Importer._add_manual_upload_hint(extra, job)
    assert extra["upload_dir"] == str(fake.up.absolute())
    assert len(extra["upload_files"]) == 6 and all(os.path.isfile(f["path"]) for f in extra["upload_files"])
    assert {"name", "path", "bytes", "kind", "parts"} <= set(extra["upload_files"][0])


# --------------------------------------------------------------------------------------------- verify
class FakeAdapter:
    sources: ClassVar[list[SourceInfo]] = []

    def list_sources(self, nb):
        return list(self.sources)


@pytest.fixture
def job(monkeypatch, fake):
    monkeypatch.setattr("bili2nb.notebook.adapter.NotebookAdapter", FakeAdapter)
    j = JobStore().create(video_key=f"{BV}_1", account_key="a", mode="auto", url=URL, options={}, video_id=BV)
    return JobStore().update(j.job_id, notebook_id="nb123", status="completed", sources={"audio": "s1", "pdf": "s2"},
                              visual={"status": "ok"})


def verify(job_id, *a):
    r = runner.invoke(cli.app, ["verify", job_id, "--json", *a])
    return r.exit_code, json.loads(r.stdout)


def test_verify_ok_and_unrecorded_extras_are_not_a_problem(job):
    FakeAdapter.sources = [SourceInfo("s1", "a", "READY"), SourceInfo("s2", "b", "READY"),
                           SourceInfo("manual", "uploaded by hand.m4a", "READY")]
    code, out = verify(job.job_id)
    assert code == 0 and out["status"] == "ok" and out["ready_sources"] == out["expected_sources"] == 2
    assert out["unrecorded"] == [{"source_id": "manual", "title": "uploaded by hand.m4a", "cloud_status": "READY"}]
    assert out["notebook_url"].endswith("nb123")


def test_verify_missing_or_damaged_is_exit_22(job):
    FakeAdapter.sources = [SourceInfo("s1", "a", "READY"), SourceInfo("s2", "b", "ERROR")]
    code, out = verify(job.job_id)
    assert code == 22 and out["status"] == "mismatch" and out["error_code"] == "UPLOAD_FAILED" and out["error"] == ["pdf"]
    FakeAdapter.sources = [SourceInfo("s1", "a", "READY")]
    code, out = verify(job.job_id)
    assert code == 22 and out["missing"] == ["pdf"] and out["retryable"] is True


def test_verify_single_part_upload_that_stopped_after_the_audio_is_not_ok(job):
    # Regression: only the audio was registered (the PDF upload never completed). The job must NOT verify as ok.
    JobStore().update(job.job_id, sources={"audio": "s1"})
    FakeAdapter.sources = [SourceInfo("s1", "a", "READY")]
    code, out = verify(job.job_id)
    assert code == 22 and out["status"] == "mismatch" and out["error_code"] == "UPLOAD_FAILED"
    assert out["missing"] == ["pdf"] and out["expected_sources"] == 2 and out["ready_sources"] == 1


def test_verify_single_part_without_keyframe_pdf_only_expects_the_audio(job):
    JobStore().update(job.job_id, sources={"audio": "s1"}, visual={"status": "skipped"})
    FakeAdapter.sources = [SourceInfo("s1", "a", "READY")]
    code, out = verify(job.job_id)
    assert code == 0 and out["status"] == "ok" and out["expected_sources"] == 1


def test_verify_still_processing_is_exit_23(job):
    FakeAdapter.sources = [SourceInfo("s1", "a", "READY"), SourceInfo("s2", "b", "PROCESSING")]
    code, out = verify(job.job_id)
    assert code == 23 and out["error_code"] == "SOURCE_NOT_READY" and out["not_ready"] == ["pdf"]


def test_verify_multi_part_job_uses_the_plan(job):
    JobStore().update(job.job_id, parts=[{"part": 1}], sources={}, plan={"items": [
        {"key": "p1-audio", "kind": "audio", "title": "P01 audio", "source_id": "x1"},
        {"key": "p1-pdf", "kind": "pdf", "title": "P01 pdf", "source_id": None}]})
    FakeAdapter.sources = [SourceInfo("x1", "t", "READY")]
    code, out = verify(job.job_id)
    assert code == 22 and out["missing"] == ["P01 pdf"] and out["ready_sources"] == 1


def test_verify_is_read_only_and_reports_unknown_jobs_and_missing_notebooks(job):
    code, out = verify("nope")
    assert code == 30 and out["error_code"] == "JOB_NOT_FOUND"
    JobStore().update(job.job_id, notebook_id=None)
    code, out = verify(job.job_id)
    assert code == 21 and out["error_code"] == "NOTEBOOK_CREATE_FAILED"
    assert not hasattr(FakeAdapter, "upload")  # the fake offers no write API: verify could not have used one


def test_help_lists_the_new_commands():
    out = runner.invoke(cli.app, ["--help"]).stdout
    assert "artifacts" in out and "verify" in out
    assert "--wait" in runner.invoke(cli.app, ["convert", "--help"]).stdout
