param([string]$Python = "python", [Parameter(Mandatory=$true)][string]$BuildPython, [Parameter(Mandatory=$true)][string]$ISCC)
$ErrorActionPreference = "Stop"
$Root = (Resolve-Path (Join-Path $PSScriptRoot "..\..")).Path
function Run-Checked { param([string]$Program, [string[]]$Arguments)
    & $Program @Arguments
    if ($LASTEXITCODE -ne 0) { throw "Build command failed ($LASTEXITCODE): $Program" }
}
if (!(Test-Path -LiteralPath $ISCC -PathType Leaf)) { throw "Specify the installed Inno Setup ISCC.exe path." }
$env:PYTHONUTF8 = "1"
Push-Location $Root
try {
    # Validate on the known-good platform Python; PyInstaller is a separate build tool.
    Run-Checked $Python @("-m", "pip", "check")
    Run-Checked $Python @("-m", "pytest", "tests", "-q")
    Run-Checked $Python @("-m", "tools.release_preflight")
    Run-Checked $BuildPython @("-c", "import sys; raise SystemExit(0 if sys.version_info[:2]==(3,11) else 2)")
    Run-Checked $BuildPython @("-m", "PyInstaller", "--version")
    $Version = & $Python -c "from app_core.version import VERSION; print(VERSION)"
    if ($LASTEXITCODE -ne 0) { throw "Version read failed" }
    $Build = Join-Path $Root ("build\release_" + (Get-Date -Format "yyyyMMdd_HHmmss_fff"))
    $Stage = Join-Path $Build "payload"
    $Dist = Join-Path $Build "launcher"
    $Installer = Join-Path $Build "installer"
    New-Item -ItemType Directory -Path $Build, $Installer | Out-Null
    Run-Checked $Python @("-m", "tools.stage_release", $Stage)
    Run-Checked $Python @("-m", "tools.stage_release", $Stage, "--verify", "--strict")
    Run-Checked $BuildPython @("-m", "PyInstaller", "--noconfirm", "--onefile", "--windowed", "--name", "EYRES", "--icon", (Join-Path $Root "ui\assets\app.ico"), "--distpath", $Dist, "--workpath", (Join-Path $Build "work"), "--specpath", $Build, "deployment\windows\launcher.py")
    Run-Checked $Python @("-m", "tools.stage_release", $Stage, "--verify", "--strict")
    Run-Checked $ISCC @("/DPayloadDir=$Stage", "/DLauncherDir=$Dist", "/DReleaseVersion=$Version", "/O$Installer", "deployment\windows\release_installer.iss")
    & $Python -m pip freeze | Set-Content -Encoding UTF8 (Join-Path $Build "platform-environment.txt")
    if ($LASTEXITCODE -ne 0) { throw "Could not record build environment" }
    & $BuildPython -m pip freeze | Set-Content -Encoding UTF8 (Join-Path $Build "build-environment.txt")
    if ($LASTEXITCODE -ne 0) { throw "Could not record launcher build environment" }
    $Hashes = @(Get-ChildItem -Path $Installer -Filter "*.exe" | Get-FileHash -Algorithm SHA256)
    if ($Hashes.Count -ne 1) { throw "Expected exactly one installer output" }
    $Hashes | ConvertTo-Json | Set-Content -Encoding UTF8 (Join-Path $Build "installer-sha256.json")
    $Hashes | Format-Table -AutoSize
    Write-Host "Installer: $Installer (unsigned release candidate; qualification required)"
} finally { Pop-Location }
