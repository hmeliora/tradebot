"""Strict Pydantic DTO schemas for FastAPI endpoints."""

from __future__ import annotations

from typing import Annotated, Dict, List, Optional

from pydantic import BaseModel, Field

from binhphap.core.enums import ExecutionMode


class OpenArbitrageRequest(BaseModel):
    opportunity_id: str = Field(min_length=3, max_length=64)
    notional_usd: Optional[float] = Field(default=None, gt=0.0, le=100000.0)
    broadcast_telegram: bool = True


class DispatchSignalRequest(BaseModel):
    opportunity_id: str = Field(min_length=3, max_length=64)
    notional_usd: Optional[float] = Field(default=None, gt=0.0, le=100000.0)


class BacktestCompareRequest(BaseModel):
    exchange: str = Field(default="mexc", min_length=2, max_length=24)
    symbol: str = Field(default="BTC/USDT", min_length=4, max_length=24)
    initial_capital_usd: float = Field(default=10000.0, gt=100.0, le=10000000.0)
    prefer_live_data: bool = True
    include_ai_review: bool = False


class SetModeRequest(BaseModel):
    mode: ExecutionMode


class SetLearningModeRequest(BaseModel):
    mode: str = Field(pattern="^(observe|active)$")


class ToggleSniperRequest(BaseModel):
    enabled: bool


class SettingsUpdateRequest(BaseModel):
    # Block 1: Telegram & Sniper V2
    telegram_enabled: Optional[bool] = None
    telegram_bot_token: Optional[str] = Field(default=None, max_length=256)
    telegram_chat_id: Optional[str] = Field(default=None, max_length=64)
    telegram_sniper_chat_id: Optional[str] = Field(default=None, max_length=64)
    telegram_allowed_user_ids: Optional[str] = Field(default=None, max_length=256)
    sniper_alerts_enabled: Optional[bool] = None
    sniper_default_taker_bps: Optional[float] = Field(default=None, gt=0, lt=100, allow_inf_nan=False, strict=True)
    sniper_web_fees_bps: Optional[Dict[
        Annotated[str, Field(pattern=r"^[A-Z0-9]{1,25}/USDT$")],
        Annotated[float, Field(ge=0, lt=100, allow_inf_nan=False, strict=True)]
    ]] = Field(default=None, max_length=500)
    sniper_risk_usd: Optional[float] = Field(default=None, ge=10, le=20)
    sniper_telegram_min_score: Optional[float] = Field(default=None, ge=0, le=100)
    sniper_symbols: Optional[str] = Field(default=None, max_length=512)
    sniper_max_alerts_per_hour: Optional[int] = Field(default=None, ge=0, le=500)
    sniper_symbol_cooldown_seconds: Optional[int] = Field(default=None, ge=0, le=3600)

    # Block 2: Exchange API Keys (optional; Withdraw MUST be OFF)
    mexc_api_key: Optional[str] = Field(default=None, max_length=256)
    mexc_api_secret: Optional[str] = Field(default=None, max_length=256)
    bybit_api_key: Optional[str] = Field(default=None, max_length=256)
    bybit_api_secret: Optional[str] = Field(default=None, max_length=256)
    binance_api_key: Optional[str] = Field(default=None, max_length=256)
    binance_api_secret: Optional[str] = Field(default=None, max_length=256)
    okx_api_key: Optional[str] = Field(default=None, max_length=256)
    okx_api_secret: Optional[str] = Field(default=None, max_length=256)
    okx_passphrase: Optional[str] = Field(default=None, max_length=256)

    # Block 3: AI Advisor & Multi-Key Rotation Pool
    ai_enabled: Optional[bool] = None
    ai_provider: Optional[str] = Field(default=None, pattern="^(auto|groq|gemini|openai|ollama)$")
    ai_model: Optional[str] = Field(default=None, max_length=128)
    ai_base_url: Optional[str] = Field(default=None, max_length=256)
    ai_api_keys: Optional[str] = Field(default=None, max_length=4096)

    # Explicit field clear list (e.g. ["mexc_api_key", "ai_api_keys"])
    clear_fields: List[str] = Field(default_factory=list)


class ManualPaperOrderRequest(BaseModel):
    exchange: str = Field(default="bybit", min_length=2, max_length=24)
    symbol: str = Field(min_length=4, max_length=24)
    side: str = Field(pattern="^(LONG|SHORT|long|short)$")
    order_type: str = Field(default="MARKET", pattern="^(MARKET|LIMIT|market|limit)$")
    margin_usd: float = Field(gt=0.0, le=1000000.0)
    leverage: float = Field(default=5.0, ge=1.0, le=50.0)
    price: Optional[float] = Field(default=None, gt=0.0)
    take_profit: Optional[float] = Field(default=None, gt=0.0)
    stop_loss: Optional[float] = Field(default=None, gt=0.0)
    note: str = Field(default="", max_length=300)


class UpdateTPSLRequest(BaseModel):
    take_profit: Optional[float] = Field(default=None, gt=0.0)
    stop_loss: Optional[float] = Field(default=None, gt=0.0)


class PartialCloseRequest(BaseModel):
    percent: float = Field(default=1.0, gt=0.0, le=1.0)
    mark_price: Optional[float] = Field(default=None, gt=0.0)
    reason: str = Field(default="Manual partial close from Dashboard", max_length=200)


class RefillWalletRequest(BaseModel):
    target_equity_usd: float = Field(default=10000.0, ge=100.0, le=1000000.0)


class AutoReplayRequest(BaseModel):
    exchange: str = Field(default="mexc", min_length=2, max_length=24)
    symbol: str = Field(default="BTC/USDT", min_length=4, max_length=24)
    strategy_kind: str = Field(default="directional_trend", min_length=3, max_length=40)
    days: int = Field(default=30, ge=1, le=365)
    zero_fee_web: bool = False
    initial_capital_usd: float = Field(default=10000.0, gt=100.0, le=10000000.0)


class PauseRequest(BaseModel):
    paused: bool
    reason: str = Field(default="", max_length=200)


class KillSwitchRequest(BaseModel):
    reason: str = Field(default="Manual Kill Switch from Web Dashboard", max_length=200)


class DispatchDirectionalRequest(BaseModel):
    exchange: str = Field(default="bybit", min_length=2, max_length=24)
    symbol: str = Field(default="BTC/USDT", min_length=4, max_length=24)
    strategy_kind: str = Field(min_length=3, max_length=40)
    execute_paper: bool = False
    broadcast_telegram: bool = True
    prefer_live_data: bool = True


class HealthResponse(BaseModel):
    status: str
    version: str
    app_env: str
    execution_mode: str
    live_trading_enabled: bool
    active_exchanges: List[str]
    telegram_configured: bool
    ai_available: bool
    ai_provider: str
    radar_using_synthetic: bool
    live_feed_offline: bool = False
    allow_synthetic_fallback: bool = False
    last_radar_scan: Optional[str]
    fee_matrix: Dict[str, Dict[str, float]]
    fee_sync_status: Dict[str, Dict[str, Optional[str]]] = Field(default_factory=dict)
