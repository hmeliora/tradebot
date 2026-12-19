"""Tests for local in-web Paper Trading Desk: Quick Order Market/Limit, DCA, TP/SL, Partial Close, and Wallet Refill."""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from binhphap.api.server import create_app
from binhphap.config.settings import AppConfig, EnvSettings
from binhphap.core.domain import (
    MarketTicker,
    MarketVenueSnapshot,
    OrderBookLevel,
    OrderBookSnapshot,
)
from binhphap.core.enums import MarketType, PositionStatus


def _venue_snap(symbol: str, price: float, exchange: str = "bybit") -> MarketVenueSnapshot:
    return MarketVenueSnapshot(
        exchange=exchange,
        symbol=symbol,
        market_type=MarketType.FUTURES,
        ticker=MarketTicker(
            exchange=exchange,
            symbol=symbol,
            market_type=MarketType.FUTURES,
            last_price=price,
            bid=price - 0.05,
            ask=price + 0.05,
            volume_24h_usd=500_000_000.0,
        ),
        orderbook=OrderBookSnapshot(
            exchange=exchange,
            symbol=symbol,
            market_type=MarketType.FUTURES,
            bids=[OrderBookLevel(price=price - 0.05, amount=100.0)],
            asks=[OrderBookLevel(price=price + 0.05, amount=100.0)],
        ),
        is_synthetic=False,
    )


def test_local_quick_order_market_dca_tpsl_partial_close_and_refill(tmp_path: Path) -> None:
    token = "local-desk-secret-token"
    env = EnvSettings(
        DATABASE_PATH=str(tmp_path / "local_desk.db"),
        DASHBOARD_API_TOKEN=token,
        LIVE_TRADING_ENABLED=False,
    )
    cfg = AppConfig.load(env=env)
    app = create_app(cfg, enable_background_tasks=False)
    headers = {"X-API-Token": token}

    with TestClient(app) as client:
        # 1. Open MARKET LONG SOL/USDT @ 200 ($100 margin x 10x = $1,000 notional, qty = 5.0)
        r1 = client.post(
            "/api/paper/manual-order",
            json={
                "exchange": "bybit",
                "symbol": "SOL/USDT",
                "side": "LONG",
                "order_type": "MARKET",
                "margin_usd": 100.0,
                "leverage": 10.0,
                "price": 200.0,
                "take_profit": 230.0,
                "stop_loss": 185.0,
            },
            headers=headers,
        )
        assert r1.status_code == 200
        pos1 = r1.json()["position"]
        assert pos1 is not None
        assert pos1["notional_usd"] == 1000.0
        pos_id = pos1["position_id"]

        # 2. Second MARKET LONG SOL/USDT @ 180 ($100 x 10x = $1,000) -> auto DCA into same position!
        r2 = client.post(
            "/api/paper/manual-order",
            json={
                "exchange": "bybit",
                "symbol": "SOL/USDT",
                "side": "LONG",
                "order_type": "MARKET",
                "margin_usd": 100.0,
                "leverage": 10.0,
                "price": 180.0,
            },
            headers=headers,
        )
        assert r2.status_code == 200
        pos2 = r2.json()["position"]
        assert pos2["position_id"] == pos_id
        assert pos2["notional_usd"] == 2000.0
        assert 188.0 < pos2["legs"][0]["entry_price"] < 191.0  # Weighted average entry

        # 3. Update TP/SL directly on open position
        tpsl = client.put(
            f"/api/paper/positions/{pos_id}/tpsl",
            json={"take_profit": 240.0, "stop_loss": 175.0},
            headers=headers,
        )
        assert tpsl.status_code == 200
        assert tpsl.json()["position"]["take_profit"] == 240.0
        assert tpsl.json()["position"]["stop_loss"] == 175.0

        # 4. Partial close 50% @ mark price 210 -> positive realized PnL, position stays open at 50% size
        pc = client.post(
            f"/api/paper/positions/{pos_id}/close-partial",
            json={"percent": 0.5, "mark_price": 210.0, "reason": "Take half profit"},
            headers=headers,
        )
        assert pc.status_code == 200
        pos_after_half = pc.json()["position"]
        assert pos_after_half["status"] == PositionStatus.OPEN.value
        assert pos_after_half["notional_usd"] == 1000.0
        assert pos_after_half["realized_pnl_usd"] > 0.0

        # 5. Refill paper wallet restores equity cleanly
        app.state.platform.risk.record_realized_pnl(-2500.0)
        assert app.state.platform.risk.state.hwm_red_locked is True
        refill = client.post(
            "/api/paper/wallet/refill",
            json={"target_equity_usd": 10000.0},
            headers=headers,
        )
        assert refill.status_code == 200
        assert refill.json()["risk"]["equity_usd"] == 10000.0
        assert refill.json()["risk"]["hwm_red_locked"] is False


def test_local_pending_limit_order_matches_on_live_tick_and_can_cancel(tmp_path: Path) -> None:
    token = "local-limit-token"
    env = EnvSettings(
        DATABASE_PATH=str(tmp_path / "local_limit.db"),
        DASHBOARD_API_TOKEN=token,
        LIVE_TRADING_ENABLED=False,
    )
    cfg = AppConfig.load(env=env)
    app = create_app(cfg, enable_background_tasks=False)
    headers = {"X-API-Token": token}

    with TestClient(app) as client:
        # Place 2 pending LIMIT LONG orders: one to fill, one to cancel
        o1 = client.post(
            "/api/paper/manual-order",
            json={
                "exchange": "bybit",
                "symbol": "ETH/USDT",
                "side": "LONG",
                "order_type": "LIMIT",
                "margin_usd": 100.0,
                "leverage": 5.0,
                "price": 3000.0,
                "stop_loss": 2900.0,
                "take_profit": 3200.0,
            },
            headers=headers,
        )
        assert o1.status_code == 200
        assert o1.json()["status"] == "LIMIT_PLACED"

        o2 = client.post(
            "/api/paper/manual-order",
            json={
                "exchange": "bybit",
                "symbol": "BTC/USDT",
                "side": "SHORT",
                "order_type": "LIMIT",
                "margin_usd": 100.0,
                "leverage": 5.0,
                "price": 120000.0,
            },
            headers=headers,
        )
        assert o2.status_code == 200
        o2_id = o2.json()["order"]["order_id"]

        listed = client.get("/api/paper/orders").json()["orders"]
        assert len(listed) == 2

        # Cancel second pending order
        canceled = client.delete(f"/api/paper/orders/{o2_id}", headers=headers)
        assert canceled.status_code == 200
        assert len(client.get("/api/paper/orders").json()["orders"]) == 1

        # Live tick drops to 2995 -> automatically fills ETH/USDT LIMIT LONG @ 3000 with Maker fee!
        app.state.platform.paper.mark_to_market({"ETH/USDT": [_venue_snap("ETH/USDT", 2995.0)]})
        assert len(client.get("/api/paper/orders").json()["orders"]) == 0
        open_pos = client.get("/api/paper/positions?open_only=true").json()["positions"]
        assert len(open_pos) == 1
        assert open_pos[0]["symbol"] == "ETH/USDT"
        assert open_pos[0]["legs"][0]["entry_price"] == 3000.0


def test_wallet_refill_blocked_when_live_armed(tmp_path: Path) -> None:
    token = "prod-live-block-refill-token-123456"
    env = EnvSettings(
        DATABASE_PATH=str(tmp_path / "live_no_refill.db"),
        DASHBOARD_API_TOKEN=token,
        LIVE_TRADING_ENABLED=True,
    )
    cfg = AppConfig.load(env=env)
    app = create_app(cfg, enable_background_tasks=False)
    with TestClient(app) as client:
        resp = client.post(
            "/api/paper/wallet/refill",
            json={"target_equity_usd": 10000.0},
            headers={"X-API-Token": token},
        )
        assert resp.status_code == 403
