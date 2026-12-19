#!/usr/bin/env bash
# Trade Pro Max - Safe Release Pusher (macOS)
# Verifies zero secrets staged, runs full pytest + JS syntax check, then commits & pushes to GitHub.
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT_DIR"

MSG="${1:-Update Trade Pro Max}"

echo "[1/4] Security audit: checking no .env or SQLite DB is tracked..."
LEAKED="$(git ls-files | grep -E '(^\.env$|\.db$|\.db-wal$|\.db-shm$|\.key$|\.pem$)' || true)"
if [[ -n "$LEAKED" ]]; then
  echo "[BLOCKED] Sensitive file detected in Git index:"
  echo "$LEAKED"
  exit 1
fi

echo "[2/4] Running full pytest suite..."
.venv/bin/pytest -q tests

echo "[3/4] Checking frontend JS syntax..."
if command -v node >/dev/null 2>&1; then
  node --check web/app.js
fi

echo "[4/4] Staging, committing & pushing to origin/main..."
git add -A
if git diff --cached --quiet; then
  echo "[INFO] No new changes to commit."
else
  git commit -m "$MSG"
fi

if git remote get-url origin >/dev/null 2>&1; then
  git push origin main
  echo "[DONE] Pushed verified release to GitHub! Click update_windows.bat on Windows X99."
else
  echo "[INFO] Commit saved locally. Add your Private GitHub remote first:"
  echo "       git remote add origin https://github.com/<USER>/<PRIVATE_REPO>.git"
  echo "       git push -u origin main"
fi
