"""Tiny built-in i18n: Simplified Chinese ("zh") and English ("en"). No dependencies.

Call sites write the two texts side by side: ``t("中文原文", "English text")``. A paired call keeps
both versions next to the code that uses them (so they are edited together and cannot drift apart
the way a separate key catalog does), and needs no lookup table. f-strings work as-is, because
both arguments are plain values.

Language choice (``get_lang``):
  1. ``BILI2NB_LANG`` if set: ``en`` / ``zh`` (case-insensitive; ``zh_CN``, ``zh-Hans``, ``en_US`` ... also fine).
  2. Otherwise the system language: a Chinese locale -> ``zh``; anything else or undetectable -> ``en``.
     * Windows: the user's UI language (GetUserDefaultUILanguage), then ``locale.getlocale()``.
     * POSIX: ``LC_ALL`` > ``LC_MESSAGES`` > ``LANG`` (first one that is set and not empty).
     * macOS: terminals often leave ``LANG`` unset or ``C``; then ``defaults read -g AppleLanguages``
       (a fixed, 2-second-bounded command; any failure just means ``en``).
"""

from __future__ import annotations

import os
import re
import subprocess
import sys
from functools import lru_cache

ZH = "zh"
EN = "en"

_CJK = re.compile("[一-鿿]")


def has_cjk(text: str) -> bool:
    return bool(_CJK.search(text))


def normalize_lang(value: str | None) -> str | None:
    """'zh_CN.UTF-8' / 'zh-Hans' / 'Chinese (Simplified)_China' -> 'zh'; 'en_US' -> 'en'; else None."""
    if not value:
        return None
    v = value.strip().lower()
    if v.startswith(("zh", "chinese")):
        return ZH
    if v.startswith(("en", "english")):
        return EN
    return None


def _posix_locale_value() -> str | None:
    for var in ("LC_ALL", "LC_MESSAGES", "LANG"):
        v = os.environ.get(var, "").strip()
        if v:
            return v
    return None


@lru_cache(maxsize=1)
def _macos_apple_language() -> str | None:
    """First entry of AppleLanguages (e.g. 'zh-Hans-CN'), or None. Runs at most once per process."""
    try:
        r = subprocess.run(["defaults", "read", "-g", "AppleLanguages"], capture_output=True,
                           text=True, encoding="utf-8", timeout=2, check=False)
    except (OSError, subprocess.SubprocessError):
        return None
    for line in r.stdout.splitlines():
        v = line.strip().strip('(),"')
        if v:
            return v
    return None


@lru_cache(maxsize=1)
def _windows_ui_language() -> str | None:
    try:
        import ctypes

        langid = ctypes.windll.kernel32.GetUserDefaultUILanguage()  # type: ignore[attr-defined]
        return ZH if (langid & 0x3FF) == 0x04 else EN  # primary language id 0x04 = Chinese
    except Exception:  # noqa: BLE001, S110 - detection must never break the CLI
        pass
    try:
        import locale

        return normalize_lang(locale.getlocale()[0])
    except Exception:  # noqa: BLE001
        return None


def _detect_system() -> str:
    if sys.platform == "win32":
        return _windows_ui_language() or EN
    raw = _posix_locale_value()
    if raw and raw.upper() not in ("C", "POSIX"):
        return normalize_lang(raw) or EN
    if sys.platform == "darwin":
        return normalize_lang(_macos_apple_language()) or EN
    return EN


@lru_cache(maxsize=16)
def _resolve(override: str, lc_all: str, lc_messages: str, lang: str) -> str:
    # The key holds the env values that matter, so the (cheap) answer is cached per process yet
    # still follows a changed environment (tests, a parent process setting BILI2NB_LANG).
    return normalize_lang(override) or _detect_system()


def get_lang() -> str:
    """'zh' or 'en' for this process."""
    e = os.environ.get
    return _resolve(e("BILI2NB_LANG", ""), e("LC_ALL", ""), e("LC_MESSAGES", ""), e("LANG", ""))


def t(zh: str, en: str) -> str:
    """Pick the text for the current language."""
    return zh if get_lang() == ZH else en
