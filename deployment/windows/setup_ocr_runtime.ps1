param([string]$Python = "", [switch]$Recreate)
$ErrorActionPreference = "Stop"
$Root = (Resolve-Path (Join-Path $PSScriptRoot "..\..")).Path
$Venv = Join-Path $Root ".ocr_venv"
$Exe = Join-Path $Venv "Scripts\python.exe"
function Run-Checked { param([string]$Program, [string[]]$Arguments)
    & $Program @Arguments
    if ($LASTEXITCODE -ne 0) { throw "Command failed ($LASTEXITCODE): $Program $Arguments" }
}
if ($Recreate -and (Test-Path $Venv)) {
    # Only the dedicated OCR environment is removed. Never remove the platform environment.
    Remove-Item -LiteralPath $Venv -Recurse -Force
}
if (!(Test-Path $Exe)) {
    if ($Python) { Run-Checked $Python @("-m", "venv", $Venv) }
    else { Run-Checked "py" @("-3.11", "-m", "venv", $Venv) }
}
Run-Checked $Exe @("-m", "pip", "install", "--upgrade", "pip")
Run-Checked $Exe @("-m", "pip", "install", "paddlepaddle==3.2.0", "-i", "https://www.paddlepaddle.org.cn/packages/stable/cpu/")
Run-Checked $Exe @("-m", "pip", "install", "-r", (Join-Path $Root "deployment\requirements\windows_cpu_ocr.txt"))
Run-Checked $Exe @("-m", "pip", "check")
Run-Checked $Exe @("-I", (Join-Path $Root "services\ocr\engine\core\paddle_worker.py"), "--check")
Write-Host "OCR CPU runtime verified at $Exe. Launch EYRES with your existing platform Python."
