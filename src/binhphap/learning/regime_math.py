"""Pure-NumPy quantitative regime & volatility primitives (V3.3).

Per #014 consensus:
- Includes Garman-Klass Volatility, Ornstein-Uhlenbeck Half-Life, and Barroso Vol-Managed Scaling.
- Deliberately omits noisy short-window Hurst Exponent to avoid conflicting with ADX.
Python 3.9+ compatible.
"""

from __future__ import annotations

import math
from typing import Optional, Sequence, Tuple

import numpy as np


def garman_klass_volatility(
    opens: Sequence[float],
    highs: Sequence[float],
    lows: Sequence[float],
    closes: Sequence[float],
    window: int = 20,
) -> float:
    """Compute rolling Garman-Klass per-bar volatility in percent (~8x efficiency vs close-to-close)."""
    n = min(len(opens), len(highs), len(lows), len(closes))
    if n < 2:
        return 0.0

    w = min(n, max(2, window))
    o = np.asarray(opens[-w:], dtype=np.float64)
    h = np.asarray(highs[-w:], dtype=np.float64)
    l = np.asarray(lows[-w:], dtype=np.float64)
    c = np.asarray(closes[-w:], dtype=np.float64)

    valid = (o > 0.0) & (h > 0.0) & (l > 0.0) & (c > 0.0) & (h >= l)
    if not np.any(valid):
        return 0.0

    hl_log = np.log(h[valid] / l[valid])
    co_log = np.log(c[valid] / o[valid])
    coeff = (2.0 * math.log(2.0)) - 1.0
    gk_var = 0.5 * (hl_log ** 2) - coeff * (co_log ** 2)
    mean_var = float(np.mean(np.maximum(0.0, gk_var)))
    return round(math.sqrt(max(0.0, mean_var)) * 100.0, 5)


def ou_half_life(
    prices: Sequence[float],
    max_half_life_bars: float = 48.0,
) -> Tuple[Optional[float], bool]:
    """Estimate Ornstein-Uhlenbeck mean-reversion half-life via discrete AR(1) OLS on log prices.

    Returns (half_life_bars, is_mean_reverting).
    If beta >= 0 (trending/random walk), returns (None, False) so Mean Reversion is gated off.
    """
    arr = np.asarray(prices, dtype=np.float64)
    arr = arr[arr > 0.0]
    if len(arr) < 15:
        return None, False

    log_p = np.log(arr)
    x_lag = log_p[:-1]
    dx = np.diff(log_p)

    x_mean = float(np.mean(x_lag))
    dx_mean = float(np.mean(dx))
    denom = float(np.sum((x_lag - x_mean) ** 2))
    if denom <= 1e-15:
        return None, False

    beta = float(np.sum((x_lag - x_mean) * (dx - dx_mean)) / denom)
    if beta >= -1e-6:
        return None, False

    half_life = -math.log(2.0) / beta
    if not math.isfinite(half_life) or half_life <= 0.0:
        return None, False

    hl_rounded = round(half_life, 3)
    return hl_rounded, (hl_rounded <= max_half_life_bars)


def vol_managed_size_multiplier(
    realized_vol_pct: float,
    target_vol_pct: float = 0.65,
    min_multiplier: float = 0.25,
) -> float:
    """Barroso & Santa-Clara volatility-managed scaling strictly clamped to [min_multiplier, 1.0]."""
    if realized_vol_pct <= 1e-6 or target_vol_pct <= 1e-6:
        return 1.0
    raw = target_vol_pct / realized_vol_pct
    return round(max(min_multiplier, min(1.0, raw)), 4)
