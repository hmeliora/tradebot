"""Multi-timeframe trend playbook with phase-specific breakout, pullback, and re-entry setups."""

from __future__ import annotations

from typing import Optional

import pandas as pd

from binhphap.config.models import DirectionalTrendConfig, RegimeDetectorConfig
from binhphap.core.domain import DirectionalSignal
from binhphap.core.enums import MarketRegime, OrderType, PositionSide, StrategyKind
from binhphap.strategies.price_action import PriceAction
from binhphap.strategies.base import BaseDirectionalStrategy, atr, ema, rsi, supertrend_direction
from binhphap.strategies.regime import detect_market_regime


class DirectionalTrendStrategy(BaseDirectionalStrategy):
    """H1 Macro EMA(21/55/200) + ADX trend filter with M15 wide 12h Donchian(48) strong-body breakout."""

    def __init__(self, cfg: DirectionalTrendConfig, regime_cfg: RegimeDetectorConfig) -> None:
        self._cfg = cfg
        self._regime_cfg = regime_cfg

    @property
    def strategy_kind(self) -> StrategyKind:
        return StrategyKind.DIRECTIONAL_TREND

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
        min_ltf = max(cfg.ltf_donchian_period, cfg.volume_ma_period, cfg.pullback_ema_period, cfg.pullback_rsi_period, 25) + 5
        min_htf = max(cfg.htf_ema_slow, cfg.htf_ema_macro) + 5
        if not cfg.enabled or len(df_ltf) < min_ltf or len(df_htf) < min_htf:
            return None

        regime_snap = detect_market_regime(df_htf, self._regime_cfg)
        if regime_snap.regime != MarketRegime.TRENDING or regime_snap.adx_value < cfg.min_htf_adx:
            return None

        htf_close = df_htf["close"]
        htf_fast = float(ema(htf_close, cfg.htf_ema_fast).iloc[-1])
        htf_slow = float(ema(htf_close, cfg.htf_ema_slow).iloc[-1])
        use_macro = len(df_htf) >= cfg.htf_ema_macro + 5
        if use_macro:
            htf_macro = float(ema(htf_close, cfg.htf_ema_macro).iloc[-1])
            htf_bull = htf_fast > htf_slow > htf_macro
            htf_bear = htf_fast < htf_slow < htf_macro
        else:
            htf_bull = htf_fast > htf_slow
            htf_bear = htf_fast < htf_slow

        if not (htf_bull or htf_bear) or (htf_bull and regime_snap.trend_bias != 1) or (htf_bear and regime_snap.trend_bias != -1):
            return None

        curr_open = float(df_ltf["open"].iloc[-1])
        curr_high = float(df_ltf["high"].iloc[-1])
        curr_low = float(df_ltf["low"].iloc[-1])
        curr_close = float(df_ltf["close"].iloc[-1])
        curr_vol = float(df_ltf["volume"].iloc[-1])
        volatility = atr(df_ltf, 14).to_numpy(dtype=float)
        curr_atr = float(volatility[-1])
        setup = PriceAction.prepare(df_ltf, volatility).evaluate(
            len(df_ltf)-1, regime_snap.trend_state, regime_snap.adx_value, cfg, exchange, symbol, taker_fee_rate
        )
        if setup:
            return setup

        if curr_atr <= 0.0 or curr_close <= 0.0:
            return None

        donchian_high = float(df_ltf["high"].iloc[-cfg.ltf_donchian_period - 1 : -1].max())
        donchian_low = float(df_ltf["low"].iloc[-cfg.ltf_donchian_period - 1 : -1].min())
        vol_ma = float(df_ltf["volume"].iloc[-cfg.volume_ma_period - 1 : -1].mean())
        vol_ratio = (curr_vol / vol_ma) if vol_ma > 0.0 else 0.0
        bar_range = max(1e-9, curr_high - curr_low)
        body_ratio = abs(curr_close - curr_open) / bar_range

        pullback_ema = ema(df_ltf["close"], cfg.pullback_ema_period)
        ema_now = float(pullback_ema.iloc[-1])
        extension_ok = abs(curr_close - ema_now) <= cfg.donchian_max_extension_atr * curr_atr
        macro_tag = f">{cfg.htf_ema_macro}" if use_macro else ""
        if (
            regime_snap.trend_strength == "strong" and extension_ok
            and vol_ratio >= cfg.min_volume_ratio and body_ratio >= cfg.min_body_ratio
            and htf_bull and curr_close > donchian_high and curr_close > curr_open
        ):
            sl = curr_close - cfg.atr_stop_multiplier * curr_atr
            tp = curr_close + (curr_close - sl) * cfg.risk_reward_target
            return DirectionalSignal(
                exchange=exchange,
                symbol=symbol,
                strategy_kind=StrategyKind.DIRECTIONAL_TREND,
                timeframe=cfg.ltf_timeframe,
                htf_timeframe=cfg.htf_timeframe,
                regime=regime_snap.regime if regime_snap.regime != MarketRegime.UNKNOWN else MarketRegime.TRENDING,
                side=PositionSide.LONG,
                order_type=OrderType.MARKET,
                entry_price=round(curr_close, 8),
                stop_loss=round(max(1e-9, sl), 8),
                take_profit=round(tp, 8),
                atr=round(curr_atr, 8),
                adx=regime_snap.adx_value,
                confidence_score=min(0.95, round(0.68 + min(0.22, (regime_snap.adx_value - 22.0) / 80.0), 3)),
                reason=(
                    f"H1 Bull EMA({cfg.htf_ema_fast}>{cfg.htf_ema_slow}{macro_tag}) ADX={regime_snap.adx_value:.1f} "
                    f"+ M15 Donchian({cfg.ltf_donchian_period}) breakout (Body {body_ratio:.0%}, Vol {vol_ratio:.2f}x)."
                ),
            )

        if (
            regime_snap.trend_strength == "strong" and extension_ok
            and vol_ratio >= cfg.min_volume_ratio and body_ratio >= cfg.min_body_ratio
            and htf_bear and curr_close < donchian_low and curr_close < curr_open
        ):
            sl = curr_close + cfg.atr_stop_multiplier * curr_atr
            tp = curr_close - (sl - curr_close) * cfg.risk_reward_target
            return DirectionalSignal(
                exchange=exchange,
                symbol=symbol,
                strategy_kind=StrategyKind.DIRECTIONAL_TREND,
                timeframe=cfg.ltf_timeframe,
                htf_timeframe=cfg.htf_timeframe,
                regime=regime_snap.regime if regime_snap.regime != MarketRegime.UNKNOWN else MarketRegime.TRENDING,
                side=PositionSide.SHORT,
                order_type=OrderType.MARKET,
                entry_price=round(curr_close, 8),
                stop_loss=round(sl, 8),
                take_profit=round(max(1e-9, tp), 8),
                atr=round(curr_atr, 8),
                adx=regime_snap.adx_value,
                confidence_score=min(0.95, round(0.68 + min(0.22, (regime_snap.adx_value - 22.0) / 80.0), 3)),
                reason=(
                    f"H1 Bear EMA({cfg.htf_ema_fast}<{cfg.htf_ema_slow}{macro_tag}) ADX={regime_snap.adx_value:.1f} "
                    f"+ M15 Donchian({cfg.ltf_donchian_period}) breakdown (Body {body_ratio:.0%}, Vol {vol_ratio:.2f}x)."
                ),
            )

        # New trend-pullback setup: after an established H1 trend, enter when M15
        # retests and reclaims EMA, with RSI and candle confirmation. This complements
        # the Donchian breakout entry while sharing the same regime and risk controls.
        ema_prev = float(pullback_ema.iloc[-2])
        rsi_now = float(rsi(df_ltf["close"], cfg.pullback_rsi_period).iloc[-1])
        pullback_quality = (
            regime_snap.trend_strength == "developing"
            and cfg.pullback_enabled
            and vol_ratio >= cfg.pullback_min_volume_ratio
            and body_ratio >= cfg.pullback_min_body_ratio
            and abs(curr_close - ema_now) <= curr_atr * cfg.pullback_max_ema_distance_atr
        )

        if (
            pullback_quality and htf_bull and curr_low <= ema_now + curr_atr * cfg.pullback_max_ema_distance_atr
            and float(df_ltf["close"].iloc[-2]) <= ema_prev and curr_close > ema_now and curr_close > curr_open
            and cfg.pullback_rsi_long_min <= rsi_now <= cfg.pullback_rsi_long_max
        ):
            sl = min(curr_low - 0.15 * curr_atr, curr_close - cfg.atr_stop_multiplier * curr_atr)
            tp = curr_close + (curr_close - sl) * cfg.risk_reward_target
            return DirectionalSignal(
                exchange=exchange, symbol=symbol, strategy_kind=StrategyKind.DIRECTIONAL_TREND,
                timeframe=cfg.ltf_timeframe, htf_timeframe=cfg.htf_timeframe, regime=MarketRegime.TRENDING,
                side=PositionSide.LONG, order_type=OrderType.MARKET, entry_price=round(curr_close, 8),
                stop_loss=round(max(1e-9, sl), 8), take_profit=round(tp, 8), atr=round(curr_atr, 8),
                adx=regime_snap.adx_value,
                confidence_score=min(0.91, round(0.70 + min(0.16, (regime_snap.adx_value - 22.0) / 100.0), 3)),
                reason=(f"H1 Bull trend + M15 EMA{cfg.pullback_ema_period} Pullback-Reclaim LONG "
                        f"(RSI={rsi_now:.1f}, ADX={regime_snap.adx_value:.1f}, Vol {vol_ratio:.2f}x)."),
            )

        if (
            pullback_quality and htf_bear and curr_high >= ema_now - curr_atr * cfg.pullback_max_ema_distance_atr
            and float(df_ltf["close"].iloc[-2]) >= ema_prev and curr_close < ema_now and curr_close < curr_open
            and cfg.pullback_rsi_short_min <= rsi_now <= cfg.pullback_rsi_short_max
        ):
            sl = max(curr_high + 0.15 * curr_atr, curr_close + cfg.atr_stop_multiplier * curr_atr)
            tp = curr_close - (sl - curr_close) * cfg.risk_reward_target
            return DirectionalSignal(
                exchange=exchange, symbol=symbol, strategy_kind=StrategyKind.DIRECTIONAL_TREND,
                timeframe=cfg.ltf_timeframe, htf_timeframe=cfg.htf_timeframe, regime=MarketRegime.TRENDING,
                side=PositionSide.SHORT, order_type=OrderType.MARKET, entry_price=round(curr_close, 8),
                stop_loss=round(sl, 8), take_profit=round(max(1e-9, tp), 8), atr=round(curr_atr, 8),
                adx=regime_snap.adx_value,
                confidence_score=min(0.91, round(0.70 + min(0.16, (regime_snap.adx_value - 22.0) / 100.0), 3)),
                reason=(f"H1 Bear trend + M15 EMA{cfg.pullback_ema_period} Pullback-Reclaim SHORT "
                        f"(RSI={rsi_now:.1f}, ADX={regime_snap.adx_value:.1f}, Vol {vol_ratio:.2f}x)."),
            )

        # A local Supertrend flip can rejoin the macro trend after a counter-move.
        st_dir = supertrend_direction(df_ltf, cfg.supertrend_period, cfg.supertrend_multiplier)
        st_now = int(st_dir.iloc[-1])
        st_prev = int(st_dir.iloc[-2])
        st_quality = (
            cfg.supertrend_reentry_enabled
            and vol_ratio >= cfg.supertrend_min_volume_ratio
            and body_ratio >= cfg.supertrend_min_body_ratio
        )
        if st_quality and htf_bull and st_prev < 0 < st_now and curr_close > curr_open:
            sl = curr_close - cfg.atr_stop_multiplier * curr_atr
            tp = curr_close + (curr_close - sl) * cfg.risk_reward_target
            return DirectionalSignal(
                exchange=exchange, symbol=symbol, strategy_kind=StrategyKind.DIRECTIONAL_TREND,
                timeframe=cfg.ltf_timeframe, htf_timeframe=cfg.htf_timeframe, regime=MarketRegime.TRENDING,
                side=PositionSide.LONG, order_type=OrderType.MARKET, entry_price=round(curr_close, 8),
                stop_loss=round(max(1e-9, sl), 8), take_profit=round(tp, 8), atr=round(curr_atr, 8),
                adx=regime_snap.adx_value, confidence_score=0.74,
                reason=(f"H1 Bull trend + M15 Supertrend re-entry LONG "
                        f"(ADX={regime_snap.adx_value:.1f}, Vol {vol_ratio:.2f}x)."),
            )
        if st_quality and htf_bear and st_prev > 0 > st_now and curr_close < curr_open:
            sl = curr_close + cfg.atr_stop_multiplier * curr_atr
            tp = curr_close - (sl - curr_close) * cfg.risk_reward_target
            return DirectionalSignal(
                exchange=exchange, symbol=symbol, strategy_kind=StrategyKind.DIRECTIONAL_TREND,
                timeframe=cfg.ltf_timeframe, htf_timeframe=cfg.htf_timeframe, regime=MarketRegime.TRENDING,
                side=PositionSide.SHORT, order_type=OrderType.MARKET, entry_price=round(curr_close, 8),
                stop_loss=round(sl, 8), take_profit=round(max(1e-9, tp), 8), atr=round(curr_atr, 8),
                adx=regime_snap.adx_value, confidence_score=0.74,
                reason=(f"H1 Bear trend + M15 Supertrend re-entry SHORT "
                        f"(ADX={regime_snap.adx_value:.1f}, Vol {vol_ratio:.2f}x)."),
            )

        return None
