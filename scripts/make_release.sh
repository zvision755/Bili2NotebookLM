#!/bin/sh
# Rebuild release/{macos,linux,windows}: hand-out folders for people who just want to double-click.
#
#   sh scripts/make_release.sh [--out DIR]       (default DIR: <repo>/release, which is git-ignored)
#
# Everything comes from the COMMITTED HEAD (`git archive`), never from the working tree, so the
# result is reproducible and uncommitted edits cannot leak into a hand-out. Each folder holds:
#   macos/    install.sh  install.command  bili2nb-src.zip  说明.txt  README.txt
#   linux/    install.sh                   bili2nb-src.zip  说明.txt  README.txt
#   windows/  install.ps1 install.bat      bili2nb-src.zip  说明.txt  README.txt
#             (.bat CRLF; 说明.txt UTF-8 BOM + CRLF; README.txt = the same text in English: ASCII, CRLF on Windows)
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

# Build stamp for `bili2nb --version` / `bili2nb doctor`: short commit, commit date, and whether the
# working tree had uncommitted changes to tracked files while building (they are NOT in the zip).
# It is added to the COPY inside the zip only; the file is git-ignored in the tree, so `git status`
# stays clean. src/bili2nb/buildinfo.py reads it; pyproject.toml's wheel `artifacts` keeps it in the wheel.
DATE=$(git show -s --format=%cs HEAD)
DIRTY=false
[ -z "$(git status --porcelain --untracked-files=no 2>/dev/null)" ] || DIRTY=true
python3 - "$TMP/bili2nb-src.zip" "$REV" "$DATE" "$DIRTY" <<'PYEOF'
import json, sys, zipfile
zpath, rev, date, dirty = sys.argv[1:5]
stamp = json.dumps({"commit": rev, "date": date, "dirty": dirty == "true"}) + "\n"
with zipfile.ZipFile(zpath, "a", zipfile.ZIP_DEFLATED) as z:
    z.writestr("bili2nb-src/src/bili2nb/_build_info.json", stamp)
PYEOF
echo "build stamp: $REV $DATE dirty=$DIRTY" >&2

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
使用：bili2nb <B站链接或BV号>：先转换（不需要登录 Google），生成一个可直接拖进 NotebookLM、
  腾讯 ima 或其它知识库的文件夹，每个分 P 一个音频 + 一个 PDF；末尾两行是文件夹的路径和链接（按住 Cmd/Ctrl 点击可打开）。
  转换后会在终端里问：要不要合并分 P（结果放进文件夹里的 merged 子文件夹）、要不要自动上传（默认不上传；
  登录 Google 只在你选自动上传时才需要）。只想转换用 bili2nb convert <链接>；明确要自动上传用 bili2nb import <链接>。
  多 P 视频（几十集以上）建议转换后选"不自动上传"，自己把文件夹里的文件拖进去：更快，也不会卡在中途。
确认装的是哪一版：bili2nb --version（应显示 @REV@ 开头的提交号）
文件数超过知识库的来源数量上限时：在上面的合并提问里选合并（或 bili2nb prepare <B站链接或BV号>），合并出的文件放在文件夹的 merged 子文件夹里，根目录的单集文件原样保留（同样不登录 Google）。
卸载：sh install.sh --uninstall（不删工作目录和 Google 登录状态；会删掉安装器下载的 ffmpeg 文件夹）

ffmpeg：电脑上没有 ffmpeg 时，安装器会自己下载（不需要 Homebrew）：来自 ffmpeg.martin-riedl.de 的
  已签名静态版 ffmpeg + ffprobe 9.0.2（GPLv3，约 57-68 MB），核对固定的 SHA-256 后放进
  ~/.local/share/bili2nb/tools（不用 sudo，不改 PATH）。需要代理上网的话，先在终端里开好代理。
  如果安装结束时出现"bili2nb 还【没有】准备好"，说明 ffmpeg 没装上：联网后重新双击 install.command 即可。
EOF

sed "s/@REV@/$REV/" > "$OUT/macos/README.txt" <<'EOF'
Bili2NotebookLM one-click install (macOS, Apple silicon / Intel)   source revision @REV@

Install: double-click install.command in Finder (if macOS blocks it the first time: right-click, Open).
  1) It first asks: use THIS folder as the work directory? [y/N]
     The work directory holds job records and temporary files.
     y = use this folder. If a work directory is already set, the current one is shown first; answer N to keep it.
     N = leave it. To keep it somewhere else: move the WHOLE folder (not just install.command, which needs
         install.sh and bili2nb-src.zip next to it) to where you want it and double-click again;
         or run bili2nb setup after installing to choose another one.
  2) It then prints the install plan and continues only after you type y.
Or, in Terminal, from this folder:
    sh install.sh --source ./bili2nb-src.zip
    (to set the work directory directly add --work-dir DIR; to only see the plan add --dry-run)
After installing: bili2nb setup   (signs in to Google using your own Chrome/Edge; no browser is downloaded)
        If you already set the work directory during the install, bili2nb auth login does just the sign-in.
Use:       bili2nb <Bilibili URL or BV id>   converts first (no Google sign-in) into a folder you can drag
           straight into NotebookLM, Tencent ima or any other knowledge base, one audio + one PDF per part; the last two
           lines name the folder (path and link; Cmd/Ctrl-click opens it).
           It then asks in the terminal whether to merge parts (the result goes into a merged subfolder) and whether to
           upload automatically (default: no; you only sign in to Google if you choose upload). To only convert use
           bili2nb convert <URL>; to explicitly upload automatically use bili2nb import <URL>.
           Many-part videos (dozens of parts): convert, answer "no" to the upload question and drag the folder in yourself; faster, does not stall.
Which build is installed: bili2nb --version (the commit shown should start with @REV@)
Too many files for a source limit? Answer yes to the merge question (or use bili2nb prepare <URL or BV id>): the merged files go into the merged subfolder and the per-part files in the root stay as they are (also no Google sign-in).
Uninstall: sh install.sh --uninstall   (keeps the work directory and your Google sign-in;
           removes the ffmpeg folder the installer downloaded)

ffmpeg: if this Mac has no ffmpeg the installer downloads it itself (no Homebrew needed): signed static
  ffmpeg + ffprobe 9.0.2 (GPLv3, about 57-68 MB) from ffmpeg.martin-riedl.de, checked against a pinned SHA-256
  and placed in ~/.local/share/bili2nb/tools (no sudo, no PATH change). If your network needs a proxy, turn it
  on in the terminal first. If the install ends with "bili2nb is NOT ready yet", ffmpeg did not get installed:
  get online and double-click install.command again.

The prompts follow your system language (Chinese or English); set BILI2NB_LANG=en or zh to force one.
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
使用：bili2nb <B站链接或BV号>：先转换（不需要登录 Google），生成一个可直接拖进 NotebookLM、
  腾讯 ima 或其它知识库的文件夹，每个分 P 一个音频 + 一个 PDF；末尾两行是文件夹的路径和链接（按住 Cmd/Ctrl 点击可打开）。
  转换后会在终端里问：要不要合并分 P（结果放进文件夹里的 merged 子文件夹）、要不要自动上传（默认不上传；
  登录 Google 只在你选自动上传时才需要）。只想转换用 bili2nb convert <链接>；明确要自动上传用 bili2nb import <链接>。
  多 P 视频（几十集以上）建议转换后选"不自动上传"，自己把文件夹里的文件拖进去：更快，也不会卡在中途。
确认装的是哪一版：bili2nb --version（应显示 @REV@ 开头的提交号）
文件数超过知识库的来源数量上限时：在上面的合并提问里选合并（或 bili2nb prepare <B站链接或BV号>），合并出的文件放在文件夹的 merged 子文件夹里，根目录的单集文件原样保留（同样不登录 Google）。
卸载：sh install.sh --uninstall（不删工作目录和 Google 登录状态）
EOF

sed "s/@REV@/$REV/" > "$OUT/linux/README.txt" <<'EOF'
Bili2NotebookLM one-click install (Linux, x86_64 / aarch64; not verified on real hardware)   source revision @REV@

Install: in a terminal, from this folder:
    sh install.sh --source ./bili2nb-src.zip
The script prints its plan first and continues only after you type y. To only see the plan add --dry-run
To make a folder the work directory (job records and temporary files) add --work-dir DIR
    e.g.: sh install.sh --source ./bili2nb-src.zip --work-dir ~/bili2nb
    It only records the folder and does not sign in; without it the system default location is used.
After installing: bili2nb setup   (signs in to Google using your own Chrome/Edge; no browser is downloaded)
        If you already set the work directory during the install, bili2nb auth login does just the sign-in.
Use:       bili2nb <Bilibili URL or BV id>   converts first (no Google sign-in) into a folder you can drag
           straight into NotebookLM, Tencent ima or any other knowledge base, one audio + one PDF per part; the last two
           lines name the folder (path and link; Cmd/Ctrl-click opens it).
           It then asks in the terminal whether to merge parts (the result goes into a merged subfolder) and whether to
           upload automatically (default: no; you only sign in to Google if you choose upload). To only convert use
           bili2nb convert <URL>; to explicitly upload automatically use bili2nb import <URL>.
           Many-part videos (dozens of parts): convert, answer "no" to the upload question and drag the folder in yourself; faster, does not stall.
Which build is installed: bili2nb --version (the commit shown should start with @REV@)
Too many files for a source limit? Answer yes to the merge question (or use bili2nb prepare <URL or BV id>): the merged files go into the merged subfolder and the per-part files in the root stay as they are (also no Google sign-in).
Uninstall: sh install.sh --uninstall   (keeps the work directory and your Google sign-in)

The prompts follow your system language (Chinese or English); set BILI2NB_LANG=en or zh to force one.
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
使用：bili2nb <B站链接或BV号>：先转换（不需要登录 Google），生成一个可直接拖进 NotebookLM、
  腾讯 ima 或其它知识库的文件夹，每个分 P 一个音频 + 一个 PDF；末尾两行是文件夹的路径和链接（按住 Cmd/Ctrl 点击可打开）。
  转换后会在终端里问：要不要合并分 P（结果放进文件夹里的 merged 子文件夹）、要不要自动上传（默认不上传；
  登录 Google 只在你选自动上传时才需要）。只想转换用 bili2nb convert <链接>；明确要自动上传用 bili2nb import <链接>。
  多 P 视频（几十集以上）建议转换后选"不自动上传"，自己把文件夹里的文件拖进去：更快，也不会卡在中途。
确认装的是哪一版：bili2nb --version（应显示 @REV@ 开头的提交号）
文件数超过知识库的来源数量上限时：在上面的合并提问里选合并（或 bili2nb prepare <B站链接或BV号>），合并出的文件放在文件夹的 merged 子文件夹里，根目录的单集文件原样保留（同样不登录 Google）。
卸载：powershell -NoProfile -ExecutionPolicy Bypass -File .\install.ps1 -Uninstall（不删工作目录和 Google 登录状态）
EOF
} > "$OUT/windows/说明.txt"

sed "s/@REV@/$REV/" <<'EOF' | crlf > "$OUT/windows/README.txt"
Bili2NotebookLM one-click install (Windows 10/11 x64; ARM64 is not supported yet)   source revision @REV@

Install: double-click install.bat
  1) It first asks: use THIS folder as the work directory? [y/N]
     The work directory holds job records and temporary files.
     y = use this folder. If a work directory is already set, the current one is shown first; answer N to keep it.
     N = leave it. To keep it somewhere else: move the WHOLE folder (not just install.bat, which needs
         install.ps1 and bili2nb-src.zip next to it) to where you want it and double-click again;
         or run bili2nb setup after installing to choose another one.
  2) It then prints the install plan and continues only after you type y.
Or, in PowerShell, from this folder:
    powershell -NoProfile -ExecutionPolicy Bypass -File .\install.ps1 -Source .\bili2nb-src.zip
    (to set the work directory directly add -WorkDir DIR; to only see the plan add -DryRun)
No administrator rights needed. After installing, open a NEW terminal: bili2nb setup
    (signs in to Google using your own Edge/Chrome). If you already set the work directory during the
    install, bili2nb auth login does just the sign-in.
Use:       bili2nb <Bilibili URL or BV id>   converts first (no Google sign-in) into a folder you can drag
           straight into NotebookLM, Tencent ima or any other knowledge base, one audio + one PDF per part; the last two
           lines name the folder (path and link; Cmd/Ctrl-click opens it).
           It then asks in the terminal whether to merge parts (the result goes into a merged subfolder) and whether to
           upload automatically (default: no; you only sign in to Google if you choose upload). To only convert use
           bili2nb convert <URL>; to explicitly upload automatically use bili2nb import <URL>.
           Many-part videos (dozens of parts): convert, answer "no" to the upload question and drag the folder in yourself; faster, does not stall.
Which build is installed: bili2nb --version (the commit shown should start with @REV@)
Too many files for a source limit? Answer yes to the merge question (or use bili2nb prepare <URL or BV id>): the merged files go into the merged subfolder and the per-part files in the root stay as they are (also no Google sign-in).
Uninstall: powershell -NoProfile -ExecutionPolicy Bypass -File .\install.ps1 -Uninstall   (keeps the work directory and your Google sign-in)

The prompts follow your Windows display language (Chinese or English); set BILI2NB_LANG=en or zh to force one.
EOF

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
