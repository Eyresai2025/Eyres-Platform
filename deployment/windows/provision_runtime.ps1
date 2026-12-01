param([string]$Python = "", [switch]$IncludeDev)
$ErrorActionPreference = "Stop"
$Root = (Resolve-Path (Join-Path $PSScriptRoot "..\..")).Path
$Venv = Join-Path $Root ".venv"
$Exe = Join-Path $Venv "Scripts\python.exe"
function Run-Checked { param([string]$Program, [string[]]$Arguments)
    & $Program @Arguments
    if ($LASTEXITCODE -ne 0) { throw "Command failed ($LASTEXITCODE): $Program" }
}
if (Test-Path $Venv) { throw "Existing .venv retained. Use a fresh install or validate existing runtime manually." }
if ($Python) {
    Run-Checked $Python @("-c", "import sys; raise SystemExit(0 if sys.version_info[:2]==(3,11) else 2)")
    Run-Checked $Python @("-m", "venv", $Venv)
} else { Run-Checked "py" @("-3.11", "-m", "venv", $Venv) }
Push-Location $Root
try {
    # Local vendor wheels must be provisioned separately if not available online.
    Run-Checked $Exe @("-m", "pip", "install", "-r", "requirements.txt")
    if ($IncludeDev) { Run-Checked $Exe @("-m", "pip", "install", "-r", "requirements-dev.txt") }
    Run-Checked $Exe @("-m", "pip", "check")
    Run-Checked $Exe @("-m", "tools.release_preflight")
} finally { Pop-Location }
Write-Host "Platform runtime provisioned; configure .env, MongoDB, vendor SDKs and OCR runtime separately."
