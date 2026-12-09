# bili2nb

[English](README.en.md) | **简体中文**

[![CI](https://github.com/zvision755/Bili2NotebookLM/actions/workflows/ci.yml/badge.svg)](https://github.com/zvision755/Bili2NotebookLM/actions/workflows/ci.yml)

把一个公开的 B 站视频，变成可以直接喂给 NotebookLM（或腾讯 ima 等任何知识库）的音频 + 关键帧 PDF。**直接给命令一个链接或 BV 号就会开始转换**（本地完成，不需要登录 Google）：

```
bili2nb <B站链接 或 BV号>
```

它会下载音频、抽取关键画面生成 PDF，最后整理出**一个文件夹** `<输出目录>/<BV号>-upload/`：每个分 P 一个音频（`P113 分P标题.m4a`）加一个 PDF（`P113 分P标题.pdf`），文件名按播放顺序排序，直接整个拖进 NotebookLM、腾讯 ima 或其它知识库即可（不用逐个文件夹找文件、不用改名）。命令的最后两行是这个文件夹的路径和 `file://` 链接。

转换结束后，在终端里它会依次问你两件事（都可以直接跳过）：**要不要合并分 P**（文件数超过 NotebookLM 每个笔记本的来源上限时用，合并结果放进文件夹里的 `merged` 子文件夹，根目录的单集文件原样保留，并告诉你先传哪些、再从哪个分 P 开始传），以及**要不要自动上传**到 NotebookLM（默认不上传）。**登录 Google 和自动上传都是可选的**：只有你选择自动上传时才会检查登录、引导登录，之后才新建笔记本、上传、等待 READY 并打印笔记本链接。非终端运行（管道、`--json`）只转换，不合并也不上传，除非用参数明确要求。`bili2nb convert <链接>` 只做转换（不问任何问题），`bili2nb import <链接>` 明确要求自动上传。

**核心功能和自动上传是两个层次**：默认安装只含「转换、合并、产物管理（`artifacts` / `status` / `jobs` / `clean`）」所需的依赖，**不装 notebooklm-py 和 Playwright，不需要登录 Google，也能完整使用核心功能**；自动上传是**可选组件**（`bili2nb[upload]`，安装方法见下），没装时选了上传只会在转换完成之后以退出码 **32**（`UPLOAD_COMPONENT_MISSING`）提示怎么装，已转换的文件原样保留，随时可以手动拖进知识库。

**多 P 视频默认处理全部分 P**：每个分 P 各自生成音频和 PDF；自动上传时所有分 P 只进**同一个**笔记本。转录和总结都由 NotebookLM 自己完成，本地不跑 Whisper、不调用任何 LLM。

> 本机命令行。**macOS** 做过完整真实验证（含真实 NotebookLM 导入）；**macOS / Windows / Linux** 都由 GitHub Actions 自动测试（安装、离线测试、`doctor`、全局命令启动），但 Windows、Linux 上的真实 Google 登录与 NotebookLM 导入尚未验证。只处理你有权访问的公开视频；请遵守 B 站与版权规定，媒体文件只保存在本机。
> 可选的自动上传依赖**非官方**库 [notebooklm-py](https://github.com/teng-lin/notebooklm-py)（已固定 0.8.6），Google 可能随时改动接口导致失效。它不属于核心验收范围：真实 NotebookLM 导入只在 macOS 上手工验证过，其余都是 mock 测试，不能当作真实验收。

## 一键安装

> **状态：待发布。** 一键脚本目前只在本地分支，尚未推送到 GitHub，下面的链接发布后才会生效；在此之前请用下面「快速开始」的手动方式。脚本只在 macOS arm64 上做过真实（沙盒）安装验证，其余平台**待验证**，详见 [docs/INSTALLER.md](docs/INSTALLER.md)。

macOS / Linux（x86_64、arm64）：

```sh
curl --proto '=https' --tlsv1.2 -fsSL https://raw.githubusercontent.com/zvision755/Bili2NotebookLM/main/install.sh | sh
```

Windows（PowerShell，x64；Windows ARM64 目前不支持原生安装）：

```powershell
irm https://raw.githubusercontent.com/zvision755/Bili2NotebookLM/main/install.ps1 | iex
```

脚本会先打印"将要做什么"，自动装 uv（官方安装器）、缺失的 ffmpeg（macOS 自动下载已签名的静态版放进 `~/.local/share/bili2nb/tools`，不需要 Homebrew；Linux 用 apt/dnf/pacman/zypper，Windows 用 winget；需要 sudo 时会先问你），再用 uv 装出 `bili2nb` / `bili2notebooklm` 两个命令（不需要自己装 Python 或 git），最后运行 `bili2nb doctor`。默认**只装核心**（转换、合并、产物管理），不下载 notebooklm-py / Playwright；装完直接 `bili2nb <链接>` 就能转换，不需要登录 Google。想要自动上传，加 `--with-upload`（PowerShell：`-WithUpload`；也可设环境变量 `BILI2NB_WITH_UPLOAD=1`），之后你自己运行 `bili2nb setup` 登录 Google（脚本**不会**替你登录）。想让安装脚本顺便把某个文件夹设为工作目录，加 `--work-dir 目录`（PowerShell：`-WorkDir 目录`）；它只记录这个目录，不登录。

- 想先看清楚再跑：先下载 `install.sh`（或 `install.ps1`），读完后运行；加 `--dry-run`（PowerShell：`-DryRun`）只打印计划、不做任何改动。
- 以后想补装自动上传：重新运行同一条命令并加上 `--with-upload`（`-WithUpload`）。
- 不想被询问：加 `--yes`（`-Yes`）；不想让脚本动系统包：加 `--no-system-packages`（`-NoSystemPackages`）。通过管道传参数：`... | sh -s -- --yes`。
- 重新运行同一条命令就是升级。卸载：`sh install.sh --uninstall`（PowerShell：`.\install.ps1 -Uninstall`），或 `uv tool uninstall bili2nb`；不会删你的工作目录和 Google 登录状态。

## 快速开始（手动安装）

需要先装三样东西：**uv**（Python 工具管理器）、**ffmpeg**、**git**。下面每一步都只需做一次。

### Windows（PowerShell）

```powershell
# 1. 安装 uv、ffmpeg、git（装完请关闭并重新打开 PowerShell）
winget install --id astral-sh.uv -e
winget install --id Gyan.FFmpeg -e
winget install --id Git.Git -e

# 2. 获取代码并安装（装成全局命令，不需要激活虚拟环境）
git clone https://github.com/zvision755/Bili2NotebookLM.git
cd Bili2NotebookLM
uv tool install . --overrides overrides.txt
uv tool update-shell          # 然后再关闭并重新打开 PowerShell

# 3. 检查环境（缺什么会告诉你怎么装）
bili2nb doctor

# 4. 首次设置（选工作目录；装了上传组件才会引导登录 Google），之后直接用
bili2nb setup
bili2nb BV1VV4y1V7Pz
```

（以下只在装了可选的自动上传组件后才用到。）三个系统的登录方式一致：自动使用你电脑上已装的**系统浏览器**（Windows 优先 Edge，其次 Chrome；macOS / Linux 优先 Chrome，其次 Edge），**不会下载浏览器内核**。想指定就 `bili2nb setup --browser msedge`（或 `chrome`）。工作目录默认是 `%APPDATA%\Bili2NotebookLM`。

### macOS（终端）

```bash
# 1. 安装 uv、ffmpeg、git（手动路线用 Homebrew；没有 Homebrew 先装：https://brew.sh。
#    想免 Homebrew：用上面的一键安装，它会自己下载 ffmpeg）
brew install uv ffmpeg git

# 2. 获取代码并安装（装成全局命令，不需要激活虚拟环境）
git clone https://github.com/zvision755/Bili2NotebookLM.git
cd Bili2NotebookLM
uv tool install . --overrides overrides.txt
uv tool update-shell          # 然后重新打开终端

# 3. 检查环境
bili2nb doctor

# 4. 首次设置（选工作目录；装了上传组件才会引导登录 Google），之后直接用
bili2nb setup
bili2nb BV1VV4y1V7Pz
```

（装了可选的自动上传组件后才需要登录。）登录自动使用已装的 **Chrome**（没有则 Edge），不会下载浏览器内核；想指定就 `bili2nb setup --browser msedge`。工作目录默认是 `~/Library/Application Support/Bili2NotebookLM`。

### Linux（Debian / Ubuntu 为例）

```bash
sudo apt update && sudo apt install -y git curl ffmpeg fonts-wqy-microhei   # fonts-wqy-microhei：让 PDF 封面中文能嵌入字体
curl -LsSf https://astral.sh/uv/install.sh | sh      # 安装 uv，装完重新打开终端
git clone https://github.com/zvision755/Bili2NotebookLM.git
cd Bili2NotebookLM
uv tool install . --overrides overrides.txt
uv tool update-shell                                  # 然后重新打开终端
bili2nb doctor
bili2nb setup                                         # 只选工作目录；装了上传组件后，登录 Google 需要图形桌面环境（自动使用已装的 Chrome / Edge，不下载浏览器内核）
```

### 装好之后

```bash
bili2nb <B站链接 或 BV号>          # 转换（不需要登录）；之后在终端里问你要不要合并、要不要自动上传（命令名也可以写成 bili2notebooklm）
bili2nb convert <链接或BV号>       # 只转换：音频 + 关键帧 PDF，整理成可直接拖进知识库的文件夹；不问任何问题
bili2nb import <链接或BV号>        # 明确要自动上传到 NotebookLM（先转换，再检查登录）
bili2nb doctor                    # 随时检查环境；加 --online 会真实连一次 NotebookLM
bili2nb --version                 # 显示版本和构建（提交号、日期），用来确认装的是哪一版
```

### 常见问题

- **提示找不到 `bili2nb` 命令**：执行过 `uv tool update-shell` 后要**重新打开终端**；仍不行就运行 `uv tool dir --bin` 看命令装在哪，把那个目录加进 PATH。
- **`bili2nb doctor` 报 ffmpeg 缺失 / 命令一开始就提示 `[TOOL_MISSING]`**：macOS 重新运行安装器（它会自动下载 ffmpeg；需要代理上网时先在终端开好代理），或 `brew install ffmpeg`；用 Homebrew/winget 装完要重新打开终端让 PATH 生效。
- **更新到新版本**：`git pull`，然后 `uv tool install --force . --overrides overrides.txt`。
- **卸载**：`uv tool uninstall bili2nb`（登录状态在 `~/.notebooklm`，工作目录里是任务记录，需要时可手动删除）。
- Windows / Linux 目前主要靠自动测试（GitHub Actions）验证，真实登录与导入欢迎反馈问题。

## 安装说明（详细）

需要：[uv](https://docs.astral.sh/uv/) 和 `ffmpeg`（macOS：重新运行安装器会自动下载，或 `brew install ffmpeg`；Windows：`winget install ffmpeg`，装完重开终端）。

```bash
cd Bili2NotebookLM
uv tool install . --overrides overrides.txt   # 装出两个同样的命令：bili2notebooklm 和 bili2nb
uv tool update-shell         # 若提示 PATH 没配置，执行一次后重开终端
bili2notebooklm --help
```

**不需要激活虚拟环境，也不需要进入项目目录**：`uv tool install` 会给本工具单独建一个隔离环境（依赖都装在里面，不污染系统 Python），并在 `~/.local/bin`（Windows 为对应的 uv 工具目录）放一个启动器，启动器直接指向那个环境里的 Python。所以装完后随便开一个终端，输入 `bili2nb ...` 就能用，和 yt-dlp 一样。

`--overrides overrides.txt` 用来去掉 scenedetect 附带的重复 OpenCV 包（`opencv-python` 与 `opencv-python-headless` 共用同一个 `cv2` 目录，会互相冲突）。

更新代码后重装：`uv tool install --force . --overrides overrides.txt`。卸载：`uv tool uninstall bili2nb`。

**要用自动上传（可选）**：在项目目录里加上 `upload` 额外依赖重装，它会装 notebooklm-py（固定 0.8.6）、curl_cffi 和 Playwright（只用于登录，且用系统浏览器、不下载浏览器内核）：

```bash
uv tool install --force ".[upload]" --overrides overrides.txt
bili2nb doctor        # 会多出上传相关检查
bili2nb setup         # 选工作目录并登录 Google
```

没装时：`convert`、`prepare`、`run --no-upload`、`artifacts`、`status`、`jobs`、`clean`、`doctor`、`setup` 都照常可用（`setup --json` 任何情况下都不会等待输入；不带 `--json` 的 `setup` 只选工作目录，不引导登录）；需要上传组件的命令（`import`、`run --upload`、`auth login` / `auth check`、`verify`、`retry`）会先完成能做的转换，再以退出码 32 退出并提示安装命令。

## 用法（像 yt-dlp 一样）

```bash
bili2notebooklm "https://www.bilibili.com/video/BV1VV4y1V7Pz"   # 链接
bili2notebooklm BV1VV4y1V7Pz                                    # 或只给 BV 号（也支持 av 号）
bili2notebooklm BV1VV4y1V7Pz?p=3                                # 只处理第 3 个分 P（也可 --part 3；还可 --part 8-27 选一段）
bili2notebooklm --json --keep-files BV1VV4y1V7Pz                # 选项放前面也行
```

直接跟链接/BV 号（2026-11-16 起）是"先转换，合并和上传都可选"的三步流程：

1. **转换**：下载音频、生成关键帧 PDF，得到上传文件夹 `<输出目录>/<BV号>-upload/`。这一步**不检查登录、也不引导设置**，第一次运行也不会被拦去登录。
2. **问是否合并**（只在终端里问，且分 P 多于 1 个）：先显示当前有多少个文件。可以跳过；选合并时可以填"最多多少个来源"（默认 300）和"单个文件最多多少 MB"（默认 190），回车用默认值。文件数本来就不超过上限时会说明"无需合并"，你仍可坚持合并成更少的文件。
3. **问是否自动上传**（只在终端里问，默认不上传）：不上传就只打印文件夹路径和可点击地址；选了上传才检查登录（需要时引导登录）、再上传。分 P 多于 1 个时会先警告"多 P 视频建议手动上传"，让你再确认一次（默认否）。

已经用参数给出的选择不再询问：`--merge` / `--no-merge`、`--source-limit N`、`--max-file-mb N`（给了后两者之一就视为要合并）、`--upload` / `--no-upload`。`--json` 的输出里有 `upload_dir`、`merged`、`merged_dir`、`merged_file_count`、`uploaded` 等字段。要自动上传、不要任何提问，用 `bili2nb import <链接>`（它先转换，再检查登录；分 P 多时在终端里确认一次，非终端只打印警告并继续）。同一视频再次上传会直接返回原笔记本，不会重复创建。

### 多 P 视频

> **使用建议：分 P 很多的视频（几十集以上）推荐手动上传。** 先 `bili2nb <链接或BV号>`（或 `bili2nb convert <链接或BV号>`），在"要不要自动上传"处选跳过，再把生成的 `<BV号>-upload` 文件夹里的文件拖进 NotebookLM 网页（见下文「转换」）。实际使用中，一个 120 个分 P 的视频自动上传到 170 多个来源后反复断线、无法续传，剩下的文件手动拖进去则又快又没有卡住。自动上传（`bili2nb import <链接>`，或在默认流程里选上传）更适合单个视频或分 P 较少的情况。

```bash
bili2nb BV1xxxxxxxxx            # 没有指定 P：转换这个视频的全部分 P（之后可选合并、可选上传；上传时只建 1 个笔记本）
bili2nb "BV1xxxxxxxxx?p=3"      # 只处理 P3（链接里的 p 优先于 --part）
bili2nb BV1xxxxxxxxx --part 3   # 同上
bili2nb BV1xxxxxxxxx --part 8-27     # 只处理 P8 到 P27（共 20 个分 P），仍然只建 1 个笔记本
bili2nb BV1xxxxxxxxx --part 1,3,5    # 只处理 P1、P3、P5
bili2nb BV1xxxxxxxxx --part 1-3,7    # 混合写法：P1、P2、P3、P7
bili2nb BV1xxxxxxxxx --audio-only   # 每个分 P 只上传音频
```

`--part` 的写法：单个数字、范围 `a-b`、逗号列表，或它们的组合；重复的会去掉，并按升序处理。`0`、负数、倒序范围（`5-3`）、空项（`1,,2`）、字母等写法会直接报错（退出码 10，`INVALID_URL`），不会碰网络。链接里的 `?p=N` 始终优先于 `--part`。`convert` 与 `import` 用法一致。

- 选了多个、但不是全部分 P：任务以所选集合为单位记忆（同一选择再次导入会复用原笔记本；换一个选择就是另一个任务、另一个笔记本）。只选 1 个分 P 与以前的 `--part N` 完全一样。选中了全部分 P 等同于不写 `--part`。
- 来源标题里的 `P08｜…` 始终是视频里真实的分 P 序号；超额合并时，不连续的选择会写成 `P01+P03+P05` 这样的真实成员，而不是假装连续。

- 一个 3 P 的视频会得到 1 个笔记本、6 个来源：`P01｜第一集｜音频`、`P01｜第一集｜关键帧PDF`、`P02｜…`。某个分 P 没有有效画面时，只上传它的音频并给出提示。
- **先全部转换，再建笔记本**：所有分 P 都在本地转换、校验完、上传计划确认可行之后，才会在 NotebookLM 里创建笔记本。某个分 P 下载失败时云端什么都不会创建，已完成的分 P 下次直接复用（`bili2nb retry <job_id>`）。
- 中断（Ctrl+C）或上传中途失败后 `retry` 只继续没完成的来源，不会重复建笔记本、不会重传已成功的来源。
- 无法确定总分 P 数（B 站接口不可用）时，不会悄悄只处理 P1，而是报错并提示用 `--part` 指定（如 `--part 3` 或 `--part 1-5`）。
- 每个分 P 的产物独立保存在 `<输出目录>/<BV号>/P01_标题/`，顶层 `manifest.json` 记录全部分 P 的状态；`--force-new` 只会新建一个笔记本。

### 笔记本来源数量限制

NotebookLM 每个笔记本有来源数量上限（免费账号目前是 50 个，付费等级更高）、单文件上限 200 MB。工具从你的账号**读取实际上限**（读不到时按 50 保守处理，并给出提示），然后：

1. 放得下：每个分 P 各传音频和 PDF（默认，也是网络不稳时最稳妥的方式：断一次只损失一个小文件）。
2. 放不下：**只合并到刚好不超限**，并且音频和 PDF **对齐**。把连续的分 P 切成 g 个大小均衡（相差不超过 1）的组；每一组的音频合并成 1 个来源、PDF 合并成 1 个来源，两者覆盖完全相同的分 P（“第 X 组 = P01–P05 的音频和 PDF”）；只有 1 个分 P 的组仍是原来的逐 P 来源。g 取**让来源总数不超限的最大值**，所以合并得最少。单个合并文件 ≤ 190 MiB：某组的合并音频或 PDF 超过它，就把这一组（音频和 PDF 一起）对半拆开。合并 PDF 带每个分 P 的书签，开头有目录页，列出各分 P 在合并音频里的起始时间。逐 P 的原文件仍保留在本地。例子（账号上限 50）：
   - 30 个分 P（逐 P 要 60 个来源）：g=25，5 组两个分 P、20 组单个分 P，共 25 个音频 + 25 个 PDF = 50 个来源。
   - 132 个分 P：g=25，7 组 6 个分 P、18 组 5 个分 P，共 50 个来源。
   - 30 个分 P、上限 31：g=16 要 32 个来源，所以取 g=15（每组 2 个分 P），共 30 个来源。
   - 上限 2：只有 1 组（1 个音频 + 1 个 PDF），前提是它们都 ≤ 190 MiB。
3. 合并到体积上限允许的最少来源数后仍超限：**在创建笔记本之前**报错（退出码 27），写明需要多少来源、上限是多少，建议用 `--part`（如 `--part 1-20`）缩小范围。**绝不会**自动拆成多个笔记本。

> 为什么不一口气合并成最少：真实试验里，一个 122 MB 的合并音频在这台机器到 Google 的网络上连续 4 次传输中途断开、22 分钟都没传完；小文件断一次损失很小。所以默认让文件尽量小。

**模拟小额度：`--source-limit N`**（`import` 专用，N ≥ 2）。按“账号最多 N 个来源”来规划，用来在付费账号上预演免费账号（50 个来源）的合并行为：

```bash
bili2nb import BV1xxxxxxxxx --source-limit 50
```

实际生效的上限是 `min(账号读到的上限, N)`，只会更严、不会放宽；生效时 `--json` 的 `upload_plan.limit_origin` 为 `override`、`source_limit` 为有效值。它不改变任务键：同一选择已有任务时沿用原计划并提示，要按新上限重做请加 `--force-new`。

**可选：`--merge-sources`**（只对一次选中 ≥ 2 个分 P 的 `import` 有意义，`convert` 没有）。来源数量放得下时默认仍是逐 P 上传，放不下时也只做最小合并；加上 `--merge-sources` 则无论是否超额，都把连续分 P 合并成**尽量少**的来源（音频、PDF 各自独立按单文件 ≤ 190 MiB 贪心分组，标题如 `P08-P27｜音频`，合并 PDF 的目录页列出各分 P 在合并音频里的起始时间）。

```bash
bili2nb BV1xxxxxxxxx --part 8-27 --merge-sources
```

- 它**不改变任务键**：同一视频、同一选择已有任务（不论是逐 P 还是合并导入的）就直接复用，不会重做；想按合并方式重新导入，请加 `--force-new`（会新建 1 个笔记本）。
- 选中的分 P 只有 1 个时，开关被忽略并给一行提示。
- 取舍：来源数少（上传的固定开销小、断点续传检查点少），但**在网络不稳时大文件上传失败的代价更大，可能反而更慢**——失败时重传的是整个大文件，且在 NotebookLM 里引用只会指向“合并音频”，要靠 PDF 目录页的时间点对应到具体分 P。是否更快见 [docs/V1.2_MERGE_SOURCES.md](docs/V1.2_MERGE_SOURCES.md)。

### 第一次使用：设置工作目录和 Google 登录

**登录只在你要自动上传时才需要。** 第一次运行 `bili2nb import ...`（或在默认流程里选了自动上传）时，会在转换之后自动引导设置（也可以随时手动执行 `bili2notebooklm setup`）；只转换、合并、手动上传的人不需要做这一步：

1. **工作目录**：存放任务记录和临时文件。回车使用默认位置，也可以输入别的路径：
   - macOS 默认：`~/Library/Application Support/Bili2NotebookLM`
   - Windows 默认：`%APPDATA%\Bili2NotebookLM`
   - 想改位置：再运行 `bili2notebooklm setup`，或直接 `bili2notebooklm setup --work-dir D:\bili2nb`；也可用环境变量 `BILI2NB_HOME`（优先级最高）。
2. **Google 登录**：弹出浏览器，你自己登录 Google；工具只保存登录状态，不经过本工具、不进日志。之后无需重复登录（登录失效时会再提示）。不需要手工复制 Cookie，B 站公开视频也不需要 B 站 Cookie。
   - 默认使用本机已装的**系统浏览器**，本地检测、不联网：macOS / Linux 先 Chrome 后 Edge，Windows 先 Edge 后 Chrome；`bili2nb doctor` 的 `login-browser` 会显示检测结果。**不会下载浏览器内核。**
   - 想指定：`bili2nb auth login --browser chrome`（或 `msedge`）。
   - **检测不到 Chrome / Edge**：交互终端里会提示"请安装 Chrome 或 Edge；或明确同意后下载 Playwright Chromium（约 170 MB）"，你确认后才会下载；非交互时直接报错并给出办法，绝不静默下载。也可显式用 `--browser chromium`（下载失败时重新运行同一命令重试；需要代理先设置 `HTTPS_PROXY`）。
   - **每次登录都用全新的隔离浏览器 profile**（旧的先改名为 `browser_profile.bili2nb-old`，登录成功后才删除）：真机验证过，旧 profile 里残留的 Google 会话会让 SDK 几秒内抓取并关窗、缺 `__Secure-1PSIDTS`。登录页出现后请完成登录，并等待 NotebookLM 首页完整显示，不要手动关闭窗口。
   - **登录失败不会毁掉原有登录**：登录前备份 `storage_state.json`，登录后检查必需 Cookie（含 `__Secure-1PSIDTS`）是否齐全；不齐全、浏览器被关闭或超时（默认 5 分钟）、Ctrl-C 都视为"登录没有完成"，自动恢复原 `storage_state.json` 与旧浏览器 profile，并提示"原有登录状态保持不变"，重新运行 `bili2nb auth login` 即可。工具只会改名/删除它自己命名的目录，不会动你手动留下的其他目录。
   - **登录窗口连不上 Google**（终端出现 `net::ERR_CONNECTION_CLOSED` 等）：瞬时的连接中断会自动重试最多 2 次；仍失败时会说明是网络问题，不是浏览器问题。请确认这台电脑能在访客窗口打开 https://accounts.google.com ；用代理/VPN 时必须对所有程序生效（系统代理或 TUN 模式），只给浏览器装的扩展不行。
   - Linux 需要图形桌面环境；无桌面的服务器请在有桌面的机器上登录一次。
   - 暂不支持读取你已有浏览器里的 Google 登录状态（`--browser-cookies`）：它会读取浏览器里的全部 Google Cookie，隐私面更大，且各平台的 Cookie 加密/权限问题较多，见 [登录方案评估](docs/LOGIN_EVALUATION.md)。

非终端环境（脚本/`--json`）不会弹任何提问，缺登录时返回错误码 `AUTH_REQUIRED`。

### 转换：得到可直接上传的文件夹（`convert`，或默认流程的第 1 步，不需要登录 Google）

```bash
bili2notebooklm convert BV1VV4y1V7Pz --output ./out      # 缓存：./out/<BV号>/P01_标题/{audio.m4a, keyframes.pdf, manifest.json}
                                                         # 可直接上传：./out/<BV号>-upload/P01 标题.m4a、P01 标题.pdf …
```

`convert` 与 `import` 一样：没指定 P 就处理全部分 P。按分 P 存放的子目录（`<BV号>/P01_标题/`，每个里面都叫 `audio.m4a` / `keyframes.pdf`）是**缓存**：`import`、`retry`、`clean` 靠它工作，不要改动。给人用的是旁边的扁平文件夹 **`<BV号>-upload/`**：

- 每个分 P 一个音频 `P113 分P标题.m4a`，有关键帧 PDF 的再加一个 `P113 分P标题.pdf`；**不合并**，序号补零（至少 3 位）所以按文件名排序就是播放顺序；单 P 视频同样适用。
- 里面是真实文件（硬链接，不行就复制；不是符号链接），删掉任何一边都不会影响另一边。
- **累计**：包含这个 BV 号下目前缓存里转换成功的**所有**分 P，不只是本次选的。先 `--part 1-50` 再 `--part 51-120`，文件夹里就是全部 120 个。
- 再次运行只会替换**它自己生成的**文件（记录在隐藏的 `.bili2nb-upload.json`；Windows 上它带“隐藏”属性，默认看不到）；你放进去的其他文件不会被删除或覆盖，重名时新文件会加 ` (2)`。拖进知识库时选中里面的音频和 PDF 即可，`.bili2nb-upload.json` 只是 bili2nb 自己的记录，不用上传。根目录永远是逐 P 的全套单集文件；合并出来的文件放在 `merged/` 子文件夹里（见下节），`convert` 不会动它。
- 生成这个文件夹出错只会给一条警告，`convert` 仍然成功（退出码 0），缓存完好。不想要它：加 `--no-upload-folder`。`--json` 里多了 `upload_dir`、`upload_dir_url`、`upload_files`（文件名、路径、大小）等字段，原有字段不变。

`import` 也会先做同样的本地转换、生成同一个文件夹，然后才检查登录；上传失败时，错误提示会告诉你可以直接从这个文件夹手动上传。导入成功并自动清理本地文件时，文件夹里对应的文件（包括 `merged/` 里的）也会一起清掉（见下文「本地文件会被怎么处理」）。

其他选项：`--part N|a-b|a,b,c`、`--frames auto|slides|scene|none`、`--audio-only`、`--keep-files`、`--force-new`（为同一视频另建一个笔记本）；仅 `import`：`--merge-sources`（见上）。

### 合并成更少的文件，自己手动上传（`merged` 子文件夹；`prepare`，不需要登录 Google）

NotebookLM 每个笔记本有来源数量上限（免费账号 50，付费账号 300）。每个分 P 一个音频加一个 PDF，185 个分 P 就是 370 个文件，没法全拖进去。这时用默认流程里的"合并"（`bili2nb <链接>`，或加参数 `--merge --source-limit 300`），或者单独用 `prepare`：

```bash
bili2notebooklm prepare BV1VV4y1V7Pz [--part 1-20] [--source-limit 50] [--max-file-mb 190] [--merge-sources] [--json]
```

结果是同一个文件夹 `<输出目录>/<BV号>-upload/`：

- **根目录**：全部分 P 的单集文件，原样保留，不删、不改名。
- **`merged/`**：**只放被合并过的文件**（没被合并的分 P 不会复制进来）。例如 185 个分 P、上限 300：前 70 个分 P 两两合并，`merged/` 里是 35 个音频 + 35 个 PDF；根目录里 P071 到 P185 的 230 个文件保持不变。
- 结尾会告诉你怎么传：**先把 `merged/` 里的 70 个文件拖进 NotebookLM，再从根目录的 P071 开始，把 P071 及之后的 230 个文件接着拖进去**，两处合计 300 个，不超过上限；根目录里 P001–P070 的单集文件不用再传（已经包含在合并文件里）。
- 每个合并文件不超过 `--max-file-mb`（默认 190，NotebookLM 的上限是 200）。合并是"对齐的均衡分组"（音频和 PDF 的分组边界一致）。文件名按播放顺序排序，如 `P001-P002 标题.m4a`。
- 重新合并（换了参数）会先清掉旧的 `merged/` 内容，不会新旧混在一起；`merged/` 里的文件也记录在隐藏的 `.bili2nb-upload.json` 里，`bili2nb clean` 认得它，你自己放进去的文件不会被动。
- 文件数本来就不超过上限时，默认流程会说明"无需合并"（你仍可坚持合并成更少）；`prepare` 在放得下时不生成 `merged/`，直接拖根目录的文件即可。

`prepare` 的 `--source-limit` 默认 50（免费账号），默认流程里合并的默认值是 300，都可以按你的账号调整；`--merge-sources` 合并成尽量少的文件。打印的最后两行是文件夹的路径和 `file://` 链接：macOS 终端里按住 Cmd 点击（Windows Terminal 里 Ctrl 点击）即可打开。`prepare` 和合并步骤不读取也不创建任何登录状态，不碰任务数据库，没登录过的电脑也能用。

> Windows 说明：默认目录、ffmpeg 提示和登录流程已按 Windows 适配，但本项目目前只在 macOS 上做过真实验证；Windows 上若遇到问题请反馈。

## 给 Agent 使用（非交互、可恢复、无头）

完整约定见 [docs/AGENT_GUIDE.md](docs/AGENT_GUIDE.md)。要点：

- 所有命令加 `--json`：stdout 一行 JSON。失败固定为 `{"status":"failed","error_code","exit_code","retryable","message",…}`，Agent 按 `retryable` 决定是否原样重试。
- **并发安全**：同一视频同一时间只允许一个写命令（`convert`/`prepare`/`run`/`import`/`retry`）；另一个进程占用时退出码 **29**（`BUSY`，可重试），`--wait 秒数` 可排队等待。锁由操作系统管理，进程被杀后自动释放。
- **中断恢复**：SIGTERM / SIGHUP 等同 Ctrl-C，保存断点并以 130 退出，`bili2nb retry <job_id>` 续传。
- **转换完成但上传慢/失败**：`bili2nb artifacts <URL|BV> --output DIR --json`（离线、只读、无需登录）返回所有已转换分 P 的音频/PDF 绝对路径、`<BV>-upload/` 和 `merged/` 文件清单；Agent 可直接用 Browser Skill 在真实 Chrome 的 NotebookLM 网页上传，无需重新转换。没有产物时退出码 **31**。
- **核对云端**：`bili2nb verify <job_id> --json` 只读取来源列表，比对任务记录（0 全部 READY / 22 缺失或出错 / 23 仍在处理）。

## Language / 语言

所有提示（进度、报错与修复建议、`doctor`、交互提问、`--help`）都有**简体中文**和**英文**两套，自动选择：

1. 设了环境变量 `BILI2NB_LANG` 就以它为准：`en` 或 `zh`（不分大小写；`en_US`、`zh_CN`、`zh-Hans` 等写法也认）。
2. 否则看系统语言：中文环境用中文，其他语言或检测不到时用英文。macOS / Linux 依次看 `LC_ALL` > `LC_MESSAGES` > `LANG`；macOS 上这些没设或为 `C` 时，再取系统首选语言列表的第一项；Windows 看界面（UI）语言。

```bash
BILI2NB_LANG=en bili2nb doctor        # 只这一条命令强制英文（Windows PowerShell：$env:BILI2NB_LANG = 'en'）
```

`--json` 的字段名、错误码和状态码在两种语言下完全相同；视频标题不翻译。安装脚本的"工作目录"询问遵循同一规则（安装脚本其余输出一律是英文）。英文 README：[README.en.md](README.en.md)；`docs/` 下的其他文档只有中文。

## 依赖

| 类别 | 依赖 | 说明 |
|---|---|---|
| Python | **≥ 3.11** | 完整测试在 CI 的 3.11 与 3.12 上通过（Ubuntu、Windows；macOS 为 3.12）；`uv tool install` 默认会选 3.14，Ubuntu 的 README 安装块实测以 3.14.4 安装并通过 `doctor` 与 smoke，开发机另用 3.14.7 跑过完整测试；3.13 / 3.15 未实测 |
| 系统工具 | **ffmpeg + ffprobe**（实测 9.0.2） | 用于音频校验/必要时转码；不会随 Python 包安装；macOS 的一键安装会自动下载，也可自行装（先查 PATH，再查 `~/.local/share/bili2nb/tools`） |
| B 站下载 | `yt-dlp`（Python 包，锁定 2026.10.26，要求 ≥ 2026.1.1） | 作为库调用，**不需要单独装 yt-dlp 命令**；B 站改版时升级它即可 |
| 自动上传（**可选**，`bili2nb[upload]`） | `notebooklm-py[browser,impersonate]` **==0.8.6**（非官方，MIT） | 默认安装**不含**；带 playwright（仅登录用）和 curl_cffi（上传必须）；`--browser chrome` 用系统 Chrome，无需下载浏览器 |
| 画面处理 | `opencv-python-headless`、`numpy`、`scenedetect` | 见下 |
| PDF | `reportlab`（生成）、`pillow`（读图片尺寸）、`pypdf`（校验） | 见下 |
| 命令行 | `typer` | |

没有 Whisper / OCR / 大模型依赖。默认（核心）安装主要是 OpenCV 等画面处理依赖；加上可选的上传组件会再多装 Playwright、curl_cffi 等（体积以 `uv tool install` 实际下载为准，本文不再给固定数字）。

## convert 怎么把视频变成"关键帧 PDF"

1. **下载**（yt-dlp）：只取**音频流**（m4a/AAC）和**≤720p 的纯视频流**（优先 H.264，仅用于取帧，不合并、不保存整段视频）。
2. **音频**（ffprobe/ffmpeg）：AAC/MP3 **原样保留，不重新压缩**；校验时长（防截断）和可解码。只有格式不对，或超过 NotebookLM 200 MB 上限时才转码（超限时用 96 kbps，**绝不截断**）；仍超限则明确报错。
3. **选帧**（OpenCV，默认 `auto` 模式）：每 2 秒（超 30 分钟为 3 秒）顺序解码一帧，缩成 160×90 灰度缩略图，**忽略画面底部 14%（烧录字幕区）**：
   - 画面连续稳定（变化 ≤1%）才算"一页稳定的幻灯片"；与当前页相比变化 >4% 视为新页，并保留该页最完整的稳定状态；
   - 过滤全黑/纯色帧；与已保留帧相似（≤2%）的视为重复；
   - 若检测到的页数太少（< 视频分钟数/2，至少 3），补充定时取帧并**给出 warning**，不会悄悄当成"没有画面"；
   - 最多 150 张，超过则均匀抽稀。
   - **PySceneDetect 只在 `--frames scene` 模式使用**（AdaptiveDetector）；失败时自动退回定时取帧并给 warning。
4. **出图**：对选中的时间点，用 OpenCV 从视频里取**原分辨率整帧**（通常 1280×720），存 JPEG（质量 88）。
5. **成 PDF**（ReportLab）：封面（标题、UP 主、原视频链接、时长、截图数；中文用**嵌入的字体子集**）+ 每页一张截图，页首带**可点击的时间戳**（跳回 B 站对应时间）和书签；JPEG 原样嵌入，不二次缩放压缩。随后用 pypdf 重新打开校验页数、大小和封面文字。

## 体积怎么控制

- **音频**：不主动压缩，大小就是 B 站音频流本身（实测约 130–320 kbps：6 分钟 6.1 MB、20 分钟 47 MB、38 分钟 37 MB）。上限 200 MB，超过才降码率转码。
- **PDF**：我们选择**可读性优先，不为缩小体积降画质**。体积 ≈ 截图数 × 约 140–240 KB（实测 14 张 2.3 MB、42 张 10 MB）。能控制体积的只有这几项：页数上限 150、相似页去重、取帧间隔、只取 ≤720p 视频流；最坏情况约 150 × 240 KB ≈ 36 MB，远低于 200 MB 上限。
- 上传用 2 MB 分块断点续传，大文件在不稳定网络下也能传完。

## 本地文件会被怎么处理

`import` 成功后，本地的音频 / 关键帧 PDF 已经没用了，工具会**自动清理**，避免磁盘越用越满：

- **什么时候清**：任务整体完成之后，并且已经**核对过云端笔记本确实包含所有记录的来源**（多 P：全部来源都在且 READY；单 P：来源 ID 都在笔记本里）。核对没通过则**不清理**，文件保留并给出警告。清理发生在整个任务最后，不是边传边删。
- **清什么**：只清**本次任务自己用到的**各分 P 文件夹（包括从缓存复用来的）、合并来源用的 `_merged/`，以及清空后的批次清单和 `<BV>/` 文件夹。同一个 `<BV>/` 里**本次没选中的分 P**（例如你之前用 `convert` 生成的）和其它无关文件**原样保留**，批次清单只改成描述剩下的分 P；所以导入别的分 P 不会误删你用 `convert` 做好的产物。所有待删路径必须在输出根目录之内，符号链接或越界路径一律跳过。清理出错只会给警告，不会让已成功的导入变失败。
- **`<BV号>-upload/` 文件夹**：清理各分 P 文件夹时，会同时删除这个文件夹里**由 bili2nb 自己生成、并且指向被清掉的分 P** 的文件（`<BV号>/` 整个被清空时就是全部）；你放进去的其他文件绝不会动，文件夹里还有别的东西时会保留文件夹本身。文件是硬链接，所以删哪一边都不会损坏另一边。
- **不清理**：用了 `--keep-files` 或 `--output`（你明确想保留文件）；失败 / 中断的任务（`retry` 续传需要这些文件）；直接返回已有笔记本的重复导入。
- **看结果**：`--json` 里有 `cleanup`（`status`：`done` / `skipped` / `kept` / `failed_verify`，`freed_bytes`，`removed`，`kept_other_parts`），普通输出里有一行"释放了多少空间"。
- **手动清理遗留文件**：失败后被新任务取代的旧任务、核对未通过而留下的文件，可以用 `clean`：

```bash
bili2notebooklm clean               # 只列出（预览），不删除
bili2notebooklm clean --dry-run     # 同上，明确写出“只预览”（不能和 --yes 同用，否则报错且不删除）
bili2notebooklm clean --yes         # 真正删除上面列出的
bili2notebooklm clean <job_id> --yes   # 只清这个任务（唯一能清"最新失败任务"的方式）
bili2notebooklm clean --json        # 机器可读（stdout 只有一个 JSON）
```

  `clean` 不会碰：正在运行的任务、还能 `retry` 的最新失败任务（除非你点名 job id）、`--keep-files` / `--output` 保留的位置、输出根目录之外的任何东西；它只更新任务库里的 `files_cleaned`。`clean` 不联网，不核对云端，所以云端核对未通过留下的文件只会在你点名 job id 时才删。

## 失败后怎么办

任务状态保存在你的工作目录里（默认见上文，文件名 `jobs.sqlite`；用 `bili2notebooklm setup` 或环境变量 `BILI2NB_HOME` 可以改位置）。

```bash
bili2notebooklm jobs                 # 查看历史任务
bili2notebooklm status <job_id>      # 查看某个任务
bili2notebooklm retry <job_id>       # 从上次检查点继续，不会重复建本/重复上传
```

对限流与网络错误，工具会最多自动尝试 8 次（等待 2、4、8、16、30、30、30 秒，略带随机抖动），仍失败则保留任务，等你 `retry`。失败原因（含底层网络错误）见 `bili2nb status <job_id>` 的 detail，完整过程在工作目录的 `logs/<job_id>.log`（不含 Cookie/令牌）。读取来源列表这类只读请求在内部另有最多 6 次重试（笔记本来源很多时这个大响应容易中途断开），一次运行里只完整读一次列表。Ctrl-C 会把任务标成中断，同样可 `retry`。

### 没装上传组件（UPLOAD_COMPONENT_MISSING，退出码 32）

默认安装不含自动上传。选了上传（`import`、`run --upload`）时，工具会**先完成转换**，再以 32 退出，并给出安装命令和 `upload_dir`；`--json` 里 `retryable` 为 `false`（装好上传组件之前重试没有意义）。装好后用 `bili2nb retry <job_id>`（或重新 `import`）即可，不会重复转换。

### 登录失效（AUTH_REQUIRED，退出码 20）

`bili2nb <链接>`（默认流程，不选自动上传时）和 `convert` 不受影响；`import`（或选了自动上传）会在转换完成之后检查登录并报 `AUTH_REQUIRED`，已转换的文件还在，随时可以手动上传。修复：

```bash
bili2notebooklm auth login --browser chrome
bili2notebooklm retry <job_id>       # 或直接重新 import
```

### 退出码

| 码 | 含义 | 码 | 含义 |
|---|---|---|---|
| 10 | URL 无效 | 21 | 创建笔记本失败 |
| 11 | 视频不可用 | 22 | 上传失败 |
| 12 | 媒体处理失败 | 23 | 来源未能 READY |
| 13 | 缺少 ffmpeg 等工具 | 24 | 被限流 |
| 14 | 磁盘空间不足 | 25 | 网络错误 |
| 20 | 需要重新登录 | 26 | SDK 版本/接口不兼容（已在任何云端写入前安全停止，见 [SDK 私有接口清单](docs/SDK_PRIVATE_API.md)） |
| 27 | 来源数量/大小超出账号上限（即使合并分 P 也装不下；**未创建任何笔记本**） | 30 | 找不到任务 |
| 28 | 该视频的分 P 与已有任务记录不一致（用 `--force-new` 重新导入） | 130 | 被用户中断 |
| 29 | 同一视频正在被另一个 bili2nb 进程处理（可重试；加 `--wait 秒数` 排队等待） | 31 | 该视频还没有可用产物（先运行 convert；`artifacts` 子命令返回） |
| 1 | 内部错误 | 32 | 没装可选的自动上传组件（转换已完成且保留；按提示装 `bili2nb[upload]` 后重试） |

## 凭证与隐私

- **Google 登录**：由你本人在浏览器里完成，不需要、也不接受手工粘贴 Cookie。登录状态由 `notebooklm-py` 保存在 `~/.notebooklm/profiles/<profile>/storage_state.json`（Windows：`%USERPROFILE%\.notebooklm\...`；可用环境变量 `NOTEBOOKLM_HOME` 改位置）。这个文件相当于你的登录凭证：**本工具不读取其内容、不打印、不复制**，任务库和 `--json` 输出里也没有 Cookie。
- **B 站**：只处理公开视频，下载不使用任何登录信息。
- **登录失效**：`import`（或在默认流程里选了自动上传）会在转换之后、上传之前报 `AUTH_REQUIRED`（退出码 20），`convert` 和不上传的默认流程不受影响。重新执行 `bili2nb setup`（或 `bili2nb auth login`）登录即可，然后 `bili2nb retry <job_id>`。
- **绝不要提交或分享**：`~/.notebooklm/`、`storage_state*.json`、`*cookies*`、`.env*`、`jobs.sqlite`、工作目录、下载的音视频、生成的 PDF、日志、含真实笔记本链接的截图。`.gitignore` 已覆盖并有自动化测试。
- 详见 [SECURITY.md](SECURITY.md)（漏洞报告、凭证保护、非官方 API 风险）。

## 已知限制

- NotebookLM 单个上传文件上限 200 MB；音频超过上限时会明确报错。
- 上传大一点的文件时，最后一步可能被断开连接，**服务端往往已经收下**。工具会等待并核对云端，不会盲目重传；失败遗留的、卡住的空壳来源（仅限本工具自己上传、同名、状态 PREPARING/ERROR）会被自动清理，READY 来源与其他文件绝不删除。
- 笔记本由本工具创建后不会自动删除；需要删除请在 NotebookLM 网页操作。
- 关键帧选取是启发式的（幻灯片稳定检测，失败时退回定时取帧并给出 warning），不保证覆盖所有视频类型。
- 非 V1 范围：远程控制、Bot、图形界面、浏览器插件、本地转录/OCR。

## 开发

```bash
uv run pytest -q      # 默认全部离线
uv run ruff check src tests
```

测试默认不联网（socket 被禁用）；真实 NotebookLM 验证需显式 `--live` 并经用户同意。验收记录见 `docs/TEST_REPORT.md`，环境与 SDK 事实见 `docs/ENVIRONMENT.md`，开发过程见 `docs/DEV_LOG.md`。

## 许可证

[MIT](LICENSE) © 2026 Ziwei Zhao。

本工具与 Google、哔哩哔哩无关；NotebookLM 部分依赖非官方库，请自行评估使用风险并遵守相关服务条款。
