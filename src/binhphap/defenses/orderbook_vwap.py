"""Defense Layer 1: L2 Orderbook VWAP execution estimator and 24h volume depth filter."""

from __future__ import annotations

from binhphap.config.models import EmergencyDefenseConfig
from binhphap.core.domain import DefenseCheckResult, OrderBookSnapshot, VWAPExecutionEstimate
from binhphap.core.enums import DefenseSeverity, OrderSide


def estimate_vwap_execution(
    orderbook: OrderBookSnapshot,
    side: OrderSide,
    notional_usd: float,
) -> VWAPExecutionEstimate:
    """Walk L2 orderbook levels to calculate realistic VWAP price and slippage for a given USD size."""
    if notional_usd <= 0.0:
        raise ValueError("notional_usd must be positive")

    levels = orderbook.asks if side == OrderSide.BUY else orderbook.bids
    if not levels:
        return VWAPExecutionEstimate(
            side=side,
            requested_notional_usd=notional_usd,
            filled_notional_usd=0.0,
            filled_base_qty=0.0,
            vwap_price=0.0,
            best_price=0.0,
            slippage_bps=9999.0,
            levels_consumed=0,
            sufficient_depth=False,
        )

    best_price = levels[0].price
    remaining_usd = notional_usd
    total_base = 0.0
    total_usd = 0.0
    consumed = 0

    for level in levels:
        if remaining_usd <= 1e-9:
            break
        if level.price <= 0.0 or level.amount <= 0.0:
            continue
        level_usd = level.price * level.amount
        take_usd = min(remaining_usd, level_usd)
        take_base = take_usd / level.price
        total_usd += take_usd
        total_base += take_base
        remaining_usd -= take_usd
        consumed += 1

    sufficient = remaining_usd <= max(1e-6, notional_usd * 0.001)
    vwap = (total_usd / total_base) if total_base > 0.0 else 0.0

    if vwap <= 0.0 or best_price <= 0.0:
        slippage_bps = 9999.0
    elif side == OrderSide.BUY:
        slippage_bps = max(0.0, ((vwap - best_price) / best_price) * 10000.0)
    else:
        slippage_bps = max(0.0, ((best_price - vwap) / best_price) * 10000.0)

    return VWAPExecutionEstimate(
        side=side,
        requested_notional_usd=round(notional_usd, 4),
        filled_notional_usd=round(total_usd, 4),
        filled_base_qty=round(total_base, 8),
        vwap_price=round(vwap, 8),
        best_price=round(best_price, 8),
        slippage_bps=round(slippage_bps, 2),
        levels_consumed=consumed,
        sufficient_depth=sufficient,
    )


def evaluate_liquidity_defense(
    estimate: VWAPExecutionEstimate,
    volume_24h_usd: float,
    defense_cfg: EmergencyDefenseConfig,
    leg_label: str,
) -> DefenseCheckResult:
    """Validate orderbook depth, VWAP slippage, and 24h volume threshold."""
    if not estimate.sufficient_depth:
        return DefenseCheckResult(
            layer=f"L1_VWAP_{leg_label}",
            passed=False,
            severity=DefenseSeverity.BLOCKED,
            message=(
                f"{leg_label}: Insufficient L2 depth for ${estimate.requested_notional_usd:,.0f} "
                f"(only ${estimate.filled_notional_usd:,.0f} available)."
            ),
            metrics={"filled_usd": estimate.filled_notional_usd, "slippage_bps": estimate.slippage_bps},
        )

    if volume_24h_usd < defense_cfg.min_24h_volume_usd:
        return DefenseCheckResult(
            layer=f"L1_VOL_{leg_label}",
            passed=False,
            severity=DefenseSeverity.BLOCKED,
            message=(
                f"{leg_label}: 24h volume ${volume_24h_usd:,.0f} below floor "
                f"${defense_cfg.min_24h_volume_usd:,.0f}."
            ),
            metrics={"volume_24h_usd": volume_24h_usd, "min_volume_usd": defense_cfg.min_24h_volume_usd},
        )

    if estimate.slippage_bps > defense_cfg.max_orderbook_slippage_bps:
        return DefenseCheckResult(
            layer=f"L1_SLIP_{leg_label}",
            passed=False,
            severity=DefenseSeverity.BLOCKED,
            message=(
                f"{leg_label}: L2 VWAP slippage {estimate.slippage_bps:.1f} bps exceeds "
                f"{defense_cfg.max_orderbook_slippage_bps:.1f} bps cap."
            ),
            metrics={"slippage_bps": estimate.slippage_bps},
        )

    return DefenseCheckResult(
        layer=f"L1_VWAP_{leg_label}",
        passed=True,
        severity=DefenseSeverity.PASS,
        message=(
            f"{leg_label}: L2 VWAP OK ({estimate.slippage_bps:.1f} bps, "
            f"24h Vol ${volume_24h_usd / 1e6:.1f}M)."
        ),
        metrics={"slippage_bps": estimate.slippage_bps, "volume_24h_usd": volume_24h_usd},
    )
