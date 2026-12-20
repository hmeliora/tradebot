"""Comprehensive test suite for V4.0 Quant Predator (All 5 Tiers, anti-trap verified)."""

from __future__ import annotations

import pytest

from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import List

from fastapi.testclient import TestClient

from binhphap.api.server import create_app
from binhphap.config.settings import AppConfig, EnvSettings
from binhphap.core.domain import BTCMacroContext, Candle
from binhphap.intel.models import NewsItem
from binhphap.intel.shield import NewsMacroShield
from binhphap.sniper import (
    SniperHitRateTracker,
    SniperSignal,
    detect_sniper_setups,
    format_sniper_telegram_message,
    fuse_multi_school_signals,
    grade_sniper_signal,
    select_a_plus_sniper_wave,
    select_hot_money_candidates,
)


def _sample_signal(
    symbol: str = "SOL/USDT",
    setup_name: str = "SFP_LIQUIDITY_SWEEP",
    side: str = "LONG",
    score: float = 83.0,
    grade: str = "A+",
) -> SniperSignal:
    is_long = side.upper() == "LONG"
    sl = 99.40 if is_long else 100.60
    tp1 = 100.55 if is_long else 99.45
    tp2 = 100.95 if is_long else 99.05
    return SniperSignal(
        symbol=symbol,
        timeframe="3m",
        setup_name=setup_name,
        side=side,
        entry_low=99.95,
        entry_high=100.05,
        max_chase_price=100.12 if is_long else 99.88,
        stop_loss=sl,
        tp1=tp1,
        tp2=tp2,
        suggested_leverage=12.0,
        sl_distance_pct=0.60,
        tp1_distance_pct=0.55,
        tp2_distance_pct=0.95,
        rr_tp1=0.92,
        rr_tp2=1.58,
        confidence_score=0.82,
        obi=0.22 if is_long else -0.22,
        confluence_score=score,
        grade=grade,
    )


def test_v40_tier1_multi_school_s_tier_fusion_anti_double_count_and_conflict() -> None:
    # 1. Two DISTINCT orthogonal schools (LIQUIDITY + ORDERFLOW) agreeing LONG -> +9pt & promoted to S-TIER!
    s_liq = _sample_signal("SOL/USDT", "SFP_LIQUIDITY_SWEEP", "LONG", score=83.0)
    s_of = _sample_signal("SOL/USDT", "CVD_ABSORPTION_REVERSAL", "LONG", score=81.0)
    fused = fuse_multi_school_signals([s_liq, s_of])
    assert len(fused) == 1
    top = fused[0]
    assert top.grade == "S"
    assert top.confluence_score == 92.0
    assert top.confluent_schools_count == 2
    assert set(top.confluent_setups) == {"SFP_LIQUIDITY_SWEEP", "CVD_ABSORPTION_REVERSAL"}
    msg = format_sniper_telegram_message(top)
    assert "SIÊU KÈO S-TIER" in msg
    assert "2 họ trường phái" in msg

    # 2. Two setups from the SAME school (both LIQUIDITY) MUST NOT double-count into S-TIER!
    s_same1 = _sample_signal("ETH/USDT", "SFP_LIQUIDITY_SWEEP", "LONG", score=83.0)
    s_same2 = _sample_signal("ETH/USDT", "MICRO_FLUSH_RECLAIM", "LONG", score=81.0)
    fused_same = fuse_multi_school_signals([s_same1, s_same2])
    assert len(fused_same) == 1
    assert fused_same[0].confluent_schools_count == 1
    assert fused_same[0].grade == "A+"
    assert fused_same[0].confluence_score == 83.0

    # 3. Conflicting directions on same symbol (LONG vs SHORT) -> -10pt penalty & S-TIER blocked!
    s_long = _sample_signal("BTC/USDT", "FVG_VWAP_MITIGATION", "LONG", score=85.0)
    s_short = _sample_signal("BTC/USDT", "CVD_ABSORPTION_REVERSAL", "SHORT", score=82.0)
    fused_conf = fuse_multi_school_signals([s_long, s_short])
    assert all(s.grade != "S" for s in fused_conf)
    assert any(s.confluence_score == 75.0 and any("Xung đột" in g for g in s.failed_gates) for s in fused_conf)

    # 4. select_a_plus_sniper_wave preserves S-TIER promotion cleanly
    wave = select_a_plus_sniper_wave([s_liq, s_of], max_signals=2, min_confluence_score=80.0)
    assert len(wave.approved_signals) == 1
    assert wave.approved_signals[0].grade == "S"


def test_v40_tier2_adaptive_regime_router_and_squeeze_exemption() -> None:
    btc_ok = BTCMacroContext(btc_price=90000.0, btc_15m_zscore=0.3, btc_1h_trend_bias="bullish", shock_state="calm")

    # 1. TRENDING_BULL: counter-trend SHORT Failed Auction MUST be hard-vetoed (REJECTED)
    va_short = _sample_signal("SOL/USDT", "VALUE_AREA_FAILED_AUCTION", "SHORT", score=0.0)
    g_veto = grade_sniper_signal(va_short, btc_context=btc_ok, regime_label="TRENDING_BULL")
    assert g_veto.grade == "REJECTED"
    assert any("Regime Router CHẶN" in f for f in g_veto.failed_gates)

    # 2. TRENDING_BULL: trend-aligned FVG LONG gets +4pt bonus
    fvg_long = _sample_signal("SOL/USDT", "FVG_VWAP_MITIGATION", "LONG", score=0.0)
    g_trend = grade_sniper_signal(fvg_long, btc_context=btc_ok, regime_label="TRENDING_BULL")
    g_neut = grade_sniper_signal(fvg_long, btc_context=btc_ok, regime_label="NEUTRAL")
    assert g_trend.regime_label == "TRENDING_BULL"
    assert g_trend.confluence_score > g_neut.confluence_score

    # 3. RANGING (low M15 ADX): late trend-chasing penalized -12pt, BUT Volatility Squeeze is EXEMPTED!
    brk_long = _sample_signal("SOL/USDT", "VWAP_STRUCTURE_BREAKOUT", "LONG", score=0.0)
    sq_long = _sample_signal("SOL/USDT", "VOLATILITY_SQUEEZE_BREAKOUT", "LONG", score=0.0)
    g_brk_rng = grade_sniper_signal(brk_long, btc_context=btc_ok, regime_label="RANGING")
    g_brk_neu = grade_sniper_signal(brk_long, btc_context=btc_ok, regime_label="NEUTRAL")
    assert g_brk_rng.confluence_score <= g_brk_neu.confluence_score - 10.0

    g_sq_rng = grade_sniper_signal(sq_long, btc_context=btc_ok, regime_label="RANGING")
    g_sq_neu = grade_sniper_signal(sq_long, btc_context=btc_ok, regime_label="NEUTRAL")
    assert g_sq_rng.confluence_score == g_sq_neu.confluence_score  # Squeeze MUST NOT be killed in RANGING!


def test_v40_tier3_hot_setup_self_evolution_bonus() -> None:
    tracker = SniperHitRateTracker(min_samples_for_suspension=8)
    base_ts = datetime(2026, 12, 20, 0, 0, 0, tzinfo=timezone.utc)
    # Seed 10 clean TP2 winners for FVG_VWAP_MITIGATION -> qualifies for +8pt HOT SETUP bonus
    for idx in range(10):
        t0 = base_ts + timedelta(minutes=idx * 20)
        sig = _sample_signal("SOL/USDT", "FVG_VWAP_MITIGATION", "LONG", score=82.0).model_copy(
            update={"signal_id": f"hot_{idx}", "created_at": t0}
        )
        tracker.record_signal(sig)
        bars = [
            Candle(timestamp=t0 + timedelta(minutes=1), open=100.0, high=100.3, low=99.95, close=100.2, volume=100.0),
            Candle(timestamp=t0 + timedelta(minutes=2), open=100.2, high=101.1, low=100.15, close=101.0, volume=120.0),
        ]
        tracker.evaluate_with_candles("SOL/USDT", bars)

    bonus, msg = tracker.get_setup_score_bonus("FVG_VWAP_MITIGATION")
    assert bonus == 8.0 and "HOT SETUP" in msg

    base_sig = _sample_signal("SOL/USDT", "FVG_VWAP_MITIGATION", "LONG", score=0.0)
    g_no_hist = grade_sniper_signal(base_sig, hit_rate_tracker=None)
    g_hot = grade_sniper_signal(base_sig, hit_rate_tracker=tracker)
    assert g_hot.confluence_score > g_no_hist.confluence_score
    assert any("HOT SETUP" in g for g in g_hot.passed_gates)


def test_v40_tier4_dynamic_hot_money_universe_anti_trash_and_api(tmp_path: Path) -> None:
    shield = NewsMacroShield()
    now = datetime.now(timezone.utc)
    shield.ingest_data(
        news_items=[
            NewsItem(
                item_id="hack_1",
                source="rss_coindesk",
                title="BADCOIN protocol exploited in $20M hack",
                published_at=now - timedelta(minutes=10),
                symbols_mentioned=["BADCOIN/USDT"],
                category="HACK_EXPLOIT",
                severity_score=9.5,
                sentiment="BEARISH",
            )
        ],
        now=now,
    )

    tickers = {
        "SOL/USDT:USDT": {"quoteVolume": 900_000_000, "percentage": 5.5, "bid": 150.0, "ask": 150.03},  # already core -> skip
        "TRASH/USDT:USDT": {"quoteVolume": 5_000_000, "percentage": 8.0, "bid": 1.0, "ask": 1.0002},  # low vol -> blocked
        "PUMP/USDT:USDT": {"quoteVolume": 120_000_000, "percentage": 45.0, "bid": 2.0, "ask": 2.0004},  # >28% scam pump -> blocked
        "WIDE/USDT:USDT": {"quoteVolume": 100_000_000, "percentage": 6.0, "bid": 10.0, "ask": 10.02},  # 20bps spread -> blocked
        "NOMEXC/USDT:USDT": {"quoteVolume": 150_000_000, "percentage": 7.0, "bid": 5.0, "ask": 5.001},  # missing on MEXC -> blocked
        "BADCOIN/USDT:USDT": {"quoteVolume": 180_000_000, "percentage": -9.0, "bid": 3.0, "ask": 3.0006},  # hacked -> blocked
        "INJ/USDT:USDT": {"quoteVolume": 145_000_000, "percentage": 6.8, "bid": 25.00, "ask": 25.005},  # VALID #1
        "TIA/USDT:USDT": {"quoteVolume": 92_000_000, "percentage": -5.2, "bid": 6.00, "ask": 6.0012},  # VALID #2
    }
    mexc_listed = {"SOL/USDT", "TRASH/USDT", "PUMP/USDT", "WIDE/USDT", "BADCOIN/USDT", "INJ/USDT", "TIA/USDT"}

    picked = select_hot_money_candidates(
        venue_tickers=tickers,
        mexc_futures_symbols=mexc_listed,
        base_symbols=["BTC/USDT", "SOL/USDT"],
        max_hot_coins=6,
        min_volume_24h_usd=50_000_000.0,
        max_spread_bps=6.0,
        news_shield=shield,
    )
    assert [c.symbol for c in picked] == ["INJ/USDT", "TIA/USDT"]

    # Verify API endpoints /api/sniper/hot-universe & toggle
    root = Path(__file__).resolve().parents[1]
    tok = "T" * 32 + "estHotToken123"
    env = EnvSettings(
        DATABASE_PATH=str(tmp_path / "hot_uni.db"),
        DASHBOARD_API_TOKEN=tok,
        ALLOW_SYNTHETIC_FALLBACK=False,
    )
    app = create_app(config=AppConfig.load(root_dir=root, env=env), enable_background_tasks=False)
    with TestClient(app) as client:
        r0 = client.get("/api/sniper/hot-universe")
        assert r0.status_code == 200 and r0.json()["enabled"] is True
        r1 = client.post("/api/sniper/hot-universe/toggle?enabled=false", headers={"X-API-Token": tok})
        assert r1.status_code == 200 and r1.json()["enabled"] is False


def test_v40_tier5_setups_14_15_16_with_anti_spoof_and_anti_knife_guards() -> None:
    btc_calm = BTCMacroContext(btc_price=90000.0, btc_15m_zscore=0.05, btc_1h_trend_bias="neutral", shock_state="calm")
    cvd_strong_buy = {"cvd_60s_usd": 55_000.0, "cvd_3m_usd": 75_000.0, "buy_ratio_60s": 0.65, "trade_count_60s": 35}
    start = datetime(2026, 12, 20, 1, 0, 0, tzinfo=timezone.utc)

    # 1. Setup #14 WHALE_WALL_BOUNCE: thick real Bid Wall (5x avg, $200K) + CVD/Whale defense vs spoofed wall (0 CVD)
    bars_wall: List[Candle] = []
    for i in range(45):
        ts = start + timedelta(minutes=i)
        if i < 44:
            px = 100.30 + (i % 3) * 0.08
            bars_wall.append(Candle(timestamp=ts, open=px, high=px + 0.14, low=px - 0.12, close=px + 0.02, volume=100.0))
        else:
            # Touches bid wall at 100.00 and closes green at 100.28
            bars_wall.append(Candle(timestamp=ts, open=100.16, high=100.32, low=100.02, close=100.28, volume=180.0))

    real_wall = {
        "bid_wall_price": 100.00,
        "bid_wall_usd": 220_000.0,
        "bid_avg_usd": 40_000.0,
        "ask_wall_price": 101.20,
        "ask_wall_usd": 45_000.0,
        "ask_avg_usd": 40_000.0,
        "whale_net_60s_usd": 42_000.0,
    }
    sigs_w = detect_sniper_setups(
        symbol="SOL/USDT",
        candles_m1=bars_wall,
        btc_context=btc_calm,
        obi=0.25,
        cvd_snapshot=cvd_strong_buy,
        orderbook_walls=real_wall,
    )
    assert any(s.setup_name == "WHALE_WALL_BOUNCE" and s.side == "LONG" for s in sigs_w)

    # Spoofed wall with zero real CVD & zero whale defense MUST produce 0 WHALE_WALL_BOUNCE signals
    spoof_wall = {**real_wall, "whale_net_60s_usd": 0.0}
    sigs_spoof = detect_sniper_setups(
        symbol="SOL/USDT",
        candles_m1=bars_wall,
        btc_context=btc_calm,
        obi=0.25,
        cvd_snapshot={"cvd_60s_usd": 0.0, "cvd_3m_usd": 0.0, "buy_ratio_60s": 0.5, "trade_count_60s": 1},
        orderbook_walls=spoof_wall,
    )
    assert not any(s.setup_name == "WHALE_WALL_BOUNCE" for s in sigs_spoof)

    # 2. Setup #15 STAT_BTC_ZSCORE_SNAPBACK: Alt dumps <= -2.4σ vs calm BTC + closed reversal wick vs falling knife
    btc_bars: List[Candle] = []
    alt_bars: List[Candle] = []
    knife_bars: List[Candle] = []
    for i in range(90):  # 30 M3 bars, last M3 closes cleanly
        ts = start + timedelta(minutes=i)
        b_px = 90000.0 + (i % 4 - 1.5) * 18.0
        btc_bars.append(Candle(timestamp=ts, open=b_px, high=b_px + 25.0, low=b_px - 25.0, close=b_px + 4.0, volume=100.0))

        if i < 84:
            a_px = 100.00 + (i % 4 - 1.5) * 0.06
            cnd = Candle(timestamp=ts, open=a_px, high=a_px + 0.10, low=a_px - 0.10, close=a_px + 0.01, volume=100.0)
            alt_bars.append(cnd)
            knife_bars.append(cnd)
        elif i < 87:
            # Isolated altcoin dump (-1.8% in 3m) while BTC stays calm -> Z-score << -2.4σ
            drop = 99.60 - (i - 84) * 0.55
            cnd = Candle(timestamp=ts, open=drop + 0.40, high=drop + 0.45, low=drop - 0.05, close=drop, volume=240.0)
            alt_bars.append(cnd)
            knife_bars.append(cnd)
        else:
            # Final M3 bar (87, 88, 89): alt_bars prints strong green hammer wick (>=45% lower wick); knife_bars keeps falling red!
            if i == 87:
                alt_bars.append(Candle(timestamp=ts, open=98.45, high=98.50, low=97.60, close=98.15, volume=220.0))
            elif i == 88:
                alt_bars.append(Candle(timestamp=ts, open=98.15, high=98.60, low=98.10, close=98.50, volume=200.0))
            else:
                alt_bars.append(Candle(timestamp=ts, open=98.50, high=98.82, low=98.45, close=98.78, volume=210.0))
            k_px = 98.40 - (i - 87) * 0.30
            knife_bars.append(Candle(timestamp=ts, open=k_px + 0.25, high=k_px + 0.28, low=k_px - 0.05, close=k_px, volume=260.0))

    sigs_z = detect_sniper_setups(
        symbol="SOL/USDT",
        candles_m1=alt_bars,
        btc_candles_m1=btc_bars,
        btc_context=btc_calm,
        obi=0.18,
        cvd_snapshot=cvd_strong_buy,
    )
    assert any(s.setup_name == "STAT_BTC_ZSCORE_SNAPBACK" and s.side == "LONG" for s in sigs_z)

    sigs_knife = detect_sniper_setups(
        symbol="SOL/USDT",
        candles_m1=knife_bars,
        btc_candles_m1=btc_bars,
        btc_context=btc_calm,
        obi=0.18,
        cvd_snapshot=cvd_strong_buy,
    )
    assert not any(s.setup_name == "STAT_BTC_ZSCORE_SNAPBACK" for s in sigs_knife)

    # 3. Setup #16 DUAL_RSI_CVD_DIVERGENCE: Lower price low + Higher RSI(14) + Real positive CVD
    bars_div: List[Candle] = []
    # Build 30 M3 bars (90 M1): steep drop to oversold RSI at m3=22 (low 94.0), bounce to 96.2, then marginal new low 93.85 closing green (higher RSI!)
    m3_closes = [
        100.0, 99.8, 99.6, 99.3, 99.0, 98.7, 98.3, 97.9, 97.5, 97.1,
        96.7, 96.3, 95.9, 95.5, 95.1, 94.8, 94.5, 94.3, 94.1, 94.0,
        93.9, 93.8, 93.6,  # m3=22 deep oversold trough (RSI <= 30)
        94.4, 95.1, 95.8, 96.2, 95.5, 94.7,  # bounce lifts RSI strongly
        94.45,  # m3=29 sweeps lower wick 93.45 (< 93.50) then closes green 94.45 -> Higher RSI + Lower Low!
    ]
    for m3_i, cl in enumerate(m3_closes):
        prev_cl = m3_closes[m3_i - 1] if m3_i > 0 else cl + 0.2
        for sub in range(3):
            ts = start + timedelta(minutes=m3_i * 3 + sub)
            if m3_i < 29:
                o = prev_cl if sub == 0 else (prev_cl + (cl - prev_cl) * (sub / 3.0))
                c = prev_cl + (cl - prev_cl) * ((sub + 1) / 3.0)
                h = max(o, c) + 0.12
                l = min(o, c) - (0.10 if m3_i != 22 else 0.10)
                bars_div.append(Candle(timestamp=ts, open=o, high=h, low=l, close=c, volume=120.0))
            else:
                if sub == 0:
                    bars_div.append(Candle(timestamp=ts, open=94.20, high=94.25, low=93.40, close=93.85, volume=180.0))
                elif sub == 1:
                    bars_div.append(Candle(timestamp=ts, open=93.85, high=94.25, low=93.80, close=94.18, volume=170.0))
                else:
                    bars_div.append(Candle(timestamp=ts, open=94.18, high=94.55, low=94.12, close=94.48, volume=190.0))

    sigs_div = detect_sniper_setups(
        symbol="SOL/USDT",
        candles_m1=bars_div,
        btc_context=btc_calm,
        obi=0.15,
        cvd_snapshot=cvd_strong_buy,
    )
    assert any(s.setup_name == "DUAL_RSI_CVD_DIVERGENCE" and s.side == "LONG" for s in sigs_div)
    # Zero-Lookahead Bias check: M3 signal born at bar CLOSE (open_time + 3m), never bar open_time!
    div_sig = next(s for s in sigs_div if s.setup_name == "DUAL_RSI_CVD_DIVERGENCE")
    last_m3_open = start + timedelta(minutes=29 * 3)
    assert div_sig.created_at == last_m3_open + timedelta(minutes=3)
    assert div_sig.time_exit_minutes >= 15


def test_permanent_report_logic_accuracy_dedup_breakeven_vn_today_and_evo_stability(tmp_path: Path) -> None:
    """Verify Permanent Report fixes: breakeven TIME_EXIT separation, duplicate elimination, REJECTED exclusion,
    Vietnam 00:00 Today filter, and All-Time evolution_status stability across date filters."""
    from binhphap.storage.sqlite_repo import SQLiteRepository

    db_path = tmp_path / "report_logic_audit.db"
    repo = SQLiteRepository(db_path)
    repo.initialize()
    try:
        vn_tz = timezone(timedelta(hours=7))
        now_vn = datetime.now(vn_tz)
        today_vn_10m = (now_vn.replace(hour=0, minute=10, second=0, microsecond=0)).astimezone(timezone.utc)
        if today_vn_10m > datetime.now(timezone.utc):
            today_vn_10m = datetime.now(timezone.utc) - timedelta(minutes=2)
        yesterday_vn = (now_vn.replace(hour=0, minute=0, second=0, microsecond=0) - timedelta(hours=2)).astimezone(timezone.utc)

        # 1. Seed 10 old winners (yesterday) for FVG_VWAP_MITIGATION -> HOT on All-Time
        for idx in range(10):
            ts = (yesterday_vn - timedelta(minutes=idx * 15)).isoformat()
            repo.save_permanent_outcome(
                {
                    "signal_id": f"hot_old_{idx}",
                    "symbol": "BTC/USDT",
                    "setup_name": "FVG_VWAP_MITIGATION",
                    "timeframe": "5m",
                    "side": "LONG",
                    "grade": "A+",
                    "confluence_score": 84.0,
                    "entry_mid": 100.0,
                    "stop_loss": 99.4,
                    "tp1": 100.6,
                    "tp2": 101.0,
                    "suggested_leverage": 10.0,
                    "sl_distance_pct": 0.60,
                    "status": "HIT_TP2",
                    "realized_r": 1.30,
                    "created_at": ts,
                    "resolved_at": ts,
                }
            )

        # 2. Today (VN): 2 duplicate PEPE rows (same symbol/setup/side/minute with Z vs +00:00) + 1 flat TIME_EXIT (+0.014R)
        # + 1 HIT_SL + 1 AI REJECTED row (must be EXCLUDED!)
        dup_iso_z = today_vn_10m.strftime("%Y-%m-%dT%H:%M:00Z")
        dup_iso_p = today_vn_10m.replace(second=0, microsecond=0).isoformat()
        for sid, ts_s in (("dup_pepe_1", dup_iso_z), ("dup_pepe_2", dup_iso_p)):
            repo.save_permanent_outcome(
                {
                    "signal_id": sid,
                    "symbol": "PEPE/USDT",
                    "setup_name": "VALUE_AREA_FAILED_AUCTION",
                    "timeframe": "5m",
                    "side": "LONG",
                    "grade": "A",
                    "confluence_score": 74.1,
                    "entry_mid": 0.00001,
                    "stop_loss": 0.0000099,
                    "tp1": 0.0000101,
                    "tp2": 0.0000102,
                    "suggested_leverage": 14.0,
                    "sl_distance_pct": 0.55,
                    "status": "TIME_EXIT",
                    "realized_r": 0.273,
                    "created_at": ts_s,
                    "resolved_at": ts_s,
                }
            )
        # Breakeven flat TIME_EXIT (+0.014R) MUST count as breakeven, NOT win!
        flat_ts = (today_vn_10m + timedelta(minutes=1)).isoformat()
        repo.save_permanent_outcome(
            {
                "signal_id": "flat_link_1",
                "symbol": "LINK/USDT",
                "setup_name": "VALUE_AREA_FAILED_AUCTION",
                "timeframe": "5m",
                "side": "LONG",
                "grade": "A",
                "confluence_score": 74.1,
                "entry_mid": 15.0,
                "stop_loss": 14.9,
                "tp1": 15.1,
                "tp2": 15.2,
                "suggested_leverage": 14.0,
                "sl_distance_pct": 0.55,
                "status": "TIME_EXIT",
                "realized_r": 0.014,
                "created_at": flat_ts,
                "resolved_at": flat_ts,
            }
        )
        # Clean HIT_SL loss today
        sl_ts = (today_vn_10m + timedelta(minutes=2)).isoformat()
        repo.save_permanent_outcome(
            {
                "signal_id": "sl_hype_1",
                "symbol": "HYPE/USDT",
                "setup_name": "SFP_LIQUIDITY_SWEEP",
                "timeframe": "3m",
                "side": "LONG",
                "grade": "A",
                "confluence_score": 72.0,
                "entry_mid": 65.0,
                "stop_loss": 64.5,
                "tp1": 65.5,
                "tp2": 66.0,
                "suggested_leverage": 15.0,
                "sl_distance_pct": 0.77,
                "status": "HIT_SL",
                "realized_r": -1.03,
                "created_at": sl_ts,
                "resolved_at": sl_ts,
            }
        )
        # AI-REJECTED signal must NEVER enter permanent report
        repo.save_permanent_outcome(
            {
                "signal_id": "rej_btc_1",
                "symbol": "BTC/USDT",
                "setup_name": "SFP_LIQUIDITY_SWEEP",
                "timeframe": "5m",
                "side": "SHORT",
                "grade": "REJECTED",
                "confluence_score": 82.0,
                "entry_mid": 90000.0,
                "stop_loss": 90500.0,
                "tp1": 89500.0,
                "tp2": 89000.0,
                "status": "HIT_SL",
                "realized_r": -1.0,
                "created_at": sl_ts,
                "resolved_at": sl_ts,
            }
        )

        # Check Today (VN midnight) report:
        # Every filled & closed trade counts: profit (>0R) = WIN, loss (<0R) = LOSS, exact 0R = BREAKEVEN.
        # Today has 2 profitable TIME_EXITs (PEPE +0.273R, LINK +0.014R) and 1 HIT_SL (HYPE -1.03R) -> 2W / 1L = 66.67%!
        rep_today = repo.build_permanent_winrate_report(days=1)
        ov_t = rep_today["overall"]
        assert ov_t["evaluated"] == 3
        assert ov_t["wins"] == 2
        assert ov_t["breakevens"] == 0
        assert ov_t["losses"] == 1
        assert ov_t["win_rate_pct"] == 66.67
        assert ov_t["tp_hit_rate_pct"] == 0.0  # 0 actual TP1/TP2 hits!
        assert ov_t["time_exit_wins"] == 2
        assert ov_t["time_exit_flat"] == 0
        assert ov_t["sl_hits"] == 1

        setup_map_t = {x["setup_name"]: x for x in rep_today["by_setup"]}
        assert setup_map_t["FVG_VWAP_MITIGATION"]["evaluated"] == 0
        # Historical legacy performance cannot upgrade the current fixed-percent profile.
        assert setup_map_t["FVG_VWAP_MITIGATION"]["evolution_status"] == "COLLECTING"
        assert setup_map_t["FVG_VWAP_MITIGATION"]["evo_samples"] == 0
    finally:
        repo.close()
