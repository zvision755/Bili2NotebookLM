"""The automatic upload is an OPTIONAL component (`bili2nb[upload]`): the default install must convert, merge, list
artifacts and clean without notebooklm-py, Playwright or a Google login, and everything that does need them must
fail early with UPLOAD_COMPONENT_MISSING (exit 32) and a copy-pasteable install command.

All of it is offline. `upload_support.available` is patched to False (or the SDK is blocked in a subprocess); none of
it is evidence about the real NotebookLM."""

from __future__ import annotations

import json
import subprocess
import sys
import textwrap
import tomllib
from pathlib import Path

import pytest
from packaging.requirements import Requirement
from typer.testing import CliRunner

from bili2nb import batch, cli, upload_support
from bili2nb.bilibili import downloader as dl
from bili2nb.errors import EXIT_CODES, RETRYABLE_BY_AGENT
from bili2nb.jobs.db import JobStore
from tests.unit.test_upload_folder import BV, URL, Fake

pytestmark = pytest.mark.real_convert_phase
runner = CliRunner()
ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture
def core(tmp_path, monkeypatch):
    """A fake converter plus an install WITHOUT the upload components."""
    f = Fake(tmp_path, n=3)
    monkeypatch.setattr(dl, "plan_parts", f.plan)
    monkeypatch.setattr(batch.pipeline, "convert", f.convert)
    monkeypatch.setenv("BILI2NB_HOME", str(tmp_path / "home"))
    monkeypatch.setattr("shutil.which", lambda n, *a, **k: "/usr/bin/" + n)
    monkeypatch.setattr(upload_support, "available", lambda: False)
    monkeypatch.setattr(upload_support, "playwright_available", lambda: False)

    def boom(*a, **k):
        raise AssertionError("the upload components must not be touched without the extra")

    monkeypatch.setattr("bili2nb.notebook.adapter.NotebookAdapter", boom)
    return f


def invoke(*args, **kw):
    return runner.invoke(cli.app, list(args), **kw)


def missing(r):
    out = json.loads(r.stdout.strip().splitlines()[-1])
    assert r.exit_code == 32 == EXIT_CODES["UPLOAD_COMPONENT_MISSING"], r.output
    assert out["error_code"] == "UPLOAD_COMPONENT_MISSING" and out["exit_code"] == 32 and out["retryable"] is False
    assert "UPLOAD_COMPONENT_MISSING" not in RETRYABLE_BY_AGENT
    assert out["install_hint"] == upload_support.INSTALL_HINT and "[upload]" in out["install_hint"]
    return out


# ------------------------------------------------------------------------------------------ packaging
def test_the_default_dependencies_have_no_upload_components_and_the_extra_pins_the_sdk():
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    default = {Requirement(r).name.lower() for r in project["dependencies"]}
    assert not default & {"notebooklm-py", "playwright", "curl-cffi", "curl_cffi"}
    extra = [Requirement(r) for r in project["optional-dependencies"]["upload"]]
    assert [r.name for r in extra] == ["notebooklm-py"] and str(extra[0].specifier) == "==0.8.6"
    assert {"browser", "impersonate"} <= extra[0].extras


def test_no_module_imports_the_sdk_at_import_time():
    """Every `import notebooklm` / `playwright` under src/ must sit inside a function (lazy), never at module level."""
    import ast

    offenders = []
    for path in sorted((ROOT / "src" / "bili2nb").rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in tree.body:  # module level only (a try/except around an import would still be a top-level statement)
            for sub in ast.walk(node) if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) else ():
                names = ([a.name for a in sub.names] if isinstance(sub, ast.Import)
                         else [sub.module or ""] if isinstance(sub, ast.ImportFrom) else [])
                if any(n.split(".")[0] in {"notebooklm", "playwright", "curl_cffi"} for n in names):
                    offenders.append(f"{path.relative_to(ROOT)}:{sub.lineno}")
    assert not offenders, "module-level SDK import: " + ", ".join(offenders)


def test_available_follows_the_importability_of_the_sdk(monkeypatch):
    monkeypatch.undo()
    real = upload_support.importlib.util.find_spec
    monkeypatch.setattr(upload_support.importlib.util, "find_spec", lambda n, *a: None if n == "notebooklm" else real(n, *a))
    assert upload_support.available() is False
    with pytest.raises(Exception) as e:
        upload_support.require()
    assert getattr(e.value, "code", None) == "UPLOAD_COMPONENT_MISSING" and e.value.exit_code == 32


# ----------------------------------------------------------------------------- the core flow still works
def test_convert_artifacts_and_clean_need_no_upload_components(core):
    r = invoke("convert", URL, "--output", str(core.out), "--json")
    assert r.exit_code == 0, r.output
    a = json.loads(invoke("artifacts", BV, "--output", str(core.out), "--json").stdout)
    assert a["part_numbers"] == [1, 2, 3]
    assert invoke("clean", "--json").exit_code == 0 and invoke("jobs", "--json").exit_code == 0


def test_run_without_upload_and_the_default_flow_only_convert(core):
    for args in (["run", URL, "--no-upload"], ["run", URL]):
        r = invoke(*args, "--output", str(core.out), "--json")
        assert r.exit_code == 0, (args, r.output)
        assert json.loads(r.stdout.strip().splitlines()[-1])["uploaded"] is False


def test_doctor_passes_without_the_components_and_does_not_ask_for_a_login(core, tmp_path):
    r = invoke("doctor", "--json")
    rep = json.loads(r.stdout)
    names = {c["name"]: c for c in rep["checks"]}
    assert r.exit_code == 0 and rep["status"] in ("ok", "warn")
    assert names["upload-components"]["status"] == "ok" and "[upload]" in names["upload-components"]["hint"]
    assert not {"notebooklm-py", "sdk-compat", "google-login", "login-browser"} & set(names)


def test_setup_json_never_prompts_and_skips_the_login(core, tmp_path):
    wd = tmp_path / "wd"
    r = invoke("setup", "--json", "--work-dir", str(wd), input="")
    out = json.loads(r.stdout)
    assert r.exit_code == 0 and out["status"] == "ok" and out["login"] == "skipped" and Path(out["work_dir"]) == wd
    r = invoke("setup", "--json", input="")  # no --work-dir and stdin closed: must not ask, must not abort
    assert r.exit_code == 0, r.output
    assert json.loads(r.stdout)["login"] == "skipped" and "Aborted" not in r.output


def test_interactive_setup_skips_the_login_question_when_there_is_nothing_to_log_in_to(core, tmp_path, monkeypatch):
    monkeypatch.setattr("typer.confirm", lambda *a, **k: pytest.fail("must not ask about the Google login"))
    r = invoke("setup", "--work-dir", str(tmp_path / "wd2"))
    assert r.exit_code == 0 and "[upload]" in r.output


# ------------------------------------------------------------------- everything that uploads says exit 32
def test_auth_check_and_auth_login_are_upload_component_missing(core):
    missing(invoke("auth", "check", "--json"))
    r = invoke("auth", "login")  # human-only command: no --json, but the same exit code and the install command
    assert r.exit_code == 32 and "[upload]" in r.output and "UPLOAD_COMPONENT_MISSING" in r.output


def test_verify_and_retry_are_upload_component_missing(core):
    job = JobStore().create(video_key=f"{BV}_1", account_key="a", mode="auto", url=URL, options={}, video_id=BV)
    JobStore().update(job.job_id, notebook_id="nb1", status="completed", sources={"audio": "s1"})
    missing(invoke("verify", job.job_id, "--json"))
    assert json.loads(invoke("verify", "nosuch", "--json").stdout)["error_code"] == "JOB_NOT_FOUND"  # still the honest error
    missing(invoke("retry", job.job_id, "--json"))


@pytest.mark.parametrize("args", [["import", URL], ["run", URL, "--upload"]])
def test_import_and_run_upload_convert_first_then_name_the_files_to_upload_by_hand(core, args):
    r = invoke(*args, "--output", str(core.out), "--json")
    out = missing(r)
    assert out["upload_dir"] == str(core.up.absolute()) and len(out["upload_files"]) == 6  # converted, nothing lost
    assert all(Path(f["path"]).is_file() for f in out["upload_files"])
    assert not JobStore().list(10) or all(j.notebook_id is None for j in JobStore().list(10))  # no notebook was created


# ----------------------------------------------- the real thing: a process in which the SDK cannot be imported
def test_the_cli_works_in_a_process_where_notebooklm_and_playwright_cannot_be_imported(tmp_path):
    """`sys.modules[name] = None` makes any real import fail with ImportError, so this is what a core-only install
    sees. Every command below must work (or fail with the dedicated code) without ever importing them."""
    code = textwrap.dedent("""
        import json, sys
        for name in ("notebooklm", "playwright", "curl_cffi"):
            sys.modules[name] = None
        from typer.testing import CliRunner
        from bili2nb import cli
        r = CliRunner()
        def run(*a):
            x = r.invoke(cli.app, list(a))
            if x.exception is not None and not isinstance(x.exception, SystemExit):
                raise x.exception
            return x
        assert run("--help").exit_code == 0
        for sub in ("convert", "run", "import", "artifacts", "verify", "auth", "doctor", "setup", "clean", "jobs", "merge"):
            assert run(sub, "--help").exit_code == 0, sub
        d = json.loads(run("doctor", "--json").stdout)
        assert d["status"] in ("ok", "warn"), d
        assert any(c["name"] == "upload-components" and c["status"] == "ok" for c in d["checks"])
        assert run("auth", "check", "--json").exit_code == 32
        assert run("clean", "--json").exit_code == 0 and run("jobs", "--json").exit_code == 0
        s = run("setup", "--json", "--work-dir", sys.argv[1])
        assert s.exit_code == 0 and json.loads(s.stdout)["login"] == "skipped", s.output
        assert run("artifacts", "BV1xx411c7mQ", "--output", sys.argv[1], "--json").exit_code == 31
        print("CORE-ONLY-OK")
    """)
    env = {**__import__("os").environ, "BILI2NB_HOME": str(tmp_path / "home"), "BILI2NB_LANG": "en", "NO_COLOR": "1"}
    p = subprocess.run([sys.executable, "-I", "-c", code, str(tmp_path / "wd")], capture_output=True, text=True,
                       encoding="utf-8", errors="replace", env=env, timeout=240, check=False)
    assert p.returncode == 0 and "CORE-ONLY-OK" in p.stdout, p.stdout + p.stderr
