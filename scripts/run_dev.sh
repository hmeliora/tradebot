#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
export PYTHONPATH="${ROOT_DIR}/src"

if [[ ! -f "${ROOT_DIR}/.env" ]]; then
  cp "${ROOT_DIR}/.env.example" "${ROOT_DIR}/.env"
  "${ROOT_DIR}/.venv/bin/python" -c "
import secrets
from pathlib import Path
from binhphap.config.settings import atomic_update_env_file
atomic_update_env_file(Path('${ROOT_DIR}/.env'), {'DASHBOARD_API_TOKEN': secrets.token_urlsafe(36)})
"
  chmod 600 "${ROOT_DIR}/.env"
  echo "[Trade Pro Max] Created .env with unique 48-char DASHBOARD_API_TOKEN (chmod 600)."
fi

exec "${ROOT_DIR}/.venv/bin/python" -m binhphap.main
