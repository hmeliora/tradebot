"""Isolated unit tests for Binh Phap V3.3 (Đợt 2A) Learning Core.

Covers regime_math (Garman-Klass, OU Half-Life, Vol-Managed), Episodic k-NN Memory,
Pure-NumPy Meta-Labeler (Platt scaling, 0.6/0.4 blending, Lopez de Prado sizing, Counter-Factual),
Deflated Sharpe Ratio (DSR) + Monte Carlo P95 MaxDD, and unified LearningGate V3.3.
Strictly uses memory / tmp_path; NEVER touches data/binhphap.db.
"""

from __future__ import annotations

import math
from datetime import datetime, timedelta, timezone
from typing import List

import numpy as np
import pytest

from binhphap.core.domain import DirectionalSignal
from binhphap.core.enums import MarketRegime, OrderType, PositionSide, StrategyKind
from binhphap.learning import (
    EpisodicKNNMemory,
    LearningGate,
    MetaLabeler,
    TradeTelemetryRecord,
    WalkForwardReport,
    compare_champion_vs_challenger,
    compute_deflated_sharpe_ratio,
    compute_monte_carlo_p95_drawdown,
    garman_klass_volatility,
    lopez_de_prado_size_multiplier,
    ou_half_life,
    vol_managed_size_multiplier,
)


def test_regime_math_garman_klass_ou_half_life_and_vol_scaling() -> None:
    # Garman-Klass captures wide intraday wicks even when close == open
    tight_o = [100.0] * 20
    tight_h = [100.2] * 20
    tight_l = [99.8] * 20
    tight_c = [100.0] * 20

    wide_h = [102.0] * 20
    wide_l = [98.0] * 20
    gk_tight = garman_klass_volatility(tight_o, tight_h, tight_l, tight_c)
    gk_wide = garman_klass_volatility(tight_o, wide_h, wide_l, tight_c)
    assert gk_wide > gk_tight > 0.0

    # OU Half-Life: mean-reverting AR(1) series returns finite half-life & True
    rng = np.random.default_rng(7)
    x = 0.0
    mr_prices: List[float] = []
    for _ in range(120):
        x = 0.75 * x + float(rng.normal(0.0, 0.005))
        mr_prices.append(100.0 * math.exp(x))
    hl_mr, is_mr = ou_half_life(mr_prices, max_half_life_bars=48.0)
    assert hl_mr is not None and hl_mr > 0.0 and is_mr is True

    # Trending exponential price series MUST NOT be flagged as mean-reverting
    trend_prices = [100.0 * (1.008 ** i) for i in range(80)]
    hl_tr, is_tr = ou_half_life(trend_prices, max_half_life_bars=48.0)
    assert hl_tr is None and is_tr is False

    # Barroso Vol-Managed scaling: <= 1.0 always, >= 0.25 floor
    assert vol_managed_size_multiplier(0.40, target_vol_pct=0.65) == 1.0
    assert vol_managed_size_multiplier(1.30, target_vol_pct=0.65) == pytest.approx(0.50, abs=1e-4)
    assert vol_managed_size_multiplier(10.0, target_vol_pct=0.65) == 0.25


def test_episodic_knn_soft_caution_time_decay_and_never_veto() -> None:
    knn = EpisodicKNNMemory(min_pool_size=40, k_neighbors=5, min_matched_neighbors=4)
    now = datetime(2026, 4, 1, 12, 0, tzinfo=timezone.utc)

    # Cold start (< 40) never triggers
    assert knn.query(StrategyKind.ARBITRAGE_FUNDING, {"net_apr_pct": 50.0, "obi": 0.1}, now=now).triggered is False

    # Add 36 healthy records far from the toxic spike cluster
    for i in range(36):
        knn.add_record(
            TradeTelemetryRecord(
                source="live",
                strategy_kind=StrategyKind.ARBITRAGE_FUNDING,
                symbol="SOL/USDT",
                status="closed",
                closed_at=now - timedelta(days=2),
                utility_score=1.4,
                features={
                    "net_apr_pct": 35.0 + (i % 5),
                    "spread_pct": 0.12,
                    "payback_cycles": 1.2,
                    "stability_score": 0.85,
                    "obi": 0.10,
                    "funding_spike_zscore": 0.3,
                    "btc_15m_zscore": 0.2,
                },
            )
        )

    # Add 6 recent failure records in a distinct toxic 2-sigma + BTC pump cluster
    for i in range(6):
        knn.add_record(
            TradeTelemetryRecord(
                source="live",
                strategy_kind=StrategyKind.ARBITRAGE_FUNDING,
                symbol="WIF/USDT",
                status="closed",
                closed_at=now - timedelta(hours=6 + i),
                utility_score=-1.8,
                features={
                    "net_apr_pct": 180.0 + i,
                    "spread_pct": 2.1,
                    "payback_cycles": 3.8,
                    "stability_score": 0.35,
                    "obi": -0.75,
                    "funding_spike_zscore": 3.2,
                    "btc_15m_zscore": 2.9,
                },
            )
        )

    # Query inside toxic cluster -> soft 0.50x CAUTION_REDUCE (NEVER Hard Veto / 0.0!)
    res_bad = knn.query(
        StrategyKind.ARBITRAGE_FUNDING,
        {
            "net_apr_pct": 182.0,
            "spread_pct": 2.05,
            "payback_cycles": 3.7,
            "stability_score": 0.36,
            "obi": -0.72,
            "funding_spike_zscore": 3.1,
            "btc_15m_zscore": 2.8,
        },
        now=now,
    )
    assert res_bad.triggered is True
    assert res_bad.action == "CAUTION_REDUCE"
    assert res_bad.size_multiplier == 0.50
    assert res_bad.matched_neighbors >= 4


def test_meta_labeler_platt_blending_lopez_sizing_and_counterfactual() -> None:
    # Edge clamping prevents division-by-zero in Lopez de Prado z-score
    m_low, blk_low = lopez_de_prado_size_multiplier(0.01, allow_hard_block=False)
    m_mid, blk_mid = lopez_de_prado_size_multiplier(0.55)
    m_high, blk_high = lopez_de_prado_size_multiplier(0.99)
    assert blk_low is True and m_low == 0.25
    assert blk_mid is False and blk_high is False
    assert 0.35 <= m_mid < m_high <= 1.0

    # Build 72 chronologically ordered separable records
    start = datetime(2026, 1, 1, 0, 0, tzinfo=timezone.utc)
    records: List[TradeTelemetryRecord] = []
    for i in range(72):
        is_good = (i % 2 == 0)
        records.append(
            TradeTelemetryRecord(
                source="paper",
                strategy_kind=StrategyKind.DIRECTIONAL_TREND,
                symbol="BTC/USDT",
                regime=MarketRegime.TRENDING,
                status="closed",
                opened_at=start + timedelta(hours=i * 2),
                closed_at=start + timedelta(hours=i * 2 + 1),
                net_pnl_usd=18.0 if is_good else -10.0,
                label_win=1 if is_good else 0,
                utility_score=1.8 if is_good else -1.0,
                features={
                    "adx": 34.0 + (i % 4) if is_good else 14.0 + (i % 3),
                    "atr_pct": 0.55 if is_good else 1.80,
                    "rr_ratio": 2.4 if is_good else 1.1,
                    "btc_15m_zscore": 0.8 if is_good else -2.1,
                },
            )
        )

    meta = MetaLabeler(min_train_samples=50)
    assert meta.is_ready is False
    rep1 = meta.fit_and_maybe_promote(records)
    assert rep1.promoted is True
    assert rep1.oos_brier_new is not None and rep1.oos_brier_new < 0.25
    assert meta.is_ready is True

    pred_good = meta.predict({"adx": 35.0, "atr_pct": 0.55, "rr_ratio": 2.4, "btc_15m_zscore": 0.8})
    pred_bad = meta.predict({"adx": 14.0, "atr_pct": 1.85, "rr_ratio": 1.1, "btc_15m_zscore": -2.2})
    assert pred_good.calibrated_prob is not None and pred_bad.calibrated_prob is not None
    assert 0.05 <= pred_bad.calibrated_prob < pred_good.calibrated_prob <= 0.95
    assert pred_good.size_multiplier <= 1.0

    # Second retrain triggers 0.6/0.4 blending and JSON persistence roundtrip
    rep2 = meta.fit_and_maybe_promote(records)
    assert rep2.promoted is True
    restored = MetaLabeler.from_json(meta.to_json())
    assert restored.predict({"adx": 35.0, "atr_pct": 0.55, "rr_ratio": 2.4, "btc_15m_zscore": 0.8}).calibrated_prob == (
        meta.predict({"adx": 35.0, "atr_pct": 0.55, "rr_ratio": 2.4, "btc_15m_zscore": 0.8}).calibrated_prob
    )

    # Counter-factual shadow evaluation removes selection bias
    blocked_rec = TradeTelemetryRecord(
        source="shadow",
        strategy_kind=StrategyKind.DIRECTIONAL_TREND,
        symbol="ETH/USDT",
        status="shadow_blocked",
        entry_price=3000.0,
        notional_usd=500.0,
    )
    cf = MetaLabeler.evaluate_shadow_counterfactual(blocked_rec, future_exit_price=2940.0, side="LONG")
    assert cf.status == "closed"
    assert cf.label_win == 0
    assert cf.exit_reason == "counterfactual_saved_loss"


def test_dsr_monte_carlo_and_champion_gate_anti_overfit() -> None:
    returns_pct = [1.4, -0.6, 1.8, -0.5, 1.2, 0.9, -0.7, 1.5, 1.1, -0.4, 1.6, -0.5]
    dsr_single = compute_deflated_sharpe_ratio(returns_pct, n_trials=1)
    dsr_many = compute_deflated_sharpe_ratio(returns_pct, n_trials=200)
    assert 0.0 <= dsr_many < dsr_single <= 1.0

    mc1 = compute_monte_carlo_p95_drawdown(returns_pct, n_simulations=400, seed=42)
    mc2 = compute_monte_carlo_p95_drawdown(returns_pct, n_simulations=400, seed=42)
    assert mc1 == mc2 and mc1 > 0.0

    champ = WalkForwardReport(
        exchange="binance",
        symbol="BTC/USDT",
        strategy_kind=StrategyKind.DIRECTIONAL_TREND,
        timeframe="15m",
        total_oos_trades=25,
        oos_net_pnl_usd=140.0,
        oos_profit_factor=1.40,
        oos_max_drawdown_pct=4.5,
        stability_ratio=0.70,
        deflated_sharpe_prob=0.80,
        monte_carlo_p95_dd_pct=9.0,
        mexc_fee_floor_enforced=True,
        passed_oos_gate=True,
    )
    lucky_overfit = champ.model_copy(
        update={"oos_net_pnl_usd": 300.0, "oos_profit_factor": 2.0, "deflated_sharpe_prob": 0.30}
    )
    high_mc_dd = champ.model_copy(
        update={"oos_net_pnl_usd": 300.0, "oos_profit_factor": 2.0, "monte_carlo_p95_dd_pct": 24.0}
    )
    assert compare_champion_vs_challenger(champ, lucky_overfit).promote_challenger is False
    assert compare_champion_vs_challenger(champ, high_mc_dd).promote_challenger is False


def test_learning_gate_v33_vol_managed_meta_and_summary() -> None:
    gate = LearningGate(mode="active", target_bar_vol_pct=1.0)
    start = datetime(2026, 2, 1, 0, 0, tzinfo=timezone.utc)

    for i in range(60):
        is_win = (i % 2 == 0)
        gate.on_trade_closed(
            TradeTelemetryRecord(
                source="paper",
                strategy_kind=StrategyKind.DIRECTIONAL_TREND,
                symbol="SOL/USDT",
                exchange="binance",
                regime=MarketRegime.TRENDING,
                status="closed",
                opened_at=start + timedelta(hours=i),
                closed_at=start + timedelta(hours=i, minutes=45),
                net_pnl_usd=15.0 if is_win else -8.0,
                notional_usd=500.0,
                risk_budget_usd=8.0,
                utility_score=1.8 if is_win else -1.0,
                label_win=1 if is_win else 0,
                features={
                    "adx": 32.0 if is_win else 15.0,
                    "atr_pct": 0.60 if is_win else 2.20,
                    "rr_ratio": 2.2 if is_win else 1.2,
                    "btc_15m_zscore": 0.5 if is_win else -2.0,
                },
            )
        )

    retrain_res = gate.retrain_meta_models()
    assert retrain_res["directional"].promoted is True

    # High-ATR signal triggers Barroso Vol-Managed scaling while staying >= 0.25 and <= 1.0
    sig = DirectionalSignal(
        exchange="binance",
        symbol="SOL/USDT",
        strategy_kind=StrategyKind.DIRECTIONAL_TREND,
        timeframe="15m",
        htf_timeframe="1h",
        regime=MarketRegime.HIGH_VOLATILITY,
        side=PositionSide.LONG,
        order_type=OrderType.LIMIT_MAKER,
        entry_price=100.0,
        stop_loss=97.0,
        take_profit=106.0,
        atr=2.5,  # atr_pct = 2.5% > target 1.0% -> vol_mult = 0.40
        adx=33.0,
        confidence_score=0.80,
        reason="High vol breakout",
    )
    dec = gate.evaluate_directional(
        sig,
        btc_context={"btc_15m_zscore": 0.6, "deribit_dvol": 62.5, "coinbase_premium_bps": 12.0},
    )
    assert dec.features["deribit_dvol"] == 62.5
    assert dec.features["coinbase_premium_bps"] == 12.0
    assert dec.predicted_win_prob is not None
    assert 0.25 <= dec.size_multiplier <= 0.40

    summary = gate.get_summary()
    assert summary.model_version == "v3.3_bandit_brier_meta_knn"
    assert summary.meta_dir_ready is True
    assert summary.meta_dir_brier is not None
    assert summary.knn_pool_sizes[StrategyKind.DIRECTIONAL_TREND.value] == 60
