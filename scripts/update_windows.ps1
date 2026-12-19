# Trade Pro Max - 1-Click Safe Updater for Windows (Way 2: Manual / Scheduled)
# Safely pulls latest verified code from Private GitHub without touching .env or data/binhphap.db.
param(
    [string]$Branch = "main",
    [switch]$RunTests,
    [switch]$NoRestart
)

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

Write-Host "============================================================" -ForegroundColor Cyan
Write-Host "  TRADE PRO MAX - 1-CLICK SAFE UPDATER (WINDOWS)" -ForegroundColor Cyan
Write-Host "============================================================" -ForegroundColor Cyan

if (-not (Get-Command git -ErrorAction SilentlyContinue)) {
    Write-Error "Git is not installed. Please install Git for Windows: https://git-scm.com/download/win"
    exit 1
}

if (-not (Test-Path (Join-Path $RootDir ".git"))) {
    Write-Error "This folder is not a Git repository. Clone your Private GitHub repo first."
    exit 1
}

# 1. Abort if tracked files have real content edits (ignore & normalize CRLF-only line-ending churn on Windows)
$DirtyTracked = git -c core.autocrlf=false diff --name-only --ignore-cr-at-eol
if ($DirtyTracked) {
    Write-Host "[BLOCKED] Local tracked files have uncommitted edits:" -ForegroundColor Red
    Write-Host $DirtyTracked -ForegroundColor Yellow
    Write-Host "Commit or discard local tracked edits first. (.env and data/*.db are ignored & safe.)" -ForegroundColor Yellow
    exit 1
}
$CrlfOnly = git status --porcelain --untracked-files=no
if ($CrlfOnly) {
    git checkout -- . 2>$null
}

$PrevCommit = (git rev-parse HEAD).Trim()
$ReqPath = Join-Path $RootDir "requirements.txt"
$PrevReqHash = if (Test-Path $ReqPath) { (Get-FileHash $ReqPath -Algorithm SHA256).Hash } else { "" }

# 2. Fetch latest commit metadata from GitHub (auto-prompts 1-time Read-Only Token if Private)
Write-Host "[1/5] Checking GitHub (origin/$Branch)..." -ForegroundColor Cyan
$env:GIT_TERMINAL_PROMPT = "0"
$OldEap = $ErrorActionPreference
$ErrorActionPreference = "Continue"
git -c credential.helper= fetch origin $Branch 2>$null
$FetchCode = $LASTEXITCODE
$ErrorActionPreference = $OldEap

if ($FetchCode -ne 0) {
    $OriginUrl = (git remote get-url origin).Trim()
    if ($OriginUrl -match "^https://([^@/]+@)?(github\.com/([^/]+)/(.+))$") {
        $RepoPath = $Matches[2]
        $RepoOwner = $Matches[3]
        Write-Host ""
        Write-Host "[AUTH] Repo Private can dan GitHub Read-Only Token 1 LAN DUY NHAT (se tu nho vinh vien):" -ForegroundColor Yellow
        $RawToken = Read-Host "Dan token (github_pat_...) roi bam Enter"
        $CleanToken = ($RawToken -replace "\s+", "").Trim()
        if (-not $CleanToken) {
            Write-Host "[CANCELLED] Chua nhap token. Khong thay doi gi." -ForegroundColor Red
            exit 1
        }
        $NewUrl = "https://${RepoOwner}:${CleanToken}@${RepoPath}"
        git remote set-url origin $NewUrl
        $ErrorActionPreference = "Continue"
        git -c credential.helper= fetch origin $Branch
        $RetryCode = $LASTEXITCODE
        $ErrorActionPreference = $OldEap
        if ($RetryCode -ne 0) {
            git remote set-url origin $OriginUrl
            Write-Host "[ERROR] Token khong dung hoac chua cap quyen Contents: Read-only cho repo nay!" -ForegroundColor Red
            exit 1
        }
        Write-Host "[OK] Da luu token chi-doc thanh cong! Tu lan sau bam dup la tu update luon!" -ForegroundColor Green
    } else {
        Write-Error "git fetch failed. Check network or GitHub remote URL."
        exit 1
    }
}

$RemoteCommit = (git rev-parse "origin/$Branch").Trim()
if ($PrevCommit -eq $RemoteCommit) {
    Write-Host "[OK] Already up to date ($($PrevCommit.Substring(0, 7))). No restart needed!" -ForegroundColor Green
    exit 0
}

Write-Host "[2/5] New update found: $($PrevCommit.Substring(0, 7)) -> $($RemoteCommit.Substring(0, 7))" -ForegroundColor Green
git log --oneline "$PrevCommit..origin/$Branch"

# 3. Fast-forward pull (never creates surprise merge commits; safe against PS 5.1 stderr progress lines)
Write-Host "[3/5] Pulling latest code (git pull --ff-only)..." -ForegroundColor Cyan
$ErrorActionPreference = "Continue"
git -c credential.helper= pull --ff-only origin $Branch
$PullCode = $LASTEXITCODE
$ErrorActionPreference = $OldEap
if ($PullCode -ne 0) {
    Write-Error "git pull --ff-only failed. Please inspect branch divergence."
    exit 1
}

# 4. Ensure .venv exists & update packages ONLY if requirements.txt changed (or missing core deps)
$VenvDir = Join-Path $RootDir ".venv"
$VenvPython = Join-Path $VenvDir "Scripts\python.exe"
$NewReqHash = if (Test-Path $ReqPath) { (Get-FileHash $ReqPath -Algorithm SHA256).Hash } else { "" }

$ErrorActionPreference = "Continue"
if (-not (Test-Path $VenvPython)) {
    if (Test-Path $VenvDir) {
        Write-Host "[4/5] Removing incompatible non-Windows .venv..." -ForegroundColor Yellow
        Remove-Item -Recurse -Force $VenvDir
    }
    Write-Host "[4/5] Creating Windows virtual environment (.venv)..." -ForegroundColor Cyan
    if (Get-Command py -ErrorAction SilentlyContinue) {
        & py -3 -m venv $VenvDir
    } else {
        & python -m venv $VenvDir
    }
    & $VenvPython -m pip install --upgrade pip
    & $VenvPython -m pip install -r $ReqPath
    if ($LASTEXITCODE -ne 0) {
        Write-Host "[ERROR] pip install failed!" -ForegroundColor Red
        exit 1
    }
} elseif ($NewReqHash -ne $PrevReqHash) {
    Write-Host "[4/5] requirements.txt changed -> installing updated packages..." -ForegroundColor Cyan
    & $VenvPython -m pip install -r $ReqPath
    if ($LASTEXITCODE -ne 0) {
        Write-Host "[ERROR] pip install failed!" -ForegroundColor Red
        exit 1
    }
} else {
    Write-Host "[4/5] Dependencies unchanged -> skipped pip install (fast update)." -ForegroundColor DarkGray
}

# 5. Pre-restart integrity check with AUTOMATIC ROLLBACK if syntax/tests fail
Write-Host "[5/5] Verifying Python syntax before restarting..." -ForegroundColor Cyan
& $VenvPython -m compileall -q (Join-Path $RootDir "src")
$CompileCode = $LASTEXITCODE
if ($CompileCode -ne 0) {
    Write-Host "[ERROR] Syntax check failed! Auto-rolling back to $PrevCommit..." -ForegroundColor Red
    git reset --hard $PrevCommit
    exit 1
}

if ($RunTests) {
    Write-Host "[5/5] Running pytest suite..." -ForegroundColor Cyan
    & $VenvPython -m pytest -q tests
    $TestCode = $LASTEXITCODE
    if ($TestCode -ne 0) {
        Write-Host "[ERROR] Tests failed! Auto-rolling back to $PrevCommit..." -ForegroundColor Red
        git reset --hard $PrevCommit
        exit 1
    }
}
$ErrorActionPreference = $OldEap

Write-Host "[OK] Verification passed! (.env & data/binhphap.db preserved 100%)" -ForegroundColor Green

if ($NoRestart) {
    Write-Host "[INFO] -NoRestart set. Restart run_windows.bat manually when ready." -ForegroundColor Yellow
    exit 0
}

# 6. Gracefully stop old Trade Pro Max server (both command-line match & Python holding port 8000) & launch updated version
$StopIds = New-Object System.Collections.Generic.HashSet[int]
Get-CimInstance Win32_Process -ErrorAction SilentlyContinue | Where-Object {
    $_.CommandLine -and $_.CommandLine -match "binhphap\.main"
} | ForEach-Object { [void]$StopIds.Add([int]$_.ProcessId) }

try {
    Get-NetTCPConnection -LocalPort 8000 -State Listen -ErrorAction SilentlyContinue | ForEach-Object {
        $ownerPid = [int]$_.OwningProcess
        $p = Get-Process -Id $ownerPid -ErrorAction SilentlyContinue
        if ($p -and $p.ProcessName -like "python*") {
            [void]$StopIds.Add($ownerPid)
        }
    }
} catch {}

if ($StopIds.Count -gt 0) {
    foreach ($pidToStop in $StopIds) {
        Write-Host "Stopping old server PID $pidToStop..." -ForegroundColor Yellow
        Stop-Process -Id $pidToStop -Force -ErrorAction SilentlyContinue
    }
    Start-Sleep -Seconds 2
}

Write-Host "Starting updated Trade Pro Max server in new window..." -ForegroundColor Green
$LauncherScript = Join-Path $PSScriptRoot "run_windows.ps1"
Start-Process -FilePath "powershell.exe" -ArgumentList @(
    "-NoExit",
    "-NoProfile",
    "-ExecutionPolicy", "Bypass",
    "-File", "`"$LauncherScript`""
)
Write-Host "[DONE] Update complete! Press Ctrl+Shift+R on browser to load latest UI." -ForegroundColor Green
