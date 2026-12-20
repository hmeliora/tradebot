"""Mũi 2B (V2): M5 Trend-Aligned Liquidity Sweep & EMA21 Reclaim Maker Scalp."""

from __future__ import annotations

from typing import Optional

import pandas as pd

from binhphap.config.models import MakerScalpConfig, RegimeDetectorConfig
from binhphap.core.domain import DirectionalSignal
from binhphap.core.enums import MarketRegime, OrderType, PositionSide, StrategyKind
from binhphap.strategies.base import BaseDirectionalStrategy, atr, ema, rsi
from binhphap.strategies.regime import detect_market_regime


class MakerScalpStrategy(BaseDirectionalStrategy):
    """M5 EMA21 wick-reclaim Maker scalp strictly aligned with H1 EMA(21/55/200) + ADX + ATR volatility."""

    def __init__(self, cfg: MakerScalpConfig, regime_cfg: RegimeDetectorConfig) -> None:
        self._cfg = cfg
        self._regime_cfg = regime_cfg

    @property
    def strategy_kind(self) -> StrategyKind:
        return StrategyKind.MAKER_SCALP

    @property
    def timeframe(self) -> str:
        return self._cfg.ltf_timeframe

    def evaluate_latest(
        self,
        df_ltf: pd.DataFrame,
        df_htf: pd.DataFrame,
        exchange: str,
        symbol: str,
        maker_fee_rate: float,
        taker_fee_rate: float,
    ) -> Optional[DirectionalSignal]:
        cfg = self._cfg
        min_ltf = max(cfg.ema_pullback_period, cfg.rsi_period, 25) + 5
        min_htf = max(cfg.htf_ema_slow, cfg.htf_ema_macro) + 5
        if not cfg.enabled or len(df_ltf) < min_ltf or len(df_htf) < min_htf:
            return None

        regime_snap = detect_market_regime(df_htf, self._regime_cfg)
        if regime_snap.regime != MarketRegime.TRENDING or regime_snap.adx_value < cfg.min_htf_adx:
            return None

        htf_close = df_htf["close"]
        htf_fast_s = ema(htf_close, cfg.htf_ema_fast)
        htf_slow_s = ema(htf_close, cfg.htf_ema_slow)
        htf_fast = float(htf_fast_s.iloc[-1])
        htf_fast_prev = float(htf_fast_s.iloc[-4]) if len(htf_fast_s) >= 4 else float(htf_fast_s.iloc[0])
        htf_slow = float(htf_slow_s.iloc[-1])

        use_macro = len(df_htf) >= cfg.htf_ema_macro + 5
        if use_macro:
            htf_macro = float(ema(htf_close, cfg.htf_ema_macro).iloc[-1])
            htf_bull = htf_fast > htf_slow > htf_macro and htf_fast > htf_fast_prev
            htf_bear = htf_fast < htf_slow < htf_macro and htf_fast < htf_fast_prev
        else:
            htf_bull = htf_fast > htf_slow and htf_fast > htf_fast_prev
            htf_bear = htf_fast < htf_slow and htf_fast < htf_fast_prev

        if not (htf_bull or htf_bear) or (htf_bull and regime_snap.trend_bias != 1) or (htf_bear and regime_snap.trend_bias != -1):
            return None

        curr_open = float(df_ltf["open"].iloc[-1])
        curr_high = float(df_ltf["high"].iloc[-1])
        curr_low = float(df_ltf["low"].iloc[-1])
        curr_close = float(df_ltf["close"].iloc[-1])
        curr_vol = float(df_ltf["volume"].iloc[-1])
        curr_atr = float(atr(df_ltf, 14).iloc[-1])
        if curr_close <= 0.0 or curr_atr <= 0.0:
            return None

        # Volatility & fee-multiple gate
        atr_pct = curr_atr / curr_close
        effective_fee = maker_fee_rate if cfg.prefer_maker_orders else taker_fee_rate
        round_trip_fee = max(1e-5, 2.0 * effective_fee)
        if atr_pct < max(cfg.min_atr_pct, round_trip_fee * cfg.min_atr_to_fee_multiple):
            return None

        vol_ma = float(df_ltf["volume"].iloc[-21:-1].mean())
        vol_ratio = (curr_vol / vol_ma) if vol_ma > 0.0 else 0.0
        if vol_ratio < cfg.min_volume_ratio:
            return None

        ema_pb = float(ema(df_ltf["close"], cfg.ema_pullback_period).iloc[-1])
        rsi_val = float(rsi(df_ltf["close"], cfg.rsi_period).iloc[-1])
        bar_range = max(1e-9, curr_high - curr_low)
        lower_wick = (min(curr_open, curr_close) - curr_low) / bar_range
        upper_wick = (curr_high - max(curr_open, curr_close)) / bar_range
        order_type = OrderType.LIMIT_MAKER if cfg.prefer_maker_orders else OrderType.MARKET

        # Long sweep below EMA21 + bullish reclaim close with strong rejection wick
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
                exchange=exchange,
                symbol=symbol,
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
                adx=regime_snap.adx_value,
                confidence_score=0.71,
                reason=(
                    f"M5 EMA({cfg.ema_pullback_period}) Sweep-Reclaim LONG aligned H1 Bull "
                    f"(Wick {lower_wick:.0%}, RSI={rsi_val:.1f}, Vol {vol_ratio:.2f}x)."
                ),
            )

        # Short sweep above EMA21 + bearish reclaim close with strong rejection wick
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
                exchange=exchange,
                symbol=symbol,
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
                adx=regime_snap.adx_value,
                confidence_score=0.71,
                reason=(
                    f"M5 EMA({cfg.ema_pullback_period}) Sweep-Reclaim SHORT aligned H1 Bear "
                    f"(Wick {upper_wick:.0%}, RSI={rsi_val:.1f}, Vol {vol_ratio:.2f}x)."
                ),
            )

        return None
