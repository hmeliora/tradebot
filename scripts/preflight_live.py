#!/usr/bin/env python3
"""Production Preflight Diagnostic CLI for Trade Pro Max (Binh Phap V3.3).

Validates security guardrails, strict no-synthetic enforcement, exchange API credentials
(masked — never printing secrets), MEXC Futures fee floor, SQLite WAL integrity, HWM lock
state, and optional live exchange connectivity before arming production/LIVE trading.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sqlite3
import sys
from pathlib import Path
from typing import Dict, List, Optional

ROOT_DIR = Path(__file__).resolve().parents[1]
SRC_DIR = ROOT_DIR / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from binhphap.config.settings import AppConfig, EnvSettings
from binhphap.exchanges.market_hub import MarketDataHub
from binhphap.storage.sqlite_repo import SQLiteRepository


def _check_sqlite_wal(db_path: Path) -> Dict[str, object]:
    repo = SQLiteRepository(db_path)
    repo.initialize()
    try:
        conn = sqlite3.connect(str(db_path), timeout=5.0)
        try:
            journal_mode = str(conn.execute("PRAGMA journal_mode;").fetchone()[0]).lower()
            integrity = str(conn.execute("PRAGMA integrity_check;").fetchone()[0]).lower()
        finally:
            conn.close()
        risk_state = repo.load_risk_state()
        l2_count = repo.count_l2_snapshots()
        return {
            "ok": journal_mode == "wal" and integrity == "ok",
            "journal_mode": journal_mode,
            "integrity": integrity,
            "l2_recorded_snapshots": l2_count,
            "hwm_red_locked": bool(risk_state.hwm_red_locked) if risk_state else False,
            "kill_switch_active": bool(risk_state.kill_switch_active) if risk_state else False,
            "drawdown_tier": risk_state.drawdown_tier if risk_state else "green",
        }
    finally:
        repo.close()


async def _probe_live_connectivity(config: AppConfig) -> Dict[str, object]:
    hub = MarketDataHub(config)
    statuses: Dict[str, str] = {}
    try:
        for ex_name, adapter in hub._adapters.items():
            try:
                from binhphap.core.enums import MarketType

                ticker = await asyncio.wait_for(
                    adapter.fetch_ticker("BTC/USDT", MarketType.FUTURES),
                    timeout=5.0,
                )
                statuses[ex_name] = (
                    f"online (BTC={ticker.last_price:,.2f})"
                    if ticker is not None and ticker.last_price > 0.0
                    else "unreachable"
                )
            except Exception as exc:
                statuses[ex_name] = f"error:{type(exc).__name__}"
    finally:
        await hub.close()
    online_count = sum(1 for v in statuses.values() if v.startswith("online"))
    return {"ok": online_count >= 1, "online_venues": online_count, "venues": statuses}


def evaluate_preflight(
    config: AppConfig,
    check_network: bool = False,
) -> Dict[str, object]:
    """Run all deterministic production preflight checks without leaking any secrets."""
    env = config.env
    blockers_live: List[str] = []
    warnings: List[str] = []

    py_ok = sys.version_info >= (3, 9)
    if not py_ok:
        blockers_live.append("Python >= 3.9 is required.")

    token = env.dashboard_api_token.strip()
    strong_token = token != "change-me-local-dev-token" and len(token) >= 24
    if not strong_token:
        blockers_live.append("DASHBOARD_API_TOKEN must be a strong secret (>= 24 chars, not default).")

    hub = MarketDataHub(config)
    no_synthetic_ok = not hub.allow_synthetic_fallback and not env.allow_synthetic_fallback
    if not no_synthetic_ok:
        blockers_live.append("ALLOW_SYNTHETIC_FALLBACK must be false in production.")

    ex_keys = {
        "mexc": bool(env.mexc_api_key.strip() and env.mexc_api_secret.strip()),
        "bybit": bool(env.bybit_api_key.strip() and env.bybit_api_secret.strip()),
        "binance": bool(env.binance_api_key.strip() and env.binance_api_secret.strip()),
        "okx": bool(env.okx_api_key.strip() and env.okx_api_secret.strip() and env.okx_passphrase.strip()),
    }
    configured_exchanges = [k for k, v in ex_keys.items() if v]
    if not configured_exchanges:
        blockers_live.append("No Exchange API Key/Secret configured in .env (keep Withdraw OFF).")

    if not env.live_trading_enabled:
        blockers_live.append("LIVE_TRADING_ENABLED is false in .env.")

    mexc_cfg = config.exchanges.exchanges.get("mexc")
    mexc_fee_floor_ok = bool(
        mexc_cfg is not None
        and mexc_cfg.futures_maker_fee >= 0.0006
        and mexc_cfg.futures_taker_fee >= 0.0008
    )
    if not mexc_fee_floor_ok:
        blockers_live.append("MEXC Futures API fee floor violated (must be >= 0.06% Maker / >= 0.08% Taker).")

    telegram_ok = bool(env.telegram_enabled and env.telegram_bot_token.strip() and env.telegram_chat_id.strip())
    if not telegram_ok:
        warnings.append("Telegram alerting is not configured (recommended for LIVE ADL/KillSwitch alerts).")
    elif not env.allowed_telegram_ids:
        warnings.append("TELEGRAM_ALLOWED_USER_IDS is empty (remote Telegram commands disabled).")

    sqlite_check = _check_sqlite_wal(config.resolved_db_path)
    if not sqlite_check["ok"]:
        blockers_live.append("SQLite WAL journal_mode or integrity_check failed.")
    if sqlite_check["hwm_red_locked"]:
        blockers_live.append("HWM RED circuit breaker (>12% DD) is LOCKED — audit & reset before LIVE.")
    if sqlite_check["kill_switch_active"]:
        warnings.append("Global Kill Switch is currently ACTIVE.")

    network_check: Optional[Dict[str, object]] = None
    if check_network:
        network_check = asyncio.run(_probe_live_connectivity(config))
        if not network_check["ok"]:
            blockers_live.append("Live public exchange connectivity check failed (0 venues online).")

    return {
        "app_env": env.app_env,
        "execution_mode": env.execution_mode.value,
        "python_version": f"{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}",
        "strong_dashboard_token": strong_token,
        "strict_no_synthetic": no_synthetic_ok,
        "mexc_fee_floor_ok": mexc_fee_floor_ok,
        "configured_exchanges": configured_exchanges,
        "live_trading_enabled": env.live_trading_enabled,
        "telegram_configured": telegram_ok,
        "sqlite": sqlite_check,
        "network": network_check,
        "live_ready": len(blockers_live) == 0,
        "paper_prod_ready": bool(py_ok and no_synthetic_ok and mexc_fee_floor_ok and sqlite_check["ok"]),
        "blockers_for_live": blockers_live,
        "warnings": warnings,
    }


def main(argv: Optional[List[str]] = None) -> int:
    if sys.platform == "win32":
        asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())
    if hasattr(sys.stdout, "reconfigure"):
        try:
            sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass
    parser = argparse.ArgumentParser(description="Trade Pro Max Production Preflight Checker")
    parser.add_argument(
        "--check-network",
        action="store_true",
        help="Probe live public BTC/USDT Futures ticker connectivity on enabled exchanges.",
    )
    parser.add_argument(
        "--paper-ok",
        action="store_true",
        help="Exit 0 when Paper Production (no-synthetic, WAL, fee floor) is ready even if LIVE keys are not armed.",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="Emit machine-readable JSON output.",
    )
    args = parser.parse_args(argv)

    try:
        config = AppConfig.load(root_dir=ROOT_DIR, env=EnvSettings())
    except ValueError as exc:
        print(f"[FAIL] Config validation error: {exc}", file=sys.stderr)
        return 1

    report = evaluate_preflight(config, check_network=args.check_network)
    if args.json:
        print(json.dumps(report, indent=2))
    else:
        print("=== TRADE PRO MAX PRODUCTION PREFLIGHT ===")
        print(f"Environment        : {report['app_env']} (mode={report['execution_mode']})")
        print(f"Python             : {report['python_version']}")
        print(f"Strict No-Synthetic: {'PASS' if report['strict_no_synthetic'] else 'FAIL'}")
        print(f"Strong API Token   : {'PASS' if report['strong_dashboard_token'] else 'FAIL'}")
        print(f"MEXC Fee Floor     : {'PASS' if report['mexc_fee_floor_ok'] else 'FAIL'}")
        print(f"Exchange Keys      : {', '.join(report['configured_exchanges']) or 'NONE'}")
        print(f"Live Armed         : {report['live_trading_enabled']}")
        print(f"Telegram Ready     : {report['telegram_configured']}")
        sq = report["sqlite"]
        print(
            f"SQLite WAL         : {'PASS' if sq['ok'] else 'FAIL'} "
            f"(mode={sq['journal_mode']}, l2_rows={sq['l2_recorded_snapshots']}, tier={sq['drawdown_tier']})"
        )
        if report["network"] is not None:
            print(f"Live Connectivity  : {report['network']['venues']}")
        if report["warnings"]:
            print("Warnings:")
            for w in report["warnings"]:
                print(f"  - {w}")
        if report["blockers_for_live"]:
            print("Blockers for LIVE:")
            for b in report["blockers_for_live"]:
                print(f"  - {b}")
        print(f"VERDICT            : {'READY FOR LIVE' if report['live_ready'] else 'NOT ARMED FOR LIVE'}")

    if report["live_ready"]:
        return 0
    if args.paper_ok and report["paper_prod_ready"]:
        return 0
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
