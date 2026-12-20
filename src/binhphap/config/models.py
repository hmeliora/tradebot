"""Strongly-typed configuration models loaded from YAML and environment."""

from __future__ import annotations

from typing import Dict, List

from pydantic import BaseModel, Field


class ExchangeFeeConfig(BaseModel):
    enabled: bool = True
    ccxt_id: str
    supports_spot: bool = True
    supports_futures: bool = True
    unified_margin: bool = False
    semi_auto_web_zero_fee: bool = False
    enforce_futures_fee_floor: bool = False
    default_funding_interval_hours: int = Field(default=8, ge=1, le=24)
    spot_maker_fee: float = Field(ge=0.0, le=0.05)
    spot_taker_fee: float = Field(ge=0.0, le=0.05)
    futures_maker_fee: float = Field(ge=0.0, le=0.05)
    futures_taker_fee: float = Field(ge=0.0, le=0.05)
    rate_limit_ms: int = Field(default=120, ge=10)
    notes: str = ""


class WatchlistConfig(BaseModel):
    arbitrage_symbols: List[str] = Field(default_factory=list)
    directional_symbols: List[str] = Field(default_factory=list)


class DynamicUniverseConfig(BaseModel):
    """V3.2 2-Stage Dynamic Universe Scanner configuration (500+ pairs -> filtered Top-N)."""

    enabled: bool = True
    refresh_interval_seconds: int = Field(default=360, ge=60, le=3600)
    directional_entry_volume_usd: float = Field(default=100_000_000.0, ge=1_000_000.0)
    directional_exit_volume_usd: float = Field(default=75_000_000.0, ge=500_000.0)
    min_hold_minutes: int = Field(default=30, ge=5, le=240)
    arbitrage_min_futures_volume_usd: float = Field(default=25_000_000.0, ge=1_000_000.0)
    arbitrage_min_spot_volume_usd: float = Field(default=5_000_000.0, ge=500_000.0)
    max_24h_abs_change_pct_for_arb: float = Field(default=35.0, ge=5.0, le=200.0)
    max_arbitrage_symbols: int = Field(default=18, ge=4, le=40)
    max_directional_symbols: int = Field(default=24, ge=4, le=60)
    apr_ranking_cap_pct: float = Field(default=250.0, ge=50.0, le=1000.0)
    real_liquidity_venues: List[str] = Field(default_factory=lambda: ["binance", "bybit", "okx"])
    pinned_symbols: List[str] = Field(default_factory=lambda: ["BTC/USDT", "ETH/USDT", "SOL/USDT"])


class ExchangesConfig(BaseModel):
    exchanges: Dict[str, ExchangeFeeConfig]
    watchlist: WatchlistConfig
    dynamic_universe: DynamicUniverseConfig = Field(default_factory=DynamicUniverseConfig)


class AccountRiskConfig(BaseModel):
    initial_paper_equity_usd: float = Field(default=10000.0, gt=0.0)
    default_notional_per_trade_usd: float = Field(default=500.0, gt=0.0)


class PositionSizingConfig(BaseModel):
    risk_per_trade_pct: float = Field(default=1.0, gt=0.0, le=10.0)
    max_notional_per_position_usd: float = Field(default=2000.0, gt=0.0)
    max_total_exposure_usd: float = Field(default=6000.0, gt=0.0)


class LeverageConfig(BaseModel):
    arbitrage_max_leverage: float = Field(default=3.0, ge=1.0, le=5.0)
    directional_max_leverage: float = Field(default=5.0, ge=1.0, le=20.0)
    scalp_max_leverage: float = Field(default=3.0, ge=1.0, le=10.0)


class DrawdownConfig(BaseModel):
    daily_max_loss_pct: float = Field(default=3.0, gt=0.0, le=25.0)
    max_concurrent_positions: int = Field(default=4, ge=1, le=20)
    hard_stop_loss_required: bool = True
    stoploss_guard_consecutive_limit: int = Field(default=2, ge=1, le=10)
    stoploss_guard_cooldown_minutes: int = Field(default=120, ge=5, le=1440)


class EmergencyDefenseConfig(BaseModel):
    liquidation_distance_alert_pct: float = Field(default=20.0, gt=1.0, le=50.0)
    max_spread_anomaly_pct: float = Field(default=5.0, gt=0.5, le=50.0)
    min_24h_volume_usd: float = Field(default=5000000.0, ge=0.0)
    max_orderbook_slippage_bps: float = Field(default=35.0, gt=0.0)
    max_payback_cycles: float = Field(default=4.0, gt=0.0)
    min_annualized_funding_apr_pct: float = Field(default=18.0, ge=0.0)
    min_cross_spread_net_edge_pct: float = Field(default=0.25, ge=0.0)


class DrawdownTiersConfig(BaseModel):
    """V3.3 4-Tier High-Water-Mark Drawdown throttle (GREEN / YELLOW / ORANGE / RED)."""

    yellow_dd_pct: float = Field(default=3.1, gt=0.5, le=20.0)
    yellow_size_scale: float = Field(default=0.70, gt=0.1, le=1.0)
    yellow_leverage_scale: float = Field(default=0.75, gt=0.2, le=1.0)
    orange_dd_pct: float = Field(default=7.1, gt=1.0, le=30.0)
    orange_satellite_cap_scale: float = Field(default=0.50, gt=0.1, le=1.0)
    orange_block_new_directional: bool = True
    red_dd_pct: float = Field(default=12.0, gt=2.0, le=50.0)


class CapitalAllocationConfig(BaseModel):
    """V3.3 Core 60% (Arbitrage Yield) / Satellite 40% (Directional/Scalp/Range) Risk Budget."""

    core_arb_max_exposure_pct: float = Field(default=60.0, gt=10.0, le=100.0)
    satellite_dir_max_exposure_pct: float = Field(default=40.0, gt=5.0, le=100.0)


class RiskConfig(BaseModel):
    account: AccountRiskConfig
    position_sizing: PositionSizingConfig
    leverage: LeverageConfig
    drawdown_and_limits: DrawdownConfig
    emergency_and_defenses: EmergencyDefenseConfig
    drawdown_tiers: DrawdownTiersConfig = Field(default_factory=DrawdownTiersConfig)
    capital_allocation: CapitalAllocationConfig = Field(default_factory=CapitalAllocationConfig)


class ArbitrageTiersConfig(BaseModel):
    tier1_same_exchange_uta: bool = True
    tier2_hybrid_mexc_spot: bool = True
    tier3_cross_exchange_futures: bool = True


class ArbitrageStrategyConfig(BaseModel):
    enabled: bool = True
    tiers: ArbitrageTiersConfig = Field(default_factory=ArbitrageTiersConfig)
    prefer_maker_entry: bool = True
    semi_auto_mexc_futures_threshold_apr_pct: float = 45.0
    funding_stability_lookback_periods: int = 6
    min_funding_stability_score: float = 0.55


class RegimeDetectorConfig(BaseModel):
    adx_period: int = 14
    adx_trending_threshold: float = 23.0
    adx_strong_trend_threshold: float = 30.0
    adx_ranging_threshold: float = 18.0
    atr_period: int = 14
    compression_atr_pct: float = 0.45
    high_volatility_atr_pct: float = 2.5


class DirectionalTrendConfig(BaseModel):
    retest_enabled: bool = True
    flag_enabled: bool = True
    donchian_max_extension_atr: float = Field(default=3.0, gt=0)
    cost_buffer_bps: float = Field(default=5.0, ge=0)
    enabled: bool = True
    htf_timeframe: str = "1h"
    ltf_timeframe: str = "15m"
    htf_ema_fast: int = 21
    htf_ema_slow: int = 55
    htf_ema_macro: int = 200
    ltf_donchian_period: int = 48
    pullback_enabled: bool = True
    pullback_ema_period: int = 21
    pullback_rsi_period: int = 14
    pullback_rsi_long_min: float = 42.0
    pullback_rsi_long_max: float = 68.0
    pullback_rsi_short_min: float = 32.0
    pullback_rsi_short_max: float = 58.0
    pullback_max_ema_distance_atr: float = 0.35
    pullback_min_volume_ratio: float = 1.0
    pullback_min_body_ratio: float = 0.35
    supertrend_period: int = 10
    supertrend_multiplier: float = 3.0
    supertrend_reentry_enabled: bool = True
    supertrend_min_volume_ratio: float = 1.1
    supertrend_min_body_ratio: float = 0.35
    volume_ma_period: int = 20
    min_volume_ratio: float = 1.4
    min_body_ratio: float = 0.50
    min_htf_adx: float = 22.0
    atr_stop_multiplier: float = 2.5
    atr_trailing_multiplier: float = 2.0
    risk_reward_target: float = 3.2
    breakeven_trigger_r: float = 1.2
    trailing_trigger_r: float = 1.8
    sl_cooldown_bars: int = 8
    max_hold_bars: int = 192


class MakerScalpConfig(BaseModel):
    enabled: bool = True
    htf_timeframe: str = "1h"
    ltf_timeframe: str = "5m"
    htf_ema_fast: int = 21
    htf_ema_slow: int = 55
    htf_ema_macro: int = 200
    ema_pullback_period: int = 21
    rsi_period: int = 14
    rsi_long_min: float = 38.0
    rsi_long_max: float = 58.0
    rsi_short_min: float = 42.0
    rsi_short_max: float = 62.0
    min_htf_adx: float = 24.0
    min_atr_pct: float = 0.0025
    min_atr_to_fee_multiple: float = 4.0
    min_volume_ratio: float = 1.1
    min_wick_ratio: float = 0.30
    atr_stop_multiplier: float = 2.0
    atr_target_multiplier: float = 5.0
    risk_reward_target: float = 2.5
    breakeven_trigger_r: float = 1.2
    trailing_trigger_r: float = 2.0
    sl_cooldown_bars: int = 8
    max_hold_bars: int = 144
    prefer_maker_orders: bool = True


class MeanReversionConfig(BaseModel):
    sfp_enabled: bool = True
    squeeze_enabled: bool = True
    fakeout_enabled: bool = True
    squeeze_width_atr: float = Field(default=3.0, gt=0)
    squeeze_volume_ratio: float = Field(default=1.5, gt=0)
    squeeze_rr: float = Field(default=2.2, gt=0)
    cost_buffer_bps: float = Field(default=5.0, ge=0)
    enabled: bool = True
    htf_timeframe: str = "1h"
    ltf_timeframe: str = "15m"
    htf_ema_macro: int = 200
    bb_period: int = 20
    bb_std: float = 2.3
    rsi_period: int = 14
    rsi_oversold: float = 28.0
    rsi_overbought: float = 72.0
    min_atr_pct: float = 0.0028
    min_volume_ratio: float = 1.25
    min_wick_ratio: float = 0.30
    atr_stop_multiplier: float = 1.8
    risk_reward_target: float = 2.2
    breakeven_trigger_r: float = 1.3
    trailing_trigger_r: float = 2.0
    sl_cooldown_bars: int = 6
    max_hold_bars: int = 144
    max_adx_for_range: float = 20.0


class PaperFillModelConfig(BaseModel):
    conservative_limit_penetration_bps: float = 2.0
    default_slippage_bps: float = 5.0
    funding_accrual_enabled: bool = True


class StrategiesConfig(BaseModel):
    arbitrage_v2: ArbitrageStrategyConfig
    regime_detector: RegimeDetectorConfig
    directional_trend: DirectionalTrendConfig
    maker_scalp: MakerScalpConfig
    mean_reversion: MeanReversionConfig
    paper_fill_model: PaperFillModelConfig
