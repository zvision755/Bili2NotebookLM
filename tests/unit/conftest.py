import pytest


@pytest.fixture(autouse=True)
def _no_chunked_install_by_default(monkeypatch, request):
    """Adapter unit tests drive fake clients that have no SDK upload pipeline. Tests that exercise
    the real install path opt back in with the `real_chunked` marker."""
    if "real_chunked" in request.keywords:
        monkeypatch.setenv("BILI2NB_CHUNKED_UPLOAD", "1")
    else:
        monkeypatch.setenv("BILI2NB_CHUNKED_UPLOAD", "0")


@pytest.fixture(autouse=True)
def _no_real_convert_phase(monkeypatch, request):
    """`import` / the default flow run a LOCAL convert before anything else (`cli._convert_phase`). Tests that
    drive a fake Importer must not hit Bilibili, so by default that phase is a one-part no-op. Tests that
    exercise the real phase (with fake downloader/converter) opt back in with `real_convert_phase`."""
    if "real_convert_phase" in request.keywords:
        return
    from bili2nb import cli

    monkeypatch.setattr(cli, "_convert_phase", lambda *a, **k: {
        "status": "ok", "parts": [{}], "part_count": 1, "upload_dir": None, "upload_files": []})


@pytest.fixture(autouse=True)
def _isolated_lock_dir(monkeypatch, tmp_path_factory):
    """Per-video locks never touch the developer's real work directory."""
    monkeypatch.setenv("BILI2NB_LOCK_DIR", str(tmp_path_factory.mktemp("locks")))


@pytest.fixture(autouse=True)
def _plain_wide_help(monkeypatch):
    """Typer forces a colour terminal when GITHUB_ACTIONS/FORCE_COLOR is set (decided at import time) and wraps
    help/usage boxes to the terminal width. Tests that look for substrings in `--help` or usage errors must see
    the same plain text everywhere, so neutralise both."""
    from typer import rich_utils

    monkeypatch.setattr(rich_utils, "FORCE_TERMINAL", False)
    monkeypatch.setattr(rich_utils, "COLOR_SYSTEM", None)
    monkeypatch.setattr(rich_utils, "MAX_WIDTH", 200)
