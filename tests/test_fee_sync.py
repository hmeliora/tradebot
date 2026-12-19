"""Unit and integration tests for FeeSyncService, MEXC Fee Floor Guard, and outlier protection."""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from binhphap.api.server import create_app
from binhphap.config.models import ExchangeFeeConfig
from binhphap.config.settings import AppConfig, EnvSettings
from binhphap.core.enums import MarketType
from binhphap.exchanges.fee_sync import apply_fee_update_safely


def test_mexc_futures_fee_floor_guard_blocks_zero_fee_public_trap() -> None:
    mexc_cfg = ExchangeFeeConfig(
        ccxt_id="mexc",
        enforce_futures_fee_floor=True,
        spot_maker_fee=0.0,
        spot_taker_fee=0.0005,
        futures_maker_fee=0.0006,
        futures_taker_fee=0.0008,
    )
    # Simulate stale CCXT public metadata reporting 0% / 0.02% web promo fees for MEXC Futures
    ok, note = apply_fee_update_safely(
        fee_cfg=mexc_cfg,
        market_type=MarketType.FUTURES,
        fetched_maker=0.0,
        fetched_taker=0.0002,
        is_private_account=False,
        floor_futures_maker=0.0006,
        floor_futures_taker=0.0008,
    )
    assert ok is True
    assert "safe API floor" in note
    assert mexc_cfg.futures_maker_fee == 0.0006
    assert mexc_cfg.futures_taker_fee == 0.0008


def test_private_vip_fee_sync_updates_bybit_and_rejects_outliers() -> None:
    bybit_cfg = ExchangeFeeConfig(
        ccxt_id="bybit",
        enforce_futures_fee_floor=False,
        spot_maker_fee=0.001,
        spot_taker_fee=0.001,
        futures_maker_fee=0.0002,
        futures_taker_fee=0.00055,
    )
    # VIP account tier returns lower real fee -> accepted
    ok, _ = apply_fee_update_safely(
        fee_cfg=bybit_cfg,
        market_type=MarketType.FUTURES,
        fetched_maker=0.0001,
        fetched_taker=0.0004,
        is_private_account=True,
        floor_futures_maker=0.0002,
        floor_futures_taker=0.00055,
    )
    assert ok is True
    assert bybit_cfg.futures_maker_fee == 0.0001
    assert bybit_cfg.futures_taker_fee == 0.0004

    # Corrupt outlier (50% fee or NaN) -> rejected cleanly
    bad, _ = apply_fee_update_safely(
        fee_cfg=bybit_cfg,
        market_type=MarketType.FUTURES,
        fetched_maker=0.5,
        fetched_taker=float("nan"),
        is_private_account=True,
        floor_futures_maker=0.0002,
        floor_futures_taker=0.00055,
    )
    assert bad is False
    assert bybit_cfg.futures_maker_fee == 0.0001


def test_sync_fees_api_requires_auth_and_exposes_status(tmp_path: Path) -> None:
    env = EnvSettings(
        DATABASE_PATH=str(tmp_path / "fee_api.db"),
        DASHBOARD_API_TOKEN="fee-sync-token",
    )
    cfg = AppConfig.load(env=env)
    app = create_app(cfg, enable_background_tasks=False)

    with TestClient(app) as client:
        # Unauthenticated call rejected
        assert client.post("/api/system/sync-fees").status_code == 401

        # Health includes fee_sync_status map
        health = client.get("/api/health").json()
        assert "fee_sync_status" in health
        assert health["fee_sync_status"]["mexc"]["source"] == "CONFIG_YAML"
        assert health["fee_matrix"]["mexc"]["futures_maker_pct"] == 0.06
