"""Shared intraday price action rules for the scanner and causal replay."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

import numpy as np
import pandas as pd

from binhphap.core.domain import DirectionalSignal
from binhphap.core.enums import MarketRegime, OrderType, PositionSide, StrategyKind


@dataclass
class PriceAction:
    high: np.ndarray
    low: np.ndarray
    close: np.ndarray
    volume: np.ndarray
    opens: np.ndarray
    volatility: np.ndarray

    @classmethod
    def prepare(cls, df: pd.DataFrame, volatility: np.ndarray) -> PriceAction:
        return cls(*(df[k].to_numpy(dtype=float) for k in ("high", "low", "close", "volume", "open")), volatility)

    def evaluate(self, i: int, phase: str, adx: float, cfg, exchange: str,
                 symbol: str, taker_fee: float, *, defer_rr: bool = False) -> Optional[DirectionalSignal]:
        if i < 22:
            return None
        h, l, c, v = self.high, self.low, self.close, self.volume
        price, opening, a = c[i], self.opens[i], self.volatility[i-1]
        mean_vol = v[i-20:i].mean()
        if not (price > 0 and a > 0 and mean_vol > 0 and h[i] > l[i]):
            return None
        ratio = v[i] / mean_vol
        body = (price - opening) / (h[i] - l[i])
        upper, lower = h[i-20:i].max(), l[i-20:i].min()
        compressed = phase == "volatility_compression"
        ranging = phase in ("ranging", "volatility_compression")
        if ranging:
            if compressed:
                upper, lower = h[i-12:i].max(), l[i-12:i].min()
                if upper - lower > cfg.squeeze_width_atr * a:
                    return None
            if not upper > lower or (h[i] > upper and l[i] < lower):
                return None
            if compressed and (price > upper or price < lower):
                sign = 1 if price > upper else -1
                edge = upper if sign == 1 else lower
                if not (cfg.squeeze_enabled and ratio >= cfg.squeeze_volume_ratio
                        and sign * body >= 0.5 and self.volatility[i] > a
                        and 0.1 * a <= sign * (price - edge) <= a):
                    return None
                name, setup = "Squeeze Breakout", "VOLATILITY_SQUEEZE_BREAKOUT"
                stop = (upper + lower) / 2
                target = price + (price - stop) * cfg.squeeze_rr
            else:
                if not (cfg.fakeout_enabled if compressed else cfg.sfp_enabled):
                    return None
                if not lower < price < upper or ratio < cfg.min_volume_ratio:
                    return None
                if l[i] < lower and body > 0 and min(opening, price) - l[i] >= cfg.min_wick_ratio * (h[i]-l[i]):
                    sign, stop, target = 1, l[i] - 0.15*a, upper
                elif h[i] > upper and body < 0 and h[i] - max(opening, price) >= cfg.min_wick_ratio * (h[i]-l[i]):
                    sign, stop, target = -1, h[i] + 0.15*a, lower
                else:
                    return None
                setup = "COMPRESSION_FAKEOUT" if compressed else "SFP_LIQUIDITY_SWEEP"
                name = "Compression Fakeout" if compressed else "Range SFP"
        else:
            sign = 1 if phase.endswith("_uptrend") else -1
            if sign * body < 0.4 or ratio < 1.1:
                return None
            if phase.startswith("developing_") and cfg.retest_enabled:
                # Freeze the old level before the breakout candle.
                edge = h[i-21:i-1].max() if sign == 1 else l[i-21:i-1].min()
                touch = l[i] if sign == 1 else h[i]
                if not (sign * (c[i-1]-edge) > 0.1*a and abs(touch-edge) <= 0.25*a
                        and 0 < sign * (price-edge) <= a):
                    return None
                name, setup = "Break & Retest", "BREAK_AND_RETEST_FLIP"
                stop = (min(touch, edge) if sign == 1 else max(touch, edge)) - sign * 0.5*a
            elif phase.startswith("strong_") and cfg.flag_enabled:
                top, bottom = h[i-5:i].max(), l[i-5:i].min()
                edge = top if sign == 1 else bottom
                if not (sign * (c[i-6]-c[i-10]) >= 2*a and top-bottom <= 2*a
                        and v[i-5:i].mean() < v[i-10:i-5].mean()
                        and 0 < sign * (price-edge) <= a):
                    return None
                name, setup = "Micro-Flag", "MICRO_FLAG"
                stop = (bottom if sign == 1 else top) - sign * 0.15*a
            else:
                return None
            target = price + (price - stop) * cfg.risk_reward_target

        entry, stop, target = (round(float(x), 8) for x in (price, stop, target))
        risk, reward = sign * (entry-stop), sign * (target-entry)
        cost = 2 * entry * (max(0, taker_fee) + cfg.cost_buffer_bps / 10000)
        if not (min(entry, stop, target) > 0 and risk > 0 and reward > 0):
            return None
        if not defer_rr and reward - cost < 1.2 * (risk + cost):
            return None
        return DirectionalSignal(
            setup_name=setup, exchange=exchange, symbol=symbol, timeframe=cfg.ltf_timeframe, htf_timeframe=cfg.htf_timeframe,
            strategy_kind=StrategyKind.MEAN_REVERSION if ranging else StrategyKind.DIRECTIONAL_TREND,
            regime=MarketRegime.RANGING if ranging else MarketRegime.TRENDING,
            side=PositionSide.LONG if sign == 1 else PositionSide.SHORT,
            order_type=OrderType.MARKET, entry_price=entry, stop_loss=stop, take_profit=target,
            atr=round(float(self.volatility[i]), 8), adx=adx, confidence_score=0.70,
            reason=f"{name} · {phase} · ADX {adx:.1f} · Vol {ratio:.2f}x",
        )
