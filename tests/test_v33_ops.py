"""V3.3 Đợt 2A Tests: 4-Tier HWM Drawdown, Core 60%/Satellite 40%, Free Macro Feeds, Arb Smart Exit & Isolated Sniper."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path

from fastapi.testclient import TestClient

from binhphap.api.server import create_app
from binhphap.config.settings import AppConfig, EnvSettings
from binhphap.core.agent_council import evaluate_directional_council
from binhphap.core.domain import (
    BTCMacroContext,
    DirectionalSignal,
    FundingSnapshot,
    MarketTicker,
    MarketVenueSnapshot,
    OrderBookLevel,
    OrderBookSnapshot,
    PaperLeg,
    PaperPosition,
    TradeTicket,
)
from binhphap.core.enums import (
    DefenseSeverity,
    ExecutionMode,
    MarketRegime,
    MarketType,
    OrderSide,
    OrderType,
    PositionSide,
    PositionStatus,
    StrategyKind,
)
from binhphap.exchanges.macro_feeds import (
    compute_coinbase_premium_bps,
    parse_deribit_dvol,
    parse_hyperliquid_predicted_fundings,
)
from binhphap.execution.paper_engine import PaperTradingEngine
from binhphap.notifications.cooldown import AlertCooldownGuard
from binhphap.risk.manager import RiskManager
from binhphap.storage.sqlite_repo import SQLiteRepository
from binhphap.strategies.arbitrage_v2 import evaluate_borrow_rate_guard


def test_hwm_four_tier_drawdown_and_live_lock_recovery(tmp_path: Path) -> None:
    env = EnvSettings(
        DATABASE_PATH=str(tmp_path / "hwm.db"),
        DASHBOARD_API_TOKEN="hwm-test-token",
        LIVE_TRADING_ENABLED=True,
    )
    cfg = AppConfig.load(env=env)
    app = create_app(cfg, enable_background_tasks=False)
    headers = {"X-API-Token": "hwm-test-token"}

    with TestClient(app) as client:
        rm = app.state.platform.risk
        assert rm.state.drawdown_tier == "green"
        assert rm.state.high_water_mark_usd == 10000.0

        # New equity peak pushes HWM up to $11,000
        rm.record_realized_pnl(1000.0, reason="Arb profit", strategy_kind=StrategyKind.ARBITRAGE_FUNDING)
        assert rm.state.high_water_mark_usd == 11000.0
        assert rm.state.core_realized_yield_usd == 1000.0

        # Drop 4% from HWM ($440) -> YELLOW tier: leverage -25%, size -30%
        rm.record_realized_pnl(-440.0, reason="Yellow test")
        assert rm.state.drawdown_tier == "yellow"
        assert rm.max_leverage_for(StrategyKind.DIRECTIONAL_TREND) == 3.75  # 5.0 * 0.75

        # Drop to 8.5% from HWM (additional -$495) -> ORANGE tier: blocks new Directional
        rm.record_realized_pnl(-495.0, reason="Orange test")
        rm.set_paused(False, "Unpause daily to verify ORANGE block")
        rm.state.daily_limit_breached = False
        assert rm.state.drawdown_tier == "orange"
        dir_ticket = TradeTicket(
            strategy_kind=StrategyKind.DIRECTIONAL_TREND,
            mode=ExecutionMode.PAPER,
            symbol="SOL/USDT",
            title="Orange directional test",
            side=PositionSide.LONG,
            primary_exchange="bybit",
            entry_price=200.0,
            stop_loss=194.0,
            notional_usd=500.0,
            quantity=2.5,
            leverage=2.0,
        )
        ok, reason = rm.approve_ticket(dir_ticket, [])
        assert ok is False
        assert "ORANGE" in reason

        # Drop past 12% from HWM (additional -$500) -> RED tier: locks LIVE even with LIVE_TRADING_ENABLED=True
        rm.record_realized_pnl(-500.0, reason="Red circuit breaker test")
        assert rm.state.drawdown_tier == "red"
        assert rm.state.hwm_red_locked is True

        mode_resp = client.post("/api/system/mode", headers=headers, json={"mode": "live"})
        assert mode_resp.status_code == 403
        assert "HWM RED" in mode_resp.json()["detail"]

        # Audited reset unlocks RED lock cleanly
        reset_resp = client.post(
            "/api/risk/reset-hwm",
            headers=headers,
            json={"reason": "Post-mortem completed and approved"},
        )
        assert reset_resp.status_code == 200
        assert reset_resp.json()["risk"]["drawdown_tier"] == "green"
        assert reset_resp.json()["risk"]["hwm_red_locked"] is False


def test_core_60_satellite_40_capital_allocation_budget(tmp_path: Path) -> None:
    cfg = AppConfig.load()
    repo = SQLiteRepository(tmp_path / "alloc.db")
    repo.initialize()
    try:
        rm = RiskManager(cfg.risk, repo)
        # Satellite cap = 40% of $6,000 = $2,400
        assert rm.core_exposure_cap_usd() == 3600.0
        assert rm.satellite_exposure_cap_usd() == 2400.0

        existing_sat = [
            PaperPosition(
                ticket_id="t_sat",
                strategy_kind=StrategyKind.DIRECTIONAL_TREND,
                symbol="BTC/USDT",
                side=PositionSide.LONG,
                notional_usd=2000.0,
            )
        ]
        # Adding $500 Satellite pushes to $2,500 > $2,400 -> BLOCKED
        sat_ticket = TradeTicket(
            strategy_kind=StrategyKind.DIRECTIONAL_TREND,
            mode=ExecutionMode.PAPER,
            symbol="ETH/USDT",
            title="Exceeds Satellite 40%",
            side=PositionSide.LONG,
            primary_exchange="bybit",
            entry_price=3000.0,
            stop_loss=2900.0,
            notional_usd=500.0,
            quantity=0.166,
            leverage=2.0,
        )
        ok_sat, msg_sat = rm.approve_ticket(sat_ticket, existing_sat)
        assert ok_sat is False
        assert "Satellite 40%" in msg_sat

        # Meanwhile Core Arbitrage $1,000 still has full $3,600 Core headroom -> APPROVED!
        core_ticket = TradeTicket(
            strategy_kind=StrategyKind.ARBITRAGE_FUNDING,
            mode=ExecutionMode.PAPER,
            symbol="SOL/USDT",
            title="Inside Core 60%",
            side=PositionSide.DELTA_NEUTRAL,
            primary_exchange="bybit",
            entry_price=200.0,
            notional_usd=1000.0,
            quantity=5.0,
            leverage=2.0,
        )
        ok_core, _ = rm.approve_ticket(core_ticket, existing_sat)
        assert ok_core is True
    finally:
        repo.close()


def test_free_macro_feeds_parsers_and_macro_agent_refinement(tmp_path: Path) -> None:
    hl_payload = [
        [
            "SOL",
            [
                ["HlPerp", {"fundingRate": "0.00018", "nextFundingTime": 1766000000000}],
                ["BinPerp", {"fundingRate": "0.00010", "nextFundingTime": 1766000000000}],
            ],
        ]
    ]
    parsed_hl = parse_hyperliquid_predicted_fundings(hl_payload)
    assert parsed_hl["SOL/USDT"]["HlPerp"] == 0.00018
    assert parsed_hl["SOL/USDT"]["BinPerp"] == 0.00010

    deribit_payload = {"result": {"data": [[1766000000000, 62.0, 64.0, 61.5, 78.4]]}}
    assert parse_deribit_dvol(deribit_payload) == 78.4
    assert compute_coinbase_premium_bps(100150.0, 100000.0) == 15.0

    # High DVOL (>=75) triggers MACRO CAUTION on Mean Reversion
    cfg = AppConfig.load()
    repo = SQLiteRepository(tmp_path / "macro_council.db")
    repo.initialize()
    try:
        rm = RiskManager(cfg.risk, repo)
        rev_sig = DirectionalSignal(
            exchange="bybit",
            symbol="ETH/USDT",
            strategy_kind=StrategyKind.MEAN_REVERSION,
            timeframe="15m",
            htf_timeframe="1h",
            regime=MarketRegime.RANGING,
            side=PositionSide.LONG,
            order_type=OrderType.LIMIT_MAKER,
            entry_price=3200.0,
            stop_loss=3120.0,
            take_profit=3340.0,
            atr=40.0,
            adx=15.0,
            confidence_score=0.78,
            reason="Lower BB range fade",
        )
        btc_high_dvol = BTCMacroContext(
            btc_price=100000.0,
            btc_15m_zscore=-0.2,
            btc_1h_trend_bias="neutral",
            deribit_dvol=81.5,
            coinbase_premium_bps=14.0,
        )
        dec = evaluate_directional_council(
            signal=rev_sig,
            risk_manager=rm,
            open_positions=[],
            mode=ExecutionMode.PAPER,
            btc_context=btc_high_dvol,
        )
        macro_vote = next(v for v in dec.votes if v.agent_name == "MACRO")
        assert macro_vote.vote == "CAUTION"
        assert "DVOL" in macro_vote.reason
    finally:
        repo.close()


def test_arbitrage_smart_exit_early_spread_tp_two_neg_funding_and_borrow_guard(tmp_path: Path) -> None:
    # 1. Borrow-Rate Guard blocks Spot-Short negative funding without verified borrow rate
    chk_missing = evaluate_borrow_rate_guard(MarketType.SPOT, funding_yield_daily_pct=0.25, borrow_rate_daily_pct=None)
    assert chk_missing.passed is False
    assert chk_missing.severity == DefenseSeverity.BLOCKED

    chk_expensive = evaluate_borrow_rate_guard(MarketType.SPOT, funding_yield_daily_pct=0.10, borrow_rate_daily_pct=0.12)
    assert chk_expensive.passed is False

    chk_viable = evaluate_borrow_rate_guard(MarketType.SPOT, funding_yield_daily_pct=0.25, borrow_rate_daily_pct=0.05)
    assert chk_viable.passed is True

    # 2. Early Spread Take-Profit (>= 2.5x friction) & 2-period negative funding exit
    cfg = AppConfig.load()
    repo = SQLiteRepository(tmp_path / "smart_exit.db")
    repo.initialize()
    try:
        rm = RiskManager(cfg.risk, repo)
        engine = PaperTradingEngine(cfg, repo, rm)

        # Position A: Spread converges strongly -> Early Spread TP closes position cleanly
        pos_tp = PaperPosition(
            ticket_id="t_tp",
            strategy_kind=StrategyKind.ARBITRAGE_SPREAD,
            symbol="SOL/USDT",
            side=PositionSide.DELTA_NEUTRAL,
            notional_usd=1000.0,
            total_fees_usd=0.50,  # est roundtrip friction = $1.00 -> threshold = $2.50 net ($3.50 gross)
            legs=[
                PaperLeg(
                    exchange="mexc",
                    symbol="SOL/USDT",
                    market_type=MarketType.SPOT,
                    side=OrderSide.BUY,
                    order_type=OrderType.LIMIT_MAKER,
                    entry_price=200.0,
                    current_price=200.0,
                    quantity=5.0,
                    notional_usd=1000.0,
                    leverage=1.0,
                ),
                PaperLeg(
                    exchange="bybit",
                    symbol="SOL/USDT",
                    market_type=MarketType.FUTURES,
                    side=OrderSide.SELL,
                    order_type=OrderType.LIMIT_MAKER,
                    entry_price=201.0,
                    current_price=201.0,
                    quantity=5.0,
                    notional_usd=1000.0,
                    leverage=2.0,
                    liquidation_price=295.0,
                ),
            ],
        )
        repo.save_position(pos_tp)

        # Both prices converge to 200.5 -> Long +$2.50, Short +$2.50 => +$5.00 gross (> 3.5x friction!)
        snaps_tp = {
            "SOL/USDT": [
                MarketVenueSnapshot(
                    exchange="mexc",
                    symbol="SOL/USDT",
                    market_type=MarketType.SPOT,
                    ticker=MarketTicker(exchange="mexc", symbol="SOL/USDT", market_type=MarketType.SPOT, last_price=200.5, bid=200.5, ask=200.55, volume_24h_usd=5e7),
                    orderbook=OrderBookSnapshot(exchange="mexc", symbol="SOL/USDT", market_type=MarketType.SPOT, bids=[OrderBookLevel(price=200.5, amount=100.0)], asks=[OrderBookLevel(price=200.55, amount=100.0)]),
                ),
                MarketVenueSnapshot(
                    exchange="bybit",
                    symbol="SOL/USDT",
                    market_type=MarketType.FUTURES,
                    ticker=MarketTicker(exchange="bybit", symbol="SOL/USDT", market_type=MarketType.FUTURES, last_price=200.5, bid=200.45, ask=200.5, volume_24h_usd=2e8),
                    orderbook=OrderBookSnapshot(exchange="bybit", symbol="SOL/USDT", market_type=MarketType.FUTURES, bids=[OrderBookLevel(price=200.45, amount=100.0)], asks=[OrderBookLevel(price=200.5, amount=100.0)]),
                    funding=FundingSnapshot(exchange="bybit", symbol="SOL/USDT", funding_rate=0.0002),
                ),
            ]
        }
        updated_tp = engine.mark_to_market(snaps_tp, accrue_funding_fraction=0.0)
        assert updated_tp[0].status == PositionStatus.CLOSED
        assert "Early Spread Take-Profit" in updated_tp[0].close_reason

        # Position B: 2 consecutive negative funding periods -> Early Funding Reversal Exit
        pos_neg = pos_tp.model_copy(
            update={"position_id": "pos_neg_fund", "status": PositionStatus.OPEN, "close_reason": ""}
        )
        pos_neg.legs[0].entry_price = 200.0
        pos_neg.legs[1].entry_price = 200.0
        repo.save_position(pos_neg)

        snaps_neg = {
            "SOL/USDT": [
                MarketVenueSnapshot(
                    exchange="mexc",
                    symbol="SOL/USDT",
                    market_type=MarketType.SPOT,
                    ticker=MarketTicker(exchange="mexc", symbol="SOL/USDT", market_type=MarketType.SPOT, last_price=200.0, bid=200.0, ask=200.05, volume_24h_usd=5e7),
                    orderbook=OrderBookSnapshot(exchange="mexc", symbol="SOL/USDT", market_type=MarketType.SPOT, bids=[OrderBookLevel(price=200.0, amount=100.0)], asks=[OrderBookLevel(price=200.05, amount=100.0)]),
                ),
                MarketVenueSnapshot(
                    exchange="bybit",
                    symbol="SOL/USDT",
                    market_type=MarketType.FUTURES,
                    ticker=MarketTicker(exchange="bybit", symbol="SOL/USDT", market_type=MarketType.FUTURES, last_price=200.0, bid=199.95, ask=200.0, volume_24h_usd=2e8),
                    orderbook=OrderBookSnapshot(exchange="bybit", symbol="SOL/USDT", market_type=MarketType.FUTURES, bids=[OrderBookLevel(price=199.95, amount=100.0)], asks=[OrderBookLevel(price=200.0, amount=100.0)]),
                    funding=FundingSnapshot(exchange="bybit", symbol="SOL/USDT", funding_rate=-0.0004),
                ),
            ]
        }
        r1 = engine.mark_to_market(snaps_neg, accrue_funding_fraction=1.0)
        assert r1[0].status == PositionStatus.OPEN
        assert r1[0].consecutive_neg_funding_periods == 1

        r2 = engine.mark_to_market(snaps_neg, accrue_funding_fraction=1.0)
        assert r2[0].status == PositionStatus.CLOSED
        assert "Early Funding Reversal Exit" in r2[0].close_reason
    finally:
        repo.close()


def test_isolated_manual_sniper_channel_cooldown_and_independent_commands(tmp_path: Path) -> None:
    # 1. Global hourly FOMO cap (max 6 alerts/hour) works strictly
    guard = AlertCooldownGuard(default_cooldown_seconds=540, max_per_hour=6)
    t0 = datetime(2026, 12, 19, 12, 0, tzinfo=timezone.utc)
    for i in range(6):
        assert guard.should_send(f"sniper:COIN{i}:long", now=t0 + timedelta(seconds=i * 10)) is True
    assert guard.should_send("sniper:COIN99:long", now=t0 + timedelta(minutes=5)) is False
    assert guard.sent_last_hour(now=t0 + timedelta(minutes=5)) == 6
    # After 1 hour window expires, sending resumes
    assert guard.should_send("sniper:COIN99:long", now=t0 + timedelta(hours=1, minutes=2)) is True

    # 2. /sniper on|off|status is 100% isolated from Auto-Bot /pause
    env = EnvSettings(
        DATABASE_PATH=str(tmp_path / "sniper_iso.db"),
        DASHBOARD_API_TOKEN="sniper-token",
        TELEGRAM_ALLOWED_USER_IDS="123456",
        SNIPER_ALERTS_ENABLED=False,
    )
    cfg = AppConfig.load(env=env)
    app = create_app(cfg, enable_background_tasks=False)

    with TestClient(app) as client:
        platform = app.state.platform
        import asyncio

        assert platform.sniper_enabled is False
        assert platform.risk.state.paused is False

        reply_on = asyncio.run(platform.telegram.handle_incoming_command(123456, "/sniper on"))
        assert reply_on is not None and "ON" in reply_on
        assert platform.sniper_enabled is True
        assert platform.risk.state.paused is False  # Auto-Bot untouched!

        # Pausing Auto-Bot does NOT turn off Manual Sniper
        asyncio.run(platform.telegram.handle_incoming_command(123456, "/pause"))
        assert platform.risk.state.paused is True
        assert platform.sniper_enabled is True

        reply_off = asyncio.run(platform.telegram.handle_incoming_command(123456, "/sniper off"))
        assert reply_off is not None and "OFF" in reply_off
        assert platform.sniper_enabled is False

        # Read-only endpoints work cleanly
        sniper_resp = client.get("/api/sniper/latest")
        assert sniper_resp.status_code == 200
        assert sniper_resp.json()["isolated_from_autobot"] is True

        macro_resp = client.get("/api/macro")
        assert macro_resp.status_code == 200
        assert "macro_feeds" in macro_resp.json()
        assert "btc_context" in macro_resp.json()
