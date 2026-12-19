"""Isolated unit & integration tests for Binh Phap V3.1 Self-Learning Core (Stage 1 + Stage 2).

Strictly uses tmp_path / in-memory storage; NEVER touches data/binhphap.db.
Python 3.9+ compatible.
"""

from __future__ import annotations

import math
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Dict, List

import pytest
from pydantic import ValidationError

from binhphap.config.settings import AppConfig, EnvSettings
from binhphap.core.domain import (
    AgentVote,
    ArbitrageLegSpec,
    ArbitrageOpportunity,
    Candle,
    CouncilDecision,
    DefenseCheckResult,
    DirectionalSignal,
    FundingSnapshot,
    MarketTicker,
    MarketVenueSnapshot,
    OrderBookLevel,
    OrderBookSnapshot,
)
from binhphap.core.enums import (
    ArbTier,
    DefenseSeverity,
    MarketRegime,
    MarketType,
    OrderSide,
    OrderType,
    PositionSide,
    StrategyKind,
)
from binhphap.learning import (
    ArbitrageReplayBar,
    CouncilCalibrator,
    HierarchicalBandit,
    LearningDecision,
    LearningGate,
    ReflectionMemoryRecord,
    TradeTelemetryRecord,
    WalkForwardReport,
    compare_champion_vs_challenger,
    compute_trade_utility,
    extract_arbitrage_features,
    extract_directional_features,
    run_arbitrage_funding_replay,
    run_directional_walk_forward,
)
from binhphap.strategies.directional_trend import DirectionalTrendStrategy


def _make_sample_opportunity(
    symbol: str = "SOL/USDT",
    long_ex: str = "mexc",
    short_ex: str = "hyperliquid",
    tier: ArbTier = ArbTier.TIER2_HYBRID_MEXC_SPOT,
) -> ArbitrageOpportunity:
    return ArbitrageOpportunity(
        symbol=symbol,
        tier=tier,
        strategy_kind=StrategyKind.ARBITRAGE_FUNDING,
        long_leg=ArbitrageLegSpec(
            exchange=long_ex,
            symbol=symbol,
            market_type=MarketType.SPOT,
            side=OrderSide.BUY,
            order_type=OrderType.LIMIT_MAKER,
            vwap_price=150.0,
            quantity=3.3333,
            notional_usd=500.0,
            fee_rate=0.0,
            slippage_bps=3.0,
            leverage=1.0,
        ),
        short_leg=ArbitrageLegSpec(
            exchange=short_ex,
            symbol=symbol,
            market_type=MarketType.FUTURES,
            side=OrderSide.SELL,
            order_type=OrderType.LIMIT_MAKER,
            vwap_price=150.3,
            quantity=3.3266,
            notional_usd=500.0,
            fee_rate=0.0001,
            slippage_bps=4.5,
            leverage=2.0,
        ),
        spread_pct=0.20,
        net_spread_pct=0.14,
        funding_diff_daily_pct=0.12,
        funding_apr_pct=43.8,
        net_apr_pct=39.2,
        payback_cycles=1.4,
        min_24h_volume_usd=25_000_000.0,
        stability_score=0.82,
        defense_checks=[
            DefenseCheckResult(
                layer="L2_FUNDING_2SIGMA",
                passed=True,
                severity=DefenseSeverity.WARNING,
                message="2-sigma funding spike",
                metrics={"spike_zscore": 2.4},
            )
        ],
    )


def _make_sample_venues(symbol: str = "SOL/USDT") -> List[MarketVenueSnapshot]:
    spot_ob = OrderBookSnapshot(
        exchange="mexc",
        symbol=symbol,
        market_type=MarketType.SPOT,
        bids=[OrderBookLevel(price=149.95, amount=200.0)],
        asks=[OrderBookLevel(price=150.05, amount=200.0)],
    )
    fut_ob = OrderBookSnapshot(
        exchange="hyperliquid",
        symbol=symbol,
        market_type=MarketType.FUTURES,
        bids=[OrderBookLevel(price=150.25, amount=300.0)],
        asks=[OrderBookLevel(price=150.35, amount=100.0)],
    )
    return [
        MarketVenueSnapshot(
            exchange="mexc",
            symbol=symbol,
            market_type=MarketType.SPOT,
            ticker=MarketTicker(
                exchange="mexc",
                symbol=symbol,
                market_type=MarketType.SPOT,
                last_price=150.0,
                bid=149.95,
                ask=150.05,
                volume_24h_usd=30_000_000.0,
            ),
            orderbook=spot_ob,
        ),
        MarketVenueSnapshot(
            exchange="hyperliquid",
            symbol=symbol,
            market_type=MarketType.FUTURES,
            ticker=MarketTicker(
                exchange="hyperliquid",
                symbol=symbol,
                market_type=MarketType.FUTURES,
                last_price=150.3,
                bid=150.25,
                ask=150.35,
                volume_24h_usd=40_000_000.0,
            ),
            orderbook=fut_ob,
            funding=FundingSnapshot(
                exchange="hyperliquid",
                symbol=symbol,
                funding_rate=0.00005,
                interval_hours=1,
            ),
        ),
    ]


def _make_council_votes(score_map: Dict[str, float]) -> List[Dict[str, object]]:
    return [
        {"agent_name": name, "score": score, "vote": "YES" if score >= 0.5 else "CAUTION"}
        for name, score in score_map.items()
    ]


def test_models_v31_roundtrip_and_iron_law_bounds() -> None:
    rec = TradeTelemetryRecord(
        position_id="pos_abc123",
        ticket_id="tkt_xyz789",
        source="paper",
        strategy_kind=StrategyKind.ARBITRAGE_FUNDING,
        symbol="SOL/USDT",
        exchange="bybit",
        regime=MarketRegime.RANGING,
        status="closed",
        entry_price=150.0,
        notional_usd=500.0,
        leverage=2.0,
        net_pnl_usd=4.2,
        label_win=1,
        risk_budget_usd=1.2,
        utility_score=3.0,
        r_multiple=None,
        mae_pct=0.18,
        mfe_pct=0.65,
        min_liquidation_distance_pct=42.5,
        expected_entry_price=150.0,
        actual_fill_price=150.0,
        expected_slippage_bps=3.0,
        implementation_shortfall_bps=0.0,
        funding_expected_usd=3.8,
        funding_actual_usd=4.5,
        funding_cycles_held=2.0,
        maker_fill_ratio=1.0,
        concurrent_same_side_count=3,
    )
    raw = rec.model_dump_json()
    restored = TradeTelemetryRecord.model_validate_json(raw)
    assert restored.position_id == "pos_abc123"
    assert restored.concurrent_same_side_count == 3
    assert restored.funding_cycles_held == 2.0
    assert restored.r_multiple is None

    ref = ReflectionMemoryRecord(
        scope="weekly",
        strategy_kind=StrategyKind.DIRECTIONAL_TREND,
        summary="Avoid chasing low-ADX breakouts.",
        lessons=["Filter ADX < 25 during Asia open"],
        candidate_params={"adx_trending_threshold": 25.0},
        oos_verified=True,
    )
    assert ReflectionMemoryRecord.model_validate_json(ref.model_dump_json()).oos_verified is True

    # Iron Law #1: size_multiplier cannot exceed 1.0
    with pytest.raises(ValidationError):
        LearningDecision(size_multiplier=1.25)


def test_features_arbitrage_hyperliquid_and_directional_separation() -> None:
    opp = _make_sample_opportunity()
    venues = _make_sample_venues()
    council = CouncilDecision(
        symbol="SOL/USDT",
        verdict="APPROVED",
        yes_votes=6,
        veto_votes=0,
        confidence_pct=84.5,
        orderbook_imbalance=0.5,
        votes=[
            AgentVote(agent_code="S", agent_name="SCAN", role="Scout", vote="YES", score=0.9, reason="ok")
        ],
    )
    arb_f = extract_arbitrage_features(opp, venues=venues, council=council, regime=MarketRegime.RANGING)
    assert arb_f["is_dex_leg"] == 1.0
    assert arb_f["funding_interval_hours_diff"] == 7.0
    assert arb_f["is_two_sigma_spike"] == 1.0
    assert arb_f["funding_spike_zscore"] == 2.4
    assert arb_f["obi"] is not None and arb_f["obi"] > 0.0
    assert arb_f["open_interest_delta_1h"] is None
    assert "adx" not in arb_f  # Zero directional cross-NaN

    sig = DirectionalSignal(
        exchange="binance",
        symbol="BTC/USDT",
        strategy_kind=StrategyKind.DIRECTIONAL_TREND,
        timeframe="15m",
        htf_timeframe="1h",
        regime=MarketRegime.TRENDING,
        side=PositionSide.LONG,
        order_type=OrderType.LIMIT_MAKER,
        entry_price=100_000.0,
        stop_loss=99_000.0,
        take_profit=102_500.0,
        atr=500.0,
        adx=31.2,
        confidence_score=0.78,
        reason="EMA + Donchian breakout",
    )
    dir_f = extract_directional_features(sig, orderbook=venues[1].orderbook)
    assert dir_f["rr_ratio"] == pytest.approx(2.5, abs=1e-3)
    assert dir_f["is_maker_order"] == 1.0
    assert dir_f["adx"] == 31.2
    assert "payback_cycles" not in dir_f  # Zero arbitrage cross-NaN


def test_utility_split_arbitrage_vs_directional() -> None:
    # Directional: R-multiple against |entry - SL| * qty
    rb_d, r_d, u_d = compute_trade_utility(
        strategy_kind=StrategyKind.DIRECTIONAL_TREND,
        net_pnl_usd=25.0,
        notional_usd=1000.0,
        entry_price=100.0,
        stop_loss=99.0,
        quantity=10.0,  # SL risk = $10
    )
    assert rb_d == 10.0
    assert r_d == 2.5
    assert u_d == 2.5

    # Arbitrage: friction-multiple, r_multiple is None (never penalized as fake price-SL R)
    rb_a, r_a, u_a = compute_trade_utility(
        strategy_kind=StrategyKind.ARBITRAGE_FUNDING,
        net_pnl_usd=1.8,
        notional_usd=500.0,
        expected_roundtrip_friction_usd=0.9,
    )
    assert rb_a == 0.9
    assert r_a is None
    assert u_a == 2.0


def test_bandit_two_tier_shrinkage_local_demote_and_correlation_weight() -> None:
    bandit = HierarchicalBandit(default_decay=0.95, k_shrink=5.0, min_effective_samples=4.0)

    # Cold-start returns neutral 1.0x
    ev0 = bandit.evaluate(MarketRegime.TRENDING, StrategyKind.DIRECTIONAL_TREND, "BTC/USDT")
    assert ev0.cold_start is True
    assert ev0.size_multiplier == 1.0

    # Train healthy parent arm across BTC/ETH/SOL
    for sym in ("BTC/USDT", "ETH/USDT", "SOL/USDT") * 4:
        bandit.update(
            TradeTelemetryRecord(
                source="live",
                strategy_kind=StrategyKind.DIRECTIONAL_TREND,
                symbol=sym,
                regime=MarketRegime.TRENDING,
                status="closed",
                utility_score=1.4,
            )
        )

    ev_good = bandit.evaluate(MarketRegime.TRENDING, StrategyKind.DIRECTIONAL_TREND, "LINK/USDT")
    assert ev_good.cold_start is False
    assert ev_good.size_multiplier == 1.0  # Never > 1.0

    # Local Demote Override: toxic PEPE loses 5 times in a row -> demoted despite healthy parent!
    for _ in range(5):
        bandit.update(
            TradeTelemetryRecord(
                source="live",
                strategy_kind=StrategyKind.DIRECTIONAL_TREND,
                symbol="PEPE/USDT",
                regime=MarketRegime.TRENDING,
                status="closed",
                utility_score=-1.2,
            )
        )
    ev_toxic = bandit.evaluate(MarketRegime.TRENDING, StrategyKind.DIRECTIONAL_TREND, "PEPE/USDT")
    assert ev_toxic.local_demote_active is True
    assert 0.25 <= ev_toxic.size_multiplier <= 0.40

    # Correlation Guard: 5 concurrent correlated trades carry 1/5 effective sample weight
    b_indep = HierarchicalBandit(default_decay=1.0)
    b_corr = HierarchicalBandit(default_decay=1.0)
    for _ in range(5):
        b_indep.update(
            TradeTelemetryRecord(
                source="live",
                strategy_kind=StrategyKind.MEAN_REVERSION,
                symbol="SOL/USDT",
                regime=MarketRegime.RANGING,
                status="closed",
                utility_score=-1.0,
                concurrent_same_side_count=1,
            )
        )
        b_corr.update(
            TradeTelemetryRecord(
                source="live",
                strategy_kind=StrategyKind.MEAN_REVERSION,
                symbol="SOL/USDT",
                regime=MarketRegime.RANGING,
                status="closed",
                utility_score=-1.0,
                concurrent_same_side_count=5,
            )
        )
    assert b_corr.evaluate(MarketRegime.RANGING, StrategyKind.MEAN_REVERSION, "SOL/USDT").parent_effective_n == pytest.approx(1.0, abs=1e-4)
    assert b_indep.evaluate(MarketRegime.RANGING, StrategyKind.MEAN_REVERSION, "SOL/USDT").parent_effective_n == pytest.approx(5.0, abs=1e-4)

    # JSON round-trip persistence
    restored = HierarchicalBandit.from_json(bandit.to_json())
    ev_restored = restored.evaluate(MarketRegime.TRENDING, StrategyKind.DIRECTIONAL_TREND, "PEPE/USDT")
    assert ev_restored.local_demote_active is True
    assert ev_restored.size_multiplier == ev_toxic.size_multiplier


def test_calibration_book_paper_lock_fund_hold_filter_and_brier_bounds() -> None:
    cal = CouncilCalibrator(min_effective_samples=5.0)

    # Feed 15 zero-latency Paper fills (expected == actual): BOOK MUST STAY LOCKED at 1.0!
    for _ in range(15):
        cal.update(
            TradeTelemetryRecord(
                source="paper",
                strategy_kind=StrategyKind.ARBITRAGE_FUNDING,
                symbol="SOL/USDT",
                status="closed",
                utility_score=1.2,
                label_win=1,
                expected_entry_price=150.0,
                actual_fill_price=150.0,
                expected_slippage_bps=3.0,
                implementation_shortfall_bps=0.0,
                funding_expected_usd=2.0,
                funding_actual_usd=0.2,
                funding_cycles_held=0.2,  # Closed too early (<1 cycle, <60m) -> FUND must NOT be penalized!
                hold_minutes=15.0,
                council_votes=_make_council_votes(
                    {"SCAN": 0.90, "FUND": 0.90, "BOOK": 0.95, "SKEPTIC": 0.85, "SIZER": 0.80, "EXECUTOR": 0.85}
                ),
            )
        )

    rep1 = cal.build_report()
    assert rep1.weights["BOOK"] == 1.0
    assert rep1.metrics["BOOK"].sample_count == 0
    assert rep1.metrics["BOOK"].locked_reason is not None
    assert rep1.weights["FUND"] == 1.0  # Ignored early-closed trades
    assert rep1.metrics["FUND"].sample_count == 0
    assert 1.0 < rep1.weights["SCAN"] <= 1.8  # Accurate SCAN rewarded within bounds

    # Now feed 8 live fills with poor slippage and strong funding over 2 full cycles
    for _ in range(8):
        cal.update(
            TradeTelemetryRecord(
                source="live",
                strategy_kind=StrategyKind.ARBITRAGE_FUNDING,
                symbol="SOL/USDT",
                status="closed",
                utility_score=1.0,
                label_win=1,
                expected_entry_price=150.0,
                actual_fill_price=150.5,
                expected_slippage_bps=3.0,
                implementation_shortfall_bps=33.0,  # Way above expected -> BOOK was overconfident!
                funding_expected_usd=2.0,
                funding_actual_usd=2.4,
                funding_cycles_held=2.0,
                hold_minutes=960.0,
                council_votes=_make_council_votes(
                    {"SCAN": 0.85, "FUND": 0.92, "BOOK": 0.95, "SKEPTIC": 0.80, "SIZER": 0.80, "EXECUTOR": 0.85}
                ),
            )
        )

    rep2 = cal.build_report()
    assert 0.5 <= rep2.weights["BOOK"] < 1.0  # BOOK penalized on real live shortfall
    assert 1.0 < rep2.weights["FUND"] <= 1.8  # FUND rewarded on valid full-cycle holds

    restored = CouncilCalibrator.from_json(cal.to_json())
    assert restored.get_weights() == rep2.weights


def test_learning_gate_observe_vs_active_non_multiplicative_and_drift(tmp_path: Path) -> None:
    # Isolated temp SQLite db for persistence test (never touches data/binhphap.db)
    db_file = tmp_path / "learning_test.db"
    conn = sqlite3.connect(str(db_file))
    conn.execute(
        "CREATE TABLE learning_state (state_key TEXT PRIMARY KEY, updated_at TEXT NOT NULL, payload_json TEXT NOT NULL)"
    )
    conn.commit()

    def _persist(key: str, payload: str, updated_iso: str) -> None:
        conn.execute(
            "INSERT INTO learning_state(state_key, updated_at, payload_json) VALUES (?, ?, ?) "
            "ON CONFLICT(state_key) DO UPDATE SET updated_at=excluded.updated_at, payload_json=excluded.payload_json",
            (key, updated_iso, payload),
        )
        conn.commit()

    gate = LearningGate(mode="observe", shortfall_cap_bps=20.0, persist_callback=_persist)
    opp = _make_sample_opportunity()
    venues = _make_sample_venues()

    # Feed 2 back-to-back emergency losses on Arbitrage + high live shortfall -> triggers Drift + Shortfall
    for _ in range(2):
        gate.on_trade_closed(
            TradeTelemetryRecord(
                source="live",
                strategy_kind=StrategyKind.ARBITRAGE_FUNDING,
                symbol="SOL/USDT",
                exchange="hyperliquid",
                regime=MarketRegime.HIGH_VOLATILITY,
                status="closed",
                net_pnl_usd=-6.0,
                notional_usd=500.0,
                risk_budget_usd=1.0,
                exit_reason="Layer 3 Auto Emergency Close",
                expected_entry_price=150.0,
                actual_fill_price=150.6,
                expected_slippage_bps=4.0,
                implementation_shortfall_bps=40.0,
            )
        )

    # In OBSERVE mode, multiplier is NOT enforced (cold-start safe)
    dec_obs = gate.evaluate_arbitrage(opp, venues=venues, regime=MarketRegime.HIGH_VOLATILITY)
    assert dec_obs.allow is True
    assert dec_obs.size_multiplier == 1.0
    assert any("[OBSERVE]" in r for r in dec_obs.reasons)

    # In ACTIVE mode, Drift (0.50) + Shortfall (0.50) MUST combine via min() = 0.50, NOT 0.25!
    gate.set_mode("active")
    dec_act = gate.evaluate_arbitrage(opp, venues=venues, regime=MarketRegime.HIGH_VOLATILITY)
    assert dec_act.action == "REDUCE_SIZE"
    assert dec_act.size_multiplier == pytest.approx(0.50, abs=1e-4)

    # Directional Trend tolerates normal 4-trade SL streak without false Drift freeze
    for _ in range(4):
        gate.on_trade_closed(
            TradeTelemetryRecord(
                source="paper",
                strategy_kind=StrategyKind.DIRECTIONAL_TREND,
                symbol="BTC/USDT",
                exchange="binance",
                regime=MarketRegime.TRENDING,
                status="closed",
                net_pnl_usd=-10.0,
                notional_usd=500.0,
                risk_budget_usd=10.0,
                utility_score=-1.0,
                exit_reason="stop_loss",
            )
        )
    summary = gate.get_summary()
    assert summary.drift_alerts[StrategyKind.ARBITRAGE_FUNDING.value].drift_detected is True
    assert summary.drift_alerts[StrategyKind.DIRECTIONAL_TREND.value].drift_detected is False
    assert summary.total_closed_trades == 6

    rows = conn.execute("SELECT state_key FROM learning_state").fetchall()
    assert {r[0] for r in rows} == {
        "bandit_v1",
        "council_calibration_v1",
        "adwin_arb_v1",
        "adwin_dir_v1",
    }
    conn.close()


def _generate_synthetic_candles(n: int, step_minutes: int, base_price: float = 100.0) -> List[Candle]:
    start = datetime(2026, 1, 1, 0, 0, tzinfo=timezone.utc)
    candles: List[Candle] = []
    px = base_price
    for i in range(n):
        ts = start + timedelta(minutes=i * step_minutes)
        drift = 0.0012 * math.sin(i / 25.0) + (0.0005 if (i // 80) % 2 == 0 else -0.0002)
        nxt = max(10.0, px * (1.0 + drift))
        hi = max(px, nxt) * 1.004
        lo = min(px, nxt) * 0.996
        candles.append(
            Candle(timestamp=ts, open=px, high=hi, low=lo, close=nxt, volume=1000.0 + (i % 15) * 80.0)
        )
        px = nxt
    return candles


def test_walk_forward_directional_and_mexc_fee_floor_enforced() -> None:
    cfg = AppConfig.load(env=EnvSettings(app_env="dev"))
    # Tamper MEXC futures fee to 0% -> Walk-Forward MUST restore 0.06%/0.08% floor!
    cfg.exchanges.exchanges["mexc"].futures_maker_fee = 0.0
    cfg.exchanges.exchanges["mexc"].futures_taker_fee = 0.0

    strat = DirectionalTrendStrategy(cfg.strategies.directional_trend, cfg.strategies.regime_detector)
    candles_15m = _generate_synthetic_candles(420, step_minutes=15)
    candles_1h = _generate_synthetic_candles(140, step_minutes=60)

    report = run_directional_walk_forward(
        config=cfg,
        strategy=strat,
        candles_ltf=candles_15m,
        candles_htf=candles_1h,
        exchange="mexc",
        symbol="BTC/USDT",
        n_folds=3,
        purge_gap_bars=6,
    )
    assert report.mexc_fee_floor_enforced is True
    assert len(report.folds) >= 1
    # Verify original config was not mutated in-place
    assert cfg.exchanges.exchanges["mexc"].futures_maker_fee == 0.0


def test_arbitrage_funding_replay_fidelity_stress_and_champion_gate() -> None:
    cfg = AppConfig.load(env=EnvSettings(app_env="dev"))
    # Tamper MEXC futures fees to 0% to verify replay enforces fee floor
    cfg.exchanges.exchanges["mexc"].futures_maker_fee = 0.0
    cfg.exchanges.exchanges["mexc"].futures_taker_fee = 0.0

    start = datetime(2026, 2, 1, 0, 0, tzinfo=timezone.utc)
    bars: List[ArbitrageReplayBar] = []
    for i in range(30):
        ts = start + timedelta(hours=8 * i)
        # High funding regime (0.18% / 8h) for 18 periods, then decays below exit threshold
        rate = 0.0018 if i < 18 else 0.00001
        bars.append(
            ArbitrageReplayBar(
                timestamp=ts,
                long_price=100.0 + 0.05 * math.sin(i),
                short_price=100.12 + 0.05 * math.sin(i),
                long_high=100.4,
                long_low=99.7,
                short_high=100.5,
                short_low=99.8,
                short_funding_rate=rate,
                long_funding_rate=0.0,
                funding_interval_hours=8,
                long_is_spot=True,
            )
        )

    rep_t2, tel_t2 = run_arbitrage_funding_replay(
        config=cfg,
        symbol="SOL/USDT",
        long_exchange="mexc",
        short_exchange="bybit",
        tier=ArbTier.TIER2_HYBRID_MEXC_SPOT,
        bars=bars,
        notional_usd=500.0,
    )
    assert rep_t2.fidelity_label == "HIGH_FIDELITY"
    assert rep_t2.mexc_fee_floor_enforced is True
    assert rep_t2.trades_executed >= 1
    assert rep_t2.net_pnl_usd > 0.0
    assert rep_t2.passed_oos_gate is True
    assert all(t.source == "backtest" and t.r_multiple is None for t in tel_t2)

    # MEXC futures short leg MUST incur non-zero fees despite tampered 0.0 config
    rep_mexc, _ = run_arbitrage_funding_replay(
        config=cfg,
        symbol="SOL/USDT",
        long_exchange="mexc",
        short_exchange="mexc",
        tier=ArbTier.TIER2_HYBRID_MEXC_SPOT,
        bars=bars,
        notional_usd=500.0,
    )
    assert rep_mexc.total_fees_usd > 0.0

    # Tier 3 Cross-Futures must honestly label INDICATIVE_ONLY
    rep_t3, _ = run_arbitrage_funding_replay(
        config=cfg,
        symbol="SOL/USDT",
        long_exchange="bybit",
        short_exchange="binance",
        tier=ArbTier.TIER3_CROSS_FUTURES,
        bars=bars,
        notional_usd=500.0,
    )
    assert rep_t3.fidelity_label == "INDICATIVE_ONLY"

    # Champion vs Challenger OOS Gate
    champ = WalkForwardReport(
        exchange="binance",
        symbol="BTC/USDT",
        strategy_kind=StrategyKind.DIRECTIONAL_TREND,
        timeframe="15m",
        total_oos_trades=20,
        oos_net_pnl_usd=120.0,
        oos_profit_factor=1.35,
        oos_max_drawdown_pct=4.5,
        stability_ratio=0.67,
        mexc_fee_floor_enforced=True,
        passed_oos_gate=True,
    )
    weak_chall = champ.model_copy(update={"oos_profit_factor": 1.36, "oos_max_drawdown_pct": 8.0})
    strong_chall = champ.model_copy(
        update={"oos_net_pnl_usd": 240.0, "oos_profit_factor": 1.85, "oos_max_drawdown_pct": 4.2, "stability_ratio": 0.75}
    )
    assert compare_champion_vs_challenger(champ, weak_chall).promote_challenger is False
    assert compare_champion_vs_challenger(champ, strong_chall).promote_challenger is True


def test_v32_btc_context_funding_slope_and_macro_agent_calibration() -> None:
    opp = _make_sample_opportunity()
    venues = _make_sample_venues()
    # Populate expanding funding history on Hyperliquid short leg -> positive funding_slope
    assert venues[1].funding is not None
    venues[1].funding.historical_rates = [0.0001, 0.0003, 0.0005]

    btc_ctx = {
        "btc_15m_return_pct": -0.85,
        "btc_15m_zscore": -2.4,
        "btc_1h_trend_bias": -1.0,
        "alt_relative_strength_vs_btc": 1.35,
    }
    gate = LearningGate(mode="observe")
    dec_arb = gate.evaluate_arbitrage(opp, venues=venues, regime=MarketRegime.HIGH_VOLATILITY, btc_context=btc_ctx)
    assert dec_arb.features["funding_slope"] == pytest.approx(0.02, abs=1e-6)
    assert dec_arb.features["btc_15m_zscore"] == pytest.approx(-2.4, abs=1e-5)
    assert dec_arb.features["alt_relative_strength_vs_btc"] == pytest.approx(1.35, abs=1e-5)

    sig = DirectionalSignal(
        exchange="binance",
        symbol="SOL/USDT",
        strategy_kind=StrategyKind.DIRECTIONAL_TREND,
        timeframe="15m",
        htf_timeframe="1h",
        regime=MarketRegime.TRENDING,
        side=PositionSide.LONG,
        order_type=OrderType.LIMIT_MAKER,
        entry_price=150.0,
        stop_loss=147.0,
        take_profit=157.5,
        atr=1.5,
        adx=29.5,
        confidence_score=0.81,
        reason="Strong relative strength vs BTC",
    )
    dec_dir = gate.evaluate_directional(sig, orderbook=venues[1].orderbook, btc_context=btc_ctx)
    assert dec_dir.features["btc_15m_return_pct"] == pytest.approx(-0.85, abs=1e-5)
    assert dec_dir.features["btc_1h_trend_bias"] == pytest.approx(-1.0, abs=1e-5)
    assert dec_dir.features["alt_relative_strength_vs_btc"] == pytest.approx(1.35, abs=1e-5)

    # MACRO calibrates strictly on Directional trades; FUND remains unpolluted at 1.0
    cal = CouncilCalibrator(min_effective_samples=5.0)
    for _ in range(8):
        cal.update(
            TradeTelemetryRecord(
                source="live",
                strategy_kind=StrategyKind.DIRECTIONAL_TREND,
                symbol="SOL/USDT",
                regime=MarketRegime.TRENDING,
                status="closed",
                utility_score=1.8,
                label_win=1,
                council_votes=_make_council_votes(
                    {"SCAN": 0.85, "MACRO": 0.92, "FUND": 0.90, "SKEPTIC": 0.80, "SIZER": 0.85, "EXECUTOR": 0.85}
                ),
            )
        )
    rep = cal.build_report()
    assert set(rep.weights.keys()) == {"SCAN", "FUND", "MACRO", "BOOK", "SKEPTIC", "SIZER", "EXECUTOR"}
    assert 1.0 < rep.weights["MACRO"] <= 1.8
    assert rep.metrics["MACRO"].sample_count == 8
    assert rep.weights["FUND"] == 1.0
    assert rep.metrics["FUND"].sample_count == 0
