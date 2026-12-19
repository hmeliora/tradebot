"""Defense Layer 4: Max Spread Anomaly Guard (blocks auto-entry & emits RED alert)."""

from __future__ import annotations

from binhphap.core.domain import DefenseCheckResult
from binhphap.core.enums import DefenseSeverity


def evaluate_spread_anomaly_defense(
    spread_pct: float,
    max_spread_anomaly_pct: float = 5.0,
) -> DefenseCheckResult:
    """Detect abnormal cross-exchange spreads (>5%) indicative of suspended deposits/withdrawals."""
    abs_spread = abs(spread_pct)
    if abs_spread > max_spread_anomaly_pct:
        return DefenseCheckResult(
            layer="L4_SPREAD_ANOMALY",
            passed=False,
            severity=DefenseSeverity.RED_ALERT,
            message=(
                f"RED ALERT: Abnormal spread {abs_spread:.2f}% > {max_spread_anomaly_pct:.2f}% cap! "
                "Auto-entry BLOCKED (possible wallet maintenance / deposit-withdraw suspension)."
            ),
            metrics={"spread_pct": round(abs_spread, 4), "max_cap_pct": max_spread_anomaly_pct},
        )
    return DefenseCheckResult(
        layer="L4_SPREAD_ANOMALY",
        passed=True,
        severity=DefenseSeverity.PASS,
        message=f"Spread {abs_spread:.2f}% within normal bounds (<= {max_spread_anomaly_pct:.1f}%).",
        metrics={"spread_pct": round(abs_spread, 4)},
    )
