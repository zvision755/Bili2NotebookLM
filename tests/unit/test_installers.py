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
               "sort", "sysctl", "sw_vers", "mkdir", "cp", "chmod", "date", "env", "touch", "unzip", "shasum", "mv", "cut"]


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

    def fake_ffmpeg(self) -> None:
        for name in ("ffmpeg", "ffprobe"):
            self.shim(name, f'echo "{name} version 0-test"\nexit 0\n')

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

    def run(self, *args: str, env: dict[str, str] | None = None, path_extra: str = "",
            script: Path | None = None, cwd: Path | None = None):
        e = {
            "HOME": str(self.home),
            "PATH": str(self.bin) + (os.pathsep + path_extra if path_extra else ""),
            "LANG": "C",
            "BILI2NB_LANG": "zh",  # the work-dir question is asserted in Chinese; English tests override
            "TERM": "dumb",
            "BILI2NB_BREW_PATHS": "/nonexistent/brew",  # NEVER let a sandboxed run find the real Homebrew
            "BILI2NB_FONT_PATHS": "/nonexistent/font.ttc",  # the host's own fonts must not change the plan
        }
        e.update(env or {})
        # start_new_session: no controlling terminal, so /dev/tty can never be prompted in tests.
        return subprocess.run(
            [SH, str(script or INSTALL_SH), *args], env=e, cwd=cwd or self.root, capture_output=True, text=True, encoding="utf-8", errors="replace",
            stdin=subprocess.DEVNULL, timeout=60, start_new_session=True, check=False,
        )

    def calls(self) -> str:
        return self.log.read_text(encoding="utf-8")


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


def test_macos_without_homebrew_plans_the_download_instead_of_asking_for_homebrew(sbx):
    sbx.uname("Darwin", "arm64")
    r = sbx.run("--dry-run", "--source", str(ROOT))
    assert r.returncode == 0, _out(r)
    assert "Homebrew not needed" in r.stdout and "ffmpeg.martin-riedl.de" in r.stdout
    assert "install Homebrew" not in r.stdout


# --------------------------------------------------------------------------- orchestration (shims)
def _full_run_sandbox(sbx, *, doctor_rc=0, install_rc=0, setup_rc=0, ffmpeg=True):
    sbx.uname("Linux", "x86_64")
    if ffmpeg:  # a computer that already has ffmpeg, so a clean run really is "ready"
        sbx.fake_ffmpeg()
    sbx.recorder("apt-get")
    sbx.recorder("sudo")
    sbx.fake_uv(install_rc=install_rc)
    sbx.shim("bili2nb", f'''echo "bili2nb $*" >> "{sbx.log}"
case "$1" in
  setup) exit {setup_rc};;
  *) echo doctor-output; exit {doctor_rc};;
esac
''')


def test_full_run_with_yes(sbx):
    _full_run_sandbox(sbx, ffmpeg=False)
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
    assert "还【没有】准备好" in r.stdout and "bili2nb doctor" in r.stdout


def test_install_failure_gives_exit_13(sbx):
    _full_run_sandbox(sbx, install_rc=1)
    r = sbx.run("--yes", "--no-system-packages")
    assert r.returncode == 13, _out(r)
    assert "ERROR [install]" in r.stderr


def test_no_system_packages_never_calls_the_package_manager(sbx):
    _full_run_sandbox(sbx, ffmpeg=False)
    r = sbx.run("--yes", "--no-system-packages")
    assert r.returncode == 14, _out(r)  # ffmpeg is still missing: installed, but NOT ready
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
    sbx.fake_ffmpeg()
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


# --------------------------------------------------------------------------- --work-dir
def test_work_dir_is_in_the_plan_and_dry_run_runs_nothing(sbx, tmp_path):
    _full_run_sandbox(sbx)
    wd = tmp_path / "我的 工作目录"
    r = sbx.run("--dry-run", "--no-system-packages", "--source", str(ROOT), "--work-dir", f"{wd}/")
    assert r.returncode == 0, _out(r)
    assert f"7. work dir  : run `bili2nb setup --work-dir '{wd}' --no-login`" in r.stdout
    assert "changes only in step 7" in r.stdout
    assert sbx.calls() == "" and not wd.exists()


def test_without_work_dir_the_plan_has_no_step_7(sbx):
    sbx.uname("Linux", "x86_64")
    r = sbx.run("--dry-run", "--no-system-packages", "--source", str(ROOT))
    assert "7. work dir" not in r.stdout and "--no-login" not in r.stdout


def test_work_dir_runs_login_free_setup_after_doctor(sbx, tmp_path):
    _full_run_sandbox(sbx)
    wd = tmp_path / "work dir 中文"
    r = sbx.run("--yes", "--no-system-packages", "--work-dir", str(wd), "--with-upload")
    assert r.returncode == 0, _out(r)
    lines = sbx.calls().splitlines()
    doctor = lines.index("bili2nb doctor")
    assert lines[doctor + 1] == f"bili2nb setup --work-dir {wd} --no-login"
    assert "Work directory set" in r.stdout
    assert "bili2nb auth login" in r.stdout and "\n    bili2nb setup\n" not in r.stdout


def test_default_install_is_core_only_and_says_how_to_add_the_upload(sbx):
    """The automatic upload is optional: the default installs `bili2nb` WITHOUT the extra and never talks about a login."""
    _full_run_sandbox(sbx)
    r = sbx.run("--yes", "--no-system-packages")
    assert r.returncode == 0, _out(r)
    install = next(line for line in sbx.calls().splitlines() if line.startswith("uv tool install"))
    assert "[upload]" not in install and "bili2nb @ https://github.com/zvision755/Bili2NotebookLM/archive/main.tar.gz" in install
    assert "core only" in r.stdout and "--with-upload" in r.stdout
    assert "bili2nb auth login" not in r.stdout and "\n    bili2nb setup\n" not in r.stdout
    assert "no Google login needed" in r.stdout and "bili2nb <Bilibili URL>" in r.stdout


@pytest.mark.parametrize("how", ["flag", "env"])
def test_with_upload_installs_the_optional_extra(sbx, how):
    _full_run_sandbox(sbx)
    args = ["--yes", "--no-system-packages", *(["--with-upload"] if how == "flag" else [])]
    r = sbx.run(*args, env={"BILI2NB_WITH_UPLOAD": "1"} if how == "env" else None)
    assert r.returncode == 0, _out(r)
    install = next(line for line in sbx.calls().splitlines() if line.startswith("uv tool install"))
    assert "bili2nb[upload] @ https://github.com/zvision755/Bili2NotebookLM/archive/main.tar.gz" in install
    assert "OPTIONAL automatic-upload components" in r.stdout and "\n    bili2nb setup\n" in r.stdout


def test_with_upload_on_a_local_source_appends_the_extra_to_the_path(sbx, tmp_path):
    src = tmp_path / "src dir"
    src.mkdir()
    sbx.uname("Linux", "x86_64")
    r = sbx.run("--dry-run", "--no-system-packages", "--with-upload", "--source", str(src))
    assert r.returncode == 0, _out(r)
    assert f"'{src.resolve()}[upload]'" in r.stdout or f"'{src}[upload]'" in r.stdout
    assert sbx.calls() == "" and "--with-upload" in sbx.run("--help").stdout


def test_relative_work_dir_becomes_absolute(sbx):
    _full_run_sandbox(sbx)
    r = sbx.run("--yes", "--no-system-packages", "--work-dir", "rel/dir")
    assert r.returncode == 0, _out(r)
    assert f"bili2nb setup --work-dir {sbx.root}/rel/dir --no-login" in sbx.calls()


def test_work_dir_failure_is_reported_clearly_with_exit_15(sbx, tmp_path):
    _full_run_sandbox(sbx, setup_rc=1)
    r = sbx.run("--yes", "--no-system-packages", "--work-dir", str(tmp_path / "w"), "--with-upload")
    assert r.returncode == 15, _out(r)
    assert "bili2nb IS installed" in r.stderr and "setting the work directory failed" in r.stderr
    assert "Try again by hand later" in r.stdout
    assert "uv tool install" in sbx.calls() and "ERROR" not in r.stderr   # the install itself did not fail
    assert "\n    bili2nb setup\n" in r.stdout


def test_doctor_failure_still_wins_over_work_dir_failure(sbx, tmp_path):
    _full_run_sandbox(sbx, doctor_rc=1, setup_rc=1)
    r = sbx.run("--yes", "--no-system-packages", "--work-dir", str(tmp_path / "w"))
    assert r.returncode == 14, _out(r)


def test_work_dir_is_never_used_by_uninstall(sbx, tmp_path):
    sbx.uname("Darwin", "arm64")
    sbx.fake_uv(installed=True)
    sbx.shim("bili2nb", f'echo "bili2nb $*" >> "{sbx.log}"\n')
    r = sbx.run("--uninstall", "--work-dir", str(tmp_path / "w"))
    assert r.returncode == 0, _out(r)
    assert "ignored with --uninstall" in r.stdout
    assert "bili2nb setup" not in sbx.calls()


@pytest.mark.parametrize("opt", ["--work-dir", "--offer-work-dir"])
def test_work_dir_options_need_a_non_empty_value(sbx, opt):
    sbx.uname("Linux", "x86_64")
    assert sbx.run("--dry-run", opt).returncode == 2
    assert sbx.run("--dry-run", opt, "").returncode == 2
    assert sbx.run("--dry-run", f"{opt}=").returncode == 2


# --------------------------------------------------------------------------- --offer-work-dir
def _offer(sbx, tmp_path, answer, *extra, env=None, offer=None):
    """Run a full install that offers `offer` (default: a dir in tmp) and answers via a fake tty file."""
    _full_run_sandbox(sbx)
    tty = tmp_path / "tty"
    tty.write_text(answer)
    offer_dir = offer or (tmp_path / "这个 文件夹")
    e = {"BILI2NB_TTY": str(tty), **(env or {})}
    r = sbx.run("--yes", "--no-system-packages", "--offer-work-dir", str(offer_dir), *extra, env=e)
    return r, offer_dir


def test_offer_yes_sets_the_folder_as_work_dir(sbx, tmp_path):
    r, d = _offer(sbx, tmp_path, "y\n")
    assert r.returncode == 0, _out(r)
    assert f"把本文件夹 {d} 设为工作目录吗？[y/N]" in r.stdout
    assert f"bili2nb setup --work-dir {d} --no-login" in sbx.calls()
    assert r.stdout.index("设为工作目录吗") < r.stdout.index("Plan:"), "asked before the plan"
    assert f"7. work dir  : run `bili2nb setup --work-dir '{d}'" in r.stdout


@pytest.mark.parametrize("answer", ["n\n", "\n", "no\n", ""])
def test_offer_no_installs_without_work_dir_and_explains_how_to_move(sbx, tmp_path, answer):
    r, _ = _offer(sbx, tmp_path, answer)
    assert r.returncode == 0, _out(r)
    assert "bili2nb setup --work-dir" not in sbx.calls()
    assert "整个文件夹" in r.stdout and "bili2nb setup" in r.stdout
    assert "install.command" in r.stdout and "bili2nb-src.zip" in r.stdout


def test_offer_shows_the_current_work_dir_and_n_keeps_it(sbx, tmp_path):
    home = tmp_path / "b2n-home"
    home.mkdir()
    (home / "config.json").write_text('{"work_dir": "/somewhere/我的 目录"}\n', encoding="utf-8")
    r, _ = _offer(sbx, tmp_path, "n\n", env={"BILI2NB_HOME": str(home)})
    assert "当前已设置的工作目录：/somewhere/我的 目录（回答 N 会保持它不变）" in r.stdout
    assert "bili2nb setup --work-dir" not in sbx.calls()
    assert (home / "config.json").read_text(encoding="utf-8").startswith('{"work_dir": "/somewhere')


_CJK_RE = __import__("re").compile("[一-鿿]")


def _offer_lang(sbx, tmp_path, answer, env):
    return _offer(sbx, tmp_path, answer, env=env, offer=tmp_path / "plain dir")


def test_offer_in_english_has_no_chinese_at_all(sbx, tmp_path):
    r, d = _offer_lang(sbx, tmp_path, "n\n", {"BILI2NB_LANG": "en", "LANG": "zh_CN.UTF-8"})
    assert r.returncode == 0, _out(r)
    assert f"Use this folder, {d}, as the work directory? [y/N]" in r.stdout
    assert "move the WHOLE folder" in r.stdout and "bili2nb setup" in r.stdout
    assert not _CJK_RE.findall(r.stdout + r.stderr)


def test_offer_in_english_yes_still_sets_the_work_dir(sbx, tmp_path):
    r, d = _offer_lang(sbx, tmp_path, "y\n", {"BILI2NB_LANG": "en"})
    assert r.returncode == 0, _out(r)
    assert f"bili2nb setup --work-dir {d} --no-login" in sbx.calls()
    assert not _CJK_RE.findall(r.stdout + r.stderr)


@pytest.mark.parametrize("env,chinese", [
    ({"BILI2NB_LANG": "", "LANG": "zh_CN.UTF-8"}, True),
    ({"BILI2NB_LANG": "", "LANG": "en_US.UTF-8"}, False),
    ({"BILI2NB_LANG": "", "LANG": "zh_CN.UTF-8", "LC_ALL": "en_US.UTF-8"}, False),
    ({"BILI2NB_LANG": "", "LANG": "en_US.UTF-8", "LC_MESSAGES": "zh_CN.UTF-8"}, True),
    ({"BILI2NB_LANG": "ZH_cn", "LANG": "en_US.UTF-8"}, True),
    ({"BILI2NB_LANG": "", "LANG": "C"}, False),
])
def test_offer_language_follows_the_env_rule(sbx, tmp_path, env, chinese):
    r, _ = _offer_lang(sbx, tmp_path, "n\n", env)
    assert r.returncode == 0, _out(r)
    assert ("整个文件夹" in r.stdout) is chinese
    assert ("move the WHOLE folder" in r.stdout) is (not chinese)


def test_offer_for_the_folder_that_is_already_the_work_dir_does_not_ask(sbx, tmp_path):
    home = tmp_path / "b2n-home"
    home.mkdir()
    d = tmp_path / "already"
    (home / "config.json").write_text(f'{{"work_dir": "{d}"}}\n', encoding="utf-8")
    r, _ = _offer(sbx, tmp_path, "y\n", env={"BILI2NB_HOME": str(home)}, offer=d)
    assert "已经是当前工作目录" in r.stdout and "[y/N]" not in r.stdout
    assert "bili2nb setup --work-dir" not in sbx.calls()


def test_offer_without_a_terminal_is_skipped_not_failed(sbx, tmp_path):
    _full_run_sandbox(sbx)
    r = sbx.run("--yes", "--no-system-packages", "--offer-work-dir", str(tmp_path / "d"))
    assert r.returncode == 0, _out(r)
    assert "没有终端可以提问" in r.stdout and "bili2nb setup --work-dir" not in sbx.calls()


def test_offer_in_dry_run_asks_nothing_and_says_so(sbx, tmp_path):
    sbx.uname("Linux", "x86_64")
    r = sbx.run("--dry-run", "--no-system-packages", "--source", str(ROOT), "--offer-work-dir", str(tmp_path))
    assert r.returncode == 0, _out(r)
    assert "would ask whether to use" in r.stdout and "[y/N]" not in r.stdout


def test_explicit_work_dir_wins_over_the_offer(sbx, tmp_path):
    r, _ = _offer(sbx, tmp_path, "n\n", "--work-dir", str(tmp_path / "explicit"))
    assert "[y/N]" not in r.stdout
    assert f"bili2nb setup --work-dir {tmp_path / 'explicit'} --no-login" in sbx.calls()


# --------------------------------------------------------------------------- macOS ffmpeg download
FF_PIN_HOST = "https://ffmpeg.martin-riedl.de/download/macos"


def _mac_ffmpeg_sandbox(sbx, *, arch="arm64", curl="ok", brew=None, bad_sum=False):
    """Darwin sandbox: no ffmpeg, a fake curl serving tiny fake ffmpeg/ffprobe zips, optional fake brew."""
    import hashlib
    import zipfile

    sbx.uname("Darwin", arch)
    sbx.fake_uv(installed=False)
    sbx.shim("bili2nb", f'echo "bili2nb $*" >> "{sbx.log}"\necho doctor-output\nexit 0\n')
    sums = {}
    for name in ("ffmpeg", "ffprobe"):
        zpath = sbx.root / f"fake-{name}.zip"
        with zipfile.ZipFile(zpath, "w") as z:
            z.writestr(zipfile.ZipInfo(name), f'#!/bin/sh\necho "{name} version 0-fake"\n')
        sums[name] = hashlib.sha256(zpath.read_bytes()).hexdigest()
    if bad_sum:
        sums["ffmpeg"] = "0" * 64
    behaviour = "exit 22" if curl == "fail" else f'b=$(basename "$url"); cp "{sbx.root}/fake-$b" "$out"'
    sbx.shim("curl", f'''echo "curl $*" >> "{sbx.log}"
out=""; url=""
while [ $# -gt 0 ]; do case "$1" in -o) out=$2; shift;; https://*) url=$1;; esac; shift; done
{behaviour}
''')
    if brew == "fail":
        sbx.recorder("brew", rc=1)
    elif brew == "ok":
        sbx.shim("brew", f'echo "brew $*" >> "{sbx.log}"\nfor n in ffmpeg ffprobe; do printf "#!/bin/sh\\necho v\\n" > "{sbx.bin}/$n"; chmod +x "{sbx.bin}/$n"; done\nexit 0\n')
    return {"BILI2NB_TEST_FFMPEG_SHA256": sums["ffmpeg"], "BILI2NB_TEST_FFPROBE_SHA256": sums["ffprobe"]}


def _tools(sbx) -> Path:
    return sbx.home / ".local" / "share" / "bili2nb" / "tools"


@pytest.mark.parametrize(("arch", "arch_dir", "build"), [("arm64", "arm64", "1789931890_9.0.2"),
                                                          ("x86_64", "amd64", "1789931006_9.0.2")])
def test_macos_without_homebrew_downloads_ffmpeg_into_the_private_tools_dir(sbx, arch, arch_dir, build):
    env = _mac_ffmpeg_sandbox(sbx, arch=arch)
    r = sbx.run("--yes", "--source", str(ROOT), env=env)
    assert r.returncode == 0, _out(r)
    for n in ("ffmpeg", "ffprobe"):
        f = _tools(sbx) / n
        assert f.is_file() and os.access(f, os.X_OK)
        assert f"{FF_PIN_HOST}/{arch_dir}/{build}/{n}.zip" in sbx.calls()
    assert "--proto =https --tlsv1.2" in sbx.calls()
    assert "sudo" not in sbx.calls() and "brew" not in sbx.calls()
    assert "ffmpeg.martin-riedl.de" in r.stdout and "9.0.2" in r.stdout and str(_tools(sbx)) in r.stdout
    assert "MB" in r.stdout and "https_proxy" in r.stdout and "no sudo" in r.stdout
    assert not list(_tools(sbx).parent.glob("tools.new.*")), "no half-installed staging folder"
    assert "NOT ready" not in r.stdout and "还【没有】" not in r.stdout


def test_macos_ffmpeg_download_is_verified_before_unpacking_mismatch_exits_16(sbx):
    env = _mac_ffmpeg_sandbox(sbx, bad_sum=True)
    r = sbx.run("--yes", "--source", str(ROOT), env=env)
    assert r.returncode == 16, _out(r)
    assert "SHA-256" in r.stderr and "NOT unpacked" in r.stderr
    assert not _tools(sbx).exists() and not list(_tools(sbx).parent.glob("tools.new.*"))
    assert "installed" not in sbx.calls().replace("uv tool install", "")  # uv/bili2nb never reached


def test_macos_ffmpeg_download_failure_keeps_installing_and_ends_with_the_loud_block(sbx):
    env = _mac_ffmpeg_sandbox(sbx, curl="fail")
    r = sbx.run("--yes", "--source", str(ROOT), env=env)
    assert r.returncode == 14, _out(r)
    assert not _tools(sbx).exists()
    assert "uv tool install" in sbx.calls()  # bili2nb itself was still installed
    assert "could not download" in r.stderr
    tail = r.stdout.rstrip().splitlines()
    assert tail[-1].startswith("=====") and "还【没有】准备好" in r.stdout
    block = r.stdout[r.stdout.index("!!  bili2nb"):]
    assert "ffmpeg 和 ffprobe" in block and "install.command" in block and "brew install ffmpeg" in block
    assert "Next step (you do this yourself" not in r.stdout


def test_macos_loud_block_in_english_has_no_chinese(sbx):
    env = _mac_ffmpeg_sandbox(sbx, curl="fail")
    env["BILI2NB_LANG"] = "en"
    r = sbx.run("--yes", "--source", str(ROOT), env=env)
    assert r.returncode == 14, _out(r)
    block = r.stdout[r.stdout.index("!!  bili2nb is NOT ready yet"):]
    assert "Missing: ffmpeg and ffprobe" in block and "Double-click install.command again" in block
    assert block.rstrip().splitlines()[-1].startswith("=====")
    assert not re.search(r"[\u3000-\u9fff\uff00-\uffef]", block)


def test_macos_brew_present_but_failing_falls_through_to_the_download(sbx):
    env = _mac_ffmpeg_sandbox(sbx, brew="fail")
    r = sbx.run("--yes", "--source", str(ROOT), env=env)
    assert r.returncode == 0, _out(r)
    assert "brew install ffmpeg" in sbx.calls() and (_tools(sbx) / "ffmpeg").is_file()
    assert "falling back to downloading" in r.stderr


def test_macos_brew_that_works_means_no_download(sbx):
    env = _mac_ffmpeg_sandbox(sbx, brew="ok")
    r = sbx.run("--yes", "--source", str(ROOT), env=env)
    assert r.returncode == 0, _out(r)
    assert "brew install ffmpeg" in sbx.calls() and "curl" not in sbx.calls()
    assert not _tools(sbx).exists()


def test_macos_dry_run_shows_the_download_and_fetches_nothing(sbx):
    env = _mac_ffmpeg_sandbox(sbx)
    r = sbx.run("--dry-run", "--source", str(ROOT), env=env)
    assert r.returncode == 0, _out(r)
    assert "ffmpeg.martin-riedl.de" in r.stdout and "9.0.2" in r.stdout and "SHA-256" in r.stdout
    assert str(_tools(sbx)) in r.stdout and "Dry run: nothing was changed." in r.stdout
    assert sbx.calls() == "" and not _tools(sbx).exists()


def test_macos_no_system_packages_skips_the_download_and_says_bili2nb_is_not_ready(sbx):
    env = _mac_ffmpeg_sandbox(sbx)
    r = sbx.run("--yes", "--no-system-packages", "--source", str(ROOT), env=env)
    assert r.returncode == 14, _out(r)
    assert "curl" not in sbx.calls() and not _tools(sbx).exists()
    assert "还【没有】准备好" in r.stdout and "WITHOUT --no-system-packages" in r.stdout


def test_macos_existing_private_tools_are_reused_without_downloading(sbx):
    env = _mac_ffmpeg_sandbox(sbx)
    _tools(sbx).mkdir(parents=True)
    for n in ("ffmpeg", "ffprobe"):
        _write_exe(_tools(sbx) / n, "echo v\n")
    r = sbx.run("--yes", "--source", str(ROOT), env=env)
    assert r.returncode == 0, _out(r)
    assert "private tools folder" in r.stdout and "curl" not in sbx.calls()


def test_uninstall_removes_the_private_tools_dir_and_says_so(sbx):
    sbx.uname("Darwin", "arm64")
    sbx.fake_uv(installed=True)
    _tools(sbx).mkdir(parents=True)
    _write_exe(_tools(sbx) / "ffmpeg", "echo v\n")
    r = sbx.run("--uninstall", "--dry-run")
    assert r.returncode == 0 and str(_tools(sbx)) in r.stdout and _tools(sbx).exists()
    r = sbx.run("--uninstall")
    assert r.returncode == 0, _out(r)
    assert "Removed the private tools folder" in r.stdout and not _tools(sbx).exists()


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
    for opt in ("--yes", "--dry-run", "--no-system-packages", "--ref", "--source", "--uninstall",
                "--work-dir", "--offer-work-dir"):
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
    real = [ln.strip() for ln in (ROOT / "overrides.txt").read_text(encoding="utf-8").splitlines()
            if ln.strip() and not ln.startswith("#")]
    assert len(real) == 1
    sh = re.search(r'^OVERRIDES_LINE="(.*)"$', INSTALL_SH.read_text(encoding="utf-8"), re.MULTILINE).group(1)
    ps = re.search(r'^\$OverridesLine = "(.*)"$', INSTALL_PS1.read_text(encoding="utf-8"), re.MULTILINE).group(1)
    assert sh == ps == real[0]


@posix_only
def test_install_sh_safety_properties():
    text = INSTALL_SH.read_text(encoding="utf-8")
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
    # never runs login or reads credentials: the only bili2nb call besides doctor is the login-free setup
    assert not re.search(r"^\s*bili2nb\s+auth", code, re.MULTILINE)
    setups = re.findall(r"^\s*bili2nb\s+setup.*$", code, re.MULTILINE)
    assert setups and all("--work-dir" in ln and "--no-login" in ln for ln in setups)


def test_install_ps1_safety_properties():
    text = INSTALL_PS1.read_text(encoding="utf-8")
    assert "$ErrorActionPreference = 'Stop'" in text
    code = re.sub(r"(?s)<#.*?#>", "", text)
    code = "\n".join(re.sub(r"\s#.*$", "", ln) for ln in code.splitlines() if not ln.lstrip().startswith("#"))
    assert "Invoke-Expression" not in code and not re.search(r"\biex\b", code)
    assert "Set-ExecutionPolicy" not in code
    assert "-NoSystemPackages" in text and "-DryRun" in text and "-Uninstall" in text
    assert not re.search(r"^\s*(&\s*)?bili2nb\s+auth", code, re.MULTILINE)
    setups = re.findall(r"bili2nb setup[^\n]*|\{ bili2nb setup[^\n]*", code)
    assert all("--no-login" in ln for ln in setups if "--work-dir" in ln)
    assert not re.search(r"\$workdir\s*=", code, re.IGNORECASE), "a local $workDir would shadow the -WorkDir parameter"
    assert "Gyan.FFmpeg" in text and "-e" in text


def test_scripts_use_lf_endings_and_sh_has_a_shebang():
    for p in (INSTALL_SH, INSTALL_PS1):
        assert b"\r\n" not in p.read_bytes(), f"{p.name} must use LF endings"
    assert INSTALL_SH.read_text(encoding="utf-8").startswith("#!/bin/sh\n")


@posix_only
def test_install_sh_is_executable():
    assert os.access(INSTALL_SH, os.X_OK)


@posix_only
def test_sh_syntax():
    r = subprocess.run([SH, "-n", str(INSTALL_SH)], capture_output=True, text=True, encoding="utf-8", errors="replace", check=False)
    assert r.returncode == 0, r.stderr


@posix_only
@pytest.mark.skipif(shutil.which("shellcheck") is None, reason="shellcheck not installed")
def test_shellcheck_clean():
    r = subprocess.run(["shellcheck", "-s", "sh", str(INSTALL_SH)], capture_output=True, text=True, encoding="utf-8", errors="replace", check=False)
    assert r.returncode == 0, r.stdout


# --------------------------------------------------------------------------- PowerShell (only if pwsh)
PWSH = shutil.which("pwsh")


@pytest.mark.skipif(PWSH is None, reason="pwsh not installed")
def test_install_ps1_parses():
    cmd = ("$e=$null;$t=$null;[void][System.Management.Automation.Language.Parser]::ParseFile("
           f"'{INSTALL_PS1}',[ref]$t,[ref]$e); if($e.Count){{$e|%{{$_.Message}};exit 1}}")
    r = subprocess.run([PWSH, "-NoProfile", "-Command", cmd], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60, check=False)
    assert r.returncode == 0, r.stdout + r.stderr


@pytest.mark.skipif(PWSH is None or sys.platform == "win32", reason="non-Windows pwsh only")
def test_install_ps1_refuses_non_windows():
    r = subprocess.run([PWSH, "-NoProfile", "-File", str(INSTALL_PS1), "-DryRun"],
                       capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60, check=False)
    assert r.returncode == 10 and "install.sh" in r.stderr


def test_install_ps1_work_dir_question_follows_the_language_rule():
    text = INSTALL_PS1.read_text(encoding="ascii")
    assert "function Test-Zh" in text and "BILI2NB_LANG" in text and "Get-UICulture" in text
    assert "function L([string]$Zh, [string]$En)" in text
    # every (L '<escaped zh>' '<english>') pair: zh side \u-escaped, English side plain ASCII with the same {0} slots
    pairs = re.findall(r"\(L '((?:\\u[0-9a-f]{4}|[^'])*)' '([^']*)'\)", text)
    assert len(pairs) == 7
    for zh, en in pairs:
        assert "\\u" in zh and en and "\\u" not in en
        assert ("{0}" in zh) == ("{0}" in en)
    assert "Use this folder, {0}, as the work directory? [y/N]" in text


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


def test_install_ps1_work_dir_support():
    text = INSTALL_PS1.read_text(encoding="utf-8")
    assert "[string]$WorkDir" in text and "[string]$OfferWorkDir" in text
    assert "7. work dir" in text and "--no-login" in text
    assert "[regex]::Unescape" in text, "Chinese prompts are built from \\u escapes to keep the file ASCII"
    assert "return 15" in text
    # -WorkDir is ignored (with a note) for -Uninstall, and the setup call comes after doctor
    assert text.index("bili2nb doctor }") < text.index("bili2nb setup --work-dir $wd --no-login")


def _without_platform_checks(text: str) -> str:
    """Test-only copy of install.ps1: drop the "not Windows" guard and the OS-version guard (a Linux kernel
    reports major version 6, not 10) so the Windows logic can run under a macOS/Linux pwsh."""
    out = text.replace("-and -not $IsWindows", "-and $false").replace("[Environment]::OSVersion.Version.Major -lt 10", "$false")
    assert out != text
    return out


@pytest.mark.skipif(PWSH is None or sys.platform == "win32", reason="needs pwsh on a non-Windows host")
def test_install_ps1_work_dir_in_plan_under_pwsh(tmp_path):
    patched = tmp_path / "install-patched.ps1"
    patched.write_text(_without_platform_checks(INSTALL_PS1.read_text(encoding="utf-8")),
                       encoding="utf-8")
    wd = tmp_path / "a b"
    env = {**os.environ, "BILI2NB_FAKE_ARCH": "AMD64", "POWERSHELL_TELEMETRY_OPTOUT": "1"}
    r = subprocess.run([PWSH, "-NoProfile", "-File", str(patched), "-DryRun", "-Source", str(ROOT), "-WorkDir", str(wd)],
                       capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120, check=False, env=env, stdin=subprocess.DEVNULL)
    assert r.returncode == 0, r.stdout + r.stderr
    assert "7. work dir" in r.stdout and "--no-login" in r.stdout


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
    r = subprocess.run([SH, str(SERVE), "--bogus"], capture_output=True, text=True, encoding="utf-8", errors="replace", check=False)
    assert r.returncode == 2
    r = subprocess.run([SH, str(SERVE), "--port", "x1"], capture_output=True, text=True, encoding="utf-8", errors="replace", check=False)
    assert r.returncode == 2


@posix_only
@pytest.mark.skipif(not _head_has("install.ps1", "install.sh", "pyproject.toml", "overrides.txt"),
                    reason="installers are not committed to HEAD yet")
def test_serve_script_dry_run_builds_kit_and_prints_commands_without_serving():
    r = subprocess.run([SH, str(SERVE), "--dry-run", "--host", "192.168.1.50", "--port", "8123"],
                       capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60, check=False, stdin=subprocess.DEVNULL)
    assert r.returncode == 0, r.stdout + r.stderr
    out = r.stdout
    assert "http://192.168.1.50:8123/src.zip" in out
    assert "BILI2NB_INSECURE_SOURCE='1'" in out and "irm http://192.168.1.50:8123/install.ps1 | iex" in out
    assert "-InsecureSource" in out and "--insecure-source" in out
    assert "server not started" in out


@posix_only
def test_serve_script_refuses_public_addresses():
    r = subprocess.run([SH, str(SERVE), "--dry-run", "--host", "8.8.8.8"],
                       capture_output=True, text=True, encoding="utf-8", errors="replace", check=False)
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
    patched.write_text(_without_platform_checks(INSTALL_PS1.read_text(encoding="utf-8")),
                       encoding="utf-8")
    env = {**os.environ, "BILI2NB_FAKE_ARCH": arch, "POWERSHELL_TELEMETRY_OPTOUT": "1"}
    r = subprocess.run([PWSH, "-NoProfile", "-File", str(patched), *args, *(["-Source", str(ROOT)] if "-Source" not in args else [])],
                       capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120, check=False, env=env, stdin=subprocess.DEVNULL)
    assert r.returncode == rc, r.stdout + r.stderr
    assert needle in r.stdout + r.stderr


# --------------------------------------------------------------------------- scripts/make_release.sh
MAKE_RELEASE = ROOT / "scripts" / "make_release.sh"


def _head_text(path: str) -> str:
    return subprocess.run(["git", "show", f"HEAD:{path}"], cwd=ROOT, capture_output=True, text=True, encoding="utf-8", errors="replace",
                          check=False).stdout or ""


needs_head = pytest.mark.skipif(not _head_has("install.ps1", "install.sh"), reason="installers not committed yet")
needs_offer_in_head = pytest.mark.skipif(
    "--offer-work-dir" not in _head_text("install.sh"), reason="HEAD does not have --offer-work-dir yet")


@pytest.fixture(scope="module")
def release_dir(tmp_path_factory):
    out = tmp_path_factory.mktemp("rel") / "release"
    r = subprocess.run([SH, str(MAKE_RELEASE), "--out", str(out)], capture_output=True, text=True, encoding="utf-8", errors="replace",
                       timeout=120, check=False, stdin=subprocess.DEVNULL)
    assert r.returncode == 0, r.stdout + r.stderr
    return out


@posix_only
def test_make_release_syntax_and_args():
    assert subprocess.run([SH, "-n", str(MAKE_RELEASE)], capture_output=True, check=False).returncode == 0
    assert subprocess.run([SH, str(MAKE_RELEASE), "--bogus"], capture_output=True, check=False).returncode == 2
    assert os.access(MAKE_RELEASE, os.X_OK)


@posix_only
@needs_head
def test_make_release_file_list(release_dir):
    got = {d.name: sorted(f.name for f in d.iterdir()) for d in release_dir.iterdir() if d.is_dir()}
    assert got == {
        "macos": sorted(["install.sh", "install.command", "bili2nb-src.zip", "说明.txt", "README.txt"]),
        "linux": sorted(["install.sh", "bili2nb-src.zip", "说明.txt", "README.txt"]),
        "windows": sorted(["install.ps1", "install.bat", "bili2nb-src.zip", "说明.txt", "README.txt"]),
    }


@posix_only
@needs_head
def test_make_release_modes_and_installer_copies_match_head(release_dir):
    for d in ("macos", "linux"):
        p = release_dir / d / "install.sh"
        assert os.access(p, os.X_OK) and p.read_text(encoding="utf-8") == _head_text("install.sh")
    assert os.access(release_dir / "macos" / "install.command", os.X_OK)
    assert (release_dir / "windows" / "install.ps1").read_bytes() == subprocess.run(
        ["git", "show", "HEAD:install.ps1"], cwd=ROOT, capture_output=True, check=True).stdout


@posix_only
@needs_head
def test_make_release_zip_has_prefix_and_head_content(release_dir):
    import zipfile

    zips = {(release_dir / d / "bili2nb-src.zip").read_bytes() for d in ("macos", "linux", "windows")}
    assert len(zips) == 1
    with zipfile.ZipFile(release_dir / "macos" / "bili2nb-src.zip") as z:
        names = z.namelist()
        assert "bili2nb-src/pyproject.toml" in names and "bili2nb-src/install.sh" in names
        assert all(n.startswith("bili2nb-src/") for n in names)
        assert not any("release/" in n for n in names)


@posix_only
@needs_head
def test_make_release_platform_zips(release_dir):
    import zipfile

    assert sorted(f.name for f in release_dir.iterdir() if f.is_file()) == [
        "Bili2NotebookLM-linux.zip", "Bili2NotebookLM-macos.zip", "Bili2NotebookLM-windows.zip"]
    for plat in ("macos", "linux", "windows"):
        top = f"Bili2NotebookLM-{plat}"
        with zipfile.ZipFile(release_dir / f"{top}.zip") as z:
            assert sorted(z.namelist()) == sorted(f"{top}/{f.name}" for f in (release_dir / plat).iterdir())
            for info in z.infolist():
                assert z.read(info) == (release_dir / plat / info.filename.split("/", 1)[1]).read_bytes()
                if not info.filename.isascii():
                    assert info.flag_bits & 0x800, "non-ASCII names must carry the UTF-8 flag"
            if plat == "macos":
                assert (z.getinfo(f"{top}/install.command").external_attr >> 16) & 0o111


@posix_only
@needs_head
def test_make_release_windows_encodings(release_dir):
    bat = (release_dir / "windows" / "install.bat").read_bytes()
    assert bat.isascii() and b"\r\n" in bat and not re.search(rb"(?<!\r)\n", bat), "install.bat: ASCII + CRLF only"
    txt = (release_dir / "windows" / "说明.txt").read_bytes()
    assert txt.startswith(b"\xef\xbb\xbf"), "UTF-8 BOM"
    assert b"\r\n" in txt and not re.search(rb"(?<!\r)\n", txt), "CRLF only"
    assert "整个文件夹".encode() in txt
    for d in ("macos", "linux"):
        raw = (release_dir / d / "说明.txt").read_bytes()
        assert not raw.startswith(b"\xef\xbb\xbf") and b"\r" not in raw
        raw.decode("utf-8")
    assert b"\r" not in (release_dir / "macos" / "install.command").read_bytes()
    win_readme = (release_dir / "windows" / "README.txt").read_bytes()
    assert win_readme.isascii() and not win_readme.startswith(b"\xef\xbb\xbf"), "English README: plain ASCII"
    assert b"\r\n" in win_readme and not re.search(rb"(?<!\r)\n", win_readme), "CRLF only"
    for d in ("macos", "linux"):
        raw = (release_dir / d / "README.txt").read_bytes()
        assert raw.isascii() and b"\r" not in raw


@posix_only
@needs_head
def test_make_release_english_readme_mirrors_the_chinese_one(release_dir):
    for d, needle in (("macos", "install.command"), ("linux", "--work-dir"), ("windows", "-WorkDir")):
        text = (release_dir / d / "README.txt").read_text(encoding="ascii")
        assert not _CJK_RE.findall(text) and "@REV@" not in text and "@" not in text
        assert re.search(r"source revision [0-9a-f]{7,}", text) and needle in text
        assert "BILI2NB_LANG" in text and "bili2nb setup" in text and "--uninstall" in text.replace("-Uninstall", "--uninstall")
    assert "WHOLE folder" in (release_dir / "macos" / "README.txt").read_text(encoding="utf-8")
    assert "WHOLE folder" in (release_dir / "windows" / "README.txt").read_text(encoding="utf-8")


@posix_only
@needs_head
def test_make_release_wrapper_content(release_dir):
    cmd = (release_dir / "macos" / "install.command").read_text(encoding="utf-8")
    assert cmd.startswith("#!/bin/sh\n")
    assert 'cd "$(dirname "$0")"' in cmd
    assert 'sh ./install.sh --source ./bili2nb-src.zip --offer-work-dir "$PWD" "$@"' in cmd
    bat = (release_dir / "windows" / "install.bat").read_text(encoding="utf-8")
    assert 'cd /d "%~dp0"' in bat
    assert '-File "%~dp0install.ps1"' in bat and '-Source "%~dp0bili2nb-src.zip"' in bat
    assert '-OfferWorkDir "%~dp0."' in bat and "%*" in bat and "pause" in bat
    # a trailing backslash before a closing quote would swallow the quote on the command line
    assert '\\"' not in bat
    for d in ("macos", "linux", "windows"):
        text = (release_dir / d / "说明.txt").read_text(encoding="utf-8-sig")
        assert "@REV@" not in text and re.search(r"源码版本 [0-9a-f]{7,}", text)
        assert "@" not in text, "no e-mail addresses in hand-out texts"
    assert "整个文件夹" in (release_dir / "macos" / "说明.txt").read_text(encoding="utf-8")
    assert "-WorkDir" in (release_dir / "windows" / "说明.txt").read_text(encoding="utf-8-sig")
    assert "--work-dir" in (release_dir / "linux" / "说明.txt").read_text(encoding="utf-8")


@posix_only
@needs_head
def test_make_release_replaces_only_its_three_folders(tmp_path):
    out = tmp_path / "release"
    (out / "macos").mkdir(parents=True)
    (out / "macos" / "stale.txt").write_text("old")
    (out / "keep.txt").write_text("keep")
    r = subprocess.run([SH, str(MAKE_RELEASE), "--out", str(out)], capture_output=True, text=True, encoding="utf-8", errors="replace",
                       timeout=120, check=False)
    assert r.returncode == 0, r.stderr
    assert not (out / "macos" / "stale.txt").exists() and (out / "keep.txt").read_text(encoding="utf-8") == "keep"
    assert "install.command" in r.stdout


@posix_only
@needs_head
@needs_offer_in_head
def test_generated_install_command_end_to_end_in_a_folder_with_spaces_and_chinese(sbx, release_dir, tmp_path):
    folder = tmp_path / "下载 的 安装包"
    shutil.copytree(release_dir / "macos", folder)
    _full_run_sandbox(sbx)
    sbx.uname("Darwin", "arm64")
    tty = tmp_path / "tty"
    tty.write_text("y\n")
    r = sbx.run("--yes", "--no-system-packages", env={"BILI2NB_TTY": str(tty)}, script=folder / "install.command",
                cwd=tmp_path)
    assert r.returncode in (0, 1), _out(r)   # the wrapper's final `read` hits EOF on stdin
    setup = next(ln for ln in sbx.calls().splitlines() if ln.startswith("bili2nb setup"))
    got = setup.removeprefix("bili2nb setup --work-dir ").removesuffix(" --no-login")
    assert Path(got).resolve() == folder.resolve()
    install = next(ln for ln in sbx.calls().splitlines() if ln.startswith("uv tool install"))
    assert "bili2nb-src.zip" in install


@posix_only
@needs_head
@needs_offer_in_head
def test_generated_install_command_n_keeps_everything_and_explains(sbx, release_dir, tmp_path):
    folder = tmp_path / "pkg"
    shutil.copytree(release_dir / "macos", folder)
    _full_run_sandbox(sbx)
    sbx.uname("Darwin", "arm64")
    tty = tmp_path / "tty"
    tty.write_text("n\n")
    r = sbx.run("--yes", "--no-system-packages", env={"BILI2NB_TTY": str(tty)}, script=folder / "install.command",
                cwd=tmp_path)
    assert "bili2nb setup --work-dir" not in sbx.calls()
    assert "整个文件夹" in r.stdout
