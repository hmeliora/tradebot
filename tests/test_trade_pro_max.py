"""Tests for Trade Pro Max upgrades: 6-Agent Council, StoplossGuard cooldown, 2-sigma funding spike, and OBI."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path

from fastapi.testclient import TestClient

from binhphap.api.server import create_app
from binhphap.config.models import DynamicUniverseConfig
from binhphap.config.settings import AppConfig, EnvSettings
from binhphap.core.agent_council import (
    compute_portfolio_heat,
    evaluate_directional_council,
    rank_directional_candidates_top_k,
)
from binhphap.core.domain import (
    BTCMacroContext,
    DirectionalSignal,
    FundingSnapshot,
    OrderBookLevel,
    OrderBookSnapshot,
    PaperPosition,
    TradeTicket,
)
from binhphap.core.enums import (
    DefenseSeverity,
    ExecutionMode,
    MarketRegime,
    MarketType,
    OrderType,
    PositionSide,
    StrategyKind,
)
from binhphap.defenses.funding_normalizer import evaluate_funding_stability_defense, normalize_funding
from binhphap.exchanges.orderflow import compute_orderbook_imbalance
from binhphap.exchanges.universe_scanner import DynamicUniverseScanner, Stage1VenueEntry
from binhphap.risk.manager import RiskManager
from binhphap.storage.sqlite_repo import SQLiteRepository


def test_two_sigma_funding_spike_detector() -> None:
    # Steady historical funding around 0.01% suddenly spikes to 0.12% -> > 2-sigma warning
    snap = FundingSnapshot(
        exchange="hyperliquid",
        symbol="SOL/USDT",
        funding_rate=0.0012,
        interval_hours=1,
        historical_rates=[0.00010, 0.00011, 0.00009, 0.00010, 0.00012],
    )
    metrics = normalize_funding(snap, now=datetime(2026, 12, 19, 12, 0, tzinfo=timezone.utc))
    assert metrics.is_two_sigma_spike is True
    assert metrics.spike_zscore > 2.0

    check = evaluate_funding_stability_defense(metrics.stability_score, 0.55, spike_zscore=metrics.spike_zscore)
    assert check.layer == "L2_FUNDING_2SIGMA"
    assert check.severity == DefenseSeverity.WARNING


def test_stoploss_guard_locks_symbol_after_consecutive_losses(tmp_path: Path) -> None:
    cfg = AppConfig.load()
    repo = SQLiteRepository(tmp_path / "sl_guard.db")
    repo.initialize()
    try:
        rm = RiskManager(cfg.risk, repo)
        rm.record_realized_pnl(-40.0, reason="SL #1", symbol="DOGE/USDT")
        assert rm.get_symbol_cooldown_until("DOGE/USDT") is None

        rm.record_realized_pnl(-45.0, reason="SL #2", symbol="DOGE/USDT")
        assert rm.get_symbol_cooldown_until("DOGE/USDT") is not None

        ticket = TradeTicket(
            strategy_kind=StrategyKind.DIRECTIONAL_TREND,
            mode=ExecutionMode.PAPER,
            symbol="DOGE/USDT",
            title="Blocked by StoplossGuard",
            side=PositionSide.LONG,
            primary_exchange="bybit",
            entry_price=0.35,
            stop_loss=0.33,
            notional_usd=500.0,
            quantity=1428.0,
            leverage=2.0,
        )
        ok, reason = rm.approve_ticket(ticket, [])
        assert ok is False
        assert "StoplossGuard" in reason
    finally:
        repo.close()


def test_orderbook_imbalance_calculation() -> None:
    bid_heavy = OrderBookSnapshot(
        exchange="bybit",
        symbol="SOL/USDT",
        market_type=MarketType.FUTURES,
        bids=[OrderBookLevel(price=200.0, amount=10.0)],  # $2000
        asks=[OrderBookLevel(price=200.1, amount=2.0)],   # $400.2
    )
    obi = compute_orderbook_imbalance(bid_heavy)
    assert 0.6 < obi < 0.7


def test_six_agent_council_api_returns_votes_heatmap_and_tape(tmp_path: Path) -> None:
    env = EnvSettings(
        DATABASE_PATH=str(tmp_path / "council.db"),
        DASHBOARD_API_TOKEN="council-token",
        ALLOW_SYNTHETIC_FALLBACK=True,
    )
    cfg = AppConfig.load(env=env)
    app = create_app(cfg, enable_background_tasks=False)

    with TestClient(app) as client:
        radar = client.get("/api/radar?notional_usd=500&prefer_live=false&refresh=true").json()
        assert len(radar["opportunities"]) > 0
        first_id = radar["opportunities"][0]["opportunity_id"]

        council = client.get(f"/api/council?opportunity_id={first_id}").json()
        assert council["decision"] is not None
        assert len(council["decision"]["votes"]) == 6
        assert [v["agent_name"] for v in council["decision"]["votes"]] == [
            "SCAN",
            "FUND",
            "BOOK",
            "SKEPTIC",
            "SIZER",
            "EXECUTOR",
        ]
        assert len(council["heatmap"]) >= 1
        assert council["orderbook_depth"] is not None
        assert len(council["orderbook_depth"]["long_leg"]["bids"]) >= 1
        assert len(council["orderbook_depth"]["short_leg"]["asks"]) >= 1
        assert len(council["ticker_strip"]) >= 1
        assert "tape" in council

        candles_resp = client.get("/api/market/candles?exchange=bybit&symbol=SOL/USDT&timeframe=15m&prefer_live=false")
        assert candles_resp.status_code == 200
        cdata = candles_resp.json()
        assert len(cdata["candles"]) >= 100
        assert cdata["regime"]["state"] in ("trending", "ranging", "high_volatility", "unknown")


def test_system_readiness_endpoint_reports_safe_status(tmp_path: Path) -> None:
    env = EnvSettings(
        DATABASE_PATH=str(tmp_path / "readiness.db"),
        DASHBOARD_API_TOKEN="change-me-local-dev-token",
        LIVE_TRADING_ENABLED=False,
        TELEGRAM_ENABLED=False,
        BYBIT_API_KEY="super-secret-bybit-key",
        BYBIT_API_SECRET="super-secret-bybit-secret",
    )
    cfg = AppConfig.load(env=env)
    app = create_app(cfg, enable_background_tasks=False)

    with TestClient(app) as client:
        resp = client.get("/api/system/readiness")
        assert resp.status_code == 200
        raw_text = resp.text
        # Never leak raw secrets or tokens
        assert "super-secret-bybit-key" not in raw_text
        assert "super-secret-bybit-secret" not in raw_text
        assert "change-me-local-dev-token" not in raw_text

        data = resp.json()
        assert data["ready_for_paper"] is True
        assert data["ready_for_telegram_signal"] is False
        assert data["ready_for_live"] is False
        assert data["strong_dashboard_token"] is False
        assert data["exchange_keys_configured"] == {
            "mexc": False,
            "bybit": True,
            "binance": False,
            "okx": False,
        }
        assert len(data["missing_for_live"]) >= 2
        assert len(data["missing_for_telegram"]) >= 1


def test_dynamic_universe_hysteresis_autopin_antitrash_and_capped_apr() -> None:
    cfg = DynamicUniverseConfig(
        directional_entry_volume_usd=100_000_000.0,
        directional_exit_volume_usd=75_000_000.0,
        min_hold_minutes=30,
        arbitrage_min_futures_volume_usd=25_000_000.0,
        max_24h_abs_change_pct_for_arb=35.0,
        apr_ranking_cap_pct=250.0,
        pinned_symbols=["BTC/USDT"],
    )
    scanner = DynamicUniverseScanner(cfg)
    t0 = datetime(2026, 12, 19, 12, 0, tzinfo=timezone.utc)

    entries_t0 = [
        # Stablecoin & leveraged token -> must be filtered out
        Stage1VenueEntry("binance", "USDC/USDT", MarketType.FUTURES, 1.0, 500_000_000.0, 0.01, 0.0001),
        Stage1VenueEntry("binance", "SOL3L/USDT", MarketType.FUTURES, 2.0, 200_000_000.0, 5.0, 0.0001),
        # Wash-volume MEXC-only (no real binance/bybit/okx volume) -> excluded from Arb & Dir
        Stage1VenueEntry("mexc", "WASH/USDT", MarketType.FUTURES, 1.5, 180_000_000.0, 4.0, 0.0020),
        Stage1VenueEntry("hyperliquid", "WASH/USDT", MarketType.FUTURES, 1.5, 1_000_000.0, 4.0, 0.0001),
        # Squeeze >35% 24h change -> excluded from Arb funding carry
        Stage1VenueEntry("binance", "PUMP/USDT", MarketType.FUTURES, 3.0, 140_000_000.0, 58.0, 0.0030),
        Stage1VenueEntry("bybit", "PUMP/USDT", MarketType.FUTURES, 3.02, 110_000_000.0, 58.0, 0.0002),
        # Healthy sustainable Arb candidate (80% APR, $220M vol, clean 0.3% spread)
        Stage1VenueEntry("binance", "SUI/USDT", MarketType.FUTURES, 4.00, 220_000_000.0, 6.0, 0.00073),
        Stage1VenueEntry("bybit", "SUI/USDT", MarketType.FUTURES, 4.012, 150_000_000.0, 6.0, 0.0001),
        # Anomalous 2000% APR + 4.8% spread trap -> penalized below SUI
        Stage1VenueEntry("binance", "TRAP/USDT", MarketType.FUTURES, 1.00, 35_000_000.0, 12.0, 0.018),
        Stage1VenueEntry("bybit", "TRAP/USDT", MarketType.FUTURES, 1.048, 30_000_000.0, 12.0, 0.0001),
        # Directional hysteresis candidate entering at $120M
        Stage1VenueEntry("binance", "AVAX/USDT", MarketType.FUTURES, 40.0, 120_000_000.0, 4.0, 0.0001),
    ]

    snap0 = scanner.select_universes(entries_t0, open_position_symbols=["OPENPOS/USDT"], now=t0)
    assert "USDC/USDT" not in snap0.directional_symbols
    assert "SOL3L/USDT" not in snap0.directional_symbols
    assert "WASH/USDT" not in snap0.arbitrage_symbols
    assert "PUMP/USDT" not in snap0.arbitrage_symbols
    assert "OPENPOS/USDT" in snap0.arbitrage_symbols
    assert "OPENPOS/USDT" in snap0.directional_symbols
    assert "AVAX/USDT" in snap0.directional_symbols
    # Healthy SUI ranks ahead of anomalous 4.8%-spread TRAP
    assert snap0.arbitrage_symbols.index("SUI/USDT") < snap0.arbitrage_symbols.index("TRAP/USDT")

    # After 45m: AVAX drops to $85M (>= $75M exit hysteresis -> retained!), then drops to $60M -> exits
    entries_t1 = [
        Stage1VenueEntry("binance", "AVAX/USDT", MarketType.FUTURES, 40.0, 85_000_000.0, 2.0, 0.0001),
    ]
    snap1 = scanner.select_universes(entries_t1, now=t0 + timedelta(minutes=45))
    assert "AVAX/USDT" in snap1.directional_symbols

    entries_t2 = [
        Stage1VenueEntry("binance", "AVAX/USDT", MarketType.FUTURES, 40.0, 60_000_000.0, 1.0, 0.0001),
    ]
    snap2 = scanner.select_universes(entries_t2, now=t0 + timedelta(minutes=50))
    assert "AVAX/USDT" not in snap2.directional_symbols

    # Auto-Pin overrides even low volume if AVAX has an open position
    snap3 = scanner.select_universes(entries_t2, open_position_symbols=["AVAX/USDT"], now=t0 + timedelta(minutes=55))
    assert "AVAX/USDT" in snap3.directional_symbols


def test_directional_council_macro_btc_shock_and_portfolio_top_k_ranking(tmp_path: Path) -> None:
    cfg = AppConfig.load()
    repo = SQLiteRepository(tmp_path / "dir_council.db")
    repo.initialize()
    try:
        rm = RiskManager(cfg.risk, repo)
        trend_long = DirectionalSignal(
            exchange="bybit",
            symbol="SOL/USDT",
            strategy_kind=StrategyKind.DIRECTIONAL_TREND,
            timeframe="15m",
            htf_timeframe="1h",
            regime=MarketRegime.TRENDING,
            side=PositionSide.LONG,
            order_type=OrderType.MARKET,
            entry_price=200.0,
            stop_loss=194.0,
            take_profit=215.0,
            atr=3.0,
            adx=31.0,
            confidence_score=0.82,
            reason="Breakout H1+M15",
        )
        btc_dump = BTCMacroContext(
            btc_price=95000.0,
            btc_15m_return_pct=-1.4,
            btc_atr_15m_pct=0.5,
            btc_15m_zscore=-2.8,
            btc_1h_return_pct=-2.2,
            btc_1h_trend_bias="bearish",
            shock_state="dump_shock",
        )

        # Even if MACRO weight is lowered to 0.5, Hard VETO MUST remain invariant
        dec_dump = evaluate_directional_council(
            signal=trend_long,
            risk_manager=rm,
            open_positions=[],
            mode=ExecutionMode.PAPER,
            btc_context=btc_dump,
            alt_1h_return_pct=-1.8,
            agent_weights={"MACRO": 0.5, "SCAN": 1.8},
        )
        assert dec_dump.verdict == "VETOED"
        assert any(v.agent_name == "MACRO" and v.vote == "VETO" for v in dec_dump.votes)

        # Mean Reversion is NOT blindly banned when BTC is calm post-flush
        rev_long = DirectionalSignal(
            exchange="bybit",
            symbol="SUI/USDT",
            strategy_kind=StrategyKind.MEAN_REVERSION,
            timeframe="15m",
            htf_timeframe="1h",
            regime=MarketRegime.RANGING,
            side=PositionSide.LONG,
            order_type=OrderType.LIMIT_MAKER,
            entry_price=4.0,
            stop_loss=3.85,
            take_profit=4.28,
            atr=0.08,
            adx=15.0,
            confidence_score=0.76,
            reason="Lower BB oversold fade",
        )
        btc_calm = BTCMacroContext(btc_price=96000.0, btc_15m_zscore=-0.3, btc_1h_trend_bias="neutral")
        dec_rev = evaluate_directional_council(
            signal=rev_long,
            risk_manager=rm,
            open_positions=[],
            mode=ExecutionMode.PAPER,
            btc_context=btc_calm,
        )
        assert dec_rev.verdict == "APPROVED"

        # Portfolio Top-K ranking filters out VETOED and rewards counter-exposure balancing
        short_sig = trend_long.model_copy(
            update={"signal_id": "sig_short", "symbol": "AVAX/USDT", "side": PositionSide.SHORT, "stop_loss": 206.0, "take_profit": 185.0}
        )
        dec_short = evaluate_directional_council(
            signal=short_sig,
            risk_manager=rm,
            open_positions=[],
            mode=ExecutionMode.PAPER,
            btc_context=btc_calm,
        )
        open_longs = [
            PaperPosition(ticket_id="t1", strategy_kind=StrategyKind.DIRECTIONAL_TREND, symbol="ETH/USDT", side=PositionSide.LONG, notional_usd=1500.0),
            PaperPosition(ticket_id="t2", strategy_kind=StrategyKind.DIRECTIONAL_TREND, symbol="BTC/USDT", side=PositionSide.LONG, notional_usd=1500.0),
        ]
        heat = compute_portfolio_heat(open_longs, max_total_exposure_usd=6000.0)
        assert heat.same_side_long_count == 2
        ranked = rank_directional_candidates_top_k(
            [(trend_long, dec_dump, 0.9), (rev_long, dec_rev, 0.7), (short_sig, dec_short, 0.7)],
            portfolio_heat=heat,
            top_k=2,
        )
        assert len(ranked) == 2
        # VETOED trend_long excluded; SHORT ranks ahead of LONG due to balance bonus
        assert ranked[0]["signal"]["side"] == "short"
    finally:
        repo.close()


def test_learning_seams_end_to_end_telemetry_close_and_summary_api(tmp_path: Path) -> None:
    env = EnvSettings(
        EXECUTION_MODE="paper",
        DATABASE_PATH=str(tmp_path / "v32_seams.db"),
        DASHBOARD_API_TOKEN="v32-secret-token",
        ALLOW_SYNTHETIC_FALLBACK=True,
    )
    cfg = AppConfig.load(env=env)
    app = create_app(cfg, enable_background_tasks=False)
    headers = {"X-API-Token": "v32-secret-token"}

    with TestClient(app) as client:
        radar = client.get("/api/radar?notional_usd=500&prefer_live=false&refresh=true").json()
        auto_opp = next(o for o in radar["opportunities"] if o["auto_executable"])

        opened = client.post(
            "/api/paper/open-arb",
            headers=headers,
            json={"opportunity_id": auto_opp["opportunity_id"], "notional_usd": 500, "broadcast_telegram": False},
        )
        assert opened.status_code == 200
        pos_id = opened.json()["position"]["position_id"]

        # Verify open telemetry persisted in SQLite
        rec_open = app.state.platform.repo.get_telemetry_by_position(pos_id)
        assert rec_open is not None
        assert rec_open.status == "open"
        assert rec_open.concurrent_same_side_count >= 1

        # Close position -> triggers on_position_closed -> LearningGate updates & persists state
        closed = client.post(f"/api/paper/close/{pos_id}", headers=headers)
        assert closed.status_code == 200

        rec_closed = app.state.platform.repo.get_telemetry_by_position(pos_id)
        assert rec_closed is not None
        assert rec_closed.status == "closed"
        assert rec_closed.utility_score is not None
        assert rec_closed.label_win in (0, 1)

        summary = client.get("/api/learning/summary").json()
        assert summary["total_closed_trades"] == 1
        assert summary["paper_trades"] == 1
        assert summary["bandit_active_arms"] >= 1
        assert "btc_context" in summary
        assert "portfolio_heat" in summary

        # Verify Dynamic Universe & Directional 6-Agent MACRO API
        uni = client.get("/api/universe?prefer_live=false").json()
        assert len(uni["arbitrage_symbols"]) > 0
        assert len(uni["directional_symbols"]) > 0

        dir_scan = client.get("/api/signals/scan-directional?exchange=bybit&symbol=SOL/USDT&prefer_live=false").json()
        assert "btc_context" in dir_scan
        assert "portfolio_heat" in dir_scan
        assert "directional_councils" in dir_scan
        assert "ranked_top_k" in dir_scan
