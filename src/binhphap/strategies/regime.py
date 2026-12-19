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


def detect_market_regime(df: pd.DataFrame, cfg: RegimeDetectorConfig) -> RegimeSnapshot:
    """Classify market state using ADX strength, ATR% volatility, and EMA structure."""
    if len(df) < max(cfg.adx_period, cfg.atr_period, 55) + 2:
        return RegimeSnapshot(regime=MarketRegime.UNKNOWN, adx_value=0.0, atr_pct=0.0, trend_bias=0)

    adx_val = float(adx(df, cfg.adx_period).iloc[-1])
    atr_val = float(atr(df, cfg.atr_period).iloc[-1])
    close_val = float(df["close"].iloc[-1])
    atr_pct = (atr_val / close_val) * 100.0 if close_val > 0.0 else 0.0

    ema_fast = float(ema(df["close"], 21).iloc[-1])
    ema_slow = float(ema(df["close"], 55).iloc[-1])
    bias = 1 if ema_fast > ema_slow else (-1 if ema_fast < ema_slow else 0)

    if atr_pct >= cfg.high_volatility_atr_pct:
        regime = MarketRegime.HIGH_VOLATILITY
    elif adx_val >= cfg.adx_trending_threshold:
        regime = MarketRegime.TRENDING
    elif adx_val <= cfg.adx_ranging_threshold:
        regime = MarketRegime.RANGING
    else:
        # Transitional zone: lean trending only if EMA separation is clear
        sep_pct = abs(ema_fast - ema_slow) / close_val * 100.0 if close_val > 0.0 else 0.0
        regime = MarketRegime.TRENDING if sep_pct >= 0.4 else MarketRegime.RANGING

    return RegimeSnapshot(
        regime=regime,
        adx_value=round(adx_val, 2),
        atr_pct=round(atr_pct, 3),
        trend_bias=bias,
    )
