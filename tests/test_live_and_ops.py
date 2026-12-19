"""Tests for LiveExecutionEngine (Maker-Taker rollback, reconciliation), AlertCooldownGuard, and CSV/Telegram ops."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Dict, List, Optional

import pytest
from fastapi.testclient import TestClient

from binhphap.api.server import create_app
from binhphap.config.settings import AppConfig, EnvSettings
from binhphap.core.enums import DefenseSeverity, MarketType, OrderSide, OrderType, PositionStatus
from binhphap.exchanges.synthetic_provider import generate_synthetic_venue_snapshots
from binhphap.execution.live_engine import LiveExecutionEngine, convert_base_to_exchange_amount
from binhphap.notifications.cooldown import AlertCooldownGuard
from binhphap.risk.manager import RiskManager
from binhphap.storage.sqlite_repo import SQLiteRepository
from binhphap.strategies.arbitrage_v2 import SmartArbitrageV2Engine


class MockLiveClient:
    def __init__(
        self,
        fail_second_leg: bool = False,
        partial_timeout_qty: Optional[float] = None,
        remote_positions: Optional[List[Dict[str, object]]] = None,
    ) -> None:
        self.fail_second_leg = fail_second_leg
        self.partial_timeout_qty = partial_timeout_qty
        self.remote_positions = remote_positions or []
        self.orders: List[Dict[str, object]] = []
        self.canceled_orders: List[str] = []
        self.prepared_accounts: List[str] = []

    async def prepare_futures_account(self, exchange: str, symbol: str, leverage: float) -> None:
        self.prepared_accounts.append(f"{exchange}:{symbol}:{leverage}")

    async def create_order(
        self,
        exchange: str,
        symbol: str,
        market_type: MarketType,
        side: OrderSide,
        order_type: OrderType,
        amount: float,
        price: Optional[float],
        client_order_id: str,
        params: Dict[str, object],
    ) -> Dict[str, object]:
        self.orders.append(
            {
                "exchange": exchange,
                "symbol": symbol,
                "market_type": market_type.value,
                "side": side.value,
                "type": order_type.value,
                "amount": amount,
                "cid": client_order_id,
            }
        )
        if self.fail_second_leg and len(self.orders) == 2:
            raise RuntimeError("Simulated hedge exchange timeout")
        if self.partial_timeout_qty is not None and len(self.orders) == 1:
            return {"id": "ord_partial_1", "status": "open", "filled": self.partial_timeout_qty, "average": price or 195.0}
        return {"id": f"ord_{len(self.orders)}", "status": "closed", "filled": amount, "average": price or 195.0}

    async def fetch_order(
        self,
        exchange: str,
        order_id: str,
        symbol: str,
        market_type: MarketType,
    ) -> Dict[str, object]:
        _ = (exchange, order_id, symbol, market_type)
        return {"id": order_id, "status": "open", "filled": self.partial_timeout_qty or 0.0, "average": 195.0}

    async def cancel_order(self, exchange: str, order_id: str, symbol: str, market_type: MarketType) -> None:
        _ = (exchange, symbol, market_type)
        self.canceled_orders.append(order_id)

    async def fetch_open_positions(self, exchange: str) -> List[Dict[str, object]]:
        return [p for p in self.remote_positions if p.get("exchange") == exchange]


@pytest.mark.asyncio
async def test_live_engine_maker_taker_rollback_on_hedge_failure(tmp_path: Path) -> None:
    env = EnvSettings(LIVE_TRADING_ENABLED=True, DATABASE_PATH=str(tmp_path / "live_rb.db"))
    cfg = AppConfig.load(env=env)
    repo = SQLiteRepository(tmp_path / "live_rb.db")
    repo.initialize()
    try:
        rm = RiskManager(cfg.risk, repo)
        mock_client = MockLiveClient(fail_second_leg=True)
        live = LiveExecutionEngine(cfg, repo, rm, mock_client)

        now = datetime(2026, 12, 19, 12, 0, tzinfo=timezone.utc)
        snaps = generate_synthetic_venue_snapshots(["SOL/USDT"], ["mexc", "bybit", "binance"], now)
        opps = [
            o
            for o in SmartArbitrageV2Engine(cfg).scan(snaps, notional_usd=500.0, now=now)
            if o.auto_executable and o.overall_severity == DefenseSeverity.PASS
        ]
        assert opps

        pos, _, status = await live.execute_arbitrage(opps[0])
        assert pos is None
        assert "LEGGING_ROLLBACK_EXECUTED" in status
        # Order 1: primary leg, Order 2: failed hedge attempt, Order 3: market rollback of primary leg
        assert len(mock_client.orders) == 3
        assert mock_client.orders[2]["type"] == "market"
        assert mock_client.orders[2]["side"] != mock_client.orders[0]["side"]
    finally:
        repo.close()


@pytest.mark.asyncio
async def test_live_engine_success_and_startup_reconciliation(tmp_path: Path) -> None:
    env = EnvSettings(LIVE_TRADING_ENABLED=True, DATABASE_PATH=str(tmp_path / "live_ok.db"))
    cfg = AppConfig.load(env=env)
    repo = SQLiteRepository(tmp_path / "live_ok.db")
    repo.initialize()
    try:
        rm = RiskManager(cfg.risk, repo)
        mock_client = MockLiveClient(
            fail_second_leg=False,
            remote_positions=[{"exchange": "bybit", "symbol": "DOGE/USDT:USDT", "contracts": 100.0}],
        )
        live = LiveExecutionEngine(cfg, repo, rm, mock_client)

        now = datetime(2026, 12, 19, 12, 0, tzinfo=timezone.utc)
        snaps = generate_synthetic_venue_snapshots(["SOL/USDT"], ["mexc", "bybit"], now)
        opps = [
            o
            for o in SmartArbitrageV2Engine(cfg).scan(snaps, notional_usd=500.0, now=now)
            if o.auto_executable and o.overall_severity == DefenseSeverity.PASS
        ]
        pos, _, status = await live.execute_arbitrage(opps[0])
        assert status == "LIVE_EXECUTED"
        assert pos is not None and pos.status == PositionStatus.OPEN

        reconcile = await live.reconcile_startup_positions(["bybit", "mexc"])
        assert reconcile["status"] == "mismatch"
        assert any("ORPHANED_ON_EXCHANGE: bybit DOGE/USDT" in m for m in reconcile["mismatches"])
    finally:
        repo.close()


def test_alert_cooldown_guard_blocks_duplicate_spam() -> None:
    guard = AlertCooldownGuard(default_cooldown_seconds=600)
    t0 = datetime(2026, 12, 19, 12, 0, tzinfo=timezone.utc)
    assert guard.should_send("arb:PEPE/USDT:red_alert", now=t0) is True
    assert guard.should_send("arb:PEPE/USDT:red_alert", now=t0 + timedelta(seconds=120)) is False
    assert guard.should_send("arb:PEPE/USDT:red_alert", now=t0 + timedelta(seconds=601)) is True


def test_csv_export_telegram_test_and_reconcile_api(tmp_path: Path) -> None:
    env = EnvSettings(
        DATABASE_PATH=str(tmp_path / "ops_api.db"),
        DASHBOARD_API_TOKEN="ops-token",
        TELEGRAM_ENABLED=False,
        LIVE_TRADING_ENABLED=False,
    )
    cfg = AppConfig.load(env=env)
    app = create_app(cfg, enable_background_tasks=False)
    headers = {"X-API-Token": "ops-token"}

    with TestClient(app) as client:
        tg = client.post("/api/telegram/test", headers=headers)
        assert tg.status_code == 200
        assert "TRADE PRO MAX TEST" in tg.json()["preview"]

        rec = client.post("/api/system/reconcile", headers=headers)
        assert rec.status_code == 200
        assert rec.json()["status"] == "skipped"

        csv_resp = client.get("/api/export/positions.csv")
        assert csv_resp.status_code == 200
        assert "text/csv" in csv_resp.headers["content-type"]
        assert "position_id,symbol,strategy_kind" in csv_resp.text


def test_prod_fail_fast_rejects_default_or_weak_token() -> None:
    weak_env = EnvSettings(APP_ENV="prod", DASHBOARD_API_TOKEN="change-me-local-dev-token")
    with pytest.raises(ValueError, match="PRODUCTION SECURITY ERROR"):
        AppConfig.load(env=weak_env)

    strong_env = EnvSettings(APP_ENV="prod", DASHBOARD_API_TOKEN="super-strong-prod-token-1234567890")
    loaded = AppConfig.load(env=strong_env)
    assert loaded.env.app_env == "prod"


def test_contract_size_conversion_for_okx_mexc_futures() -> None:
    # OKX/MEXC contractSize = 10 base units per contract -> 50 base units = 5 contracts
    assert convert_base_to_exchange_amount(50.0, MarketType.FUTURES, contract_size=10.0) == 5.0
    # Spot always stays in base units
    assert convert_base_to_exchange_amount(50.0, MarketType.SPOT, contract_size=10.0) == 50.0


@pytest.mark.asyncio
async def test_live_engine_partial_maker_fill_cancels_remainder_and_hedges_exact_fill(tmp_path: Path) -> None:
    env = EnvSettings(LIVE_TRADING_ENABLED=True, DATABASE_PATH=str(tmp_path / "live_part.db"))
    cfg = AppConfig.load(env=env)
    repo = SQLiteRepository(tmp_path / "live_part.db")
    repo.initialize()
    try:
        rm = RiskManager(cfg.risk, repo)
        mock_client = MockLiveClient(partial_timeout_qty=1.2)
        live = LiveExecutionEngine(cfg, repo, rm, mock_client, poll_interval_seconds=0.01)

        now = datetime(2026, 12, 19, 12, 0, tzinfo=timezone.utc)
        snaps = generate_synthetic_venue_snapshots(["SOL/USDT"], ["mexc", "bybit"], now)
        opps = [
            o
            for o in SmartArbitrageV2Engine(cfg).scan(snaps, notional_usd=500.0, now=now)
            if o.auto_executable and o.overall_severity == DefenseSeverity.PASS
        ]
        # Force short timeout for fast unit test
        from unittest.mock import patch
        from binhphap.defenses.legging_guard import build_maker_taker_execution_plan as orig_plan

        with patch(
            "binhphap.execution.live_engine.build_maker_taker_execution_plan",
            side_effect=lambda l, s: orig_plan(l, s, rollback_timeout_seconds=0.03),
        ):
            pos, _, status = await live.execute_arbitrage(opps[0])

        assert status == "LIVE_EXECUTED"
        assert pos is not None
        assert "ord_partial_1" in mock_client.canceled_orders
        # Hedge leg must match exact partial fill (1.2), NOT full requested qty!
        assert mock_client.orders[1]["amount"] == 1.2
        assert len(mock_client.prepared_accounts) >= 1

        closed = await live.close_live_position(pos, reason="Test Emergency")
        assert closed.status == PositionStatus.EMERGENCY_CLOSED
        assert len(mock_client.orders) == 4  # 2 entry + 2 reduceOnly close legs
    finally:
        repo.close()
