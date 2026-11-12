#!/bin/sh
# Rebuild release/{macos,linux,windows}: hand-out folders for people who just want to double-click.
#
#   sh scripts/make_release.sh [--out DIR]       (default DIR: <repo>/release, which is git-ignored)
#
# Everything comes from the COMMITTED HEAD (`git archive`), never from the working tree, so the
# result is reproducible and uncommitted edits cannot leak into a hand-out. Each folder holds:
#   macos/    install.sh  install.command  bili2nb-src.zip  说明.txt
#   linux/    install.sh                   bili2nb-src.zip  说明.txt
#   windows/  install.ps1 install.bat      bili2nb-src.zip  说明.txt   (.bat CRLF; txt UTF-8 BOM + CRLF)
# The wrappers ask once whether to make their own folder the work directory (install.sh /
# install.ps1 do the asking via --offer-work-dir / -OfferWorkDir, see docs/INSTALLER.md).
# It also packs each folder as <DIR>/Bili2NotebookLM-<platform>.zip (top-level folder of the same
# name; UTF-8 file names, executable bits kept), the form a real release would be downloaded in.
# Only <DIR>/macos, <DIR>/linux, <DIR>/windows and those three zips are replaced; nothing else is
# touched or pushed. Needs git and python3.
set -eu

HERE=$(cd "$(dirname "$0")" && pwd)
ROOT=$(cd "$HERE/.." && pwd)
OUT="$ROOT/release"

while [ $# -gt 0 ]; do
  case "$1" in
    --out) [ $# -ge 2 ] || { echo "--out needs a directory" >&2; exit 2; }; OUT=$2; shift ;;
    --out=*) OUT=${1#--out=} ;;
    -h|--help) sed -n '2,15p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
    *) echo "unknown option: $1" >&2; exit 2 ;;
  esac
  shift
done
case "$OUT" in /*) : ;; *) OUT="$PWD/$OUT" ;; esac

command -v git >/dev/null 2>&1 || { echo "git is required" >&2; exit 1; }
command -v python3 >/dev/null 2>&1 || { echo "python3 is required (to write the zip packages)" >&2; exit 1; }
cd "$ROOT"
git cat-file -e HEAD:install.sh 2>/dev/null && git cat-file -e HEAD:install.ps1 2>/dev/null \
  || { echo "install.sh / install.ps1 are not committed to HEAD" >&2; exit 1; }
REV=$(git rev-parse --short HEAD)
if [ -n "$(git status --porcelain -- . ':!release' 2>/dev/null)" ]; then
  echo "note: the working tree has uncommitted changes; they are NOT included (only HEAD $REV is)." >&2
fi

TMP=$(mktemp -d)
trap 'rm -rf "$TMP"' EXIT
git archive --format=zip --prefix=bili2nb-src/ -o "$TMP/bili2nb-src.zip" HEAD

crlf() { awk '{ printf "%s\r\n", $0 }'; }   # stdin -> stdout with CRLF line endings

for d in macos linux windows; do
  rm -rf "${OUT:?}/$d"
  mkdir -p "$OUT/$d"
  cp "$TMP/bili2nb-src.zip" "$OUT/$d/bili2nb-src.zip"
done

# ---- macOS ------------------------------------------------------------------------------------
git show HEAD:install.sh > "$OUT/macos/install.sh"
chmod 755 "$OUT/macos/install.sh"
cat > "$OUT/macos/install.command" <<'EOF'
#!/bin/sh
# Double-click in Finder (or run: sh install.command). Installs from the bundled source archive.
# The installer first asks whether this folder should become the bili2nb work directory.
cd "$(dirname "$0")" || exit 1
sh ./install.sh --source ./bili2nb-src.zip --offer-work-dir "$PWD" "$@"
echo; echo "Press Return to close."; read _
EOF
chmod 755 "$OUT/macos/install.command"
sed "s/@REV@/$REV/" > "$OUT/macos/说明.txt" <<'EOF'
Bili2NotebookLM 一键安装（macOS，Apple 芯片 / Intel）  源码版本 @REV@

安装：在访达里双击 install.command（第一次若被系统拦截：右键 → 打开）。
  1) 它先问：把【本文件夹】设为工作目录吗？[y/N]
     工作目录用来存放任务记录和临时文件。
     y = 就用本文件夹。已经设置过工作目录时会先显示当前的；回答 N 保持它不变。
     N = 不改。想放到别处：把【整个文件夹】（不能只拿 install.command，它需要旁边的
         install.sh 和 bili2nb-src.zip）移到想要的位置，再双击一次；
         或者装完后运行 bili2nb setup 另选。
  2) 再列出安装计划，输入 y 才继续。
或在终端进入本文件夹后运行
    sh install.sh --source ./bili2nb-src.zip
    （想直接指定工作目录：加 --work-dir 目录；只看计划不安装：加 --dry-run）
装完后：bili2nb setup（登录 Google，用系统 Chrome/Edge，不下载浏览器）
        已经在安装时设了工作目录的，用 bili2nb auth login 只做登录即可。
使用：bili2nb <B站链接或BV号>
卸载：sh install.sh --uninstall（不删工作目录和 Google 登录状态）
EOF

# ---- Linux ------------------------------------------------------------------------------------
git show HEAD:install.sh > "$OUT/linux/install.sh"
chmod 755 "$OUT/linux/install.sh"
sed "s/@REV@/$REV/" > "$OUT/linux/说明.txt" <<'EOF'
Bili2NotebookLM 一键安装（Linux，x86_64 / aarch64；未真实验证）  源码版本 @REV@

安装：在终端进入本文件夹后运行
    sh install.sh --source ./bili2nb-src.zip
脚本会先列出计划，输入 y 才继续。只看计划不安装：加 --dry-run
想把某个文件夹设为工作目录（存放任务记录和临时文件）：加 --work-dir 目录
    例：sh install.sh --source ./bili2nb-src.zip --work-dir ~/bili2nb
    它只记录这个目录，不会登录；不加则使用系统默认位置。
装完后：bili2nb setup（登录 Google，用系统 Chrome/Edge，不下载浏览器）
        已经在安装时设了工作目录的，用 bili2nb auth login 只做登录即可。
使用：bili2nb <B站链接或BV号>
卸载：sh install.sh --uninstall（不删工作目录和 Google 登录状态）
EOF

# ---- Windows (install.ps1 stays byte-identical to HEAD: LF, ASCII) -----------------------------
git show HEAD:install.ps1 > "$OUT/windows/install.ps1"
# "%~dp0." (not "%~dp0"): a trailing backslash before the closing quote would escape the quote.
crlf > "$OUT/windows/install.bat" <<'EOF'
@echo off
rem Double-click to install from the bundled source archive (no admin needed).
rem The installer first asks whether this folder should become the bili2nb work directory.
cd /d "%~dp0"
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0install.ps1" -Source "%~dp0bili2nb-src.zip" -OfferWorkDir "%~dp0." %*
echo.
pause
EOF
{
  printf '\357\273\277'
  sed "s/@REV@/$REV/" <<'EOF' | crlf
Bili2NotebookLM 一键安装（Windows 10/11 x64；ARM64 暂不支持）  源码版本 @REV@

安装：双击 install.bat
  1) 它先问：把【本文件夹】设为工作目录吗？[y/N]
     工作目录用来存放任务记录和临时文件。
     y = 就用本文件夹。已经设置过工作目录时会先显示当前的；回答 N 保持它不变。
     N = 不改。想放到别处：把【整个文件夹】（不能只拿 install.bat，它需要旁边的
         install.ps1 和 bili2nb-src.zip）移到想要的位置，再双击一次；
         或者装完后运行 bili2nb setup 另选。
  2) 再列出安装计划，输入 y 才继续。
或在 PowerShell 里进入本文件夹后运行
    powershell -NoProfile -ExecutionPolicy Bypass -File .\install.ps1 -Source .\bili2nb-src.zip
    （想直接指定工作目录：加 -WorkDir 目录；只看计划不安装：加 -DryRun）
不需要管理员权限。装完后新开一个终端：bili2nb setup（登录 Google，用系统 Edge/Chrome）
    已经在安装时设了工作目录的，用 bili2nb auth login 只做登录即可。
使用：bili2nb <B站链接或BV号>
卸载：powershell -NoProfile -ExecutionPolicy Bypass -File .\install.ps1 -Uninstall（不删工作目录和 Google 登录状态）
EOF
} > "$OUT/windows/说明.txt"

# ---- one zip per platform ---------------------------------------------------------------------
# python's zipfile (not `zip`): it flags non-ASCII names as UTF-8, so 说明.txt is not garbled by
# Windows Explorer, and it keeps the executable bits macOS needs for install.command.
python3 - "$OUT" <<'PYEOF'
import os, sys, zipfile
out = sys.argv[1]
for plat in ("macos", "linux", "windows"):
    top = f"Bili2NotebookLM-{plat}"
    dst = os.path.join(out, top + ".zip")
    if os.path.exists(dst):
        os.remove(dst)
    with zipfile.ZipFile(dst, "w", zipfile.ZIP_DEFLATED) as z:
        for name in sorted(os.listdir(os.path.join(out, plat))):
            z.write(os.path.join(out, plat, name), f"{top}/{name}")
PYEOF

echo "release rebuilt from HEAD $REV in $OUT:"
(cd "$OUT" && { find macos linux windows -type f; ls Bili2NotebookLM-*.zip; } | LC_ALL=C sort | sed 's/^/  /')
