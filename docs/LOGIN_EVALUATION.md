# 登录方案评估（V1.2.6）

> 范围：`bili2nb setup` / `bili2nb auth login` 用哪个浏览器、登录失败如何不破坏已有登录。依据是对 notebooklm-py **0.8.6** 源码（`_browser/browser_capture.py`、`_auth/cookie_policy.py`）的阅读；**没有做任何真实 Google 登录**，所以"根因"是源码推断，不是实测结论。

## 1. 事件（用户在 macOS 上的真实首次登录）

1. Playwright Chromium 下载在该网络下 0% 断开（已知问题）→ 询问改用 Chrome → 回答 Y。
2. 工具打开 SDK 的**独立持久化 profile**（`~/.notebooklm/profiles/default/browser_profile`）里的 Chrome，该 profile 没有任何登录状态。
3. 用户点击登录后浏览器"闪退"；SDK 仍然保存了不完整的 Cookie：`Saved the captured session, but it has no usable __Secure-1PSIDTS`。
4. 预检 NotebookLM 报 `AUTH_REQUIRED (RequiredCookieValidationError)`；**原先可用的 `storage_state.json` 被覆盖**。

## 2. C：SDK 是怎么登录的，"闪退"最可能是什么

SDK 登录实现（`run_browser_capture`）：

- `playwright.chromium.launch_persistent_context(user_data_dir=<profile>/browser_profile, channel="chrome"|"msedge", headless=False, args=["--disable-blink-features=AutomationControlled", "--password-store=basic"], ignore_default_args=["--enable-automation"])`。即：用 Playwright 控制一个**独立 profile** 的系统 Chrome，隐藏自动化标志，不是用户日常的 profile。
- 判定"登录完成"的条件只有：页面落在 NotebookLM 主机 **并且** 该 URL 的 Cookie 里有 `SID`（有意不要求 PSIDTS，注释里写的是"Passive login navigations can withhold PSIDTS despite SID"）。
- 一旦满足就立刻抓取 Cookie、过滤、尝试一次内存里的 `__Secure-1PSIDTS` 修复（`heal_captured_state`，需联网 RotateCookies）。**修复失败也照样写盘**（只打 warning）——这是设计：之后由磁盘恢复路径重试。写盘用 `replace_captured_profile`，**整份替换**原文件。
- 抓取结束后 `finally: context.close()`，**窗口由 SDK 自己关闭**。
- 浏览器在登录途中被用户/系统关掉：SDK 捕获 `TargetClosed`，打印 "browser window was closed during login" 并 exit 1，此时一般不写盘。

**结论（推断，未实测）：**

1. 用户看到的"闪退"最可能是**SDK 在检测到 `SID` 的那一刻自己抓取并关闭窗口**，不是 Chrome 崩溃。Google 登录流程里 `SID` 先于 `__Secure-1PSIDTS` 出现，于是抓到的是**不完整**的 Cookie——与日志（有 SID、没有 1PSIDTS）吻合。
2. 次要候选：Chrome 登录过程中弹出的"登录到 Chrome / 同步"等界面、Google 对自动化浏览器的拦截，也可能让窗口异常关闭；因为没有真实复现，无法排除。
3. 与"已打开的 Chrome 冲突"关系不大：SDK 用的是独立的 `user_data_dir`，不会和日常 Chrome 抢同一个 profile；只有上一次异常退出留下的同 profile 锁才会导致启动失败（SDK 有启动失败分类提示）。

**我们这一层能修的（已做）：**

- 不改 SDK，在它外面加保护：登录前备份 `storage_state.json`；子进程结束后检查必需 Cookie（`SID` 与 `__Secure-1PSIDTS`，取自 SDK 的 `MINIMUM_REQUIRED_COOKIES`，导入失败时用同一字面值兜底；**只比较 Cookie 名与"值非空"，从不打印或记录值**）；不齐全、退出码非 0、Ctrl-C 都**恢复备份**（首次登录则删除不完整文件），并明确提示"登录没有完成，原有登录状态保持不变"以及重试方法（先退出所有 Chrome / Edge 窗口、登录后等 NotebookLM 首页完整显示）。崩溃遗留的备份在下次登录开始时自动恢复。
- 不再默认下载 Chromium，避免用户遇到"下载失败 → 回退"的链路。

**修不了的（如实记录）：**

- SDK "SID 一出现就抓取并关窗"的时机在 SDK 内部，我们不改。若 Google 在该时刻尚未下发 `__Secure-1PSIDTS`，这次登录就会被判为未完成。此时 profile 里已保留 Google 会话，**重试通常会更快完成**（推测，需要用户在真实机器上验证）。
- 是否存在 Google 对自动化 Chrome 的额外拦截，需要真实登录才能确认。

## 3. D：直接复用用户已登录的默认浏览器（仅调研，未实现）

| 方案 | 做法 | 风险 / 限制 |
|---|---|---|
| `--browser-cookies`（SDK 内置） | 用 `rookiepy`/`browser-cookie3` 直接读浏览器的 Cookie 库 | 需要额外依赖（当前环境没有，本分支不安装、不加进 `pyproject`）。**隐私面最大**：会读到浏览器里全部 Google Cookie。macOS 首次读取会弹钥匙串授权（"Chrome Safe Storage"）。Chrome 127+ 在 Windows 引入 App-Bound Encryption，第三方进程读到的往往是读不出/不完整的 Cookie。Chrome 运行中数据库可能被锁。 |
| 连接已运行的默认 Chrome（CDP，SDK 的 `--cdp-url`） | 让用户日常 Chrome 打开远程调试端口，SDK 附加上去 | Chrome 136+ 对**默认 user-data-dir 禁用**远程调试端口，必须另用独立 profile，那就等于重新登录；需要用户改启动参数，暴露本地调试端口（任何本机进程可控制浏览器）。 |
| 现方案：系统浏览器 + SDK 独立 profile（推荐） | Playwright 用系统 Chrome/Edge 打开独立 profile，用户在窗口里登录一次 | 需要用户登录一次（之后不再需要）；不读取日常 profile、不读 Cookie 库、无需额外依赖和下载；风险见第 2 节（捕获时机、Google 对自动化的拦截）。 |

**推荐：** 保持"系统浏览器 + 独立 profile + 失败不覆盖旧登录"。**不推荐**实现 `--browser-cookies`：隐私面大、各平台加密/授权问题多、需要新增依赖，而收益只是省一次登录。最终取舍交给用户决定；若用户想要，也应作为显式 opt-in，并另行评估依赖许可与卸载。

## 4. 未真实验证

- 在真实 macOS / Windows 上用系统 Chrome / Edge 完成一次完整登录（需要用户手动做）。
- 上述"SDK 自己关窗导致闪退"的推断。
- 无系统浏览器的干净机器上的提示流程（离线测试覆盖了逻辑，没有真实机器）。
- Windows 检测路径（LOCALAPPDATA / ProgramFiles / ProgramFiles(x86)）和 Linux 的 `/opt/...` 路径与 Playwright 的 channel 解析一致，但未在真实 Windows / Linux 上跑过。
