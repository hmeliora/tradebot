# Trade Pro Max - Native Windows PowerShell Launcher (UTF-8, Safe Port 8000, Wait-Before-Browser)
$ErrorActionPreference = "Stop"

try {
    [Console]::InputEncoding = [System.Text.Encoding]::UTF8
    [Console]::OutputEncoding = [System.Text.Encoding]::UTF8
    $OutputEncoding = [System.Text.Encoding]::UTF8
    cmd /c "chcp 65001 >nul" 2>$null
} catch {}

$RootDir = Split-Path -Parent $PSScriptRoot
Set-Location $RootDir

$env:PYTHONPATH = Join-Path $RootDir "src"
$env:PYTHONUTF8 = "1"
$env:PYTHONIOENCODING = "utf-8"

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

$VenvDir = Join-Path $RootDir ".venv"
$VenvPython = Join-Path $VenvDir "Scripts\python.exe"
$ReqFile = Join-Path $RootDir "requirements.txt"

if (-not (Test-Path $VenvPython)) {
    # Clean up stale POSIX/macOS .venv if folder was copied directly from Mac to Windows
    if (Test-Path $VenvDir) {
        Write-Host "[Trade Pro Max] Removing incompatible non-Windows .venv..." -ForegroundColor Yellow
        Remove-Item -Recurse -Force $VenvDir
    }
    Write-Host "[Trade Pro Max] Creating Windows virtual environment (.venv)..." -ForegroundColor Cyan
    $ErrorActionPreference = "Continue"
    & $PythonCmd @PythonArgs -m venv $VenvDir
    if ($LASTEXITCODE -ne 0 -or -not (Test-Path $VenvPython)) {
        Write-Error "Failed to create Python virtual environment (.venv)."
        exit 1
    }
    $ErrorActionPreference = "Stop"
}

# Self-healing dependency check: auto-installs on first run OR resumes cleanly if a prior pip install was interrupted
$ErrorActionPreference = "Continue"
& $VenvPython -c "import uvicorn, fastapi, ccxt, pandas, numpy, websockets, httpx, yaml, dotenv" 2>$null
$DepsOk = ($LASTEXITCODE -eq 0)
if (-not $DepsOk) {
    Write-Host "[Trade Pro Max] Installing Python dependencies (first run or recovery)..." -ForegroundColor Cyan
    & $VenvPython -m pip install --upgrade pip
    & $VenvPython -m pip install -r $ReqFile
    if ($LASTEXITCODE -ne 0) {
        Write-Host "[ERROR] pip install failed. If using Python 3.14+, please install Python 3.11 or 3.12 from python.org." -ForegroundColor Red
        exit 1
    }
}
$ErrorActionPreference = "Stop"

$EnvFile = Join-Path $RootDir ".env"
if (-not (Test-Path $EnvFile)) {
    Copy-Item (Join-Path $RootDir ".env.example") $EnvFile
    $env:TPM_ENV_PATH = $EnvFile
    $ErrorActionPreference = "Continue"
    & $VenvPython -c "import os, secrets; from pathlib import Path; from binhphap.config.settings import atomic_update_env_file; atomic_update_env_file(Path(os.environ['TPM_ENV_PATH']), {'DASHBOARD_API_TOKEN': secrets.token_urlsafe(36)})"
    $InitEnvCode = $LASTEXITCODE
    $ErrorActionPreference = "Stop"
    Remove-Item Env:TPM_ENV_PATH -ErrorAction SilentlyContinue
    if ($InitEnvCode -ne 0) {
        Write-Error "Failed to initialize .env token."
        exit 1
    }
    Write-Host "[Trade Pro Max] Created .env with unique strong 48-char DASHBOARD_API_TOKEN." -ForegroundColor Green
}

# Stop any stale Trade Pro Max Python server already holding port 8000 (prevents WinError 10048)
$StaleIds = New-Object System.Collections.Generic.HashSet[int]
Get-CimInstance Win32_Process -ErrorAction SilentlyContinue | Where-Object {
    $_.CommandLine -and $_.CommandLine -match "binhphap\.main"
} | ForEach-Object { [void]$StaleIds.Add([int]$_.ProcessId) }

try {
    Get-NetTCPConnection -LocalPort 8000 -State Listen -ErrorAction SilentlyContinue | ForEach-Object {
        $ownerPid = [int]$_.OwningProcess
        $p = Get-Process -Id $ownerPid -ErrorAction SilentlyContinue
        if ($p -and $p.ProcessName -like "python*") {
            [void]$StaleIds.Add($ownerPid)
        }
    }
} catch {}

if ($StaleIds.Count -gt 0) {
    foreach ($stalePid in $StaleIds) {
        Write-Host "[Trade Pro Max] Stopping previous server PID $stalePid..." -ForegroundColor Yellow
        Stop-Process -Id $stalePid -Force -ErrorAction SilentlyContinue
    }
    Start-Sleep -Seconds 1
}

Write-Host "[Trade Pro Max] Starting server on http://127.0.0.1:8000 ..." -ForegroundColor Green
# Open browser ONLY after TCP 127.0.0.1:8000 is actually listening (prevents ERR_CONNECTION_REFUSED on slow boot)
$BrowserWaiter = "for(`$i=0;`$i -lt 50;`$i++){try{`$c=New-Object System.Net.Sockets.TcpClient('127.0.0.1',8000);`$c.Close();Start-Process 'http://127.0.0.1:8000';break}catch{Start-Sleep -Milliseconds 500}}"
Start-Process -FilePath "powershell.exe" -WindowStyle Hidden -ArgumentList @("-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", $BrowserWaiter)

# Keep ErrorActionPreference=Continue while running uvicorn so stderr INFO logs never trigger PS 5.1 NativeCommandError
$ErrorActionPreference = "Continue"
& $VenvPython -m binhphap.main
exit $LASTEXITCODE
