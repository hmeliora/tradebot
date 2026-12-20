"""Unit & Integration tests for #023 (Settings API + Gemini Key Rotation), #024 (Intel/Sniper V2), #025 (Realtime WS)."""

from __future__ import annotations

import asyncio
import os
from pathlib import Path
from typing import Any, Dict, List

import httpx
from fastapi.testclient import TestClient

from binhphap.ai.advisor import AIAdvisor
from binhphap.api.server import create_app
from binhphap.config.settings import AppConfig, EnvSettings
from binhphap.intel.realtime_stream import RealtimeTickerPoint


def test_gemini_auto_rotation_on_429_403_and_header_security() -> None:
    env = EnvSettings(
        AI_ENABLED=True,
        AI_PROVIDER="gemini",
        AI_MODEL="gemini-2.5-flash",
        AI_API_KEY="",
        AI_API_KEYS="AIzaKeyOne1111,AIzaKeyTwo2222,AIzaKeyThree3333",
    )
    advisor = AIAdvisor(env)
    assert advisor.is_available
    assert len(advisor.get_key_pool_status()) == 3

    seen_urls: List[str] = []
    seen_headers: List[str] = []

    class _MockResp:
        def __init__(self, status_code: int, body: Dict[str, Any], text: str = "", headers: Dict[str, str] = None) -> None:
            self.status_code = status_code
            self._body = body
            self.text = text
            self.headers = headers or {}

        def json(self) -> Dict[str, Any]:
            return self._body

    class _MockClient:
        async def post(self, url: str, headers: Dict[str, str] = None, json: Dict[str, Any] = None) -> _MockResp:
            _ = json
            hdrs = headers or {}
            seen_urls.append(url)
            key = hdrs.get("x-goog-api-key", "")
            seen_headers.append(key)
            if key == "AIzaKeyOne1111":
                return _MockResp(429, {}, "RESOURCE_EXHAUSTED daily limit: 0")
            if key == "AIzaKeyTwo2222":
                return _MockResp(403, {}, "API_KEY_INVALID")
            return _MockResp(200, {"candidates": [{"content": {"parts": [{"text": "OK"}]}}]})

    reply = asyncio.run(advisor._call_gemini_with_rotation(_MockClient(), "Reply OK"))  # type: ignore[arg-type]
    assert reply == "OK"
    # Verify security: API key passed strictly via header, NEVER in URL query string
    assert all("?key=" not in u and "AIzaKey" not in u for u in seen_urls)
    assert seen_headers == ["AIzaKeyOne1111", "AIzaKeyTwo2222", "AIzaKeyThree3333"]

    pool = advisor.get_key_pool_status()
    assert pool[0]["status"] == "COOLDOWN"
    assert pool[1]["status"] == "INVALID"
    assert pool[2]["status"] == "ACTIVE"
    assert pool[2]["masked"] == "••••3333"
    assert all("AIzaKey" not in str(item) for item in pool)

    # Now fail the last healthy key too -> fail-safe returns None without raising
    class _AllFailClient:
        async def post(self, url: str, headers: Dict[str, str] = None, json: Dict[str, Any] = None) -> _MockResp:
            _ = (url, headers, json)
            return _MockResp(429, {}, "RESOURCE_EXHAUSTED")

    fail_reply = asyncio.run(advisor._call_gemini_with_rotation(_AllFailClient(), "Reply OK"))  # type: ignore[arg-type]
    assert fail_reply is None


def test_settings_api_masks_secrets_persists_env_and_hot_reloads(tmp_path: Path) -> None:
    root = Path(__file__).resolve().parents[1]
    env_file = tmp_path / ".env"
    env_file.write_text("# Keep my custom comment\nAPP_ENV=dev\nUNRELATED_KEY=preserve_me\n", encoding="utf-8")

    env = EnvSettings(
        DATABASE_PATH=str(tmp_path / "settings_test.db"),
        DASHBOARD_API_TOKEN="test-token-1234",
        ALLOW_SYNTHETIC_FALLBACK=False,
    )
    config = AppConfig.load(root_dir=root, env=env)
    app = create_app(config=config, enable_background_tasks=False)
    app.state.platform.env_file_path = env_file

    headers = {"X-API-Token": "test-token-1234"}
    with TestClient(app) as client:
        # 1. Requires auth
        unauth = client.get("/api/settings/secrets-status")
        assert unauth.status_code == 401

        # 2. Update Telegram, Sniper, Multi-Key Gemini, and MEXC Key -> atomic .env + hot-reload
        resp = client.post(
            "/api/settings/update",
            headers=headers,
            json={
                "telegram_enabled": True,
                "telegram_bot_token": "999888777:AAFakeSecretTokenXYZ1",
                "telegram_chat_id": "123456789",
                "sniper_alerts_enabled": True,
                "sniper_symbols": "BTC/USDT,SOL/USDT,ETH/USDT",
                "sniper_max_alerts_per_hour": 8,
                "ai_enabled": True,
                "ai_provider": "gemini",
                "ai_model": "gemini-2.5-flash",
                "ai_api_keys": "AIzaFirstKey1111\nAIzaSecondKey2222",
                "mexc_api_key": "mx0vgSecretKey9999",
                "mexc_api_secret": "mxSecretVal8888",
            },
        )
        assert resp.status_code == 200
        body = resp.json()
        raw_dump = str(body)
        # Iron security rule: raw secrets MUST NEVER leak back in API responses
        assert "AAFakeSecretTokenXYZ1" not in raw_dump
        assert "AIzaFirstKey1111" not in raw_dump
        assert "mxSecretVal8888" not in raw_dump
        assert body["settings"]["telegram"]["bot_token_masked"] == "••••XYZ1"
        assert body["settings"]["exchanges"]["mexc"]["api_key_masked"] == "••••9999"
        assert len(body["settings"]["ai"]["key_pool"]) == 2
        assert app.state.platform.sniper_enabled is True
        assert app.state.platform.ai.is_available is True

        # Verify atomic .env preserved comments & unrelated keys + 0600 permissions on POSIX
        written = env_file.read_text(encoding="utf-8")
        assert "# Keep my custom comment" in written
        assert "UNRELATED_KEY=preserve_me" in written
        assert "AI_API_KEYS=AIzaFirstKey1111,AIzaSecondKey2222" in written
        if os.name == "posix":
            mode = os.stat(env_file).st_mode & 0o777
            assert mode == 0o600

        # 3. Sending blank secret fields keeps existing secrets intact
        resp2 = client.post(
            "/api/settings/update",
            headers=headers,
            json={
                "telegram_bot_token": "",
                "ai_api_keys": "",
                "sniper_max_alerts_per_hour": 5,
            },
        )
        assert resp2.status_code == 200
        assert resp2.json()["settings"]["telegram"]["bot_token_masked"] == "••••XYZ1"
        assert len(resp2.json()["settings"]["ai"]["key_pool"]) == 2


def test_intel_sniper_scorecard_and_realtime_endpoints_wired(tmp_path: Path) -> None:
    root = Path(__file__).resolve().parents[1]
    env = EnvSettings(
        DATABASE_PATH=str(tmp_path / "wired_test.db"),
        DASHBOARD_API_TOKEN="test-token-1234",
        ALLOW_SYNTHETIC_FALLBACK=False,
    )
    config = AppConfig.load(root_dir=root, env=env)
    app = create_app(config=config, enable_background_tasks=False)
    platform = app.state.platform

    with TestClient(app) as client:
        # 1. Verify #025c zero-synthetic hard guard blocks prefer_live=false even in dev when ALLOW_SYNTHETIC_FALLBACK=false
        r_block = client.get("/api/radar?prefer_live=false&refresh=true")
        assert r_block.status_code == 403

        # 2. Verify #024 Intel & Sniper Scorecard endpoints
        r_intel = client.get("/api/intel/status")
        assert r_intel.status_code == 200
        assert r_intel.json()["market_shield"]["allow_trade"] is True

        r_sc = client.get("/api/sniper/scorecard")
        assert r_sc.status_code == 200
        assert "evaluated_count" in r_sc.json()
        assert "a_plus_win_rate_pct" in r_sc.json()

        r_sn = client.get("/api/sniper/latest")
        assert r_sn.status_code == 200
        assert "abstention_summary_vi" in r_sn.json()
        assert "scorecard" in r_sn.json()

        # 2. Verify #025 Realtime WS status & 1-second tick_batch Limit order matching
        r_rt = client.get("/api/realtime/status")
        assert r_rt.status_code == 200
        assert "global_60s_liq_usd" in r_rt.json()

        # Place a local pending LIMIT BUY @ 95.0, then trigger _on_realtime_tick_batch @ 94.5 -> auto-fills!
        hdrs = {"X-API-Token": "test-token-1234"}
        r_lim = client.post(
            "/api/paper/manual-order",
            headers=hdrs,
            json={
                "exchange": "mexc",
                "symbol": "SOL/USDT",
                "side": "LONG",
                "order_type": "LIMIT",
                "margin_usd": 100.0,
                "leverage": 5.0,
                "price": 95.0,
                "take_profit": 105.0,
                "stop_loss": 90.0,
            },
        )
        assert r_lim.status_code == 200
        assert r_lim.json()["status"] == "LIMIT_PLACED"

        asyncio.run(
            platform._on_realtime_tick_batch(
                {"SOL/USDT": RealtimeTickerPoint(exchange="binance", symbol="SOL/USDT", last_price=94.5)}
            )
        )
        assert platform._resolve_latest_price("SOL/USDT") == 94.5
        open_positions = platform.paper.list_positions(open_only=True)
        assert any(p.symbol == "SOL/USDT" for p in open_positions)

        # 3. Verify GET /api/market/live-tick returns real WS price & strictly is_synthetic=False
        platform.hub._adapters.clear()
        platform.realtime_stream.ingest_ticker(
            RealtimeTickerPoint(exchange="binance", symbol="ZEC/USDT", last_price=42.75)
        )
        r_tick = client.get("/api/market/live-tick?exchange=mexc&symbol=ZEC/USDT")
        assert r_tick.status_code == 200
        assert r_tick.json()["is_synthetic"] is False
        assert r_tick.json()["price"] == 42.75
        assert str(r_tick.json()["source"]).startswith("live_ws")


def test_production_hardening_adwin_hydration_pending_cache_and_headers(tmp_path: Path) -> None:
    root = Path(__file__).resolve().parents[1]
    db_path = str(tmp_path / "hardening_test.db")
    env = EnvSettings(
        DATABASE_PATH=db_path,
        DASHBOARD_API_TOKEN="test-token-1234",
        ALLOW_SYNTHETIC_FALLBACK=False,
    )
    config = AppConfig.load(root_dir=root, env=env)
    app1 = create_app(config=config, enable_background_tasks=False)
    p1 = app1.state.platform

    # 1. Verify Security & Cache-Control headers on /api/*
    with TestClient(app1) as client:
        r_health = client.get("/api/health")
        assert r_health.status_code == 200
        assert r_health.headers.get("x-content-type-options") == "nosniff"
        assert r_health.headers.get("x-frame-options") == "DENY"
        assert r_health.headers.get("referrer-policy") == "no-referrer"
        assert r_health.headers.get("cache-control") == "no-store"

        # 2. Verify pending-order cache avoids idle SQLite polling and flips accurately
        assert p1.paper.has_open_pending_orders() is False
        hdrs = {"X-API-Token": "test-token-1234"}
        r_lim = client.post(
            "/api/paper/manual-order",
            headers=hdrs,
            json={
                "exchange": "mexc",
                "symbol": "BTC/USDT",
                "side": "LONG",
                "order_type": "LIMIT",
                "margin_usd": 100.0,
                "leverage": 5.0,
                "price": 50000.0,
            },
        )
        assert r_lim.status_code == 200
        assert p1.paper.has_open_pending_orders() is True
        order_id = r_lim.json()["order"]["order_id"]
        r_cancel = client.delete(f"/api/paper/orders/{order_id}", headers=hdrs)
        assert r_cancel.status_code == 200
        assert p1.paper.has_open_pending_orders() is False

    # 3. Verify ADWIN detectors hydrate from SQLite across restart
    for val in (1.0, 1.0, 0.0, 1.0, 1.0):
        p1.learning_gate._adwin_dir.update(val)
    p1.repo.save_learning_state(
        "adwin_dir_v1",
        p1.learning_gate._adwin_dir.to_json(),
        "2026-12-19T16:00:00+00:00",
    )
    assert p1.learning_gate._adwin_dir.window_size == 5

    app2 = create_app(config=AppConfig.load(root_dir=root, env=env), enable_background_tasks=False)
    assert app2.state.platform.learning_gate._adwin_dir.window_size == 5
    # Verify summary exposes dict with booleans (no false positive ADWIN alert)
    summary = app2.state.platform.learning_gate.get_summary()
    assert summary.adwin_retrain_recommended == {"arbitrage": False, "directional": False}

    # 4. Verify operational table pruning caps audit_logs so 24/7 operation never bloats SQLite
    from binhphap.core.domain import AuditLogEntry

    repo2 = app2.state.platform.repo
    for idx in range(115):
        repo2.add_audit_log(
            AuditLogEntry(level="INFO", component="test", event_type="PRUNE_CHECK", message=f"row {idx}")
        )
    res_prune = repo2.prune_operational_tables(max_audit_rows=100, max_ticket_rows=100)
    assert res_prune["audit_deleted"] >= 15
    assert len(repo2.list_audit_logs(limit=200)) == 100


def test_ai_10m_tactical_pulse_llm_fallback_and_api(tmp_path: Path) -> None:
    # 1. Verify LLM path makes exactly 1 call and sanitizes JSON output
    env_ai = EnvSettings(
        AI_ENABLED=True,
        AI_PROVIDER="gemini",
        AI_API_KEYS="AIzaPulseTestKey1234",
        AI_MARKET_PULSE_INTERVAL_SECONDS=600,
    )
    advisor = AIAdvisor(env_ai)
    call_count = 0

    async def _fake_call_provider(prompt: str) -> str:
        nonlocal call_count
        call_count += 1
        assert "BTC:" in prompt
        return (
            '```json\n'
            '{"stance":"CANH MUA","summary_vi":"SOL và ZEC đang siết biên đẹp sau nhịp quét râu.",'
            '"watch_symbols":[{"symbol":"solusdt","bias":"MUA","trigger_vi":"Đóng nến M5 trên EMA21"}],'
            '"risk_note_vi":"Không đuổi giá nếu BTC z < -1.5."}\n'
            '```'
        )

    advisor._call_provider = _fake_call_provider  # type: ignore[method-assign]
    snap = {
        "btc_price": 86500.0,
        "btc_z_score": 0.42,
        "news_allow_trade": True,
        "news_reason_vi": "Sạch",
        "scanned_count": 22,
        "top_candidates": [{"symbol": "SOL/USDT", "price": 142.5, "best_score": 68.0, "best_setup": "SFP", "obi": 0.31}],
        "top_arb": [],
    }
    res_llm = asyncio.run(advisor.run_tactical_market_pulse(snap))
    assert call_count == 1
    assert res_llm["source"] == "ai_llm"
    assert res_llm["stance"] == "CANH MUA"
    assert res_llm["watch_symbols"][0]["symbol"] == "SOL/USDT"

    # 2. Verify fail-safe quant_local fallback when AI is disabled
    advisor_off = AIAdvisor(EnvSettings(AI_ENABLED=False))
    res_local = asyncio.run(advisor_off.run_tactical_market_pulse(snap))
    assert res_local["source"] == "quant_local"
    assert res_local["stance"] in {"CANH MUA", "CANH BÁN", "ĐỨNG NGOÀI", "PHÒNG THỦ"}

    # 3. Verify GET /api/ai/pulse and authenticated POST /api/ai/pulse/run + 15s anti-spam throttle
    root = Path(__file__).resolve().parents[1]
    env_app = EnvSettings(
        DATABASE_PATH=str(tmp_path / "pulse_api.db"),
        DASHBOARD_API_TOKEN="pulse-token-1234",
        AI_ENABLED=False,
        AI_MARKET_PULSE_INTERVAL_SECONDS=600,
    )
    app = create_app(config=AppConfig.load(root_dir=root, env=env_app), enable_background_tasks=False)
    with TestClient(app) as client:
        r_get = client.get("/api/ai/pulse")
        assert r_get.status_code == 200
        assert r_get.json()["interval_seconds"] == 600
        assert r_get.json()["pulse"]["source"] == "quant_local"

        r_unauth = client.post("/api/ai/pulse/run")
        assert r_unauth.status_code == 401

        hdrs = {"X-API-Token": "pulse-token-1234"}
        r_run1 = client.post("/api/ai/pulse/run", headers=hdrs)
        assert r_run1.status_code == 200
        assert r_run1.json()["throttled"] is False
        assert r_run1.json()["pulse"]["checked_at"] is not None

        r_run2 = client.post("/api/ai/pulse/run", headers=hdrs)
        assert r_run2.status_code == 200
        assert r_run2.json()["throttled"] is True


def test_fast_scalp_v26_aggtrade_cvd_parsers_and_rolling_window() -> None:
    from datetime import datetime, timedelta, timezone

    from binhphap.intel.realtime_stream import (
        RealtimeMarketStream,
        parse_binance_agg_trade,
        parse_bybit_public_trade,
    )

    now = datetime(2026, 12, 19, 16, 0, 0, tzinfo=timezone.utc)
    ms_now = int(now.timestamp() * 1000)
    ms_old = int((now - timedelta(seconds=95)).timestamp() * 1000)

    ev_buy = parse_binance_agg_trade(
        {"stream": "solusdt@aggTrade", "data": {"e": "aggTrade", "s": "SOLUSDT", "p": "150.0", "q": "400.0", "m": False, "T": ms_now}}
    )
    ev_sell = parse_binance_agg_trade(
        {"stream": "solusdt@aggTrade", "data": {"e": "aggTrade", "s": "SOLUSDT", "p": "150.0", "q": "100.0", "m": True, "T": ms_now}}
    )
    ev_old = parse_binance_agg_trade(
        {"stream": "solusdt@aggTrade", "data": {"e": "aggTrade", "s": "SOLUSDT", "p": "150.0", "q": "200.0", "m": True, "T": ms_old}}
    )
    bb_events = parse_bybit_public_trade(
        {"topic": "publicTrade.SOLUSDT", "ts": ms_now, "data": [{"s": "SOLUSDT", "S": "Buy", "p": "150.0", "v": "100.0", "T": ms_now}]}
    )
    assert ev_buy is not None and ev_buy.is_buy_aggressor is True and ev_buy.notional_usd == 60000.0
    assert ev_sell is not None and ev_sell.is_buy_aggressor is False and ev_sell.notional_usd == 15000.0
    assert len(bb_events) == 1 and bb_events[0].is_buy_aggressor is True

    stream = RealtimeMarketStream(tracked_symbols=["SOL/USDT"])
    assert ev_old is not None
    stream.ingest_trade(ev_old)
    stream.ingest_trade(ev_buy)
    stream.ingest_trade(ev_sell)
    stream.ingest_trade(bb_events[0])

    snap = stream.get_cvd_snapshot("SOL/USDT", now=now)
    # 60s window: +60k (buy) -15k (sell) +15k (bybit buy) = +60k; buy_ratio = 75k / 90k = 0.8333
    assert snap["cvd_60s_usd"] == 60000.0
    assert snap["cvd_3m_usd"] == 30000.0  # includes old -30k sell at T-95s
    assert snap["buy_ratio_60s"] > 0.80
    assert snap["trade_count_60s"] == 3


def test_fast_scalp_v26_setup7_btc_leader_alt_laggard_and_setup8_cvd_absorption() -> None:
    from datetime import datetime, timedelta, timezone

    from binhphap.core.domain import BTCMacroContext, Candle
    from binhphap.sniper import detect_sniper_setups, format_sniper_telegram_message

    start = datetime(2026, 12, 19, 14, 0, 0, tzinfo=timezone.utc)
    btc_bars: List[Candle] = []
    sol_bars: List[Candle] = []
    for i in range(40):
        ts = start + timedelta(minutes=i)
        if i < 38:
            btc_bars.append(Candle(timestamp=ts, open=90000.0, high=90060.0, low=89940.0, close=90010.0, volume=100.0))
            sol_bars.append(Candle(timestamp=ts, open=150.00, high=150.25, low=149.75, close=150.02, volume=100.0))
        elif i == 38:
            btc_bars.append(Candle(timestamp=ts, open=90010.0, high=90200.0, low=90000.0, close=90180.0, volume=180.0))
            sol_bars.append(Candle(timestamp=ts, open=150.02, high=150.18, low=149.88, close=150.05, volume=110.0))
        else:
            # BTC breaks out cleanly (+0.38% over 2 bars, strong body & volume 2.3x), while SOL lags (+0.05%)
            btc_bars.append(Candle(timestamp=ts, open=90180.0, high=90380.0, low=90170.0, close=90360.0, volume=230.0))
            sol_bars.append(Candle(timestamp=ts, open=150.05, high=150.22, low=149.90, close=150.10, volume=130.0))

    sigs_lag = detect_sniper_setups(
        symbol="SOL/USDT",
        candles_m1=sol_bars,
        btc_candles_m1=btc_bars,
        btc_context=BTCMacroContext(btc_price=90360.0, btc_15m_zscore=1.1, btc_1h_trend_bias="bullish", shock_state="calm"),
        obi=0.28,
        cvd_snapshot={"cvd_60s_usd": 45000.0, "cvd_3m_usd": 60000.0, "buy_ratio_60s": 0.66, "trade_count_60s": 25},
        fast_scalp_profile=True,
    )
    lag = [s for s in sigs_lag if s.setup_name == "BTC_LEADER_ALT_LAGGARD"]
    assert len(lag) == 1
    s7 = lag[0]
    assert s7.side == "LONG"
    assert s7.tp1_close_pct == 100
    assert abs(s7.rr_tp1 - 1 / 3) < 0.01 and s7.tp2_reference_only
    assert s7.expected_tp1_roe_pct > 0.0
    assert (0.85 / s7.suggested_leverage) >= 5.0 * (s7.sl_distance_pct / 100.0)
    msg7 = format_sniper_telegram_message(s7)
    assert "chốt 100%, đóng hết vị thế" in msg7 and "chỉ tham khảo" in msg7
    assert "ROE" in msg7 and "CVD 60s" in msg7

    # Setup #8: CVD Absorption Reversal (sweeps 12m swing low with 55% lower wick while aggTrade CVD is strongly positive)
    eth_bars: List[Candle] = []
    for i in range(40):
        ts = start + timedelta(minutes=i)
        if i < 39:
            eth_bars.append(Candle(timestamp=ts, open=3000.0, high=3005.0, low=2996.0, close=3001.0, volume=100.0))
        else:
            eth_bars.append(Candle(timestamp=ts, open=2999.0, high=3002.0, low=2988.0, close=3000.5, volume=240.0))

    sigs_cvd = detect_sniper_setups(
        symbol="ETH/USDT",
        candles_m1=eth_bars,
        btc_context=BTCMacroContext(btc_price=90360.0, btc_15m_zscore=0.5, btc_1h_trend_bias="bullish", shock_state="calm"),
        obi=0.18,
        cvd_snapshot={"cvd_60s_usd": 92000.0, "cvd_3m_usd": 110000.0, "buy_ratio_60s": 0.71, "trade_count_60s": 42},
        fast_scalp_profile=True,
    )
    abs_sigs = [s for s in sigs_cvd if s.setup_name == "CVD_ABSORPTION_REVERSAL"]
    assert len(abs_sigs) == 1
    s8 = abs_sigs[0]
    assert s8.side == "LONG"
    assert s8.cvd_60s_usd == 92000.0
    assert s8.tp1_close_pct == 100
    assert (0.85 / s8.suggested_leverage) >= 5.0 * (s8.sl_distance_pct / 100.0)


def test_chart_indicators_pdh_pdl_and_oi_delta_sniper_filters(tmp_path: Path) -> None:
    from datetime import datetime, timedelta, timezone

    from binhphap.api.server import _compute_chart_indicators_and_levels
    from binhphap.core.domain import Candle
    from binhphap.sniper import SniperSignal, format_sniper_telegram_message, grade_sniper_signal

    # 1. Verify single-source-of-truth chart indicators (VWAP, EMA9, EMA21, BB, RSI14, PDH/PDL)
    base_dt = datetime(2026, 12, 19, 10, 0, 0, tzinfo=timezone.utc)
    m5_bars = [
        Candle(
            timestamp=base_dt + timedelta(minutes=5 * i),
            open=100.0 + i * 0.1,
            high=100.4 + i * 0.1,
            low=99.8 + i * 0.1,
            close=100.2 + i * 0.1,
            volume=500.0 + i * 10.0,
        )
        for i in range(40)
    ]
    prev_day = datetime(2026, 12, 18, 0, 0, 0, tzinfo=timezone.utc)
    h1_bars = [
        Candle(
            timestamp=prev_day + timedelta(hours=h),
            open=101.0,
            high=106.5 if h == 12 else 103.0,
            low=95.2 if h == 6 else 99.0,
            close=102.0,
            volume=1000.0,
        )
        for h in range(36)
    ]
    ind = _compute_chart_indicators_and_levels(m5_bars, h1_bars)
    assert len(ind["vwap"]) == 40
    assert len(ind["ema9"]) == 32
    assert len(ind["ema21"]) == 20
    assert len(ind["bb_upper"]) == 21
    latest = ind["latest"]
    assert latest["bb_upper"] >= latest["bb_lower"]
    assert 0.0 <= latest["rsi14"] <= 100.0
    assert latest["pdh"] == 106.5
    assert latest["pdl"] == 95.2

    # 2. Verify ΔOI 5m tracking & PDH/PDL liquidity scoring in grade_sniper_signal
    root = Path(__file__).resolve().parents[1]
    env = EnvSettings(DATABASE_PATH=str(tmp_path / "oi_test.db"), DASHBOARD_API_TOKEN="oi-test-token-1234")
    app = create_app(config=AppConfig.load(root_dir=root, env=env), enable_background_tasks=False)
    plat = app.state.platform
    t0 = 1_700_000_000.0
    assert plat._record_open_interest_sample("SOL/USDT", 1000.0, t0) is None
    d5 = plat._record_open_interest_sample("SOL/USDT", 1020.0, t0 + 300.0)
    assert d5 == 2.0

    # LONG directly below PDH wall (+0.15%) gets penalized vs neutral
    sig_long_wall = SniperSignal(
        symbol="SOL/USDT",
        timeframe="5m",
        setup_name="VOLATILITY_SQUEEZE_BREAKOUT",
        side="LONG",
        entry_low=106.30,
        entry_high=106.38,
        max_chase_price=106.45,
        stop_loss=105.90,
        tp1=106.80,
        tp2=107.20,
        suggested_leverage=15.0,
        sl_distance_pct=0.41,
        tp1_distance_pct=0.43,
        tp2_distance_pct=0.81,
        rr_tp1=1.05,
        rr_tp2=1.95,
        confidence_score=0.80,
        obi=0.25,
    )
    g_clean = grade_sniper_signal(sig_long_wall, oi_delta_5m_pct=1.2, pdh_price=112.0, pdl_price=95.2)
    g_wall = grade_sniper_signal(sig_long_wall, oi_delta_5m_pct=1.2, pdh_price=106.50, pdl_price=95.2)
    assert g_clean.confluence_score > g_wall.confluence_score
    assert any("PDH" in f for f in g_wall.failed_gates)
    msg = format_sniper_telegram_message(g_clean)
    assert "ΔOI 5m +1.20%" in msg and "PDH 112/PDL 95.2" in msg


def test_setup9_vwap_structure_breakout_short_and_sideway_block() -> None:
    from datetime import datetime, timedelta, timezone

    from binhphap.core.domain import BTCMacroContext, Candle
    from binhphap.sniper import detect_sniper_setups, format_sniper_telegram_message

    # Build 90 M1 bars (= 30 M3 bars, last M3 closes at :29) simulating LTC/USDT breaking below VWAP + EMA21 + 10-bar low
    start = datetime(2026, 12, 19, 17, 0, 0, tzinfo=timezone.utc)
    bars: List[Candle] = []
    for m3_idx in range(30):
        for sub in range(3):
            ts = start + timedelta(minutes=m3_idx * 3 + sub)
            if m3_idx < 19:
                # Slight prior drift down so ADX >= 20, then hovering around 43.20
                base = 43.80 - m3_idx * 0.03
                o, h, l, c, v = base, base + 0.08, base - 0.07, base - 0.02, 100.0
            elif m3_idx < 29:
                # Consolidate near 43.20 (10-bar support floor at 43.12)
                o, h, l, c, v = 43.22, 43.30, 43.13, 43.20, 110.0
            else:
                # Bar 29 (3M close): solid red breakdown candle (-0.50%, body > 75%, Volume 2.3x) breaking 43.12!
                if sub == 0:
                    o, h, l, c, v = 43.20, 43.22, 43.08, 43.10, 220.0
                elif sub == 1:
                    o, h, l, c, v = 43.10, 43.11, 43.00, 43.02, 260.0
                else:
                    o, h, l, c, v = 43.02, 43.03, 42.96, 42.97, 290.0
            bars.append(Candle(timestamp=ts, open=o, high=h, low=l, close=c, volume=v))

    sigs = detect_sniper_setups(
        symbol="LTC/USDT",
        candles_m1=bars,
        btc_context=BTCMacroContext(btc_price=88000.0, btc_15m_zscore=-0.7, btc_1h_trend_bias="bearish", shock_state="calm"),
        obi=-0.25,
        cvd_snapshot={"cvd_60s_usd": -45000.0, "cvd_3m_usd": -60000.0, "buy_ratio_60s": 0.34, "trade_count_60s": 30},
        oi_delta_5m_pct=0.85,
        fast_scalp_profile=True,
    )
    brk = [s for s in sigs if s.setup_name == "VWAP_STRUCTURE_BREAKOUT"]
    assert len(brk) >= 1
    s9 = brk[0]
    assert s9.side == "SHORT"
    assert s9.sl_distance_pct >= 0.55
    assert s9.tp1_close_pct == 100
    assert (0.85 / s9.suggested_leverage) >= 5.0 * (s9.sl_distance_pct / 100.0)
    assert "Phá Cấu Trúc VWAP + EMA21" in format_sniper_telegram_message(s9)

    # Flat sideway chop (low volume, tiny range) MUST produce zero VWAP_STRUCTURE_BREAKOUT signals
    chop_bars = [
        Candle(
            timestamp=start + timedelta(minutes=i),
            open=43.20,
            high=43.21,
            low=43.19,
            close=43.20,
            volume=100.0,
        )
        for i in range(90)
    ]
    chop_sigs = detect_sniper_setups(symbol="LTC/USDT", candles_m1=chop_bars, fast_scalp_profile=True)
    assert not any(s.setup_name == "VWAP_STRUCTURE_BREAKOUT" for s in chop_sigs)


def test_quant_setups_10_to_13_detection_and_safety_invariants() -> None:
    from datetime import datetime, timedelta, timezone

    from binhphap.core.domain import BTCMacroContext, Candle
    from binhphap.sniper import detect_sniper_setups, format_sniper_telegram_message

    btc_bull = BTCMacroContext(btc_price=90000.0, btc_15m_zscore=0.45, btc_1h_trend_bias="bullish", shock_state="calm")
    btc_calm = BTCMacroContext(btc_price=90000.0, btc_15m_zscore=0.0, btc_1h_trend_bias="neutral", shock_state="calm")
    cvd_bull = {"cvd_60s_usd": 55_000.0, "cvd_3m_usd": 80_000.0, "buy_ratio_60s": 0.64, "trade_count_60s": 40}
    cvd_bear = {"cvd_60s_usd": -55_000.0, "cvd_3m_usd": -80_000.0, "buy_ratio_60s": 0.35, "trade_count_60s": 40}
    start = datetime(2026, 12, 20, 1, 0, 0, tzinfo=timezone.utc)

    # 1. Setup #10 BREAK_AND_RETEST_FLIP (LONG on M3: break above 100.00 with 2x Vol -> pullback retest -> green bounce)
    bars_flip: List[Candle] = []
    for m3_idx in range(30):
        for sub in range(3):
            ts = start + timedelta(minutes=m3_idx * 3 + sub)
            if m3_idx < 25:
                # Range bounded below 100.00
                base = 99.30 + (m3_idx % 4) * 0.14
                o, h, l, c, v = base, min(99.98, base + 0.18), base - 0.18, base + 0.04, 100.0
            elif m3_idx == 25:
                # Strong breakout bar above 100.00 with 2.2x Vol
                o, h, l, c, v = 99.85, 100.65, 99.80, 100.55, 240.0
            elif m3_idx < 29:
                # Gentle pullback holding above 100.00
                px = 100.45 - (m3_idx - 26) * 0.12
                o, h, l, c, v = px + 0.05, px + 0.12, px - 0.06, px, 90.0
            else:
                # Bar 29: wick down retests 100.00 flip zone, closes green above 100.25
                if sub == 0:
                    o, h, l, c, v = 100.15, 100.18, 99.96, 100.02, 110.0
                elif sub == 1:
                    o, h, l, c, v = 100.02, 100.22, 99.98, 100.18, 130.0
                else:
                    o, h, l, c, v = 100.18, 100.38, 100.14, 100.34, 140.0
            bars_flip.append(Candle(timestamp=ts, open=o, high=h, low=l, close=c, volume=v))

    sigs_flip = detect_sniper_setups(
        symbol="SOL/USDT",
        candles_m1=bars_flip,
        btc_context=btc_bull,
        obi=0.22,
        cvd_snapshot=cvd_bull,
        fast_scalp_profile=True,
    )
    s10_list = [
        s for s in sigs_flip
        if s.setup_name == "BREAK_AND_RETEST_FLIP" or "BREAK_AND_RETEST_FLIP" in (s.confluent_setups or [])
    ]
    assert len(s10_list) >= 1 and s10_list[0].side == "LONG"
    assert (0.85 / s10_list[0].suggested_leverage) >= 5.0 * (s10_list[0].sl_distance_pct / 100.0)
    tg10 = format_sniper_telegram_message(s10_list[0])
    assert ("Đổi Vai S/R" in tg10) or ("FVG" in tg10)

    # 2. Setup #11 FVG_VWAP_MITIGATION (LONG on M3: clean 3-candle Bullish FVG above VWAP -> retest & bounce)
    bars_fvg: List[Candle] = []
    for m3_idx in range(30):
        for sub in range(3):
            ts = start + timedelta(minutes=m3_idx * 3 + sub)
            if m3_idx < 23:
                base = 98.50 + m3_idx * 0.06
                o, h, l, c, v = base, base + 0.14, base - 0.14, base + 0.05, 100.0
            elif m3_idx == 23:  # c1: high = 100.00
                o, h, l, c, v = 99.80, 100.00, 99.72, 99.95, 110.0
            elif m3_idx == 24:  # c2: displacement impulse candle creating wide gap
                o, h, l, c, v = 99.95, 101.20, 99.92, 101.10, 260.0
            elif m3_idx == 25:  # c3: low = 100.60 -> Bullish FVG [100.00 .. 100.60] (> 2x ATR)
                o, h, l, c, v = 101.10, 101.40, 100.60, 101.25, 150.0
            elif m3_idx < 29:
                # Consolidate above FVG top 100.60 without breaking bottom 100.00
                o, h, l, c, v = 101.10, 101.25, 100.70, 100.85, 95.0
            else:
                # Bar 29: dips into FVG [100.00..100.60] down to 100.20, closes green above mid 100.30 at 100.75
                if sub == 0:
                    o, h, l, c, v = 100.72, 100.75, 100.20, 100.35, 110.0
                elif sub == 1:
                    o, h, l, c, v = 100.35, 100.62, 100.32, 100.58, 120.0
                else:
                    o, h, l, c, v = 100.58, 100.82, 100.55, 100.78, 140.0
            bars_fvg.append(Candle(timestamp=ts, open=o, high=h, low=l, close=c, volume=v))

    sigs_fvg = detect_sniper_setups(
        symbol="SOL/USDT",
        candles_m1=bars_fvg,
        btc_context=btc_bull,
        obi=0.20,
        cvd_snapshot=cvd_bull,
        fast_scalp_profile=True,
    )
    s11_list = [s for s in sigs_fvg if s.setup_name == "FVG_VWAP_MITIGATION"]
    assert len(s11_list) >= 1 and s11_list[0].side == "LONG"
    assert (0.85 / s11_list[0].suggested_leverage) >= 5.0 * (s11_list[0].sl_distance_pct / 100.0)
    assert "FVG" in format_sniper_telegram_message(s11_list[0])

    # 3. Setup #12 VALUE_AREA_FAILED_AUCTION (SHORT on M5: 2h Value Area ~100, poke above VAH then snap back inside -> POC)
    bars_va: List[Candle] = []
    for m5_idx in range(25):  # 125 M1 bars, last M5 closes cleanly
        for sub in range(5):
            ts = start + timedelta(minutes=m5_idx * 5 + sub)
            if m5_idx < 23:
                # Clear 2h range 99.00..101.00 with heavy POC near 99.80 and VAH ~100.65
                cycle = (m5_idx % 6) - 2.5
                base = 100.00 + cycle * 0.34
                vol = 420.0 if abs(base - 99.85) < 0.30 else 150.0
                o, h, l, c, v = base, base + 0.14, base - 0.14, base + 0.02, vol
            elif m5_idx == 23:
                # Poke up above VAH (~100.65) to 101.35
                o, h, l, c, v = 100.60, 101.35, 100.58, 101.05, 160.0
            else:
                # Bar 24 (M5 close): fails above VAH, snaps red back inside Value Area at 100.45 (> POC ~99.85)
                if sub == 0:
                    o, h, l, c, v = 101.05, 101.20, 100.78, 100.82, 150.0
                elif sub < 4:
                    o, h, l, c, v = 100.82 - sub * 0.08, 100.85 - sub * 0.08, 100.50, 100.60 - sub * 0.04, 140.0
                else:
                    o, h, l, c, v = 100.52, 100.55, 100.40, 100.44, 170.0
            bars_va.append(Candle(timestamp=ts, open=o, high=h, low=l, close=c, volume=v))

    sigs_va = detect_sniper_setups(
        symbol="SOL/USDT",
        candles_m1=bars_va,
        btc_context=btc_calm,
        obi=-0.22,
        cvd_snapshot=cvd_bear,
        fast_scalp_profile=True,
    )
    s12_list = [s for s in sigs_va if s.setup_name == "VALUE_AREA_FAILED_AUCTION"]
    assert len(s12_list) >= 1 and s12_list[0].side == "SHORT"
    assert (0.85 / s12_list[0].suggested_leverage) >= 5.0 * (s12_list[0].sl_distance_pct / 100.0)
    assert "VAH/VAL" in format_sniper_telegram_message(s12_list[0])

    # 4. Setup #13 OI_TRAPPED_SQUEEZE_CASCADE (LONG on M3: sweeps 10-bar low -> green reclaim + ΔOI -0.85% + CVD +$55K)
    bars_oi: List[Candle] = []
    for m3_idx in range(25):
        for sub in range(3):
            ts = start + timedelta(minutes=m3_idx * 3 + sub)
            if m3_idx < 24:
                base = 50.00 + (m3_idx % 3) * 0.08
                o, h, l, c, v = base, base + 0.14, 49.85, base + 0.02, 100.0
            else:
                # Bar 24: sweeps down to 49.55 (< prior low 49.85) and closes green at 50.10 with 2x Vol
                if sub == 0:
                    o, h, l, c, v = 49.95, 49.98, 49.55, 49.68, 220.0
                elif sub == 1:
                    o, h, l, c, v = 49.68, 49.96, 49.65, 49.92, 210.0
                else:
                    o, h, l, c, v = 49.92, 50.15, 49.90, 50.12, 230.0
            bars_oi.append(Candle(timestamp=ts, open=o, high=h, low=l, close=c, volume=v))

    sigs_oi = detect_sniper_setups(
        symbol="SUI/USDT",
        candles_m1=bars_oi,
        btc_context=btc_bull,
        obi=0.20,
        cvd_snapshot=cvd_bull,
        oi_delta_5m_pct=-0.85,
        liquidation_burst_usd=320_000.0,
        fast_scalp_profile=True,
    )
    s13_list = [s for s in sigs_oi if s.setup_name == "OI_TRAPPED_SQUEEZE_CASCADE"]
    assert len(s13_list) >= 1 and s13_list[0].side == "LONG"
    assert (0.85 / s13_list[0].suggested_leverage) >= 5.0 * (s13_list[0].sl_distance_pct / 100.0)
    assert "ΔOI" in format_sniper_telegram_message(s13_list[0])


def test_live_orderflow_whale_tape_l2_and_api(tmp_path: Path) -> None:
    from datetime import datetime, timezone

    from binhphap.core.domain import (
        MarketTicker,
        MarketType,
        MarketVenueSnapshot,
        OrderBookLevel,
        OrderBookSnapshot,
    )
    from binhphap.intel.realtime_stream import AggTradeEvent, LiquidationEvent

    root = Path(__file__).resolve().parents[1]
    env = EnvSettings(
        DATABASE_PATH=str(tmp_path / "orderflow_test.db"),
        ALLOW_SYNTHETIC_FALLBACK=False,
    )
    app = create_app(config=AppConfig.load(root_dir=root, env=env), enable_background_tasks=False)
    platform = app.state.platform
    platform.hub._adapters.clear()
    now = datetime.now(timezone.utc)

    # Ingest small retail print (ignored by whale tape) + SOL whale buy ($32K) + BTC whale sell ($85K) + Liquidation
    platform.realtime_stream.ingest_trade(
        AggTradeEvent(exchange="binance", symbol="SOL/USDT", price=150.0, qty=3.0, notional_usd=450.0, is_buy_aggressor=True, timestamp=now)
    )
    platform.realtime_stream.ingest_trade(
        AggTradeEvent(exchange="binance", symbol="SOL/USDT", price=150.2, qty=215.0, notional_usd=32_293.0, is_buy_aggressor=True, timestamp=now)
    )
    platform.realtime_stream.ingest_trade(
        AggTradeEvent(exchange="binance", symbol="BTC/USDT", price=90000.0, qty=0.95, notional_usd=85_500.0, is_buy_aggressor=False, timestamp=now)
    )
    platform.realtime_stream.ingest_liquidation_event(
        LiquidationEvent(exchange="binance", symbol="SOL/USDT", liquidated_side="SHORT", price=150.3, qty=500.0, notional_usd=75_150.0, timestamp=now)
    )

    # Seed L2 snapshot fallback with thick Bid Wall at 150.00 ($180K) vs Ask Wall at 150.40 ($60K)
    ob = OrderBookSnapshot(
        exchange="mexc",
        symbol="SOL/USDT",
        market_type=MarketType.FUTURES,
        bids=[
            OrderBookLevel(price=150.10, amount=200.0),
            OrderBookLevel(price=150.00, amount=1200.0),
        ],
        asks=[
            OrderBookLevel(price=150.30, amount=150.0),
            OrderBookLevel(price=150.40, amount=400.0),
        ],
    )
    platform.latest_snapshots["SOL/USDT"] = [
        MarketVenueSnapshot(
            exchange="mexc",
            symbol="SOL/USDT",
            market_type=MarketType.FUTURES,
            ticker=MarketTicker(exchange="mexc", symbol="SOL/USDT", market_type=MarketType.FUTURES, last_price=150.2, bid=150.1, ask=150.3, volume_24h_usd=50_000_000.0),
            orderbook=ob,
            is_synthetic=False,
        )
    ]

    with TestClient(app) as client:
        resp = client.get("/api/market/orderflow?exchange=mexc&symbol=SOL/USDT")
        assert resp.status_code == 200
        body = resp.json()
        assert body["symbol"] == "SOL/USDT"
        assert body["whale_count_60s"] == 1
        assert body["whale_net_60s_usd"] >= 32_000.0
        assert len(body["symbol_whales"]) == 1
        assert len(body["global_whales"]) == 2  # Multi-pair tape tracks both BTC & SOL simultaneously!
        assert len(body["recent_liquidations"]) == 1
        assert body["orderbook"]["bid_wall"]["price"] == 150.0
        assert body["orderbook"]["ask_wall"]["price"] == 150.4
        assert body["orderbook"]["obi"] > 0.30
        assert body["bias"] == "BULL"
        assert "MUA" in body["verdict_vi"]


def test_sniper_journal_5_day_retention_policy(tmp_path: Path) -> None:
    from datetime import datetime, timedelta, timezone

    from binhphap.storage.sqlite_repo import SQLiteRepository

    repo = SQLiteRepository(tmp_path / "sniper_retention.db")
    repo.initialize()
    now = datetime.now(timezone.utc)
    recent_4d = (now - timedelta(days=4, hours=20)).isoformat()
    expired_6d = (now - timedelta(days=6)).isoformat()

    repo.save_sniper_signal(
        {
            "signal_id": "snp_keep_4d",
            "symbol": "SOL/USDT",
            "setup_name": "BREAK_AND_RETEST_FLIP",
            "side": "LONG",
            "timeframe": "3m",
            "confluence_score": 82.0,
            "grade": "A+",
            "created_at": recent_4d,
        },
        dedup_window_minutes=0,
    )
    repo.save_sniper_signal(
        {
            "signal_id": "snp_drop_6d",
            "symbol": "BTC/USDT",
            "setup_name": "FVG_VWAP_MITIGATION",
            "side": "SHORT",
            "timeframe": "5m",
            "confluence_score": 84.0,
            "grade": "A+",
            "created_at": expired_6d,
        },
        dedup_window_minutes=0,
    )

    # Active 5-day window shows only the 4-day-old signal
    active_5d = repo.list_sniper_signals(min_score=70.0, limit=300, max_age_days=5)
    assert [s["signal_id"] for s in active_5d] == ["snp_keep_4d"]

    # Smart curation prunes ONLY signals older than 5 days and preserves <= 5-day signals
    rep = repo.curate_and_prune_database(sniper_retention_days=5, run_vacuum=False)
    assert rep["deleted_by_table"]["sniper_signals"] == 1
    remaining_all = repo.list_sniper_signals(min_score=70.0, limit=300, max_age_days=None)
    assert [s["signal_id"] for s in remaining_all] == ["snp_keep_4d"]
    repo.close()


def test_sniper_outcome_auto_grading_persists_across_restart(tmp_path: Path) -> None:
    from datetime import datetime, timedelta, timezone

    from binhphap.core.domain import Candle
    from binhphap.sniper.tracker import SniperHitRateTracker
    from binhphap.storage.sqlite_repo import SQLiteRepository

    db_path = tmp_path / "sniper_outcome_persist.db"
    repo = SQLiteRepository(db_path)
    repo.initialize()
    t0 = datetime.now(timezone.utc) - timedelta(minutes=8)

    # Persist a fresh >=70pt LONG signal (PENDING) into SQLite
    repo.save_sniper_signal(
        {
            "signal_id": "snp_grade_tp2",
            "symbol": "SOL/USDT",
            "setup_name": "BREAK_AND_RETEST_FLIP",
            "side": "LONG",
            "timeframe": "3m",
            "confluence_score": 76.0,
            "grade": "A",
            "entry_low": 99.95,
            "entry_high": 100.05,
            "entry_price": 100.0,
            "stop_loss": 99.40,
            "tp1": 100.54,
            "tp2": 100.93,
            "tp1_close_pct": 70,
            "time_exit_minutes": 12,
            "outcome_status": "PENDING",
            "created_at": t0.isoformat(),
        },
        dedup_window_minutes=0,
    )

    # Simulate server restart #1: hydrate fresh tracker from SQLite journal
    tracker1 = SniperHitRateTracker()
    restored_cnt = tracker1.restore_from_journal(repo.list_sniper_signals(min_score=70.0, limit=300, max_age_days=5))
    assert restored_cnt == 1
    assert tracker1.get_outcome("snp_grade_tp2").status == "PENDING"

    # Real M1 candles touch Entry (100.0) then rally cleanly through TP1 (100.54) and TP2 (100.93)
    bars = [
        Candle(timestamp=t0 + timedelta(minutes=1), open=100.05, high=100.25, low=99.96, close=100.20, volume=150.0),
        Candle(timestamp=t0 + timedelta(minutes=2), open=100.20, high=100.62, low=100.18, close=100.58, volume=180.0),
        Candle(timestamp=t0 + timedelta(minutes=3), open=100.58, high=101.05, low=100.55, close=100.98, volume=210.0),
    ]
    resolved = tracker1.evaluate_with_candles("SOL/USDT", bars)
    assert len(resolved) == 1
    out = resolved[0]
    assert out.status == "HIT_TP2"
    assert out.realized_r is not None and out.realized_r > 0.95

    # Persist outcome back into SQLite
    ok = repo.update_sniper_signal_outcome(
        signal_id=out.signal_id,
        outcome_status=out.status,
        realized_r=out.realized_r,
        resolved_at=out.resolved_at.isoformat() if out.resolved_at else None,
    )
    assert ok is True

    # Simulate server restart #2: outcome & Scorecard MUST survive 100%
    rows_after = repo.list_sniper_signals(min_score=70.0, limit=300, max_age_days=5)
    assert rows_after[0]["outcome_status"] == "HIT_TP2"
    assert rows_after[0]["realized_r"] == out.realized_r

    tracker2 = SniperHitRateTracker()
    tracker2.restore_from_journal(rows_after)
    sc = tracker2.get_scorecard()
    assert sc.evaluated_count == 1
    assert sc.overall_win_rate_pct == 100.0

    # Verify 5-min dedup returns canonical signal_id & PEPE sub-cent price never prints scientific notation
    from binhphap.sniper.formatter import format_sniper_telegram_message
    from binhphap.sniper.models import SniperSignal

    canon_id = repo.save_sniper_signal(
        {
            "signal_id": "snp_pepe_1",
            "symbol": "PEPE/USDT",
            "setup_name": "FVG_VWAP_MITIGATION",
            "side": "LONG",
            "timeframe": "3m",
            "confluence_score": 78.0,
            "grade": "A",
            "created_at": datetime.now(timezone.utc).isoformat(),
        },
        dedup_window_minutes=5,
    )
    dup_id = repo.save_sniper_signal(
        {
            "signal_id": "snp_pepe_2",
            "symbol": "PEPE/USDT",
            "setup_name": "FVG_VWAP_MITIGATION",
            "side": "LONG",
            "timeframe": "3m",
            "confluence_score": 81.0,
            "grade": "A+",
            "created_at": datetime.now(timezone.utc).isoformat(),
        },
        dedup_window_minutes=5,
    )
    assert canon_id == "snp_pepe_1" and dup_id == "snp_pepe_1"

    pepe_sig = SniperSignal(
        symbol="PEPE/USDT",
        timeframe="3m",
        setup_name="FVG_VWAP_MITIGATION",
        side="LONG",
        entry_low=0.00000912,
        entry_high=0.00000915,
        max_chase_price=0.00000918,
        stop_loss=0.00000904,
        tp1=0.00000922,
        tp2=0.00000931,
        sl_distance_pct=0.88,
        tp1_distance_pct=0.92,
        tp2_distance_pct=1.85,
        rr_tp1=1.0,
        rr_tp2=2.0,
        confluence_score=81.0,
        grade="A+",
    )
    pepe_msg = format_sniper_telegram_message(pepe_sig)
    assert "0.00000912" in pepe_msg
    assert "e-06" not in pepe_msg.lower()
    repo.close()


def test_security_hardening_csrf_origin_and_bruteforce_lockout(tmp_path: Path) -> None:
    root = Path(__file__).resolve().parents[1]
    strong_tok = "S" * 32 + "ecretToken9876"
    env = EnvSettings(
        DATABASE_PATH=str(tmp_path / "sec_hardening.db"),
        DASHBOARD_API_TOKEN=strong_tok,
        ALLOW_SYNTHETIC_FALLBACK=False,
    )
    app = create_app(config=AppConfig.load(root_dir=root, env=env), enable_background_tasks=False)

    with TestClient(app) as client:
        # 1. CSP frame-ancestors 'none' & Permissions-Policy present
        h = client.get("/api/health")
        assert h.status_code == 200
        assert "frame-ancestors 'none'" in h.headers.get("content-security-policy", "")
        assert "camera=()" in h.headers.get("permissions-policy", "")

        # 2. Cross-origin state-changing write from foreign website MUST be blocked (403 CSRF)
        csrf_resp = client.post(
            "/api/risk/pause",
            headers={"Origin": "https://evil-attacker.example", "X-API-Token": strong_tok},
            json={"paused": True, "reason": "csrf"},
        )
        assert csrf_resp.status_code == 403

        # 3. Same-origin localhost write with valid token succeeds
        ok_resp = client.post(
            "/api/risk/pause",
            headers={"Origin": "http://127.0.0.1:8000", "X-API-Token": strong_tok},
            json={"paused": True, "reason": "legit"},
        )
        assert ok_resp.status_code == 200

        # 4. 10 invalid X-API-Token attempts trigger 60s brute-force lockout (HTTP 429)
        for attempt in range(9):
            bad = client.post(
                "/api/risk/pause",
                headers={"X-API-Token": f"wrong-token-{attempt}"},
                json={"paused": False, "reason": "brute"},
            )
            assert bad.status_code == 401
        locked = client.post(
            "/api/risk/pause",
            headers={"X-API-Token": "wrong-token-10"},
            json={"paused": False, "reason": "brute"},
        )
        assert locked.status_code == 429
        # Even a valid token is temporarily locked out during the 60s window
        still_locked = client.post(
            "/api/risk/pause",
            headers={"X-API-Token": strong_tok},
            json={"paused": False, "reason": "after-lock"},
        )
        assert still_locked.status_code == 429


def test_loopback_httponly_session_cookie_security(tmp_path: Path) -> None:
    root = Path(__file__).resolve().parents[1]
    strong_tok = "L" * 32 + "oopbackKey5432"
    env = EnvSettings(
        DATABASE_PATH=str(tmp_path / "loopback_cookie.db"),
        DASHBOARD_API_TOKEN=strong_tok,
        ALLOW_SYNTHETIC_FALLBACK=False,
    )
    app = create_app(config=AppConfig.load(root_dir=root, env=env), enable_background_tasks=False)

    # 1. Direct local browser (127.0.0.1) receives signed HttpOnly+SameSite=Strict cookie on GET /
    with TestClient(app, base_url="http://127.0.0.1:8000", client=("127.0.0.1", 50001)) as local_client:
        r_page = local_client.get("/")
        assert r_page.status_code == 200
        set_cookie = r_page.headers.get("set-cookie", "")
        assert "tpm_local_session=" in set_cookie
        assert "httponly" in set_cookie.lower()
        assert "samesite=strict" in set_cookie.lower()
        assert strong_tok not in set_cookie  # Never leak raw token into cookie!

        # Same-origin POST works automatically with zero manual copy/paste
        r_ok = local_client.post(
            "/api/risk/pause",
            headers={"Origin": "http://127.0.0.1:8000"},
            json={"paused": True, "reason": "local-cookie"},
        )
        assert r_ok.status_code == 200

        # Cross-origin CSRF attack STILL blocked (403) even with valid cookie!
        r_csrf = local_client.post(
            "/api/risk/pause",
            headers={"Origin": "https://evil.example"},
            json={"paused": False, "reason": "csrf"},
        )
        assert r_csrf.status_code == 403

    # 2. Remote/proxied client (X-Forwarded-For or non-loopback IP) NEVER gets auto-cookie -> 401
    with TestClient(app, base_url="http://127.0.0.1:8000", client=("192.168.1.55", 50002)) as lan_client:
        r_lan_page = lan_client.get("/")
        assert "tpm_local_session=" not in r_lan_page.headers.get("set-cookie", "")
        r_lan_post = lan_client.post("/api/risk/pause", json={"paused": True, "reason": "lan"})
        assert r_lan_post.status_code == 401










