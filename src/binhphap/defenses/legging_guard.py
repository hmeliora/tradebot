"""Defense Layer 3: Multi-leg Legging Guard state machine & Auto Emergency Close monitor."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional, Tuple

from binhphap.core.domain import ArbitrageLegSpec, PaperPosition
from binhphap.core.enums import MarketType, OrderSide


@dataclass(frozen=True)
class LegExecutionPlan:
    primary_leg: ArbitrageLegSpec
    hedge_leg: ArbitrageLegSpec
    rollback_timeout_seconds: float
    rationale: str


def build_maker_taker_execution_plan(
    long_leg: ArbitrageLegSpec,
    short_leg: ArbitrageLegSpec,
    rollback_timeout_seconds: float = 8.0,
) -> LegExecutionPlan:
    """Place Maker/Limit on the thinner or zero-fee leg first, then hedge immediately on the liquid leg."""
    if long_leg.fee_rate < short_leg.fee_rate or long_leg.slippage_bps > short_leg.slippage_bps:
        return LegExecutionPlan(
            primary_leg=long_leg,
            hedge_leg=short_leg,
            rollback_timeout_seconds=rollback_timeout_seconds,
            rationale=(
                f"Maker/thin leg first on {long_leg.exchange} ({long_leg.market_type.value}), "
                f"instant hedge on {short_leg.exchange} ({short_leg.market_type.value})."
            ),
        )
    return LegExecutionPlan(
        primary_leg=short_leg,
        hedge_leg=long_leg,
        rollback_timeout_seconds=rollback_timeout_seconds,
        rationale=(
            f"Maker/thin leg first on {short_leg.exchange} ({short_leg.market_type.value}), "
            f"instant hedge on {long_leg.exchange} ({long_leg.market_type.value})."
        ),
    )


def estimate_liquidation_price(
    side: OrderSide,
    entry_price: float,
    leverage: float,
    market_type: MarketType,
    maintenance_margin_rate: float = 0.005,
) -> Optional[float]:
    """Estimate isolated liquidation price for a Futures leg; Spot legs have no liquidation."""
    if market_type == MarketType.SPOT or entry_price <= 0.0:
        return None
    eff_lev = max(1.0, leverage)
    if side == OrderSide.BUY:
        liq = entry_price * max(0.0, 1.0 - (1.0 / eff_lev) + maintenance_margin_rate)
    else:
        liq = entry_price * (1.0 + (1.0 / eff_lev) - maintenance_margin_rate)
    return round(liq, 8)


def compute_liquidation_distance_pct(
    side: OrderSide,
    current_price: float,
    liquidation_price: Optional[float],
) -> Optional[float]:
    """Distance from current price to liquidation price as a percentage of current price."""
    if liquidation_price is None or current_price <= 0.0:
        return None
    if side == OrderSide.BUY:
        dist = ((current_price - liquidation_price) / current_price) * 100.0
    else:
        dist = ((liquidation_price - current_price) / current_price) * 100.0
    return round(max(0.0, dist), 2)


def evaluate_emergency_close_trigger(
    position: PaperPosition,
    alert_distance_pct: float = 20.0,
) -> Tuple[bool, Optional[float], str]:
    """Trigger simultaneous emergency close of ALL legs if any Futures leg nears liquidation."""
    min_distance: Optional[float] = None
    endangered_desc = ""

    for leg in position.legs:
        if leg.market_type != MarketType.FUTURES or leg.liquidation_price is None:
            continue
        dist = compute_liquidation_distance_pct(leg.side, leg.current_price, leg.liquidation_price)
        if dist is None:
            continue
        if min_distance is None or dist < min_distance:
            min_distance = dist
            endangered_desc = (
                f"{leg.exchange} {leg.symbol} {leg.side.value.upper()} "
                f"price={leg.current_price:.6g} liq={leg.liquidation_price:.6g} ({dist:.2f}% away)"
            )

    if min_distance is not None and min_distance <= alert_distance_pct:
        return (
            True,
            min_distance,
            f"AUTO EMERGENCY CLOSE: {endangered_desc} <= {alert_distance_pct:.1f}% safety buffer.",
        )
    return (False, min_distance, "")
