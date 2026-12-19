"""Isolated unit tests for Binh Phap V3.3 Đợt 2B Learning additions.

Covers:
- Zero RuntimeWarning on all-NaN feature columns in EpisodicKNNMemory
- ADWIN Hoeffding/Bernstein drift detection & LearningGate retrain flag/ack
- Counter-Factual Shadow Evaluator (Triple-Barrier SL-before-TP & live ticker batch)
Strictly in-memory; NEVER touches data/binhphap.db.
"""

from __future__ import annotations

import warnings
from datetime import datetime, timedelta, timezone

import pytest

from binhphap.core.domain import Candle
from binhphap.core.enums import MarketRegime, StrategyKind
from binhphap.learning import (
    ADWINDetector,
    EpisodicKNNMemory,
    LearningGate,
    TradeTelemetryRecord,
    evaluate_shadow_batch_with_tickers,
    evaluate_shadow_record_with_candles,
)


def test_knn_all_nan_column_emits_zero_warnings() -> None:
    knn = EpisodicKNNMemory(min_pool_size=10, k_neighbors=5, min_matched_neighbors=4)
    now = datetime(2026, 5, 1, 12, 0, tzinfo=timezone.utc)

    # Historical records deliberately omit 'btc_15m_zscore' (all-NaN column)
    for i in range(12):
        knn.add_record(
            TradeTelemetryRecord(
                source="live",
                strategy_kind=StrategyKind.DIRECTIONAL_TREND,
                symbol="BTC/USDT",
                status="closed",
                closed_at=now - timedelta(hours=i + 1),
                utility_score=1.0,
                features={"adx": 28.0 + i * 0.2, "atr_pct": 0.6, "rr_ratio": 2.1},
            )
        )

    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        res = knn.query(
            StrategyKind.DIRECTIONAL_TREND,
            {"adx": 29.0, "atr_pct": 0.6, "rr_ratio": 2.1, "btc_15m_zscore": 1.2},
            now=now,
        )
    runtime_warnings = [w for w in caught if issubclass(w.category, RuntimeWarning)]
    assert len(runtime_warnings) == 0
    assert res.triggered is False


def test_adwin_detects_regime_shift_and_ignores_small_n() -> None:
    adwin = ADWINDetector(delta=0.002, min_total_samples=100, min_subwindow=30)

    # First 60 low-error points (< 100) must NOT trigger
    for _ in range(60):
        assert adwin.update(0.10) is False
    assert adwin.drift_count == 0

    # Inject sharp shift to high-error regime (0.85) over next 55 points
    triggered = False
    for _ in range(55):
        if adwin.update(0.85):
            triggered = True

    assert triggered is True
    assert adwin.drift_count >= 1
    assert adwin.retrain_recommended is True
    assert adwin.status().last_drift_delta > 0.3

    restored = ADWINDetector.from_json(adwin.to_json())
    assert restored.drift_count == adwin.drift_count
    assert restored.retrain_recommended is True
    restored.acknowledge_retrain()
    assert restored.retrain_recommended is False


def test_shadow_evaluator_triple_barrier_sl_before_tp_and_batch_tickers() -> None:
    t0 = datetime(2026, 5, 1, 10, 0, tzinfo=timezone.utc)
    blocked_long = TradeTelemetryRecord(
        source="shadow",
        strategy_kind=StrategyKind.DIRECTIONAL_TREND,
        symbol="SOL/USDT",
        regime=MarketRegime.TRENDING,
        status="shadow_blocked",
        opened_at=t0,
        entry_price=100.0,
        notional_usd=500.0,
        features={"stop_distance_pct": 1.0, "rr_ratio": 2.0},
    )

    # Same-bar hit of BOTH SL (99.0) and TP (102.0) -> conservative rule hits SL first!
    volatile_bar = Candle(
        timestamp=t0 + timedelta(minutes=15),
        open=100.0,
        high=103.0,
        low=98.5,
        close=102.5,
        volume=500.0,
    )
    res_sl = evaluate_shadow_record_with_candles(
        blocked_long, [volatile_bar], side="LONG", stop_loss=99.0, take_profit=102.0, horizon_bars=6
    )
    assert res_sl is not None
    assert res_sl.status == "closed"
    assert res_sl.label_win == 0
    assert "saved_loss_stop_loss" in res_sl.exit_reason

    # Clean TP hit -> missed_win
    win_bar = Candle(
        timestamp=t0 + timedelta(minutes=15),
        open=100.0,
        high=102.5,
        low=99.6,
        close=102.2,
        volume=300.0,
    )
    res_tp = evaluate_shadow_record_with_candles(
        blocked_long, [win_bar], side="LONG", stop_loss=99.0, take_profit=102.0, horizon_bars=6
    )
    assert res_tp is not None
    assert res_tp.label_win == 1
    assert "missed_win_take_profit" in res_tp.exit_reason

    # Horizon not elapsed and no barrier hit -> remains pending (None)
    quiet_bar = Candle(
        timestamp=t0 + timedelta(minutes=15),
        open=100.0,
        high=100.4,
        low=99.7,
        close=100.2,
        volume=100.0,
    )
    assert (
        evaluate_shadow_record_with_candles(
            blocked_long, [quiet_bar], side="LONG", stop_loss=99.0, take_profit=102.0, horizon_bars=6
        )
        is None
    )

    # Batch evaluation with live ticker prices
    now = t0 + timedelta(minutes=90)
    rec_young = blocked_long.model_copy(update={"telemetry_id": "tel_young", "opened_at": now - timedelta(minutes=10)})
    rec_saved = blocked_long.model_copy(update={"telemetry_id": "tel_saved", "symbol": "BTC/USDT"})
    rec_missed = blocked_long.model_copy(update={"telemetry_id": "tel_missed", "symbol": "ETH/USDT"})

    resolved, report = evaluate_shadow_batch_with_tickers(
        [rec_young, rec_saved, rec_missed],
        current_prices_by_symbol={"SOL/USDT": 100.0, "BTC/USDT": 98.0, "ETH/USDT": 103.0},
        min_age_minutes=60.0,
        now=now,
    )
    assert len(resolved) == 2
    assert report.pending_count == 1
    assert report.saved_losses_count == 1
    assert report.missed_wins_count == 1
    assert report.filter_precision_pct == pytest.approx(50.0, abs=1e-2)


def test_learning_gate_adwin_flag_and_retrain_ack() -> None:
    gate = LearningGate(mode="observe")
    start = datetime(2026, 4, 1, 0, 0, tzinfo=timezone.utc)

    for i in range(60):
        gate.on_trade_closed(
            TradeTelemetryRecord(
                source="paper",
                strategy_kind=StrategyKind.DIRECTIONAL_TREND,
                symbol="BTC/USDT",
                regime=MarketRegime.TRENDING,
                status="closed",
                opened_at=start + timedelta(hours=i),
                closed_at=start + timedelta(hours=i, minutes=30),
                net_pnl_usd=20.0,
                notional_usd=500.0,
                risk_budget_usd=10.0,
                utility_score=2.0,
                label_win=1,
                features={"adx": 35.0, "atr_pct": 0.6},
            )
        )
    for i in range(60):
        gate.on_trade_closed(
            TradeTelemetryRecord(
                source="paper",
                strategy_kind=StrategyKind.DIRECTIONAL_TREND,
                symbol="BTC/USDT",
                regime=MarketRegime.TRENDING,
                status="closed",
                opened_at=start + timedelta(hours=60 + i),
                closed_at=start + timedelta(hours=60 + i, minutes=30),
                net_pnl_usd=-20.0,
                notional_usd=500.0,
                risk_budget_usd=10.0,
                utility_score=-2.0,
                label_win=0,
                features={"adx": 16.0, "atr_pct": 1.9},
            )
        )

    assert gate.get_summary().adwin_retrain_recommended["directional"] is True
    gate.retrain_meta_models()
    assert gate.get_summary().adwin_retrain_recommended["directional"] is False
