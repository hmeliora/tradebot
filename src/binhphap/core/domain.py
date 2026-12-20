"""Strongly-typed domain models for market data, defenses, tickets, positions, and backtests."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Dict, List, Optional
from uuid import uuid4

from pydantic import BaseModel, Field

from binhphap.core.enums import (
    ArbTier,
    DefenseSeverity,
    ExecutionMode,
    LegExecutionState,
    MarketRegime,
    MarketType,
    OrderSide,
    OrderStatus,
    OrderType,
    PositionSide,
    PositionStatus,
    StrategyKind,
)


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def new_id(prefix: str) -> str:
    return f"{prefix}_{uuid4().hex[:12]}"


class OrderBookLevel(BaseModel):
    price: float = Field(gt=0.0)
    amount: float = Field(ge=0.0)


class OrderBookSnapshot(BaseModel):
    timestamp_verified: bool = True
    exchange: str
    symbol: str
    market_type: MarketType
    bids: List[OrderBookLevel] = Field(default_factory=list)
    asks: List[OrderBookLevel] = Field(default_factory=list)
    timestamp: datetime = Field(default_factory=utc_now)

    @property
    def best_bid(self) -> float:
        return self.bids[0].price if self.bids else 0.0

    @property
    def best_ask(self) -> float:
        return self.asks[0].price if self.asks else 0.0

    @property
    def mid_price(self) -> float:
        if self.best_bid > 0.0 and self.best_ask > 0.0:
            return (self.best_bid + self.best_ask) / 2.0
        return self.best_bid or self.best_ask


class FundingSnapshot(BaseModel):
    exchange: str
    symbol: str
    funding_rate: float  # Raw rate per interval, e.g. 0.0001 = 0.01%
    interval_hours: int = Field(default=8, ge=1, le=24)
    next_funding_time: Optional[datetime] = None
    historical_rates: List[float] = Field(default_factory=list)
    timestamp: datetime = Field(default_factory=utc_now)


class MarketTicker(BaseModel):
    exchange: str
    symbol: str
    market_type: MarketType
    last_price: float = Field(ge=0.0)
    bid: float = Field(ge=0.0)
    ask: float = Field(ge=0.0)
    volume_24h_usd: float = Field(ge=0.0)
    mark_price: Optional[float] = Field(default=None, gt=0.0)
    mark_timestamp: Optional[datetime] = None
    timestamp: datetime = Field(default_factory=utc_now)


class MarketVenueSnapshot(BaseModel):
    exchange: str
    symbol: str
    market_type: MarketType
    ticker: MarketTicker
    orderbook: OrderBookSnapshot
    funding: Optional[FundingSnapshot] = None
    is_synthetic: bool = False


class Candle(BaseModel):
    timestamp: datetime
    open: float = Field(gt=0.0)
    high: float = Field(gt=0.0)
    low: float = Field(gt=0.0)
    close: float = Field(gt=0.0)
    volume: float = Field(ge=0.0)


class DefenseCheckResult(BaseModel):
    layer: str
    passed: bool
    severity: DefenseSeverity
    message: str
    metrics: Dict[str, float] = Field(default_factory=dict)


class VWAPExecutionEstimate(BaseModel):
    side: OrderSide
    requested_notional_usd: float
    filled_notional_usd: float
    filled_base_qty: float
    vwap_price: float
    best_price: float
    slippage_bps: float
    levels_consumed: int
    sufficient_depth: bool


class NormalizedFundingMetrics(BaseModel):
    raw_rate: float
    interval_hours: int
    periods_per_day: float
    daily_yield_pct: float
    apr_pct: float
    countdown_minutes: float
    stability_score: float
    spike_zscore: float = 0.0
    is_two_sigma_spike: bool = False


class PaybackAnalysis(BaseModel):
    round_trip_fee_pct: float
    round_trip_slippage_pct: float
    total_friction_pct: float
    funding_yield_per_cycle_pct: float
    payback_cycles: float
    net_daily_yield_pct: float
    net_apr_pct: float
    is_viable: bool


class ArbitrageLegSpec(BaseModel):
    exchange: str
    symbol: str
    market_type: MarketType
    side: OrderSide
    order_type: OrderType
    vwap_price: float
    quantity: float
    notional_usd: float
    fee_rate: float
    slippage_bps: float
    leverage: float = 1.0


class ArbitrageOpportunity(BaseModel):
    opportunity_id: str = Field(default_factory=lambda: new_id("arb"))
    symbol: str
    tier: ArbTier
    strategy_kind: StrategyKind
    long_leg: ArbitrageLegSpec
    short_leg: ArbitrageLegSpec
    spread_pct: float
    net_spread_pct: float
    funding_diff_daily_pct: float
    funding_apr_pct: float
    net_apr_pct: float
    payback_cycles: float
    min_24h_volume_usd: float
    stability_score: float
    semi_auto_recommended: bool = False
    semi_auto_reason: str = ""
    defense_checks: List[DefenseCheckResult] = Field(default_factory=list)
    overall_severity: DefenseSeverity = DefenseSeverity.PASS
    auto_executable: bool = True
    is_synthetic: bool = False
    detected_at: datetime = Field(default_factory=utc_now)


class DirectionalSignal(BaseModel):
    setup_name: Optional[str] = None
    signal_id: str = Field(default_factory=lambda: new_id("sig"))
    exchange: str
    symbol: str
    strategy_kind: StrategyKind
    timeframe: str
    htf_timeframe: str
    regime: MarketRegime
    side: PositionSide
    order_type: OrderType
    entry_price: float
    stop_loss: float
    take_profit: float
    atr: float
    adx: float
    confidence_score: float
    reason: str
    created_at: datetime = Field(default_factory=utc_now)


class TradeTicket(BaseModel):
    ticket_id: str = Field(default_factory=lambda: new_id("tkt"))
    strategy_kind: StrategyKind
    mode: ExecutionMode
    symbol: str
    title: str
    side: PositionSide
    primary_exchange: str
    secondary_exchange: Optional[str] = None
    entry_price: float
    secondary_entry_price: Optional[float] = None
    notional_usd: float
    quantity: float
    leverage: float = 1.0
    stop_loss: Optional[float] = None
    take_profit: Optional[float] = None
    estimated_fee_pct: float = 0.0
    expected_edge_pct: float = 0.0
    payback_cycles: Optional[float] = None
    semi_auto_manual_hint: str = ""
    defense_severity: DefenseSeverity = DefenseSeverity.PASS
    defense_summary: List[str] = Field(default_factory=list)
    ai_briefing: Optional[str] = None
    ai_provider: Optional[str] = None
    created_at: datetime = Field(default_factory=utc_now)


class PaperLeg(BaseModel):
    client_order_id: str = Field(default_factory=lambda: new_id("ord"))
    exchange: str
    symbol: str
    market_type: MarketType
    side: OrderSide
    order_type: OrderType
    entry_price: float
    current_price: float
    quantity: float
    notional_usd: float
    leverage: float = 1.0
    fee_paid_usd: float = 0.0
    liquidation_price: Optional[float] = None
    status: OrderStatus = OrderStatus.FILLED


class PaperPosition(BaseModel):
    position_id: str = Field(default_factory=lambda: new_id("pos"))
    ticket_id: str
    strategy_kind: StrategyKind
    symbol: str
    side: PositionSide
    status: PositionStatus = PositionStatus.OPEN
    leg_state: LegExecutionState = LegExecutionState.BOTH_FILLED
    legs: List[PaperLeg] = Field(default_factory=list)
    stop_loss: Optional[float] = None
    take_profit: Optional[float] = None
    notional_usd: float = 0.0
    realized_pnl_usd: float = 0.0
    unrealized_pnl_usd: float = 0.0
    funding_accrued_usd: float = 0.0
    total_fees_usd: float = 0.0
    liquidation_distance_pct: Optional[float] = None
    mae_pct: float = 0.0
    mfe_pct: float = 0.0
    min_liquidation_distance_pct: Optional[float] = None
    consecutive_neg_funding_periods: int = 0
    close_reason: str = ""
    opened_at: datetime = Field(default_factory=utc_now)
    closed_at: Optional[datetime] = None


class PendingLimitOrder(BaseModel):
    """Local sandbox pending Limit order matched automatically against live market ticks."""

    order_id: str = Field(default_factory=lambda: new_id("lim"))
    exchange: str = "bybit"
    symbol: str
    side: PositionSide
    limit_price: float = Field(gt=0.0)
    margin_usd: float = Field(gt=0.0)
    leverage: float = Field(default=5.0, ge=1.0, le=50.0)
    notional_usd: float = Field(gt=0.0)
    quantity: float = Field(gt=0.0)
    take_profit: Optional[float] = None
    stop_loss: Optional[float] = None
    note: str = ""
    status: str = "open"  # open | filled | canceled
    created_at: datetime = Field(default_factory=utc_now)


class BTCMacroContext(BaseModel):
    """Real-time BTC market-leader shock, DVOL, and Coinbase Premium context (V3.2/V3.3)."""

    btc_price: float = 0.0
    btc_15m_return_pct: float = 0.0
    btc_atr_15m_pct: float = 0.35
    btc_15m_zscore: float = 0.0
    btc_1h_return_pct: float = 0.0
    btc_1h_trend_bias: str = "neutral"  # bullish | bearish | neutral
    shock_state: str = "calm"  # calm | dump_shock | pump_shock
    deribit_dvol: Optional[float] = None
    coinbase_premium_bps: Optional[float] = None


class PortfolioHeatSnapshot(BaseModel):
    """Cross-position directional heat and same-side correlation counters (V3.2)."""

    open_positions_count: int = 0
    long_exposure_usd: float = 0.0
    short_exposure_usd: float = 0.0
    arb_exposure_usd: float = 0.0
    net_directional_usd: float = 0.0
    net_heat_ratio: float = 0.0
    same_side_long_count: int = 0
    same_side_short_count: int = 0
    same_side_arb_count: int = 0


class DynamicUniverseSnapshot(BaseModel):
    """2-Stage Dynamic Universe Scanner status and selected active symbol baskets (V3.2)."""

    enabled: bool = True
    total_symbols_scanned: int = 0
    arbitrage_symbols: List[str] = Field(default_factory=list)
    directional_symbols: List[str] = Field(default_factory=list)
    pinned_symbols: List[str] = Field(default_factory=list)
    filtered_trash_count: int = 0
    last_refreshed_at: Optional[datetime] = None
    is_fallback_static: bool = False


class RiskState(BaseModel):
    equity_usd: float
    starting_day_equity_usd: float
    daily_pnl_usd: float = 0.0
    daily_loss_pct: float = 0.0
    open_positions_count: int = 0
    total_exposure_usd: float = 0.0
    daily_limit_breached: bool = False
    kill_switch_active: bool = False
    paused: bool = False
    consecutive_losses: int = 0
    symbol_cooldowns: Dict[str, str] = Field(default_factory=dict)
    # V3.3 4-Tier High-Water-Mark Drawdown & Core/Satellite Yield Budget
    high_water_mark_usd: float = 0.0
    drawdown_from_hwm_pct: float = 0.0
    drawdown_tier: str = "green"  # green | yellow | orange | red
    hwm_red_locked: bool = False
    core_realized_yield_usd: float = 0.0
    core_exposure_usd: float = 0.0
    satellite_exposure_usd: float = 0.0
    last_reason: str = ""
    updated_at: datetime = Field(default_factory=utc_now)


class AgentVote(BaseModel):
    agent_code: str
    agent_name: str
    role: str
    vote: str  # YES | CAUTION | VETO
    score: float  # 0.0..1.0
    reason: str


class CouncilDecision(BaseModel):
    symbol: str
    opportunity_id: Optional[str] = None
    verdict: str  # APPROVED | CAUTION | VETOED
    yes_votes: int
    veto_votes: int
    confidence_pct: float
    orderbook_imbalance: float = 0.0
    votes: List[AgentVote] = Field(default_factory=list)
    evaluated_at: datetime = Field(default_factory=utc_now)


class AuditLogEntry(BaseModel):
    entry_id: str = Field(default_factory=lambda: new_id("aud"))
    timestamp: datetime = Field(default_factory=utc_now)
    level: str
    component: str
    event_type: str
    message: str
    metadata: Dict[str, str] = Field(default_factory=dict)


class BacktestTrade(BaseModel):
    trade_id: int
    strategy_kind: StrategyKind
    timeframe: str
    side: PositionSide
    entry_time: datetime
    exit_time: datetime
    entry_price: float
    exit_price: float
    stop_loss: float = 0.0
    take_profit: float = 0.0
    order_type: str = "market"
    entry_reason: str = ""
    quantity: float
    notional_usd: float
    gross_pnl_usd: float
    fee_usd: float
    slippage_usd: float
    net_pnl_usd: float
    return_pct: float
    exit_reason: str


class EquityPoint(BaseModel):
    timestamp: int  # Unix seconds for TradingView Lightweight Charts
    equity: float


class BacktestMetrics(BaseModel):
    strategy_kind: StrategyKind
    timeframe: str
    total_trades: int
    winning_trades: int
    losing_trades: int
    win_rate_pct: float
    net_pnl_usd: float
    net_return_pct: float
    gross_profit_usd: float
    gross_loss_usd: float
    profit_factor: float
    max_drawdown_pct: float
    sharpe_ratio: float
    total_fees_usd: float
    total_slippage_usd: float
    avg_trade_pnl_usd: float
    fee_drag_pct: float


class BacktestResult(BaseModel):
    run_id: str = Field(default_factory=lambda: new_id("bt"))
    exchange: str
    symbol: str
    strategy_kind: StrategyKind
    timeframe: str
    initial_capital_usd: float
    is_synthetic_data: bool = False
    metrics: BacktestMetrics
    equity_curve: List[EquityPoint] = Field(default_factory=list)
    candles: List[Dict[str, float]] = Field(default_factory=list)
    trades: List[BacktestTrade] = Field(default_factory=list)
    created_at: datetime = Field(default_factory=utc_now)


class BacktestComparisonReport(BaseModel):
    symbol: str
    exchange: str
    is_synthetic_data: bool = False
    results: List[BacktestResult]
    verdict: str
    ai_review: Optional[str] = None
    created_at: datetime = Field(default_factory=utc_now)
