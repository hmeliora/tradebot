"""Tests for PaperTradingEngine, Auto Emergency Close, Telegram allowlist, and fail-safe AI Advisor."""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

import pytest

from binhphap.ai.advisor import AIAdvisor
from binhphap.config.settings import AppConfig, EnvSettings
from binhphap.core.domain import OrderBookLevel, OrderBookSnapshot
from binhphap.core.enums import DefenseSeverity, MarketType, PositionStatus
from binhphap.exchanges.synthetic_provider import generate_synthetic_venue_snapshots
from binhphap.execution.paper_engine import PaperTradingEngine
from binhphap.notifications.telegram_bot import TelegramController
from binhphap.risk.manager import RiskManager
from binhphap.storage.sqlite_repo import SQLiteRepository
from binhphap.strategies.arbitrage_v2 import SmartArbitrageV2Engine


def test_paper_open_and_auto_emergency_close_on_pump(tmp_path: Path) -> None:
    cfg = AppConfig.load()
    repo = SQLiteRepository(tmp_path / "paper_test.db")
    repo.initialize()
    try:
        rm = RiskManager(cfg.risk, repo)
        paper = PaperTradingEngine(cfg, repo, rm)
        arb = SmartArbitrageV2Engine(cfg)

        now = datetime(2026, 12, 19, 12, 0, tzinfo=timezone.utc)
        snaps = generate_synthetic_venue_snapshots(["SOL/USDT"], ["mexc", "bybit", "binance"], now)
        opps = [o for o in arb.scan(snaps, notional_usd=500.0, now=now) if o.auto_executable and o.overall_severity == DefenseSeverity.PASS]
        assert len(opps) >= 1

        pos, ticket, status = paper.open_arbitrage_position(opps[0])
        assert status == "OPENED"
        assert pos is not None
        assert len(pos.legs) == 2
        assert pos.status == PositionStatus.OPEN

        # Simulate extreme +40% pump pushing 2x Short Futures leg within <=20% of liquidation
        short_leg = [l for l in pos.legs if l.market_type == MarketType.FUTURES][0]
        pumped_price = short_leg.entry_price * 1.42
        for venue in snaps["SOL/USDT"]:
            venue.ticker.last_price = pumped_price
            venue.orderbook = OrderBookSnapshot(
                exchange=venue.exchange,
                symbol="SOL/USDT",
                market_type=venue.market_type,
                bids=[OrderBookLevel(price=pumped_price * 0.999, amount=1000.0)],
                asks=[OrderBookLevel(price=pumped_price * 1.001, amount=1000.0)],
            )

        updated = paper.mark_to_market(snaps, accrue_funding_fraction=1.0)
        assert len(updated) == 1
        assert updated[0].status == PositionStatus.EMERGENCY_CLOSED
        assert "AUTO EMERGENCY CLOSE" in updated[0].close_reason
        assert rm.state.open_positions_count == 0
    finally:
        repo.close()


@pytest.mark.asyncio
async def test_telegram_allowlist_and_ai_failsafe(tmp_path: Path) -> None:
    env = EnvSettings(
        TELEGRAM_ENABLED=False,
        TELEGRAM_ALLOWED_USER_IDS="111222,333444",
        AI_ENABLED=False,
    )
    repo = SQLiteRepository(tmp_path / "tg_test.db")
    repo.initialize()
    try:
        tg = TelegramController(env, repo)

        async def ok_status() -> str:
            return "STATUS OK"

        tg.register_command("status", ok_status)

        # Unauthorized user must be dropped cleanly
        denied = await tg.handle_incoming_command(999999, "/status")
        assert denied is None

        # Authorized user executes command
        allowed = await tg.handle_incoming_command(111222, "/status")
        assert allowed == "STATUS OK"

        # AI Advisor disabled returns None cleanly without raising
        advisor = AIAdvisor(env)
        assert advisor.is_available is False
    finally:
        repo.close()
