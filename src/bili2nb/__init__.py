from importlib import metadata as _metadata

try:  # one source of truth: pyproject.toml, via the installed package metadata
    __version__ = _metadata.version("bili2nb")
except _metadata.PackageNotFoundError:  # running from a bare source tree
    __version__ = "unknown"
