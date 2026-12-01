param([string]$Python = "python", [switch]$Runtime)
$ErrorActionPreference = "Stop"
$Root = (Resolve-Path (Join-Path $PSScriptRoot "..\..")).Path
function Run-Checked { param([string]$Program, [string[]]$Arguments)
    & $Program @Arguments
    if ($LASTEXITCODE -ne 0) { throw "Validation failed ($LASTEXITCODE): $Program $Arguments" }
}
$env:PYTHONUTF8 = "1"
Push-Location $Root
try {
    Run-Checked $Python @("-m", "pip", "check")
    Run-Checked $Python @("-m", "pytest", "tests", "-q")
    Run-Checked $Python @("-m", "tools.generate_sbom", "--strict")
    $preflight = @("-m", "tools.release_preflight")
    if ($Runtime) { $preflight += "--runtime" }
    Run-Checked $Python $preflight
} finally { Pop-Location }
Write-Host "Software release gate passed. Physical qualification is separate."
