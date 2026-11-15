import socket

import pytest


def pytest_addoption(parser):
    parser.addoption("--live", action="store_true", help="run opt-in live tests")


def pytest_collection_modifyitems(config, items):
    if config.getoption("--live"):
        return
    skip = pytest.mark.skip(reason="live test: pass --live to run")
    for item in items:
        if "live" in item.keywords:
            item.add_marker(skip)


@pytest.fixture(autouse=True)
def no_network(request, monkeypatch):
    """Unit tests are offline by default."""
    if "live" in request.keywords:
        return

    real_connect = socket.socket.connect

    def guarded(self, address, *a, **k):
        # Windows' asyncio builds its self-pipe with a loopback connect(), so loopback must stay
        # open or EVERY asyncio.run() fails there (seen on GitHub Actions). Anything else: blocked.
        host = address[0] if isinstance(address, tuple) else None
        if host in ("127.0.0.1", "::1", "localhost"):
            return real_connect(self, address, *a, **k)
        raise RuntimeError("network access blocked in unit tests")

    monkeypatch.setattr(socket.socket, "connect", guarded)


@pytest.fixture(autouse=True)
def no_read_retry_sleep(monkeypatch):
    """Adapter read retries must not really sleep in unit tests."""
    from bili2nb.notebook import adapter

    monkeypatch.setattr(adapter, "READ_DELAY_SCALE", 0.0)


import re as _re

_ANSI = _re.compile(r"\x1b\[[0-9;]*[A-Za-z]")


def plain(text: str) -> str:
    """Strip ANSI colour codes (Typer forces colour on GitHub Actions) before asserting on help."""
    return _ANSI.sub("", text)


@pytest.fixture(autouse=True)
def _default_language_zh(monkeypatch):
    """The suite's assertions are written against the Chinese text; English runs opt in explicitly
    (monkeypatch.setenv("BILI2NB_LANG", "en") or the `lang_en` fixture)."""
    monkeypatch.setenv("BILI2NB_LANG", "zh")


@pytest.fixture
def lang_en(monkeypatch):
    monkeypatch.setenv("BILI2NB_LANG", "en")


@pytest.fixture(autouse=True)
def _isolated_tools_dir(monkeypatch, tmp_path_factory):
    """Never pick up (or depend on) the developer's real private ffmpeg directory."""
    monkeypatch.setenv("BILI2NB_TOOLS_DIR", str(tmp_path_factory.mktemp("no-private-tools") / "tools"))


@pytest.fixture(autouse=True)
def _no_retry_jitter(monkeypatch):
    """Backoff delays are asserted exactly: no random jitter in unit tests."""
    monkeypatch.setattr("bili2nb.retry.default_jitter", lambda: 0.0)
