<#
.SYNOPSIS
  Bili2NotebookLM one-line installer for Windows (x64; arm64 only with -AllowX64Emulation).

.DESCRIPTION
  irm https://raw.githubusercontent.com/zvision755/Bili2NotebookLM/<ref>/install.ps1 | iex
  # with options (iex cannot take parameters), use the env vars below, or:
  & ([scriptblock]::Create((irm https://raw.githubusercontent.com/zvision755/Bili2NotebookLM/<ref>/install.ps1))) -Yes
  # or download, read, then run:
  powershell -NoProfile -ExecutionPolicy Bypass -File .\install.ps1 -DryRun

  What it does (it prints this plan first; -DryRun stops there):
    1. detect CPU architecture (unsupported combinations stop with a clear message)
    2. install `uv` with its official installer if missing   (https://astral.sh/uv)
    3. install ffmpeg/ffprobe with winget (Gyan.FFmpeg) if missing; asks first (or -Yes)
    4. `uv tool install` bili2nb + bili2notebooklm into an isolated environment managed by uv
       (uv also provides Python; no system Python and no git needed). Re-running upgrades.
       Core only (convert, merge, artifacts); the OPTIONAL automatic-upload components
       (notebooklm-py, Playwright) are added only with -WithUpload.
    5. make the commands available on PATH (`uv tool update-shell`, edits your *user* PATH)
    6. run `bili2nb doctor` and print the next step (`bili2nb setup`; you log in yourself)
    7. only with -WorkDir DIR: run `bili2nb setup --work-dir DIR --no-login` (records the work
       directory, nothing else; shown in the plan, so the single confirmation covers it)

  It never logs in to Google, never reads credentials, sends no telemetry and does not change
  the machine execution policy or any system setting.

  Environment variables (useful with `irm | iex`): BILI2NB_REF, BILI2NB_SOURCE, BILI2NB_PYTHON,
  BILI2NB_YES=1, BILI2NB_DRY_RUN=1, BILI2NB_NO_SYSTEM_PACKAGES=1, BILI2NB_UNINSTALL=1,
  BILI2NB_ALLOW_X64_EMULATION=1, BILI2NB_INSECURE_SOURCE=1, BILI2NB_WITH_UPLOAD=1,
  BILI2NB_UV_INSTALLER_URL (https only).

  -InsecureSource is OFF by default and exists only for local testing: it lets -Source be an
  http:// URL on a private/LAN address (e.g. a test server on your own network). Real installs
  always go over https.

  Exit codes: 0 ok | 1 declined | 2 bad usage | 3 not interactive and -Yes is missing
              10 unsupported platform | 11 permission | 12 network | 13 install failed
              14 installed, but `bili2nb doctor` reports problems
              15 installed, but setting the work directory (-WorkDir) failed
  -OfferWorkDir DIR is used by install.bat: it asks "use DIR as the work directory?" before the plan.
  (When run through `iex` the code is left in $LASTEXITCODE; your terminal is never closed.)
#>
[CmdletBinding()]
param(
  [switch]$Yes,
  [switch]$DryRun,
  [switch]$NoSystemPackages,
  [switch]$Uninstall,
  [switch]$AllowX64Emulation,
  [switch]$InsecureSource,
  [switch]$WithUpload,
  [string]$Ref,
  [string]$Source,
  [string]$Python,
  [string]$WorkDir,
  [string]$OfferWorkDir
)

$ErrorActionPreference = 'Stop'

# Same single line as overrides.txt (a unit test keeps them identical). scenedetect hard-requires
# opencv-python, which would collide with opencv-python-headless (both own the cv2\ directory).
$OverridesLine = "opencv-python; sys_platform == 'never'"
$Repo = 'zvision755/Bili2NotebookLM'

function Test-Flag([bool]$Switch, [string]$EnvName) {
  return ($Switch -or ([Environment]::GetEnvironmentVariable($EnvName) -eq '1'))
}

# ------------------------------------------------------------------------------------------------
# Failures are thrown as "B2N_EXIT|<code>|<message>" and turned into an exit code at the very end.
function Stop-Install([int]$Code, [string]$Step, [string]$Message) {
  throw "B2N_EXIT|$Code|ERROR [$Step]: $Message"
}

function Say([string]$Text = '') { Write-Host $Text }
$script:ExtraSteps = New-Object System.Collections.Generic.List[string]
$script:Changed = New-Object System.Collections.Generic.List[string]   # what this run already changed

function Test-PrivateHost([string]$HostName) {
  # Only LAN/loopback hosts may be used with -InsecureSource.
  if ($HostName -match '^(localhost|[^.]+|.*\.local|.*\.lan)$') { return $true }
  $ip = $null
  if ([Net.IPAddress]::TryParse($HostName, [ref]$ip) -and $ip.AddressFamily -eq 'InterNetwork') {
    $b = $ip.GetAddressBytes()
    return ($b[0] -eq 10 -or $b[0] -eq 127 -or ($b[0] -eq 192 -and $b[1] -eq 168) -or
            ($b[0] -eq 169 -and $b[1] -eq 254) -or ($b[0] -eq 172 -and $b[1] -ge 16 -and $b[1] -le 31))
  }
  return $false
}

function Invoke-Native([scriptblock]$Block) {
  # Native tools write progress to stderr; keep that from becoming a terminating error in PS 5.1.
  $prev = $ErrorActionPreference
  $ErrorActionPreference = 'Continue'
  try { & $Block | Out-Host; return $LASTEXITCODE } finally { $ErrorActionPreference = $prev }
}

function Invoke-Capture([scriptblock]$Block) {
  # Run a native command and return its stdout lines; stderr is dropped. Never throws on stderr
  # output (Windows PowerShell 5.1 turns native stderr into errors under $ErrorActionPreference='Stop').
  $prev = $ErrorActionPreference
  $ErrorActionPreference = 'Continue'
  try { return @(& $Block 2>$null) } finally { $ErrorActionPreference = $prev }
}

function Get-Download([string]$Url, [string]$OutFile) {
  if ($Url -notmatch '^https://') { Stop-Install 2 'arguments' "refusing non-https URL: $Url" }
  try {
    [Net.ServicePointManager]::SecurityProtocol = [Net.ServicePointManager]::SecurityProtocol -bor [Net.SecurityProtocolType]::Tls12
  } catch { }
  Invoke-WebRequest -UseBasicParsing -Uri $Url -OutFile $OutFile
}

function Update-SessionPath {
  # Pick up PATH changes made by uv / winget in this same session.
  $machine = [Environment]::GetEnvironmentVariable('Path', 'Machine')
  $user = [Environment]::GetEnvironmentVariable('Path', 'User')
  $env:Path = (@($user, $machine, $env:Path) | Where-Object { $_ }) -join ';'
}

function Add-WingetPaths {
  # winget "portable" packages (Gyan.FFmpeg) are exposed through %LOCALAPPDATA%\Microsoft\WinGet\Links,
  # which only reaches PATH for NEW terminals. Make the current session see them too.
  if (-not $env:LOCALAPPDATA) { return }
  $links = Join-Path $env:LOCALAPPDATA 'Microsoft\WinGet\Links'
  if ((Test-Path $links) -and -not (($env:Path -split ';') -contains $links)) { $env:Path = "$links;$env:Path" }
  if (-not (Get-Command ffprobe -ErrorAction SilentlyContinue)) {
    $pk = Join-Path $env:LOCALAPPDATA 'Microsoft\WinGet\Packages'
    if (Test-Path $pk) {
      $hit = Get-ChildItem -Path $pk -Filter 'Gyan.FFmpeg*' -Directory -ErrorAction SilentlyContinue |
        ForEach-Object { Get-ChildItem -Path $_.FullName -Recurse -Filter 'ffprobe.exe' -ErrorAction SilentlyContinue } |
        Select-Object -First 1
      if ($hit) { $env:Path = "$($hit.DirectoryName);$env:Path" }
    }
  }
}

function Test-Command([string]$Name) { return [bool](Get-Command $Name -ErrorAction SilentlyContinue) }

function Find-Uv {
  if (Test-Command 'uv') { return $true }
  foreach ($d in @($env:UV_INSTALL_DIR, (Join-Path $HOME '.local\bin'), (Join-Path $HOME '.cargo\bin'))) {
    if ($d -and (Test-Path (Join-Path $d 'uv.exe'))) { $env:Path = "$d;$env:Path"; return $true }
  }
  return $false
}

function Get-FullDir([string]$Path) {
  # Absolute path without a trailing backslash (the directory need not exist yet).
  $p = $Path
  if (-not [IO.Path]::IsPathRooted($p)) { $p = Join-Path (Get-Location).ProviderPath $p }
  $p = [IO.Path]::GetFullPath($p)
  if ($p.Length -gt 3) { $p = $p.TrimEnd('\') }
  return $p
}

function U([string]$Escaped) { return [regex]::Unescape($Escaped) }   # keeps this file ASCII-only
# Language of the work-directory question only (the rest of this installer is English): BILI2NB_LANG
# (en | zh*) if set, else the Windows UI language (zh* -> Chinese), else English.
function Test-Zh {
  $v = $env:BILI2NB_LANG
  if (-not $v -or $v -notmatch '^(?i)(zh|en)') {
    try { $v = (Get-UICulture).Name } catch { $v = '' }
  }
  return ($v -match '^(?i)zh')
}
function L([string]$Zh, [string]$En) { if (Test-Zh) { return (U $Zh) } else { return $En } }   # $Zh is \u-escaped, so this file stays ASCII

function Get-CurrentWorkDir {
  # Work dir saved by an earlier `bili2nb setup` (same location rules as src/bili2nb/config.py).
  $base = $env:BILI2NB_HOME
  if (-not $base) {
    $appdata = if ($env:APPDATA) { $env:APPDATA } else { Join-Path $HOME 'AppData\Roaming' }
    $base = Join-Path $appdata 'Bili2NotebookLM'
  }
  $cfg = Join-Path $base 'config.json'
  try {
    if (Test-Path -LiteralPath $cfg) {
      $v = (Get-Content -LiteralPath $cfg -Raw -Encoding UTF8 | ConvertFrom-Json).work_dir
      if ($v) { return [string]$v }
    }
  } catch { }
  return ''
}

function Get-OsArch {
  if ($env:BILI2NB_FAKE_ARCH) { return $env:BILI2NB_FAKE_ARCH }   # testing hook only
  try {
    $a = [System.Runtime.InteropServices.RuntimeInformation]::OSArchitecture.ToString()
    if ($a) { return $a }
  } catch { }
  if ($env:PROCESSOR_ARCHITEW6432) { return $env:PROCESSOR_ARCHITEW6432 }
  return $env:PROCESSOR_ARCHITECTURE
}

function Invoke-Bili2nbInstall {
  $yes = Test-Flag $Yes 'BILI2NB_YES'
  $dry = Test-Flag $DryRun 'BILI2NB_DRY_RUN'
  $noSys = Test-Flag $NoSystemPackages 'BILI2NB_NO_SYSTEM_PACKAGES'
  $uninstall = Test-Flag $Uninstall 'BILI2NB_UNINSTALL'
  $emulate = Test-Flag $AllowX64Emulation 'BILI2NB_ALLOW_X64_EMULATION'
  $insecure = Test-Flag $InsecureSource 'BILI2NB_INSECURE_SOURCE'
  $withUpload = Test-Flag $WithUpload 'BILI2NB_WITH_UPLOAD'
  $ref = if ($Ref) { $Ref } elseif ($env:BILI2NB_REF) { $env:BILI2NB_REF } else { 'main' }
  $source = if ($Source) { $Source } else { $env:BILI2NB_SOURCE }
  $pyVer = if ($Python) { $Python } elseif ($env:BILI2NB_PYTHON) { $env:BILI2NB_PYTHON } else { '3.12' }
  $wd = ''
  if ($WorkDir) { $wd = Get-FullDir $WorkDir }
  $offerDir = ''
  if ($OfferWorkDir) { $offerDir = Get-FullDir $OfferWorkDir }
  $offerNote = ''
  $uvUrl = if ($env:BILI2NB_UV_INSTALLER_URL) { $env:BILI2NB_UV_INSTALLER_URL } else { 'https://astral.sh/uv/install.ps1' }

  if ($ref -notmatch '^[A-Za-z0-9._/-]+$' -or $ref -match '\.\.' -or $ref.StartsWith('/')) {
    Stop-Install 2 'arguments' "invalid -Ref '$ref' (letters, digits . _ - / only)"
  }
  if ($pyVer -notmatch '^[0-9.]+$') { Stop-Install 2 'arguments' "invalid -Python '$pyVer' (e.g. 3.12)" }
  if ($uvUrl -notmatch '^https://') { Stop-Install 2 'arguments' 'BILI2NB_UV_INSTALLER_URL must start with https://' }

  # ---- platform ------------------------------------------------------------------------------
  if ($PSVersionTable.PSVersion.Major -ge 6 -and -not $IsWindows) {
    Stop-Install 10 'platform' "this is the Windows installer; on macOS/Linux use install.sh:`n  curl --proto '=https' --tlsv1.2 -fsSL https://raw.githubusercontent.com/$Repo/$ref/install.sh | sh"
  }
  if ([Environment]::OSVersion.Version.Major -lt 10) {
    Stop-Install 10 'platform' 'Windows 10 (1809) or newer is required (uv, Python and winget need it).'
  }
  $arch = Get-OsArch
  $pythonRequest = $pyVer
  $archNote = ''
  switch -Regex ($arch) {
    '^(AMD64|X64|x64)$' { $archName = 'x64' }
    '^(ARM64|Arm64)$' {
      $archName = 'arm64'
      if (-not $emulate) {
        Stop-Install 10 'platform' @"
Windows on ARM64 is not supported natively: opencv-python-headless publishes no win_arm64 wheel, so the
dependencies cannot be installed. (This was checked by resolving the dependencies; see docs/INSTALLER.md.)
Experimental workaround (Windows 11 on ARM only): run the x64 build of Python under Windows' x64
emulation. Re-run this installer with -AllowX64Emulation (or BILI2NB_ALLOW_X64_EMULATION=1).
It is slower, and has not been verified by the project maintainer on real ARM hardware yet.
"@
      }
      $pythonRequest = "cpython-$pyVer-windows-x86_64"
      $archNote = ' (arm64 machine: experimental x64 Python under emulation)'
    }
    default {
      Stop-Install 10 'platform' "unsupported CPU architecture '$arch'. Supported: x64 (and arm64 via -AllowX64Emulation). 32-bit Windows is not supported."
    }
  }
  $osCaption = try { (Get-CimInstance Win32_OperatingSystem -ErrorAction Stop).Caption } catch { 'Windows' }

  # ---- source --------------------------------------------------------------------------------
  if (-not $source) {
    $srcDesc = "https://github.com/$Repo/archive/$ref.zip (ref: $ref)"
    $srcSpec = "bili2nb @ https://github.com/$Repo/archive/$ref.zip"
  } elseif ($source -match '^https://') {
    $srcDesc = $source; $srcSpec = "bili2nb @ $source"
  } elseif ($source -match '^http://') {
    if (-not $insecure) {
      Stop-Install 2 'arguments' "-Source URLs must use https:// (got '$source').`nFor a LAN test server only, add -InsecureSource (never use it for real installs)."
    }
    $srcHost = ''
    try { $srcHost = ([Uri]$source).Host } catch { Stop-Install 2 'arguments' "invalid -Source URL '$source'" }
    if (-not (Test-PrivateHost $srcHost)) { Stop-Install 2 'arguments' "-InsecureSource only allows private/LAN hosts, not '$srcHost'." }
    $srcDesc = "$source   !! INSECURE http:// source (local testing only) !!"
    $srcSpec = "bili2nb @ $source"
  } elseif ($source -match '^(ftp|file)://') {
    Stop-Install 2 'arguments' "-Source URLs must use https:// (got '$source')"
  } elseif (Test-Path -LiteralPath $source) {
    $srcSpec = (Resolve-Path -LiteralPath $source).ProviderPath
    $srcDesc = "local $srcSpec"
  } else {
    Stop-Install 2 'arguments' "-Source '$source' is neither an existing path nor an https:// URL"
  }
  # The upload components are an optional extra of the same package: `bili2nb[upload] @ URL` or `<path>[upload]`.
  if ($withUpload) {
    if ($srcSpec -like 'bili2nb @ *') { $srcSpec = 'bili2nb[upload] @ ' + $srcSpec.Substring('bili2nb @ '.Length) }
    else { $srcSpec = $srcSpec + '[upload]' }
  }

  # ---- uninstall -----------------------------------------------------------------------------
  if ($uninstall) {
    if ($wd -or $offerDir) { Say '(Note: the work-directory options are ignored with -Uninstall.)' }
    Say "Plan: uninstall the 'bili2nb' tool (removes the bili2nb and bili2notebooklm commands)."
    Say '      Your work directory, jobs database and Google login state are NOT touched.'
    if ($dry) { Say 'Dry run: nothing was changed.'; return 0 }
    if (-not (Find-Uv)) {
      Say 'uv is not installed, so there is no uv-managed bili2nb to remove. Nothing to do.'
    } else {
      $listing = (Invoke-Capture { uv tool list }) -join "`n"
      if ($listing -match '(?m)^bili2nb ') {
        $rc = Invoke-Native { uv tool uninstall bili2nb }
        if ($rc -ne 0) { Stop-Install 13 'uninstall' "'uv tool uninstall bili2nb' failed; run it by hand to see why." }
        Say 'Removed bili2nb.'
      } else { Say 'bili2nb is not installed as a uv tool. Nothing to do.' }
    }
    Say @'

Left in place on purpose (delete by hand only if you want them gone):
  - work directory + jobs database:  run `bili2nb doctor` before uninstalling to see its path
                                      (usually %LOCALAPPDATA%\Bili2NotebookLM)
  - Google login state (cookies):    %USERPROFILE%\.notebooklm   (revoke access in your Google account too)
  - uv itself:                       delete %USERPROFILE%\.local\bin\uv.exe and uvx.exe; run `uv cache clean`
  - ffmpeg:                          winget uninstall --id Gyan.FFmpeg
  - the PATH entry `uv tool update-shell` added to your user PATH
'@
    return 0
  }

  # ---- work directory offer (double-click wrapper) -------------------------------------------
  if ($offerDir -and -not $wd) {
    $cur = Get-CurrentWorkDir
    if ($dry) {
      $offerNote = "dry run: would ask whether to use $offerDir as the work directory (not asked now)"
    } elseif ($cur -and ($cur.TrimEnd('\') -ieq $offerDir.TrimEnd('\'))) {
      Say (L '\u672c\u6587\u4ef6\u5939\u5df2\u7ecf\u662f\u5f53\u524d\u5de5\u4f5c\u76ee\u5f55\uff0c\u65e0\u9700\u66f4\u6539\u3002' 'This folder is already the current work directory; nothing to change.')
    } elseif (-not ([Environment]::UserInteractive -and -not [Console]::IsInputRedirected)) {
      Say (L '\uff08\u6ca1\u6709\u7ec8\u7aef\u53ef\u4ee5\u63d0\u95ee\uff1a\u5de5\u4f5c\u76ee\u5f55\u4fdd\u6301\u4e0d\u53d8\u3002\u9700\u8981\u65f6\u8fd0\u884c bili2nb setup\u3002\uff09' '(No terminal to ask on: the work directory stays as it is. Run bili2nb setup to change it.)')
    } else {
      Say ''
      if ($cur) { Say ((L '\u5f53\u524d\u5df2\u8bbe\u7f6e\u7684\u5de5\u4f5c\u76ee\u5f55\uff1a{0}\uff08\u56de\u7b54 N \u4f1a\u4fdd\u6301\u5b83\u4e0d\u53d8\uff09' 'Current work directory: {0} (answering N keeps it unchanged)') -f $cur) }
      $ans = Read-Host ((L '\u628a\u672c\u6587\u4ef6\u5939 {0} \u8bbe\u4e3a\u5de5\u4f5c\u76ee\u5f55\u5417\uff1f[y/N]' 'Use this folder, {0}, as the work directory? [y/N]') -f $offerDir)
      if ($ans -match '^(y|yes)$') { $wd = $offerDir }
      else {
        Say (L '\u4e0d\u8bbe\u7f6e\u5de5\u4f5c\u76ee\u5f55\uff1a\u5b89\u88c5\u540e\u4fdd\u6301\u73b0\u72b6\uff08\u6ca1\u8bbe\u7f6e\u8fc7\u5c31\u7528\u7cfb\u7edf\u9ed8\u8ba4\u4f4d\u7f6e\uff09\u3002' 'Work directory not set: it stays as it is after the install (the system default if you never set one).')
        Say (L '\u60f3\u628a\u5de5\u4f5c\u76ee\u5f55\u653e\u5230\u522b\u5904\uff1a\u628a\u3010\u6574\u4e2a\u6587\u4ef6\u5939\u3011\uff08\u4e0d\u80fd\u53ea\u62ff install.bat \u6216 install.ps1\uff0c\u5b83\u4eec\u9700\u8981\u65c1\u8fb9\u7684' 'To keep it somewhere else: move the WHOLE folder (not just install.bat or install.ps1, which need')
        Say (L '\u5b89\u88c5\u811a\u672c\u548c bili2nb-src.zip\uff09\u79fb\u5230\u60f3\u8981\u7684\u4f4d\u7f6e\uff0c\u518d\u53cc\u51fb\u4e00\u6b21\uff1b\u6216\u8005\u5b89\u88c5\u540e\u8fd0\u884c\uff1abili2nb setup' 'the install script and bili2nb-src.zip next to them) to where you want it and double-click again; or run after installing: bili2nb setup')
      }
      Say ''
    }
  }

  # ---- plan ----------------------------------------------------------------------------------
  $uvNeeded = $false
  if (Find-Uv) { $uvDesc = "found: $((Get-Command uv).Source) ($((Invoke-Capture { uv --version }) -join ' '))" }
  else { $uvNeeded = $true; $uvDesc = "will download and run the official installer $uvUrl" }

  Update-SessionPath   # pick up PATH changes made by earlier installs (e.g. winget) in other windows
  Add-WingetPaths
  $ffNeeded = $false
  if ((Test-Command 'ffmpeg') -and (Test-Command 'ffprobe')) { $ffDesc = "found: $((Get-Command ffmpeg).Source)" }
  elseif ($noSys) { $ffDesc = 'MISSING, skipped (-NoSystemPackages): install ffmpeg yourself'
    $script:ExtraSteps.Add('install ffmpeg (with ffprobe): winget install --id Gyan.FFmpeg -e') }
  elseif (Test-Command 'winget') { $ffNeeded = $true; $ffDesc = 'MISSING: will run `winget install --id Gyan.FFmpeg -e --accept-package-agreements --accept-source-agreements`' }
  else {
    $ffDesc = 'MISSING and winget was not found (see "Still to do by hand" at the end)'
    $script:ExtraSteps.Add('install ffmpeg (with ffprobe): get winget first (Windows 10 1809+/11: install "App Installer" from https://apps.microsoft.com/detail/9nblggh4nns1, or run: Add-AppxPackage -RegisterByFamilyName -MainPackage Microsoft.DesktopAppInstaller_8wekyb3d8bbwe), then: winget install --id Gyan.FFmpeg -e. Without winget (Windows Server 2022, LTSC, Sandbox) download a build from https://www.gyan.dev/ffmpeg/builds/ and add its bin folder to PATH. Then open a new terminal.')
  }

  Say 'Bili2NotebookLM installer'
  Say "  platform : $osCaption ($archName)$archNote"
  Say "  source   : $srcDesc"
  Say "  python   : $pyVer (downloaded and managed by uv if needed; your system Python is not used)"
  Say ''
  Say 'Plan:'
  Say "  1. uv        : $uvDesc"
  Say "  2. ffmpeg    : $ffDesc"
  Say "  4. bili2nb   : uv tool install --force --python $pythonRequest --overrides <temp file> '$srcSpec'"
  Say '                 (isolated environment; gives the commands bili2nb and bili2notebooklm)'
  if ($withUpload) { Say '                 + the OPTIONAL automatic-upload components (notebooklm-py, Playwright), as requested by -WithUpload' }
  else {
    Say '                 core only (convert, merge, artifacts): no Google login needed. Add the optional automatic upload'
    Say '                 later by re-running this installer with -WithUpload'
  }
  Say '  5. PATH      : if the uv tool bin dir is not on PATH, run `uv tool update-shell` (edits your user PATH)'
  Say '  6. check     : run `bili2nb doctor`; you then run `bili2nb setup` yourself'
  if ($wd) { Say "  7. work dir  : run ``bili2nb setup --work-dir '$wd' --no-login`` (records the folder only; no login)" }
  elseif ($offerNote) { Say "  7. work dir  : $offerNote" }
  Say ''
  Say "Only user-level locations are modified (uv's tool dir, %USERPROFILE%\.local\bin, your user PATH);"
  if ($wd) {
    Say 'no administrator rights are needed by this script. Your jobs database and Google login state'
    Say 'are never touched; the work directory setting changes only in step 7.'
  } else {
    Say 'no administrator rights are needed by this script. Your work directory, jobs database and'
    Say 'Google login state are never touched.'
  }
  Say ''
  if ($dry) { Say 'Dry run: nothing was changed.'; return 0 }

  if (-not $yes) {
    $interactive = [Environment]::UserInteractive -and -not [Console]::IsInputRedirected
    if (-not $interactive) {
      Stop-Install 3 'confirmation' "there is no terminal to ask for confirmation on.`nRe-run with -Yes to approve the plan above (add -NoSystemPackages to skip ffmpeg), or -DryRun to only look at it. Nothing was changed."
    }
    $ans = Read-Host 'Proceed with the plan above? [y/N]'
    if ($ans -notmatch '^(y|yes)$') {
      Say 'Declined. Nothing was changed.'
      Say '(Add -NoSystemPackages to skip only the ffmpeg step, or -DryRun to just see the plan.)'
      return 1
    }
  }

  # ---- execute -------------------------------------------------------------------------------
  $tmp = Join-Path ([IO.Path]::GetTempPath()) ("bili2nb-install-" + [Guid]::NewGuid().ToString('N'))
  New-Item -ItemType Directory -Path $tmp | Out-Null
  try {
    if ($ffNeeded) {
      Say '==> Installing ffmpeg with winget'
      $rc = Invoke-Native { winget install --id Gyan.FFmpeg -e --accept-package-agreements --accept-source-agreements }
      Update-SessionPath
      Add-WingetPaths
      if ((Test-Command 'ffmpeg') -and (Test-Command 'ffprobe')) {
        $script:Changed.Add('ffmpeg installed with winget (remove: winget uninstall --id Gyan.FFmpeg)')
      } else {
        Write-Warning "winget exited with code $rc and ffmpeg/ffprobe are still not visible in this window."
        $script:ExtraSteps.Add('ffmpeg: if winget reported success, open a NEW terminal (PATH is refreshed only for new windows); otherwise run: winget install --id Gyan.FFmpeg -e  (or download https://www.gyan.dev/ffmpeg/builds/ and add its bin folder to PATH)')
      }
    }

    if ($uvNeeded) {
      Say "==> Installing uv (official installer: $uvUrl)"
      $uvScript = Join-Path $tmp 'uv-install.ps1'
      try { Get-Download $uvUrl $uvScript } catch {
        Stop-Install 12 'uv' "could not download the uv installer from $uvUrl.`nCheck your internet/proxy settings, or install uv by hand (https://docs.astral.sh/uv/) and re-run."
      }
      $psExe = (Get-Process -Id $PID).Path
      $env:UV_NO_MODIFY_PATH = '1'   # we edit PATH in one place (step 5) instead
      $rc = Invoke-Native { & $psExe -NoProfile -ExecutionPolicy Bypass -File $uvScript }
      Remove-Item Env:\UV_NO_MODIFY_PATH -ErrorAction SilentlyContinue
      if ($rc -ne 0) { Stop-Install 13 'uv' 'the uv installer failed (output above). Install uv by hand (https://docs.astral.sh/uv/) and re-run.' }
      if (-not (Find-Uv)) { Stop-Install 13 'uv' 'uv was installed but could not be found. Open a new terminal and re-run this installer.' }
      $script:Changed.Add("uv installed in $(Split-Path (Get-Command uv).Source) (remove: delete uv.exe and uvx.exe there)")
    }

    Say '==> Installing bili2nb with uv'
    $overrides = Join-Path $tmp 'overrides.txt'
    [IO.File]::WriteAllText($overrides, $OverridesLine + "`n", (New-Object System.Text.UTF8Encoding $false))
    $listing = (Invoke-Capture { uv tool list }) -join "`n"
    if ($listing -match '(?m)^(bili2nb .*)$') { Say "    existing installation found: $($Matches[1]) -> upgrading/reinstalling" }
    $rc = Invoke-Native { uv tool install --force --refresh --python $pythonRequest --overrides $overrides $srcSpec }
    if ($rc -ne 0) {
      Stop-Install 13 'install' @"
'uv tool install' failed (output above).
Likely causes: no network / proxy blocking github.com, pypi.org or the Python download; a dependency without
a wheel for this platform; a wrong -Ref/-Source. Manual route: download the repository zip, extract it and run
  uv tool install . --overrides overrides.txt
"@
    }
    $script:Changed.Add('bili2nb installed with uv (remove: uv tool uninstall bili2nb)')

    $binDir = ((Invoke-Capture { uv tool dir --bin }) -join '').Trim()
    $onPath = @($env:Path -split ';' | Where-Object { $_.TrimEnd('\') -ieq $binDir.TrimEnd('\') }).Count -gt 0
    if (-not $onPath) {
      Say "==> $binDir is not on your PATH; running ``uv tool update-shell`` (edits your user PATH)"
      $rc = Invoke-Native { uv tool update-shell }
      if ($rc -ne 0) { Write-Warning "'uv tool update-shell' failed. Add $binDir to your PATH manually." }
      else { $script:Changed.Add("$binDir added to your user PATH by 'uv tool update-shell' (undo: remove that entry in System Properties > Environment Variables)") }
      $env:Path = "$binDir;$env:Path"
    }
    if (-not (Test-Command 'bili2nb')) { Stop-Install 13 'path' "bili2nb was installed but is not found in $binDir." }

    Say ''
    Say '==> Checking the installation: bili2nb doctor'
    $doctorRc = Invoke-Native { bili2nb doctor }
    $workRc = 0
    if ($wd) {
      Say ''
      Say "==> Setting the work directory (no login): bili2nb setup --work-dir '$wd' --no-login"
      $workRc = Invoke-Native { bili2nb setup --work-dir $wd --no-login }
      if ($workRc -eq 0) { Say "Work directory set: $wd" }
      else {
        Write-Warning "bili2nb IS installed, but setting the work directory failed (exit $workRc; see the output above)."
        Say "Try again by hand later:  bili2nb setup --work-dir '$wd' --no-login"
      }
    }

    Say ''
    if ($doctorRc -eq 0) { Say "Installed. $((Invoke-Capture { uv tool list }) | Where-Object { $_ -match '^bili2nb ' })" }
    if ($withUpload) {
      Say 'Next step (you do this yourself; the installer never logs in for you):'
      if ($wd -and $workRc -eq 0) { Say '    bili2nb auth login        (Google login; the work directory is already set)' }
      else { Say '    bili2nb setup' }
    } else {
      Say 'Next step: convert a video (no Google login needed):'
      Say '    bili2nb <Bilibili URL>'
      Say 'Automatic upload to NotebookLM is optional; to add it later re-run this installer with -WithUpload.'
    }
    if (-not $onPath) { Say ''; Say 'Your user PATH was updated. Open a NEW terminal window before running bili2nb.' }
    if ($script:ExtraSteps.Count -gt 0) {
      Say ''; Say 'Still to do by hand:'
      foreach ($s in $script:ExtraSteps) { Say "  - $s" }
    }
    if ($doctorRc -ne 0) {
      Say ''
      Write-Warning "bili2nb is installed, but 'bili2nb doctor' reported problems (see the [FAIL] lines above)."
      return 14
    }
    if ($workRc -ne 0) { return 15 }
    Say 'Uninstall later with:  .\install.ps1 -Uninstall   (or: uv tool uninstall bili2nb)'
    return 0
  } finally {
    Remove-Item -Recurse -Force $tmp -ErrorAction SilentlyContinue
  }
}

$code = 0
# Child tools (Python, uv, winget) print non-ASCII text (the doctor report is Chinese). Make the console
# and Python agree on UTF-8 for the duration of this script, then restore both.
$prevPyUtf8 = $env:PYTHONUTF8
$prevEnc = $null
try { $prevEnc = [Console]::OutputEncoding; [Console]::OutputEncoding = New-Object System.Text.UTF8Encoding $false } catch { }
$env:PYTHONUTF8 = '1'
try {
  $result = @(Invoke-Bili2nbInstall)
  $code = [int]$result[-1]
} catch {
  $text = "$($_.Exception.Message)"
  if ($text -match '^B2N_EXIT\|(\d+)\|(?s)(.*)$') {
    [Console]::Error.WriteLine("`n$($Matches[2])")
    $code = [int]$Matches[1]
  } else {
    [Console]::Error.WriteLine("`nERROR [unexpected]: $text")
    $code = 13
  }
  if ($script:Changed.Count -gt 0) {
    [Console]::Error.WriteLine("`nThis run had already changed (nothing else was touched):")
    foreach ($c in $script:Changed) { [Console]::Error.WriteLine("  - $c") }
    [Console]::Error.WriteLine('To roll back: .\install.ps1 -Uninstall removes bili2nb; undo the other items by hand if you wish.')
  }
} finally {
  try { if ($prevEnc) { [Console]::OutputEncoding = $prevEnc } } catch { }
  if ($null -eq $prevPyUtf8) { Remove-Item Env:\PYTHONUTF8 -ErrorAction SilentlyContinue } else { $env:PYTHONUTF8 = $prevPyUtf8 }
}
if ($PSCommandPath) { exit $code }   # run as a file: set the process exit code
$global:LASTEXITCODE = $code         # run through iex: never close the user's terminal
