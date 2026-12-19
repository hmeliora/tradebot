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
    $env:TPM_ENV_PATH = $EnvFile
    & $VenvPython -c "import os, secrets; from pathlib import Path; from binhphap.config.settings import atomic_update_env_file; atomic_update_env_file(Path(os.environ['TPM_ENV_PATH']), {'DASHBOARD_API_TOKEN': secrets.token_urlsafe(36)})"
    Remove-Item Env:TPM_ENV_PATH -ErrorAction SilentlyContinue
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

& $VenvPython -m binhphap.main
