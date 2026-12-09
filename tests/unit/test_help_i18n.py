"""`--help` is fully in the chosen language (every command summary and option help written by this project)
and never truncated with an ellipsis, also in a narrow terminal (80 and 70 columns; narrower than that Typer
itself cuts its option-NAME column, e.g. `--no-upload-folder`, which is not help text). Texts are resolved at import time, so each
language is checked in a fresh process that walks every command."""

from __future__ import annotations

import json
import os
import subprocess
import sys

import pytest

from bili2nb.i18n import has_cjk

# Texts that Typer / Click generate themselves (not written by this project; they stay English).
FRAMEWORK_PARAMS = {"help", "install_completion", "show_completion"}

WALK = r"""
import json, sys
import typer
from typer.main import get_command
from typer.testing import CliRunner
from bili2nb import cli

root = get_command(cli.app)
out = []

def walk(cmd, path):
    info = {"path": path, "short_help": cmd.short_help, "help": cmd.help, "hidden": cmd.hidden, "params": []}
    for p in cmd.params:
        info["params"].append({"name": p.name, "opts": list(getattr(p, "opts", [])),
                               "help": getattr(p, "help", None)})
    out.append(info)
    for name, sub in getattr(cmd, "commands", {}).items():
        walk(sub, path + [name])

walk(root, [])
runner = CliRunner()
for info in out:
    info["rendered"] = {}
    for cols in ("80", "70"):
        r = runner.invoke(cli.app, [*info["path"], "--help"], env={"COLUMNS": cols, "NO_COLOR": "1"})
        info["rendered"][cols] = [r.exit_code, r.output]
# ASCII-only on purpose: `-I` ignores PYTHONUTF8, so on Windows stdout would be cp1252 and could not carry
# Chinese or the box-drawing characters of the rendered help. json.loads restores them exactly.
sys.stdout.write(json.dumps(out))
"""


@pytest.fixture(scope="module", params=["zh", "en"])
def walked(request, tmp_path_factory):
    lang = request.param
    env = {**os.environ, "BILI2NB_LANG": lang, "BILI2NB_HOME": str(tmp_path_factory.mktemp("home")),
           "NO_COLOR": "1", "PYTHONUTF8": "1"}
    p = subprocess.run([sys.executable, "-I", "-c", WALK], capture_output=True, text=True, encoding="utf-8",
                       env=env, timeout=120, check=False)
    assert p.returncode == 0, p.stderr
    return lang, json.loads(p.stdout)


def _name(info):
    return " ".join(info["path"]) or "root"


def _in_language(lang, text, where):
    assert text and text.strip(), f"empty help text: {where}"
    if lang == "zh":
        assert has_cjk(text), f"zh mode but no Chinese: {where}: {text[:60]!r}"
    else:
        assert not has_cjk(text), f"en mode but has Chinese: {where}: {text[:60]!r}"


def test_the_walk_sees_every_command(walked):
    _, cmds = walked
    names = {_name(c) for c in cmds}
    assert {"root", "setup", "doctor", "convert", "prepare", "import", "status", "retry", "jobs", "clean",
            "auth", "auth login", "auth check"} <= names


def test_every_command_has_an_explicit_untruncated_summary_in_the_language(walked):
    lang, cmds = walked
    for c in cmds:
        if not c["path"]:
            continue  # the root's text is the app help, not a list entry
        where = f"summary of `{_name(c)}`"
        short = c["short_help"]
        assert short, f"{where} must be given explicitly (Click would cut the full help to ~45 characters)"
        assert not short.rstrip().endswith(("…", "...")), f"{where} is truncated: {short!r}"
        _in_language(lang, short, where)
        _in_language(lang, c["help"], f"help of `{_name(c)}`")


def test_every_option_and_argument_help_written_here_is_in_the_language(walked):
    lang, cmds = walked
    checked = 0
    for c in cmds:
        for p in c["params"]:
            if p["name"] in FRAMEWORK_PARAMS:
                continue
            where = f"`{_name(c)}` {p['opts'] or p['name']}"
            assert not (p["help"] or "").rstrip().endswith(("…", "...")), f"truncated: {where}"
            _in_language(lang, p["help"], where)
            checked += 1
    assert checked > 30


@pytest.mark.parametrize("cols", ["80", "70"])
def test_rendered_help_is_never_cut_with_an_ellipsis(walked, cols):
    lang, cmds = walked
    for c in cmds:
        code, text = c["rendered"][cols]
        assert code == 0, f"--help of `{_name(c)}` failed at {cols} columns"
        assert "…" not in text, f"ellipsis in `{_name(c)} --help` ({lang}, {cols} columns):\n{text}"
