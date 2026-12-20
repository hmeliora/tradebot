"""Event-driven O(N) Causal Bar-Close Backtest Engine (V2 Breakeven + Delayed Trailing + SL Cooldown)."""

from __future__ import annotations

import math
from typing import Dict, List, Optional

import numpy as np
import pandas as pd

from binhphap.config.settings import AppConfig
from binhphap.core.domain import (
    BacktestComparisonReport,
    BacktestMetrics,
    BacktestResult,
    BacktestTrade,
    Candle,
    DirectionalSignal,
    EquityPoint,
)
from binhphap.core.enums import MarketRegime, OrderType, PositionSide, StrategyKind
from binhphap.exchanges.historical_store import timeframe_to_ms
from binhphap.strategies.price_action import PriceAction
from binhphap.strategies.base import (
    BaseDirectionalStrategy,
    adx,
    atr,
    bollinger_bands,
    candles_to_dataframe,
    ema,
    rsi,
    supertrend_direction,
)
from binhphap.strategies.directional_trend import DirectionalTrendStrategy
from binhphap.strategies.maker_scalp import MakerScalpStrategy
from binhphap.strategies.mean_reversion import MeanReversionStrategy


class _FastCausalEvaluator:
    """O(N) precomputed strictly-causal indicator evaluator matching V2 strategies bar-for-bar."""

    def __init__(
        self,
        strategy: BaseDirectionalStrategy,
        df_ltf: pd.DataFrame,
        df_htf: pd.DataFrame,
        exchange: str,
        symbol: str,
        maker_fee: float,
        taker_fee: float,
    ) -> None:
        self._strategy = strategy
        self._exchange = exchange
        self._symbol = symbol
        self._maker_fee = maker_fee
        self._taker_fee = taker_fee
        self._supported = isinstance(
            strategy, (DirectionalTrendStrategy, MakerScalpStrategy, MeanReversionStrategy)
        )
        if not self._supported or df_ltf.empty or df_htf.empty:
            self._supported = False
            return

        self._regime_cfg = strategy._regime_cfg
        self._min_regime_bars = max(self._regime_cfg.adx_period, self._regime_cfg.atr_period, 55) + 2

        htf_close_s = df_htf["close"]
        self._htf_close = htf_close_s.to_numpy(dtype=float)
        self._htf_adx = adx(df_htf, self._regime_cfg.adx_period).to_numpy(dtype=float)
        self._htf_atr = atr(df_htf, self._regime_cfg.atr_period).to_numpy(dtype=float)
        self._htf_ema21 = ema(htf_close_s, 21).to_numpy(dtype=float)
        self._htf_ema55 = ema(htf_close_s, 55).to_numpy(dtype=float)

        ltf_close_s = df_ltf["close"]
        self._ltf_open = df_ltf["open"].to_numpy(dtype=float)
        self._ltf_high = df_ltf["high"].to_numpy(dtype=float)
        self._ltf_low = df_ltf["low"].to_numpy(dtype=float)
        self._ltf_close = ltf_close_s.to_numpy(dtype=float)
        self._ltf_vol = df_ltf["volume"].to_numpy(dtype=float)
        self._ltf_atr = atr(df_ltf, 14).to_numpy(dtype=float)

        self._price_action = PriceAction.prepare(df_ltf, self._ltf_atr)
        if isinstance(strategy, DirectionalTrendStrategy):
            cfg = strategy._cfg
            self._kind = "trend"
            self._cfg = cfg
            self._min_ltf = max(cfg.ltf_donchian_period, cfg.volume_ma_period, cfg.pullback_ema_period, cfg.pullback_rsi_period, 25) + 5
            self._min_htf = max(cfg.htf_ema_slow, cfg.htf_ema_macro) + 5
            self._htf_fast = ema(htf_close_s, cfg.htf_ema_fast).to_numpy(dtype=float)
            self._htf_slow = ema(htf_close_s, cfg.htf_ema_slow).to_numpy(dtype=float)
            self._htf_macro = ema(htf_close_s, cfg.htf_ema_macro).to_numpy(dtype=float)
            self._donchian_high = (
                df_ltf["high"]
                .shift(1)
                .rolling(cfg.ltf_donchian_period, min_periods=cfg.ltf_donchian_period)
                .max()
                .to_numpy(dtype=float)
            )
            self._donchian_low = (
                df_ltf["low"]
                .shift(1)
                .rolling(cfg.ltf_donchian_period, min_periods=cfg.ltf_donchian_period)
                .min()
                .to_numpy(dtype=float)
            )
            self._vol_ma = (
                df_ltf["volume"]
                .shift(1)
                .rolling(cfg.volume_ma_period, min_periods=cfg.volume_ma_period)
                .mean()
                .to_numpy(dtype=float)
            )
            self._pullback_ema = ema(ltf_close_s, cfg.pullback_ema_period).to_numpy(dtype=float)
            self._pullback_rsi = rsi(ltf_close_s, cfg.pullback_rsi_period).to_numpy(dtype=float)
            self._supertrend_dir = supertrend_direction(
                df_ltf, cfg.supertrend_period, cfg.supertrend_multiplier
            ).to_numpy(dtype=int)
        elif isinstance(strategy, MakerScalpStrategy):
            cfg = strategy._cfg
            self._kind = "scalp"
            self._cfg = cfg
            self._min_ltf = max(cfg.ema_pullback_period, cfg.rsi_period, 25) + 5
            self._min_htf = max(cfg.htf_ema_slow, cfg.htf_ema_macro) + 5
            self._htf_fast = ema(htf_close_s, cfg.htf_ema_fast).to_numpy(dtype=float)
            self._htf_slow = ema(htf_close_s, cfg.htf_ema_slow).to_numpy(dtype=float)
            self._htf_macro = ema(htf_close_s, cfg.htf_ema_macro).to_numpy(dtype=float)
            self._ema_pb = ema(ltf_close_s, cfg.ema_pullback_period).to_numpy(dtype=float)
            self._ltf_rsi = rsi(ltf_close_s, cfg.rsi_period).to_numpy(dtype=float)
            self._vol_ma = (
                df_ltf["volume"]
                .shift(1)
                .rolling(20, min_periods=20)
                .mean()
                .to_numpy(dtype=float)
            )
        else:
            cfg = strategy._cfg
            self._kind = "range"
            self._cfg = cfg
            self._min_ltf = max(cfg.bb_period, cfg.rsi_period, 25) + 5
            self._min_htf = max(60, cfg.htf_ema_macro + 5)
            self._htf_macro = ema(htf_close_s, cfg.htf_ema_macro).to_numpy(dtype=float)
            upper, _, lower = bollinger_bands(ltf_close_s, cfg.bb_period, cfg.bb_std)
            self._bb_upper = upper.to_numpy(dtype=float)
            self._bb_lower = lower.to_numpy(dtype=float)
            self._ltf_rsi = rsi(ltf_close_s, cfg.rsi_period).to_numpy(dtype=float)
            self._vol_ma = (
                df_ltf["volume"]
                .shift(1)
                .rolling(20, min_periods=20)
                .mean()
                .to_numpy(dtype=float)
            )

    @property
    def is_supported(self) -> bool:
        return self._supported

    def _regime_at(self, htf_idx: int) -> tuple:
        if htf_idx < self._min_regime_bars:
            return MarketRegime.UNKNOWN, 0.0, 0, "unknown", "transition"
        h = htf_idx - 1
        adx_val = float(self._htf_adx[h])
        atr_val = float(self._htf_atr[h])
        close_val = float(self._htf_close[h])
        atr_pct = (atr_val / close_val) * 100.0 if close_val > 0.0 else 0.0
        ema_fast = float(self._htf_ema21[h])
        ema_slow = float(self._htf_ema55[h])
        slope_idx = max(0, h - 5)
        fast_slope = (ema_fast - float(self._htf_ema21[slope_idx])) / max(1e-9, close_val) * 100.0
        slow_slope = (ema_slow - float(self._htf_ema55[slope_idx])) / max(1e-9, close_val) * 100.0
        separation_pct = abs(ema_fast - ema_slow) / close_val * 100.0 if close_val > 0.0 else 0.0
        aligned_up = ema_fast > ema_slow and fast_slope > 0.0 and slow_slope > 0.0
        aligned_down = ema_fast < ema_slow and fast_slope < 0.0 and slow_slope < 0.0
        trend_bias = 1 if aligned_up else (-1 if aligned_down else 0)

        cfg = self._regime_cfg
        if atr_pct >= cfg.high_volatility_atr_pct:
            regime = MarketRegime.HIGH_VOLATILITY
        elif adx_val >= cfg.adx_trending_threshold and trend_bias != 0 and separation_pct >= 0.10:
            regime = MarketRegime.TRENDING
        elif adx_val <= cfg.adx_ranging_threshold and separation_pct < 0.35:
            regime = MarketRegime.RANGING
        else:
            regime = MarketRegime.UNKNOWN
        trend_strength = (
            "strong" if regime == MarketRegime.TRENDING and adx_val >= cfg.adx_strong_trend_threshold
            else ("developing" if regime == MarketRegime.TRENDING else "unknown")
        )
        if regime == MarketRegime.HIGH_VOLATILITY:
            trend_state = "high_volatility"
        elif regime == MarketRegime.TRENDING and trend_bias > 0:
            trend_state = f"{trend_strength}_uptrend"
        elif regime == MarketRegime.TRENDING and trend_bias < 0:
            trend_state = f"{trend_strength}_downtrend"
        elif regime == MarketRegime.RANGING and atr_pct <= cfg.compression_atr_pct:
            trend_state = "volatility_compression"
        elif regime == MarketRegime.RANGING:
            trend_state = "ranging"
        else:
            trend_state = "transition"
        return regime, round(adx_val, 2), trend_bias, trend_strength, trend_state

    def evaluate_at(self, i: int, htf_idx: int) -> Optional[DirectionalSignal]:
        if not self._cfg.enabled or i + 1 < self._min_ltf or htf_idx < self._min_htf or i < 2:
            return None

        regime, adx_val, trend_bias, trend_strength, _trend_state = self._regime_at(htf_idx)
        h = htf_idx - 1
        curr_open = float(self._ltf_open[i])
        curr_high = float(self._ltf_high[i])
        curr_low = float(self._ltf_low[i])
        curr_close = float(self._ltf_close[i])
        curr_vol = float(self._ltf_vol[i])
        curr_atr = float(self._ltf_atr[i])
        if curr_close <= 0.0 or curr_atr <= 0.0 or math.isnan(curr_atr):
            return None

        bar_range = max(1e-9, curr_high - curr_low)

        if self._kind == "trend":
            cfg = self._cfg
            if regime != MarketRegime.TRENDING or adx_val < cfg.min_htf_adx:
                return None
            dh = float(self._donchian_high[i])
            dl = float(self._donchian_low[i])
            vma = float(self._vol_ma[i])
            if math.isnan(dh) or math.isnan(dl) or math.isnan(vma) or vma <= 0.0:
                return None
            vol_ratio = curr_vol / vma
            body_ratio = abs(curr_close - curr_open) / bar_range

            htf_fast = float(self._htf_fast[h])
            htf_slow = float(self._htf_slow[h])
            use_macro = htf_idx >= cfg.htf_ema_macro + 5
            if use_macro:
                htf_macro = float(self._htf_macro[h])
                htf_bull = htf_fast > htf_slow > htf_macro
                htf_bear = htf_fast < htf_slow < htf_macro
            else:
                htf_bull = htf_fast > htf_slow
                htf_bear = htf_fast < htf_slow

            if not (htf_bull or htf_bear) or (htf_bull and trend_bias != 1) or (htf_bear and trend_bias != -1):
                return None

            setup = self._price_action.evaluate(
                i, _trend_state, adx_val, cfg, self._exchange, self._symbol, self._taker_fee
            )
            if setup:
                return setup
            extension_ok = abs(curr_close - self._pullback_ema[i]) <= cfg.donchian_max_extension_atr * curr_atr
            macro_tag = f">{cfg.htf_ema_macro}" if use_macro else ""
            if trend_strength == "strong" and extension_ok and vol_ratio >= cfg.min_volume_ratio and body_ratio >= cfg.min_body_ratio and htf_bull and curr_close > dh and curr_close > curr_open:
                sl = curr_close - cfg.atr_stop_multiplier * curr_atr
                tp = curr_close + (curr_close - sl) * cfg.risk_reward_target
                return DirectionalSignal(
                    exchange=self._exchange,
                    symbol=self._symbol,
                    strategy_kind=StrategyKind.DIRECTIONAL_TREND,
                    timeframe=cfg.ltf_timeframe,
                    htf_timeframe=cfg.htf_timeframe,
                    regime=regime if regime != MarketRegime.UNKNOWN else MarketRegime.TRENDING,
                    side=PositionSide.LONG,
                    order_type=OrderType.MARKET,
                    entry_price=round(curr_close, 8),
                    stop_loss=round(max(1e-9, sl), 8),
                    take_profit=round(tp, 8),
                    atr=round(curr_atr, 8),
                    adx=adx_val,
                    confidence_score=min(0.95, round(0.68 + min(0.22, (adx_val - 22.0) / 80.0), 3)),
                    reason=(
                        f"H1 Bull EMA({cfg.htf_ema_fast}>{cfg.htf_ema_slow}{macro_tag}) ADX={adx_val:.1f} "
                        f"+ M15 Donchian({cfg.ltf_donchian_period}) breakout (Body {body_ratio:.0%}, Vol {vol_ratio:.2f}x)."
                    ),
                )
            if trend_strength == "strong" and extension_ok and vol_ratio >= cfg.min_volume_ratio and body_ratio >= cfg.min_body_ratio and htf_bear and curr_close < dl and curr_close < curr_open:
                sl = curr_close + cfg.atr_stop_multiplier * curr_atr
                tp = curr_close - (sl - curr_close) * cfg.risk_reward_target
                return DirectionalSignal(
                    exchange=self._exchange,
                    symbol=self._symbol,
                    strategy_kind=StrategyKind.DIRECTIONAL_TREND,
                    timeframe=cfg.ltf_timeframe,
                    htf_timeframe=cfg.htf_timeframe,
                    regime=regime if regime != MarketRegime.UNKNOWN else MarketRegime.TRENDING,
                    side=PositionSide.SHORT,
                    order_type=OrderType.MARKET,
                    entry_price=round(curr_close, 8),
                    stop_loss=round(sl, 8),
                    take_profit=round(max(1e-9, tp), 8),
                    atr=round(curr_atr, 8),
                    adx=adx_val,
                    confidence_score=min(0.95, round(0.68 + min(0.22, (adx_val - 22.0) / 80.0), 3)),
                    reason=(
                        f"H1 Bear EMA({cfg.htf_ema_fast}<{cfg.htf_ema_slow}{macro_tag}) ADX={adx_val:.1f} "
                        f"+ M15 Donchian({cfg.ltf_donchian_period}) breakdown (Body {body_ratio:.0%}, Vol {vol_ratio:.2f}x)."
                    ),
                )
            ema_now = float(self._pullback_ema[i])
            ema_prev = float(self._pullback_ema[i - 1])
            rsi_now = float(self._pullback_rsi[i])
            pullback_quality = (
                trend_strength == "developing"
                and cfg.pullback_enabled
                and vol_ratio >= cfg.pullback_min_volume_ratio
                and body_ratio >= cfg.pullback_min_body_ratio
                and abs(curr_close - ema_now) <= curr_atr * cfg.pullback_max_ema_distance_atr
            )
            if (
                pullback_quality and htf_bull and curr_low <= ema_now + curr_atr * cfg.pullback_max_ema_distance_atr
                and self._ltf_close[i - 1] <= ema_prev and curr_close > ema_now and curr_close > curr_open
                and cfg.pullback_rsi_long_min <= rsi_now <= cfg.pullback_rsi_long_max
            ):
                sl = min(curr_low - 0.15 * curr_atr, curr_close - cfg.atr_stop_multiplier * curr_atr)
                tp = curr_close + (curr_close - sl) * cfg.risk_reward_target
                return DirectionalSignal(
                    exchange=self._exchange, symbol=self._symbol, strategy_kind=StrategyKind.DIRECTIONAL_TREND,
                    timeframe=cfg.ltf_timeframe, htf_timeframe=cfg.htf_timeframe, regime=MarketRegime.TRENDING,
                    side=PositionSide.LONG, order_type=OrderType.MARKET, entry_price=round(curr_close, 8),
                    stop_loss=round(max(1e-9, sl), 8), take_profit=round(tp, 8), atr=round(curr_atr, 8),
                    adx=adx_val,
                    confidence_score=min(0.91, round(0.70 + min(0.16, (adx_val - 22.0) / 100.0), 3)),
                    reason=(f"H1 Bull trend + M15 EMA{cfg.pullback_ema_period} Pullback-Reclaim LONG "
                            f"(RSI={rsi_now:.1f}, ADX={adx_val:.1f}, Vol {vol_ratio:.2f}x)."),
                )
            if (
                pullback_quality and htf_bear and curr_high >= ema_now - curr_atr * cfg.pullback_max_ema_distance_atr
                and self._ltf_close[i - 1] >= ema_prev and curr_close < ema_now and curr_close < curr_open
                and cfg.pullback_rsi_short_min <= rsi_now <= cfg.pullback_rsi_short_max
            ):
                sl = max(curr_high + 0.15 * curr_atr, curr_close + cfg.atr_stop_multiplier * curr_atr)
                tp = curr_close - (sl - curr_close) * cfg.risk_reward_target
                return DirectionalSignal(
                    exchange=self._exchange, symbol=self._symbol, strategy_kind=StrategyKind.DIRECTIONAL_TREND,
                    timeframe=cfg.ltf_timeframe, htf_timeframe=cfg.htf_timeframe, regime=MarketRegime.TRENDING,
                    side=PositionSide.SHORT, order_type=OrderType.MARKET, entry_price=round(curr_close, 8),
                    stop_loss=round(sl, 8), take_profit=round(max(1e-9, tp), 8), atr=round(curr_atr, 8),
                    adx=adx_val,
                    confidence_score=min(0.91, round(0.70 + min(0.16, (adx_val - 22.0) / 100.0), 3)),
                    reason=(f"H1 Bear trend + M15 EMA{cfg.pullback_ema_period} Pullback-Reclaim SHORT "
                            f"(RSI={rsi_now:.1f}, ADX={adx_val:.1f}, Vol {vol_ratio:.2f}x)."),
                )
            st_prev = int(self._supertrend_dir[i - 1])
            st_now = int(self._supertrend_dir[i])
            st_quality = (
                cfg.supertrend_reentry_enabled
                and vol_ratio >= cfg.supertrend_min_volume_ratio
                and body_ratio >= cfg.supertrend_min_body_ratio
            )
            if st_quality and htf_bull and st_prev < 0 < st_now and curr_close > curr_open:
                sl = curr_close - cfg.atr_stop_multiplier * curr_atr
                tp = curr_close + (curr_close - sl) * cfg.risk_reward_target
                return DirectionalSignal(
                    exchange=self._exchange, symbol=self._symbol, strategy_kind=StrategyKind.DIRECTIONAL_TREND,
                    timeframe=cfg.ltf_timeframe, htf_timeframe=cfg.htf_timeframe, regime=MarketRegime.TRENDING,
                    side=PositionSide.LONG, order_type=OrderType.MARKET, entry_price=round(curr_close, 8),
                    stop_loss=round(max(1e-9, sl), 8), take_profit=round(tp, 8), atr=round(curr_atr, 8),
                    adx=adx_val, confidence_score=0.74,
                    reason=f"H1 Bull trend + M15 Supertrend re-entry LONG (ADX={adx_val:.1f}, Vol {vol_ratio:.2f}x).",
                )
            if st_quality and htf_bear and st_prev > 0 > st_now and curr_close < curr_open:
                sl = curr_close + cfg.atr_stop_multiplier * curr_atr
                tp = curr_close - (sl - curr_close) * cfg.risk_reward_target
                return DirectionalSignal(
                    exchange=self._exchange, symbol=self._symbol, strategy_kind=StrategyKind.DIRECTIONAL_TREND,
                    timeframe=cfg.ltf_timeframe, htf_timeframe=cfg.htf_timeframe, regime=MarketRegime.TRENDING,
                    side=PositionSide.SHORT, order_type=OrderType.MARKET, entry_price=round(curr_close, 8),
                    stop_loss=round(sl, 8), take_profit=round(max(1e-9, tp), 8), atr=round(curr_atr, 8),
                    adx=adx_val, confidence_score=0.74,
                    reason=f"H1 Bear trend + M15 Supertrend re-entry SHORT (ADX={adx_val:.1f}, Vol {vol_ratio:.2f}x).",
                )
            return None

        if self._kind == "scalp":
            cfg = self._cfg
            if regime != MarketRegime.TRENDING or adx_val < cfg.min_htf_adx:
                return None
            atr_pct = curr_atr / curr_close
            effective_fee = self._maker_fee if cfg.prefer_maker_orders else self._taker_fee
            round_trip_fee = max(1e-5, 2.0 * effective_fee)
            if atr_pct < max(cfg.min_atr_pct, round_trip_fee * cfg.min_atr_to_fee_multiple):
                return None
            vma = float(self._vol_ma[i])
            if math.isnan(vma) or vma <= 0.0:
                return None
            vol_ratio = curr_vol / vma
            if vol_ratio < cfg.min_volume_ratio:
                return None

            htf_fast = float(self._htf_fast[h])
            htf_fast_prev = float(self._htf_fast[max(0, h - 3)])
            htf_slow = float(self._htf_slow[h])
            use_macro = htf_idx >= cfg.htf_ema_macro + 5
            if use_macro:
                htf_macro = float(self._htf_macro[h])
                htf_bull = htf_fast > htf_slow > htf_macro and htf_fast > htf_fast_prev
                htf_bear = htf_fast < htf_slow < htf_macro and htf_fast < htf_fast_prev
            else:
                htf_bull = htf_fast > htf_slow and htf_fast > htf_fast_prev
                htf_bear = htf_fast < htf_slow and htf_fast < htf_fast_prev
            if not (htf_bull or htf_bear) or (htf_bull and trend_bias != 1) or (htf_bear and trend_bias != -1):
                return None

            ema_pb = float(self._ema_pb[i])
            rsi_val = float(self._ltf_rsi[i])
            lower_wick = (min(curr_open, curr_close) - curr_low) / bar_range
            upper_wick = (curr_high - max(curr_open, curr_close)) / bar_range
            order_type = OrderType.LIMIT_MAKER if cfg.prefer_maker_orders else OrderType.MARKET

            if (
                htf_bull
                and curr_low < ema_pb
                and curr_close > ema_pb
                and curr_close > curr_open
                and lower_wick >= cfg.min_wick_ratio
                and cfg.rsi_long_min <= rsi_val <= cfg.rsi_long_max
            ):
                sl = min(curr_low, curr_close - cfg.atr_stop_multiplier * curr_atr)
                tp = curr_close + (curr_close - sl) * cfg.risk_reward_target
                return DirectionalSignal(
                    exchange=self._exchange,
                    symbol=self._symbol,
                    strategy_kind=StrategyKind.MAKER_SCALP,
                    timeframe=cfg.ltf_timeframe,
                    htf_timeframe=cfg.htf_timeframe,
                    regime=MarketRegime.TRENDING,
                    side=PositionSide.LONG,
                    order_type=order_type,
                    entry_price=round(curr_close, 8),
                    stop_loss=round(max(1e-9, sl), 8),
                    take_profit=round(tp, 8),
                    atr=round(curr_atr, 8),
                    adx=adx_val,
                    confidence_score=0.71,
                    reason=(
                        f"M5 EMA({cfg.ema_pullback_period}) Sweep-Reclaim LONG aligned H1 Bull "
                        f"(Wick {lower_wick:.0%}, RSI={rsi_val:.1f}, Vol {vol_ratio:.2f}x)."
                    ),
                )
            if (
                htf_bear
                and curr_high > ema_pb
                and curr_close < ema_pb
                and curr_close < curr_open
                and upper_wick >= cfg.min_wick_ratio
                and cfg.rsi_short_min <= rsi_val <= cfg.rsi_short_max
            ):
                sl = max(curr_high, curr_close + cfg.atr_stop_multiplier * curr_atr)
                tp = curr_close - (sl - curr_close) * cfg.risk_reward_target
                return DirectionalSignal(
                    exchange=self._exchange,
                    symbol=self._symbol,
                    strategy_kind=StrategyKind.MAKER_SCALP,
                    timeframe=cfg.ltf_timeframe,
                    htf_timeframe=cfg.htf_timeframe,
                    regime=MarketRegime.TRENDING,
                    side=PositionSide.SHORT,
                    order_type=order_type,
                    entry_price=round(curr_close, 8),
                    stop_loss=round(sl, 8),
                    take_profit=round(max(1e-9, tp), 8),
                    atr=round(curr_atr, 8),
                    adx=adx_val,
                    confidence_score=0.71,
                    reason=(
                        f"M5 EMA({cfg.ema_pullback_period}) Sweep-Reclaim SHORT aligned H1 Bear "
                        f"(Wick {upper_wick:.0%}, RSI={rsi_val:.1f}, Vol {vol_ratio:.2f}x)."
                    ),
                )
            return None

        # MeanReversionStrategy V2
        cfg = self._cfg
        if regime != MarketRegime.RANGING or adx_val > cfg.max_adx_for_range:
            return None
        setup = self._price_action.evaluate(
            i, _trend_state, adx_val, cfg, self._exchange, self._symbol, self._taker_fee
        )
        if setup or _trend_state == "volatility_compression":
            return setup
        if (curr_atr / curr_close) < cfg.min_atr_pct:
            return None
        vma = float(self._vol_ma[i])
        if math.isnan(vma) or vma <= 0.0:
            return None
        vol_ratio = curr_vol / vma
        if vol_ratio < cfg.min_volume_ratio:
            return None

        curr_upper = float(self._bb_upper[i])
        curr_lower = float(self._bb_lower[i])
        prev_upper = float(self._bb_upper[i - 1])
        prev_lower = float(self._bb_lower[i - 1])
        if math.isnan(curr_upper) or math.isnan(curr_lower) or math.isnan(prev_upper) or math.isnan(prev_lower):
            return None

        allow_long = True
        allow_short = True
        if htf_idx >= cfg.htf_ema_macro + 5:
            e200_now = float(self._htf_macro[h])
            e200_prev = float(self._htf_macro[max(0, h - 12)])
            macro_slope = (e200_now - e200_prev) / max(1e-9, e200_prev)
            allow_long = curr_close >= e200_now * 0.985 or macro_slope > -0.004
            allow_short = curr_close <= e200_now * 1.015 or macro_slope < 0.004

        curr_rsi = float(self._ltf_rsi[i])
        prev_rsi = float(self._ltf_rsi[i - 1])
        prev_close = float(self._ltf_close[i - 1])
        prev_low = float(self._ltf_low[i - 1])
        prev_high = float(self._ltf_high[i - 1])
        lower_wick = (min(curr_open, curr_close) - curr_low) / bar_range
        upper_wick = (curr_high - max(curr_open, curr_close)) / bar_range

        if (
            allow_long
            and (curr_low < curr_lower or prev_close < prev_lower)
            and curr_close > curr_lower
            and curr_close > curr_open
            and lower_wick >= cfg.min_wick_ratio
            and min(curr_rsi, prev_rsi) <= cfg.rsi_oversold
        ):
            sl = min(min(curr_low, prev_low) - 0.8 * curr_atr, curr_close - cfg.atr_stop_multiplier * curr_atr)
            tp = curr_close + (curr_close - sl) * cfg.risk_reward_target
            return DirectionalSignal(
                exchange=self._exchange,
                symbol=self._symbol,
                strategy_kind=StrategyKind.MEAN_REVERSION,
                timeframe=cfg.ltf_timeframe,
                htf_timeframe=cfg.htf_timeframe,
                regime=MarketRegime.RANGING,
                side=PositionSide.LONG,
                order_type=OrderType.LIMIT_MAKER,
                entry_price=round(curr_close, 8),
                stop_loss=round(max(1e-9, sl), 8),
                take_profit=round(tp, 8),
                atr=round(curr_atr, 8),
                adx=adx_val,
                confidence_score=0.69,
                reason=(
                    f"Range Sweep-Reclaim LONG (H1 ADX={adx_val:.1f}): "
                    f"M15 reclaim BB({cfg.bb_period},{cfg.bb_std}) + Wick {lower_wick:.0%} + RSI={min(curr_rsi, prev_rsi):.1f}."
                ),
            )
        if (
            allow_short
            and (curr_high > curr_upper or prev_close > prev_upper)
            and curr_close < curr_upper
            and curr_close < curr_open
            and upper_wick >= cfg.min_wick_ratio
            and max(curr_rsi, prev_rsi) >= cfg.rsi_overbought
        ):
            sl = max(max(curr_high, prev_high) + 0.8 * curr_atr, curr_close + cfg.atr_stop_multiplier * curr_atr)
            tp = curr_close - (sl - curr_close) * cfg.risk_reward_target
            return DirectionalSignal(
                exchange=self._exchange,
                symbol=self._symbol,
                strategy_kind=StrategyKind.MEAN_REVERSION,
                timeframe=cfg.ltf_timeframe,
                htf_timeframe=cfg.htf_timeframe,
                regime=MarketRegime.RANGING,
                side=PositionSide.SHORT,
                order_type=OrderType.LIMIT_MAKER,
                entry_price=round(curr_close, 8),
                stop_loss=round(sl, 8),
                take_profit=round(max(1e-9, tp), 8),
                atr=round(curr_atr, 8),
                adx=adx_val,
                confidence_score=0.69,
                reason=(
                    f"Range Sweep-Reclaim SHORT (H1 ADX={adx_val:.1f}): "
                    f"M15 reclaim BB({cfg.bb_period},{cfg.bb_std}) + Wick {upper_wick:.0%} + RSI={max(curr_rsi, prev_rsi):.1f}."
                ),
            )
        return None


class BacktestEngine:
    """Strictly causal O(N) bar-close backtester with Breakeven, Delayed Trailing, and SL Cooldown."""

    def __init__(self, config: AppConfig) -> None:
        self._config = config

    def _trade_mgmt_params(self, strategy: BaseDirectionalStrategy) -> tuple:
        if strategy.strategy_kind == StrategyKind.DIRECTIONAL_TREND:
            c = self._config.strategies.directional_trend
            return (c.breakeven_trigger_r, c.trailing_trigger_r, c.atr_trailing_multiplier, c.sl_cooldown_bars, c.max_hold_bars)
        if strategy.strategy_kind == StrategyKind.MAKER_SCALP:
            c = self._config.strategies.maker_scalp
            return (c.breakeven_trigger_r, c.trailing_trigger_r, 1.8, c.sl_cooldown_bars, c.max_hold_bars)
        c = self._config.strategies.mean_reversion
        return (c.breakeven_trigger_r, c.trailing_trigger_r, 1.8, c.sl_cooldown_bars, c.max_hold_bars)

    def run_single(
        self,
        strategy: BaseDirectionalStrategy,
        candles_ltf: List[Candle],
        candles_htf: List[Candle],
        exchange: str,
        symbol: str,
        initial_capital_usd: Optional[float] = None,
        is_synthetic: bool = False,
        fee_override: Optional[tuple] = None,  # Optional (maker_fee, taker_fee) e.g. (0.0, 0.0) for MEXC Web 0%
    ) -> BacktestResult:
        capital = initial_capital_usd or self._config.risk.account.initial_paper_equity_usd
        ex_cfg = self._config.exchanges.exchanges.get(exchange) or next(
            iter(self._config.exchanges.exchanges.values())
        )
        if fee_override is not None:
            maker_fee, taker_fee = float(fee_override[0]), float(fee_override[1])
        else:
            maker_fee = ex_cfg.futures_maker_fee
            taker_fee = ex_cfg.futures_taker_fee

        slippage_rate = self._config.strategies.paper_fill_model.default_slippage_bps / 10000.0
        penetration = self._config.strategies.paper_fill_model.conservative_limit_penetration_bps / 10000.0
        risk_pct = self._config.risk.position_sizing.risk_per_trade_pct / 100.0
        max_notional = self._config.risk.position_sizing.max_notional_per_position_usd
        be_r, trail_r, trailing_mult, sl_cooldown_bars, max_hold_bars = self._trade_mgmt_params(strategy)

        df_ltf = candles_to_dataframe(candles_ltf)
        df_htf = candles_to_dataframe(candles_htf)

        equity = capital
        peak_equity = capital
        max_drawdown_pct = 0.0
        equity_curve: List[EquityPoint] = []
        trades: List[BacktestTrade] = []

        # Active simulated position state
        open_sig: Optional[DirectionalSignal] = None
        entry_price = 0.0
        entry_time = None
        entry_bar = 0
        qty = 0.0
        notional = 0.0
        entry_fee_usd = 0.0
        entry_slip_usd = 0.0
        initial_sl = 0.0
        stop_loss = 0.0
        take_profit = 0.0
        init_r = 0.0
        be_armed = False
        trail_armed = False
        cooldown_until = -1

        warmup = 60
        n_ltf = len(df_ltf)
        if n_ltf > warmup + 1:
            ltf_open = df_ltf["open"].to_numpy(dtype=float)
            ltf_high = df_ltf["high"].to_numpy(dtype=float)
            ltf_low = df_ltf["low"].to_numpy(dtype=float)
            ltf_close = df_ltf["close"].to_numpy(dtype=float)
            ltf_atr_arr = atr(df_ltf, 14).to_numpy(dtype=float)
            ltf_ts_index = pd.DatetimeIndex(df_ltf["timestamp"])
            ltf_epoch_ns = ltf_ts_index.asi8
            ltf_epoch_s = (ltf_epoch_ns // 1_000_000_000).astype(np.int64)
            ltf_py_dts = ltf_ts_index.to_pydatetime()

            htf_epoch_ns = (
                pd.DatetimeIndex(df_htf["timestamp"]).asi8
                if not df_htf.empty
                else np.array([], dtype=np.int64)
            )
            # Both feeds use candle OPEN timestamps. An H1 close is available only
            # when it is <= the current LTF decision (bar-close) timestamp.
            htf_timeframe = getattr(getattr(strategy, "_cfg", None), "htf_timeframe", "1h")
            htf_close_ns = htf_epoch_ns + timeframe_to_ms(htf_timeframe) * 1_000_000
            ltf_close_ns = ltf_epoch_ns + timeframe_to_ms(strategy.timeframe) * 1_000_000
            htf_indices = np.searchsorted(htf_close_ns, ltf_close_ns, side="right")

            fast_eval = _FastCausalEvaluator(
                strategy=strategy,
                df_ltf=df_ltf,
                df_htf=df_htf,
                exchange=exchange,
                symbol=symbol,
                maker_fee=maker_fee,
                taker_fee=taker_fee,
            )

            for i in range(warmup, n_ltf - 1):
                bar_high = float(ltf_high[i])
                bar_low = float(ltf_low[i])
                bar_close = float(ltf_close[i])
                bar_atr = float(ltf_atr_arr[i])

                # 1. Manage open position: check active SL/TP FIRST (no intrabar look-ahead!)
                if open_sig is not None:
                    exit_price: Optional[float] = None
                    exit_reason = ""
                    exit_is_maker = False

                    if open_sig.side == PositionSide.LONG:
                        if bar_low <= stop_loss:
                            exit_price = stop_loss
                            exit_reason = "trailing_stop" if trail_armed else ("breakeven_stop" if be_armed else "stop_loss")
                        elif bar_high >= take_profit:
                            exit_price = take_profit
                            exit_reason = "take_profit"
                            exit_is_maker = True
                    else:
                        if bar_high >= stop_loss:
                            exit_price = stop_loss
                            exit_reason = "trailing_stop" if trail_armed else ("breakeven_stop" if be_armed else "stop_loss")
                        elif bar_low <= take_profit:
                            exit_price = take_profit
                            exit_reason = "take_profit"
                            exit_is_maker = True

                    # Time exit or final bar close
                    if exit_price is None and (i - entry_bar >= max_hold_bars):
                        exit_price = bar_close
                        exit_reason = "time_exit"
                    elif exit_price is None and i == n_ltf - 2:
                        exit_price = bar_close
                        exit_reason = "end_of_test"

                    if exit_price is not None:
                        exit_fee_rate = maker_fee if exit_is_maker else taker_fee
                        exit_slip_rate = 0.0 if exit_is_maker else slippage_rate
                        if open_sig.side == PositionSide.LONG:
                            eff_exit = exit_price * (1.0 - exit_slip_rate)
                            gross_pnl = (eff_exit - entry_price) * qty
                        else:
                            eff_exit = exit_price * (1.0 + exit_slip_rate)
                            gross_pnl = (entry_price - eff_exit) * qty

                        exit_notional = eff_exit * qty
                        exit_fee_usd = exit_notional * exit_fee_rate
                        exit_slip_usd = abs(exit_price - eff_exit) * qty
                        total_fee = entry_fee_usd + exit_fee_usd
                        total_slip = entry_slip_usd + exit_slip_usd
                        net_pnl = gross_pnl - total_fee
                        equity += net_pnl

                        trades.append(
                            BacktestTrade(
                                trade_id=len(trades) + 1,
                                strategy_kind=open_sig.strategy_kind,
                                timeframe=open_sig.timeframe,
                                side=open_sig.side,
                                entry_time=entry_time,
                                exit_time=ltf_py_dts[i],
                                entry_price=round(entry_price, 8),
                                exit_price=round(eff_exit, 8),
                                stop_loss=round(initial_sl, 8),
                                take_profit=round(take_profit, 8),
                                order_type=open_sig.order_type.value,
                                entry_reason=open_sig.reason,
                                quantity=round(qty, 8),
                                notional_usd=round(notional, 2),
                                gross_pnl_usd=round(gross_pnl, 4),
                                fee_usd=round(total_fee, 4),
                                slippage_usd=round(total_slip, 4),
                                net_pnl_usd=round(net_pnl, 4),
                                return_pct=round((net_pnl / max(1.0, notional)) * 100.0, 4),
                                exit_reason=exit_reason,
                            )
                        )
                        if net_pnl < 0.0 and exit_reason == "stop_loss":
                            cooldown_until = i + sl_cooldown_bars
                        open_sig = None
                    elif init_r > 0.0:
                        # Update Breakeven & Delayed Trailing Stop ONLY AFTER surviving current bar's SL
                        fee_buf = maker_fee + taker_fee + 0.0005
                        if open_sig.side == PositionSide.LONG:
                            fav_r = (bar_high - entry_price) / init_r
                            if fav_r >= be_r:
                                be_px = entry_price * (1.0 + fee_buf)
                                if be_px > stop_loss:
                                    stop_loss = be_px
                                    be_armed = True
                            if fav_r >= trail_r and bar_atr > 0.0:
                                trail = bar_high - trailing_mult * bar_atr
                                if trail > stop_loss:
                                    stop_loss = trail
                                    trail_armed = True
                        else:
                            fav_r = (entry_price - bar_low) / init_r
                            if fav_r >= be_r:
                                be_px = entry_price * (1.0 - fee_buf)
                                if be_px < stop_loss:
                                    stop_loss = be_px
                                    be_armed = True
                            if fav_r >= trail_r and bar_atr > 0.0:
                                trail = bar_low + trailing_mult * bar_atr
                                if trail < stop_loss:
                                    stop_loss = trail
                                    trail_armed = True

                # Mark open exposure to the bar close, including paid entry fees.
                marked_equity = equity
                if open_sig is not None:
                    sign = 1.0 if open_sig.side == PositionSide.LONG else -1.0
                    marked_equity += sign * (bar_close - entry_price) * qty - entry_fee_usd
                if marked_equity > peak_equity:
                    peak_equity = marked_equity
                dd_pct = ((peak_equity - marked_equity) / peak_equity) * 100.0 if peak_equity > 0.0 else 0.0
                if dd_pct > max_drawdown_pct:
                    max_drawdown_pct = dd_pct
                equity_curve.append(
                    EquityPoint(
                        timestamp=int(ltf_epoch_s[i]),
                        equity=round(marked_equity, 2),
                    )
                )

                # 2. Evaluate new signal strictly using causal history (with SL cooldown protection)
                if open_sig is not None or i < cooldown_until or equity <= capital * 0.2 or i == n_ltf - 2:
                    continue

                htf_idx = int(htf_indices[i])
                if htf_idx < 60:
                    continue

                if fast_eval.is_supported:
                    sig = fast_eval.evaluate_at(i, htf_idx)
                else:
                    df_htf_slice = df_htf.iloc[:htf_idx]
                    df_ltf_slice = df_ltf.iloc[max(0, i - 110) : i + 1]
                    sig = strategy.evaluate_latest(
                        df_ltf=df_ltf_slice,
                        df_htf=df_htf_slice,
                        exchange=exchange,
                        symbol=symbol,
                        maker_fee_rate=maker_fee,
                        taker_fee_rate=taker_fee,
                    )
                if sig is None:
                    continue

                # Causal fill on NEXT bar open (or conservative limit penetration on next bar)
                next_open = float(ltf_open[i + 1])
                next_high = float(ltf_high[i + 1])
                next_low = float(ltf_low[i + 1])

                if sig.order_type == OrderType.LIMIT_MAKER:
                    if sig.side == PositionSide.LONG:
                        limit_px = min(sig.entry_price, next_open)
                        if next_low > limit_px * (1.0 - penetration):
                            continue
                        eff_entry = limit_px
                    else:
                        limit_px = max(sig.entry_price, next_open)
                        if next_high < limit_px * (1.0 + penetration):
                            continue
                        eff_entry = limit_px
                    ent_fee_rate = maker_fee
                    ent_slip = 0.0
                else:
                    if sig.side == PositionSide.LONG:
                        eff_entry = next_open * (1.0 + slippage_rate)
                    else:
                        eff_entry = next_open * (1.0 - slippage_rate)
                    ent_fee_rate = taker_fee
                    ent_slip = abs(eff_entry - next_open)

                r_dist = (eff_entry - sig.stop_loss) if sig.side == PositionSide.LONG else (sig.stop_loss - eff_entry)
                if r_dist <= 0.0:
                    continue
                stop_dist_pct = r_dist / eff_entry
                if stop_dist_pct <= 0.0015 or stop_dist_pct > 0.08:
                    continue

                risk_usd = equity * risk_pct
                notional = min(risk_usd / stop_dist_pct, max_notional, equity * 3.0)
                if notional < 20.0:
                    continue

                qty = notional / eff_entry
                entry_price = eff_entry
                entry_time = ltf_py_dts[i + 1]
                entry_bar = i + 1
                entry_fee_usd = notional * ent_fee_rate
                entry_slip_usd = ent_slip * qty
                initial_sl = sig.stop_loss
                stop_loss = sig.stop_loss
                take_profit = sig.take_profit
                init_r = r_dist
                be_armed = False
                trail_armed = False
                open_sig = sig

        metrics = self._compute_metrics(
            strategy_kind=strategy.strategy_kind,
            timeframe=strategy.timeframe,
            initial_capital=capital,
            final_equity=equity,
            max_drawdown_pct=max_drawdown_pct,
            trades=trades,
        )

        # Evenly downsample long equity curves (e.g. 1 year = 35k-105k points) for crisp chart rendering
        if len(equity_curve) > 360:
            sample_idx = np.unique(np.linspace(0, len(equity_curve) - 1, 360, dtype=int))
            sampled_equity = [equity_curve[int(k)] for k in sample_idx]
        else:
            sampled_equity = equity_curve

        # Compact OHLC candles for TradingView Lightweight Charts rendering (last 220 bars)
        chart_candles: List[Dict[str, float]] = [
            {
                "time": int(row["timestamp"].timestamp()),
                "open": float(row["open"]),
                "high": float(row["high"]),
                "low": float(row["low"]),
                "close": float(row["close"]),
            }
            for _, row in df_ltf.tail(220).iterrows()
        ]

        return BacktestResult(
            exchange=exchange,
            symbol=symbol,
            strategy_kind=strategy.strategy_kind,
            timeframe=strategy.timeframe,
            initial_capital_usd=capital,
            is_synthetic_data=is_synthetic,
            metrics=metrics,
            equity_curve=sampled_equity,
            candles=chart_candles,
            trades=trades[-500:],
        )

    def run_comparison(
        self,
        exchange: str,
        symbol: str,
        candles_1h: List[Candle],
        candles_15m: List[Candle],
        candles_5m: List[Candle],
        initial_capital_usd: Optional[float] = None,
        is_synthetic: bool = False,
        fee_override: Optional[tuple] = None,
    ) -> BacktestComparisonReport:
        """Benchmark V2 H1+M15 Trend vs M5 Maker Scalp vs M15 Mean Reversion head-to-head."""
        regime_cfg = self._config.strategies.regime_detector
        trend_strat = DirectionalTrendStrategy(self._config.strategies.directional_trend, regime_cfg)
        scalp_strat = MakerScalpStrategy(self._config.strategies.maker_scalp, regime_cfg)
        range_strat = MeanReversionStrategy(self._config.strategies.mean_reversion, regime_cfg)

        res_trend = self.run_single(
            trend_strat, candles_15m, candles_1h, exchange, symbol, initial_capital_usd, is_synthetic, fee_override
        )
        res_scalp = self.run_single(
            scalp_strat, candles_5m, candles_1h, exchange, symbol, initial_capital_usd, is_synthetic, fee_override
        )
        res_range = self.run_single(
            range_strat, candles_15m, candles_1h, exchange, symbol, initial_capital_usd, is_synthetic, fee_override
        )

        results = [res_trend, res_scalp, res_range]
        best = max(results, key=lambda r: (r.metrics.net_pnl_usd, r.metrics.profit_factor))
        verdict = (
            f"Best net risk-adjusted performer on {symbol} ({exchange.upper()}): "
            f"{best.strategy_kind.value} [{best.timeframe}] with Net PnL "
            f"${best.metrics.net_pnl_usd:+,.2f} ({best.metrics.net_return_pct:+.2f}%), "
            f"Profit Factor {best.metrics.profit_factor:.2f}, Max DD {best.metrics.max_drawdown_pct:.2f}%, "
            f"Total Fees ${best.metrics.total_fees_usd:.2f}."
        )
        return BacktestComparisonReport(
            symbol=symbol,
            exchange=exchange,
            is_synthetic_data=is_synthetic,
            results=results,
            verdict=verdict,
        )

    @staticmethod
    def _compute_metrics(
        strategy_kind: StrategyKind,
        timeframe: str,
        initial_capital: float,
        final_equity: float,
        max_drawdown_pct: float,
        trades: List[BacktestTrade],
    ) -> BacktestMetrics:
        total = len(trades)
        wins = [t for t in trades if t.net_pnl_usd > 0.0]
        losses = [t for t in trades if t.net_pnl_usd <= 0.0]
        gross_profit = sum(t.net_pnl_usd for t in wins)
        gross_loss = abs(sum(t.net_pnl_usd for t in losses))
        net_pnl = final_equity - initial_capital
        total_fees = sum(t.fee_usd for t in trades)
        total_slip = sum(t.slippage_usd for t in trades)

        pf = (gross_profit / gross_loss) if gross_loss > 1e-6 else (gross_profit if gross_profit > 0 else 0.0)
        win_rate = (len(wins) / total * 100.0) if total > 0 else 0.0
        avg_pnl = (net_pnl / total) if total > 0 else 0.0
        returns = [t.return_pct for t in trades]
        if len(returns) >= 2:
            mean_r = float(np.mean(returns))
            std_r = float(np.std(returns, ddof=1))
            sharpe = (mean_r / std_r) * math.sqrt(len(returns)) if std_r > 1e-9 else 0.0
        else:
            sharpe = 0.0

        gross_abs = sum(abs(t.gross_pnl_usd) for t in trades)
        fee_drag = (total_fees / gross_abs * 100.0) if gross_abs > 1e-6 else 0.0

        return BacktestMetrics(
            strategy_kind=strategy_kind,
            timeframe=timeframe,
            total_trades=total,
            winning_trades=len(wins),
            losing_trades=len(losses),
            win_rate_pct=round(win_rate, 2),
            net_pnl_usd=round(net_pnl, 2),
            net_return_pct=round((net_pnl / initial_capital) * 100.0, 2) if initial_capital > 0 else 0.0,
            gross_profit_usd=round(gross_profit, 2),
            gross_loss_usd=round(gross_loss, 2),
            profit_factor=round(min(99.9, pf), 2),
            max_drawdown_pct=round(max_drawdown_pct, 2),
            sharpe_ratio=round(sharpe, 2),
            total_fees_usd=round(total_fees, 2),
            total_slippage_usd=round(total_slip, 2),
            avg_trade_pnl_usd=round(avg_pnl, 2),
            fee_drag_pct=round(fee_drag, 2),
        )
