# Windows 安装脚本测试清单（不访问 GitHub）

目的：在你的 Windows 电脑上验证 `install.ps1`。`install.ps1` 在写成时**从未被 PowerShell 真正执行过**，所以请把每一步的输出原样保存下来贴回来。

> 局域网 http 只用于这次本地测试。`-InsecureSource` 默认关闭，只接受私有/局域网地址；正式使用永远走 https，不要把测试服务器暴露到公网。

## 0. 准备（在 Mac 上）

```sh
cd <本仓库的本地检出目录>
sh scripts/serve_installer_test.sh
```

它会用 `git archive` 把**已提交的 HEAD**打成 `src.zip`，放进临时目录，用 `python3 -m http.server` 提供，并打印局域网地址和下面要用的完整命令。按 Ctrl+C 结束（临时目录自动删除，不在后台常驻）。macOS 若弹出"是否允许 python3 接受传入连接"，选允许。以下用 `<MAC>` 表示脚本打印的 `http://IP:端口`。

Windows 和 Mac 必须在同一个局域网。在 Windows 上打开**普通**（非管理员）PowerShell；Windows PowerShell 5.1 和 PowerShell 7 都应该可用，**两个版本如果都有，最好各测一遍**。

## 1. 环境信息（先贴给我）

```powershell
$env:PROCESSOR_ARCHITECTURE; $PSVersionTable.PSVersion.ToString(); [Environment]::OSVersion.Version.ToString()
Get-ExecutionPolicy -List | Format-Table | Out-String
winget --version
Get-Command ffmpeg, ffprobe, uv, bili2nb -ErrorAction SilentlyContinue | Format-Table Name, Source
```

预期：架构 `AMD64`（若是 `ARM64`，脚本应该拒绝安装，见第 9 步）；PowerShell 版本 5.1.x 或 7.x；`winget` 有版本号（没有也可以继续，脚本会给出手动步骤）。

## 2. 连通性

```powershell
(irm <MAC>/install.ps1).Substring(0,40)
```

预期：打印出脚本开头几个字符。失败 = 网络/防火墙问题，先别往下。

## 3. 只看计划（-DryRun）

```powershell
$env:BILI2NB_DRY_RUN='1'; $env:BILI2NB_INSECURE_SOURCE='1'; $env:BILI2NB_SOURCE='<MAC>/src.zip'; irm <MAC>/install.ps1 | iex *>&1 | Tee-Object -FilePath install-test-dryrun.log
```

预期：打印 `platform : ... (x64)`、`source : <MAC>/src.zip   !! INSECURE http:// source ... !!`、第 1/2/4/5/6 项计划、"Only user-level locations are modified"，最后 `Dry run: nothing was changed.`；`$LASTEXITCODE` 为 0；**没有任何东西被安装**（`Get-Command uv, bili2nb` 不应多出新的）。

## 4. 真实安装

```powershell
Remove-Item Env:\BILI2NB_DRY_RUN -ErrorAction SilentlyContinue
$env:BILI2NB_INSECURE_SOURCE='1'; $env:BILI2NB_SOURCE='<MAC>/src.zip'
irm <MAC>/install.ps1 | iex *>&1 | Tee-Object -FilePath install-test.log
```

预期：先打印计划并问 `Proceed with the plan above? [y/N]`，输入 `y`。随后依次：（缺 ffmpeg 时）`winget install ...`；（缺 uv 时）下载并运行 uv 官方安装器；`uv tool install` 装出两个命令；若 `...\.local\bin` 不在 PATH 则运行 `uv tool update-shell`；`bili2nb doctor`；最后 `Installed. bili2nb v0.1.0` 和 `Next step ... bili2nb setup`。中文输出不应乱码。`$LASTEXITCODE` 应为 0；若 ffmpeg 仍找不到则为 14（并提示开新终端）。

## 5. 新终端里检查

**关闭并重新打开 PowerShell**（PATH 只对新终端生效），然后：

```powershell
where.exe bili2nb bili2notebooklm ffmpeg ffprobe
bili2nb --help | Select-Object -First 5
bili2notebooklm --help | Select-Object -First 3
bili2nb --version
bili2notebooklm --version
bili2nb doctor *>&1 | Tee-Object -FilePath install-test-doctor.log
```

预期：命令都能找到；两条 `--version` 各打印一行 `bili2nb 0.1.0 (<提交号>, <日期>)`，提交号应与你拿到的发布包 `README.txt` / `说明.txt` 第一行的“源码版本”一致（用来确认装的不是旧包）；`doctor` 里 python / ffmpeg / ffprobe / yt-dlp / opencv / notebooklm-py / sdk-compat / pdf-font / work-dir 都是 `[ OK ]`；`google-login` 是 `[WARN]`（还没登录，正常）；`login-browser` 应为 `[ OK ]` 并显示检测到的 Edge / Chrome（两者都没有时才是 WARN）。安装脚本不会下载任何浏览器内核。

## 6. 本地转换（不登录 Google）

用一个很短的公开 B 站视频（多 P 视频加 `--part 1`），输出到临时目录：

```powershell
bili2nb convert <B站短视频URL或BV号> --audio-only --output "$env:TEMP\b2n-install-test" *>&1 | Tee-Object -FilePath install-test-convert.log
Get-ChildItem -Recurse "$env:TEMP\b2n-install-test" | Select-Object -First 10 FullName, Length
```

预期：生成 `audio.m4a` 和 `manifest.json`（`--audio-only` 不生成 PDF）。这一步验证 ffmpeg/yt-dlp 在 Windows 上真的可用。完成后可删除该临时目录。

## 7. 幂等重跑

重复第 4 步的命令（可加 `-Yes` 形式见下）。预期：出现 `existing installation found: bili2nb v0.1.0 -> upgrading/reinstalling`，退出码 0，不会重复装出多份；`uv tool list` 里仍只有一个 `bili2nb`。

文件形式（脚本被执行策略拦住时用；策略只对这个进程放宽，不改系统设置）：

```powershell
irm <MAC>/install.ps1 -OutFile install.ps1
powershell -NoProfile -ExecutionPolicy Bypass -File .\install.ps1 -InsecureSource -Source <MAC>/src.zip -Yes *>&1 | Tee-Object -FilePath install-test-rerun.log
```

## 8. 卸载

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\install.ps1 -Uninstall *>&1 | Tee-Object -FilePath install-test-uninstall.log
Get-Command bili2nb -ErrorAction SilentlyContinue   # 应该没有输出
```

预期：`Removed bili2nb.`，并列出有意保留的东西（工作目录、`%USERPROFILE%\.notebooklm` 登录状态、uv、ffmpeg、PATH 条目）。确认你的工作目录和 Google 登录状态**没有被动**。（uv 和 ffmpeg 是否也要清掉由你决定：`winget uninstall --id Gyan.FFmpeg`，删除 `%USERPROFILE%\.local\bin\uv.exe`、`uvx.exe`。）

## 9. 只在 ARM64 电脑上做

第 3 步（不带 `-AllowX64Emulation`）应以退出码 10 拒绝并解释原因；想试实验路径再加 `-AllowX64Emulation`（或 `$env:BILI2NB_ALLOW_X64_EMULATION='1'`）。

## 贴回来什么

`install-test-dryrun.log`、`install-test.log`、`install-test-doctor.log`、`install-test-convert.log`、`install-test-rerun.log`、`install-test-uninstall.log` 的全文，加第 1 步的输出。出错时再附 `$LASTEXITCODE` 和 `$Error[0] | Format-List * -Force` 的输出。

## 常见问题

| 现象 | 说明 |
|---|---|
| "禁止运行脚本 / running scripts is disabled" | 只发生在**文件形式**。改用 `powershell -NoProfile -ExecutionPolicy Bypass -File ...`，或 `irm ... \| iex` 形式（不受文件执行策略限制）。 |
| 提示 winget 不存在 | 脚本会跳过 ffmpeg 并给出手动步骤；装好 winget（"应用安装程序"）或手动装 ffmpeg 后重跑。 |
| 装完 ffmpeg 但当前窗口找不到 | 脚本会刷新本窗口 PATH 并检查 WinGet 的 Links 目录；仍不行就开新终端再运行 `bili2nb doctor`。 |
| `bili2nb` 找不到 | 开新终端；仍不行：`uv tool dir --bin` 看路径是否在 PATH。 |
