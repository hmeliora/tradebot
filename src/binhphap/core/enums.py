"""Strict enumerations for trading modes, strategies, defenses, and order lifecycle."""

from __future__ import annotations

from enum import Enum


class ExecutionMode(str, Enum):
    BACKTEST = "backtest"
    PAPER = "paper"
    SIGNAL = "signal"
    LIVE = "live"


class StrategyKind(str, Enum):
    ARBITRAGE_FUNDING = "arbitrage_funding"
    ARBITRAGE_SPREAD = "arbitrage_spread"
    DIRECTIONAL_TREND = "directional_trend"
    MAKER_SCALP = "maker_scalp"
    MEAN_REVERSION = "mean_reversion"


class ArbTier(str, Enum):
    TIER1_SAME_EXCHANGE_UTA = "tier1_same_exchange_uta"
    TIER2_HYBRID_MEXC_SPOT = "tier2_hybrid_mexc_spot"
    TIER3_CROSS_FUTURES = "tier3_cross_futures"


class MarketRegime(str, Enum):
    TRENDING = "trending"
    RANGING = "ranging"
    HIGH_VOLATILITY = "high_volatility"
    UNKNOWN = "unknown"


class OrderSide(str, Enum):
    BUY = "buy"
    SELL = "sell"


class PositionSide(str, Enum):
    LONG = "long"
    SHORT = "short"
    DELTA_NEUTRAL = "delta_neutral"


class MarketType(str, Enum):
    SPOT = "spot"
    FUTURES = "futures"


class OrderType(str, Enum):
    MARKET = "market"
    LIMIT = "limit"
    LIMIT_MAKER = "limit_maker"


class OrderStatus(str, Enum):
    PENDING = "pending"
    SUBMITTED = "submitted"
    PARTIAL = "partial"
    FILLED = "filled"
    CANCELED = "canceled"
    REJECTED = "rejected"
    EMERGENCY_CLOSED = "emergency_closed"


class PositionStatus(str, Enum):
    OPEN = "open"
    CLOSING = "closing"
    CLOSED = "closed"
    EMERGENCY_CLOSED = "emergency_closed"


class DefenseSeverity(str, Enum):
    PASS = "pass"
    WARNING = "warning"
    BLOCKED = "blocked"
    RED_ALERT = "red_alert"


class LegExecutionState(str, Enum):
    INIT = "init"
    PRIMARY_SUBMITTED = "primary_submitted"
    PRIMARY_FILLED = "primary_filled"
    HEDGE_SUBMITTED = "hedge_submitted"
    BOTH_FILLED = "both_filled"
    ROLLED_BACK = "rolled_back"
    EMERGENCY_CLOSED = "emergency_closed"
    FAILED = "failed"
