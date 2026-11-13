# macOS 安装脚本测试清单

`install.sh` 默认**先打印计划并要求确认**（`--yes` 才跳过）。改动只发生在用户级目录；只有"装 ffmpeg"这一步会调用 Homebrew（不需要 sudo），ffmpeg 已存在就跳过。GitHub 上还没有这些脚本，所以用本地检出安装（`--source`）。

## 在这台 Mac 上（本地检出）

```sh
cd <本仓库的本地检出目录>

# 0. 环境信息
uname -sm; sw_vers -productVersion; command -v uv ffmpeg ffprobe bili2nb; uv tool list

# 1. 只看计划（不改任何东西）
sh install.sh --dry-run --source "$PWD"

# 2. 真实安装（先打印计划，输入 y 才继续；日志存到文件）
sh install.sh --source "$PWD" 2>&1 | tee install-test.log

# 3. 检查（若脚本说 PATH 已更新，先开新终端）
command -v bili2nb bili2notebooklm
bili2nb --help | head -5
bili2nb --version
bili2nb doctor
uv tool list

# 4. 本地转换（不登录 Google）
bili2nb convert <B站短视频URL或BV号> --audio-only --part 1 --output "$(mktemp -d)"

# 4b.（需要你本人操作）首次登录：应直接打开系统 Chrome，全程没有"下载 Chromium"
bili2nb setup        # 或 bili2nb auth login；登录后等页面完整显示 NotebookLM 再等
# 若登录没有完成，应提示"原有登录状态保持不变"，且 ~/.notebooklm 里原有登录文件内容不变

# 5. 幂等重跑（应显示 "existing installation found ... upgrading/reinstalling"，退出码 0）
sh install.sh --source "$PWD" --yes 2>&1 | tee install-test-rerun.log

# 6. 卸载（只移除 bili2nb / bili2notebooklm 命令）
sh install.sh --uninstall
```

`--source "$PWD"` 安装的是当前工作区文件（包括未提交的改动）。

## 预期

- 第 1 步：`platform : macOS ... (macos arm64)`、计划 1/2/4/5/6 项、`Only user-level locations are modified`、`Dry run: nothing was changed.`，退出码 0。
- 第 2 步：问 `Proceed with the plan above? [y/N]`；你已有 uv 和 ffmpeg，所以只会做 `uv tool install`，若 uv 的 bin 目录不在 PATH 才会运行 `uv tool update-shell`；最后 `bili2nb doctor` 全 `[ OK ]`（仅 `google-login` 为 WARN；`login-browser` 应为 OK 并显示"检测到系统浏览器：chrome"——安装脚本**不会**下载任何浏览器内核），打印 `Next step ... bili2nb setup`。**不会**自动登录 Google。
- 第 3 步：两个命令都能运行；`bili2nb --version` 打印一行 `bili2nb 0.1.0 (<提交号>, <日期>)`（用发布包安装时是打包时的提交；用 `--source "$PWD"` 装本地检出时没有构建标记，会显示 `unknown build` / `未知构建`），`doctor` 的第二行是同一条信息。
- 第 5 步：同样成功，`uv tool list` 里仍只有一个 `bili2nb`。
- 第 6 步：命令被移除；你的工作目录（`~/Library/Application Support/Bili2NotebookLM`）、`~/.notebooklm` 登录状态、uv、ffmpeg 都**保留**。

## 会被改动的地方

| 位置 | 何时 | 回滚 |
|---|---|---|
| uv 工具目录（`uv tool dir`）下的 `bili2nb` 环境 | 每次安装 | `sh install.sh --uninstall` |
| `~/.local/bin/bili2nb`、`bili2notebooklm`（及 uv 自己，若是脚本装的） | 每次安装 | 同上；uv 可手动删 |
| shell 启动文件（如 `~/.zshenv`）里追加一行 PATH | 仅当 uv 的 bin 目录不在 PATH | 删除其中 `# uv` 开头的几行 |
| Homebrew 的 ffmpeg | 仅当 ffmpeg 缺失且有 Homebrew | `brew uninstall ffmpeg` |
| `~/.local/share/bili2nb/tools/`（下载的 ffmpeg + ffprobe） | 仅当 ffmpeg 缺失（无 Homebrew，或 brew 失败） | `sh install.sh --uninstall`（会删除并说明）或手动删除该目录 |

不会改动：Google 登录状态、工作目录和任务库、系统网络/代理设置。

## 另一台 Mac / Linux 上测试（不经过 GitHub）

在有仓库的那台 Mac 上运行 `sh scripts/serve_installer_test.sh`，它会打印命令；在另一台机器上：

```sh
curl -fsS http://<IP>:8000/install.sh -o install.sh
sh install.sh --insecure-source --source http://<IP>:8000/src.tar.gz --dry-run   # 去掉 --dry-run 真装
```

`--insecure-source` 默认关闭，只用于这种局域网测试（只接受私有/局域网地址）；正式使用永远走 https。

## 贴回来什么

`install-test.log`、`install-test-rerun.log`，以及第 0 步和第 3 步的输出。

> x86_64（Rosetta）、Linux 均**未真实验证**；Linux 请日后在 VPS / Arch 虚拟机上用同样的 `--dry-run` → 真装流程测试。
