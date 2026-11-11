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
    5. make the commands available on PATH (`uv tool update-shell`, edits your *user* PATH)
    6. run `bili2nb doctor` and print the next step (`bili2nb setup`; you log in yourself)

  It never logs in to Google, never reads credentials, sends no telemetry and does not change
  the machine execution policy or any system setting.

  Environment variables (useful with `irm | iex`): BILI2NB_REF, BILI2NB_SOURCE, BILI2NB_PYTHON,
  BILI2NB_YES=1, BILI2NB_DRY_RUN=1, BILI2NB_NO_SYSTEM_PACKAGES=1, BILI2NB_UNINSTALL=1,
  BILI2NB_ALLOW_X64_EMULATION=1, BILI2NB_UV_INSTALLER_URL (https only).

  Exit codes: 0 ok | 1 declined | 2 bad usage | 3 not interactive and -Yes is missing
              10 unsupported platform | 11 permission | 12 network | 13 install failed
              14 installed, but `bili2nb doctor` reports problems
  (When run through `iex` the code is left in $LASTEXITCODE; your terminal is never closed.)
#>
[CmdletBinding()]
param(
  [switch]$Yes,
  [switch]$DryRun,
  [switch]$NoSystemPackages,
  [switch]$Uninstall,
  [switch]$AllowX64Emulation,
  [string]$Ref,
  [string]$Source,
  [string]$Python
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

function Invoke-Native([scriptblock]$Block) {
  # Native tools write progress to stderr; keep that from becoming a terminating error in PS 5.1.
  $prev = $ErrorActionPreference
  $ErrorActionPreference = 'Continue'
  try { & $Block | Out-Host; return $LASTEXITCODE } finally { $ErrorActionPreference = $prev }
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

function Test-Command([string]$Name) { return [bool](Get-Command $Name -ErrorAction SilentlyContinue) }

function Find-Uv {
  if (Test-Command 'uv') { return $true }
  foreach ($d in @($env:UV_INSTALL_DIR, (Join-Path $HOME '.local\bin'), (Join-Path $HOME '.cargo\bin'))) {
    if ($d -and (Test-Path (Join-Path $d 'uv.exe'))) { $env:Path = "$d;$env:Path"; return $true }
  }
  return $false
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
  $ref = if ($Ref) { $Ref } elseif ($env:BILI2NB_REF) { $env:BILI2NB_REF } else { 'main' }
  $source = if ($Source) { $Source } else { $env:BILI2NB_SOURCE }
  $pyVer = if ($Python) { $Python } elseif ($env:BILI2NB_PYTHON) { $env:BILI2NB_PYTHON } else { '3.12' }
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
  } elseif ($source -match '^(http|ftp|file)://') {
    Stop-Install 2 'arguments' "-Source URLs must use https:// (got '$source')"
  } elseif (Test-Path -LiteralPath $source) {
    $srcSpec = (Resolve-Path -LiteralPath $source).ProviderPath
    $srcDesc = "local $srcSpec"
  } else {
    Stop-Install 2 'arguments' "-Source '$source' is neither an existing path nor an https:// URL"
  }

  # ---- uninstall -----------------------------------------------------------------------------
  if ($uninstall) {
    Say "Plan: uninstall the 'bili2nb' tool (removes the bili2nb and bili2notebooklm commands)."
    Say '      Your work directory, jobs database and Google login state are NOT touched.'
    if ($dry) { Say 'Dry run: nothing was changed.'; return 0 }
    if (-not (Find-Uv)) {
      Say 'uv is not installed, so there is no uv-managed bili2nb to remove. Nothing to do.'
    } else {
      $listing = (& uv tool list 2>$null) -join "`n"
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

  # ---- plan ----------------------------------------------------------------------------------
  $uvNeeded = $false
  if (Find-Uv) { $uvDesc = "found: $((Get-Command uv).Source) ($(& uv --version))" }
  else { $uvNeeded = $true; $uvDesc = "will download and run the official installer $uvUrl" }

  $ffNeeded = $false
  if ((Test-Command 'ffmpeg') -and (Test-Command 'ffprobe')) { $ffDesc = "found: $((Get-Command ffmpeg).Source)" }
  elseif ($noSys) { $ffDesc = 'MISSING, skipped (-NoSystemPackages): install ffmpeg yourself'
    $script:ExtraSteps.Add('install ffmpeg (with ffprobe): winget install --id Gyan.FFmpeg -e') }
  elseif (Test-Command 'winget') { $ffNeeded = $true; $ffDesc = 'MISSING: will run `winget install --id Gyan.FFmpeg -e --accept-package-agreements --accept-source-agreements`' }
  else { $ffDesc = 'MISSING and winget was not found: install "App Installer" from the Microsoft Store (or ffmpeg manually, https://www.gyan.dev/ffmpeg/builds/)'
    $script:ExtraSteps.Add('install ffmpeg (with ffprobe) manually, then open a new terminal') }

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
  Say '  5. PATH      : if the uv tool bin dir is not on PATH, run `uv tool update-shell` (edits your user PATH)'
  Say '  6. check     : run `bili2nb doctor`; you then run `bili2nb setup` yourself (Google login)'
  Say ''
  if ($dry) { Say 'Dry run: nothing was changed.'; return 0 }

  if ($ffNeeded -and -not $yes) {
    $interactive = [Environment]::UserInteractive -and -not [Console]::IsInputRedirected
    if (-not $interactive) {
      Stop-Install 3 'confirmation' "this needs to install ffmpeg with winget but there is no terminal to ask on.`nRe-run with -Yes to allow it, or with -NoSystemPackages to skip it (then install ffmpeg yourself). Nothing was changed."
    }
    $ans = Read-Host 'Install ffmpeg with winget as described above? [y/N]'
    if ($ans -notmatch '^(y|yes)$') {
      Say 'Declined. Nothing was changed.'
      Say 'Re-run with -NoSystemPackages to install bili2nb without ffmpeg, or install ffmpeg yourself.'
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
      if ($rc -ne 0) {
        Write-Warning "winget exited with code $rc. Install ffmpeg manually (https://www.gyan.dev/ffmpeg/builds/)."
        $script:ExtraSteps.Add('install ffmpeg (with ffprobe): winget install --id Gyan.FFmpeg -e')
      }
      Update-SessionPath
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
    }

    Say '==> Installing bili2nb with uv'
    $overrides = Join-Path $tmp 'overrides.txt'
    [IO.File]::WriteAllText($overrides, $OverridesLine + "`n", (New-Object System.Text.UTF8Encoding $false))
    $listing = (& uv tool list 2>$null) -join "`n"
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

    $binDir = (& uv tool dir --bin).Trim()
    $onPath = @($env:Path -split ';' | Where-Object { $_.TrimEnd('\') -ieq $binDir.TrimEnd('\') }).Count -gt 0
    if (-not $onPath) {
      Say "==> $binDir is not on your PATH; running ``uv tool update-shell`` (edits your user PATH)"
      $rc = Invoke-Native { uv tool update-shell }
      if ($rc -ne 0) { Write-Warning "'uv tool update-shell' failed. Add $binDir to your PATH manually." }
      $env:Path = "$binDir;$env:Path"
    }
    if (-not (Test-Command 'bili2nb')) { Stop-Install 13 'path' "bili2nb was installed but is not found in $binDir." }

    Say ''
    Say '==> Checking the installation: bili2nb doctor'
    $doctorRc = Invoke-Native { bili2nb doctor }
    Say ''
    if ($doctorRc -eq 0) { Say "Installed. $((& uv tool list 2>$null) | Where-Object { $_ -match '^bili2nb ' })" }
    Say 'Next step (you do this yourself; the installer never logs in for you):'
    Say '    bili2nb setup'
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
    Say 'Uninstall later with:  .\install.ps1 -Uninstall   (or: uv tool uninstall bili2nb)'
    return 0
  } finally {
    Remove-Item -Recurse -Force $tmp -ErrorAction SilentlyContinue
  }
}

$code = 0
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
}
if ($PSCommandPath) { exit $code }   # run as a file: set the process exit code
$global:LASTEXITCODE = $code         # run through iex: never close the user's terminal
