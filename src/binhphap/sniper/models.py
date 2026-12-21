"""Pydantic models for Manual M1/M3/M5 Scalp Sniper V2 (100% isolated from Auto-Bot execution).

Backward-compatible with Contract #015 while adding A+ Only Confluence Grading,
News/Macro Shield metadata, AI Devil's Advocate verdict, and Real Hit-Rate Scorecard.
Python 3.9+ compatible.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Dict, List, Optional
from uuid import uuid4

from pydantic import BaseModel, Field, computed_field


# Fixed 50× Sniper profile, expressed as price moves derived from target ROE.
SNIPER_FIXED_LEVERAGE = 50
SNIPER_TP_ROE_PCT = 100.0
SNIPER_SL_ROE_PCT = 300.0
SNIPER_TP_PRICE_MOVE = SNIPER_TP_ROE_PCT / (SNIPER_FIXED_LEVERAGE * 100.0)
SNIPER_SL_PRICE_MOVE = SNIPER_SL_ROE_PCT / (SNIPER_FIXED_LEVERAGE * 100.0)

# Versioned entry/exit and candle-grading semantics. Older rows remain separate.
SNIPER_STRATEGY_VERSION = "sniper-roe100-sl300-cross50-score70-v8.0"


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def new_sniper_id() -> str:
    return f"snp_{uuid4().hex[:12]}"


class _SniperCosts(BaseModel):
    cost_bps: Optional[float] = Field(default=None, ge=0, allow_inf_nan=False)

    @computed_field
    @property
    def cost_source(self) -> str:
        return "FEE_ASSUMED_FALLBACK" if self.cost_bps is None else "COST_BPS_ESTIMATE"


class SniperSignal(_SniperCosts):
    """Actionable manual scalp alert formatted for 3-second execution on MEXC Web/App (fees configured in Sniper runtime).

    Matches Contract #015 strictly; never triggers Paper/Live auto-execution.
    """

    signal_id: str = Field(default_factory=new_sniper_id)
    strategy_version: str = "legacy"
    exchange: str = ""
    symbol: str
    timeframe: str  # '1m' | '3m' | '5m'
    # 'SFP_LIQUIDITY_SWEEP' | 'VWAP_EMA9_PULLBACK' | 'MICRO_FLUSH_RECLAIM'
    # 'FUNDING_COUNTDOWN_REBOUND' | 'VOLATILITY_SQUEEZE_BREAKOUT' | 'SESSION_ORB_BREAKOUT'
    # 'BTC_LEADER_ALT_LAGGARD' | 'CVD_ABSORPTION_REVERSAL' | 'VWAP_STRUCTURE_BREAKOUT'
    # 'BREAK_AND_RETEST_FLIP' | 'FVG_VWAP_MITIGATION' | 'VALUE_AREA_FAILED_AUCTION'
    # 'OI_TRAPPED_SQUEEZE_CASCADE'
    setup_name: str
    side: str  # 'LONG' | 'SHORT'
    margin_mode: str = "ISOLATED"  # 'CROSS' for current fast-scalp alerts

    entry_low: float
    entry_high: float
    max_chase_price: float
    stop_loss: float
    invalidation_price: Optional[float] = None
    tp1: float
    tp2: float

    candle_check: Optional[dict] = None
    market_timing: Optional[Dict[str, float]] = None
    ttl_seconds: int = Field(default=120, ge=30, le=600)
    time_exit_minutes: int = Field(default=12, ge=3, le=60)
    suggested_leverage: float = Field(default=10.0, ge=1.0, le=50.0)
    risk_pct: float = Field(default=0.35, gt=0.0, le=1.0)
    account_equity_usd: float = Field(default=0.0, ge=0.0, allow_inf_nan=False)
    confidence_score: float = Field(default=0.65, ge=0.0, le=1.0)
    created_at: datetime = Field(default_factory=utc_now)

    # Helpful display & sizing metadata (all defaulted for full forward compatibility)
    sl_distance_pct: float = 0.0
    tp1_distance_pct: float = 0.0
    tp2_distance_pct: float = 0.0
    rr_tp1: float = 0.0
    rr_tp2: float = 0.0
    suggested_notional_usd: float = 0.0
    suggested_margin_usd: float = 0.0
    mexc_ref_price: Optional[float] = None
    btc_15m_zscore: float = 0.0
    btc_shock_state: str = "calm"
    obi: float = 0.0
    session_label: str = "STANDARD"
    reasons: List[str] = Field(default_factory=list)

    # V2 Autonomous A+ Only & Intelligence metadata (all safely defaulted)
    grade: str = "B"  # 'A+' | 'A' | 'B' | 'REJECTED'
    confluence_score: float = Field(default=0.0, ge=0.0, le=100.0)
    passed_gates: List[str] = Field(default_factory=list)
    failed_gates: List[str] = Field(default_factory=list)
    news_status_vi: str = "Chưa bật lá chắn tin"
    ai_verdict: Optional[str] = None  # 'APPROVE' | 'CAUTION' | 'REJECT' | None
    ai_note_vi: Optional[str] = None
    spot_perp_basis_bps: Optional[float] = None
    funding_rate_8h: Optional[float] = None
    liquidation_burst_usd: float = 0.0
    # Legacy signals default to partial exits; the current scalp builder explicitly closes 100%.
    tp1_close_pct: int = Field(default=70, ge=30, le=100)
    tp2_reference_only: bool = False
    expected_tp1_roe_pct: float = 0.0
    expected_tp2_roe_pct: float = 0.0
    expected_sl_roe_pct: float = 0.0
    cvd_60s_usd: float = 0.0
    cvd_trade_count: int = 0
    cvd_buy_ratio_60s: float = 0.5
    fast_scalp_profile: bool = True
    # V2.7 Orthogonal Futures Filters (Open Interest Delta + Previous Day High/Low Liquidity)
    oi_delta_5m_pct: Optional[float] = None
    pdh_price: Optional[float] = None
    pdl_price: Optional[float] = None
    # V4.0 Quant Predator: Multi-School S-Tier Fusion & Adaptive Regime Context
    confluent_setups: List[str] = Field(default_factory=list)
    confluent_schools_count: int = Field(default=1, ge=1)
    regime_label: str = "NEUTRAL"
    # Rolling persisted orderflow context (15m signal + 60m background) used during grading.
    orderflow_history: Dict[str, float] = Field(default_factory=dict)


class SniperTrackedOutcome(_SniperCosts):
    """Real candle outcome of a previously emitted or shadow-tracked Sniper signal."""

    signal_id: str
    strategy_version: str = "legacy"
    exchange: str = ""
    symbol: str
    setup_name: str
    timeframe: str
    side: str
    grade: str = "B"
    confluence_score: float = 0.0
    entry_mid: float
    stop_loss: float
    tp1: float
    tp2: float
    tp1_close_pct: int = 70
    suggested_leverage: float = 10.0
    sl_distance_pct: float = 0.0
    confluent_setups: List[str] = Field(default_factory=list)
    time_exit_minutes: int = 12
    ttl_seconds: int = Field(default=120, ge=30, le=600)
    created_at: datetime
    status: str = "PENDING"  # 'PENDING' | 'HIT_TP2' | 'HIT_TP1' | 'HIT_SL' | 'TIME_EXIT' | 'UNFILLED'
    realized_r: Optional[float] = None
    resolved_at: Optional[datetime] = None


class SniperSetupStats(BaseModel):
    """Per-setup empirical hit-rate and health status for autonomous self-filtering."""

    setup_name: str
    evaluated_count: int = 0
    wins: int = 0
    losses: int = 0
    tp1_hits: int = 0
    tp2_hits: int = 0
    win_rate_pct: float = 0.0
    avg_r: float = 0.0
    healthy: bool = True
    hot_setup: bool = False
    health_reason: str = "Đang thu thập dữ liệu (chưa đủ mẫu tối thiểu)"


class SniperScorecard(BaseModel):
    """Overall autonomous real hit-rate scorecard across all Sniper setups."""

    total_tracked: int = 0
    pending_count: int = 0
    evaluated_count: int = 0
    overall_win_rate_pct: float = 0.0
    a_plus_win_rate_pct: float = 0.0
    overall_avg_r: float = 0.0
    suspended_setups: List[str] = Field(default_factory=list)
    by_setup: Dict[str, SniperSetupStats] = Field(default_factory=dict)


class APlusWaveResult(BaseModel):
    """Result of the strict A+ Only autonomous filter wave."""

    approved_signals: List[SniperSignal] = Field(default_factory=list)
    rejected_signals: List[SniperSignal] = Field(default_factory=list)
    total_scanned_candidates: int = 0
    abstention_summary_vi: str = ""
