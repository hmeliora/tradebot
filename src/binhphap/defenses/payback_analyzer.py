"""Defense Layer 5: Round-trip Fee & Slippage Break-Even Payback Cycle Analyzer."""

from __future__ import annotations

from binhphap.core.domain import DefenseCheckResult, PaybackAnalysis
from binhphap.core.enums import DefenseSeverity


def analyze_funding_payback(
    long_fee_rate: float,
    short_fee_rate: float,
    long_slippage_bps: float,
    short_slippage_bps: float,
    funding_diff_daily_pct: float,
    periods_per_day: float,
    max_payback_cycles: float = 4.0,
    min_net_apr_pct: float = 18.0,
    assumed_holding_days: float = 7.0,
) -> PaybackAnalysis:
    """Compute exact round-trip friction and cycles required for funding yield to pay back entry+exit costs."""
    # Round-trip = enter + exit on both legs
    round_trip_fee_pct = 2.0 * (long_fee_rate + short_fee_rate) * 100.0
    round_trip_slippage_pct = 2.0 * (long_slippage_bps + short_slippage_bps) / 100.0
    total_friction_pct = round_trip_fee_pct + round_trip_slippage_pct

    eff_periods = max(1.0, periods_per_day)
    yield_per_cycle_pct = funding_diff_daily_pct / eff_periods

    if yield_per_cycle_pct <= 1e-6:
        payback_cycles = 999.0
    else:
        payback_cycles = total_friction_pct / yield_per_cycle_pct

    # Amortize friction over assumed holding horizon for realistic net APR
    daily_amortized_friction = total_friction_pct / max(1.0, assumed_holding_days)
    net_daily_yield_pct = funding_diff_daily_pct - daily_amortized_friction
    net_apr_pct = net_daily_yield_pct * 365.0

    is_viable = payback_cycles <= max_payback_cycles and net_apr_pct >= min_net_apr_pct

    return PaybackAnalysis(
        round_trip_fee_pct=round(round_trip_fee_pct, 4),
        round_trip_slippage_pct=round(round_trip_slippage_pct, 4),
        total_friction_pct=round(total_friction_pct, 4),
        funding_yield_per_cycle_pct=round(yield_per_cycle_pct, 5),
        payback_cycles=round(payback_cycles, 2),
        net_daily_yield_pct=round(net_daily_yield_pct, 5),
        net_apr_pct=round(net_apr_pct, 2),
        is_viable=is_viable,
    )


def evaluate_payback_defense(
    analysis: PaybackAnalysis,
    max_payback_cycles: float,
    min_net_apr_pct: float,
) -> DefenseCheckResult:
    if not analysis.is_viable:
        return DefenseCheckResult(
            layer="L5_PAYBACK_EDGE",
            passed=False,
            severity=DefenseSeverity.BLOCKED,
            message=(
                f"Payback {analysis.payback_cycles:.1f} cycles (max {max_payback_cycles:.1f}) or "
                f"Net APR {analysis.net_apr_pct:.1f}% (min {min_net_apr_pct:.1f}%) after "
                f"{analysis.total_friction_pct:.3f}% round-trip friction."
            ),
            metrics={
                "payback_cycles": analysis.payback_cycles,
                "total_friction_pct": analysis.total_friction_pct,
                "net_apr_pct": analysis.net_apr_pct,
            },
        )
    return DefenseCheckResult(
        layer="L5_PAYBACK_EDGE",
        passed=True,
        severity=DefenseSeverity.PASS,
        message=(
            f"Payback OK: {analysis.payback_cycles:.1f} cycles to cover "
            f"{analysis.total_friction_pct:.3f}% friction (Net APR {analysis.net_apr_pct:.1f}%)."
        ),
        metrics={
            "payback_cycles": analysis.payback_cycles,
            "total_friction_pct": analysis.total_friction_pct,
            "net_apr_pct": analysis.net_apr_pct,
        },
    )
