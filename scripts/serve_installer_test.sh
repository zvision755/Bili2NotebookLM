#!/bin/sh
# LOCAL TESTING ONLY - serves the installer test kit over plain http on your own network, so another
# machine (e.g. a Windows PC) can test install.ps1 / install.sh WITHOUT touching GitHub.
#
#   sh scripts/serve_installer_test.sh            # build the kit from the committed HEAD and serve it
#   sh scripts/serve_installer_test.sh --dry-run  # build + verify + print the commands, do not serve
#
# What it does:
#   1. `git archive HEAD` -> src.zip (+ src.tar.gz) in a fresh temp dir (committed files only;
#      nothing is written to your repository or home directory),
#   2. copies install.ps1 / install.sh from HEAD into the same temp dir,
#   3. prints this machine's LAN address and the exact commands to run on the other machine,
#   4. serves ONLY that temp dir with `python3 -m http.server` in the foreground. Press Ctrl+C to stop;
#      the temp dir is removed on exit. Nothing runs in the background.
#
# The http:// transport is why install.ps1 / install.sh need their off-by-default
# -InsecureSource / --insecure-source switch (it only accepts private/LAN hosts). Real installs always
# use https; never expose this server to the internet.
set -eu

PORT=8000
HOST=""
DRY=0
while [ $# -gt 0 ]; do
  case "$1" in
    --port) PORT=${2:?--port needs a value}; shift ;;
    --host) HOST=${2:?--host needs a value}; shift ;;
    --dry-run) DRY=1 ;;
    -h|--help) sed -n '2,19p' "$0"; exit 0 ;;
    *) echo "unknown option: $1 (see --help)" >&2; exit 2 ;;
  esac
  shift
done
case "$PORT" in ''|*[!0-9]*) echo "invalid port: $PORT" >&2; exit 2 ;; esac

ROOT=$(git -C "$(dirname "$0")/.." rev-parse --show-toplevel 2>/dev/null) || {
  echo "run this from a checkout of the repository (git is required here, not on the other machine)" >&2
  exit 1
}
for f in install.ps1 install.sh pyproject.toml overrides.txt; do
  git -C "$ROOT" cat-file -e "HEAD:$f" 2>/dev/null || {
    echo "HEAD does not contain $f: commit it first (only committed files are served)." >&2
    exit 1
  }
done
if [ -n "$(git -C "$ROOT" status --porcelain --untracked-files=no 2>/dev/null)" ]; then
  echo "NOTE: you have uncommitted changes; they are NOT in the served archive (only HEAD is)." >&2
fi

lan_ip() {
  if [ -n "$HOST" ]; then printf '%s' "$HOST"; return; fi
  for ifc in en0 en1 en2 eth0 wlan0; do
    ip=$(ipconfig getifaddr "$ifc" 2>/dev/null || true)
    [ -n "$ip" ] && { printf '%s' "$ip"; return; }
  done
  ip=$(hostname -I 2>/dev/null | awk '{print $1}' || true)
  [ -n "$ip" ] && { printf '%s' "$ip"; return; }
  return 1
}
IP=$(lan_ip) || { echo "could not detect a LAN address; pass --host <ip>" >&2; exit 1; }
case "$IP" in
  10.*|192.168.*|169.254.*|172.1[6-9].*|172.2[0-9].*|172.3[0-1].*|127.*|*.local|*.lan) : ;;
  *) echo "refusing to serve on non-private address '$IP' (this server is http-only, LAN testing only)" >&2; exit 1 ;;
esac

KIT=$(mktemp -d "${TMPDIR:-/tmp}/bili2nb-installer-kit.XXXXXX")
SRV=""
cleanup() {
  if [ -n "$SRV" ]; then kill "$SRV" 2>/dev/null || true; fi
  rm -rf "$KIT"
}
trap cleanup EXIT
trap 'exit 130' INT TERM

git -C "$ROOT" archive --format=zip --prefix=bili2nb-src/ -o "$KIT/src.zip" HEAD
git -C "$ROOT" archive --format=tar.gz --prefix=bili2nb-src/ -o "$KIT/src.tar.gz" HEAD
git -C "$ROOT" show HEAD:install.ps1 > "$KIT/install.ps1"
git -C "$ROOT" show HEAD:install.sh > "$KIT/install.sh"
COMMIT=$(git -C "$ROOT" rev-parse --short HEAD)
SHA=$(shasum -a 256 "$KIT/src.zip" 2>/dev/null | awk '{print $1}' || true)

BASE="http://$IP:$PORT"
cat <<EOF
Installer test kit (commit $COMMIT, src.zip sha256 ${SHA:-n/a})
  served from : $KIT   (temp dir, removed when you press Ctrl+C)
  address     : $BASE   (plain http, LAN only)

--- On the WINDOWS machine (PowerShell; the same network as this Mac) -----------------------
1) Reachability (should print the PowerShell script's first line):
     (irm $BASE/install.ps1).Substring(0,40)

2) Dry run only (changes nothing), saving a log:
     \$env:BILI2NB_DRY_RUN='1'; \$env:BILI2NB_INSECURE_SOURCE='1'; \$env:BILI2NB_SOURCE='$BASE/src.zip'; irm $BASE/install.ps1 | iex *>&1 | Tee-Object -FilePath install-test-dryrun.log

3) Real install (asks to confirm; saves a log):
     Remove-Item Env:\\BILI2NB_DRY_RUN -ErrorAction SilentlyContinue; \$env:BILI2NB_INSECURE_SOURCE='1'; \$env:BILI2NB_SOURCE='$BASE/src.zip'; irm $BASE/install.ps1 | iex *>&1 | Tee-Object -FilePath install-test.log

   File form (also works when the execution policy blocks scripts, because the policy is set per process):
     irm $BASE/install.ps1 -OutFile install.ps1
     powershell -NoProfile -ExecutionPolicy Bypass -File .\\install.ps1 -InsecureSource -Source $BASE/src.zip -DryRun
   (drop -DryRun to install; add -Yes to skip the confirmation question)

--- On another Mac / Linux machine ------------------------------------------------------------
     curl -fsS $BASE/install.sh -o install.sh
     sh install.sh --insecure-source --source $BASE/src.tar.gz --dry-run   # drop --dry-run to install

Full checklists: docs/INSTALLER_TEST_WINDOWS.md, docs/INSTALLER_TEST_MACOS.md
------------------------------------------------------------------------------------------------
EOF

if [ "$DRY" = 1 ]; then
  echo "(dry run: kit built and verified, server not started)"
  unzip -l "$KIT/src.zip" 2>/dev/null | grep -E "pyproject.toml|overrides.txt|install.ps1" | sed 's/^/  in src.zip: /' || true
  exit 0
fi

command -v python3 >/dev/null 2>&1 || { echo "python3 is required to serve the kit" >&2; exit 1; }
echo "Serving on $BASE ... press Ctrl+C to stop. (macOS may ask to allow incoming connections for python3: allow it.)"
python3 -m http.server "$PORT" --bind "$IP" --directory "$KIT" &
SRV=$!
wait "$SRV"
