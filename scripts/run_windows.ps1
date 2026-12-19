# Binh Phap V2 - Native Windows PowerShell Launcher
$ErrorActionPreference = "Stop"

$RootDir = Split-Path -Parent $PSScriptRoot
Set-Location $RootDir

$env:PYTHONPATH = Join-Path $RootDir "src"
$env:PYTHONUTF8 = "1"

# Locate Python 3.9+ (prefer py launcher or python on PATH)
$PythonCmd = $null
if (Get-Command py -ErrorAction SilentlyContinue) {
    $PythonCmd = "py"
    $PythonArgs = @("-3")
} elseif (Get-Command python -ErrorAction SilentlyContinue) {
    $PythonCmd = "python"
    $PythonArgs = @()
} else {
    Write-Error "Python 3.10+ not found. Please install Python from https://www.python.org/downloads/ (check 'Add Python to PATH')."
    exit 1
}

$VenvPython = Join-Path $RootDir ".venv\Scripts\python.exe"
if (-not (Test-Path $VenvPython)) {
    Write-Host "[Trade Pro Max] Creating Windows virtual environment (.venv)..." -ForegroundColor Cyan
    & $PythonCmd @PythonArgs -m venv (Join-Path $RootDir ".venv")
    Write-Host "[Trade Pro Max] Installing dependencies (first run only)..." -ForegroundColor Cyan
    & $VenvPython -m pip install --upgrade pip
    & $VenvPython -m pip install -r (Join-Path $RootDir "requirements.txt")
}

$EnvFile = Join-Path $RootDir ".env"
if (-not (Test-Path $EnvFile)) {
    Copy-Item (Join-Path $RootDir ".env.example") $EnvFile
    & $VenvPython -c "import secrets; from pathlib import Path; from binhphap.config.settings import atomic_update_env_file; atomic_update_env_file(Path(r'$EnvFile'), {'DASHBOARD_API_TOKEN': secrets.token_urlsafe(36)})"
    Write-Host "[Trade Pro Max] Created .env with unique strong 48-char DASHBOARD_API_TOKEN." -ForegroundColor Green
}

Write-Host "[Trade Pro Max] Starting server on http://127.0.0.1:8000 ..." -ForegroundColor Green
Start-Process "http://127.0.0.1:8000"
& $VenvPython -m binhphap.main
