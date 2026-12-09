# Agent 调用指南（非交互 / 无头 / 可恢复）

给 Agent（Claude Code、Codex 等）和脚本用的约定。人类用法见 [README](../README.md)。本文所述行为的离线测试在 `tests/unit/test_agent_ready.py`；真实 NotebookLM / VPS 上的验证状态见文末「已验证 / 未验证」。

## 1. 核心分工

- **转换是主职责**：`bili2nb convert <URL|BV>` 把视频变成可直接上传的音频（`.m4a`）和关键帧 PDF，**不需要 Google 登录**。
- **默认 Agent 工作流**：`convert` → `artifacts --json` → 用 Browser Skill 在真实 Chrome 的 NotebookLM 页面上传 → 在网页核验所有来源 READY。全程只用默认安装的核心命令，不需要上传组件，也不需要让 CLI 登录 Google；步骤见 §6。
- **自动上传是可选能力，不是默认路径**：`bili2nb <URL>` / `run --upload` / `import` 在转换之后才碰 NotebookLM；转换产物不依赖上传是否成功。
- **默认安装只含核心**（转换、合并、`artifacts` / `status` / `jobs` / `clean`）：不装 notebooklm-py 和 Playwright，不需要登录 Google。自动上传是可选组件：`uv tool install --force ".[upload]" --overrides overrides.txt`（一键安装脚本加 `--with-upload`）。没装时，选了上传（`import`、`run --upload`）的命令**先完成转换**，再以退出码 **32**（`UPLOAD_COMPONENT_MISSING`，`retryable=false`，JSON 里有 `install_hint` 和 `upload_dir` / `upload_files`）退出；`auth login` / `auth check` / `verify` / `retry` 同样是 32。Agent 看到 32 时：要么让用户装上传组件，要么回到默认工作流（§6，不需要上传组件）。
- **自动上传慢或失败时**：不必重新转换，回到默认工作流的第 2 步，用 `artifacts` 拿到完整路径，改用浏览器上传。

## 2. 非交互约定

- 所有命令加 `--json`：stdout 只有**一行 JSON**，进度与日志走 stderr。成功时 `"status": "ok"`，失败时见下。
- 转换/上传流程（`convert`、`prepare`、`run`、`import`、`retry`）在 `--json` 或没有 TTY 时不提问，缺参数按保守默认值；需要人的只有 `setup`（不带 `--json`）和 `auth login`（首次设置工作目录、在浏览器里登录 Google）；**`setup --json` 任何情况下都不会等待输入**（没给 `--work-dir` 就保持当前工作目录，登录一律跳过，结果里 `login` 为 `skipped`；要登录请由人运行不带 `--json` 的 `setup` 或 `auth login`），没装上传组件时不带 `--json` 的 `setup` 也只选工作目录、不问登录。
- 失败 JSON 固定形状：`{"status":"failed","error_code":"…","exit_code":N,"retryable":bool,"message":"…", …附加字段}`。`retryable` 表示"原样重试或稍后重试有意义"（限流、网络、上传失败、来源未 READY、笔记本创建失败、BUSY、INTERRUPTED）；登录失效、URL 无效、磁盘满等需要先处理原因，`retryable=false`。
- 退出码见 README「退出码」表。新增：**29 BUSY**（同一视频正被另一个 bili2nb 进程处理）、**31 NO_ARTIFACTS**（还没有可用产物）、**32 UPLOAD_COMPONENT_MISSING**（没装可选的自动上传组件；转换已完成）。

## 3. 并发与中断

- **每个视频一把 OS 文件锁**（`fcntl.flock`，Windows 用 `msvcrt.locking`；位置 `<数据目录>/locks/`，可用 `BILI2NB_LOCK_DIR` 改）。`convert`、`prepare`、`run`、`import`、`retry` 开始前取锁；不同视频互不影响；进程被 `kill -9` 或断电后锁由操作系统自动释放，**没有陈旧锁文件问题**。
- 拿不到锁：默认立刻以 29 退出，JSON 带 `lock_holder`（`pid=… command=…`）；`--wait SECONDS` 最多排队等待这么久（轮询，0.5 秒一次）。
- **只读命令不取锁**：`artifacts`、`status`、`verify`、`doctor` 可在转换进行中随时调用。
- **SIGTERM / SIGHUP（Windows：Ctrl-Break）等同 Ctrl-C**：走既有的"保存断点 → 退出码 130 → `retry` 续传"路径，JSON 为 `INTERRUPTED`，带 `retry_hint`（`bili2nb retry <job_id>`）和手动上传文件列表。`systemd stop`、`timeout`、SSH 断线（SIGHUP）因此不会丢进度。`SIGKILL` 无法拦截：缓存里已完成的分 P 与上传文件夹保持完整，半成品在下次运行时按既有逻辑重做。
- 幂等：同一视频再次运行会复用已有缓存和任务记录（`--force-new` 才另建笔记本）；上传重试前会先核对云端残留（见 V1.2.x 的重复上传防护），不会重复登记同名文件。

## 4. `artifacts`：拿到可手动上传的完整路径（离线、只读、无需登录）

```bash
bili2nb artifacts <URL|BV> [--output DIR] --json
```

成功（退出码 0）返回：

| 字段 | 含义 |
|---|---|
| `parts[]` | 每个**已完整转换**的分 P：`part`、`title`、`audio_path`、`audio_bytes`、`pdf_path`（没有视觉产物时为 `null`）、`pdf_bytes`、`visual`（`ok`/`skipped`…）、`dir`（缓存目录） |
| `part_numbers` / `total_bytes` | 分 P 号列表 / 音频+PDF 总字节数 |
| `upload_dir` / `upload_dir_url` | 扁平上传文件夹 `<BV>-upload/`（未生成则 `null`） |
| `upload_files[]` | 根目录里逐 P 的文件：`name`、`path`（绝对路径）、`bytes`、`kind`（audio/pdf）、`parts` |
| `merged_dir` / `merged_files[]` | 如果用过 `--merge-sources`/`prepare`：`merged/` 里的合并文件，字段同上 |

- `--part 3` / `--part 8-27` 或带 `?p=3` 的 URL 把结果限定在所选分 P：`parts`、`upload_files`、`merged_files` 只含所选分 P（选了但还没转换完的分 P 列在 `missing_parts`）；不带则返回全部已转换分 P。`<BV>` 与 `av` 号、`?p=` 写法指向同一个视频，用同一把锁。
- 手动上传时优先用 `upload_files[].path`（文件名已按播放顺序补零，选中即可）；来源数量超过账号上限时用 `merged_files`。
- 没有任何完整的分 P → 退出码 **31** `NO_ARTIFACTS`，`message` 提示先 `convert`，并说明要用同一个 `--output`。
- 它不下载、不转换、不合并、不上传、不改任何文件，转换进行中也能调用（此时只列出已完成的分 P）。

自动上传失败/被中断时，`import`/`run` 的失败 JSON 里已附带 `upload_dir`、`upload_files`、`manual_upload_hint`，无需再调 `artifacts`。

## 5. `verify`：只读核对云端结果（仅适用于内置 SDK 自动上传）

```bash
bili2nb verify <job_id> --json
```

**适用范围**：只用于由内置 SDK 上传创建的任务（`import`、`run --upload`、`retry`）。**浏览器手动上传不应依赖它作为必经验收步骤**：手动上传的来源不在任务记录里，`verify` 不知道该核对哪些文件；它还需要上传组件（没装 → 32）和有效的 Google 登录。浏览器上传以 NotebookLM 网页上的核验为准（§6 第 4 步）。

读取一次笔记本的来源列表（**不写入任何东西**），与任务记录里的来源逐项比对。退出码：`0` 全部 READY；`22`（`UPLOAD_FAILED`）有来源缺失或 ERROR；`23`（`SOURCE_NOT_READY`）仍在处理；`30` 找不到任务；`21` 任务还没有笔记本。JSON 含 `expected_sources`、`ready_sources`、`missing`、`error`、`not_ready`、逐项 `sources[]`、`notebook_url`，以及任务没有记录的 `unrecorded[]`（例如用户手动补传的文件，**不算问题**，仅供参考）。

**单 P 视频的完整性**：任务有关键帧 PDF 时，期望的来源是「音频 + PDF」两个；只有音频被登记（上传在 PDF 之前中断）就是**不完整**，`verify` 返回 22 并在 `missing` 里列出 `pdf`，不会误报成功。没有视觉产物（`visual` 不是 ok）的任务只期望音频。多 P 任务按任务冻结的上传计划逐项核对。

- 自动上传的任务之后又手动补传了文件时，`unrecorded` 里能看到这些新来源及其状态，仅供参考；它们对应哪个文件以 NotebookLM 页面为准。
- 需要有效的 Google 登录；`AUTH_REQUIRED`（20）时先 `bili2nb auth login`（由用户本人在浏览器完成）。任务不存在 → 30；没装上传组件 → 32。

## 6. 推荐的 Agent 流程

### 默认工作流（不需要上传组件，不需要 Google 登录文件）

```
1. bili2nb convert <URL> --json --output DIR       # 只转换，成功后音频/PDF 落在输出目录
2. bili2nb artifacts <URL> --output DIR --json     # 取得 upload_files[].path 的完整路径（离线、只读）
3. 用 Browser Skill 在真实 Chrome 的 NotebookLM 页面上传 upload_files[].path（不重新转换）
4. 在 NotebookLM 网页核验：所有来源均显示 READY，且数量与 upload_files 一致
```

- 第 4 步以网页为准。**不要把 `verify` 当作这条流程的必经验收步骤**：浏览器手动上传的来源不在任务记录里（见 §5）。
- 同一视频被另一个进程占用（退出码 29）时，加 `--wait 600` 排队；`convert` 失败且 `retryable=true` 时，直接重跑同一条 `convert` 命令即可。

### 可选：内置 SDK 自动上传

仅在已安装上传组件（`[upload]` extra）并已完成一次 `bili2nb auth login` 时使用：

```
bili2nb run <URL> --json --output DIR --upload --wait 600   # 非交互时必须写 --upload，否则只转换
   成功 → 结束；需要云端复核时用 bili2nb verify <job_id> --json（§5）
   失败 retryable=true → bili2nb retry <job_id> --json
   上传慢/反复失败 → 回到默认工作流的第 2 步（不重新转换）
```

`verify` 与 `retry` 只用于这一路径创建的任务。

## 7. 无头 Linux VPS（香港等）注意

- 转换与 `artifacts`/`verify` 全程无界面；`bili2nb doctor` 检查 ffmpeg、字体、数据目录可写。
- **Google 登录需要图形浏览器**：登录在有桌面的机器上完成一次；VPS 上要上传须把登录状态按 notebooklm-py 的方式迁移（本工具不读取、不打印、不复制 Cookie，也不提供迁移命令）。**这一路径本轮未验证**；没有登录状态时 VPS 只做 `convert`，把 `artifacts` 的路径交给有登录的浏览器去上传。
- 长任务放到 `tmux`/`systemd`：SIGTERM/SIGHUP 已被当作可恢复中断处理；用 `--wait` 避免同一视频被重复调度时报错。
- B 站下载可能因 IP 触发限流/风控（`RATE_LIMITED` 24 或 `VIDEO_UNAVAILABLE` 11），本工具不更改系统网络设置，也不内置代理配置；遇到请按错误信息处理。

## 8. 已验证 / 未验证（2026-12-09）

已验证（离线单元测试 + 本机 macOS 真实 CLI 进程）：
- 锁：同进程/跨进程互斥、`--wait` 排队与超时、持有者被 `SIGKILL` 后锁自动释放、不同视频互不影响、五个写命令均取锁、`retry` 按任务的视频取锁、只读命令不取锁。
- SIGTERM/SIGHUP → `KeyboardInterrupt` → `INTERRUPTED`（130）且处理器随后恢复。
- 失败 JSON 带 `exit_code`/`retryable`；`NO_ARTIFACTS`/`BUSY` 的 JSON 与退出码；`artifacts` 的字段、只读性、不完整分 P 被忽略、`merged/` 列出；中断/失败附加的 `upload_files`；`verify` 的 ok / 缺失 / ERROR / 处理中 / 多 P / 无笔记本 / 未知任务。
- 真实 CLI 进程：`artifacts` 空目录 → 31；另一进程持锁时 `convert` → 29，`--wait 1` 超时 → 29。

未验证：
- **真实 NotebookLM**：`verify` 针对真实笔记本的返回未实测（测试用假适配器）；浏览器上传后在网页上核验 READY 的做法同样未实测。
- **Windows**：文件锁（`msvcrt.locking`）、锁持有者可读、脚本换行等离线测试已在 CI 的 `windows-latest` 上通过；**真实 Windows 机器上的完整转换流程与 Ctrl-Break 未实测**。
- **真实 Linux VPS**（含 flock 在网络文件系统上的行为：锁目录应在本地磁盘）。
- `SIGKILL` 后工作目录里残留的半成品文件的清理。
- 用 Browser Skill 在真实 Chrome 里上传的整条流程（本轮不做浏览器自动化）。
