"""Offline tests for install.sh / install.ps1.

install.sh is exercised for real, but inside a sandbox: PATH contains only symlinks to a few basic
tools plus shims (uname, uv, curl, sudo, package managers, bili2nb ...) that record their calls, and
HOME is a temp dir. Nothing touches the network or the real environment. PowerShell tests only run
when `pwsh` exists; shellcheck only when installed.
"""

from __future__ import annotations

import os
import re
import shutil
import stat
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
INSTALL_SH = ROOT / "install.sh"
INSTALL_PS1 = ROOT / "install.ps1"
SH = shutil.which("sh") or "/bin/sh"

posix_only = pytest.mark.skipif(sys.platform == "win32", reason="install.sh needs a POSIX shell")

BASIC_TOOLS = ["sh", "id", "grep", "sed", "cat", "dirname", "basename", "mktemp", "rm", "tr", "head",
               "sort", "sysctl", "sw_vers", "mkdir", "cp", "chmod", "date", "env", "touch"]


def _write_exe(path: Path, body: str) -> None:
    path.write_text("#!/bin/sh\n" + body, encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)


class Sandbox:
    def __init__(self, tmp: Path) -> None:
        self.root = tmp
        self.home = tmp / "home"
        self.home.mkdir()
        self.bin = tmp / "bin"
        self.bin.mkdir()
        self.log = tmp / "calls.log"
        self.log.write_text("")
        for tool in BASIC_TOOLS:
            real = shutil.which(tool)
            if real:
                (self.bin / tool).symlink_to(real)

    def shim(self, name: str, body: str) -> None:
        (self.bin / name).unlink(missing_ok=True)  # may be a symlink to a real tool
        _write_exe(self.bin / name, body)

    def uname(self, system: str, machine: str) -> None:
        self.shim("uname", f'case "$1" in -s) echo {system};; -m) echo {machine};; *) echo {system};; esac\n')

    def recorder(self, name: str, rc: int = 0) -> None:
        self.shim(name, f'echo "{name} $*" >> "{self.log}"\nexit {rc}\n')

    def fake_uv(self, *, install_rc: int = 0, installed: bool = False) -> None:
        bindir = self.home / ".local" / "bin"
        self.shim("uv", f'''
case "$1 $2" in
  "tool list") if [ -f "{self.root}/installed" ]; then echo "bili2nb v0.1.0"; fi; exit 0;;
  "tool dir") echo "{bindir}"; exit 0;;
  "tool install")
    echo "uv $*" >> "{self.log}"
    while [ $# -gt 0 ]; do if [ "$1" = --overrides ]; then cat "$2" >> "{self.log}"; fi; shift; done
    [ {install_rc} = 0 ] && touch "{self.root}/installed"
    exit {install_rc};;
  "tool update-shell") echo "uv tool update-shell" >> "{self.log}"; exit 0;;
  "tool uninstall") echo "uv $*" >> "{self.log}"; rm -f "{self.root}/installed"; exit 0;;
esac
case "$1" in --version) echo "uv 0.0.0-test";; esac
exit 0
''')
        if installed:
            (self.root / "installed").write_text("")

    def run(self, *args: str, env: dict[str, str] | None = None, path_extra: str = ""):
        e = {
            "HOME": str(self.home),
            "PATH": str(self.bin) + (os.pathsep + path_extra if path_extra else ""),
            "LANG": "C",
            "TERM": "dumb",
        }
        e.update(env or {})
        # start_new_session: no controlling terminal, so /dev/tty can never be prompted in tests.
        return subprocess.run(
            [SH, str(INSTALL_SH), *args], env=e, cwd=self.root, capture_output=True, text=True,
            stdin=subprocess.DEVNULL, timeout=60, start_new_session=True, check=False,
        )

    def calls(self) -> str:
        return self.log.read_text()


@pytest.fixture
def sbx(tmp_path):
    if sys.platform == "win32":
        pytest.skip("install.sh needs a POSIX shell")
    return Sandbox(tmp_path)


def _out(r) -> str:
    return r.stdout + r.stderr


# --------------------------------------------------------------------------- architecture detection
@pytest.mark.parametrize(
    ("system", "machine", "expect"),
    [
        ("Darwin", "arm64", "(macos arm64)"),
        ("Darwin", "x86_64", "(macos x86_64)"),
        ("Linux", "x86_64", "(linux x86_64)"),
        ("Linux", "aarch64", "(linux arm64)"),
        ("Linux", "arm64", "(linux arm64)"),
    ],
)
def test_supported_platforms_are_recognised(sbx, system, machine, expect):
    sbx.uname(system, machine)
    r = sbx.run("--dry-run", "--no-system-packages", "--source", str(ROOT))
    assert r.returncode == 0, _out(r)
    assert expect in r.stdout
    assert "Dry run: nothing was changed." in r.stdout


@pytest.mark.parametrize(
    ("system", "machine", "needle"),
    [
        ("Linux", "armv7l", "unsupported CPU architecture"),
        ("Linux", "riscv64", "unsupported CPU architecture"),
        ("Linux", "i686", "unsupported CPU architecture"),
        ("Darwin", "ppc", "unsupported CPU architecture"),
        ("FreeBSD", "amd64", "unsupported operating system"),
        ("SunOS", "x86_64", "unsupported operating system"),
        ("MINGW64_NT-10.0", "x86_64", "install.ps1"),
        ("MSYS_NT-10.0", "x86_64", "install.ps1"),
    ],
)
def test_unsupported_platforms_exit_10_with_a_friendly_message(sbx, system, machine, needle):
    sbx.uname(system, machine)
    r = sbx.run("--dry-run", "--source", str(ROOT))
    assert r.returncode == 10, _out(r)
    assert "ERROR [platform]" in r.stderr
    assert needle in r.stderr


def test_musl_linux_is_rejected(sbx):
    sbx.uname("Linux", "x86_64")
    sbx.shim("ldd", 'echo "musl libc (x86_64)" >&2\nexit 1\n')
    r = sbx.run("--dry-run", "--source", str(ROOT))
    assert r.returncode == 10
    assert "musl" in r.stderr


# --------------------------------------------------------------------------- plans per package manager
@pytest.mark.parametrize(
    ("manager", "expected"),
    [
        ("apt-get", "apt-get install -y ffmpeg"),
        ("dnf", "dnf install -y ffmpeg-free"),
        ("pacman", "pacman -S --needed --noconfirm ffmpeg"),
        ("zypper", "zypper --non-interactive install ffmpeg"),
    ],
)
def test_linux_dry_run_plans_the_right_package_command(sbx, manager, expected):
    sbx.uname("Linux", "x86_64")
    sbx.recorder(manager)
    sbx.recorder("sudo")
    r = sbx.run("--dry-run", "--source", str(ROOT))
    assert r.returncode == 0, _out(r)
    assert expected in r.stdout
    assert "uv        : will download and run the official installer https://astral.sh/uv/install.sh" in r.stdout
    assert "bili2nb doctor" in r.stdout and "bili2nb setup" in r.stdout
    assert sbx.calls() == "", "dry-run must not run any command"
    assert list(sbx.home.iterdir()) == [], "dry-run must not write anything"


def test_linux_without_a_package_manager_continues_with_manual_steps(sbx):
    sbx.uname("Linux", "aarch64")
    r = sbx.run("--dry-run", "--source", str(ROOT))
    assert r.returncode == 0, _out(r)
    assert "no supported package manager" in r.stdout


def test_linux_without_root_or_sudo_exits_11_before_changing_anything(sbx):
    sbx.uname("Linux", "x86_64")
    sbx.shim("id", "echo 1000\n")
    sbx.recorder("apt-get")
    r = sbx.run("--yes", "--source", str(ROOT))
    assert r.returncode == 11, _out(r)
    assert "ERROR [permission]" in r.stderr
    assert "--no-system-packages" in r.stderr
    assert sbx.calls() == ""


@pytest.mark.parametrize("flags", [[], ["--no-system-packages"]])
def test_non_interactive_without_yes_exits_3_and_changes_nothing(sbx, flags):
    # the WHOLE plan needs approval, not only the sudo part
    sbx.uname("Linux", "x86_64")
    sbx.recorder("apt-get")
    sbx.recorder("sudo")
    sbx.fake_uv()
    r = sbx.run(*flags, "--source", str(ROOT))
    assert r.returncode == 3, _out(r)
    assert "--yes" in r.stderr and "Nothing was changed" in r.stderr
    assert sbx.calls() == ""


def test_macos_without_homebrew_gives_instructions_and_continues(sbx):
    sbx.uname("Darwin", "arm64")
    r = sbx.run("--dry-run", "--source", str(ROOT), path_extra="")
    assert r.returncode == 0, _out(r)
    if not any(Path(p).exists() for p in ("/opt/homebrew/bin/brew", "/usr/local/bin/brew")):
        assert "Homebrew was not found" in r.stdout


# --------------------------------------------------------------------------- orchestration (shims)
def _full_run_sandbox(sbx, *, doctor_rc=0, install_rc=0):
    sbx.uname("Linux", "x86_64")
    sbx.recorder("apt-get")
    sbx.recorder("sudo")
    sbx.fake_uv(install_rc=install_rc)
    sbx.shim("bili2nb", f'echo "bili2nb $*" >> "{sbx.log}"\necho doctor-output\nexit {doctor_rc}\n')


def test_full_run_with_yes(sbx):
    _full_run_sandbox(sbx)
    r = sbx.run("--yes", "--ref", "v9.9", "--python", "3.13")
    assert r.returncode == 0, _out(r)
    calls = sbx.calls()
    assert "sudo apt-get install -y ffmpeg" in calls or "apt-get install -y ffmpeg" in calls
    install = next(line for line in calls.splitlines() if line.startswith("uv tool install"))
    assert "--force" in install and "--refresh" in install and "--python 3.13" in install
    assert "bili2nb @ https://github.com/zvision755/Bili2NotebookLM/archive/v9.9.tar.gz" in install
    assert "opencv-python; sys_platform == 'never'" in calls  # overrides content passed to uv
    assert "uv tool update-shell" in calls  # bin dir is not on PATH in the sandbox
    assert "bili2nb doctor" in calls
    assert "bili2nb setup" in r.stdout
    assert "bili2nb setup" not in calls, "the installer must never run `bili2nb setup`"
    assert "NEW terminal" in r.stdout


def test_rerun_is_an_upgrade(sbx):
    _full_run_sandbox(sbx)
    assert sbx.run("--yes", "--no-system-packages").returncode == 0
    r = sbx.run("--yes", "--no-system-packages")
    assert r.returncode == 0
    assert "existing installation found" in r.stdout
    assert sbx.calls().count("uv tool install") == 2


def test_doctor_failure_gives_exit_14(sbx):
    _full_run_sandbox(sbx, doctor_rc=1)
    r = sbx.run("--yes", "--no-system-packages")
    assert r.returncode == 14, _out(r)
    assert "doctor' reported problems" in r.stderr


def test_install_failure_gives_exit_13(sbx):
    _full_run_sandbox(sbx, install_rc=1)
    r = sbx.run("--yes", "--no-system-packages")
    assert r.returncode == 13, _out(r)
    assert "ERROR [install]" in r.stderr


def test_no_system_packages_never_calls_the_package_manager(sbx):
    _full_run_sandbox(sbx)
    r = sbx.run("--yes", "--no-system-packages")
    assert r.returncode == 0, _out(r)
    assert "apt-get" not in sbx.calls() and "sudo" not in sbx.calls()
    assert "install ffmpeg" in r.stdout  # told to do it by hand


def test_local_directory_source_is_passed_as_absolute_path(sbx):
    _full_run_sandbox(sbx)
    r = sbx.run("--yes", "--no-system-packages", "--source", ".")  # cwd is the sandbox root
    assert r.returncode == 0, _out(r)
    install = next(ln for ln in sbx.calls().splitlines() if ln.startswith("uv tool install"))
    assert "--force --refresh --python 3.12 --overrides" in install
    assert install.rstrip().endswith(os.path.realpath(sbx.root)) or install.rstrip().endswith(str(sbx.root))


def test_uv_is_downloaded_over_https_with_tls12_when_missing(sbx):
    sbx.uname("Linux", "x86_64")
    sbx.shim("apt-get", "exit 0\n")
    sbx.shim("bili2nb", "exit 0\n")
    fake_uv_dir = sbx.root / "fakeuv"
    fake_uv_dir.mkdir()
    sbx.fake_uv()
    shutil.move(str(sbx.bin / "uv"), str(fake_uv_dir / "uv"))
    # curl shim: records its arguments and writes a "uv installer" that drops the fake uv in HOME.
    sbx.shim("curl", f'''echo "curl $*" >> "{sbx.log}"
out=""; while [ $# -gt 0 ]; do [ "$1" = -o ] && out=$2; shift; done
printf 'mkdir -p "$HOME/.local/bin"\\ncp "{fake_uv_dir}/uv" "$HOME/.local/bin/uv"\\necho "NO_MODIFY=$UV_NO_MODIFY_PATH" >> "{sbx.log}"\\n' > "$out"
''')
    r = sbx.run("--no-system-packages", "--yes", "--source", str(ROOT))
    assert r.returncode == 0, _out(r)
    calls = sbx.calls()
    assert "--proto =https --tlsv1.2" in calls
    assert "https://astral.sh/uv/install.sh" in calls
    assert "NO_MODIFY=1" in calls, "the uv installer must not edit shell profiles itself"
    assert "uv tool install" in calls


def test_uv_download_failure_gives_exit_12(sbx):
    sbx.uname("Linux", "x86_64")
    sbx.recorder("curl", rc=7)
    r = sbx.run("--yes", "--no-system-packages", "--source", str(ROOT))
    assert r.returncode == 12, _out(r)
    assert "ERROR [uv]" in r.stderr


def test_failure_reports_what_was_already_changed_and_how_to_roll_back(sbx):
    _full_run_sandbox(sbx, install_rc=1)
    r = sbx.run("--yes")
    assert r.returncode == 13
    assert "already changed" in r.stderr and "system packages installed with apt-get" in r.stderr
    assert "--uninstall" in r.stderr


def test_plan_states_that_only_user_level_locations_change(sbx):
    sbx.uname("Linux", "x86_64")
    r = sbx.run("--dry-run", "--no-system-packages", "--source", str(ROOT))
    assert "Only user-level locations are modified" in r.stdout
    assert "Google login state are never touched" in r.stdout


@pytest.mark.parametrize(
    ("url", "ok"),
    [
        ("http://192.168.1.20:8000/src.tar.gz", True),
        ("http://10.0.0.5:8000/src.tar.gz", True),
        ("http://172.20.1.1:8000/src.tar.gz", True),
        ("http://macbook.local:8000/src.tar.gz", True),
        ("http://localhost:8000/src.tar.gz", True),
        ("http://8.8.8.8/src.tar.gz", False),
        ("http://example.com/src.tar.gz", False),
        ("http://172.32.0.1/src.tar.gz", False),
    ],
)
def test_insecure_source_is_off_by_default_and_limited_to_private_hosts(sbx, url, ok):
    sbx.uname("Linux", "x86_64")
    off = sbx.run("--dry-run", "--no-system-packages", "--source", url)
    assert off.returncode == 2 and "--insecure-source" in off.stderr
    on = sbx.run("--dry-run", "--no-system-packages", "--insecure-source", "--source", url)
    if ok:
        assert on.returncode == 0, _out(on)
        assert "INSECURE" in on.stdout
    else:
        assert on.returncode == 2 and "private/LAN" in on.stderr


def test_custom_uv_installer_url_must_be_https(sbx):
    sbx.uname("Linux", "x86_64")
    r = sbx.run("--dry-run", env={"BILI2NB_UV_INSTALLER_URL": "http://evil.example/install.sh"})
    assert r.returncode == 2


# --------------------------------------------------------------------------- uninstall
def test_uninstall_dry_run_and_real(sbx):
    sbx.uname("Darwin", "arm64")
    sbx.fake_uv(installed=True)
    r = sbx.run("--uninstall", "--dry-run")
    assert r.returncode == 0 and "Dry run" in r.stdout and sbx.calls() == ""
    r = sbx.run("--uninstall")
    assert r.returncode == 0, _out(r)
    assert "uv tool uninstall bili2nb" in sbx.calls()
    assert ".notebooklm" in r.stdout and "NOT touched" in r.stdout
    r = sbx.run("--uninstall")
    assert r.returncode == 0 and "not installed" in r.stdout


def test_uninstall_without_uv_is_a_noop(sbx):
    sbx.uname("Linux", "x86_64")
    r = sbx.run("--uninstall")
    assert r.returncode == 0 and "Nothing to do" in r.stdout


# --------------------------------------------------------------------------- argument parsing
@pytest.mark.parametrize(
    "args",
    [
        ["--bogus"],
        ["--ref"],
        ["--ref", "bad ref"],
        ["--ref", "a;b"],
        ["--ref", "../x"],
        ["--source"],
        ["--source", "/definitely/not/here"],
        ["--source", "http://example.com/x.tar.gz"],
        ["--python", "3.12; rm -rf ~"],
    ],
)
def test_bad_arguments_exit_2(sbx, args):
    sbx.uname("Linux", "x86_64")
    r = sbx.run("--dry-run", *args)
    assert r.returncode == 2, _out(r)
    assert "ERROR [arguments]" in r.stderr


def test_help_and_ref_forms(sbx):
    sbx.uname("Linux", "x86_64")
    h = sbx.run("--help")
    assert h.returncode == 0
    for opt in ("--yes", "--dry-run", "--no-system-packages", "--ref", "--source", "--uninstall"):
        assert opt in h.stdout
    r = sbx.run("--dry-run", "--no-system-packages", "--ref=feat/x-1.0")
    assert r.returncode == 0 and "archive/feat/x-1.0.tar.gz" in r.stdout
    env = sbx.run("--dry-run", "--no-system-packages", env={"BILI2NB_REF": "v2"})
    assert "archive/v2.tar.gz" in env.stdout
    https_src = sbx.run("--dry-run", "--no-system-packages", "--source", "https://example.com/a.tar.gz")
    assert "bili2nb @ https://example.com/a.tar.gz" in https_src.stdout


# --------------------------------------------------------------------------- static checks
def _code_lines(path: Path):
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.lstrip().startswith("#"):
            yield line


def test_overrides_line_matches_overrides_txt():
    real = [ln.strip() for ln in (ROOT / "overrides.txt").read_text().splitlines()
            if ln.strip() and not ln.startswith("#")]
    assert len(real) == 1
    sh = re.search(r'^OVERRIDES_LINE="(.*)"$', INSTALL_SH.read_text(), re.MULTILINE).group(1)
    ps = re.search(r'^\$OverridesLine = "(.*)"$', INSTALL_PS1.read_text(), re.MULTILINE).group(1)
    assert sh == ps == real[0]


@posix_only
def test_install_sh_safety_properties():
    text = INSTALL_SH.read_text()
    assert re.search(r"^set -eu$", text, re.MULTILINE)
    code = "\n".join(_code_lines(INSTALL_SH))
    assert "eval " not in code
    assert not re.search(r"\|\s*(sh|bash)\b", code), "never pipe remote content into a shell"
    for m in re.finditer(r"\bcurl\b[^\n]*", code):
        if "curl --proto" in m.group(0):
            assert "--tlsv1.2" in m.group(0)
    assert "wget --https-only" in code
    allowed = ("http://*)", "INSECURE", "SOURCE#http://", "--insecure-source", "ftp://*|file://*")
    for ln in code.splitlines():
        if "http://" in ln:
            assert any(a in ln for a in allowed), f"unexpected plain-http reference: {ln}"
    # never runs login or reads credentials
    assert not re.search(r"^\s*bili2nb\s+(setup|auth)", code, re.MULTILINE)


def test_install_ps1_safety_properties():
    text = INSTALL_PS1.read_text(encoding="utf-8")
    assert "$ErrorActionPreference = 'Stop'" in text
    code = re.sub(r"(?s)<#.*?#>", "", text)
    code = "\n".join(re.sub(r"\s#.*$", "", ln) for ln in code.splitlines() if not ln.lstrip().startswith("#"))
    assert "Invoke-Expression" not in code and not re.search(r"\biex\b", code)
    assert "Set-ExecutionPolicy" not in code
    assert "-NoSystemPackages" in text and "-DryRun" in text and "-Uninstall" in text
    assert not re.search(r"^\s*(&\s*)?bili2nb\s+setup", code, re.MULTILINE)
    assert "Gyan.FFmpeg" in text and "-e" in text


def test_scripts_use_lf_endings_and_sh_has_a_shebang():
    for p in (INSTALL_SH, INSTALL_PS1):
        assert b"\r\n" not in p.read_bytes(), f"{p.name} must use LF endings"
    assert INSTALL_SH.read_text().startswith("#!/bin/sh\n")


@posix_only
def test_install_sh_is_executable():
    assert os.access(INSTALL_SH, os.X_OK)


@posix_only
def test_sh_syntax():
    r = subprocess.run([SH, "-n", str(INSTALL_SH)], capture_output=True, text=True, check=False)
    assert r.returncode == 0, r.stderr


@posix_only
@pytest.mark.skipif(shutil.which("shellcheck") is None, reason="shellcheck not installed")
def test_shellcheck_clean():
    r = subprocess.run(["shellcheck", "-s", "sh", str(INSTALL_SH)], capture_output=True, text=True, check=False)
    assert r.returncode == 0, r.stdout


# --------------------------------------------------------------------------- PowerShell (only if pwsh)
PWSH = shutil.which("pwsh")


@pytest.mark.skipif(PWSH is None, reason="pwsh not installed")
def test_install_ps1_parses():
    cmd = ("$e=$null;$t=$null;[void][System.Management.Automation.Language.Parser]::ParseFile("
           f"'{INSTALL_PS1}',[ref]$t,[ref]$e); if($e.Count){{$e|%{{$_.Message}};exit 1}}")
    r = subprocess.run([PWSH, "-NoProfile", "-Command", cmd], capture_output=True, text=True, timeout=60, check=False)
    assert r.returncode == 0, r.stdout + r.stderr


@pytest.mark.skipif(PWSH is None or sys.platform == "win32", reason="non-Windows pwsh only")
def test_install_ps1_refuses_non_windows():
    r = subprocess.run([PWSH, "-NoProfile", "-File", str(INSTALL_PS1), "-DryRun"],
                       capture_output=True, text=True, timeout=60, check=False)
    assert r.returncode == 10 and "install.sh" in r.stderr


def test_install_ps1_is_ascii_only():
    # Windows PowerShell 5.1 reads a BOM-less file as ANSI, so any non-ASCII byte would corrupt it.
    raw = INSTALL_PS1.read_bytes()
    bad = [i for i, b in enumerate(raw) if b > 127]
    assert not bad, f"non-ASCII bytes in install.ps1 at offsets {bad[:5]}"


def test_install_ps1_insecure_source_is_off_by_default_and_restricted():
    text = INSTALL_PS1.read_text(encoding="utf-8")
    assert "[switch]$InsecureSource" in text
    assert "BILI2NB_INSECURE_SOURCE" in text
    # http:// is only reachable through the flag, then the private-host check
    block = text.split("elseif ($source -match '^http://')", 1)[1].split("elseif ($source -match '^(ftp|file)://')", 1)[0]
    assert "if (-not $insecure)" in block and "Test-PrivateHost" in block
    assert "Proceed with the plan above?" in text, "the whole plan must be confirmed"


def test_install_ps1_has_5_1_compatible_syntax_only():
    code = INSTALL_PS1.read_text(encoding="utf-8")
    code = re.sub(r"(?s)<#.*?#>", "", code)
    assert not re.search(r"\?\?=|\s\?\?\s|\)\s*\?\s|^\s*class\s", code, re.MULTILINE), "PS 7-only syntax"
    assert "ForEach-Object -Parallel" not in code


# --------------------------------------------------------------------------- local test kit server
SERVE = ROOT / "scripts" / "serve_installer_test.sh"


def _head_has(*files: str) -> bool:
    if shutil.which("git") is None:
        return False
    return all(
        subprocess.run(["git", "cat-file", "-e", f"HEAD:{f}"], cwd=ROOT, capture_output=True, check=False)
        .returncode == 0
        for f in files
    )


@posix_only
def test_serve_script_syntax_and_args():
    assert subprocess.run([SH, "-n", str(SERVE)], capture_output=True, check=False).returncode == 0
    r = subprocess.run([SH, str(SERVE), "--bogus"], capture_output=True, text=True, check=False)
    assert r.returncode == 2
    r = subprocess.run([SH, str(SERVE), "--port", "x1"], capture_output=True, text=True, check=False)
    assert r.returncode == 2


@posix_only
@pytest.mark.skipif(not _head_has("install.ps1", "install.sh", "pyproject.toml", "overrides.txt"),
                    reason="installers are not committed to HEAD yet")
def test_serve_script_dry_run_builds_kit_and_prints_commands_without_serving():
    r = subprocess.run([SH, str(SERVE), "--dry-run", "--host", "192.168.1.50", "--port", "8123"],
                       capture_output=True, text=True, timeout=60, check=False, stdin=subprocess.DEVNULL)
    assert r.returncode == 0, r.stdout + r.stderr
    out = r.stdout
    assert "http://192.168.1.50:8123/src.zip" in out
    assert "BILI2NB_INSECURE_SOURCE='1'" in out and "irm http://192.168.1.50:8123/install.ps1 | iex" in out
    assert "-InsecureSource" in out and "--insecure-source" in out
    assert "server not started" in out


@posix_only
def test_serve_script_refuses_public_addresses():
    r = subprocess.run([SH, str(SERVE), "--dry-run", "--host", "8.8.8.8"],
                       capture_output=True, text=True, check=False)
    assert r.returncode == 1 and "non-private" in r.stderr


@pytest.mark.skipif(PWSH is None or sys.platform == "win32", reason="needs pwsh on a non-Windows host")
@pytest.mark.parametrize(
    ("arch", "args", "rc", "needle"),
    [
        ("AMD64", ["-DryRun"], 0, "(x64)"),
        ("ARM64", ["-DryRun"], 10, "win_arm64"),
        ("ARM64", ["-DryRun", "-AllowX64Emulation"], 0, "cpython-3.12-windows-x86_64"),
        ("x86", ["-DryRun"], 10, "unsupported CPU architecture"),
        ("AMD64", ["-DryRun", "-Source", "http://192.168.1.5:8000/src.zip"], 2, "-InsecureSource"),
        ("AMD64", ["-DryRun", "-InsecureSource", "-Source", "http://192.168.1.5:8000/src.zip"], 0, "INSECURE"),
        ("AMD64", ["-DryRun", "-InsecureSource", "-Source", "http://8.8.8.8/src.zip"], 2, "private/LAN"),
        ("AMD64", ["-DryRun", "-Ref", "bad;ref"], 2, "invalid -Ref"),
        ("AMD64", [], 3, "-Yes"),  # no terminal and no -Yes: refuses before changing anything
    ],
)
def test_install_ps1_logic_under_pwsh_with_platform_check_disabled(tmp_path, arch, args, rc, needle):
    # Test-only copy: the "not Windows" guard is removed so the Windows logic can run on a Mac/Linux pwsh.
    patched = tmp_path / "install-patched.ps1"
    patched.write_text(INSTALL_PS1.read_text(encoding="utf-8").replace("-and -not $IsWindows", "-and $false"),
                       encoding="utf-8")
    env = {**os.environ, "BILI2NB_FAKE_ARCH": arch, "POWERSHELL_TELEMETRY_OPTOUT": "1"}
    r = subprocess.run([PWSH, "-NoProfile", "-File", str(patched), *args, *(["-Source", str(ROOT)] if "-Source" not in args else [])],
                       capture_output=True, text=True, timeout=120, check=False, env=env, stdin=subprocess.DEVNULL)
    assert r.returncode == rc, r.stdout + r.stderr
    assert needle in r.stdout + r.stderr
