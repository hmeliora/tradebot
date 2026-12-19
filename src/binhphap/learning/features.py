"""Clean feature extraction (Arbitrage vs Directional separated) and strategy-aware utility math."""

from __future__ import annotations

import math
from datetime import datetime, timezone
from typing import Dict, List, Optional, Tuple

from binhphap.core.domain import (
    ArbitrageOpportunity,
    CouncilDecision,
    DirectionalSignal,
    MarketVenueSnapshot,
    OrderBookSnapshot,
)
from binhphap.core.enums import MarketRegime, OrderType, StrategyKind
from binhphap.exchanges.orderflow import compute_orderbook_imbalance

_REGIME_CODE_MAP: Dict[MarketRegime, float] = {
    MarketRegime.RANGING: 0.0,
    MarketRegime.TRENDING: 1.0,
    MarketRegime.HIGH_VOLATILITY: 2.0,
    MarketRegime.UNKNOWN: -1.0,
}

_DEX_EXCHANGES = {"hyperliquid", "dydx", "gmx", "vertex"}


def is_arbitrage_strategy(strategy_kind: StrategyKind) -> bool:
    """Return True for delta-neutral funding/spread arbitrage strategies."""
    return strategy_kind in (
        StrategyKind.ARBITRAGE_FUNDING,
        StrategyKind.ARBITRAGE_SPREAD,
    )


def _common_context_features(
    timestamp: Optional[datetime],
    regime: MarketRegime,
    fee_to_edge_ratio: float,
) -> Dict[str, Optional[float]]:
    ts = timestamp or datetime.now(timezone.utc)
    if ts.tzinfo is None:
        ts = ts.replace(tzinfo=timezone.utc)
    hour_frac = float(ts.hour) + float(ts.minute) / 60.0
    angle = (2.0 * math.pi * hour_frac) / 24.0
    return {
        "hour_utc_sin": round(math.sin(angle), 5),
        "hour_utc_cos": round(math.cos(angle), 5),
        "day_of_week": float(ts.weekday()),
        "regime_code": _REGIME_CODE_MAP.get(regime, -1.0),
        "fee_to_edge_ratio": round(max(0.0, min(10.0, fee_to_edge_ratio)), 5),
    }


def _compute_funding_slope_pct(historical_rates: Optional[List[float]]) -> Optional[float]:
    """Compute recent funding slope in pct-per-period from historical_rates (oldest -> newest)."""
    if not historical_rates or len(historical_rates) < 2:
        return None
    if len(historical_rates) >= 3:
        slope = (float(historical_rates[-1]) - float(historical_rates[-3])) / 2.0
    else:
        slope = float(historical_rates[-1]) - float(historical_rates[-2])
    return round(slope * 100.0, 6)


def _resolve_btc_fields(
    btc_context: Optional[Dict[str, Optional[float]]],
    btc_15m_return_pct: Optional[float],
    btc_15m_zscore: Optional[float],
    btc_1h_trend_bias: Optional[float],
    alt_relative_strength_vs_btc: Optional[float],
) -> Dict[str, Optional[float]]:
    ctx = btc_context or {}

    def _pick(explicit: Optional[float], key: str) -> Optional[float]:
        val = explicit if explicit is not None else ctx.get(key)
        return round(float(val), 5) if val is not None else None

    return {
        "btc_15m_return_pct": _pick(btc_15m_return_pct, "btc_15m_return_pct"),
        "btc_15m_zscore": _pick(btc_15m_zscore, "btc_15m_zscore"),
        "btc_1h_trend_bias": _pick(btc_1h_trend_bias, "btc_1h_trend_bias"),
        "alt_relative_strength_vs_btc": _pick(alt_relative_strength_vs_btc, "alt_relative_strength_vs_btc"),
        "deribit_dvol": _pick(None, "deribit_dvol"),
        "coinbase_premium_bps": _pick(None, "coinbase_premium_bps"),
    }


def extract_arbitrage_features(
    opp: ArbitrageOpportunity,
    venues: Optional[List[MarketVenueSnapshot]] = None,
    council: Optional[CouncilDecision] = None,
    regime: MarketRegime = MarketRegime.UNKNOWN,
    btc_context: Optional[Dict[str, Optional[float]]] = None,
    btc_15m_return_pct: Optional[float] = None,
    btc_15m_zscore: Optional[float] = None,
    btc_1h_trend_bias: Optional[float] = None,
    alt_relative_strength_vs_btc: Optional[float] = None,
    funding_slope: Optional[float] = None,
    open_interest_delta_1h: Optional[float] = None,
    inventory_skew_ratio: Optional[float] = None,
    funding_predicted_next_rate: Optional[float] = None,
) -> Dict[str, Optional[float]]:
    """Extract normalized numeric features for Arbitrage opportunities (no directional cross-NaN)."""
    roundtrip_fee_pct = 2.0 * (opp.long_leg.fee_rate + opp.short_leg.fee_rate) * 100.0
    gross_edge_pct = max(abs(opp.spread_pct), abs(opp.funding_diff_daily_pct), 1e-4)
    fee_to_edge = roundtrip_fee_pct / gross_edge_pct

    # Resolve OBI, funding intervals, and recent funding slope from live venue snapshots if supplied
    obi = council.orderbook_imbalance if council is not None else 0.0
    long_interval: Optional[int] = None
    short_interval: Optional[int] = None
    short_slope: Optional[float] = None
    long_slope: Optional[float] = None
    if venues:
        for v in venues:
            if v.exchange == opp.short_leg.exchange and v.market_type == opp.short_leg.market_type:
                obi = compute_orderbook_imbalance(v.orderbook)
                if v.funding is not None:
                    short_interval = v.funding.interval_hours
                    short_slope = _compute_funding_slope_pct(v.funding.historical_rates)
            if v.exchange == opp.long_leg.exchange and v.market_type == opp.long_leg.market_type:
                if v.funding is not None:
                    long_interval = v.funding.interval_hours
                    long_slope = _compute_funding_slope_pct(v.funding.historical_rates)

    if funding_slope is not None:
        resolved_funding_slope: Optional[float] = round(float(funding_slope), 6)
    elif short_slope is not None and long_slope is not None:
        resolved_funding_slope = round(short_slope - long_slope, 6)
    else:
        resolved_funding_slope = short_slope

    is_dex_leg = (
        1.0
        if (
            opp.long_leg.exchange.lower() in _DEX_EXCHANGES
            or opp.short_leg.exchange.lower() in _DEX_EXCHANGES
        )
        else 0.0
    )

    if long_interval is not None and short_interval is not None:
        interval_diff = float(abs(short_interval - long_interval))
    elif is_dex_leg > 0.0:
        # Hyperliquid 1h vs standard 8h CEX default when only one funding leg is present
        interval_diff = 7.0
    else:
        interval_diff = 0.0

    # Extract 2-sigma funding spike telemetry from defense checks
    spike_zscore = 0.0
    is_two_sigma = 0.0
    for chk in opp.defense_checks:
        if chk.layer == "L2_FUNDING_2SIGMA":
            is_two_sigma = 1.0
        if "spike_zscore" in chk.metrics:
            spike_zscore = float(chk.metrics["spike_zscore"])
            if abs(spike_zscore) >= 2.0:
                is_two_sigma = 1.0

    features = _common_context_features(opp.detected_at, regime, fee_to_edge)
    features.update(
        {
            "spread_pct": round(opp.spread_pct, 5),
            "net_spread_pct": round(opp.net_spread_pct, 5),
            "funding_diff_daily_pct": round(opp.funding_diff_daily_pct, 6),
            "net_apr_pct": round(opp.net_apr_pct, 4),
            "payback_cycles": round(min(99.0, max(0.0, opp.payback_cycles)), 4),
            "stability_score": round(opp.stability_score, 4),
            "funding_slope": resolved_funding_slope,
            "long_slippage_bps": round(opp.long_leg.slippage_bps, 4),
            "short_slippage_bps": round(opp.short_leg.slippage_bps, 4),
            "min_log_volume_24h": round(math.log10(max(1.0, opp.min_24h_volume_usd)), 4),
            "obi": round(obi, 4),
            "funding_spike_zscore": round(spike_zscore, 4),
            "is_two_sigma_spike": is_two_sigma,
            "is_dex_leg": is_dex_leg,
            "funding_interval_hours_diff": interval_diff,
            "council_confidence_pct": round(council.confidence_pct, 2) if council is not None else None,
            # Forward-compatible microstructure slots (optional, default None)
            "open_interest_delta_1h": open_interest_delta_1h,
            "inventory_skew_ratio": inventory_skew_ratio,
            "funding_predicted_next_rate": funding_predicted_next_rate,
        }
    )
    features.update(
        _resolve_btc_fields(
            btc_context=btc_context,
            btc_15m_return_pct=btc_15m_return_pct,
            btc_15m_zscore=btc_15m_zscore,
            btc_1h_trend_bias=btc_1h_trend_bias,
            alt_relative_strength_vs_btc=alt_relative_strength_vs_btc,
        )
    )
    return features


def extract_directional_features(
    signal: DirectionalSignal,
    orderbook: Optional[OrderBookSnapshot] = None,
    maker_fee_rate: float = 0.0002,
    taker_fee_rate: float = 0.0005,
    btc_context: Optional[Dict[str, Optional[float]]] = None,
    btc_15m_return_pct: Optional[float] = None,
    btc_15m_zscore: Optional[float] = None,
    btc_1h_trend_bias: Optional[float] = None,
    alt_relative_strength_vs_btc: Optional[float] = None,
    open_interest_delta_1h: Optional[float] = None,
    inventory_skew_ratio: Optional[float] = None,
    funding_predicted_next_rate: Optional[float] = None,
) -> Dict[str, Optional[float]]:
    """Extract normalized numeric features for Directional / Scalp / Mean Reversion signals."""
    entry = max(1e-9, signal.entry_price)
    stop_dist_pct = (abs(signal.entry_price - signal.stop_loss) / entry) * 100.0
    target_dist_pct = (abs(signal.take_profit - signal.entry_price) / entry) * 100.0
    rr_ratio = target_dist_pct / max(1e-6, stop_dist_pct)
    atr_pct = (signal.atr / entry) * 100.0

    is_maker = 1.0 if signal.order_type == OrderType.LIMIT_MAKER else 0.0
    fee_rate = maker_fee_rate if is_maker > 0.5 else taker_fee_rate
    roundtrip_fee_pct = 2.0 * fee_rate * 100.0
    fee_to_edge = roundtrip_fee_pct / max(1e-4, target_dist_pct)

    obi: Optional[float] = compute_orderbook_imbalance(orderbook) if orderbook is not None else None

    features = _common_context_features(signal.created_at, signal.regime, fee_to_edge)
    features.update(
        {
            "adx": round(signal.adx, 4),
            "atr_pct": round(atr_pct, 5),
            "confidence_score": round(signal.confidence_score, 4),
            "rr_ratio": round(min(20.0, rr_ratio), 4),
            "stop_distance_pct": round(stop_dist_pct, 5),
            "target_distance_pct": round(target_dist_pct, 5),
            "is_maker_order": is_maker,
            "obi": round(obi, 4) if obi is not None else None,
            # Forward-compatible microstructure slots (optional, default None)
            "open_interest_delta_1h": open_interest_delta_1h,
            "inventory_skew_ratio": inventory_skew_ratio,
            "funding_predicted_next_rate": funding_predicted_next_rate,
        }
    )
    features.update(
        _resolve_btc_fields(
            btc_context=btc_context,
            btc_15m_return_pct=btc_15m_return_pct,
            btc_15m_zscore=btc_15m_zscore,
            btc_1h_trend_bias=btc_1h_trend_bias,
            alt_relative_strength_vs_btc=alt_relative_strength_vs_btc,
        )
    )
    return features


def compute_trade_utility(
    strategy_kind: StrategyKind,
    net_pnl_usd: float,
    notional_usd: float,
    entry_price: float = 0.0,
    stop_loss: Optional[float] = None,
    quantity: float = 0.0,
    expected_roundtrip_friction_usd: Optional[float] = None,
) -> Tuple[float, Optional[float], float]:
    """Compute strategy-appropriate (risk_budget_usd, r_multiple, utility_score).

    V3.1 (#007) separation:
    - Directional / Scalp / Mean Reversion: clipped R-multiple in [-2.5, +3.0]
      against Hard SL risk budget (|entry - SL| * qty).
    - Arbitrage (delta-neutral, no price SL): clipped friction multiple in [-3.0, +3.0]
      measuring net PnL relative to round-trip fee + slippage friction budget.
    """
    if is_arbitrage_strategy(strategy_kind):
        if expected_roundtrip_friction_usd is not None and expected_roundtrip_friction_usd > 0.0:
            friction_budget = expected_roundtrip_friction_usd
        else:
            # Conservative fallback friction ~0.12% round-trip
            friction_budget = max(0.5, notional_usd * 0.0012)
        risk_budget = round(max(0.5, friction_budget), 4)
        raw_utility = net_pnl_usd / risk_budget
        clipped = max(-3.0, min(3.0, raw_utility))
        return risk_budget, None, round(clipped, 4)

    if stop_loss is not None and entry_price > 0.0 and quantity > 0.0:
        sl_risk = abs(entry_price - stop_loss) * quantity
    else:
        sl_risk = max(1.0, notional_usd * 0.01)

    risk_budget = round(max(1.0, sl_risk), 4)
    raw_r = net_pnl_usd / risk_budget
    clipped_r = max(-2.5, min(3.0, raw_r))
    return risk_budget, round(raw_r, 4), round(clipped_r, 4)
