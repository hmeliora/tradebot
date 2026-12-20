"""Environment-aware application settings merging .env and YAML configs."""

from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Dict, List, Optional

import yaml
from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

from binhphap.config.models import ExchangesConfig, RiskConfig, StrategiesConfig
from binhphap.core.enums import ExecutionMode


def _default_root_dir() -> Path:
    return Path(__file__).resolve().parents[3]


def mask_secret(value: str) -> str:
    """Return a safe masked representation (e.g. '••••1234') without ever exposing raw secrets."""
    cleaned = (value or "").strip()
    if not cleaned:
        return ""
    if len(cleaned) <= 4:
        return "••••"
    return f"••••{cleaned[-4:]}"


def parse_api_key_list(*raw_sources: str) -> List[str]:
    """Merge comma/newline-separated API key strings into a deduplicated ordered list."""
    out: List[str] = []
    seen = set()
    for src in raw_sources:
        if not src:
            continue
        for token in re.split(r"[\n,;]+", src):
            cleaned = token.strip()
            if cleaned and cleaned not in seen:
                seen.add(cleaned)
                out.append(cleaned)
    return out


def atomic_update_env_file(env_path: Path, updates: Dict[str, str]) -> None:
    """Atomically update or append key=value pairs in a local .env file while preserving comments & unrelated keys."""
    if not updates:
        return

    def _format_val(val: str) -> str:
        clean = str(val).replace("\r", "").replace("\n", ",")
        if any(ch in clean for ch in (" ", "#", '"', "'")):
            escaped = clean.replace("\\", "\\\\").replace('"', '\\"')
            return f'"{escaped}"'
        return clean

    existing_lines: List[str] = []
    if env_path.exists():
        existing_lines = env_path.read_text(encoding="utf-8").splitlines()

    remaining = dict(updates)
    out_lines: List[str] = []
    key_re = re.compile(r"^\s*([A-Za-z_][A-Za-z0-9_]*)\s*=")

    for line in existing_lines:
        m = key_re.match(line)
        if m and m.group(1) in remaining:
            k = m.group(1)
            out_lines.append(f"{k}={_format_val(remaining.pop(k))}")
        else:
            out_lines.append(line)

    if remaining:
        if out_lines and out_lines[-1].strip() != "":
            out_lines.append("")
        for k, v in remaining.items():
            out_lines.append(f"{k}={_format_val(v)}")

    env_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = env_path.with_suffix(".env.tmp")
    tmp_path.write_text("\n".join(out_lines) + "\n", encoding="utf-8")
    try:
        if os.name == "posix":
            os.chmod(tmp_path, 0o600)
    except OSError:
        pass
    # Retry briefly on Windows when Antivirus/Defender transiently locks newly written .env.tmp
    last_err: Optional[OSError] = None
    for attempt in range(4):
        try:
            tmp_path.replace(env_path)
            last_err = None
            break
        except PermissionError as exc:
            last_err = exc
            import time

            time.sleep(0.08 * (attempt + 1))
    if last_err is not None:
        try:
            tmp_path.unlink(missing_ok=True)
        except OSError:
            pass
        raise last_err
    try:
        if os.name == "posix":
            os.chmod(env_path, 0o600)
    except OSError:
        pass


class EnvSettings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_env: str = Field(default="dev", alias="APP_ENV")
    app_host: str = Field(default="127.0.0.1", alias="APP_HOST")
    app_port: int = Field(default=8000, alias="APP_PORT")
    log_level: str = Field(default="INFO", alias="LOG_LEVEL")

    execution_mode: ExecutionMode = Field(default=ExecutionMode.PAPER, alias="EXECUTION_MODE")
    live_trading_enabled: bool = Field(default=False, alias="LIVE_TRADING_ENABLED")
    allow_synthetic_fallback: bool = Field(default=False, alias="ALLOW_SYNTHETIC_FALLBACK")
    signal_auto_broadcast: bool = Field(default=True, alias="SIGNAL_AUTO_BROADCAST")
    live_reconcile_interval_seconds: int = Field(default=45, alias="LIVE_RECONCILE_INTERVAL_SECONDS")
    live_dead_man_timeout_ms: int = Field(default=90000, alias="LIVE_DEAD_MAN_TIMEOUT_MS")
    l2_recorder_retention_days: int = Field(default=14, alias="L2_RECORDER_RETENTION_DAYS")

    dashboard_api_token: str = Field(default="change-me-local-dev-token", alias="DASHBOARD_API_TOKEN")
    database_path: str = Field(default="data/binhphap.db", alias="DATABASE_PATH")

    radar_scan_interval_seconds: int = Field(default=15, alias="RADAR_SCAN_INTERVAL_SECONDS")
    radar_default_notional_usd: float = Field(default=500.0, alias="RADAR_DEFAULT_NOTIONAL_USD")

    mexc_api_key: str = Field(default="", alias="MEXC_API_KEY")
    mexc_api_secret: str = Field(default="", alias="MEXC_API_SECRET")
    bybit_api_key: str = Field(default="", alias="BYBIT_API_KEY")
    bybit_api_secret: str = Field(default="", alias="BYBIT_API_SECRET")
    binance_api_key: str = Field(default="", alias="BINANCE_API_KEY")
    binance_api_secret: str = Field(default="", alias="BINANCE_API_SECRET")
    okx_api_key: str = Field(default="", alias="OKX_API_KEY")
    okx_api_secret: str = Field(default="", alias="OKX_API_SECRET")
    okx_passphrase: str = Field(default="", alias="OKX_PASSPHRASE")

    telegram_enabled: bool = Field(default=False, alias="TELEGRAM_ENABLED")
    telegram_bot_token: str = Field(default="", alias="TELEGRAM_BOT_TOKEN")
    telegram_allowed_user_ids: str = Field(default="", alias="TELEGRAM_ALLOWED_USER_IDS")
    telegram_chat_id: str = Field(default="", alias="TELEGRAM_CHAT_ID")

    # Manual M1/M3/M5 Scalp Sniper -> Telegram channel (separate from Auto-Bot; fast scalp Cross 50x)
    sniper_alerts_enabled: bool = Field(default=False, alias="SNIPER_ALERTS_ENABLED")
    telegram_sniper_chat_id: str = Field(default="", alias="TELEGRAM_SNIPER_CHAT_ID")
    sniper_max_alerts_per_hour: int = Field(default=0, ge=0, alias="SNIPER_MAX_ALERTS_PER_HOUR")
    sniper_symbol_cooldown_seconds: int = Field(default=0, ge=0, alias="SNIPER_SYMBOL_COOLDOWN_SECONDS")
    sniper_default_taker_bps: float = Field(default=3.2, gt=0, lt=100, allow_inf_nan=False, alias="SNIPER_DEFAULT_TAKER_BPS")
    sniper_web_fees_bps: Dict[str, float] = Field(default_factory=dict, alias="SNIPER_WEB_FEES_BPS")
    sniper_risk_usd: float = Field(default=10, ge=10, le=20, alias="SNIPER_RISK_USD")
    sniper_mexc_manual_fee_bps: Optional[float] = Field(default=None, ge=0, allow_inf_nan=False, alias="SNIPER_MEXC_MANUAL_FEE_BPS")
    sniper_telegram_min_score: float = Field(default=70.0, ge=0, le=100, alias="SNIPER_TELEGRAM_MIN_SCORE")
    sniper_journal_retention_days: int = Field(default=5, ge=1, le=90, alias="SNIPER_JOURNAL_RETENTION_DAYS")
    sniper_dynamic_hot_coins_enabled: bool = Field(default=True, alias="SNIPER_DYNAMIC_HOT_COINS_ENABLED")
    sniper_hot_coins_max: int = Field(default=5, ge=0, le=10, alias="SNIPER_HOT_COINS_MAX")
    sniper_hot_coins_min_vol_usd: float = Field(default=50_000_000.0, ge=10_000_000.0, alias="SNIPER_HOT_COINS_MIN_VOL_USD")
    sniper_symbols: str = Field(
        default=(
            "BTC/USDT,ETH/USDT,SOL/USDT,ZEC/USDT,XRP/USDT,BNB/USDT,SUI/USDT,DOGE/USDT,"
            "AVAX/USDT,LINK/USDT,LTC/USDT,XAU/USDT,WLD/USDT,INIT/USDT,RIVER/USDT,SKYAI/USDT,"
            "SOXL/USDT,NVDA/USDT,MU/USDT,NEAR/USDT,TAO/USDT,AAVE/USDT,"
            "ARB/USDT,OP/USDT,APT/USDT,ENA/USDT,PEPE/USDT,WIF/USDT,HYPE/USDT,"
            "BTW/USDT,UNI/USDT,STRK/USDT,QNT/USDT,EVAA/USDT,ONDO/USDT"
        ),
        alias="SNIPER_SYMBOLS",
    )

    ai_enabled: bool = Field(default=False, alias="AI_ENABLED")
    ai_provider: str = Field(default="gemini", alias="AI_PROVIDER")
    ai_model: str = Field(default="gemini-2.5-flash", alias="AI_MODEL")
    ai_api_key: str = Field(default="", alias="AI_API_KEY")
    ai_api_keys: str = Field(default="", alias="AI_API_KEYS")
    ai_base_url: str = Field(default="", alias="AI_BASE_URL")
    ai_timeout_seconds: float = Field(default=8.0, alias="AI_TIMEOUT_SECONDS")
    ai_market_pulse_interval_seconds: int = Field(default=600, alias="AI_MARKET_PULSE_INTERVAL_SECONDS")

    @property
    def resolved_ai_api_keys(self) -> List[str]:
        return parse_api_key_list(self.ai_api_key, self.ai_api_keys)

    @property
    def allowed_telegram_ids(self) -> List[int]:
        ids: List[int] = []
        for raw in self.telegram_allowed_user_ids.split(","):
            cleaned = raw.strip()
            if cleaned.isdigit():
                ids.append(int(cleaned))
        return ids

    @property
    def resolved_sniper_chat_id(self) -> str:
        return self.telegram_sniper_chat_id.strip() or self.telegram_chat_id.strip()

    @property
    def sniper_symbol_list(self) -> List[str]:
        out: List[str] = []
        seen = set()
        for raw in re.split(r"[\n,;]+", self.sniper_symbols):
            s = raw.strip().upper().replace("-", "/")
            if not s:
                continue
            if "/" not in s:
                s = f"{s[:-4]}/USDT" if (s.endswith("USDT") and len(s) > 4) else f"{s}/USDT"
            if s not in seen:
                seen.add(s)
                out.append(s)
        return out


class AppConfig:
    """Unified configuration aggregate across environment and YAML files."""

    def __init__(
        self,
        env: EnvSettings,
        exchanges: ExchangesConfig,
        risk: RiskConfig,
        strategies: StrategiesConfig,
        root_dir: Path,
    ) -> None:
        self.env = env
        self.exchanges = exchanges
        self.risk = risk
        self.strategies = strategies
        self.root_dir = root_dir

    @property
    def resolved_db_path(self) -> Path:
        raw = Path(self.env.database_path)
        return raw if raw.is_absolute() else (self.root_dir / raw)

    @property
    def web_dir(self) -> Path:
        return self.root_dir / "web"

    @classmethod
    def load(
        cls,
        root_dir: Optional[Path] = None,
        env: Optional[EnvSettings] = None,
    ) -> "AppConfig":
        base_dir = root_dir or _default_root_dir()
        config_dir = base_dir / "config"
        # Resolve dotenv against the application root rather than the shell's current
        # working directory. This keeps local API credentials available when the
        # server is restarted by an updater, shortcut, or service from another folder.
        env_settings = env or EnvSettings(_env_file=base_dir / ".env")

        # Production fail-fast security guardrail: refuse weak/default API token in prod
        if env_settings.app_env.lower() == "prod":
            token = env_settings.dashboard_api_token.strip()
            if token == "change-me-local-dev-token" or len(token) < 24:
                raise ValueError(
                    "PRODUCTION SECURITY ERROR: DASHBOARD_API_TOKEN must be changed to a strong secret (>= 24 chars) when APP_ENV=prod."
                )

        with (config_dir / "exchanges.yaml").open("r", encoding="utf-8") as f:
            exchanges_cfg = ExchangesConfig.model_validate(yaml.safe_load(f))
        with (config_dir / "risk.yaml").open("r", encoding="utf-8") as f:
            risk_cfg = RiskConfig.model_validate(yaml.safe_load(f))
        with (config_dir / "strategies.yaml").open("r", encoding="utf-8") as f:
            strategies_cfg = StrategiesConfig.model_validate(yaml.safe_load(f))

        return cls(
            env=env_settings,
            exchanges=exchanges_cfg,
            risk=risk_cfg,
            strategies=strategies_cfg,
            root_dir=base_dir,
        )
