"""The automatic upload is an OPTIONAL component (`pip install "bili2nb[upload]"`).

The default install converts, merges and lists artifacts and needs neither `notebooklm-py` nor Playwright nor a
Google login. Anything that talks to NotebookLM (`import`, `run --upload`, `retry`, `verify`, `auth`, the login
step of `setup`, `doctor --online`) calls `require()` first and fails with UPLOAD_COMPONENT_MISSING (exit 32) when
the extra is not installed, naming the exact command that installs it. This module imports nothing heavy."""

from __future__ import annotations

import importlib.util

from bili2nb.errors import Bili2nbError
from bili2nb.i18n import t

INSTALL_HINT = 'uv tool install --force ".[upload]" --overrides overrides.txt'  # from the project folder


def available() -> bool:
    """True when the upload components (the SDK) can be imported here. Does not import them."""
    try:
        return importlib.util.find_spec("notebooklm") is not None
    except (ImportError, ValueError):
        return False


def playwright_available() -> bool:
    try:
        return importlib.util.find_spec("playwright") is not None
    except (ImportError, ValueError):
        return False


def require() -> None:
    if available():
        return
    raise Bili2nbError(
        "UPLOAD_COMPONENT_MISSING",
        t("自动上传是可选组件，当前没有安装（转换、合并、artifacts 不需要它）。要用自动上传，请安装上传组件："
          f"{INSTALL_HINT}。也可以直接手动把上传文件夹里的文件拖进 NotebookLM。",
          "Automatic upload is an optional component and is not installed (convert, merge and artifacts do not need "
          f"it). To use it, install the upload components: {INSTALL_HINT}. Or simply drag the files of the upload "
          "folder into NotebookLM by hand."),
        extra={"install_hint": INSTALL_HINT, "retryable": False},
    )
