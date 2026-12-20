"""Market Regime Detector classifying Trending, Ranging, and High-Volatility states."""

from __future__ import annotations

from dataclasses import dataclass

import pandas as pd

from binhphap.config.models import RegimeDetectorConfig
from binhphap.core.enums import MarketRegime
from binhphap.strategies.base import adx, atr, ema


@dataclass(frozen=True)
class RegimeSnapshot:
    regime: MarketRegime
    adx_value: float
    atr_pct: float
    trend_bias: int  # +1 bullish, -1 bearish, 0 neutral
    trend_strength: str = "unknown"  # developing | strong | unknown
    trend_state: str = "transition"  # strong/developing up/down, ranging, compression, high volatility, transition


def detect_market_regime(df: pd.DataFrame, cfg: RegimeDetectorConfig) -> RegimeSnapshot:
    """Classify trend, range, volatility, or an uncertain transition from closed candles."""
    if len(df) < max(cfg.adx_period, cfg.atr_period, 55) + 2:
        return RegimeSnapshot(regime=MarketRegime.UNKNOWN, adx_value=0.0, atr_pct=0.0, trend_bias=0)

    adx_val = float(adx(df, cfg.adx_period).iloc[-1])
    atr_val = float(atr(df, cfg.atr_period).iloc[-1])
    close_val = float(df["close"].iloc[-1])
    atr_pct = (atr_val / close_val) * 100.0 if close_val > 0.0 else 0.0

    fast_series = ema(df["close"], 21)
    slow_series = ema(df["close"], 55)
    ema_fast = float(fast_series.iloc[-1])
    ema_slow = float(slow_series.iloc[-1])
    lookback = min(5, len(df) - 1)
    fast_slope = (ema_fast - float(fast_series.iloc[-1 - lookback])) / max(1e-9, close_val) * 100.0
    slow_slope = (ema_slow - float(slow_series.iloc[-1 - lookback])) / max(1e-9, close_val) * 100.0
    separation_pct = abs(ema_fast - ema_slow) / close_val * 100.0 if close_val > 0.0 else 0.0
    aligned_up = ema_fast > ema_slow and fast_slope > 0.0 and slow_slope > 0.0
    aligned_down = ema_fast < ema_slow and fast_slope < 0.0 and slow_slope < 0.0
    bias = 1 if aligned_up else (-1 if aligned_down else 0)

    if atr_pct >= cfg.high_volatility_atr_pct:
        regime = MarketRegime.HIGH_VOLATILITY
    elif adx_val >= cfg.adx_trending_threshold and bias != 0 and separation_pct >= 0.10:
        regime = MarketRegime.TRENDING
    elif adx_val <= cfg.adx_ranging_threshold and separation_pct < 0.35:
        regime = MarketRegime.RANGING
    else:
        # Keep mixed EMA/ADX evidence out of both trend-following and mean-reversion entries.
        regime = MarketRegime.UNKNOWN

    trend_strength = (
        "strong" if regime == MarketRegime.TRENDING and adx_val >= cfg.adx_strong_trend_threshold
        else ("developing" if regime == MarketRegime.TRENDING else "unknown")
    )
    if regime == MarketRegime.HIGH_VOLATILITY:
        trend_state = "high_volatility"
    elif regime == MarketRegime.TRENDING and bias > 0:
        trend_state = f"{trend_strength}_uptrend"
    elif regime == MarketRegime.TRENDING and bias < 0:
        trend_state = f"{trend_strength}_downtrend"
    elif regime == MarketRegime.RANGING and atr_pct <= cfg.compression_atr_pct:
        trend_state = "volatility_compression"
    elif regime == MarketRegime.RANGING:
        trend_state = "ranging"
    else:
        trend_state = "transition"

    return RegimeSnapshot(
        regime=regime,
        adx_value=round(adx_val, 2),
        atr_pct=round(atr_pct, 3),
        trend_bias=bias,
        trend_strength=trend_strength,
        trend_state=trend_state,
    )
