"""Production Hardening (Batch 2B) tests: Strict No-Synthetic, CLOID, ADL 1-Leg Auto-Flatten, Dead-Man's Switch, Live Kill Switch, L2 Recorder & Preflight CLI."""

from __future__ import annotations

import importlib.util
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Dict, List, Optional

import pytest
from fastapi.testclient import TestClient

from binhphap.api.server import TradingPlatform, create_app
from binhphap.config.settings import AppConfig, EnvSettings
from binhphap.core.domain import (
    Candle,
    FundingSnapshot,
    MarketTicker,
    MarketVenueSnapshot,
    OrderBookLevel,
    OrderBookSnapshot,
)
from binhphap.core.enums import DefenseSeverity, MarketType, OrderSide, OrderType, PositionStatus
from binhphap.exchanges.market_hub import MarketDataHub
from binhphap.exchanges.synthetic_provider import generate_synthetic_venue_snapshots
from binhphap.execution.live_engine import (
    LiveExecutionEngine,
    is_live_position,
    make_deterministic_cloid,
)
from binhphap.risk.manager import RiskManager
from binhphap.storage.sqlite_repo import SQLiteRepository
from binhphap.strategies.arbitrage_v2 import SmartArbitrageV2Engine


class _OfflineAdapter:
    """Stub exchange adapter simulating complete network outage / venue timeout."""

    def __init__(self, exchange_id: str) -> None:
        self.exchange_id = exchange_id

    async def fetch_ticker(self, symbol: str, market_type: MarketType) -> Optional[MarketTicker]:
        _ = (symbol, market_type)
        return None

    async def fetch_orderbook(self, symbol: str, market_type: MarketType, depth: int = 20) -> Optional[OrderBookSnapshot]:
        _ = (symbol, market_type, depth)
        return None

    async def fetch_funding(self, symbol: str) -> Optional[FundingSnapshot]:
        _ = symbol
        return None

    async def fetch_ohlcv(self, symbol: str, timeframe: str = "15m", limit: int = 400) -> List[Candle]:
        _ = (symbol, timeframe, limit)
        return []

    async def close(self) -> None:
        return None


class _SurvivalMockClient:
    """Mock live client supporting Deterministic CLOID inspection, ADL simulation, and Dead-Man's Switch."""

    def __init__(self, remote_positions: Optional[List[Dict[str, object]]] = None) -> None:
        self.remote_positions: List[Dict[str, object]] = remote_positions or []
        self.orders: List[Dict[str, object]] = []
        self.dead_man_calls: List[Dict[str, object]] = []

    async def prepare_futures_account(self, exchange: str, symbol: str, leverage: float) -> None:
        _ = (exchange, symbol, leverage)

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
                "params": dict(params),
            }
        )
        return {"id": f"ord_{len(self.orders)}", "status": "closed", "filled": amount, "average": price or 195.0}

    async def fetch_order(
        self,
        exchange: str,
        order_id: str,
        symbol: str,
        market_type: MarketType,
    ) -> Dict[str, object]:
        _ = (exchange, order_id, symbol, market_type)
        return {"id": order_id, "status": "closed", "filled": 1.0, "average": 195.0}

    async def cancel_order(self, exchange: str, order_id: str, symbol: str, market_type: MarketType) -> None:
        _ = (exchange, order_id, symbol, market_type)

    async def fetch_open_positions(self, exchange: str) -> List[Dict[str, object]]:
        return [p for p in self.remote_positions if p.get("exchange") == exchange]

    async def arm_dead_man_switch(self, exchange: str, timeout_ms: int = 90000) -> str:
        self.dead_man_calls.append({"exchange": exchange, "timeout_ms": timeout_ms})
        return "armed" if exchange in ("bybit", "binance", "okx") else "unsupported"


@pytest.mark.asyncio
async def test_strict_no_synthetic_mode_and_prod_api_guard(tmp_path: Path) -> None:
    # 1. Default ALLOW_SYNTHETIC_FALLBACK=false never fabricates prices when exchanges are offline
    env = EnvSettings(
        APP_ENV="dev",
        ALLOW_SYNTHETIC_FALLBACK=False,
        DATABASE_PATH=str(tmp_path / "strict_dev.db"),
    )
    cfg = AppConfig.load(env=env)
    hub = MarketDataHub(cfg)
    assert hub.allow_synthetic_fallback is False
    hub._adapters = {"bybit": _OfflineAdapter("bybit"), "mexc": _OfflineAdapter("mexc")}

    snaps, is_synth = await hub.fetch_arbitrage_market_snapshot(symbols=["SOL/USDT"], prefer_live=True)
    assert is_synth is False
    assert hub.live_feed_offline is True
    assert snaps["SOL/USDT"] == []

    candles, c_synth = await hub.fetch_ohlcv("bybit", "SOL/USDT", "15m", limit=120, prefer_live=True)
    assert c_synth is False
    assert candles == []

    # 2. APP_ENV=prod force-disables synthetic even if env tries to set ALLOW_SYNTHETIC_FALLBACK=true
    prod_env = EnvSettings(
        APP_ENV="prod",
        ALLOW_SYNTHETIC_FALLBACK=True,
        DASHBOARD_API_TOKEN="prod-super-secure-token-abcdef123456",
        DATABASE_PATH=str(tmp_path / "strict_prod.db"),
    )
    prod_cfg = AppConfig.load(env=prod_env)
    app = create_app(prod_cfg, enable_background_tasks=False)
    assert app.state.platform.hub.allow_synthetic_fallback is False

    with TestClient(app) as client:
        assert client.get("/api/radar?prefer_live=false").status_code == 403
        assert client.get("/api/market/candles?prefer_live=false").status_code == 403
        assert client.get("/api/signals/scan-directional?prefer_live=false").status_code == 403
        assert (
            client.post(
                "/api/backtest/compare",
                json={"exchange": "bybit", "symbol": "BTC/USDT", "prefer_live_data": False},
            ).status_code
            == 403
        )
        readiness = client.get("/api/system/readiness").json()
        assert readiness["allow_synthetic_fallback"] is False
        assert "live_survival_ready" in readiness
        assert "l2_recorded_snapshots" in readiness


def test_deterministic_cloid_format_and_idempotency() -> None:
    c1 = make_deterministic_cloid("tkt_abc12345", "primary", "buy", attempt=0)
    c2 = make_deterministic_cloid("tkt_abc12345", "primary", "buy", attempt=0)
    c3 = make_deterministic_cloid("tkt_abc12345", "hedge", "sell", attempt=0)
    assert c1 == c2
    assert c1 != c3
    assert len(c1) <= 28
    assert re.match(r"^bp_[a-z0-9]{1,4}_[0-9a-f]{16}$", c1)


@pytest.mark.asyncio
async def test_adl_one_leg_arbitrage_auto_flatten_on_reconcile(tmp_path: Path) -> None:
    env = EnvSettings(LIVE_TRADING_ENABLED=True, DATABASE_PATH=str(tmp_path / "adl.db"))
    cfg = AppConfig.load(env=env)
    repo = SQLiteRepository(tmp_path / "adl.db")
    repo.initialize()
    try:
        rm = RiskManager(cfg.risk, repo)
        mock_client = _SurvivalMockClient()
        live = LiveExecutionEngine(cfg, repo, rm, mock_client)

        now = datetime(2026, 12, 19, 12, 0, tzinfo=timezone.utc)
        snaps = generate_synthetic_venue_snapshots(["SOL/USDT"], ["mexc", "bybit", "binance"], now)
        # Choose a 2-leg opportunity with at least one Futures leg
        opps = [
            o
            for o in SmartArbitrageV2Engine(cfg).scan(snaps, notional_usd=500.0, now=now)
            if o.auto_executable and o.overall_severity == DefenseSeverity.PASS
        ]
        assert opps
        pos, _, status = await live.execute_arbitrage(opps[0])
        assert status == "LIVE_EXECUTED"
        assert pos is not None
        assert is_live_position(pos) is True
        assert len(mock_client.orders) == 2

        # Simulate ADL: exchange reports 0 open futures positions on all venues -> missing Futures leg!
        mock_client.remote_positions = []
        active_ex = list({lg.exchange for lg in pos.legs})
        report = await live.reconcile_positions(active_ex, auto_flatten_adl_one_leg=True)

        assert report["status"] == "mismatch"
        assert pos.position_id in report["adl_flattened"]

        # Only the remaining leg(s) should be market-flattened (not the already-vanished leg!)
        reloaded = repo.get_position(pos.position_id)
        assert reloaded is not None
        assert reloaded.status == PositionStatus.EMERGENCY_CLOSED
        assert "ADL 1-leg" in reloaded.close_reason
        assert len(mock_client.orders) == 3  # 2 entry orders + 1 emergency close on remaining leg
        audit_events = [a.event_type for a in repo.list_audit_logs(limit=20)]
        assert "ADL_ONE_LEG_EMERGENCY_FLATTEN" in audit_events
    finally:
        repo.close()


@pytest.mark.asyncio
async def test_dead_man_switch_live_kill_switch_and_hwm_red_lock(tmp_path: Path) -> None:
    token = "prod-live-survival-token-987654321"
    env = EnvSettings(
        APP_ENV="dev",
        LIVE_TRADING_ENABLED=True,
        ALLOW_SYNTHETIC_FALLBACK=False,
        BYBIT_API_KEY="dummy-key",
        BYBIT_API_SECRET="dummy-secret",
        DASHBOARD_API_TOKEN=token,
        DATABASE_PATH=str(tmp_path / "survival_api.db"),
    )
    cfg = AppConfig.load(env=env)
    app = create_app(cfg, enable_background_tasks=False)
    platform: TradingPlatform = app.state.platform
    mock_client = _SurvivalMockClient()
    platform.live_engine._client = mock_client

    # Open a real live position through LiveExecutionEngine
    now = datetime(2026, 12, 19, 12, 0, tzinfo=timezone.utc)
    snaps = generate_synthetic_venue_snapshots(["SOL/USDT"], ["mexc", "bybit"], now)
    opps = [
        o
        for o in SmartArbitrageV2Engine(cfg).scan(snaps, notional_usd=500.0, now=now)
        if o.auto_executable and o.overall_severity == DefenseSeverity.PASS
    ]
    pos, _, status = await platform.live_engine.execute_arbitrage(opps[0])
    assert status == "LIVE_EXECUTED" and pos is not None
    assert len(mock_client.orders) == 2

    headers = {"X-API-Token": token}
    with TestClient(app) as client:
        # 1. Dead-Man's Switch endpoint arms supporting venues
        dms = client.post("/api/system/dead-man-switch", headers=headers)
        assert dms.status_code == 200
        dms_map = dms.json()["dead_man_switch"]
        assert dms_map.get("bybit") == "armed"

        # 2. Kill Switch closes LIVE positions via real exchange reduceOnly Market orders!
        ks = client.post("/api/risk/kill-switch", json={"reason": "Live emergency drill"}, headers=headers)
        assert ks.status_code == 200
        assert ks.json()["closed_count"] == 1
        assert len(mock_client.orders) == 4  # 2 entries + 2 reduceOnly close orders

        # 3. HWM RED Lock blocks new live entries and marks readiness not live-ready
        platform.risk.reset_kill_switch("Reset for HWM test")
        platform.risk.record_realized_pnl(-1500.0)  # > 12% drawdown -> HWM RED locked
        assert platform.risk.state.hwm_red_locked is True

        readiness = client.get("/api/system/readiness").json()
        assert readiness["hwm_red_locked"] is True
        assert readiness["ready_for_live"] is False
        assert any("HWM RED" in m for m in readiness["missing_for_live"])

    blocked_pos, _, blocked_msg = await platform.live_engine.execute_arbitrage(opps[0])
    assert blocked_pos is None
    assert "HWM RED" in blocked_msg


def test_l2_microstructure_recorder_and_retention_pruning(tmp_path: Path) -> None:
    db_path = tmp_path / "l2_recorder.db"
    env = EnvSettings(DATABASE_PATH=str(db_path), ALLOW_SYNTHETIC_FALLBACK=False)
    cfg = AppConfig.load(env=env)
    platform = TradingPlatform(cfg, enable_background_tasks=False)
    try:
        now = datetime.now(timezone.utc)
        old_ts = (now - timedelta(days=20)).isoformat()
        fresh_ts = (now - timedelta(days=2)).isoformat()

        saved = platform.repo.save_l2_snapshots(
            [
                {
                    "snapshot_id": "old_snap_1",
                    "captured_at": old_ts,
                    "exchange": "bybit",
                    "symbol": "SOL/USDT",
                    "market_type": "futures",
                    "best_bid": 190.0,
                    "best_ask": 190.1,
                    "vwap_500": 190.12,
                    "obi": 0.15,
                    "funding_rate": 0.0002,
                    "volume_24h_usd": 500_000_000.0,
                },
                {
                    "snapshot_id": "fresh_snap_1",
                    "captured_at": fresh_ts,
                    "exchange": "bybit",
                    "symbol": "SOL/USDT",
                    "market_type": "futures",
                    "best_bid": 195.0,
                    "best_ask": 195.1,
                    "vwap_500": 195.12,
                    "obi": -0.05,
                    "funding_rate": 0.0001,
                    "volume_24h_usd": 520_000_000.0,
                },
            ]
        )
        assert saved == 2
        assert platform.repo.count_l2_snapshots() == 2

        deleted = platform.repo.prune_l2_snapshots(retention_days=14)
        assert deleted == 1
        assert platform.repo.count_l2_snapshots() == 1

        # Test platform live L2 recording hook (writes once per 5m cadence, skips duplicates inside 5m)
        live_snap = MarketVenueSnapshot(
            exchange="bybit",
            symbol="BTC/USDT",
            market_type=MarketType.FUTURES,
            ticker=MarketTicker(
                exchange="bybit",
                symbol="BTC/USDT",
                market_type=MarketType.FUTURES,
                last_price=95000.0,
                bid=94995.0,
                ask=95005.0,
                volume_24h_usd=2_000_000_000.0,
            ),
            orderbook=OrderBookSnapshot(
                exchange="bybit",
                symbol="BTC/USDT",
                market_type=MarketType.FUTURES,
                bids=[OrderBookLevel(price=94995.0, amount=1.0), OrderBookLevel(price=94990.0, amount=2.0)],
                asks=[OrderBookLevel(price=95005.0, amount=1.0), OrderBookLevel(price=95010.0, amount=2.0)],
            ),
            funding=FundingSnapshot(
                exchange="bybit",
                symbol="BTC/USDT",
                funding_rate=0.00015,
                interval_hours=8,
            ),
            is_synthetic=False,
        )
        written_1 = platform._record_live_l2_snapshots({"BTC/USDT": [live_snap]}, now)
        written_2 = platform._record_live_l2_snapshots({"BTC/USDT": [live_snap]}, now + timedelta(seconds=60))
        assert written_1 == 1
        assert written_2 == 0  # Respects 5-minute cadence to prevent DB bloat
        assert platform.repo.count_l2_snapshots() == 2
    finally:
        platform.repo.close()


def test_preflight_live_cli_evaluates_blockers_and_ready_state(tmp_path: Path) -> None:
    script_path = Path(__file__).resolve().parents[1] / "scripts" / "preflight_live.py"
    spec = importlib.util.spec_from_file_location("preflight_live", script_path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)

    # 1. Default paper config: paper_prod_ready=True, live_ready=False with clear blockers
    paper_env = EnvSettings(
        APP_ENV="dev",
        ALLOW_SYNTHETIC_FALLBACK=False,
        LIVE_TRADING_ENABLED=False,
        DASHBOARD_API_TOKEN="change-me-local-dev-token",
        DATABASE_PATH=str(tmp_path / "pf_paper.db"),
    )
    paper_cfg = AppConfig.load(env=paper_env)
    rep1 = mod.evaluate_preflight(paper_cfg, check_network=False)
    assert rep1["paper_prod_ready"] is True
    assert rep1["live_ready"] is False
    assert len(rep1["blockers_for_live"]) >= 2

    # 2. Full production armed config: live_ready=True and zero secrets leaked in report
    secret_val = "ULTRA_SECRET_DO_NOT_LEAK_999"
    prod_env = EnvSettings(
        APP_ENV="prod",
        EXECUTION_MODE="live",
        ALLOW_SYNTHETIC_FALLBACK=False,
        LIVE_TRADING_ENABLED=True,
        BYBIT_API_KEY="BYBIT_KEY_EXAMPLE",
        BYBIT_API_SECRET=secret_val,
        DASHBOARD_API_TOKEN="strong-prod-dashboard-token-0123456789",
        DATABASE_PATH=str(tmp_path / "pf_live.db"),
    )
    prod_cfg = AppConfig.load(env=prod_env)
    rep2 = mod.evaluate_preflight(prod_cfg, check_network=False)
    assert rep2["live_ready"] is True
    assert rep2["blockers_for_live"] == []
    assert rep2["configured_exchanges"] == ["bybit"]
    assert secret_val not in str(rep2)
