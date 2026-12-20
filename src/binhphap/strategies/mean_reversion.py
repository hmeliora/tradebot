"""Mũi 2C (V2): M15 Low-ADX Bollinger Sweep & Reclaim Mean Reversion Strategy."""

from __future__ import annotations

from typing import Optional

import pandas as pd

from binhphap.config.models import MeanReversionConfig, RegimeDetectorConfig
from binhphap.core.domain import DirectionalSignal
from binhphap.core.enums import MarketRegime, OrderType, PositionSide, StrategyKind
from binhphap.strategies.price_action import PriceAction
from binhphap.strategies.base import BaseDirectionalStrategy, atr, bollinger_bands, ema, rsi
from binhphap.strategies.regime import detect_market_regime


class MeanReversionStrategy(BaseDirectionalStrategy):
    """Sideways sweep-reclaim complement: requires low H1 ADX, macro EMA200 guard, wick rejection & close back inside BB."""

    def __init__(self, cfg: MeanReversionConfig, regime_cfg: RegimeDetectorConfig) -> None:
        self._cfg = cfg
        self._regime_cfg = regime_cfg

    @property
    def strategy_kind(self) -> StrategyKind:
        return StrategyKind.MEAN_REVERSION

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
        min_ltf = max(cfg.bb_period, cfg.rsi_period, 25) + 5
        if not cfg.enabled or len(df_ltf) < min_ltf or len(df_htf) < max(60, cfg.htf_ema_macro + 5):
            return None

        regime_snap = detect_market_regime(df_htf, self._regime_cfg)
        if regime_snap.regime != MarketRegime.RANGING or regime_snap.adx_value > cfg.max_adx_for_range:
            return None

        curr_open = float(df_ltf["open"].iloc[-1])
        curr_high = float(df_ltf["high"].iloc[-1])
        curr_low = float(df_ltf["low"].iloc[-1])
        curr_close = float(df_ltf["close"].iloc[-1])
        prev_close = float(df_ltf["close"].iloc[-2])
        prev_low = float(df_ltf["low"].iloc[-2])
        prev_high = float(df_ltf["high"].iloc[-2])
        curr_vol = float(df_ltf["volume"].iloc[-1])
        volatility = atr(df_ltf, 14).to_numpy(dtype=float)
        curr_atr = float(volatility[-1])
        setup = PriceAction.prepare(df_ltf, volatility).evaluate(
            len(df_ltf)-1, regime_snap.trend_state, regime_snap.adx_value, cfg, exchange, symbol, taker_fee_rate
        )
        if setup or regime_snap.trend_state == "volatility_compression":
            return setup
        if curr_close <= 0.0 or curr_atr <= 0.0 or (curr_atr / curr_close) < cfg.min_atr_pct:
            return None

        vol_ma = float(df_ltf["volume"].iloc[-21:-1].mean())
        vol_ratio = (curr_vol / vol_ma) if vol_ma > 0.0 else 0.0
        if vol_ratio < cfg.min_volume_ratio:
            return None

        upper, _, lower = bollinger_bands(df_ltf["close"], cfg.bb_period, cfg.bb_std)
        rsi_s = rsi(df_ltf["close"], cfg.rsi_period)
        curr_upper = float(upper.iloc[-1])
        curr_lower = float(lower.iloc[-1])
        prev_upper = float(upper.iloc[-2])
        prev_lower = float(lower.iloc[-2])
        curr_rsi = float(rsi_s.iloc[-1])
        prev_rsi = float(rsi_s.iloc[-2])
        if pd.isna(curr_upper) or pd.isna(curr_lower) or pd.isna(prev_upper) or pd.isna(prev_lower):
            return None

        # Macro EMA200 guard: avoid fading aggressively against a steep macro trend
        allow_long = True
        allow_short = True
        if len(df_htf) >= cfg.htf_ema_macro + 5:
            htf_e200_s = ema(df_htf["close"], cfg.htf_ema_macro)
            e200_now = float(htf_e200_s.iloc[-1])
            e200_prev = float(htf_e200_s.iloc[-13])
            macro_slope = (e200_now - e200_prev) / max(1e-9, e200_prev)
            allow_long = curr_close >= e200_now * 0.985 or macro_slope > -0.004
            allow_short = curr_close <= e200_now * 1.015 or macro_slope < 0.004

        bar_range = max(1e-9, curr_high - curr_low)
        lower_wick = (min(curr_open, curr_close) - curr_low) / bar_range
        upper_wick = (curr_high - max(curr_open, curr_close)) / bar_range

        # Oversold Liquidity Sweep below lower BB + bullish close back inside BB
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
                exchange=exchange,
                symbol=symbol,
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
                adx=regime_snap.adx_value,
                confidence_score=0.69,
                reason=(
                    f"Range Sweep-Reclaim LONG (H1 ADX={regime_snap.adx_value:.1f}): "
                    f"M15 reclaim BB({cfg.bb_period},{cfg.bb_std}) + Wick {lower_wick:.0%} + RSI={min(curr_rsi, prev_rsi):.1f}."
                ),
            )

        # Overbought Liquidity Sweep above upper BB + bearish close back inside BB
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
                exchange=exchange,
                symbol=symbol,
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
                adx=regime_snap.adx_value,
                confidence_score=0.69,
                reason=(
                    f"Range Sweep-Reclaim SHORT (H1 ADX={regime_snap.adx_value:.1f}): "
                    f"M15 reclaim BB({cfg.bb_period},{cfg.bb_std}) + Wick {upper_wick:.0%} + RSI={max(curr_rsi, prev_rsi):.1f}."
                ),
            )

        return None
