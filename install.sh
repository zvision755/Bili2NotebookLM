#!/bin/sh
# Bili2NotebookLM one-line installer for macOS and Linux (x86_64 and arm64/aarch64).
#
#   curl --proto '=https' --tlsv1.2 -fsSL \
#     https://raw.githubusercontent.com/zvision755/Bili2NotebookLM/<ref>/install.sh | sh
#   ... | sh -s -- --yes            # pass options when piping
#   sh install.sh --dry-run          # or download first, read it, then run it
#
# What it does (it prints this plan before touching anything; --dry-run stops there):
#   1. detect OS + CPU architecture (unsupported combinations stop with a clear message)
#   2. install `uv` with its official installer if it is missing   (https://astral.sh/uv)
#   3. install ffmpeg/ffprobe (+ a CJK font on Linux) if missing. Linux: with the system package manager
#      (may need sudo, so it asks first, or use --yes). macOS: with Homebrew if present, otherwise (or if
#      brew fails) it downloads signed static builds (ffmpeg.martin-riedl.de, pinned version, SHA-256
#      checked) into ~/.local/share/bili2nb/tools -- no Homebrew, no sudo, no PATH change.
#      --no-system-packages skips all of this.
#   4. `uv tool install` bili2nb + bili2notebooklm into an isolated environment managed by uv
#      (core only: convert, merge, artifacts. The OPTIONAL automatic-upload components, notebooklm-py
#      and Playwright, are added only with --with-upload)
#      (uv also provides the Python; no system Python and no git needed). Re-running upgrades.
#   5. make the commands available on PATH (`uv tool update-shell`) if needed
#   6. run `bili2nb doctor` and print the next step (`bili2nb setup`; you log in yourself)
#   7. only with --work-dir DIR: run `bili2nb setup --work-dir DIR --no-login` (records the work
#      directory, nothing else; shown in the plan, so the single confirmation covers it)
#
# It never logs in to Google, never reads credentials and sends no telemetry.
# Options: --yes --dry-run --no-system-packages --with-upload --ref REF --source PATH_OR_URL --python VER
#          --work-dir DIR --offer-work-dir DIR --uninstall --help   (see `sh install.sh --help`)
#          --insecure-source (off by default; local LAN testing of an http:// --source only)
# Exit codes: 0 ok | 1 declined/aborted | 2 bad usage | 3 not interactive and --yes is missing
#             10 unsupported platform | 11 permission (sudo) | 12 network | 13 install failed
#             14 installed, but `bili2nb doctor` reports problems
#             15 installed, but setting the work directory (--work-dir) failed
#             16 the downloaded ffmpeg archive failed its SHA-256 check (nothing was installed from it)

set -eu

REPO="zvision755/Bili2NotebookLM"
REF="${BILI2NB_REF:-main}"
SOURCE="${BILI2NB_SOURCE:-}"
PYVER="${BILI2NB_PYTHON:-3.12}"
UV_INSTALLER_URL="${BILI2NB_UV_INSTALLER_URL:-https://astral.sh/uv/install.sh}"
YES=0
DRY=0
NO_SYS=0
UNINSTALL=0
INSECURE=0
WITH_UPLOAD="${BILI2NB_WITH_UPLOAD:-0}"   # --with-upload: also install the OPTIONAL automatic-upload components
WORK_DIR=""     # --work-dir: record this folder as the bili2nb work directory after installing
OFFER_DIR=""    # --offer-work-dir: ask (before the plan) whether to use this folder as the work directory
TTY_DEV="${BILI2NB_TTY:-/dev/tty}"   # where questions are read from (override for tests only)
CHANGED=""      # what this run already changed (printed if a later step fails)

# Same single line as overrides.txt (a unit test keeps them identical). scenedetect hard-requires
# opencv-python, which would collide with opencv-python-headless (both own the cv2/ directory).
OVERRIDES_LINE="opencv-python; sys_platform == 'never'"

# Same candidates as src/bili2nb/media/pdf.py (TrueType CJK fonts ReportLab can embed).
CJK_FONT_PATHS="${BILI2NB_FONT_PATHS:-/usr/share/fonts/truetype/wqy/wqy-microhei.ttc
/usr/share/fonts/wqy-microhei/wqy-microhei.ttc
/usr/share/fonts/wenquanyi/wqy-microhei/wqy-microhei.ttc
/usr/share/fonts/truetype/wqy-microhei.ttc
/usr/share/fonts/truetype/droid/DroidSansFallbackFull.ttf}"

# ---- ffmpeg download (macOS only) ------------------------------------------------------------
# Static, Developer-ID-signed builds by Martin Riedl (https://ffmpeg.martin-riedl.de), GPLv3, native for
# each CPU (no Rosetta), minimum macOS 12. Exact release + SHA-256 of each archive are pinned here; the
# archive is verified BEFORE it is unpacked. When bumping: re-download, compare with the publisher's
# .sha256 file next to each zip, update version/build/hashes/sizes together.
FF_VERSION="9.0.2"
FF_HOST="ffmpeg.martin-riedl.de"
FF_BASE="https://$FF_HOST/download/macos"
TOOLS_DIR="${BILI2NB_TOOLS_DIR:-$HOME/.local/share/bili2nb/tools}"   # same rule as src/bili2nb/media/tools.py
# Test-only overrides of the pinned checksums (the sandboxed tests serve a tiny fake archive).
FF_TEST_SHA_FFMPEG="${BILI2NB_TEST_FFMPEG_SHA256:-}"
FF_TEST_SHA_FFPROBE="${BILI2NB_TEST_FFPROBE_SHA256:-}"
FF_NEED_DL=0     # 1 = the plan says: download ffmpeg/ffprobe into $TOOLS_DIR
FF_MISSING=0     # 1 = after this run ffmpeg/ffprobe are known to be missing (drives the final warning block)

TMPDIR_B2N=""
EXTRA_STEPS=""   # manual to-dos collected along the way, printed at the end
WARNINGS=0

say() { printf '%s\n' "$*"; }
warn() { WARNINGS=$((WARNINGS + 1)); printf 'WARNING: %s\n' "$*" >&2; }
die() { # die CODE STEP MESSAGE...
  code=$1; step=$2; shift 2
  printf '\nERROR [%s]: %s\n' "$step" "$*" >&2
  if [ -n "$CHANGED" ]; then
    printf '\nThis run had already changed (nothing else was touched):%s\n' "$CHANGED" >&2
    # shellcheck disable=SC2016  # the backticks are literal text for the user
    printf 'To roll back: `sh install.sh --uninstall` removes bili2nb; undo the other items by hand if you wish.\n' >&2
  fi
  exit "$code"
}
changed() { CHANGED="$CHANGED
  - $1"; }
have() { command -v "$1" >/dev/null 2>&1; }

# shellcheck disable=SC2329  # invoked through `trap cleanup EXIT`
cleanup() {
  if [ -n "$TMPDIR_B2N" ] && [ -d "$TMPDIR_B2N" ]; then rm -rf "$TMPDIR_B2N"; fi
}
trap cleanup EXIT
trap 'exit 130' INT TERM

usage() {
  cat <<'EOF'
Bili2NotebookLM installer (macOS / Linux, x86_64 / arm64)

Usage: sh install.sh [options]

  -y, --yes               do not ask before running system package installs (may use sudo)
      --dry-run           print the plan and exit; change nothing
      --no-system-packages  never install ffmpeg / fonts (no package manager, no ffmpeg download)
      --with-upload       also install the OPTIONAL automatic-upload components (notebooklm-py, Playwright;
                          env BILI2NB_WITH_UPLOAD=1). Default: core only (convert, merge, artifacts), no Google login needed.
      --ref REF           branch or tag to install (default: main; env BILI2NB_REF)
      --source SRC        install from a local directory/archive or an https archive URL
                          instead of GitHub (testing; env BILI2NB_SOURCE)
      --python VER        Python version uv should use (default: 3.12; env BILI2NB_PYTHON)
      --work-dir DIR      after installing, run `bili2nb setup --work-dir DIR --no-login`
                          (records the work directory; never logs in). Shown in the plan.
      --offer-work-dir DIR  used by the double-click wrappers: ask "use DIR as the work directory?"
                          before showing the plan (needs a terminal; shows the current one if set)
      --uninstall         remove the bili2nb command (keeps your work dir and Google login)
      --insecure-source   LOCAL TESTING ONLY: allow an http:// --source on a private/LAN address.
                          Real use always goes over https; this is off by default.
  -h, --help              show this help

Environment: BILI2NB_UV_INSTALLER_URL overrides the uv installer URL (https only).
             On macOS the ffmpeg download needs internet; if your network needs a proxy, turn it on in this
             terminal first (curl honours https_proxy / ALL_PROXY).
Re-running the installer upgrades an existing installation.
EOF
}

# ---- arguments -------------------------------------------------------------------------------
need_val() { [ "$2" -ge 2 ] || die 2 arguments "option $1 needs a value (see --help)"; }
while [ $# -gt 0 ]; do
  case "$1" in
    -y|--yes) YES=1 ;;
    --dry-run) DRY=1 ;;
    --no-system-packages) NO_SYS=1 ;;
    --with-upload) WITH_UPLOAD=1 ;;
    --uninstall) UNINSTALL=1 ;;
    --insecure-source) INSECURE=1 ;;
    --work-dir) need_val "$1" $#; WORK_DIR=$2; shift; [ -n "$WORK_DIR" ] || die 2 arguments "--work-dir needs a non-empty path" ;;
    --work-dir=*) WORK_DIR=${1#--work-dir=}; [ -n "$WORK_DIR" ] || die 2 arguments "--work-dir needs a non-empty path" ;;
    --offer-work-dir) need_val "$1" $#; OFFER_DIR=$2; shift; [ -n "$OFFER_DIR" ] || die 2 arguments "--offer-work-dir needs a non-empty path" ;;
    --offer-work-dir=*) OFFER_DIR=${1#--offer-work-dir=}; [ -n "$OFFER_DIR" ] || die 2 arguments "--offer-work-dir needs a non-empty path" ;;
    --ref) need_val "$1" $#; REF=$2; shift ;;
    --ref=*) REF=${1#--ref=} ;;
    --source) need_val "$1" $#; SOURCE=$2; shift ;;
    --source=*) SOURCE=${1#--source=} ;;
    --python) need_val "$1" $#; PYVER=$2; shift ;;
    --python=*) PYVER=${1#--python=} ;;
    -h|--help) usage; exit 0 ;;
    *) die 2 arguments "unknown option: $1 (see --help)" ;;
  esac
  shift
done

case "$REF" in ''|*[!A-Za-z0-9._/-]*|*..*|/*) die 2 arguments "invalid --ref '$REF' (letters, digits . _ - / only)" ;; esac
abs_path() { # abs_path PATH : absolute, no trailing slash (the directory need not exist yet)
  case "$1" in /*) p=$1 ;; *) p="$PWD/$1" ;; esac
  while [ "${#p}" -gt 1 ] && [ "${p%/}" != "$p" ]; do p=${p%/}; done
  printf '%s' "$p"
}
if [ -n "$WORK_DIR" ]; then WORK_DIR=$(abs_path "$WORK_DIR"); fi
if [ -n "$OFFER_DIR" ]; then OFFER_DIR=$(abs_path "$OFFER_DIR"); fi

case "$PYVER" in ''|*[!0-9.]*) die 2 arguments "invalid --python '$PYVER' (e.g. 3.12)" ;; esac
case "$UV_INSTALLER_URL" in https://*) : ;; *) die 2 arguments "BILI2NB_UV_INSTALLER_URL must start with https://" ;; esac

# ---- platform --------------------------------------------------------------------------------
detect_platform() {
  os_raw=$(uname -s 2>/dev/null || echo unknown)
  arch_raw=$(uname -m 2>/dev/null || echo unknown)
  case "$arch_raw" in
    x86_64|amd64) ARCH=x86_64 ;;
    arm64|aarch64) ARCH=arm64 ;;
    *) ARCH="" ;;
  esac
  case "$os_raw" in
    Darwin) OS=macos ;;
    Linux) OS=linux ;;
    MINGW*|MSYS*|CYGWIN*)
      die 10 platform "Windows detected ($os_raw). Use the PowerShell installer instead:
  irm https://raw.githubusercontent.com/$REPO/$REF/install.ps1 | iex" ;;
    *) die 10 platform "unsupported operating system '$os_raw'. Supported: macOS, Linux (and Windows via install.ps1).
Manual route: see 'Quick start' in https://github.com/$REPO#readme" ;;
  esac
  if [ -z "$ARCH" ]; then
    die 10 platform "unsupported CPU architecture '$arch_raw' on $os_raw. Supported: x86_64 and arm64/aarch64.
Some dependencies (e.g. opencv, curl_cffi, Playwright) publish no wheels for other CPUs."
  fi
  if [ "$OS" = linux ]; then
    if [ -f /etc/alpine-release ] || { have ldd && ldd --version 2>&1 | grep -qi musl; }; then
      die 10 platform "musl-based Linux (e.g. Alpine) is not supported: the dependencies need glibc (manylinux) wheels.
Use a glibc distribution (Debian, Ubuntu, Fedora, Arch, openSUSE ...)."
    fi
    PRETTY=Linux
    if [ -r /etc/os-release ]; then
      # shellcheck disable=SC1091
      PRETTY=$( . /etc/os-release 2>/dev/null; printf '%s' "${PRETTY_NAME:-Linux}" )
    fi
  else
    PRETTY="macOS $(sw_vers -productVersion 2>/dev/null || echo '')"
    if [ "$ARCH" = x86_64 ] && [ "$(sysctl -n hw.optional.arm64 2>/dev/null || echo 0)" = 1 ]; then
      warn "this shell runs under Rosetta on an Apple Silicon Mac; installing the x86_64 build."
    fi
  fi
}

# ---- helpers: package manager, privileges, download -------------------------------------------
pkg_manager() {
  for pm in apt-get dnf yum pacman zypper; do
    if have "$pm"; then printf '%s' "$pm"; return 0; fi
  done
  return 1
}

priv_prefix() { # prints "" (root), "sudo " or returns 1 (no way to elevate)
  if [ "$(id -u)" = 0 ]; then printf ''; return 0; fi
  if have sudo; then printf 'sudo '; return 0; fi
  return 1
}

font_present() {
  for f in $CJK_FONT_PATHS; do [ -e "$f" ] && return 0; done
  return 1
}

fetch() { # fetch URL OUTFILE   (https only, TLS >= 1.2)
  if have curl; then
    curl --proto '=https' --tlsv1.2 -fsSL --retry 2 "$1" -o "$2"
  elif have wget; then
    wget --https-only --secure-protocol=TLSv1_2 -q -O "$2" "$1"
  else
    return 127
  fi
}

private_tools_ok() { [ -x "$TOOLS_DIR/ffmpeg" ] && [ -x "$TOOLS_DIR/ffprobe" ]; }

ff_pins() { # per-CPU pinned build: FF_BUILD, FF_SHA_FFMPEG, FF_SHA_FFPROBE, FF_MB (download size of both zips)
  case "$ARCH" in
    arm64)
      FF_BUILD="1789931890_$FF_VERSION"; FF_MB=57
      FF_SHA_FFMPEG=c8ed4c4e6978a03c485edbfe4e0a5dc2380f8a30bba5150531b31b094492d924
      FF_SHA_FFPROBE=fcbe839537485eaee7a7a8bc5cbc0f90d53617e80943e8a5b2e31cb851197ea6 ;;
    *)
      FF_BUILD="1789931006_$FF_VERSION"; FF_MB=68
      FF_SHA_FFMPEG=7c6b4125b191cbf773832dc51f424cf2b6bb7da43007d1e066f95909e47cacd4
      FF_SHA_FFPROBE=2322438ed2f6319a691291b247d09c69dcaa3a982460d1f269a7e1af335cfdfd ;;
  esac
  FF_ARCH_DIR=$ARCH; [ "$ARCH" = x86_64 ] && FF_ARCH_DIR=amd64
  [ -z "$FF_TEST_SHA_FFMPEG" ] || FF_SHA_FFMPEG=$FF_TEST_SHA_FFMPEG
  [ -z "$FF_TEST_SHA_FFPROBE" ] || FF_SHA_FFPROBE=$FF_TEST_SHA_FFPROBE
}

find_uv() {
  if have uv; then return 0; fi
  for d in "${UV_INSTALL_DIR:-}" "${XDG_BIN_HOME:-}" "$HOME/.local/bin" "$HOME/.cargo/bin"; do
    if [ -n "$d" ] && [ -x "$d/uv" ]; then PATH="$d:$PATH"; export PATH; return 0; fi
  done
  return 1
}

# ---- source specification --------------------------------------------------------------------
resolve_source() {
  if [ -z "$SOURCE" ]; then
    SRC_DESC="https://github.com/$REPO/archive/$REF.tar.gz (ref: $REF)"
    SRC_SPEC="bili2nb @ https://github.com/$REPO/archive/$REF.tar.gz"
    return 0
  fi
  case "$SOURCE" in
    https://*) SRC_DESC="$SOURCE"; SRC_SPEC="bili2nb @ $SOURCE" ;;
    http://*)
      if [ "$INSECURE" != 1 ]; then
        die 2 arguments "--source URLs must use https:// (got '$SOURCE').
For a LAN test server only, add --insecure-source (never use it for real installs)."
      fi
      host=${SOURCE#http://}; host=${host%%/*}; host=${host%%:*}
      case "$host" in
        localhost|127.*|10.*|192.168.*|169.254.*|172.1[6-9].*|172.2[0-9].*|172.3[0-1].*|*.local|*.lan) : ;;
        *.*) die 2 arguments "--insecure-source only allows private/LAN hosts, not '$host'." ;;
        *) : ;;
      esac
      SRC_SPEC="bili2nb @ $SOURCE"
      SRC_DESC="$SOURCE   !! INSECURE http:// source (local testing only) !!" ;;
    ftp://*|file://*) die 2 arguments "--source URLs must use https:// (got '$SOURCE')" ;;
    *)
      if [ -d "$SOURCE" ]; then
        SRC_SPEC=$(cd "$SOURCE" && pwd)
      elif [ -f "$SOURCE" ]; then
        SRC_SPEC="$(cd "$(dirname "$SOURCE")" && pwd)/$(basename "$SOURCE")"
      else
        die 2 arguments "--source '$SOURCE' is neither an existing path nor an https:// URL"
      fi
      SRC_DESC="local $SRC_SPEC" ;;
  esac
}

# The upload components are an optional extra of the same package: `bili2nb[upload] @ URL` or `<path>[upload]`.
add_upload_extra() {
  [ "$WITH_UPLOAD" = 1 ] || return 0
  case "$SRC_SPEC" in
    "bili2nb @ "*) SRC_SPEC="bili2nb[upload] @ ${SRC_SPEC#bili2nb @ }" ;;
    *) SRC_SPEC="${SRC_SPEC}[upload]" ;;
  esac
}

# ---- uninstall -------------------------------------------------------------------------------
remove_tools_dir() {
  [ -d "$TOOLS_DIR" ] || return 0
  case "$TOOLS_DIR" in ""|/|"$HOME") die 13 uninstall "refusing to remove '$TOOLS_DIR'" ;; esac
  rm -rf "$TOOLS_DIR" || die 13 uninstall "could not remove $TOOLS_DIR; delete it by hand."
  say "Removed the private tools folder: $TOOLS_DIR (the ffmpeg this installer downloaded)."
}

do_uninstall() {
  if [ -n "$WORK_DIR$OFFER_DIR" ]; then say "(Note: the work-directory options are ignored with --uninstall.)"; fi
  say "Plan: uninstall the 'bili2nb' tool (removes the bili2nb and bili2notebooklm commands)."
  say "      Your work directory, jobs database and Google login state are NOT touched."
  if [ -d "$TOOLS_DIR" ]; then
    say "      Also removes bili2nb's private tools folder (the ffmpeg this installer downloaded): $TOOLS_DIR"
  fi
  if [ "$DRY" = 1 ]; then say "Dry run: nothing was changed."; exit 0; fi
  if ! find_uv; then
    say "uv is not installed, so there is no uv-managed bili2nb to remove. Nothing to do."
  elif uv tool list 2>/dev/null | grep -q '^bili2nb '; then
    uv tool uninstall bili2nb || die 13 uninstall "'uv tool uninstall bili2nb' failed; run it by hand to see why."
    say "Removed bili2nb."
  else
    say "bili2nb is not installed as a uv tool. Nothing to do."
  fi
  remove_tools_dir
  cat <<'EOF'

Left in place on purpose (delete by hand only if you want them gone):
  - work directory + jobs database:   `bili2nb doctor` (before uninstalling) shows its path;
                                       macOS: ~/Library/Application Support/Bili2NotebookLM,
                                       Linux: ~/.local/share/Bili2NotebookLM (or $XDG_DATA_HOME)
  - Google login state (cookies):     ~/.notebooklm     (revoke access in your Google account too)
  - uv itself:                        `rm -f ~/.local/bin/uv ~/.local/bin/uvx` and `uv cache clean`
  - ffmpeg installed by Homebrew / fonts: remove with your package manager
  - the PATH lines `uv tool update-shell` added to your shell profile
EOF
  exit 0
}

# ---- work directory (optional) ---------------------------------------------------------------
# Same location rules as src/bili2nb/config.py: $BILI2NB_HOME, else the per-OS default directory.
config_json_path() {
  if [ -n "${BILI2NB_HOME:-}" ]; then printf '%s/config.json' "$BILI2NB_HOME"
  elif [ "$OS" = macos ]; then printf '%s/Library/Application Support/Bili2NotebookLM/config.json' "$HOME"
  else printf '%s/bili2notebook/config.json' "${XDG_DATA_HOME:-$HOME/.local/share}"; fi
}

current_work_dir() { # prints the work dir saved by an earlier `bili2nb setup`, or nothing
  f=$(config_json_path)
  [ -f "$f" ] || return 0
  sed -n 's/.*"work_dir"[[:space:]]*:[[:space:]]*"\([^"]*\)".*/\1/p' "$f" | head -n 1
}

# Language of the work-directory question: BILI2NB_LANG (en|zh*) if set, else LC_ALL > LC_MESSAGES > LANG
# (zh* -> Chinese), else on macOS the first AppleLanguages entry (Terminal often leaves LANG unset).
# Everything else in this installer is English in both languages.
use_zh() {
  case "${BILI2NB_LANG:-}" in
    [zZ][hH]*) return 0 ;;
    [eE][nN]*) return 1 ;;
  esac
  lang_v=""
  for lang_c in "${LC_ALL:-}" "${LC_MESSAGES:-}" "${LANG:-}"; do
    if [ -n "$lang_c" ]; then lang_v=$lang_c; break; fi
  done
  case "$lang_v" in
    ""|C|POSIX|C.*)
      if [ "$(uname -s 2>/dev/null)" = Darwin ]; then
        lang_v=$(defaults read -g AppleLanguages 2>/dev/null | sed -n 's/^[[:space:](]*"\{0,1\}\([A-Za-z-]*\).*/\1/p' | sed -n '/./{p;q;}')
      fi ;;
  esac
  case "$lang_v" in [zZ][hH]*) return 0 ;; esac
  return 1
}
# L 'zh text' 'en text' -> the one for the chosen language
L() { if use_zh; then printf '%s' "$1"; else printf '%s' "$2"; fi; }

# Used by the double-click wrapper: ask whether the wrapper's own folder should be the work dir.
offer_work_dir() {
  [ -n "$OFFER_DIR" ] && [ -z "$WORK_DIR" ] || return 0
  cur=$(current_work_dir)
  if [ "$DRY" = 1 ]; then
    OFFER_NOTE="dry run: would ask whether to use $OFFER_DIR as the work directory (not asked now)"
    return 0
  fi
  if [ -n "$cur" ] && [ "$cur" = "$OFFER_DIR" ]; then
    say "$(L "本文件夹已经是当前工作目录，无需更改。" "This folder is already the current work directory; nothing to change.")"; return 0
  fi
  if ! ( : <"$TTY_DEV" ) 2>/dev/null; then
    say "$(L "（没有终端可以提问：工作目录保持不变。需要时运行 bili2nb setup。）" "(No terminal to ask on: the work directory stays as it is. Run bili2nb setup to change it.)")"; return 0
  fi
  say ""
  if [ -n "$cur" ]; then
    say "$(L "当前已设置的工作目录：$cur（回答 N 会保持它不变）" "Current work directory: $cur (answering N keeps it unchanged)")"
  fi
  # shellcheck disable=SC2059  # the format is one of two fixed strings
  printf "$(L '把本文件夹 %s 设为工作目录吗？[y/N] ' 'Use this folder, %s, as the work directory? [y/N] ')" "$OFFER_DIR"
  ans=""
  read -r ans <"$TTY_DEV" || ans=""
  case "$ans" in
    y|Y|yes|YES) WORK_DIR=$OFFER_DIR ;;
    *) say "$(L "不设置工作目录：安装后保持现状（没设置过就用系统默认位置）。" "Work directory not set: it stays as it is after the install (the system default if you never set one).")"
       say "$(L "想把工作目录放到别处：把【整个文件夹】（不能只拿 install.command 或 install.sh，它们需要旁边的" "To keep it somewhere else: move the WHOLE folder (not just install.command or install.sh, which need")"
       say "$(L "安装脚本和 bili2nb-src.zip）移到想要的位置，再双击一次；或者安装后运行：bili2nb setup" "the install script and bili2nb-src.zip next to them) to where you want it and double-click again; or run after installing: bili2nb setup")" ;;
  esac
  say ""
}

# ---- plan ------------------------------------------------------------------------------------
plan_and_detect() {
  UV_NEEDED=0; FFMPEG_NEEDED=0; FONT_NEEDED=0; SYS_CMDS=""; PRIV_ERR=""
  PM=""; PRIV=""; FF_DESC=""; FONT_DESC=""
  if find_uv; then UV_DESC="found: $(command -v uv) ($(uv --version 2>/dev/null))"
  else UV_NEEDED=1; UV_DESC="will download and run the official installer $UV_INSTALLER_URL"; fi

  if have ffmpeg && have ffprobe; then FF_DESC="found: $(command -v ffmpeg)"
  elif [ "$OS" = macos ] && private_tools_ok; then FF_DESC="found in bili2nb's private tools folder: $TOOLS_DIR"
  else FFMPEG_NEEDED=1; fi
  if [ "$OS" = linux ]; then
    if font_present; then FONT_DESC="found"; else FONT_NEEDED=1; fi
  fi

  if [ "$NO_SYS" = 1 ]; then
    if [ "$FFMPEG_NEEDED" = 1 ]; then
      FF_DESC="MISSING, skipped (--no-system-packages): install ffmpeg yourself"
      FF_MISSING=1
      if [ "$OS" = macos ]; then
        EXTRA_STEPS="$EXTRA_STEPS
  - install ffmpeg: re-run this installer WITHOUT --no-system-packages (it downloads ffmpeg for you), or: brew install ffmpeg"
      else
        EXTRA_STEPS="$EXTRA_STEPS
  - install ffmpeg (with ffprobe) yourself (Debian/Ubuntu: apt install ffmpeg)"
      fi
    fi
    if [ "$FONT_NEEDED" = 1 ]; then
      FONT_DESC="MISSING, skipped (--no-system-packages)"
      EXTRA_STEPS="$EXTRA_STEPS
  - install a CJK TrueType font (e.g. fonts-wqy-microhei) so PDF covers can embed Chinese"
    fi
    [ -n "$FF_DESC" ] || FF_DESC="ok"
    [ -n "$FONT_DESC" ] || FONT_DESC="ok"
    FFMPEG_NEEDED=0; FONT_NEEDED=0
    return 0
  fi

  if [ "$FFMPEG_NEEDED" = 1 ] || [ "$FONT_NEEDED" = 1 ]; then
    if [ "$OS" = macos ]; then
      BREW=""
      # BILI2NB_BREW_PATHS: test-only override of the fallback locations (the sandboxed tests must never reach a real brew)
      for b in "$(command -v brew 2>/dev/null || true)" ${BILI2NB_BREW_PATHS-/opt/homebrew/bin/brew /usr/local/bin/brew}; do
        if [ -n "$b" ] && [ -x "$b" ]; then BREW=$b; break; fi
      done
      ff_pins
      FF_NEED_DL=1
      FFMPEG_NEEDED=0
      DL_DESC="download ffmpeg + ffprobe $FF_VERSION (static, signed builds by Martin Riedl, GPLv3) from https://$FF_HOST
                 (about $FF_MB MB), SHA-256 checked, into $TOOLS_DIR
                 (user-level; no sudo; not added to PATH). If your network needs a proxy, turn it on in this
                 terminal first (curl honours https_proxy)."
      if [ -n "$BREW" ]; then
        SYS_CMDS="$BREW install ffmpeg"
        FF_DESC="MISSING: will first run \`$SYS_CMDS\` (no sudo needed);
                 if that fails, will $DL_DESC"
      else
        FF_DESC="MISSING (Homebrew not needed): will $DL_DESC"
      fi
    else
      if PM=$(pkg_manager); then
        if PRIV=$(priv_prefix); then
          linux_cmds
          [ "$FFMPEG_NEEDED" = 1 ] && FF_DESC="MISSING: will install via $PM${PRIV:+ (needs sudo)}"
          [ "$FONT_NEEDED" = 1 ] && FONT_DESC="MISSING: will try to install a CJK font via $PM"
        else
          FFMPEG_NEEDED=0; FONT_NEEDED=0; FF_MISSING=1
          FF_DESC="MISSING; cannot elevate (not root and no sudo available)"
          PRIV_ERR="ffmpeg/a CJK font must be installed with $PM, which needs root, and sudo is not available.
Ask an administrator, or run this installer as root, or pass --no-system-packages to skip these
packages (then install ffmpeg + a CJK font such as wqy-microhei yourself). Nothing was changed."
          EXTRA_STEPS="$EXTRA_STEPS
  - as root install: ffmpeg (and a CJK font such as wqy-microhei) with $PM"
        fi
      else
        FFMPEG_NEEDED=0; FONT_NEEDED=0; FF_MISSING=1
        FF_DESC="MISSING and no supported package manager (apt/dnf/yum/pacman/zypper) was found"
        EXTRA_STEPS="$EXTRA_STEPS
  - install ffmpeg (with ffprobe) manually, e.g. a static build from https://johnvansickle.com/ffmpeg/
  - install a CJK TrueType font such as WenQuanYi Micro Hei (wqy-microhei.ttc) so PDF covers embed Chinese"
      fi
    fi
  fi
  [ -n "$FF_DESC" ] || FF_DESC="ok"
  [ -n "$FONT_DESC" ] || FONT_DESC="ok"
}

# Fill SYS_CMDS (newline separated shell commands) for the detected Linux package manager.
linux_cmds() {
  SYS_CMDS=""
  case "$PM" in
    apt-get)
      pk=""; [ "$FFMPEG_NEEDED" = 1 ] && pk="ffmpeg"; [ "$FONT_NEEDED" = 1 ] && pk="$pk fonts-wqy-microhei"
      SYS_CMDS="${PRIV}apt-get update
${PRIV}apt-get install -y $pk" ;;
    dnf|yum)
      # Fedora: ffmpeg-free (full ffmpeg needs RPM Fusion). RHEL-likes need EPEL/RPM Fusion; failures are non-fatal.
      pk=""; [ "$FFMPEG_NEEDED" = 1 ] && pk="ffmpeg-free"; [ "$FONT_NEEDED" = 1 ] && pk="$pk wqy-microhei-fonts"
      SYS_CMDS="${PRIV}$PM install -y $pk" ;;
    pacman)
      pk=""; [ "$FFMPEG_NEEDED" = 1 ] && pk="ffmpeg"; [ "$FONT_NEEDED" = 1 ] && pk="$pk wqy-microhei"
      SYS_CMDS="${PRIV}pacman -S --needed --noconfirm $pk" ;;
    zypper)
      pk=""; [ "$FFMPEG_NEEDED" = 1 ] && pk="ffmpeg"; [ "$FONT_NEEDED" = 1 ] && pk="$pk wqy-microhei-fonts"
      SYS_CMDS="${PRIV}zypper --non-interactive install $pk" ;;
  esac
}

print_plan() {
  say "Bili2NotebookLM installer"
  say "  platform : $PRETTY ($OS $ARCH)"
  say "  source   : $SRC_DESC"
  say "  python   : $PYVER (downloaded and managed by uv if needed; your system Python is not used)"
  say ""
  say "Plan:"
  say "  1. uv        : $UV_DESC"
  say "  2. ffmpeg    : $FF_DESC"
  if [ "$OS" = linux ]; then say "  3. CJK font  : $FONT_DESC"; fi
  say "  4. bili2nb   : uv tool install --force --python $PYVER --overrides <temp file> '$SRC_SPEC'"
  say "                 (isolated environment; gives the commands bili2nb and bili2notebooklm)"
  if [ "$WITH_UPLOAD" = 1 ]; then
    say "                 + the OPTIONAL automatic-upload components (notebooklm-py, Playwright), as requested by --with-upload"
  else
    say "                 core only (convert, merge, artifacts): no Google login needed. Add the optional automatic upload"
    say "                 later by re-running this installer with --with-upload"
  fi
  say "  5. PATH      : if the uv tool bin dir is not on PATH, run \`uv tool update-shell\`"
  say "                 (appends a PATH line to your shell startup file, e.g. ~/.zshenv, ~/.bashrc or ~/.profile)"
  say "  6. check     : run \`bili2nb doctor\`; you then run \`bili2nb setup\` yourself"
  if [ -n "$WORK_DIR" ]; then
    say "  7. work dir  : run \`bili2nb setup --work-dir '$WORK_DIR' --no-login\` (records the folder only; no login)"
  elif [ -n "${OFFER_NOTE:-}" ]; then
    say "  7. work dir  : $OFFER_NOTE"
  fi
  say ""
  say "Only user-level locations are modified (uv's tool dir, ~/.local/bin, maybe a shell startup file);"
  if [ -n "$WORK_DIR" ]; then
    say "sudo is used only for the system package step above. Your jobs database and Google login state"
    say "are never touched; the work directory setting changes only in step 7."
  else
    say "sudo is used only for the system package step above. Your work directory, jobs database and"
    say "Google login state are never touched."
  fi
  if [ -n "$SYS_CMDS" ]; then
    say ""
    say "System package commands that will run (step 2/3):"
    printf '%s\n' "$SYS_CMDS" | sed 's/^/    /'
  fi
  say ""
}

confirm_plan() {
  [ "$YES" = 1 ] && return 0
  if ( : </dev/tty ) 2>/dev/null; then
    printf 'Proceed with the plan above? [y/N] ' >/dev/tty
    ans=""
    read -r ans </dev/tty || ans=""
    case "$ans" in
      y|Y|yes|YES) return 0 ;;
      *) say "Declined. Nothing was changed."
         say "(Add --no-system-packages to skip only the ffmpeg/font step, or --dry-run to just see the plan.)"
         exit 1 ;;
    esac
  fi
  die 3 confirmation "there is no terminal to ask for confirmation on.
Re-run with --yes to approve the plan above (add --no-system-packages to skip system packages),
or --dry-run to only look at it. Nothing was changed."
}

# ---- execution -------------------------------------------------------------------------------
# fetch_resume URL OUTFILE [resume]: the ffmpeg host sometimes drops the connection mid-file, so keep
# resuming (curl -C -) a few times. https only, TLS >= 1.2.
fetch_resume() {
  fr_n=0
  while [ "$fr_n" -lt 8 ]; do
    if have curl; then
      if [ "${3:-}" = resume ]; then
        curl --proto '=https' --tlsv1.2 -fsSL --retry 2 -C - "$1" -o "$2" && return 0
      else
        curl --proto '=https' --tlsv1.2 -fsSL --retry 2 "$1" -o "$2" && return 0
      fi
    else
      return 127
    fi
    fr_n=$((fr_n + 1))
  done
  return 1
}

sha256_of() { shasum -a 256 "$1" 2>/dev/null | cut -d' ' -f1; }

# Download one archive and verify it against the pinned checksum. Returns 0 ok, 1 network failure;
# a checksum mismatch (after one fresh retry) is a hard error (exit 16).
ff_fetch_verified() { # ff_fetch_verified NAME EXPECTED_SHA OUTFILE
  ffv_url="$FF_BASE/$FF_ARCH_DIR/$FF_BUILD/$1.zip"
  say "    downloading $ffv_url"
  rm -f "$3"
  fetch_resume "$ffv_url" "$3" resume || return 1
  ffv_got=$(sha256_of "$3")
  if [ "$ffv_got" != "$2" ]; then
    rm -f "$3"
    fetch_resume "$ffv_url" "$3" || return 1   # one fresh try: a resumed transfer can glue a bad file
    ffv_got=$(sha256_of "$3")
  fi
  if [ "$ffv_got" != "$2" ]; then
    die 16 ffmpeg-checksum "the downloaded $1 archive does not match its pinned SHA-256 and was NOT unpacked or used.
  expected: $2
  got:      ${ffv_got:-(could not compute)}
Nothing was installed from it. This can mean a damaged download (try again) or a changed/tampered file.
Install ffmpeg another way if it keeps failing (e.g. brew install ffmpeg)."
  fi
  return 0
}

# macOS: download ffmpeg + ffprobe into the private tools folder. Network failure is not fatal for
# the install (the final message says bili2nb is not ready); a checksum mismatch is (exit 16).
install_ffmpeg_download() {
  [ "$FF_NEED_DL" = 1 ] || return 0
  if { have ffmpeg && have ffprobe; } || private_tools_ok; then return 0; fi   # brew (or a rerun) already did it
  say "==> Downloading ffmpeg + ffprobe $FF_VERSION from $FF_HOST (about $FF_MB MB)"
  TMPDIR_B2N=${TMPDIR_B2N:-$(mktemp -d)}
  ff_stage="$TMPDIR_B2N/ffmpeg-stage"
  mkdir -p "$ff_stage/unpack"
  for ff_t in ffmpeg ffprobe; do
    if [ "$ff_t" = ffmpeg ]; then ff_sha=$FF_SHA_FFMPEG; else ff_sha=$FF_SHA_FFPROBE; fi
    if ! ff_fetch_verified "$ff_t" "$ff_sha" "$ff_stage/$ff_t.zip"; then
      warn "could not download $ff_t from $FF_HOST (network, proxy or the site is down). Nothing was installed."
      FF_MISSING=1
      EXTRA_STEPS="$EXTRA_STEPS
  - ffmpeg could not be downloaded: check your internet (turn your proxy on in this terminal if you need one), then run this installer again"
      return 0
    fi
  done
  for ff_t in ffmpeg ffprobe; do   # only now, with both archives verified, is anything unpacked
    if ! unzip -q -o "$ff_stage/$ff_t.zip" "$ff_t" -d "$ff_stage/unpack" 2>/dev/null || [ ! -f "$ff_stage/unpack/$ff_t" ]; then
      warn "the $ff_t archive did not contain a '$ff_t' file. Nothing was installed."
      FF_MISSING=1
      EXTRA_STEPS="$EXTRA_STEPS
  - ffmpeg could not be unpacked; run this installer again, or: brew install ffmpeg"
      return 0
    fi
    chmod 755 "$ff_stage/unpack/$ff_t"
    if ! "$ff_stage/unpack/$ff_t" -version >/dev/null 2>&1; then
      warn "the downloaded $ff_t does not run on this Mac (macOS too old? the build needs macOS 12 or newer). Nothing was installed."
      FF_MISSING=1
      EXTRA_STEPS="$EXTRA_STEPS
  - the downloaded ffmpeg does not run here; try: brew install ffmpeg"
      return 0
    fi
  done
  mkdir -p "$(dirname "$TOOLS_DIR")"
  ff_new="$TOOLS_DIR.new.$$"
  rm -rf "$ff_new"
  mkdir "$ff_new"
  cp "$ff_stage/unpack/ffmpeg" "$ff_stage/unpack/ffprobe" "$ff_new/"
  printf '%s\n' "ffmpeg $FF_VERSION (static build from $FF_HOST, installed by bili2nb install.sh)" > "$ff_new/SOURCE.txt"
  [ ! -d "$TOOLS_DIR" ] || rm -rf "$TOOLS_DIR"
  mv "$ff_new" "$TOOLS_DIR" || die 13 ffmpeg "could not move the verified ffmpeg into $TOOLS_DIR."
  changed "ffmpeg + ffprobe $FF_VERSION downloaded to $TOOLS_DIR (remove: sh install.sh --uninstall)"
  say "    installed: $TOOLS_DIR/ffmpeg and $TOOLS_DIR/ffprobe (checked with -version)"
}

install_system_packages() {
  [ -n "$SYS_CMDS" ] || return 0
  say "==> Installing system packages"
  if [ "$OS" = macos ]; then
    # shellcheck disable=SC2086
    if $SYS_CMDS; then
      changed "ffmpeg installed with Homebrew (remove: brew uninstall ffmpeg)"
      PATH="$(dirname "$BREW"):$PATH"; export PATH
    else
      warn "'$SYS_CMDS' failed; falling back to downloading ffmpeg directly."
    fi
    return 0
  fi
  if printf '%s\n' "$SYS_CMDS" | while IFS= read -r line; do
    say "    \$ $line"
    case "$line" in
      *"apt-get update"*) # a flaky third-party repo must not block the install step
        # shellcheck disable=SC2086
        $line || printf 'WARNING: apt-get update failed; continuing\n' >&2
        continue ;;
    esac
    # shellcheck disable=SC2086
    $line || exit 7
  done; then
    changed "system packages installed with $PM (ffmpeg and/or a CJK font; remove with $PM)"
  else
    warn "the system package command failed (see output above)."
    EXTRA_STEPS="$EXTRA_STEPS
  - install ffmpeg (with ffprobe) and a CJK font (wqy-microhei) with your package manager ($PM)
    (on Fedora/RHEL the full ffmpeg may come from RPM Fusion/EPEL; on openSUSE from Packman)"
  fi
}

install_uv() {
  [ "$UV_NEEDED" = 1 ] || return 0
  say "==> Installing uv (official installer: $UV_INSTALLER_URL)"
  TMPDIR_B2N=${TMPDIR_B2N:-$(mktemp -d)}
  fetch "$UV_INSTALLER_URL" "$TMPDIR_B2N/uv-install.sh" || die 12 uv \
    "could not download the uv installer from $UV_INSTALLER_URL.
Check your internet/proxy settings, or install uv by hand (https://docs.astral.sh/uv/) and re-run."
  # The uv installer would edit shell profiles itself; we do that in one place (step 5) instead.
  UV_NO_MODIFY_PATH=1 sh "$TMPDIR_B2N/uv-install.sh" || die 13 uv \
    "the uv installer failed (output above). Install uv by hand (https://docs.astral.sh/uv/) and re-run."
  find_uv || die 13 uv "uv was installed but could not be found on PATH. Open a new terminal and re-run this installer."
  changed "uv installed in $(dirname "$(command -v uv)") (remove: delete the uv and uvx files there)"
}

install_tool() {
  say "==> Installing bili2nb with uv"
  TMPDIR_B2N=${TMPDIR_B2N:-$(mktemp -d)}
  printf '%s\n' "$OVERRIDES_LINE" > "$TMPDIR_B2N/overrides.txt"
  if uv tool list 2>/dev/null | grep -q '^bili2nb '; then
    say "    existing installation found: $(uv tool list 2>/dev/null | grep '^bili2nb ') -> upgrading/reinstalling"
  fi
  uv tool install --force --refresh --python "$PYVER" --overrides "$TMPDIR_B2N/overrides.txt" "$SRC_SPEC" || die 13 install \
    "'uv tool install' failed (output above).
Likely causes: no network / proxy blocking github.com, pypi.org or the Python download; a dependency without a
wheel for this platform; a wrong --ref/--source. Manual route: git clone the repo and run
  uv tool install . --overrides overrides.txt"
  changed "bili2nb installed with uv (remove: uv tool uninstall bili2nb)"
}

ensure_path() {
  BIN_DIR=$(uv tool dir --bin 2>/dev/null) || die 13 path "could not ask uv for its tool bin directory."
  case ":$PATH:" in
    *":$BIN_DIR:"*) PATH_OK=1 ;;
    *)
      PATH_OK=0
      say "==> $BIN_DIR is not on your PATH; running \`uv tool update-shell\` (edits your shell profile)"
      if uv tool update-shell; then
        changed "PATH line added to a shell startup file by \`uv tool update-shell\` (delete the '# uv' lines to undo)"
      else
        warn "'uv tool update-shell' failed. Add $BIN_DIR to your PATH manually."
      fi
      PATH="$BIN_DIR:$PATH"; export PATH ;;
  esac
  have bili2nb || die 13 path "bili2nb was installed but is not found in $BIN_DIR."
}

# The loud last block: bili2nb is installed but cannot work yet. Bilingual (same language rule as the
# work-directory question); it is the LAST thing printed so a double-click window ends on it.
print_not_ready_block() {
  say ""
  say "=============================================================================="
  say "$(L '!!  bili2nb 还【没有】准备好，现在还不能用。' '!!  bili2nb is NOT ready yet: it cannot work for now.')"
  say ""
  if [ "$FF_MISSING" = 1 ]; then
    say "$(L '缺少：ffmpeg 和 ffprobe（用来处理音频，没有它们任何命令都会失败）。' 'Missing: ffmpeg and ffprobe (needed to prepare the audio; every command fails without them).')"
    say "$(L '下一步：' 'Next step:')"
    if [ "$OS" = macos ]; then
      say "$(L '  1) 确认电脑能上网（需要代理的话，先在本终端里开好代理）；' '  1) Make sure this Mac is online (if you need a proxy, turn it on in this terminal first);')"
      say "$(L '  2) 重新双击 install.command（或运行 sh install.sh），它会自动下载 ffmpeg，不需要 Homebrew；' '  2) Double-click install.command again (or run sh install.sh): it downloads ffmpeg for you, no Homebrew needed;')"
      say "$(L '  3) 或者自己装：brew install ffmpeg。' '  3) Or install it yourself: brew install ffmpeg.')"
    else
      say "$(L '  用系统包管理器安装 ffmpeg（例如 sudo apt install ffmpeg），然后重新运行 sh install.sh。' '  Install ffmpeg with your package manager (e.g. sudo apt install ffmpeg), then run sh install.sh again.')"
    fi
  else
    say "$(L '原因：安装后的自检 bili2nb doctor 报告了问题（见上面的 [FAIL] 行）。' 'Reason: the post-install check, bili2nb doctor, reported problems (see the [FAIL] lines above).')"
    say "$(L '下一步：按 [FAIL] 行的提示修复，再运行 bili2nb doctor 确认全部通过。' 'Next step: fix what the [FAIL] lines say, then run bili2nb doctor again until it passes.')"
  fi
  say "=============================================================================="
}

# ---- main ------------------------------------------------------------------------------------
detect_platform
if [ "$UNINSTALL" = 1 ]; then do_uninstall; fi
resolve_source
add_upload_extra
offer_work_dir
plan_and_detect
print_plan
if [ "$DRY" = 1 ]; then
  if [ -n "$PRIV_ERR" ]; then say "Note: a real run would stop here: $PRIV_ERR"; fi
  say "Dry run: nothing was changed."; exit 0
fi
if [ -n "$PRIV_ERR" ]; then die 11 permission "$PRIV_ERR"; fi
confirm_plan

install_system_packages
if [ "$OS" = macos ]; then install_ffmpeg_download; fi
install_uv
install_tool
ensure_path

say ""
say "==> Checking the installation: bili2nb doctor"
DOCTOR_RC=0
bili2nb doctor || DOCTOR_RC=$?

WORKDIR_RC=0
if [ -n "$WORK_DIR" ]; then
  say ""
  say "==> Setting the work directory (no login): bili2nb setup --work-dir '$WORK_DIR' --no-login"
  bili2nb setup --work-dir "$WORK_DIR" --no-login || WORKDIR_RC=$?
  if [ "$WORKDIR_RC" = 0 ]; then
    say "Work directory set: $WORK_DIR"
  else
    warn "bili2nb IS installed, but setting the work directory failed (exit $WORKDIR_RC; see the output above)."
    say "Try again by hand later:  bili2nb setup --work-dir '$WORK_DIR' --no-login"
  fi
fi

say ""
if [ "$DOCTOR_RC" = 0 ]; then say "Installed. $(uv tool list 2>/dev/null | grep '^bili2nb ' || true)"; fi
NOT_READY=0
if [ "$DOCTOR_RC" != 0 ] || [ "$FF_MISSING" = 1 ]; then NOT_READY=1; fi
if [ "$NOT_READY" = 0 ]; then
  if [ "$WITH_UPLOAD" = 1 ]; then
    say "Next step (you do this yourself; the installer never logs in for you):"
    if [ -n "$WORK_DIR" ] && [ "$WORKDIR_RC" = 0 ]; then
      say "    bili2nb auth login        (Google login; the work directory is already set)"
    else
      say "    bili2nb setup"
    fi
  else
    say "Next step: convert a video (no Google login needed):"
    say "    bili2nb <Bilibili URL>"
    say "Automatic upload to NotebookLM is optional; to add it later re-run this installer with --with-upload."
  fi
fi
if [ "$PATH_OK" = 0 ]; then
  say ""
  say "PATH was updated in your shell profile. Open a NEW terminal window before running bili2nb."
fi
if [ -n "$EXTRA_STEPS" ]; then
  say ""
  say "Still to do by hand:$EXTRA_STEPS"
fi
if [ "$NOT_READY" = 1 ]; then
  print_not_ready_block
  exit 14
fi
if [ "$WORKDIR_RC" != 0 ]; then exit 15; fi
say "Uninstall later with:  sh install.sh --uninstall   (or: uv tool uninstall bili2nb)"
exit 0
