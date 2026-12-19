"""Tests for Smart Arbitrage V2 3-tier scanner and Backtest comparison (M15 Trend vs M5 Scalp vs Range)."""

from __future__ import annotations

from datetime import datetime, timezone

from binhphap.config.settings import AppConfig
from binhphap.core.enums import ArbTier, DefenseSeverity, StrategyKind
from binhphap.exchanges.synthetic_provider import (
    generate_synthetic_ohlcv,
    generate_synthetic_venue_snapshots,
)
from binhphap.execution.backtest_engine import BacktestEngine
from binhphap.strategies.arbitrage_v2 import SmartArbitrageV2Engine


def test_arbitrage_v2_covers_all_3_tiers_and_blocks_anomaly() -> None:
    cfg = AppConfig.load()
    engine = SmartArbitrageV2Engine(cfg)
    now = datetime(2026, 12, 19, 12, 0, tzinfo=timezone.utc)
    snapshots = generate_synthetic_venue_snapshots(
        symbols=["SOL/USDT", "SUI/USDT", "WIF/USDT", "PEPE/USDT"],
        exchanges=["mexc", "bybit", "binance", "okx"],
        now=now,
    )
    opps = engine.scan(snapshots, notional_usd=500.0, now=now)
    assert len(opps) > 0

    tiers_found = {o.tier for o in opps}
    assert ArbTier.TIER1_SAME_EXCHANGE_UTA in tiers_found
    assert ArbTier.TIER2_HYBRID_MEXC_SPOT in tiers_found
    assert ArbTier.TIER3_CROSS_FUTURES in tiers_found

    # SUI high MEXC futures funding should recommend Semi-Auto 0%-fee Web execution
    semi_auto_opps = [o for o in opps if o.symbol == "SUI/USDT" and o.semi_auto_recommended]
    assert len(semi_auto_opps) >= 1
    assert all(not o.auto_executable for o in semi_auto_opps)

    # PEPE deliberate >5% anomaly must trigger RED_ALERT and disable auto_executable
    pepe_alerts = [o for o in opps if o.symbol == "PEPE/USDT" and o.overall_severity == DefenseSeverity.RED_ALERT]
    assert len(pepe_alerts) >= 1
    assert all(not o.auto_executable for o in pepe_alerts)


def test_backtest_comparison_runs_all_three_strategies_with_fee_accounting() -> None:
    cfg = AppConfig.load()
    bt = BacktestEngine(cfg)
    end = datetime(2026, 12, 19, 12, 0, tzinfo=timezone.utc)
    c1h = generate_synthetic_ohlcv("BTC/USDT", "1h", limit=240, end_time=end)
    c15m = generate_synthetic_ohlcv("BTC/USDT", "15m", limit=480, end_time=end)
    c5m = generate_synthetic_ohlcv("BTC/USDT", "5m", limit=680, end_time=end)

    report = bt.run_comparison(
        exchange="bybit",
        symbol="BTC/USDT",
        candles_1h=c1h,
        candles_15m=c15m,
        candles_5m=c5m,
        initial_capital_usd=10000.0,
        is_synthetic=True,
    )
    kinds = [r.strategy_kind for r in report.results]
    assert kinds == [
        StrategyKind.DIRECTIONAL_TREND,
        StrategyKind.MAKER_SCALP,
        StrategyKind.MEAN_REVERSION,
    ]
    assert report.verdict
    for res in report.results:
        assert len(res.equity_curve) > 50
        assert len(res.candles) > 50
        assert res.metrics.total_fees_usd >= 0.0
