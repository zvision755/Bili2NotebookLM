# 一键安装脚本（`install.sh` / `install.ps1`）

> 状态（2026-11-12）：脚本、单元测试和测试包都**只在本地分支 `feat/installers`**，尚未推送。下文中的 `raw.githubusercontent.com/.../<ref>/install.*` 链接要等代码发布到 GitHub 后才会生效；在此之前用 `--source` 指向本地检出，或用 `scripts/serve_installer_test.sh` 在局域网测试（见「本地测试包」）。**不使用 CI。**
> 下文中的 `raw.githubusercontent.com/.../<ref>/install.*` 链接要等代码发布到 GitHub 后才会生效。

## 用法

macOS / Linux：

```sh
curl --proto '=https' --tlsv1.2 -fsSL https://raw.githubusercontent.com/zvision755/Bili2NotebookLM/main/install.sh | sh
# 传参数：... | sh -s -- --yes
# 想先看再跑：curl ... -o install.sh ; less install.sh ; sh install.sh --dry-run
```

Windows（PowerShell）：

```powershell
irm https://raw.githubusercontent.com/zvision755/Bili2NotebookLM/main/install.ps1 | iex
# 传参数：& ([scriptblock]::Create((irm https://raw.githubusercontent.com/zvision755/Bili2NotebookLM/main/install.ps1))) -Yes
# 或先下载：powershell -NoProfile -ExecutionPolicy Bypass -File .\install.ps1 -DryRun
```

| 选项（sh / ps1） | 作用 |
|---|---|
| `--yes` / `-Yes` | 不再询问是否执行系统包安装（可能用 sudo / winget） |
| `--dry-run` / `-DryRun` | 只打印计划，不做任何改动 |
| `--no-system-packages` / `-NoSystemPackages` | 不装 ffmpeg / 字体，只装 uv 和 bili2nb |
| `--ref REF` / `-Ref REF` | 分支或标签，默认 `main`（发布后可改成标签） |
| `--source SRC` / `-Source SRC` | 本地目录/压缩包或 https 归档 URL（测试用，指向本地检出） |
| `--python VER` / `-Python VER` | uv 使用的 Python 版本，默认 3.12 |
| `--with-upload` / `-WithUpload` | 同时装**可选**的自动上传组件（`bili2nb[upload]`：notebooklm-py、Playwright、curl_cffi）。**默认不装**：核心（转换、合并、产物）不需要它们，也不需要登录 Google。以后补装：重新运行并加这个选项 |
| `--work-dir DIR` / `-WorkDir DIR` | 装完并通过 `doctor` 后运行 `bili2nb setup --work-dir DIR --no-login`，只记录工作目录，**不登录**；写进计划，所以那一次确认已经覆盖它；`--uninstall` 时忽略。不加则行为不变 |
| `--offer-work-dir DIR` / `-OfferWorkDir DIR` | 双击包装脚本用：在打印计划**之前**问"把本文件夹 DIR 设为工作目录吗？[y/N]"（见「双击安装包」）。需要终端，没有终端就跳过；`--dry-run` 只提示"会问"；同时给了 `--work-dir` 则以后者为准 |
| `--uninstall` / `-Uninstall` | 卸载 `bili2nb`（不删工作目录、任务库、Google 登录状态） |
| `-AllowX64Emulation`（仅 Windows） | 在 Windows 11 ARM64 上改用 x64 Python（实验性，见下） |
| `--insecure-source` / `-InsecureSource` | **仅限本地测试，默认关闭**：允许 `--source` 是私有/局域网地址上的 `http://` URL（见「本地测试包」） |

环境变量等价：`BILI2NB_WITH_UPLOAD=1`（sh 与 PowerShell 都认）、`BILI2NB_REF`、`BILI2NB_SOURCE`、`BILI2NB_PYTHON`；PowerShell 还有 `BILI2NB_YES=1`、`BILI2NB_DRY_RUN=1`、`BILI2NB_NO_SYSTEM_PACKAGES=1`、`BILI2NB_UNINSTALL=1`、`BILI2NB_ALLOW_X64_EMULATION=1`（因为 `irm | iex` 没法传参数）。`BILI2NB_UV_INSTALLER_URL` 可覆盖 uv 安装器地址（只接受 https）。

重复运行就是升级（`uv tool install --force --refresh`）。

## 脚本做什么

1. 识别系统与架构；不支持的组合给出提示并退出（见退出码）。
2. 缺 `uv` 就下载并运行 uv 官方安装器（`https://astral.sh/uv/install.sh` / `install.ps1`），并设 `UV_NO_MODIFY_PATH=1`，让 PATH 只在第 5 步统一修改一次。
3. 缺 `ffmpeg`/`ffprobe` 就装：**macOS**：有 Homebrew 先 `brew install ffmpeg`，没有 Homebrew 或 brew 失败就**自己下载**静态版（见下"macOS 的 ffmpeg 下载"），不需要 Homebrew；Linux 用 `apt-get`（`ffmpeg` + `fonts-wqy-microhei`）/ `dnf`（`ffmpeg-free` + `wqy-microhei-fonts`）/ `pacman`（`ffmpeg` + `wqy-microhei`）/ `zypper`（`ffmpeg` + `wqy-microhei-fonts`）；其他发行版或没有 sudo/root 时给出手动步骤；Windows `winget install --id Gyan.FFmpeg -e`。执行前**先打印整份计划并要求确认**（`--yes` 跳过）；没有终端又没给 `--yes` 就直接退出（退出码 3），什么都不改。除 ffmpeg 的系统包安装外不需要 sudo/管理员，改动只发生在用户级目录；ffmpeg 已存在就跳过。失败时会列出"这次已经改了什么"和回滚办法。
4. `uv tool install --force --refresh --python 3.12 --overrides <临时文件> <来源>`：隔离环境，Python 由 uv 提供，**不需要系统 Python 和 git**。默认只装核心；带 `--with-upload` 时来源写成 `bili2nb[upload] @ <归档 URL>`（本地目录则是 `<路径>[upload]`），额外装上传组件。
5. 若 `uv tool dir --bin` 不在 PATH，运行 `uv tool update-shell`（追加一行 PATH 到 shell 启动文件，如 `~/.zshenv`、`~/.bashrc`、`~/.profile`；Windows 改用户 PATH），并提示重新打开终端。
6. 运行 `bili2nb doctor`，提示下一步：默认（只装核心）提示直接 `bili2nb <链接>` 转换，并说明加 `--with-upload` 才有自动上传；带 `--with-upload` 时提示你自己运行 `bili2nb setup` 登录 Google。
7. 仅当给了 `--work-dir` / `-WorkDir`（或在 `--offer-work-dir` 里回答了 y）：运行 `bili2nb setup --work-dir <目录> --no-login`。这是脚本唯一会运行的 `setup` 形式，且只写入工作目录配置；它在计划里单独列为第 7 步。该步失败时脚本明确提示"bili2nb 已装好，只是工作目录没设成"并给出手动命令，以退出码 15 结束（`doctor` 失败的 14 优先），不把安装说成失败。
**脚本永远不登录 Google，也不读取、打印任何 Google 凭证**（登录要你自己运行 `bili2nb setup` 或 `bili2nb auth login`；设过工作目录后提示的是后者）。

执行前一律先打印"将要做什么"清单。

### 退出码

| 码 | 含义 |
|---|---|
| 0 | 成功（可能有警告） |
| 1 | 你在确认提示里选了否 |
| 2 | 参数错误 |
| 3 | 需要确认但没有终端且未给 `--yes`（未做任何改动；整份计划都需要确认，不只是 sudo 步骤） |
| 10 | 不支持的平台 / 架构 |
| 11 | 缺权限（需要 root 但既不是 root 也没有 sudo；未做任何改动） |
| 12 | 网络失败（下载 uv 安装器） |
| 13 | 安装失败（uv、`uv tool install`、PATH 等） |
| 14 | 已安装，但 bili2nb **还没准备好**：`bili2nb doctor` 报告了必须修复的问题，或 ffmpeg/ffprobe 仍缺失（如下载失败、`--no-system-packages`）；脚本最后打印醒目的双语提示块 |
| 15 | 已安装，但 `--work-dir` / `-WorkDir` 那一步（`bili2nb setup ... --no-login`）失败 |
| 16 | 下载的 ffmpeg 压缩包与脚本里固定的 SHA-256 不符（macOS；没有解压、没有使用，什么都没装进去） |

### 来源方式：归档 URL，而不是 `git+https`

默认用 `https://github.com/zvision755/Bili2NotebookLM/archive/<ref>.tar.gz`（Windows 用 `.zip`）作为 `uv tool install` 的来源。取舍：不需要装 git、下载量小、分支和标签写法一致；代价是不能固定到某个提交（分支会随时间移动），发布后建议用标签。`--source` 给本地目录时直接安装该目录。

### 能否去掉 `overrides.txt`？——不能（已实测）

`scenedetect` 0.7.x 的元数据写死依赖 `opencv-python`，而项目要用 `opencv-python-headless`，两者共用 `cv2/` 目录会互相覆盖。实测：沙盒里不带 `--overrides` 执行 `uv tool install .`，`opencv-python` 和 `opencv-python-headless` **同时被装上**（`pyproject.toml` 里的 `[tool.uv] override-dependencies` 在 `uv tool install` 时不生效）。`scenedetect` 在 `src/bili2nb/media/frames.py` 里被实际使用，去掉它会降低功能，所以保留。安装脚本把同一行内容（`opencv-python; sys_platform == 'never'`）内置，运行时写到临时文件再传给 `--overrides`，不需要额外下载；单元测试保证它与 `overrides.txt` 内容一致。

## 支持矩阵

分两层，**不要混为一谈**：

- **依赖解析核对**：`uv pip compile pyproject.toml --overrides overrides.txt --python-platform <三元组> --python-version <3.11|3.12|3.13> --only-binary :all:`（uv 0.13.7，2026-11-12）。只证明"所有依赖在 PyPI 上有该平台的预编译 wheel，能解出一组版本"，**不等于能装、能跑**。
- **真实安装验证**：真正把脚本跑一遍。只有跑过的才写"已验证"。

| 平台 | 依赖解析（py3.11 / 3.12 / 3.13） | 真实安装验证 |
|---|---|---|
| macOS arm64（`aarch64-apple-darwin`） | 可解析 ×3 | 本机沙盒已验证（2026-11-12）；用户将在真实环境首次运行 |
| macOS x86_64（`x86_64-apple-darwin`） | 可解析 ×3 | **未验证**（本机 Rosetta 不可用，且按要求未安装） |
| Linux x86_64（`x86_64-unknown-linux-gnu`） | 可解析 ×3 | **未真实验证**（只有 uname/包管理器垫片的单元测试和 `--dry-run`；用户日后在 VPS 上测） |
| Linux aarch64（`aarch64-unknown-linux-gnu`） | 可解析 ×3 | **未真实验证**（同上） |
| Windows x64（`x86_64-pc-windows-msvc`） | 可解析 ×3 | **未验证**：`install.ps1` 从未被 PowerShell 执行过；用户将用「本地测试包」在真实 Windows 上测（见 INSTALLER_TEST_WINDOWS.md） |
| Windows arm64（`aarch64-pc-windows-msvc`） | **不可解析 ×3**：`opencv-python-headless` 没有 `win_arm64` wheel（其余包 `curl_cffi`、`playwright`、`pillow`、`numpy`、`reportlab`、`notebooklm-py` 及其依赖都有） | 未验证 |

Windows arm64 的处理：默认**拒绝安装并说明原因**（退出码 10）。提供实验性出口 `-AllowX64Emulation`：让 uv 使用 x64 版 Python（`cpython-3.12-windows-x86_64`），靠 Windows 11 ARM 的 x64 模拟运行。x64 组合在依赖层面可解析，但这条路**没有任何真实验证**（本机无法验证，需要一台真实的 Windows 11 ARM 电脑），且 Windows 10 ARM 不支持 x64 模拟。

Linux 补充说明：
- 只支持 glibc 发行版；musl（Alpine）直接拒绝（wheel 为 manylinux）。
- Debian/Ubuntu 用 apt 是主要路径；dnf / pacman / zypper 的包名与命令来自对各发行版的了解，**未在对应发行版上跑过**。Fedora 的 `ffmpeg-free` 缺少部分专利编码器，若转换失败需改装 RPM Fusion 的完整 `ffmpeg`；RHEL 系需要 EPEL/RPM Fusion，失败时脚本只警告并给出手动步骤，不中断。
- 为了让 PDF 封面能嵌入中文，`src/bili2nb/media/pdf.py` 的 Linux 字体候选路径新增了 Fedora、Arch、openSUSE（路径为推测）的 `wqy-microhei.ttc` 位置；仅 Debian 路径是之前就有的。

## 安全与透明

- 脚本全文可读；`set -eu`（sh）/ `$ErrorActionPreference='Stop'`（PowerShell）。
- 所有下载强制 https：`curl --proto '=https' --tlsv1.2`（无 curl 时 `wget --https-only --secure-protocol=TLSv1_2`）；PowerShell 强制 TLS 1.2。`--source`/uv 安装器 URL 不接受 `http://`。
- **唯一执行的远程脚本是 uv 官方安装器**（`astral.sh`，Astral 是 uv 的作者，也是本脚本信任的唯一第三方）；先下载到临时文件再执行，而不是 `curl | sh` 管道。不从项目仓库下载并执行其他脚本。想完全自控，请先自己装好 uv，脚本会直接使用已有的。
- 不收集遥测；不读取、打印 Google 凭证；**永不登录**（登录由你自己完成）。唯一会运行的 `setup` 形式是你要求的 `bili2nb setup --work-dir <目录> --no-login`（只记录工作目录）。询问工作目录时只读取 `config.json`（里面只有一个路径，与 `src/bili2nb/config.py` 同一位置规则），不读 `~/.notebooklm`。
- 只改动：uv 安装目录（`~/.local/bin`）、uv 的工具目录、可能一行 PATH 配置，以及（经确认的）系统包。Windows 不改执行策略、不改系统设置。
- 开头打印完整计划；`--dry-run` 不写任何文件。

## 卸载

```sh
sh install.sh --uninstall        # 或：uv tool uninstall bili2nb
```
```powershell
.\install.ps1 -Uninstall         # 或：uv tool uninstall bili2nb
```

移除 `bili2nb` / `bili2notebooklm` 命令，并删除安装器下载的私有 ffmpeg 文件夹 `~/.local/share/bili2nb/tools`（会说明）。**有意保留**：工作目录和任务库（`bili2nb doctor` 会显示路径）、Google 登录状态（`~/.notebooklm`，建议同时在 Google 账号里撤销授权）、uv 本身、Homebrew/系统包管理器装的 ffmpeg 和字体、PATH 里已加的那一行。脚本末尾会打印这些位置和手动清理方法。

## 测试证据

本地（2026-11-12，macOS arm64，uv 0.13.7）。注意：下面的沙盒真实安装是在"整份计划都要确认"和"失败时列出已改动项"这两处改动**之前**做的；之后只重新做了 `--dry-run`、`sh -n` 和离线单元测试，没有再跑完整安装（用户会在真实环境自己运行）：

- **沙盒真实安装**（`HOME`、`XDG_*`、`UV_TOOL_DIR`、`UV_TOOL_BIN_DIR`、`UV_PYTHON_INSTALL_DIR` 全指向临时目录，uv 缓存复用；PATH 里保留系统已有的 uv 和 ffmpeg；`--no-system-packages --source <本地检出>`）：
  - 首次安装：装出 `bili2nb` 与 `bili2notebooklm`，两个命令 `--help` 正常，`bili2nb doctor` 全部 OK（仅 Google 登录为预期 WARN；系统浏览器检测应为 OK，无 Chrome/Edge 时为 WARN），沙盒 `.zshenv` 中写入了 PATH 行。
  - 重跑：打印"existing installation found … upgrading/reinstalling"，退出码 0（幂等）。
  - `--uninstall`：两个命令被移除，`uv tool list` 为空；再次卸载提示"Nothing to do"。
- **uv 缺失 + 默认来源**（PATH 只有 `/usr/bin:/bin`，不带 `--source`）：脚本从 `astral.sh` 下载并运行 uv 官方安装器（`UV_NO_MODIFY_PATH=1`），再从 GitHub 归档 `.../archive/main.tar.gz`（当时 `main` 即 V1.2）装出两个命令；ffmpeg 不在 PATH 时 `doctor` 报 FAIL，脚本按设计以退出码 14 结束。（该测试有一次 `astral.sh` 连接被重置的瞬时网络失败，脚本正确地以退出码 12 退出，重试后通过。）
- **用户真实环境前后对比**：`uv tool list`、`~/.local/bin` 列表、`~/.zshrc`/`~/.zprofile`/`~/.bashrc`/`~/.bash_profile` 校验和均未变化。
- **未做**：x86_64（Rosetta 不可用，未为此安装）、真实的 apt/dnf/pacman/zypper/winget 安装、Windows/PowerShell 的任何真实运行（本机无 `pwsh`；`install.ps1` 只做了静态检查，从未被解释器执行过）。
- 离线单元测试 `tests/unit/test_installers.py`：用 PATH 垫片（`uname`、`uv`、`curl`、`sudo`、各包管理器、`bili2nb`）在沙盒 HOME 里真正执行 `install.sh`，覆盖架构识别、不支持平台提示与退出码、各包管理器的 `--dry-run` 计划、参数解析、无 sudo（11）、无终端（3）、网络失败（12）、安装失败（13）、doctor 失败（14）、`--yes` 完整流程、幂等重跑、卸载，以及脚本安全性的静态断言。`shellcheck` 与 `pwsh` 不在本机，对应测试自动跳过。

## 已知限制

- 上表中"未验证"的项目都要在真实机器上跑过才能改成"已验证"。
- 默认来源是分支归档，未固定提交；发布标签后应改用标签并考虑校验。
- `curl | sh` 本质上要求信任脚本来源；这是为什么脚本保持短小、可读，并支持"先下载再运行"。
- 脚本不会代装 Homebrew；macOS 上不再需要它（ffmpeg 自己下载）。
- macOS ffmpeg 下载**只在本机 arm64 + 临时目录里实测过**（真实下载、SHA-256 与发布者的 `.sha256` 一致、二进制能运行）；没有在"没有 Homebrew 的全新 Mac"上完整跑过安装，x86_64 版只核对了校验和、签名与架构，没有运行过。
- Intel（amd64）的发布版构建，发布者说 2027 年 1 月起不再提供：之后 x86_64 的固定版本仍可下载（URL 带版本号），但不会有更新。
- Windows 上 `winget` 装完 ffmpeg 后 PATH 可能需要新终端才生效；脚本会刷新当前会话的 PATH，但这条路径未经真实验证。
- 安装脚本只验证到 `bili2nb doctor`；真实登录与导入不在其范围内（仍是 macOS 已真实验证，Windows/Linux 未验证）。

## 双击安装包（`scripts/make_release.sh`）

给不想开终端的人：`sh scripts/make_release.sh` 从**已提交的 HEAD**（`git archive`，前缀 `bili2nb-src/`，不含未提交改动）重建 `release/{macos,linux,windows}`，`release/` 已被 git 排除，不推送。每个文件夹里是同一份 `bili2nb-src.zip` + 安装脚本 + `说明.txt`（中文）+ `README.txt`（同样内容的英文版）：macOS 另有 `install.command`（可执行位），Windows 另有 `install.bat`（CRLF）；Windows 的 `说明.txt` 是 UTF-8 带 BOM + CRLF，Windows 的 `README.txt` 是纯 ASCII + CRLF（无需 BOM），其余为 LF。`--out DIR` 可改输出位置（只替换其下这三个子目录）。

**工作目录询问**：用户在新机器上从来不会选工作目录，最后落在隐藏的默认位置。所以包装脚本只做转发——`install.command` 运行 `sh ./install.sh --source ./bili2nb-src.zip --offer-work-dir "$PWD"`，`install.bat` 运行 `install.ps1 ... -OfferWorkDir "%~dp0."`——由安装脚本自己在打印计划**之前**问：

> 把本文件夹 `<路径>` 设为工作目录吗？[y/N]

- 已经配置过工作目录：先显示当前的并说明回答 N 保持不变；本文件夹已经就是当前工作目录则不再问。
- **y** → 等同 `--work-dir <本文件夹>`（写进计划第 7 步，装完后运行 `bili2nb setup --work-dir ... --no-login`）。
- **N / 直接回车** → 不带它安装，并提示：可以把**整个文件夹**（不能只拿包装脚本，它需要旁边的安装脚本和 `bili2nb-src.zip`）移到想要的位置再双击一次，或装完后运行 `bili2nb setup`。

**问答语言**：只有这一段问答有中英两个版本，安装脚本其余输出一律是英文。规则与 CLI 相同：环境变量 `BILI2NB_LANG`（`en` / `zh`，不分大小写，`zh_CN`、`en_US` 之类也认）优先；否则 `install.sh` 依次看 `LC_ALL` > `LC_MESSAGES` > `LANG`（以 `zh` 开头 = 中文），三者都没设或是 `C` / `POSIX` 时，在 macOS 上再读 `defaults read -g AppleLanguages` 的第一项；`install.ps1` 看 Windows 界面语言（`Get-UICulture`）。其余一律英文。`install.ps1` 必须保持纯 ASCII，所以中文版用 `\uXXXX` 转义写在源码里（`L '<中文转义>' '<English>'`），英文版是普通文本。

选择由安装脚本而不是包装脚本来问，原因：① 此时 bili2nb 还没装，没法用它查询配置，而 `config.json` 位置固定，脚本直接读一个路径即可（macOS/Linux 用 `sed`，Windows 用 `ConvertFrom-Json`，后者能正确处理中文路径）；② `.bat` 里处理 JSON、中文和引号很脆弱，包装脚本因此保持单行转发；③ 问答、计划和确认在同一处，`--dry-run` 与单元测试都能覆盖。`%~dp0.`（而不是 `%~dp0`）是为了避免结尾反斜杠吃掉右引号；路径含空格、中文都已测试（macOS 用沙盒垫片做端到端；Windows 部分**未在真实机器验证**）。

## 本地测试包（不依赖 GitHub，仅限本地测试）

`scripts/serve_installer_test.sh`（在有仓库的 Mac 上运行）：用 `git archive` 把**已提交的 HEAD** 打成 `src.zip` / `src.tar.gz`，连同 `install.ps1`、`install.sh` 放进一个临时目录，用 `python3 -m http.server` 只在局域网地址上提供，并打印 Mac 的局域网 IP 和要在另一台机器上运行的完整命令。前台运行，Ctrl+C 结束并删除临时目录；不后台常驻，不写入仓库或家目录；只接受私有地址。`--dry-run` 只构建并核对，不启动服务。

因为脚本默认只允许 https，这条路径需要额外的 `-InsecureSource`（PowerShell）/ `--insecure-source`（sh）：**默认关闭**，只允许私有/局域网/loopback 主机（10.x、172.16–31.x、192.168.x、169.254.x、127.x、`localhost`、`*.local`、`*.lan`、单段主机名），公网地址即使加了开关也拒绝；计划里会醒目标出 `INSECURE http:// source`。**只用于本地测试，正式使用永远走 https。**操作清单：[INSTALLER_TEST_WINDOWS.md](INSTALLER_TEST_WINDOWS.md)、[INSTALLER_TEST_MACOS.md](INSTALLER_TEST_MACOS.md)。

## Windows 细节（依据微软 / uv 文档与 winget 行为核对；未经真实运行）

- **winget**：Windows 10 1809+、Windows 11、Windows Server 2025 随"应用安装程序"提供；刚首次登录时注册是异步的，可用 `Add-AppxPackage -RegisterByFamilyName -MainPackage Microsoft.DesktopAppInstaller_8wekyb3d8bbwe` 触发；Windows Sandbox 等环境没有。找不到 winget 时脚本**不中断**：跳过 ffmpeg，在末尾给出获取 winget / 手动装 ffmpeg（`https://www.gyan.dev/ffmpeg/builds/` 并把 `bin` 加入 PATH）的步骤，最终 `doctor` 会因 ffmpeg 缺失以退出码 14 结束。
- **Gyan.FFmpeg 与 PATH**：它是 winget 的 portable 包，可执行文件通过 `%LOCALAPPDATA%\Microsoft\WinGet\Links` 暴露，新终端才会拿到 PATH。脚本在装完后：重新合并 Machine/User PATH，加入 `Links` 目录，若仍没有 `ffprobe` 就在 `WinGet\Packages\Gyan.FFmpeg*` 下查找并加入**当前会话**的 PATH；仍找不到则明确提示"开新终端"。是否成功以"能否找到 ffmpeg/ffprobe"为准，而不是 winget 的退出码（"已安装"也会返回非 0）。
- **PowerShell 5.1 与 7**：脚本只用 5.1 也有的语法（无三元运算符、无类、无 `??`）；`Invoke-WebRequest -UseBasicParsing`、强制 TLS 1.2；对原生命令用 `Invoke-Capture`/`Invoke-Native` 包装，避免 5.1 在 `$ErrorActionPreference='Stop'` 下把原生命令的 stderr 当成错误；脚本为纯 ASCII（5.1 对无 BOM 的 UTF-8 文件按 ANSI 读取，非 ASCII 字符会坏）。
- **执行策略（ExecutionPolicy）**：`irm ... | iex` 执行的是字符串而不是脚本文件，不受文件执行策略限制；先下载成 `install.ps1` 再运行时，默认的 Restricted/RemoteSigned 会拦截，用 `powershell -NoProfile -ExecutionPolicy Bypass -File .\install.ps1`（只对该进程放宽）。脚本从不修改机器的执行策略。运行 uv 官方安装器时同样用进程级 Bypass。
- **`irm | iex` 的退出方式**：用 iex 时不会 `exit`（否则会关掉用户的终端），退出码放在 `$LASTEXITCODE`；作为文件运行才 `exit`。
- **中文 / 空格路径、中文输出**：所有路径都作为单独的参数传递；运行期间临时把控制台输出编码和 `PYTHONUTF8` 设为 UTF-8（结束后还原），让 `doctor` 的中文不乱码、`uv tool dir --bin` 的路径不被损坏。用户名含中文时 Python/uv 的行为属于未验证风险。
- **`uv tool install` 的启动器与 PATH**：Windows 上 uv 是把可执行文件**复制**到 bin 目录（默认 `%USERPROFILE%\.local\bin`，下称 bin 目录），而不是符号链接；bin 目录不在 PATH 时 uv 会警告。`uv tool update-shell` 在 Windows 上的行为（按 uv 的实现是修改用户级 PATH，需要新终端）文档没有写明，**需要用户确认**。
- **Windows arm64**：依赖不可解析时（`opencv-python-headless` 无 `win_arm64` wheel）脚本以退出码 10 拒绝并解释；实验开关 `-AllowX64Emulation` 见上。

## 需要用户在 Windows 上验证的项目（我无法在本机验证）

| # | 项目 | 风险点 |
|---|---|---|
| 1 | `install.ps1` 能被 PowerShell 5.1 **和** 7 解析并运行（`irm` 加 `iex` 的一行形式与文件形式） | 从未被解释器执行过；语法/语义错误会在这里暴露 |
| 2 | `-DryRun` 输出的平台、计划、INSECURE 标注正确；退出码 0 | 架构检测（`RuntimeInformation`）、`Get-CimInstance` |
| 3 | 局域网 http 源：`irm http://<mac>:8000/install.ps1` 和 `src.zip` 能被 uv 装上 | Windows 防火墙/网络隔离；zip 内目录结构（已在 Mac 上验证 uv 能解析该 zip） |
| 4 | 缺 uv 时官方安装器能被下载并以子进程运行，装到 `%USERPROFILE%\.local\bin` | 公司网络拦截 astral.sh；子进程 PowerShell 的执行策略 |
| 5 | winget 装 `Gyan.FFmpeg` 后脚本能在**同一窗口**找到 ffmpeg/ffprobe | portable 包路径、Links 目录、杀软/SmartScreen；winget 未登录或源协议提示 |
| 6 | `uv tool install` 成功，`bili2nb`、`bili2notebooklm` 出现在 bin 目录 | 依赖下载慢/被拦；Defender 对新 exe 的扫描 |
| 7 | `uv tool update-shell` 把 bin 目录加入用户 PATH，**新终端**里命令可用 | Windows 上的行为未文档化 |
| 8 | `bili2nb --version` 打印的提交号与发布包一致；`bili2nb doctor` 的中文输出不乱码，必需项全 OK | 控制台编码（5.1 + 旧控制台）；`login-browser` 在没有 Edge/Chrome 时为 WARN 属正常 |
| 9 | `bili2nb convert <短视频> --audio-only` 本地产出 `audio.m4a`（不登录） | yt-dlp 与 ffmpeg 在 Windows 的路径/编码；B 站网络访问 |
| 10 | 重跑 = 升级（`existing installation found`），不产生多份 | `--force --refresh` 在 Windows 上替换正在使用的 exe（若有终端正在运行 bili2nb 会失败） |
| 11 | `-Uninstall` 移除两个命令，且不动工作目录/`.notebooklm` | — |
| 12 | 用户名含中文/空格时全流程可用（若你的账户是这样） | Python、uv、临时目录对非 ASCII 路径的处理 |
| 13 | （仅 ARM64）默认拒绝退出码 10；`-AllowX64Emulation` 实验路径 | x64 Python 在 ARM 上的模拟 |

## macOS 的 ffmpeg 下载

| 项目 | 内容 |
|---|---|
| 何时 | 本机既没有 PATH 上的 `ffmpeg`/`ffprobe`，私有目录里也没有；有 Homebrew 时先 `brew install ffmpeg`，失败再下载 |
| 来源 | `https://ffmpeg.martin-riedl.de/download/macos/<arm64 或 amd64>/<构建号>_9.0.2/{ffmpeg,ffprobe}.zip`（版本和 SHA-256 写死在 `install.sh`，arm64 与 x86_64 各一组原生构建，Apple 芯片不需要 Rosetta） |
| 发布者 / 许可证 | Martin Riedl；构建配置含 `--enable-gpl --enable-version3`，即 **GPLv3**；本项目只在安装时下载、不分发 |
| 签名 | 二进制用 Developer ID（Martin Riedl，TeamID KU3N25YGLU）签名；发布者说明 zip 已签名、安装器 pkg 另做公证 |
| 最低 macOS | 12（Mach-O `minos 12.0`） |
| 大小 | arm64 约 57 MB，x86_64 约 68 MB（两个 zip 合计） |
| 位置 | `~/.local/share/bili2nb/tools/`（与工作目录无关；环境变量 `BILI2NB_TOOLS_DIR` 可改，仅供高级用法/测试）。选这里而不是 `~/Library/Application Support`：路径无空格、与 `~/.local/bin` 同一族，且不会和可由用户移动的工作目录混在一起 |
| 校验 | 先核对固定的 SHA-256，再解压；不一致重下一次，仍不一致 → 退出码 16，不解压不使用；解压后分别运行 `-version` 冒烟测试，通过才换进目标目录 |
| 权限 | 不用 sudo，不改系统目录，不改 PATH；bili2nb 自己在 PATH 之后查这个目录（`doctor` 会显示用的是哪一份） |
| 网络 | 该站偶尔中途断开，脚本用 `curl -C -` 续传最多 8 次；失败不阻止安装，但结尾会打印"bili2nb 还没有准备好"。需要代理时先在终端里开好（curl 认 `https_proxy` / `ALL_PROXY`） |
| `--dry-run` | 计划里写明主机、版本、大小、目标目录，什么都不下载 |
| `--no-system-packages` | 不下载（结尾提示还缺 ffmpeg，退出码 14） |
| `--uninstall` | 删除该目录并说明 |
