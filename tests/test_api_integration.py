"""End-to-end integration tests for FastAPI backend, auth guard, Radar, Paper, Kill Switch, and Backtest."""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from binhphap.api.server import create_app
from binhphap.config.settings import AppConfig, EnvSettings


def _create_test_client(tmp_path: Path) -> TestClient:
    env = EnvSettings(
        APP_ENV="dev",
        EXECUTION_MODE="paper",
        DATABASE_PATH=str(tmp_path / "api_integration.db"),
        DASHBOARD_API_TOKEN="secret-test-token",
        ALLOW_SYNTHETIC_FALLBACK=True,
        LIVE_TRADING_ENABLED=False,
        TELEGRAM_ENABLED=False,
        AI_ENABLED=False,
    )
    cfg = AppConfig.load(env=env)
    app = create_app(cfg, enable_background_tasks=False)
    return TestClient(app)


def test_dashboard_health_auth_radar_paper_and_backtest_flow(tmp_path: Path) -> None:
    headers = {"X-API-Token": "secret-test-token"}
    with _create_test_client(tmp_path) as client:
        # 1. Pure-white Trade Pro Max dashboard HTML served at root
        home = client.get("/")
        assert home.status_code == 200
        assert "Trade Pro Max" in home.text

        # 2. Health check exposes config-driven fee matrix
        health = client.get("/api/health").json()
        assert health["status"] == "ok"
        assert health["fee_matrix"]["mexc"]["spot_maker_pct"] == 0.0
        assert health["fee_matrix"]["mexc"]["futures_taker_pct"] == 0.08

        # 3. Auth guard rejects unauthenticated mutating request
        unauth = client.post("/api/risk/kill-switch", json={"reason": "hack"})
        assert unauth.status_code == 401

        # 4. LIVE mode remains locked when LIVE_TRADING_ENABLED=false
        live_lock = client.post("/api/system/mode", json={"mode": "live"}, headers=headers)
        assert live_lock.status_code == 403

        # 5. Radar scan (deterministic demo mode) -> open Paper position -> verify -> Kill Switch closes it
        radar = client.get("/api/radar?notional_usd=500&prefer_live=false&refresh=true").json()
        assert radar["is_synthetic"] is True
        exec_opps = [o for o in radar["opportunities"] if o["auto_executable"] and o["overall_severity"] == "pass"]
        assert len(exec_opps) >= 1

        opened = client.post(
            "/api/paper/open-arb",
            json={"opportunity_id": exec_opps[0]["opportunity_id"], "notional_usd": 500.0},
            headers=headers,
        )
        assert opened.status_code == 200
        assert opened.json()["position"] is not None
        assert "TRADE PRO MAX" in opened.json()["telegram_preview"]

        # Trigger Kill Switch -> emergency closes open position
        ks = client.post("/api/risk/kill-switch", json={"reason": "Integration test"}, headers=headers)
        assert ks.status_code == 200
        assert ks.json()["closed_count"] == 1
        assert ks.json()["risk"]["kill_switch_active"] is True

        # 6. Backtest comparison API (M15 Trend vs M5 Scalp vs M15 Mean Reversion)
        bt = client.post(
            "/api/backtest/compare",
            json={
                "exchange": "bybit",
                "symbol": "BTC/USDT",
                "initial_capital_usd": 10000.0,
                "prefer_live_data": False,
            },
        )
        assert bt.status_code == 200
        body = bt.json()
        assert len(body["results"]) == 3
        assert body["verdict"]


def test_cross_paper_switch_is_private_and_persistent(tmp_path):
    path = "/api/sniper/cross-paper"
    with _create_test_client(tmp_path) as client:
        state = client.get(path).json()
        assert state["balance"] == 1000 and not state["enabled"]
        assert [w["equity"] for w in state["wallets"]] == [1000,1000,1000]
        assert client.post(path, json={"enabled": True}).status_code in (401, 403)
        response = client.post(path, headers={"X-API-Token": "secret-test-token"}, json={"enabled": True})
        assert response.json()["enabled"]
    with _create_test_client(tmp_path) as client:
        assert client.get("/api/sniper/latest").json()["cross_paper"]["enabled"]


def test_sniper_fees_round_trip_and_replay_auth(tmp_path):
    headers = {"X-API-Token": "secret-test-token"}
    with _create_test_client(tmp_path) as client:
        platform = client.app.state.platform
        platform.env_file_path = tmp_path/"test.env"
        url = "/api/settings/update"
        values = {"sniper_default_taker_bps":4.5,"sniper_web_fees_bps":{"SOL/USDT":0,"BTC/USDT":2.5},
                  "sniper_risk_usd":12,"sniper_telegram_min_score":79}
        assert client.post(url,json=values,headers=headers).status_code==200
        assert EnvSettings(_env_file=platform.env_file_path).sniper_web_fees_bps==values["sniper_web_fees_bps"]
        assert client.get("/api/sniper/cross-paper").json()["threshold"]==79
        assert client.get("/api/sniper/cross-paper").json()["default_taker_bps"]==4.5
        assert EnvSettings(_env_file=platform.env_file_path).sniper_default_taker_bps==4.5
        for bad in (0,-1,100):
            assert client.post(url,json={"sniper_default_taker_bps":bad},headers=headers).status_code==422
        for fees in ({"SOL/USDT":-1},{"BTC":0},{"SOL/USDT":100}):
            assert client.post(url,json={"sniper_web_fees_bps":fees},headers=headers).status_code==422
        audit = "/api/sniper/v8/evaluation?cutoff=0"
        assert client.get(audit).status_code in (401,403)
        assert client.get(audit,headers=headers).json()["status"]=="INSUFFICIENT_DATA"
        assert client.get("/api/sniper/v8/replay?snapshot_id=unknown",headers=headers).status_code==404
