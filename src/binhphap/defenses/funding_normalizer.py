"""Defense Layer 2: Funding interval normalization (1h/2h/4h/8h -> 24h/APR) & stability score."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from statistics import pstdev
from typing import List, Optional

from binhphap.core.domain import DefenseCheckResult, FundingSnapshot, NormalizedFundingMetrics
from binhphap.core.enums import DefenseSeverity


def _estimate_countdown_minutes(
    next_funding_time: Optional[datetime],
    interval_hours: int,
    now: datetime,
) -> float:
    if next_funding_time is not None:
        delta = (next_funding_time - now).total_seconds() / 60.0
        return round(max(0.0, delta), 1)
    # Estimate next UTC boundary aligned to interval_hours
    current_hour = now.hour
    next_hour_slot = ((current_hour // interval_hours) + 1) * interval_hours
    day_offset = 0
    if next_hour_slot >= 24:
        next_hour_slot -= 24
        day_offset = 1
    next_dt = now.replace(hour=next_hour_slot, minute=0, second=0, microsecond=0) + timedelta(days=day_offset)
    return round(max(0.0, (next_dt - now).total_seconds() / 60.0), 1)


def compute_funding_stability(current_rate: float, historical_rates: List[float]) -> float:
    """Compute stability score in [0.0, 1.0]: penalizes sign flips and erratic spikes."""
    if not historical_rates:
        # Neutral-cautious score when history unavailable
        return 0.65

    current_sign = 1 if current_rate >= 0 else -1
    same_sign_ratio = sum(1 for r in historical_rates if (1 if r >= 0 else -1) == current_sign) / len(
        historical_rates
    )

    series = historical_rates + [current_rate]
    mean_abs = sum(abs(x) for x in series) / len(series)
    if mean_abs <= 1e-9:
        dispersion_penalty = 0.0
    else:
        cv = pstdev(series) / mean_abs
        dispersion_penalty = min(0.5, cv * 0.25)

    score = max(0.0, min(1.0, same_sign_ratio - dispersion_penalty))
    return round(score, 3)


def compute_funding_spike_zscore(current_rate: float, historical_rates: List[float]) -> float:
    """Compute Z-score of current funding vs recent history to detect fleeting >2-sigma spikes."""
    if len(historical_rates) < 3:
        return 0.0
    mean = sum(historical_rates) / len(historical_rates)
    std = pstdev(historical_rates)
    if std <= 1e-9:
        return 0.0 if abs(current_rate - mean) <= 1e-9 else 3.0
    return round((current_rate - mean) / std, 2)


def normalize_funding(
    snapshot: FundingSnapshot,
    now: Optional[datetime] = None,
) -> NormalizedFundingMetrics:
    """Normalize heterogeneous funding intervals (1h/2h/4h/8h) into 24h yield, APR, stability & 2-sigma spike."""
    ref_now = now or datetime.now(timezone.utc)
    periods_per_day = 24.0 / float(snapshot.interval_hours)
    daily_yield_pct = snapshot.funding_rate * periods_per_day * 100.0
    apr_pct = daily_yield_pct * 365.0
    countdown_min = _estimate_countdown_minutes(snapshot.next_funding_time, snapshot.interval_hours, ref_now)
    stability = compute_funding_stability(snapshot.funding_rate, snapshot.historical_rates)
    zscore = compute_funding_spike_zscore(snapshot.funding_rate, snapshot.historical_rates)
    is_spike = abs(zscore) >= 2.0

    return NormalizedFundingMetrics(
        raw_rate=snapshot.funding_rate,
        interval_hours=snapshot.interval_hours,
        periods_per_day=round(periods_per_day, 2),
        daily_yield_pct=round(daily_yield_pct, 5),
        apr_pct=round(apr_pct, 2),
        countdown_minutes=countdown_min,
        stability_score=stability,
        spike_zscore=zscore,
        is_two_sigma_spike=is_spike,
    )


def evaluate_funding_stability_defense(
    stability_score: float,
    min_stability_score: float,
    spike_zscore: float = 0.0,
) -> DefenseCheckResult:
    if abs(spike_zscore) >= 2.0:
        return DefenseCheckResult(
            layer="L2_FUNDING_2SIGMA",
            passed=False,
            severity=DefenseSeverity.WARNING,
            message=(
                f"2-Sigma Funding Spike detected (Z={spike_zscore:+.2f}σ, stability={stability_score:.2f}): "
                "elevated risk of rapid mean-reversion right after entry."
            ),
            metrics={"stability_score": stability_score, "spike_zscore": spike_zscore},
        )
    if stability_score < min_stability_score:
        return DefenseCheckResult(
            layer="L2_FUNDING_STABILITY",
            passed=False,
            severity=DefenseSeverity.WARNING,
            message=(
                f"Funding stability {stability_score:.2f} below {min_stability_score:.2f} "
                "(elevated funding-flip risk)."
            ),
            metrics={"stability_score": stability_score, "spike_zscore": spike_zscore},
        )
    return DefenseCheckResult(
        layer="L2_FUNDING_STABILITY",
        passed=True,
        severity=DefenseSeverity.PASS,
        message=f"Funding stability OK ({stability_score:.2f}, Z={spike_zscore:+.2f}σ).",
        metrics={"stability_score": stability_score, "spike_zscore": spike_zscore},
    )
