"""Isolated unit tests for News & Macro Shield (`binhphap.intel`) and Sniper V2 (`A+ Only`).

Zero network calls, zero touches to data/binhphap.db. Python 3.9+ compatible.
"""

from __future__ import annotations

import pytest

import asyncio
from datetime import datetime, timedelta, timezone
from typing import List, Optional

from binhphap.core.domain import BTCMacroContext, Candle
from binhphap.intel import (
    LiquidationEvent,
    MacroEvent,
    NewsItem,
    NewsMacroShield,
    PolymarketMacroOdds,
    RealtimeMarketStream,
    classify_headline_deterministic,
    extract_mentioned_symbols,
    format_critical_news_telegram_alert,
    parse_binance_cms_notices,
    parse_binance_force_order,
    parse_binance_ticker_stream_message,
    parse_bybit_liquidation,
    parse_bybit_ticker_message,
    parse_faireconomy_calendar,
    parse_polymarket_events,
    parse_rss_xml,
    parse_upbit_notices,
)
from binhphap.sniper import (
    SniperHitRateTracker,
    SniperSignal,
    detect_sniper_setups,
    evaluate_a_plus_sniper_wave,
    format_sniper_abstention_digest,
    format_sniper_telegram_message,
    grade_sniper_signal,
    select_a_plus_sniper_wave,
)


def test_intel_parsers_macro_binance_upbit_rss_polymarket() -> None:
    # 1. FairEconomy / ForexFactory weekly JSON
    fe_payload = [
        {"title": "Core CPI m/m", "country": "USD", "date": "2026-12-20T13:30:00Z", "impact": "High"},
        {"title": "Minor Speech", "country": "EUR", "date": "2026-12-20T14:00:00Z", "impact": "Low"},
    ]
    macro_events = parse_faireconomy_calendar(fe_payload)
    assert len(macro_events) == 1
    assert macro_events[0].title == "Core CPI m/m"
    assert macro_events[0].currency == "USD"

    # 2. Binance CMS notice (Delist)
    binance_payload = {
        "data": {
            "articles": [
                {
                    "code": "abc123",
                    "title": "Notice of Removal of Spot Trading Pairs - DOGE/BTC and SOL",
                    "releaseDate": 1797700000000,
                }
            ]
        }
    }
    bn_items = parse_binance_cms_notices(binance_payload, source_name="binance_cms_delist")
    assert len(bn_items) == 1
    assert bn_items[0].category == "DELIST"
    assert bn_items[0].severity_score >= 8.0
    assert "DOGE/USDT" in bn_items[0].symbols_mentioned
    assert "SOL/USDT" in bn_items[0].symbols_mentioned

    # 3. Upbit notice (Listing)
    upbit_payload = {
        "data": {
            "list": [
                {
                    "id": 9912,
                    "title": "Upbit adds KRW market support for SUI",
                    "created_at": "2026-12-20T10:00:00+09:00",
                }
            ]
        }
    }
    up_items = parse_upbit_notices(upbit_payload)
    assert len(up_items) == 1
    assert up_items[0].category == "LISTING"
    assert "SUI/USDT" in up_items[0].symbols_mentioned

    # 4. RSS XML parser (stdlib ElementTree)
    rss_xml = """<?xml version="1.0" encoding="UTF-8"?>
    <rss version="2.0"><channel>
      <item>
        <title>Major Solana DeFi protocol hacked for $25M exploit</title>
        <link>https://example.com/sol-hack</link>
        <pubDate>Sat, 19 Dec 2026 12:00:00 GMT</pubDate>
      </item>
    </channel></rss>"""
    rss_items = parse_rss_xml(rss_xml, source_name="rss_coindesk")
    assert len(rss_items) == 1
    assert rss_items[0].category == "HACK_EXPLOIT"
    assert rss_items[0].severity_score >= 8.5
    assert "SOL/USDT" in rss_items[0].symbols_mentioned

    # 5. Polymarket Gamma parser
    pm_payload = [
        {
            "slug": "fed-decision-dec-2026",
            "markets": [
                {
                    "question": "Will the Fed cut rates by 25 bps?",
                    "outcomes": '["Yes", "No"]',
                    "outcomePrices": '["0.78", "0.22"]',
                }
            ],
        }
    ]
    pm_odds = parse_polymarket_events(pm_payload)
    assert len(pm_odds) == 1
    assert pm_odds[0].yes_probability_pct == 78.0

    assert "BTC/USDT" in extract_mentioned_symbols("Bitcoin surges above 100k")
    cat, sev, sent = classify_headline_deterministic("Exchange halted withdrawals amid insolvency")
    assert cat == "HACK_EXPLOIT" and sev >= 8.5 and sent == "BEARISH"


def test_news_macro_shield_blackout_hack_delist_listing_and_polymarket() -> None:
    now = datetime(2026, 12, 20, 13, 15, tzinfo=timezone.utc)
    shield = NewsMacroShield()

    # 1. Macro news is advisory; it never blocks a trade.
    cpi = MacroEvent(
        title="US CPI y/y",
        currency="USD",
        impact="High",
        event_time_utc=now + timedelta(minutes=2),
    )
    shield.ingest_data(macro_events=[cpi], now=now)
    dec_cpi = shield.evaluate_trade_safety("BTC/USDT", "LONG", now=now)
    assert dec_cpi.allow_trade is True
    assert dec_cpi.macro_blackout_active is True
    assert dec_cpi.risk_level == "CAUTION"
    assert dec_cpi.size_cap_multiplier == 1.0

    # 2. Outside macro window -> coin-specific HACK blocks SOL LONG but leaves ETH LONG clear
    shield2 = NewsMacroShield()
    sol_hack = NewsItem(
        item_id="hack_sol_1",
        source="rss_coindesk",
        title="Solana protocol exploited for $40M",
        published_at=now - timedelta(minutes=20),
        symbols_mentioned=["SOL/USDT"],
        category="HACK_EXPLOIT",
        severity_score=9.0,
        sentiment="BEARISH",
    )
    sui_list = NewsItem(
        item_id="list_sui_1",
        source="upbit_notice",
        title="Upbit adds KRW market support for SUI",
        published_at=now - timedelta(minutes=10),
        symbols_mentioned=["SUI/USDT"],
        category="LISTING",
        severity_score=7.5,
        sentiment="BULLISH",
    )
    new_crit = shield2.ingest_data(news_items=[sol_hack, sui_list], now=now)
    assert len(new_crit) == 1 and new_crit[0].item_id == "hack_sol_1"

    alert_msg = format_critical_news_telegram_alert(sol_hack)
    assert "HACK" in alert_msg and "SOL/USDT" in alert_msg

    assert shield2.evaluate_trade_safety("SOL/USDT", "LONG", now=now).allow_trade is True
    assert shield2.evaluate_trade_safety("ETH/USDT", "LONG", now=now).allow_trade is True
    # Listing blocks counter-pump SHORT on SUI!
    assert shield2.evaluate_trade_safety("SUI/USDT", "SHORT", now=now).allow_trade is True

    # 3. Polymarket sudden >=10% probability jump -> CAUTION + reduced size cap
    pm1 = PolymarketMacroOdds(
        event_slug="fed-dec",
        market_question="Fed 25bps cut?",
        yes_probability_pct=50.0,
    )
    pm2 = PolymarketMacroOdds(
        event_slug="fed-dec",
        market_question="Fed 25bps cut?",
        yes_probability_pct=65.0,
    )
    shield3 = NewsMacroShield()
    shield3.ingest_data(polymarket_odds=[pm1], now=now - timedelta(minutes=15))
    shield3.ingest_data(polymarket_odds=[pm2], now=now)
    dec_pm = shield3.evaluate_trade_safety("BTC/USDT", "LONG", now=now)
    assert dec_pm.allow_trade is True
    assert dec_pm.risk_level == "CAUTION"
    assert dec_pm.size_cap_multiplier < 1.0


def test_sniper_v2_trend_day_guard_blocks_counter_trend_sfp() -> None:
    """Build a relentless 6-bar M15 BEAR trend day ending in a tiny wick bounce -> LONG SFP blocked."""
    start = datetime(2026, 3, 2, 10, 0, tzinfo=timezone.utc)
    candles: List[Candle] = []
    price = 110.0
    for i in range(90):
        ts = start + timedelta(minutes=i)
        if i < 87:
            o = price
            c = price - 0.08
            h = o + 0.015
            l = c - 0.015
            price = c
            candles.append(Candle(timestamp=ts, open=o, high=h, low=l, close=c, volume=100.0))
        elif i == 87:
            # Sweep below local low inside final M3 bar
            candles.append(Candle(timestamp=ts, open=price, high=price + 0.02, low=price - 0.30, close=price - 0.05, volume=240.0))
        elif i == 88:
            candles.append(Candle(timestamp=ts, open=price - 0.05, high=price + 0.15, low=price - 0.10, close=price + 0.10, volume=220.0))
        else:
            candles.append(Candle(timestamp=ts, open=price + 0.10, high=price + 0.25, low=price + 0.05, close=price + 0.20, volume=220.0))

    sigs = detect_sniper_setups(
        symbol="SOL/USDT",
        candles_m1=candles,
        btc_context=BTCMacroContext(shock_state="calm"),
        obi=0.25,
    )
    assert not any(s.setup_name == "SFP_LIQUIDITY_SWEEP" and s.side == "LONG" for s in sigs)


def test_sniper_v2_funding_countdown_rebound_setup4() -> None:
    """Extreme positive funding at 08:03 UTC (T+3m post-settlement) depressed below VWAP -> LONG rebound."""
    # 72 M1 bars -> 24 M3 bars ending at 08:03..08:05 UTC (timestamp of final M3 bar = 08:03 UTC)
    start = datetime(2026, 3, 5, 6, 54, tzinfo=timezone.utc)
    candles: List[Candle] = []
    for i in range(66):
        ts = start + timedelta(minutes=i)
        candles.append(Candle(timestamp=ts, open=100.0, high=100.08, low=99.94, close=100.02, volume=150.0))
    # Pre-settlement dump (bars 66..68 -> M3 bar at 08:00 UTC)
    for i in range(66, 69):
        ts = start + timedelta(minutes=i)
        candles.append(Candle(timestamp=ts, open=100.0, high=100.02, low=99.62, close=99.65, volume=260.0))
    # Post-settlement green rebound still below VWAP (~99.95) (bars 69..71 -> M3 bar at 08:03 UTC)
    candles.append(Candle(timestamp=start + timedelta(minutes=69), open=99.65, high=99.72, low=99.60, close=99.70, volume=220.0))
    candles.append(Candle(timestamp=start + timedelta(minutes=70), open=99.70, high=99.80, low=99.68, close=99.78, volume=200.0))
    candles.append(Candle(timestamp=start + timedelta(minutes=71), open=99.78, high=99.86, low=99.75, close=99.84, volume=210.0))

    sigs = detect_sniper_setups(
        symbol="DOGE/USDT",
        candles_m1=candles,
        btc_context=BTCMacroContext(shock_state="calm", btc_1h_trend_bias="bullish"),
        obi=0.22,
        funding_rate_8h=0.0006,  # +0.06%/8h extreme positive funding
        next_funding_time=datetime(2026, 3, 5, 16, tzinfo=timezone.utc),
        funding_interval_hours=8,
    )
    fund_sigs = [s for s in sigs if s.setup_name == "FUNDING_COUNTDOWN_REBOUND"]
    assert len(fund_sigs) == 1
    assert fund_sigs[0].side == "LONG"
    assert fund_sigs[0].margin_mode == "CROSS"
    assert fund_sigs[0].suggested_leverage == 50.0
    assert fund_sigs[0].account_equity_usd - fund_sigs[0].suggested_notional_usd * fund_sigs[0].sl_distance_pct / 100.0 > fund_sigs[0].suggested_notional_usd * 0.005

    # Same candle shape far from settlement (11:03 UTC) must NOT fire FUNDING_COUNTDOWN_REBOUND
    shifted = [
        Candle(
            timestamp=c.timestamp + timedelta(hours=3),
            open=c.open,
            high=c.high,
            low=c.low,
            close=c.close,
            volume=c.volume,
        )
        for c in candles
    ]
    sigs_off_window = detect_sniper_setups(
        symbol="DOGE/USDT",
        candles_m1=shifted,
        btc_context=BTCMacroContext(shock_state="calm"),
        obi=0.22,
        funding_rate_8h=0.0006,
        next_funding_time=datetime(2026, 3, 5, 16, tzinfo=timezone.utc),
        funding_interval_hours=8,
    )
    assert not any(s.setup_name == "FUNDING_COUNTDOWN_REBOUND" for s in sigs_off_window)

    # The same 11:06 decision IS in a real hourly funding window ending at 11:00.
    hourly = detect_sniper_setups(
        symbol="DOGE/USDT", candles_m1=shifted,
        btc_context=BTCMacroContext(shock_state="calm", btc_1h_trend_bias="bullish"),
        obi=0.22, funding_rate_8h=0.0006,
        next_funding_time=datetime(2026, 3, 5, 12, tzinfo=timezone.utc),
        funding_interval_hours=1,
    )
    assert any(s.setup_name == "FUNDING_COUNTDOWN_REBOUND" for s in hourly)
    unknown_schedule = detect_sniper_setups(
        symbol="DOGE/USDT", candles_m1=candles, obi=0.22, funding_rate_8h=0.0006,
    )
    assert not any(s.setup_name == "FUNDING_COUNTDOWN_REBOUND" for s in unknown_schedule)


def test_sniper_hit_rate_tracker_conservative_sl_before_tp_and_auto_suspension() -> None:
    tracker = SniperHitRateTracker(min_samples_for_suspension=4, min_win_rate_pct=55.0, min_expectancy_r=0.05)
    t0 = datetime(2026, 3, 10, 12, 0, tzinfo=timezone.utc)

    # Record 4 signals for MICRO_FLUSH_RECLAIM and resolve 3 as HIT_SL (including same-candle SL-before-TP!)
    for idx in range(4):
        sig_time = t0 + timedelta(minutes=idx * 20)
        sig = SniperSignal(
            signal_id=f"snp_test_{idx}",
            symbol="SOL/USDT",
            timeframe="1m",
            setup_name="MICRO_FLUSH_RECLAIM",
            side="LONG",
            grade="A+",
            confluence_score=85.0,
            entry_low=99.95,
            entry_high=100.05,
            max_chase_price=100.10,
            stop_loss=99.50,
            tp1=100.60,
            tp2=101.00,
            time_exit_minutes=10,
            created_at=sig_time,
        )
        tracker.record_signal(sig)
        if idx < 3:
            # Same-candle touches BOTH entry, SL (99.45), and TP2 (101.20) -> conservative SL-before-TP = HIT_SL!
            bars = [
                Candle(timestamp=sig_time + timedelta(minutes=1), open=100.0, high=101.20, low=99.45, close=100.80, volume=100.0)
            ]
        else:
            # Clean winner: fills at minute 1, hits TP1 & TP2 cleanly at minute 2
            bars = [
                Candle(timestamp=sig_time + timedelta(minutes=1), open=100.0, high=100.30, low=99.95, close=100.25, volume=100.0),
                Candle(timestamp=sig_time + timedelta(minutes=2), open=100.25, high=101.10, low=100.20, close=101.05, volume=100.0),
            ]
        resolved = tracker.evaluate_with_candles("SOL/USDT", bars)
        assert len(resolved) == 1
        assert resolved[0].status == ("HIT_SL" if idx < 3 else "HIT_TP2")

    healthy, msg = tracker.is_setup_healthy("MICRO_FLUSH_RECLAIM")
    assert healthy is False
    assert "Tự khóa" in msg

    card = tracker.get_scorecard()
    assert card.evaluated_count == 4
    assert card.overall_win_rate_pct == 25.0
    assert "MICRO_FLUSH_RECLAIM" in card.suspended_setups

    # Persistence round-trip check
    restored = SniperHitRateTracker.from_dict(tracker.to_dict())
    assert restored.is_setup_healthy("MICRO_FLUSH_RECLAIM")[0] is False


def test_sniper_v2_strict_a_plus_only_and_ai_devils_advocate_veto() -> None:
    now = datetime(2026, 3, 15, 14, 0, tzinfo=timezone.utc)
    clean_shield = NewsMacroShield()
    clean_shield.ingest_data(macro_events=[], news_items=[], now=now)

    # 1. Weak B-grade signal (counter-OBI, marginal RR) must be rejected in A+ Only mode
    weak_sig = SniperSignal(
        signal_id="snp_weak",
        symbol="ETH/USDT",
        timeframe="3m",
        setup_name="SFP_LIQUIDITY_SWEEP",
        side="LONG",
        entry_low=3000.0,
        entry_high=3002.0,
        max_chase_price=3005.0,
        stop_loss=2985.0,
        tp1=3016.0,
        tp2=3025.0,
        suggested_leverage=10.0,
        sl_distance_pct=0.50,
        rr_tp1=1.0,
        rr_tp2=1.6,
        confidence_score=0.66,
        obi=-0.18,
    )
    res_weak = select_a_plus_sniper_wave(
        [weak_sig],
        max_signals=2,
        min_confluence_score=80.0,
        news_shield=clean_shield,
        now=now,
    )
    assert res_weak.approved_signals == []
    assert len(res_weak.rejected_signals) == 1
    assert "KHÔNG ĐỦ CHẮC" in res_weak.abstention_summary_vi
    digest = format_sniper_abstention_digest(res_weak)
    assert "BÁO CÁO KỶ LUẬT SNIPER A+ ONLY" in digest

    # 2. High-confluence A+ signal passes without AI veto, and gets VETOED when AI says REJECT
    strong_sig = SniperSignal(
        signal_id="snp_aplus",
        symbol="SOL/USDT",
        timeframe="3m",
        setup_name="SFP_LIQUIDITY_SWEEP",
        side="LONG",
        entry_low=100.0,
        entry_high=100.05,
        max_chase_price=100.15,
        stop_loss=99.60,
        tp1=100.60,
        tp2=101.00,
        suggested_leverage=10.0,
        sl_distance_pct=0.40,
        rr_tp1=1.4,
        rr_tp2=2.4,
        confidence_score=0.84,
        obi=0.28,
        spot_perp_basis_bps=-10.0,
        liquidation_burst_usd=2_500_000.0,
    )
    btc_bull = BTCMacroContext(btc_price=95000.0, btc_15m_zscore=0.5, btc_1h_trend_bias="bullish", shock_state="calm")

    async def _ai_approve(prompt: str) -> Optional[str]:
        return '{"verdict": "APPROVE", "fatal_flaw_vi": "Hội tụ sạch, hỗ trợ cứng rõ ràng"}'

    async def _ai_reject(prompt: str) -> Optional[str]:
        return '{"verdict": "REJECT", "fatal_flaw_vi": "Đụng kháng cự mạnh khung H4 ngay trên đầu"}'

    res_pass = asyncio.run(
        evaluate_a_plus_sniper_wave(
            [strong_sig],
            max_signals=2,
            min_confluence_score=80.0,
            btc_context=btc_bull,
            news_shield=clean_shield,
            ai_caller=_ai_approve,
            now=now,
        )
    )
    assert len(res_pass.approved_signals) == 1
    aplus = res_pass.approved_signals[0]
    assert aplus.grade == "A+"
    assert aplus.confluence_score >= 85.0
    assert aplus.ai_verdict == "APPROVE"
    msg = format_sniper_telegram_message(aplus)
    assert "HẠNG A+" in msg and "AI Phản biện: APPROVE" in msg

    res_veto = asyncio.run(
        evaluate_a_plus_sniper_wave(
            [strong_sig],
            max_signals=2,
            min_confluence_score=80.0,
            btc_context=btc_bull,
            news_shield=clean_shield,
            ai_caller=_ai_reject,
            now=now,
        )
    )
    assert res_veto.approved_signals == []
    assert len(res_veto.rejected_signals) == 1
    assert res_veto.rejected_signals[0].grade == "REJECTED"
    assert res_veto.rejected_signals[0].ai_verdict == "REJECT"


def test_realtime_liquidation_parsers_binance_and_bybit() -> None:
    bn_long_liq = {
        "e": "forceOrder",
        "E": 1797700000000,
        "o": {
            "s": "SOLUSDT",
            "S": "SELL",  # forced sell = LONG position liquidated
            "p": "150.0",
            "ap": "149.5",
            "q": "1000.0",
            "z": "1000.0",
            "T": 1797700000100,
        },
    }
    ev = parse_binance_force_order(bn_long_liq)
    assert ev is not None
    assert ev.symbol == "SOL/USDT"
    assert ev.liquidated_side == "LONG"
    assert ev.notional_usd == 149500.0

    bn_short_liq = {
        "e": "forceOrder",
        "o": {"s": "BTCUSDT", "S": "BUY", "ap": "95000.0", "z": "2.0", "T": 1797700000200},
    }
    ev_s = parse_binance_force_order(bn_short_liq)
    assert ev_s is not None
    assert ev_s.symbol == "BTC/USDT"
    assert ev_s.liquidated_side == "SHORT"
    assert ev_s.notional_usd == 190000.0

    bybit_msg = {
        "topic": "allLiquidation.ETHUSDT",
        "ts": 1797700000300,
        "data": [{"s": "ETHUSDT", "S": "Sell", "v": "50.0", "p": "3000.0", "T": 1797700000300}],
    }
    bb_events = parse_bybit_liquidation(bybit_msg)
    assert len(bb_events) == 1
    assert bb_events[0].symbol == "ETH/USDT"
    assert bb_events[0].liquidated_side == "LONG"
    assert bb_events[0].notional_usd == 150000.0


def test_realtime_ticker_parsers_and_merge_freshness() -> None:
    now = datetime(2026, 12, 20, 15, 0, tzinfo=timezone.utc)
    now_ms = int(now.timestamp() * 1000)

    mini_msg = {
        "stream": "!miniTicker@arr",
        "data": [
            {"s": "SOLUSDT", "c": "182.45", "q": "450000000.0", "E": now_ms},
            {"s": "IGNOREDUSDT", "c": "1.23", "q": "1000.0", "E": now_ms},
        ],
    }
    mark_msg = {
        "stream": "!markPrice@arr@1s",
        "data": [
            {"s": "SOLUSDT", "p": "182.50", "r": "0.00045", "E": now_ms + 500},
        ],
    }

    stream = RealtimeMarketStream(tracked_symbols=["SOL/USDT", "BTC/USDT"])
    for u in parse_binance_ticker_stream_message(mini_msg, tracked_symbols={"SOL/USDT", "BTC/USDT"}):
        stream.ingest_ticker(u)
    for u in parse_binance_ticker_stream_message(mark_msg, tracked_symbols={"SOL/USDT", "BTC/USDT"}):
        stream.ingest_ticker(u)

    live = stream.get_live_ticker("SOL/USDT", max_age_seconds=15.0, now=now + timedelta(seconds=2))
    assert live is not None
    assert live.last_price == 182.45
    assert live.mark_price == 182.50
    assert live.funding_rate_8h == 0.00045
    assert stream.get_live_price("SOL/USDT", max_age_seconds=15.0, now=now + timedelta(seconds=2)) == 182.45
    # Stale after > 15s
    assert stream.get_live_price("SOL/USDT", max_age_seconds=15.0, now=now + timedelta(seconds=30)) is None

    # Bybit fallback parser
    bybit_tick = parse_bybit_ticker_message(
        {
            "topic": "tickers.BTCUSDT",
            "ts": now_ms,
            "data": {
                "symbol": "BTCUSDT",
                "lastPrice": "96500.5",
                "markPrice": "96502.0",
                "fundingRate": "0.0001",
                "turnover24h": "9200000000",
            },
        }
    )
    assert bybit_tick is not None
    assert bybit_tick.symbol == "BTC/USDT"
    assert bybit_tick.last_price == 96500.5
    assert bybit_tick.funding_rate_8h == 0.0001


def test_realtime_liquidation_window_pruning_and_sniper_a_plus_boost() -> None:
    now = datetime(2026, 12, 20, 15, 5, tzinfo=timezone.utc)
    stream = RealtimeMarketStream(tracked_symbols=["SOL/USDT"])

    # Old expired liquidation (> 60s ago)
    stream.ingest_liquidation_event(
        LiquidationEvent(
            exchange="binance",
            symbol="SOL/USDT",
            liquidated_side="LONG",
            price=180.0,
            qty=10000.0,
            notional_usd=1_800_000.0,
            timestamp=now - timedelta(seconds=120),
        )
    )
    # Fresh LONG liquidation burst ($2.4M) + fresh SHORT liquidation ($300k)
    stream.ingest_liquidation_event(
        LiquidationEvent(
            exchange="binance",
            symbol="SOL/USDT",
            liquidated_side="LONG",
            price=178.0,
            qty=13483.15,
            notional_usd=2_400_000.0,
            timestamp=now - timedelta(seconds=15),
        )
    )
    stream.ingest_liquidation_event(
        LiquidationEvent(
            exchange="binance",
            symbol="SOL/USDT",
            liquidated_side="SHORT",
            price=179.0,
            qty=1675.98,
            notional_usd=300_000.0,
            timestamp=now - timedelta(seconds=10),
        )
    )

    burst_long = stream.get_aligned_liquidation_burst_for_sniper("SOL/USDT", "LONG", window_seconds=60, now=now)
    assert burst_long == 2_400_000.0
    st = stream.status(now=now)
    assert st.global_60s_liq_usd == 2_700_000.0
    assert st.top_60s_liq_by_symbol["SOL/USDT"] == 2_700_000.0

    # Feed real-time burst into Sniper V2 A+ grader
    cand = SniperSignal(
        signal_id="snp_rt_liq",
        symbol="SOL/USDT",
        timeframe="3m",
        setup_name="SFP_LIQUIDITY_SWEEP",
        side="LONG",
        entry_low=178.5,
        entry_high=178.6,
        max_chase_price=178.8,
        stop_loss=177.8,
        tp1=179.5,
        tp2=180.3,
        suggested_leverage=10.0,
        sl_distance_pct=0.42,
        rr_tp1=1.3,
        rr_tp2=2.3,
        confidence_score=0.78,
        obi=0.22,
    )
    graded = grade_sniper_signal(
        cand,
        btc_context=BTCMacroContext(btc_1h_trend_bias="bullish", shock_state="calm"),
        liquidation_burst_usd=burst_long,
    )
    assert graded.grade == "A+"
    assert any("Cụm thanh lý thật" in g for g in graded.passed_gates)


def test_headline_classifier_avoids_substring_false_positives() -> None:
    # 'hackathon' must NOT trigger hack; 'banking'/'sector'/'second' must NOT trigger ban/SEC!
    cat1, sev1, sent1 = classify_headline_deterministic(
        "Solana hackathon launches new banking sector second-layer Band Protocol tool"
    )
    assert cat1 == "GENERAL"
    assert sev1 <= 3.0
    assert sent1 == "NEUTRAL"

    # Genuine hack & SEC ban must still trigger cleanly
    cat2, sev2, _ = classify_headline_deterministic("Major DeFi bridge hacked for $15M")
    assert cat2 == "HACK_EXPLOIT" and sev2 >= 8.5

    cat3, sev3, _ = classify_headline_deterministic("SEC announces crackdown and ban on unregistered staking")
    assert cat3 == "REGULATORY" and sev3 >= 6.5


def test_sniper_v2_no_repaint_incomplete_m3_and_small_account_sizing() -> None:
    start = datetime(2026, 3, 1, 8, 0, tzinfo=timezone.utc)
    candles: List[Candle] = []
    for i in range(87):
        ts = start + timedelta(minutes=i)
        offset = 0.35 if (i % 6) >= 3 else 0.05
        o = 100.10 + offset
        c = 100.18 + offset
        candles.append(Candle(timestamp=ts, open=o, high=max(o, c) + 0.12, low=max(100.0, min(o, c) - 0.10), close=c, volume=100.0))
    # Complete M3 SFP bar at minutes 87..89
    candles.append(Candle(timestamp=start + timedelta(minutes=87), open=100.15, high=100.20, low=99.75, close=100.05, volume=220.0))
    candles.append(Candle(timestamp=start + timedelta(minutes=88), open=100.05, high=100.30, low=99.95, close=100.25, volume=180.0))
    candles.append(Candle(timestamp=start + timedelta(minutes=89), open=100.25, high=100.40, low=100.10, close=100.35, volume=180.0))

    # On exact M3 close (90 bars) with small $20 equity -> detects SFP and respects proportional risk sizing
    sigs_closed = detect_sniper_setups(
        symbol="SOL/USDT",
        candles_m1=candles,
        btc_context=BTCMacroContext(shock_state="calm", btc_1h_trend_bias="bullish"),
        obi=0.22,
        account_equity_usd=20.0,
    )
    sfp = [s for s in sigs_closed if s.setup_name == "SFP_LIQUIDITY_SWEEP"]
    assert len(sfp) >= 1
    # Proportional 0.35% of $20 = $0.07 risk -> notional stays tiny (~$10-$20), NOT blown up to $100!
    assert sfp[0].suggested_notional_usd <= 35.0

    # Append 1 minute of a NEW incomplete M3 bar (91 bars total) -> must NOT re-emit stale/partial M3 SFP!
    candles_partial = list(candles) + [
        Candle(timestamp=start + timedelta(minutes=90), open=100.35, high=100.38, low=100.32, close=100.36, volume=90.0)
    ]
    sigs_partial = detect_sniper_setups(
        symbol="SOL/USDT",
        candles_m1=candles_partial,
        btc_context=BTCMacroContext(shock_state="calm", btc_1h_trend_bias="bullish"),
        obi=0.22,
        account_equity_usd=20.0,
    )
    assert not any(s.setup_name == "SFP_LIQUIDITY_SWEEP" for s in sigs_partial)


def test_learning_gate_persists_adwin_states() -> None:
    from binhphap.core.enums import MarketRegime, StrategyKind
    from binhphap.learning import LearningGate, TradeTelemetryRecord

    saved_keys: List[str] = []

    def _capture(key: str, payload: str, updated_at: str) -> None:
        saved_keys.append(key)

    gate = LearningGate(persist_callback=_capture)
    rec = TradeTelemetryRecord(
        position_id="pos_adwin_persist",
        source="paper",
        strategy_kind=StrategyKind.DIRECTIONAL_TREND,
        symbol="SOL/USDT",
        exchange="bybit",
        regime=MarketRegime.TRENDING,
        status="closed",
        notional_usd=500.0,
        entry_price=100.0,
        net_pnl_usd=15.0,
        risk_budget_usd=10.0,
    )
    gate.on_trade_closed(rec)
    assert "bandit_v1" in saved_keys
    assert "council_calibration_v1" in saved_keys
    assert "adwin_arb_v1" in saved_keys
    assert "adwin_dir_v1" in saved_keys


def test_sniper_v2_volatility_squeeze_breakout_setup5() -> None:
    """25 M5 bars (125 M1 bars): 24 sideways coiled bars (BB inside KC) + strong breakout bar #25."""
    start = datetime(2026, 3, 6, 10, 0, tzinfo=timezone.utc)
    candles: List[Candle] = []

    for m5_idx in range(24):
        close_target = 100.04 if (m5_idx % 2 == 0) else 99.96
        for sub in range(5):
            ts = start + timedelta(minutes=m5_idx * 5 + sub)
            o = 100.00 if sub == 0 else close_target
            h = 100.22 if sub == 1 else max(o, close_target) + 0.04
            l = 99.78 if sub == 2 else min(o, close_target) - 0.04
            c = close_target
            candles.append(Candle(timestamp=ts, open=o, high=h, low=l, close=c, volume=100.0))

    # Final closed M5 breakout bar (minutes 120..124): strong green surge above BB upper & prior 5-bar high
    for sub in range(5):
        ts = start + timedelta(minutes=120 + sub)
        o = 100.04 + sub * 0.14
        c = 100.18 + sub * 0.15 if sub < 4 else 100.78
        h = max(o, c) + (0.04 if sub == 4 else 0.02)
        l = 100.00 if sub == 0 else min(o, c) - 0.02
        candles.append(Candle(timestamp=ts, open=o, high=h, low=l, close=c, volume=240.0))

    sigs = detect_sniper_setups(
        symbol="SOL/USDT",
        candles_m1=candles,
        btc_context=BTCMacroContext(shock_state="calm", btc_1h_trend_bias="bullish"),
        obi=0.22,
        account_equity_usd=1000.0,
    )
    sq = [s for s in sigs if s.setup_name == "VOLATILITY_SQUEEZE_BREAKOUT"]
    assert len(sq) == 1
    assert sq[0].side == "LONG"
    assert sq[0].timeframe == "5m"
    assert sq[0].margin_mode == "CROSS"
    assert sq[0].suggested_leverage == 50.0
    msg = format_sniper_telegram_message(sq[0])
    assert "Nén Lò Xo Bung Sóng (Squeeze M5)" in msg


def test_sniper_v2_session_orb_breakout_setup6() -> None:
    """24 M5 bars (120 M1 bars) ending 13:55..13:59 UTC (NY ORB window) breaking above 13:30-13:45 range."""
    start = datetime(2026, 3, 6, 12, 0, tzinfo=timezone.utc)
    candles: List[Candle] = []

    for m5_idx in range(24):
        for sub in range(5):
            ts = start + timedelta(minutes=m5_idx * 5 + sub)
            if m5_idx < 18:
                # 12:00..13:29 pre-NY quiet range
                o, h, l, c, vol = 100.00, 100.16, 99.84, 100.02, 100.0
            elif m5_idx in (18, 19, 20):
                # 13:30..13:44 NY 15-min Opening Range [99.80, 100.40]
                o = 100.05
                h = 100.40 if sub == 1 else 100.20
                l = 99.80 if sub == 2 else 99.95
                c = 100.10
                vol = 110.0
            elif m5_idx in (21, 22):
                # 13:45..13:54 consolidation inside ORB (prev_close = 100.30 <= 100.40)
                o, h, l, c, vol = 100.15, 100.35, 99.98, 100.30, 105.0
            else:
                # 13:55..13:59 fresh NY ORB breakout above 100.40
                o = 100.30 + sub * 0.10
                c = 100.42 + sub * 0.10 if sub < 4 else 100.82
                h = max(o, c) + (0.06 if sub == 4 else 0.02)
                l = 100.28 if sub == 0 else min(o, c) - 0.02
                vol = 230.0
            candles.append(Candle(timestamp=ts, open=o, high=h, low=l, close=c, volume=vol))

    sigs = detect_sniper_setups(
        symbol="ETH/USDT",
        candles_m1=candles,
        btc_context=BTCMacroContext(shock_state="calm", btc_1h_trend_bias="bullish"),
        obi=0.20,
        account_equity_usd=1000.0,
    )
    orb = [s for s in sigs if s.setup_name == "SESSION_ORB_BREAKOUT"]
    assert len(orb) == 1
    assert orb[0].side == "LONG"
    assert orb[0].timeframe == "5m"
    assert any("NY_ORB" in r for r in orb[0].reasons)
    assert orb[0].margin_mode == "CROSS"
    assert orb[0].suggested_leverage == 50.0

    # Shifted +4 hours (17:55 UTC, outside London & NY ORB windows) -> must NOT fire ORB
    shifted = [
        Candle(
            timestamp=c.timestamp + timedelta(hours=4),
            open=c.open,
            high=c.high,
            low=c.low,
            close=c.close,
            volume=c.volume,
        )
        for c in candles
    ]
    sigs_off = detect_sniper_setups(
        symbol="ETH/USDT",
        candles_m1=shifted,
        btc_context=BTCMacroContext(shock_state="calm", btc_1h_trend_bias="bullish"),
        obi=0.20,
    )
    assert not any(s.setup_name == "SESSION_ORB_BREAKOUT" for s in sigs_off)


def test_ai_bull_vs_bear_debate_structured_verdict() -> None:
    from binhphap.intel import run_ai_devils_advocate

    async def _debate_caller(prompt: str) -> Optional[str]:
        assert "Bull vs Bear" in prompt
        return (
            '{"verdict": "CAUTION", '
            '"bull_case_vi": "Bung nen lo xo kem Volume 2.4x manh", '
            '"bear_case_vi": "Sat khang cu khung H1 de bi chot loi som", '
            '"fatal_flaw_vi": "Nen giam nua size do sat khang cu H1"}'
        )

    res = asyncio.run(
        run_ai_devils_advocate(
            symbol="SOL/USDT",
            side="LONG",
            setup_name="VOLATILITY_SQUEEZE_BREAKOUT",
            timeframe="5m",
            confluence_score=86.0,
            sl_distance_pct=0.65,
            rr_tp2=2.4,
            btc_zscore=0.4,
            obi=0.22,
            news_summary_vi="Tin sạch",
            reasons=["Squeeze breakout"],
            ai_caller=_debate_caller,
        )
    )
    assert res.used_ai is True
    assert res.verdict == "CAUTION"
    assert res.confidence_adjustment == -6.0
    assert "Bung nen" in res.bull_case_vi
    assert "khang cu" in res.bear_case_vi


def test_groq_and_hybrid_auto_pool_rotation() -> None:
    from binhphap.ai.advisor import AIAdvisor
    from binhphap.config.settings import EnvSettings

    env = EnvSettings(
        AI_ENABLED=True,
        AI_PROVIDER="auto",
        AI_MODEL="gemini-2.5-flash",
        AI_API_KEY="",
        AI_API_KEYS="gsk_GroqKeyOne1111,AIzaGeminiKeyTwo2222",
    )
    advisor = AIAdvisor(env)
    pool = advisor.get_key_pool_status()
    assert len(pool) == 2
    assert pool[0]["provider"] == "groq"
    assert pool[1]["provider"] == "gemini"

    calls: List[str] = []

    class _MockResp:
        def __init__(self, status_code: int, body: dict, text: str = "") -> None:
            self.status_code = status_code
            self._body = body
            self.text = text
            self.headers = {}

        def json(self) -> dict:
            return self._body

    class _HybridClient:
        async def post(self, url: str, headers: dict = None, json: dict = None) -> _MockResp:
            hdrs = headers or {}
            payload = json or {}
            calls.append(url)
            if "api.groq.com" in url:
                # Verify Groq auto-selected active Groq model instead of passing gemini-2.5-flash
                model_used = str(payload.get("model", ""))
                assert model_used and not model_used.startswith("gemini")
                assert hdrs.get("Authorization") == "Bearer gsk_GroqKeyOne1111"
                return _MockResp(429, {}, "rate_limit_exceeded")
            assert "generativelanguage.googleapis.com" in url
            assert hdrs.get("x-goog-api-key") == "AIzaGeminiKeyTwo2222"
            return _MockResp(200, {"candidates": [{"content": {"parts": [{"text": "OK_HYBRID"}]}}]})

    reply = asyncio.run(advisor._call_auto_pool_with_rotation(_HybridClient(), "Reply OK"))  # type: ignore[arg-type]
    assert reply == "OK_HYBRID"
    assert len(calls) >= 2
    assert any("api.groq.com" in u for u in calls)
    assert any("generativelanguage.googleapis.com" in u for u in calls)
    after = advisor.get_key_pool_status()
    assert after[0]["status"] == "COOLDOWN"
    assert after[1]["status"] == "ACTIVE"


def test_smart_db_curation_keeps_gold_lessons_and_prunes_bloat(tmp_path) -> None:
    from binhphap.core.enums import MarketRegime, StrategyKind
    from binhphap.learning.models import TradeTelemetryRecord
    from binhphap.storage.sqlite_repo import SQLiteRepository

    repo = SQLiteRepository(tmp_path / "curate_test.db")
    repo.initialize()
    now = datetime.now(timezone.utc)
    old_45d = now - timedelta(days=45)
    old_10d = now - timedelta(days=10)
    recent_1d = now - timedelta(days=1)

    # Seed telemetry: 1 old LIVE (MUST keep), 1 old huge win + 1 old huge loss (MUST keep as high-impact lessons),
    # 60 old mediocre paper noise rows ($0.10, MUST prune), 10 old backtest rows (MUST prune), 5 recent rows (MUST keep)
    repo.save_telemetry(
        TradeTelemetryRecord(
            telemetry_id="tel_live_old",
            source="live",
            strategy_kind=StrategyKind.DIRECTIONAL_TREND,
            symbol="SOL/USDT",
            regime=MarketRegime.TRENDING,
            status="closed",
            opened_at=old_45d,
            closed_at=old_45d,
            net_pnl_usd=1.2,
            label_win=1,
        )
    )
    repo.save_telemetry(
        TradeTelemetryRecord(
            telemetry_id="tel_big_win",
            source="paper",
            strategy_kind=StrategyKind.DIRECTIONAL_TREND,
            symbol="BTC/USDT",
            regime=MarketRegime.TRENDING,
            status="closed",
            opened_at=old_45d,
            closed_at=old_45d,
            net_pnl_usd=950.0,
            label_win=1,
        )
    )
    repo.save_telemetry(
        TradeTelemetryRecord(
            telemetry_id="tel_big_loss",
            source="paper",
            strategy_kind=StrategyKind.MEAN_REVERSION,
            symbol="ETH/USDT",
            regime=MarketRegime.RANGING,
            status="closed",
            opened_at=old_45d,
            closed_at=old_45d,
            net_pnl_usd=-820.0,
            label_win=0,
        )
    )
    for i in range(60):
        repo.save_telemetry(
            TradeTelemetryRecord(
                telemetry_id=f"tel_noise_{i}",
                source="paper",
                strategy_kind=StrategyKind.MAKER_SCALP,
                symbol="DOGE/USDT",
                regime=MarketRegime.RANGING,
                status="closed",
                opened_at=old_45d - timedelta(minutes=i),
                closed_at=old_45d - timedelta(minutes=i),
                net_pnl_usd=0.10,
                label_win=1,
            )
        )
    for i in range(10):
        repo.save_telemetry(
            TradeTelemetryRecord(
                telemetry_id=f"tel_bt_old_{i}",
                source="backtest",
                strategy_kind=StrategyKind.DIRECTIONAL_TREND,
                symbol="SOL/USDT",
                regime=MarketRegime.TRENDING,
                status="closed",
                opened_at=old_10d,
                closed_at=old_10d,
                net_pnl_usd=5.0,
                label_win=1,
            )
        )
    for i in range(5):
        repo.save_telemetry(
            TradeTelemetryRecord(
                telemetry_id=f"tel_recent_{i}",
                source="paper",
                strategy_kind=StrategyKind.DIRECTIONAL_TREND,
                symbol="SUI/USDT",
                regime=MarketRegime.TRENDING,
                status="closed",
                opened_at=recent_1d,
                closed_at=recent_1d,
                net_pnl_usd=12.0,
                label_win=1,
            )
        )

    rep = repo.curate_and_prune_database(
        backtest_retention_days=7,
        paper_retention_days=30,
        keep_recent_telemetry=10,
        keep_high_impact_lessons=10,
        run_vacuum=True,
    )
    assert rep["deleted_by_table"]["telemetry_old_backtest"] == 10
    assert rep["deleted_by_table"]["telemetry_low_signal"] >= 50

    remaining_ids = {r.telemetry_id for r in repo.list_telemetry(limit=500)}
    # Gold lessons MUST survive!
    assert "tel_live_old" in remaining_ids
    assert "tel_big_win" in remaining_ids
    assert "tel_big_loss" in remaining_ids
    assert "tel_recent_0" in remaining_ids
    assert "tel_bt_old_0" not in remaining_ids
    repo.close()


def test_telegram_slash_commands_menu_and_allowlist(tmp_path) -> None:
    """Verify full 14-command `/` menu registration, allowlist enforcement, arg parsing, and fail-safe errors."""
    from binhphap.api.server import TradingPlatform
    from binhphap.config.settings import AppConfig, EnvSettings

    env = EnvSettings(
        APP_ENV="dev",
        EXECUTION_MODE="signal",
        DATABASE_PATH=str(tmp_path / "tg_cmds.db"),
        DASHBOARD_API_TOKEN="secret-test-token-for-tg",
        ALLOW_SYNTHETIC_FALLBACK=False,
        LIVE_TRADING_ENABLED=False,
        TELEGRAM_ENABLED=False,
        TELEGRAM_ALLOWED_USER_IDS="123456789",
        AI_ENABLED=False,
    )
    cfg = AppConfig.load(env=env)
    platform = TradingPlatform(cfg, enable_background_tasks=False)
    try:
        # 1. Native `/` popup menu has all 14 essential production commands (clean, no leading '/')
        menu_cmds = [item["command"] for item in platform.telegram._menu_commands]
        for expected in (
            "scan",
            "pulse",
            "watch",
            "why",
            "news",
            "score",
            "sniper",
            "status",
            "top",
            "pnl",
            "cleandb",
            "pause",
            "resume",
            "closeall",
        ):
            assert expected in menu_cmds
        assert all(not c.startswith("/") for c in menu_cmds)

        # 2. Strict allowlist blocks unauthorized Telegram users
        blocked = asyncio.run(platform.telegram.handle_incoming_command(999999, "/status"))
        assert blocked is None

        # 3. Pre-populate scan log (0 network calls) and verify /start, /watch, /why SOL, /why@bot, /score, /cleandb
        platform.recent_sniper_scan_log = [
            {
                "symbol": "SOL/USDT",
                "price": 182.5,
                "obi": 0.28,
                "liq_60s_usd": 120000.0,
                "tf_bias": {"15m": "UP", "5m": "UP", "3m": "UP", "1m": "FLAT"},
                "decision_action": "QUAN SÁT",
                "best_score": 68.0,
                "news_summary_vi": "Tin sạch",
                "why_reasons": ["Sóng M15/M5 đồng thuận tăng", "OBI dương +0.28"],
                "missing_reasons": ["Chưa đủ 80đ chuẩn A+ (mới đạt 68đ)"],
                "short_reason_vi": "Đạt 68/100đ — chờ đóng nến xác nhận",
            }
        ]

        start_reply = asyncio.run(platform.telegram.handle_incoming_command(123456789, "/start"))
        assert start_reply is not None and "/scan" in start_reply and "/pulse" in start_reply

        why_reply = asyncio.run(platform.telegram.handle_incoming_command(123456789, "/why@MyTradeBot SOL"))
        assert why_reply is not None and "SOL/USDT" in why_reply and "68/100đ" in why_reply

        watch_reply = asyncio.run(platform.telegram.handle_incoming_command(123456789, "/watch"))
        assert watch_reply is not None and "SOL/USDT" in watch_reply

        score_reply = asyncio.run(platform.telegram.handle_incoming_command(123456789, "/score"))
        assert score_reply is not None and "SCORECARD" in score_reply

        clean_reply = asyncio.run(platform.telegram.handle_incoming_command(123456789, "/cleandb"))
        assert clean_reply is not None and "DỌN RÁC DATABASE" in clean_reply

        unknown_reply = asyncio.run(platform.telegram.handle_incoming_command(123456789, "/khongtontai"))
        assert unknown_reply is not None and "/scan" in unknown_reply

        # 4. Callback error is caught cleanly and returns warning instead of silent crash
        async def _boom() -> str:
            raise RuntimeError("simulated timeout https://api.telegram.org/bot123456:AAAAAAAAAAAAAAAAAAAA/sendMessage")

        platform.telegram.register_command("boom", _boom)
        err_reply = asyncio.run(platform.telegram.handle_incoming_command(123456789, "/boom"))
        assert err_reply is not None and "⚠️" in err_reply and "simulated timeout" in err_reply
        assert "123456:AAAAAAAAAAAAAAAAAAAA" not in err_reply and "[REDACTED]" in err_reply
    finally:
        platform.repo.close()


def test_persistent_sniper_signals_70_plus_journal_survives_restart_and_curation(tmp_path) -> None:
    """Verify >=70pt signals persist in SQLite across restart & DB curation, with 5m dedup & <70pt ignored."""
    from binhphap.storage.sqlite_repo import SQLiteRepository

    db_path = tmp_path / "sniper_journal.db"
    repo = SQLiteRepository(db_path)
    repo.initialize()
    now_iso = datetime.now(timezone.utc).isoformat()

    # 1. Score < 70 MUST be ignored (no low-grade noise in permanent journal)
    repo.save_sniper_signal(
        {
            "signal_id": "snp_low_62",
            "symbol": "DOGE/USDT",
            "setup_name": "SFP_LIQUIDITY_SWEEP",
            "side": "LONG",
            "timeframe": "3m",
            "confluence_score": 62.0,
            "grade": "B",
            "entry_low": 0.14,
            "entry_high": 0.141,
            "stop_loss": 0.138,
            "tp1": 0.144,
            "tp2": 0.147,
            "created_at": now_iso,
        }
    )

    # 2. Score 74 (strong >=70pt) + Score 86 (A+) MUST persist; same (sym, setup, side) within 5m upgrades cleanly
    repo.save_sniper_signal(
        {
            "signal_id": "snp_74_sol",
            "symbol": "SOL/USDT",
            "setup_name": "CVD_ABSORPTION_REVERSAL",
            "side": "LONG",
            "timeframe": "3m",
            "confluence_score": 74.0,
            "grade": "A",
            "entry_low": 180.0,
            "entry_high": 180.4,
            "stop_loss": 179.2,
            "tp1": 181.2,
            "tp2": 182.0,
            "created_at": now_iso,
        }
    )
    repo.save_sniper_signal(
        {
            "signal_id": "snp_76_sol_dup",
            "symbol": "SOL/USDT",
            "setup_name": "CVD_ABSORPTION_REVERSAL",
            "side": "LONG",
            "timeframe": "3m",
            "confluence_score": 76.5,
            "grade": "A",
            "entry_low": 180.0,
            "entry_high": 180.4,
            "stop_loss": 179.2,
            "tp1": 181.2,
            "tp2": 182.0,
            "created_at": now_iso,
        }
    )
    repo.save_sniper_signal(
        {
            "signal_id": "snp_86_btc",
            "symbol": "BTC/USDT",
            "setup_name": "SFP_LIQUIDITY_SWEEP",
            "side": "SHORT",
            "timeframe": "5m",
            "confluence_score": 86.0,
            "grade": "A+",
            "is_a_plus": True,
            "entry_low": 96200.0,
            "entry_high": 96300.0,
            "stop_loss": 96600.0,
            "tp1": 95800.0,
            "tp2": 95450.0,
            "created_at": now_iso,
        }
    )

    # 3. Survives smart DB curation AND full close/reopen (server restart)
    repo.curate_and_prune_database(run_vacuum=False)
    repo.close()

    reopened = SQLiteRepository(db_path)
    reopened.initialize()
    try:
        rows = reopened.list_sniper_signals(min_score=70.0, limit=50)
        assert len(rows) == 2
        by_sym = {r["symbol"]: r for r in rows}
        assert "DOGE/USDT" not in by_sym
        assert by_sym["SOL/USDT"]["signal_id"] == "snp_74_sol"
        assert by_sym["SOL/USDT"]["confluence_score"] == 76.5
        assert by_sym["BTC/USDT"]["confluence_score"] == 86.0
        assert by_sym["BTC/USDT"]["is_a_plus"] is True
    finally:
        reopened.close()

    # 4. Tracker outcome getter works cleanly
    tracker = SniperHitRateTracker()
    sig_obj = SniperSignal(
        signal_id="snp_out_1",
        symbol="SOL/USDT",
        timeframe="3m",
        setup_name="SFP_LIQUIDITY_SWEEP",
        side="LONG",
        entry_low=180.0,
        entry_high=180.2,
        max_chase_price=180.4,
        stop_loss=179.4,
        tp1=181.0,
        tp2=181.8,
        confluence_score=84.0,
        grade="A+",
    )
    tracker.record_signal(sig_obj)
    out = tracker.get_outcome("snp_out_1")
    assert out is not None and out.status == "PENDING"
    assert tracker.get_outcome("missing_id") is None


def test_intel_shield_anti_spam_no_false_bnb_and_no_stale_delist_flood() -> None:
    """Verify Binance micro-cap delists never falsely tag BNB and stale >6h news never flood Telegram."""
    now = datetime(2026, 12, 20, 1, 0, tzinfo=timezone.utc)
    # 1. 'Binance' word in routine micro-cap delist MUST NOT falsely tag BNB/USDT!
    syms = extract_mentioned_symbols("Binance Alpha Will Remove PUNDIAI, XCX, BABYSHARK, PIGGY (2026-12-18)")
    assert "BNB/USDT" not in syms
    assert syms == []
    # Explicit BNB ticker still matches
    assert "BNB/USDT" in extract_mentioned_symbols("BNB Chain emergency security upgrade")

    # 2. Old news (2 days old) and unrelated micro-cap delist MUST NOT emit critical Telegram alerts
    shield = NewsMacroShield()
    stale_hack = NewsItem(
        item_id="old_hack_2d",
        source="rss_coindesk",
        title="Old bridge hack 2 days ago",
        published_at=now - timedelta(days=2),
        symbols_mentioned=["BTC/USDT"],
        category="HACK_EXPLOIT",
        severity_score=9.0,
        sentiment="BEARISH",
    )
    micro_delist = NewsItem(
        item_id="micro_delist_1",
        source="binance_cms_delist",
        title="Binance Alpha Will Remove PUNDIAI, XCX, BABYSHARK",
        published_at=now - timedelta(minutes=15),
        symbols_mentioned=[],
        category="DELIST",
        severity_score=8.5,
        sentiment="BEARISH",
    )
    fresh_tracked_delist = NewsItem(
        item_id="sol_delist_fresh",
        source="binance_cms_delist",
        title="Binance Will Delist SOL Margin Pair",
        published_at=now - timedelta(minutes=10),
        symbols_mentioned=["SOL/USDT"],
        category="DELIST",
        severity_score=8.5,
        sentiment="BEARISH",
    )
    emitted = shield.ingest_data(news_items=[stale_hack, micro_delist, fresh_tracked_delist], now=now)
    assert [x.item_id for x in emitted] == ["sol_delist_fresh"]

    # 3. Verify newly added Bybit, OKX, and CryptoCompare multi-outlet parsers
    from binhphap.intel import parse_bybit_announcements, parse_cryptocompare_news, parse_okx_announcements

    bybit_items = parse_bybit_announcements(
        {
            "result": {
                "list": [
                    {
                        "title": "Bybit Will List SUI Perpetual Contract",
                        "url": "https://announcements.bybit.com/sui",
                        "publishTime": 1797700000000,
                    }
                ]
            }
        }
    )
    assert len(bybit_items) == 1 and bybit_items[0].category == "LISTING" and "SUI/USDT" in bybit_items[0].symbols_mentioned

    okx_items = parse_okx_announcements(
        {
            "code": "0",
            "data": [
                {
                    "details": [
                        {
                            "annType": "announcements-delistings",
                            "title": "OKX Notice of Removal of ARB Margin Pair",
                            "url": "https://www.okx.com/help/arb",
                            "pTime": "1797700000000",
                        }
                    ]
                }
            ],
        }
    )
    assert len(okx_items) == 1 and okx_items[0].category == "DELIST" and "ARB/USDT" in okx_items[0].symbols_mentioned

    cc_items = parse_cryptocompare_news(
        {
            "Data": [
                {
                    "title": "Ethereum DeFi protocol exploited for $40M in flash loan attack",
                    "url": "https://example.com/eth-hack",
                    "published_on": 1797700000,
                    "source": "decrypt",
                }
            ]
        }
    )
    assert len(cc_items) == 1 and cc_items[0].category == "HACK_EXPLOIT" and "ETH/USDT" in cc_items[0].symbols_mentioned


def test_permanent_winrate_ledger_immortal_across_5day_db_cleanup_and_report_api(tmp_path) -> None:
    """Prove sniper_outcomes_ledger NEVER loses win-rate stats across 5-day DB cleanup & verify /api/sniper/report + CSV."""
    from fastapi.testclient import TestClient

    from binhphap.api.server import create_app
    from binhphap.config.settings import AppConfig, EnvSettings
    from binhphap.storage.sqlite_repo import SQLiteRepository

    db_path = tmp_path / "immortal_winrate.db"
    repo = SQLiteRepository(db_path)
    repo.initialize()
    now = datetime.now(timezone.utc)
    old_10d = now - timedelta(days=10)
    recent_1h = now - timedelta(hours=1)

    # 1. Seed an OLD 10-day resolved signal (> 5-day cleanup window)
    repo.save_sniper_signal(
        {
            "signal_id": "old_10d_tp2",
            "symbol": "SOL/USDT",
            "setup_name": "SFP_LIQUIDITY_SWEEP",
            "side": "LONG",
            "timeframe": "5m",
            "confluence_score": 86.0,
            "grade": "A+",
            "entry_low": 150.0,
            "entry_high": 150.2,
            "stop_loss": 149.2,
            "tp1": 151.0,
            "tp2": 152.0,
            "suggested_leverage": 12.0,
            "created_at": old_10d.isoformat(),
        },
        dedup_window_minutes=0,
    )
    repo.update_sniper_signal_outcome(
        "old_10d_tp2",
        "HIT_TP2",
        realized_r=1.18,
        resolved_at=(old_10d + timedelta(minutes=8)).isoformat(),
    )

    # 2. Seed 10 HOT wins on FVG_VWAP_MITIGATION (including an S-Tier >=90 signal)
    for i in range(10):
        sid = f"hot_fvg_{i}"
        t_open = (recent_1h - timedelta(minutes=15 * i)).isoformat()
        t_close = (recent_1h - timedelta(minutes=15 * i - 6)).isoformat()
        repo.save_permanent_outcome(
            {
                "signal_id": sid,
                "symbol": "BTC/USDT" if i % 2 == 0 else "ETH/USDT",
                "setup_name": "FVG_VWAP_MITIGATION",
                "timeframe": "3m",
                "side": "LONG",
                "grade": "S" if i == 0 else "A+",
                "confluence_score": 93.0 if i == 0 else 84.0,
                "entry_mid": 95000.0,
                "stop_loss": 94600.0,
                "tp1": 95360.0,
                "tp2": 95620.0,
                "suggested_leverage": 15.0,
                "sl_distance_pct": 0.42,
                "status": "HIT_TP2" if i < 7 else "HIT_TP1",
                "realized_r": 1.10 if i < 7 else 0.63,
                "created_at": t_open,
                "resolved_at": t_close,
            }
        )

    # 3. Seed 8 weak/losing trades on SESSION_ORB_BREAKOUT -> must classify SUSPENDED
    for i in range(8):
        sid = f"weak_orb_{i}"
        t_open = (old_10d - timedelta(hours=i + 1)).isoformat()
        t_close = (old_10d - timedelta(hours=i + 1) + timedelta(minutes=9)).isoformat()
        is_win = i < 2  # 25% WR -> SUSPENDED
        repo.save_permanent_outcome(
            {
                "signal_id": sid,
                "symbol": "DOGE/USDT",
                "setup_name": "SESSION_ORB_BREAKOUT",
                "timeframe": "5m",
                "side": "SHORT",
                "grade": "A",
                "confluence_score": 73.0,
                "entry_mid": 0.25,
                "stop_loss": 0.252,
                "tp1": 0.248,
                "tp2": 0.246,
                "suggested_leverage": 10.0,
                "sl_distance_pct": 0.80,
                "status": "HIT_TP1" if is_win else "HIT_SL",
                "realized_r": 0.63 if is_win else -1.0,
                "created_at": t_open,
                "resolved_at": t_close,
            }
        )

    # 4. Run 5-day DB cleanup! Old sniper_signals (>5d) MUST be pruned, while sniper_outcomes_ledger MUST stay 100% IMMORTAL!
    rep_clean = repo.curate_and_prune_database(sniper_retention_days=5, run_vacuum=False)
    assert rep_clean["deleted_by_table"]["sniper_signals"] == 1
    assert repo.list_sniper_signals(min_score=70.0, limit=50) == []

    immortal_rows = repo.list_permanent_outcomes(days=None, limit=100)
    assert len(immortal_rows) == 19  # 1 + 10 + 8 = 19, ZERO rows lost!
    assert any(r["signal_id"] == "old_10d_tp2" and r["status"] == "HIT_TP2" for r in immortal_rows)

    # 5. Verify aggregated permanent report metrics
    report = repo.build_permanent_winrate_report(days=None)
    assert report["permanent_storage"] is True
    assert report["overall"]["evaluated"] == 19
    assert report["overall"]["wins"] == 13
    assert report["overall"]["losses"] == 6
    assert report["overall"]["profit_factor"] > 1.5
    assert report["by_tier"]["S_TIER"]["evaluated"] == 1
    assert report["by_tier"]["S_TIER"]["win_rate_pct"] == 100.0
    assert len(report["by_setup"]) >= 16

    by_setup_map = {x["setup_name"]: x for x in report["by_setup"]}
    # Legacy wins/losses remain in history but cannot promote/suspend the new profile.
    assert by_setup_map["FVG_VWAP_MITIGATION"]["evolution_status"] == "COLLECTING"
    assert by_setup_map["SESSION_ORB_BREAKOUT"]["evolution_status"] == "COLLECTING"
    assert by_setup_map["SFP_LIQUIDITY_SWEEP"]["evaluated"] == 1
    assert len(report["equity_curve"]) == 19
    assert len(report["by_hour_vn"]) >= 1
    assert len(report["by_symbol"]) >= 3
    repo.close()

    # 6. Verify /api/sniper/report, /api/export/sniper-report.csv, & Telegram /report on the SAME reopened DB!
    env = EnvSettings(
        APP_ENV="dev",
        EXECUTION_MODE="signal",
        DATABASE_PATH=str(db_path),
        DASHBOARD_API_TOKEN="secret-report-token",
        ALLOW_SYNTHETIC_FALLBACK=False,
        LIVE_TRADING_ENABLED=False,
        TELEGRAM_ENABLED=False,
        TELEGRAM_ALLOWED_USER_IDS="777",
        AI_ENABLED=False,
    )
    app = create_app(AppConfig.load(env=env), enable_background_tasks=False)
    try:
        with TestClient(app) as client:
            r_json = client.get("/api/sniper/report?days=0")
            assert r_json.status_code == 200
            body = r_json.json()
            assert body["overall"]["evaluated"] == 19
            assert body["by_tier"]["S_TIER"]["evaluated"] == 1

            r_7d = client.get("/api/sniper/report?days=7")
            assert r_7d.status_code == 200
            assert r_7d.json()["overall"]["evaluated"] == 10  # Only recent 10 within 7d

            r_csv = client.get("/api/export/sniper-report.csv?days=0")
            assert r_csv.status_code == 200
            assert "text/csv" in r_csv.headers.get("content-type", "")
            assert "old_10d_tp2" in r_csv.text
            assert "FVG_VWAP_MITIGATION" in r_csv.text

        # Verify startup hydrated SniperHitRateTracker from permanent ledger + HOT bonus +8pt works!
        plat = app.state.platform
        bonus_pts, bonus_msg = plat.sniper_tracker.get_setup_score_bonus("FVG_VWAP_MITIGATION")
        assert bonus_pts == 8.0 and "HOT" in bonus_msg
        healthy, _ = plat.sniper_tracker.is_setup_healthy("SESSION_ORB_BREAKOUT")
        assert healthy is False

        tg_rep = asyncio.run(plat.telegram.handle_incoming_command(777, "/report"))
        assert tg_rep is not None and "BÁO CÁO WIN-RATE VĨNH VIỄN" in tg_rep and "FVG_VWAP_MITIGATION" in tg_rep
    finally:
        app.state.platform.repo.close()


def test_production_orderflow_contract_size_hot_resubscribe_and_adaptive_thresholds(tmp_path) -> None:
    """Verify all 5 Production Orderflow fixes: MEXC contractSize, 36-pair hot-resubscribe, Bybit 10-topic batching, and BTC/Alt thresholds."""
    import json

    import pytest

    from binhphap.api.server import TradingPlatform
    from binhphap.config.models import ExchangeFeeConfig
    from binhphap.config.settings import AppConfig, EnvSettings
    from binhphap.core.enums import MarketType
    from binhphap.exchanges.ccxt_adapter import CCXTExchangeAdapter
    from binhphap.intel.realtime_stream import AggTradeEvent, RealtimeMarketStream

    # 1. CCXT MEXC Futures contractSize normalization (500 contracts * 0.0001 BTC = 0.05 BTC = $5,000, NOT $50M!)
    class _FakeMexcSwapClient:
        markets = {
            "BTC/USDT:USDT": {"contract": True, "linear": True, "inverse": False, "contractSize": 0.0001}
        }

        async def fetch_order_book(self, sym: str, limit: int = 20) -> dict:
            assert sym == "BTC/USDT:USDT"
            return {
                "bids": [[100000.0, 500.0], [99990.0, 200.0]],
                "asks": [[100010.0, 300.0], [100020.0, 400.0]],
            }

    fee_cfg = ExchangeFeeConfig(
        ccxt_id="mexc",
        supports_spot=True,
        supports_futures=True,
        spot_maker_fee=0.0,
        spot_taker_fee=0.0005,
        futures_maker_fee=0.0006,
        futures_taker_fee=0.0008,
    )
    adapter = CCXTExchangeAdapter("mexc", fee_cfg)
    adapter._clients[MarketType.FUTURES] = _FakeMexcSwapClient()  # type: ignore[assignment]
    ob = asyncio.run(adapter.fetch_orderbook("BTC/USDT", MarketType.FUTURES, depth=20))
    assert ob is not None
    assert ob.bids[0].amount == pytest.approx(0.05)
    assert ob.bids[0].price * ob.bids[0].amount == pytest.approx(5000.0)
    assert ob.asks[0].amount == pytest.approx(0.03)

    # 2. RealtimeMarketStream: 36-pair cap + hot-resubscribe version bump + Bybit 10-topic chunking
    base_22 = [f"COIN{i:02d}/USDT" for i in range(22)]
    stream = RealtimeMarketStream(tracked_symbols=base_22)
    assert stream.max_cvd_symbols == 36
    assert stream._symbols_version == 0
    assert stream.set_tracked_symbols(base_22) is False  # unchanged
    assert stream._symbols_version == 0
    hot_28 = base_22 + [f"HOT{i}/USDT" for i in range(6)]
    assert stream.set_tracked_symbols(hot_28) is True  # changed -> bumps version for hot re-subscribe
    assert stream._symbols_version == 1

    sent_frames: List[dict] = []

    class _FakeWs:
        async def send(self, payload: str) -> None:
            sent_frames.append(json.loads(payload))

    topics_28 = [f"publicTrade.COIN{i:02d}USDT" for i in range(28)]
    asyncio.run(RealtimeMarketStream._send_bybit_subscribe(_FakeWs(), topics_28, batch_size=10))
    assert [len(f["args"]) for f in sent_frames] == [10, 10, 8]

    snap = stream.get_orderflow_snapshot("HOT0/USDT")
    assert snap["cvd_exchange"] == "binance"
    assert snap["liq_exchange"] == "binance"
    assert snap["symbol_tracked_for_cvd"] is True
    assert snap["cvd_subscribed_count"] == 28

    # 3. Adaptive BTC/ETH vs Altcoin Orderflow thresholds in TradingPlatform.get_live_orderflow()
    assert TradingPlatform._adaptive_orderflow_thresholds("BTC/USDT") == (150_000.0, 120_000.0)
    assert TradingPlatform._adaptive_orderflow_thresholds("SOL/USDT") == (45_000.0, 40_000.0)
    assert TradingPlatform._adaptive_orderflow_thresholds("WIF/USDT") == (20_000.0, 20_000.0)

    env = EnvSettings(
        APP_ENV="dev",
        EXECUTION_MODE="signal",
        DATABASE_PATH=str(tmp_path / "of_prod.db"),
        DASHBOARD_API_TOKEN="secret-of-token",
        ALLOW_SYNTHETIC_FALLBACK=False,
        LIVE_TRADING_ENABLED=False,
        TELEGRAM_ENABLED=False,
        AI_ENABLED=False,
    )
    plat = TradingPlatform(AppConfig.load(env=env), enable_background_tasks=False)
    try:
        # Disable live hub adapters so test is 100% offline/deterministic
        plat.hub._adapters = {}  # type: ignore[attr-defined]
        now = datetime.now(timezone.utc)
        # $25K buy on BTC is small noise -> stays NEUTRAL; $25K buy on WIF is meaningful -> BULL!
        plat.realtime_stream.ingest_trade(
            AggTradeEvent(symbol="BTC/USDT", price=95000.0, qty=0.263, notional_usd=25000.0, is_buy_aggressor=True, timestamp=now)
        )
        plat.realtime_stream.ingest_trade(
            AggTradeEvent(symbol="WIF/USDT", price=1.25, qty=20000.0, notional_usd=25000.0, is_buy_aggressor=True, timestamp=now)
        )
        of_btc = asyncio.run(plat.get_live_orderflow("BTC/USDT", exchange="mexc"))
        of_wif = asyncio.run(plat.get_live_orderflow("WIF/USDT", exchange="mexc"))
        assert of_btc["bias"] == "NEUTRAL"
        assert of_btc["cvd_threshold_usd"] == 150_000.0
        assert of_btc["cvd_exchange"] == "binance"
        assert of_btc["l2_exchange"] == "mexc"
        assert of_wif["bias"] == "BULL"
        assert of_wif["cvd_threshold_usd"] == 20_000.0
    finally:
        plat.repo.close()


def test_institutional_l2_wall_clustering_spoof_detection_and_350ms_whale_sweep() -> None:
    """Verify Production L2 zone clustering (±0.65%), Anti-Spoof wall persistence/pull detection, and 350ms Whale Sweep aggregation."""
    import pytest

    from binhphap.core.domain import OrderBookLevel, OrderBookSnapshot
    from binhphap.core.enums import MarketType
    from binhphap.exchanges.orderflow import L2WallTracker, cluster_l2_liquidity_zones
    from binhphap.intel.realtime_stream import AggTradeEvent, RealtimeMarketStream

    # 1. Clustered L2 Liquidity Zones: 3 adjacent ticks near $99,700 merge into 1 institutional $900K Bid Wall (-0.30%)
    btc_book = OrderBookSnapshot(
        exchange="binance",
        symbol="BTC/USDT",
        market_type=MarketType.FUTURES,
        bids=[
            OrderBookLevel(price=99_995.0, amount=0.4),   # ~$40K near touch
            OrderBookLevel(price=99_900.0, amount=0.5),   # ~$50K
            OrderBookLevel(price=99_800.0, amount=0.5),   # ~$50K
            OrderBookLevel(price=99_705.0, amount=3.0),   # ~$299K  \
            OrderBookLevel(price=99_700.0, amount=3.5),   # ~$349K   |-- SAME 4bps ($40) liquidity zone!
            OrderBookLevel(price=99_695.0, amount=2.5),   # ~$249K  /
        ],
        asks=[
            OrderBookLevel(price=100_005.0, amount=0.5),
            OrderBookLevel(price=100_120.0, amount=0.6),
            OrderBookLevel(price=100_250.0, amount=1.0),
        ],
    )
    clustered = cluster_l2_liquidity_zones(btc_book, max_dist_pct=0.0065)
    bw = clustered["bid_wall"]
    assert bw is not None
    assert bw["levels_count"] == 3
    assert bw["usd"] >= 890_000.0
    assert bw["ratio"] >= 2.5
    assert -0.35 <= bw["dist_pct"] <= -0.25

    # 2. Anti-Spoof Wall Persistence Tracker: NEW -> RELOADING on growth; SPOOF PULLED if vanished untouched!
    tracker = L2WallTracker()
    enr_t0 = tracker.update("binance", "BTC/USDT", clustered, now_mono=1000.0)
    assert enr_t0["bid_wall"]["status"] == "NEW"
    assert enr_t0["bid_spoof_pulled"] is False

    # Same wall still standing & grew +25% after 18s -> RELOADING
    clustered_bigger = dict(clustered)
    clustered_bigger["bid_wall"] = {**clustered["bid_wall"], "usd": clustered["bid_wall"]["usd"] * 1.25}
    enr_t18 = tracker.update("binance", "BTC/USDT", clustered_bigger, now_mono=1018.0)
    assert enr_t18["bid_wall"]["status"] == "RELOADING"
    assert enr_t18["bid_wall"]["age_sec"] == 18

    # Spoof pull test on ETH: big $360K Bid Wall at $3,000 disappears after 6s while mid stays at $3,010!
    eth_spoof = OrderBookSnapshot(
        exchange="binance",
        symbol="ETH/USDT",
        market_type=MarketType.FUTURES,
        bids=[
            OrderBookLevel(price=3009.5, amount=10.0),
            OrderBookLevel(price=3005.0, amount=10.0),
            OrderBookLevel(price=3002.0, amount=10.0),
            OrderBookLevel(price=3000.0, amount=120.0),  # $360K wall
        ],
        asks=[OrderBookLevel(price=3010.5, amount=10.0), OrderBookLevel(price=3015.0, amount=10.0)],
    )
    eth_pulled = OrderBookSnapshot(
        exchange="binance",
        symbol="ETH/USDT",
        market_type=MarketType.FUTURES,
        bids=[
            OrderBookLevel(price=3009.5, amount=10.0),
            OrderBookLevel(price=3005.0, amount=10.0),
            OrderBookLevel(price=3002.0, amount=10.0),
            OrderBookLevel(price=3000.0, amount=5.0),  # Pulled from $360K -> $15K without price touching $3000!
        ],
        asks=[OrderBookLevel(price=3010.5, amount=10.0), OrderBookLevel(price=3015.0, amount=10.0)],
    )
    tracker.update("binance", "ETH/USDT", cluster_l2_liquidity_zones(eth_spoof), now_mono=2000.0)
    after_pull = tracker.update("binance", "ETH/USDT", cluster_l2_liquidity_zones(eth_pulled), now_mono=2006.0)
    assert after_pull["bid_spoof_pulled"] is True
    assert "Rút tường MUA" in after_pull["spoof_alert_vi"]

    # 3. 350ms Institutional Whale Sweep Aggregator: 5 split $21K BTC buys (<$80K each!) merge into ONE $105K SWEEP!
    stream = RealtimeMarketStream(tracked_symbols=["BTC/USDT"])
    t0 = datetime(2026, 12, 20, 3, 50, 0, tzinfo=timezone.utc)
    # Seed a stale 20-minute-old whale print first -> MUST be pruned from live tape!
    stream.ingest_trade(
        AggTradeEvent(
            symbol="BTC/USDT",
            price=94_800.0,
            qty=1.2,
            notional_usd=113_760.0,
            is_buy_aggressor=False,
            timestamp=t0 - timedelta(minutes=20),
        )
    )
    for i, (px, usd) in enumerate(
        [(95_000.0, 20_000.0), (95_008.0, 22_000.0), (95_015.0, 18_000.0), (95_026.0, 25_000.0), (95_038.0, 20_000.0)]
    ):
        stream.ingest_trade(
            AggTradeEvent(
                symbol="BTC/USDT",
                price=px,
                qty=usd / px,
                notional_usd=usd,
                is_buy_aggressor=True,
                timestamp=t0 + timedelta(milliseconds=60 * i),
            )
        )

    snap = stream.get_orderflow_snapshot("BTC/USDT", now=t0 + timedelta(seconds=5))
    assert snap["whale_count_60s"] == 1
    assert snap["whale_sweeps_60s"] == 1
    assert snap["whale_net_60s_usd"] == pytest.approx(105_000.0)
    assert len(snap["symbol_whales"]) == 1  # Stale 20m print pruned; 5 split fills merged into 1 crisp sweep!
    sw = snap["symbol_whales"][0]
    assert sw["tier"] == "SWEEP"
    assert sw["fills_count"] == 5
    assert sw["impact_bps"] == pytest.approx(4.0, abs=0.05)
    assert sw["age_seconds"] == 5


def test_fast_public_kline_parsers_failover_and_ram_cache() -> None:
    """Verify fast direct MEXC/Binance/Bybit kline parsers, instant exchange failover, and RAM TTL cache."""
    from binhphap.exchanges.fast_klines import (
        FastPublicKlineClient,
        parse_binance_fapi_klines,
        parse_bybit_v5_klines,
        parse_mexc_contract_klines,
    )

    mexc_c = parse_mexc_contract_klines(
        {
            "success": True,
            "data": {
                "time": [1700000300, 1700000000],
                "open": [101.0, 100.0],
                "high": [103.0, 102.0],
                "low": [100.5, 99.5],
                "close": [102.5, 101.0],
                "vol": [500.0, 400.0],
            },
        }
    )
    assert len(mexc_c) == 2 and mexc_c[0].open == 100.0 and mexc_c[1].close == 102.5

    bin_c = parse_binance_fapi_klines(
        [
            [1700000000000, "100", "102", "99", "101", "250"],
            [1700000300000, "101", "104", "100", "103", "310"],
        ]
    )
    assert len(bin_c) == 2 and bin_c[1].close == 103.0

    # Bybit returns newest-first -> parser must sort ascending!
    bb_c = parse_bybit_v5_klines(
        {
            "retCode": 0,
            "result": {
                "list": [
                    ["1700000300000", "101", "105", "100", "104", "300", "30000"],
                    ["1700000000000", "100", "102", "99", "101", "200", "20000"],
                ]
            },
        }
    )
    assert len(bb_c) == 2 and bb_c[0].open == 100.0 and bb_c[1].close == 104.0

    # Verify failover MEXC -> Binance and RAM cache hit on second call (0 extra calls)
    client = FastPublicKlineClient(timeout_seconds=2.0)
    calls: List[str] = []

    async def _fake_single(ex: str, sym: str, tf: str, limit: int):
        calls.append(ex)
        if ex == "mexc":
            return []  # Simulate MEXC timeout/failure -> must immediately failover to Binance!
        return [
            Candle(
                timestamp=datetime.fromtimestamp(1700000000 + i * 300, tz=timezone.utc),
                open=100.0 + i,
                high=101.0 + i,
                low=99.0 + i,
                close=100.5 + i,
                volume=100.0,
            )
            for i in range(80)
        ]

    client._fetch_single_exchange = _fake_single  # type: ignore[method-assign]
    c1, ex1 = asyncio.run(client.fetch_klines_fast("mexc", "SOL/USDT", "5m", limit=80))
    assert len(c1) == 80 and ex1 == "binance"
    assert calls == ["mexc", "binance"]

    # Second call within 10s TTL hits RAM cache immediately (no new HTTP calls!)
    c2, ex2 = asyncio.run(client.fetch_klines_fast("mexc", "SOL/USDT", "5m", limit=80))
    assert len(c2) == 80 and ex2 == "binance"
    assert calls == ["mexc", "binance"]


def test_startup_reconcile_grades_old_pending_signals_after_restart_without_false_unfilled(tmp_path) -> None:
    """Prove pre-restart PENDING signals from >2h ago are NEVER falsely marked UNFILLED and get accurately graded on restart."""
    from binhphap.api.server import TradingPlatform
    from binhphap.config.settings import AppConfig, EnvSettings
    from binhphap.storage.sqlite_repo import SQLiteRepository

    db_path = tmp_path / "restart_catchup.db"
    repo = SQLiteRepository(db_path)
    repo.initialize()
    now = datetime.now(timezone.utc).replace(second=0, microsecond=0)
    created_5h_ago = now - timedelta(hours=5)

    # 1. Save a PENDING signal from 5 hours ago (e.g., user exited app before TP/SL hit)
    repo.save_sniper_signal(
        {
            "signal_id": "old_pending_sol_5h",
            "symbol": "SOL/USDT",
            "setup_name": "BREAK_AND_RETEST_FLIP",
            "side": "LONG",
            "timeframe": "3m",
            "confluence_score": 84.0,
            "grade": "A+",
            "entry_low": 149.9,
            "entry_high": 150.1,
            "stop_loss": 149.0,
            "tp1": 150.9,
            "tp2": 151.6,
            "tp1_close_pct": 70,
            "suggested_leverage": 12.0,
            "time_exit_minutes": 12,
            "created_at": created_5h_ago.isoformat(),
        },
        dedup_window_minutes=0,
    )
    repo.close()

    # 2. Simulate app restart 5 hours later (even with SNIPER_ALERTS_ENABLED=false!)
    env = EnvSettings(
        APP_ENV="dev",
        EXECUTION_MODE="signal",
        DATABASE_PATH=str(db_path),
        DASHBOARD_API_TOKEN="secret-catchup-token",
        ALLOW_SYNTHETIC_FALLBACK=False,
        LIVE_TRADING_ENABLED=False,
        SNIPER_ALERTS_ENABLED=False,
        TELEGRAM_ENABLED=False,
        AI_ENABLED=False,
    )
    plat = TradingPlatform(AppConfig.load(env=env), enable_background_tasks=False)
    try:
        # 2a. Coverage guard: passing only the latest 2h M1 candles MUST NOT falsely mark the 5h-old signal UNFILLED!
        recent_2h_bars = [
            Candle(
                timestamp=now - timedelta(minutes=120 - i),
                open=160.0,
                high=160.5,
                low=159.5,
                close=160.2,
                volume=100.0,
            )
            for i in range(120)
        ]
        false_res = plat.sniper_tracker.evaluate_with_candles("SOL/USDT", recent_2h_bars)
        assert false_res == []
        out_before = plat.sniper_tracker.get_outcome("old_pending_sol_5h")
        assert out_before is not None and out_before.status == "PENDING"

        # 2b. Startup historical window catch-up fetches exact [created_5h_ago -> +14m] M1 bars & records HIT_TP2 permanently!
        async def _fake_window(symbol, start_dt, end_dt, timeframe="1m", preferred_exchange="binance"):
            assert symbol == "SOL/USDT"
            assert start_dt <= created_5h_ago + timedelta(seconds=5)
            bars = [
                Candle(timestamp=created_5h_ago, open=150.2, high=150.3, low=150.1, close=150.15, volume=100.0),
                # t+1m fills entry at 150.0 without touching SL 149.0
                Candle(timestamp=created_5h_ago + timedelta(minutes=1), open=150.15, high=150.4, low=149.95, close=150.35, volume=120.0),
                # t+4m hits TP1 (150.9) and TP2 (151.6) cleanly!
                Candle(timestamp=created_5h_ago + timedelta(minutes=4), open=150.35, high=151.9, low=150.3, close=151.7, volume=220.0),
            ]
            return bars, "binance"

        plat.fast_klines.fetch_klines_window = _fake_window  # type: ignore[method-assign]
        res = asyncio.run(plat.reconcile_pending_sniper_outcomes(max_signals=50, only_expired=False))
        assert res["checked"] == 1
        assert res["resolved"] == 1
        assert res["remaining_pending"] == 0

        # Verify immortal permanent report AND sniper_signals journal BOTH recorded HIT_TP2!
        rep = plat.repo.build_permanent_winrate_report(days=None)
        assert rep["overall"]["evaluated"] == 1
        assert rep["overall"]["pending"] == 0
        assert rep["overall"]["tp2_hits"] == 1
        assert rep["overall"]["win_rate_pct"] == 100.0

        saved_cards = plat.repo.list_sniper_signals(min_score=70.0, limit=20)
        assert len(saved_cards) == 1
        assert saved_cards[0]["outcome_status"] == "HIT_TP2"
        assert float(saved_cards[0]["realized_r"]) > 0.9
    finally:
        plat.repo.close()


def test_groq_retired_model_auto_upgrade_and_live_404_model_discovery() -> None:
    """Verify retired llama-3.x models auto-upgrade and HTTP 404 triggers live GET /openai/v1/models discovery."""
    from binhphap.ai.advisor import AIAdvisor, DEFAULT_GROQ_MODEL
    from binhphap.config.settings import EnvSettings

    # 1. Retired llama-3.3-70b-versatile in old .env auto-upgrades to DEFAULT_GROQ_MODEL (openai/gpt-oss-120b)
    env_old = EnvSettings(
        AI_ENABLED=True,
        AI_PROVIDER="groq",
        AI_MODEL="llama-3.3-70b-versatile",
        AI_API_KEY="",
        AI_API_KEYS="gsk_TestRetiredUpgrade1234",
    )
    advisor = AIAdvisor(env_old)
    assert advisor.active_model == DEFAULT_GROQ_MODEL

    class _MockResp:
        def __init__(self, status_code: int, body: dict, text: str = "") -> None:
            self.status_code = status_code
            self._body = body
            self.text = text
            self.headers = {}

        def json(self) -> dict:
            return self._body

    # 2. Simulate HTTP 404 on default model -> live GET /openai/v1/models skips whisper/tts/guard & recovers on Qwen!
    posted_models: List[str] = []
    get_urls: List[str] = []

    class _DiscoveryClient:
        async def get(self, url: str, headers: dict = None) -> _MockResp:
            get_urls.append(url)
            return _MockResp(
                200,
                {
                    "data": [
                        {"id": "whisper-large-v3", "active": True},
                        {"id": "playai-tts", "active": True},
                        {"id": "meta-llama/llama-guard-4-12b", "active": True},
                        {"id": "qwen/qwen3-32b", "active": True},
                        {"id": "inactive-chat-model", "active": False},
                    ]
                },
            )

        async def post(self, url: str, headers: dict = None, json: dict = None) -> _MockResp:
            model = str((json or {}).get("model", ""))
            posted_models.append(model)
            if model == "qwen/qwen3-32b":
                # Include <think> block to prove thinking tags are cleanly stripped before returning!
                return _MockResp(
                    200,
                    {"choices": [{"message": {"content": "<think>checking</think>\nOK"}}]},
                )
            return _MockResp(
                404,
                {"error": {"message": f"The model `{model}` does not exist or you do not have access to it."}},
                f'{{"error":{{"message":"The model `{model}` does not exist or you do not have access to it."}}}}',
            )

    client = _DiscoveryClient()
    reply1 = asyncio.run(advisor._call_groq_with_rotation(client, "Reply OK"))  # type: ignore[arg-type]
    assert reply1 == "OK"
    assert any(u.endswith("/models") for u in get_urls)
    assert posted_models == [DEFAULT_GROQ_MODEL, "qwen/qwen3-32b"]
    assert advisor.active_model == "qwen/qwen3-32b"

    # Second call uses cached working model directly (zero extra 404 roundtrips!)
    posted_models.clear()
    reply2 = asyncio.run(advisor._call_groq_with_rotation(client, "Reply OK"))  # type: ignore[arg-type]
    assert reply2 == "OK"
    assert posted_models == ["qwen/qwen3-32b"]

    # 3. If Groq /models returns zero usable chat models -> crystal-clear Vietnamese Model Access guidance
    advisor_locked = AIAdvisor(env_old)

    class _RestrictedClient:
        async def get(self, url: str, headers: dict = None) -> _MockResp:
            return _MockResp(200, {"data": [{"id": "whisper-large-v3", "active": True}]})

        async def post(self, url: str, headers: dict = None, json: dict = None) -> _MockResp:
            return _MockResp(404, {}, '{"error":{"message":"model_not_found"}}')

    reply3 = asyncio.run(advisor_locked._call_groq_with_rotation(_RestrictedClient(), "Reply OK"))  # type: ignore[arg-type]
    assert reply3 is None
    pool = advisor_locked.get_key_pool_status()
    assert "console.groq.com/settings/limits" in str(pool[0]["last_error"])


def test_sniper_all_70_plus_signals_sent_to_telegram_without_caps_and_no_duplicates(tmp_path) -> None:
    """Verify EVERY non-rejected >=70pt signal is sent to Telegram (ignoring old 6/hr & 2/wave caps) with 0 duplicates."""
    from binhphap.api.server import TradingPlatform
    from binhphap.config.settings import AppConfig, EnvSettings
    from binhphap.sniper.detector import APlusWaveResult

    db_path = tmp_path / "sniper_all_70_tg.db"
    env = EnvSettings(
        APP_ENV="dev",
        EXECUTION_MODE="signal",
        DATABASE_PATH=str(db_path),
        DASHBOARD_API_TOKEN="secret-test-token-tg-all70",
        ALLOW_SYNTHETIC_FALLBACK=False,
        LIVE_TRADING_ENABLED=False,
        SNIPER_ALERTS_ENABLED=True,
        SNIPER_MAX_ALERTS_PER_HOUR=6,  # simulate old .env cap=6 -> MUST NOT block valid >=70pt alerts!
        SNIPER_SYMBOL_COOLDOWN_SECONDS=540,
        SNIPER_TELEGRAM_MIN_SCORE=70.0,
        TELEGRAM_ENABLED=True,
        TELEGRAM_BOT_TOKEN="123456:TESTTOKEN",
        TELEGRAM_CHAT_ID="999999",
        AI_ENABLED=False,
    )
    plat = TradingPlatform(AppConfig.load(env=env), enable_background_tasks=False)
    try:
        now = datetime.now(timezone.utc)
        # 8 valid >=70pt signals (2 approved S/A+ + 6 Grade-A 70-78pt) + 1 AI-rejected 78pt + 1 weak 65pt
        syms = [
            ("BTC/USDT", 92.0, "S", None),
            ("ETH/USDT", 84.0, "A+", None),
            ("SOL/USDT", 78.0, "A", None),
            ("BNB/USDT", 76.0, "A", None),
            ("XRP/USDT", 74.0, "A", None),
            ("DOGE/USDT", 73.0, "A", None),
            ("SUI/USDT", 71.5, "A", None),
            ("AVAX/USDT", 70.0, "A", None),
            ("LINK/USDT", 78.0, "REJECTED", "REJECT"),  # AI vetoed -> MUST NOT save/send
            ("ARB/USDT", 65.0, "B", None),  # <70pt -> MUST NOT save/send
        ]
        all_sigs: List[SniperSignal] = []
        for idx, (sym, sc, gr, aiv) in enumerate(syms):
            all_sigs.append(
                SniperSignal(
                    signal_id=f"sig_all70_{idx}",
                    symbol=sym,
                    timeframe="3m",
                    setup_name="SFP_LIQUIDITY_SWEEP",
                    side="LONG",
                    grade=gr,
                    confluence_score=sc,
                    entry_low=100.0,
                    entry_high=100.2,
                    max_chase_price=100.3,
                    stop_loss=99.4,
                    tp1=100.9,
                    tp2=101.6,
                    suggested_leverage=10.0,
                    sl_distance_pct=0.7,
                    rr_tp1=1.2,
                    rr_tp2=2.2,
                    confidence_score=0.8,
                    ai_verdict=aiv,
                    created_at=now,
                )
            )

        # Save all 8 valid cards directly via repo and test exact delivery parity + dedup + retry catch-up
        from binhphap.sniper import format_sniper_telegram_message

        sent_texts: List[str] = []
        fail_once_for_avax = {"armed": True}

        async def _fake_send(text: str, category: str = "system", chat_id_override: Optional[str] = None) -> bool:
            if "AVAX/USDT" in text and fail_once_for_avax["armed"]:
                fail_once_for_avax["armed"] = False
                return False  # simulate transient network blip on AVAX!
            sent_texts.append(text)
            return True

        plat.telegram.send_message = _fake_send  # type: ignore[method-assign]

        # Stub market/candle fetch & wave evaluator inside run_manual_sniper_scan_once (zero network calls!)
        import binhphap.sniper as snp_pkg

        orig_eval = snp_pkg.evaluate_a_plus_sniper_wave

        async def _fake_eval(*args, **kwargs):
            return APlusWaveResult(
                approved_signals=all_sigs[:2],
                rejected_signals=all_sigs[2:],
                total_scanned_candidates=len(all_sigs),
                abstention_summary_vi="test wave",
            )

        async def _no_fetch_ohlcv(*args, **kwargs):
            return ([], False)

        # Monkeypatch symbols & BTC fetch so scan runs instantaneously offline while wave yields our 10 signals
        plat.config.env.sniper_symbols = ""
        plat.hot_money.get_active_universe = lambda base: []  # type: ignore[method-assign]
        plat.hub.fetch_ohlcv = _no_fetch_ohlcv  # type: ignore[method-assign]
        # This test isolates delivery/dedup; market validation has its own integration tests.
        async def _valid_entry(signal):
            return {"allowed": True, "status": "READY", "reason": "test quote"}
        plat._validate_sniper_entry = _valid_entry
        snp_pkg.evaluate_a_plus_sniper_wave = _fake_eval  # type: ignore[assignment]
        try:
            # Wave 1: 7 delivered immediately (all 8 tried, AVAX simulated 1 transient blip -> stays telegram_sent=False)
            res1 = asyncio.run(plat._run_manual_sniper_scan_impl(prefer_live=True, dispatch_telegram=True))
            assert len(res1) == 8  # LINK (REJECTED) & ARB (65pt) excluded!
            assert len(sent_texts) == 7  # exceeds old cap of 6/hr AND old cap of 2/wave!
            assert any("SUI/USDT" in t for t in sent_texts)
            assert not any("LINK/USDT" in t for t in sent_texts)
            assert not any("ARB/USDT" in t for t in sent_texts)

            # Verify SQLite persistence: 7 marked telegram_sent=True, AVAX still False (ready for catch-up!)
            cards_after_1 = {c["symbol"]: c for c in plat.repo.list_sniper_signals(min_score=70.0, limit=20)}
            assert len(cards_after_1) == 8
            assert cards_after_1["SUI/USDT"]["telegram_sent"] is True
            assert cards_after_1["AVAX/USDT"]["telegram_sent"] is False

            # Wave 2 (same signals 1 minute later): ZERO duplicates for the 7 sent cards, AND AVAX catches up cleanly!
            sent_texts.clear()
            asyncio.run(plat._run_manual_sniper_scan_impl(prefer_live=True, dispatch_telegram=True))
            assert len(sent_texts) == 1
            assert "AVAX/USDT" in sent_texts[0]

            # Wave 3: ALL 8/8 already delivered -> ZERO messages sent!
            sent_texts.clear()
            asyncio.run(plat._run_manual_sniper_scan_impl(prefer_live=True, dispatch_telegram=True))
            assert len(sent_texts) == 0

            cards_after_3 = {c["symbol"]: c for c in plat.repo.list_sniper_signals(min_score=70.0, limit=20)}
            assert all(c["telegram_sent"] is True for c in cards_after_3.values())
        finally:
            snp_pkg.evaluate_a_plus_sniper_wave = orig_eval  # type: ignore[assignment]
    finally:
        plat.repo.close()


def test_sniper_fixed_roe100_sl300_full_exit_uses_cross_50x() -> None:
    """Verify TP +100% ROE / SL -300% ROE, full TP1 exit and cross equity cushion."""
    from binhphap.sniper.detector import _build_signal, grade_sniper_signal

    ts = datetime(2026, 12, 20, 3, 0, tzinfo=timezone.utc)
    # Original setup SL/TP are overridden only for the active fixed-percent scalp profile.
    sig_alt = _build_signal(
        symbol="SOL/USDT",
        timeframe="5m",
        setup_name="SFP_LIQUIDITY_SWEEP",
        side="LONG",
        entry_low=100.0,
        entry_high=100.0,
        max_chase_price=100.2,
        stop_loss=99.4,
        tp1=100.6,
        tp2=101.0,
        ttl_seconds=90,
        time_exit_minutes=20,
        confidence_score=0.82,
        ts=ts,
        btc_context=BTCMacroContext(shock_state="calm", btc_1h_trend_bias="bullish"),
        obi=0.25,
        mexc_ref_price=100.0,
        account_equity_usd=1000.0,
        reasons=["test fixed TP +100% ROE / SL -300% ROE at 50x"],
    )
    assert sig_alt is not None
    assert abs(sig_alt.sl_distance_pct - 6.00) < 0.01
    assert abs(sig_alt.tp1_distance_pct - 2.00) < 0.01
    assert abs(sig_alt.rr_tp1 - 1 / 3) <= 0.01
    assert sig_alt.tp1_close_pct == 100
    assert sig_alt.tp2_reference_only is True
    assert sig_alt.tp2 == 102.0
    assert sig_alt.margin_mode == "CROSS"
    assert sig_alt.suggested_leverage == 50.0
    assert sig_alt.expected_tp1_roe_pct == 100.0
    assert sig_alt.expected_sl_roe_pct == 300.0
    assert sig_alt.account_equity_usd - sig_alt.suggested_notional_usd * sig_alt.sl_distance_pct / 100.0 > sig_alt.suggested_notional_usd * 0.005

    graded = grade_sniper_signal(
        sig_alt,
        btc_context=BTCMacroContext(shock_state="calm", btc_1h_trend_bias="bullish"),
    )
    assert graded.grade != "REJECTED"


def test_reset_sniper_report_api_wipes_ledger_signals_and_tracker(tmp_path) -> None:
    """Verify POST /api/sniper/report/reset cleanly wipes ledger, signal journal, and in-memory tracker with zero resurrection."""
    from fastapi.testclient import TestClient

    from binhphap.api.server import create_app
    from binhphap.config.settings import AppConfig, EnvSettings

    db_path = tmp_path / "reset_report.db"
    token = "secret-reset-test-token"
    env = EnvSettings(
        APP_ENV="dev",
        EXECUTION_MODE="signal",
        DATABASE_PATH=str(db_path),
        DASHBOARD_API_TOKEN=token,
        ALLOW_SYNTHETIC_FALLBACK=False,
        LIVE_TRADING_ENABLED=False,
        SNIPER_ALERTS_ENABLED=False,
        TELEGRAM_ENABLED=False,
        AI_ENABLED=False,
    )
    app = create_app(AppConfig.load(env=env), enable_background_tasks=False)
    plat = app.state.platform
    try:
        now_iso = datetime.now(timezone.utc).isoformat()
        plat.repo.save_sniper_signal(
            {
                "signal_id": "reset_sig_1",
                "symbol": "SOL/USDT",
                "setup_name": "SFP_LIQUIDITY_SWEEP",
                "side": "LONG",
                "timeframe": "5m",
                "confluence_score": 85.0,
                "grade": "A+",
                "entry_low": 150.0,
                "entry_high": 150.2,
                "stop_loss": 148.0,
                "tp1": 151.0,
                "tp2": 152.0,
                "created_at": now_iso,
            }
        )
        plat.sniper_tracker.restore_from_journal(plat.repo.list_permanent_outcomes(days=None))
        assert len(plat.repo.list_permanent_outcomes(days=None)) == 1
        assert len(plat.sniper_tracker.get_pending_outcomes()) == 1

        client = TestClient(app)
        # Unauthorized call MUST be rejected
        assert client.post("/api/sniper/report/reset").status_code in (401, 403)

        resp = client.post(
            "/api/sniper/report/reset?clear_signals=true",
            headers={"X-API-Token": token},
        )
        assert resp.status_code == 200
        body = resp.json()
        assert body["ok"] is True
        assert body["deleted_ledger"] == 1
        assert body["deleted_signals"] == 1
        assert body["cleared_tracker"] == 1
        assert body["report"]["overall"]["total_tracked"] == 0
        assert plat.repo.list_sniper_signals(min_score=70.0, limit=50) == []
        assert plat.sniper_tracker.get_pending_outcomes() == []
    finally:
        plat.repo.close()
