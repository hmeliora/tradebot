"""Unit & edge-case tests for all 5 Binh Phap V2 defense layers."""

from __future__ import annotations

from datetime import datetime, timezone

from binhphap.config.models import EmergencyDefenseConfig
from binhphap.core.domain import (
    ArbitrageLegSpec,
    FundingSnapshot,
    OrderBookLevel,
    OrderBookSnapshot,
    PaperLeg,
    PaperPosition,
)
from binhphap.core.enums import (
    DefenseSeverity,
    MarketType,
    OrderSide,
    OrderType,
    PositionSide,
    StrategyKind,
)
from binhphap.defenses.anomaly_guard import evaluate_spread_anomaly_defense
from binhphap.defenses.funding_normalizer import normalize_funding
from binhphap.defenses.legging_guard import (
    build_maker_taker_execution_plan,
    estimate_liquidation_price,
    evaluate_emergency_close_trigger,
)
from binhphap.defenses.orderbook_vwap import estimate_vwap_execution, evaluate_liquidity_defense
from binhphap.defenses.payback_analyzer import analyze_funding_payback


def test_layer1_vwap_multi_level_and_thin_book_rejection() -> None:
    book = OrderBookSnapshot(
        exchange="bybit",
        symbol="SOL/USDT",
        market_type=MarketType.FUTURES,
        asks=[
            OrderBookLevel(price=100.0, amount=3.0),   # $300
            OrderBookLevel(price=100.5, amount=2.0),   # $201
            OrderBookLevel(price=101.0, amount=10.0),  # $1010
        ],
        bids=[
            OrderBookLevel(price=99.9, amount=5.0),
            OrderBookLevel(price=99.5, amount=10.0),
        ],
    )
    est = estimate_vwap_execution(book, OrderSide.BUY, notional_usd=500.0)
    assert est.sufficient_depth is True
    assert est.levels_consumed == 2
    assert est.vwap_price > 100.0
    assert est.slippage_bps > 0.0

    # Thin book test: requesting $5000 exceeds total ask liquidity
    thin_est = estimate_vwap_execution(book, OrderSide.BUY, notional_usd=5000.0)
    assert thin_est.sufficient_depth is False
    res = evaluate_liquidity_defense(thin_est, volume_24h_usd=20_000_000.0, defense_cfg=EmergencyDefenseConfig(), leg_label="LONG")
    assert res.passed is False
    assert res.severity == DefenseSeverity.BLOCKED

    # Low 24h volume rejection
    vol_res = evaluate_liquidity_defense(est, volume_24h_usd=1_000_000.0, defense_cfg=EmergencyDefenseConfig(), leg_label="LONG")
    assert vol_res.passed is False
    assert vol_res.severity == DefenseSeverity.BLOCKED


def test_layer2_funding_normalization_across_intervals() -> None:
    now = datetime(2026, 12, 19, 10, 0, tzinfo=timezone.utc)
    snap_8h = FundingSnapshot(
        exchange="bybit",
        symbol="SOL/USDT",
        funding_rate=0.0003,
        interval_hours=8,
        historical_rates=[0.00028, 0.00029, 0.00031, 0.00030],
    )
    snap_1h = FundingSnapshot(
        exchange="hyperliquid",
        symbol="SOL/USDT",
        funding_rate=0.0001,
        interval_hours=1,
        historical_rates=[0.0001, -0.0002, 0.00015, -0.0001],
    )
    m8 = normalize_funding(snap_8h, now=now)
    m1 = normalize_funding(snap_1h, now=now)

    assert m8.periods_per_day == 3.0
    assert abs(m8.daily_yield_pct - 0.09) < 1e-4
    assert m1.periods_per_day == 24.0
    assert abs(m1.daily_yield_pct - 0.24) < 1e-4
    # Stable funding must score much higher than sign-flipping funding
    assert m8.stability_score > m1.stability_score


def test_layer3_legging_plan_and_emergency_close_trigger() -> None:
    mexc_spot_leg = ArbitrageLegSpec(
        exchange="mexc",
        symbol="SUI/USDT",
        market_type=MarketType.SPOT,
        side=OrderSide.BUY,
        order_type=OrderType.LIMIT_MAKER,
        vwap_price=4.0,
        quantity=125.0,
        notional_usd=500.0,
        fee_rate=0.0,
        slippage_bps=3.0,
        leverage=1.0,
    )
    bybit_short_leg = ArbitrageLegSpec(
        exchange="bybit",
        symbol="SUI/USDT",
        market_type=MarketType.FUTURES,
        side=OrderSide.SELL,
        order_type=OrderType.LIMIT_MAKER,
        vwap_price=4.01,
        quantity=124.68,
        notional_usd=500.0,
        fee_rate=0.0002,
        slippage_bps=2.0,
        leverage=2.0,
    )
    plan = build_maker_taker_execution_plan(mexc_spot_leg, bybit_short_leg)
    assert plan.primary_leg.exchange == "mexc"
    assert plan.hedge_leg.exchange == "bybit"

    # Short at 100 with 3x leverage -> liq price ~ 132.83
    liq = estimate_liquidation_price(OrderSide.SELL, 100.0, leverage=3.0, market_type=MarketType.FUTURES)
    assert liq is not None and 130.0 < liq < 135.0

    pos = PaperPosition(
        ticket_id="tkt_test",
        strategy_kind=StrategyKind.ARBITRAGE_FUNDING,
        symbol="SUI/USDT",
        side=PositionSide.DELTA_NEUTRAL,
        legs=[
            PaperLeg(
                exchange="mexc",
                symbol="SUI/USDT",
                market_type=MarketType.SPOT,
                side=OrderSide.BUY,
                order_type=OrderType.LIMIT_MAKER,
                entry_price=100.0,
                current_price=114.0,
                quantity=5.0,
                notional_usd=500.0,
                leverage=1.0,
                liquidation_price=None,
            ),
            PaperLeg(
                exchange="bybit",
                symbol="SUI/USDT",
                market_type=MarketType.FUTURES,
                side=OrderSide.SELL,
                order_type=OrderType.LIMIT_MAKER,
                entry_price=100.0,
                current_price=114.0,  # ~16.5% away from ~132.83 liq -> triggers <= 20% guard!
                quantity=5.0,
                notional_usd=500.0,
                leverage=3.0,
                liquidation_price=liq,
            ),
        ],
    )
    should_close, dist, reason = evaluate_emergency_close_trigger(pos, alert_distance_pct=20.0)
    assert should_close is True
    assert dist is not None and dist <= 20.0
    assert "EMERGENCY CLOSE" in reason


def test_layer4_anomaly_guard_blocks_above_5_percent() -> None:
    normal = evaluate_spread_anomaly_defense(1.25, max_spread_anomaly_pct=5.0)
    assert normal.passed is True
    assert normal.severity == DefenseSeverity.PASS

    anomaly = evaluate_spread_anomaly_defense(6.4, max_spread_anomaly_pct=5.0)
    assert anomaly.passed is False
    assert anomaly.severity == DefenseSeverity.RED_ALERT


def test_layer5_payback_mexc_spot_hybrid_vs_expensive_futures() -> None:
    # Hybrid MEXC Spot (0%) + Bybit Futures Maker (0.02%) -> 0.04% round-trip fee
    hybrid = analyze_funding_payback(
        long_fee_rate=0.0,
        short_fee_rate=0.0002,
        long_slippage_bps=1.0,
        short_slippage_bps=1.0,
        funding_diff_daily_pct=0.15,  # 0.05% per 8h cycle
        periods_per_day=3.0,
        max_payback_cycles=4.0,
        min_net_apr_pct=18.0,
    )
    assert abs(hybrid.round_trip_fee_pct - 0.04) < 1e-4
    assert hybrid.is_viable is True
    assert hybrid.payback_cycles <= 2.0

    # High MEXC Futures API Taker both sides (0.08% + 0.08% = 0.32% round trip) fails on small funding
    expensive = analyze_funding_payback(
        long_fee_rate=0.0008,
        short_fee_rate=0.0008,
        long_slippage_bps=4.0,
        short_slippage_bps=4.0,
        funding_diff_daily_pct=0.09,  # 0.03% per 8h cycle
        periods_per_day=3.0,
        max_payback_cycles=4.0,
        min_net_apr_pct=18.0,
    )
    assert expensive.is_viable is False
    assert expensive.payback_cycles > 10.0
