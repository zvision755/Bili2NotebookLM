import sys

import pytest

from bili2nb import i18n


def _lang():
    i18n._resolve.cache_clear()  # detection helpers are monkeypatched: drop the per-process cache
    return i18n.get_lang()


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    for v in ("BILI2NB_LANG", "LC_ALL", "LC_MESSAGES", "LANG"):
        monkeypatch.delenv(v, raising=False)
    monkeypatch.setattr(sys, "platform", "linux")


def test_override_wins(monkeypatch):
    monkeypatch.setenv("LANG", "zh_CN.UTF-8")
    monkeypatch.setenv("BILI2NB_LANG", "EN")
    assert _lang() == "en"
    monkeypatch.setenv("BILI2NB_LANG", "zh_CN")
    assert _lang() == "zh"
    monkeypatch.setenv("BILI2NB_LANG", "en_US")
    assert _lang() == "en"


def test_invalid_override_falls_back_to_system(monkeypatch):
    monkeypatch.setenv("BILI2NB_LANG", "klingon")
    monkeypatch.setenv("LANG", "zh_CN.UTF-8")
    assert _lang() == "zh"


def test_posix_precedence(monkeypatch):
    monkeypatch.setenv("LANG", "zh_CN.UTF-8")
    monkeypatch.setenv("LC_MESSAGES", "en_US.UTF-8")
    assert _lang() == "en"
    monkeypatch.setenv("LC_ALL", "zh_TW.UTF-8")
    assert _lang() == "zh"


def test_unset_or_c_defaults_to_english(monkeypatch):
    assert _lang() == "en"
    monkeypatch.setenv("LANG", "C")
    assert _lang() == "en"
    monkeypatch.setenv("LANG", "fr_FR.UTF-8")
    assert _lang() == "en"


def test_macos_falls_back_to_apple_languages(monkeypatch):
    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setattr(i18n, "_macos_apple_language", lambda: "zh-Hans-CN")
    assert _lang() == "zh"
    monkeypatch.setattr(i18n, "_macos_apple_language", lambda: "en-US")
    monkeypatch.setenv("LANG", "C")  # new cache key
    assert _lang() == "en"
    monkeypatch.setattr(i18n, "_macos_apple_language", lambda: None)
    monkeypatch.setenv("LANG", "POSIX")
    assert _lang() == "en"


def test_macos_env_beats_apple_languages(monkeypatch):
    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setattr(i18n, "_macos_apple_language", lambda: "zh-Hans-CN")
    monkeypatch.setenv("LANG", "en_US.UTF-8")
    assert _lang() == "en"


def test_windows_ui_language(monkeypatch):
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(i18n, "_windows_ui_language", lambda: "zh")
    assert _lang() == "zh"
    monkeypatch.setattr(i18n, "_windows_ui_language", lambda: None)
    monkeypatch.setenv("LANG", "x")  # new cache key
    assert _lang() == "en"


def test_apple_languages_failure_is_safe(monkeypatch):
    def boom(*a, **k):
        raise OSError("no defaults")

    i18n._macos_apple_language.cache_clear()
    monkeypatch.setattr(i18n.subprocess, "run", boom)
    assert i18n._macos_apple_language() is None
    i18n._macos_apple_language.cache_clear()


def test_t_follows_language(monkeypatch):
    monkeypatch.setenv("BILI2NB_LANG", "zh")
    assert i18n.t("你好", "hello") == "你好"
    monkeypatch.setenv("BILI2NB_LANG", "en")
    assert i18n.t("你好", "hello") == "hello"
