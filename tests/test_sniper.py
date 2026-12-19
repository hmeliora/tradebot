"""Isolated unit tests for Manual M1/M3/M5 Scalp Sniper (Zero-Interference with Auto-Bot).

Python 3.9+ compatible; never touches data/binhphap.db.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import List

from binhphap.core.domain import BTCMacroContext, Candle
from binhphap.sniper import (
    SniperSignal,
    detect_sniper_setups,
    format_sniper_telegram_message,
    select_top_sniper_wave,
)


def _build_sfp_m1_candles() -> List[Candle]:
    """Build 90 M1 bars (30 M3 bars) ending with a clean bullish SFP sweep below 100.0."""
    start = datetime(2026, 3, 1, 8, 0, tzinfo=timezone.utc)
    candles: List[Candle] = []
    for i in range(87):
        ts = start + timedelta(minutes=i)
        offset = 0.35 if (i % 6) >= 3 else 0.05
        o = 100.10 + offset
        c = 100.18 + offset
        h = max(o, c) + 0.12
        l = max(100.0, min(o, c) - 0.10)
        candles.append(Candle(timestamp=ts, open=o, high=h, low=l, close=c, volume=100.0))

    # Final M3 bar (minutes 87, 88, 89): sweeps down to 99.75 (-0.25%), reclaims strongly to 100.35
    candles.append(
        Candle(
            timestamp=start + timedelta(minutes=87),
            open=100.15,
            high=100.20,
            low=99.75,
            close=100.05,
            volume=220.0,
        )
    )
    candles.append(
        Candle(
            timestamp=start + timedelta(minutes=88),
            open=100.05,
            high=100.30,
            low=99.95,
            close=100.25,
            volume=180.0,
        )
    )
    candles.append(
        Candle(
            timestamp=start + timedelta(minutes=89),
            open=100.25,
            high=100.40,
            low=100.10,
            close=100.35,
            volume=180.0,
        )
    )
    return candles


def _build_micro_flush_m1_candles() -> List[Candle]:
    """Build 35 M1 bars ending with a sharp flush down + >=50% immediate reclaim bar."""
    start = datetime(2026, 3, 1, 14, 0, tzinfo=timezone.utc)
    candles: List[Candle] = []
    for i in range(33):
        ts = start + timedelta(minutes=i)
        candles.append(
            Candle(timestamp=ts, open=99.98, high=100.06, low=99.94, close=100.02, volume=100.0)
        )
    # Bar -2: panic flush down with 3.5x volume
    candles.append(
        Candle(
            timestamp=start + timedelta(minutes=33),
            open=100.02,
            high=100.03,
            low=99.50,
            close=99.55,
            volume=350.0,
        )
    )
    # Bar -1: immediate strong reclaim >= 50% of flush body
    candles.append(
        Candle(
            timestamp=start + timedelta(minutes=34),
            open=99.56,
            high=99.92,
            low=99.54,
            close=99.88,
            volume=240.0,
        )
    )
    return candles


def test_sniper_sfp_sweep_detection_safe_leverage_and_formatter() -> None:
    candles = _build_sfp_m1_candles()
    btc = BTCMacroContext(
        btc_price=95000.0,
        btc_15m_zscore=0.4,
        btc_1h_trend_bias="bullish",
        shock_state="calm",
    )
    signals = detect_sniper_setups(
        symbol="SOL/USDT",
        candles_m1=candles,
        btc_context=btc,
        obi=0.22,
        mexc_ref_price=100.36,
        account_equity_usd=5000.0,
    )
    sfp = [s for s in signals if s.setup_name == "SFP_LIQUIDITY_SWEEP"]
    assert len(sfp) >= 1
    sig = sfp[0]
    assert sig.side == "LONG"
    assert sig.timeframe in ("3m", "5m")
    assert sig.stop_loss < sig.entry_low <= sig.entry_high <= sig.max_chase_price
    assert sig.tp1 > sig.entry_high and sig.tp2 > sig.tp1
    # Liquidation safety invariant: conservative isolated liq (~85%/lev) >= 5x SL distance
    assert (0.85 / sig.suggested_leverage) >= 5.0 * (sig.sl_distance_pct / 100.0)

    msg = format_sniper_telegram_message(sig)
    assert "[MANUAL SCALP SNIPER · KHÔNG AUTO-BOT]" in msg
    assert "SOL/USDT" in msg
    assert "Không đuổi quá" in msg
    assert "Hard SL" in msg
    assert "TP1" in msg and "TP2" in msg
    assert "Time-Exit" in msg
    assert "100.36" in msg


def test_sniper_micro_flush_reclaim_long() -> None:
    candles = _build_micro_flush_m1_candles()
    signals = detect_sniper_setups(
        symbol="BTC/USDT",
        candles_m1=candles,
        btc_context=BTCMacroContext(shock_state="calm"),
        obi=0.30,
        account_equity_usd=10000.0,
    )
    flushes = [s for s in signals if s.setup_name == "MICRO_FLUSH_RECLAIM"]
    assert len(flushes) == 1
    sig = flushes[0]
    assert sig.side == "LONG"
    assert sig.timeframe == "1m"
    assert sig.ttl_seconds == 90
    assert 3.0 <= sig.suggested_leverage <= 20.0
    assert (0.85 / sig.suggested_leverage) >= 5.0 * (sig.sl_distance_pct / 100.0)


def test_sniper_wave_dedup_and_btc_dump_guard() -> None:
    # Dump shock + weak OBI suppresses LONG SFP sweep
    candles = _build_sfp_m1_candles()
    dump_btc = BTCMacroContext(btc_15m_zscore=-3.1, shock_state="dump_shock")
    suppressed = detect_sniper_setups(
        symbol="SOL/USDT",
        candles_m1=candles,
        btc_context=dump_btc,
        obi=0.05,
    )
    assert not any(s.setup_name == "SFP_LIQUIDITY_SWEEP" and s.side == "LONG" for s in suppressed)

    # select_top_sniper_wave deduplicates per symbol and enforces max_signals=2
    s1 = SniperSignal(
        symbol="BTC/USDT",
        timeframe="3m",
        setup_name="SFP_LIQUIDITY_SWEEP",
        side="LONG",
        entry_low=100.0,
        entry_high=100.1,
        max_chase_price=100.2,
        stop_loss=99.6,
        tp1=100.6,
        tp2=101.2,
        confidence_score=0.82,
        rr_tp2=2.5,
    )
    s2 = s1.model_copy(update={"signal_id": "snp_dup", "timeframe": "5m", "confidence_score": 0.75})
    s3 = s1.model_copy(update={"signal_id": "snp_eth", "symbol": "ETH/USDT", "confidence_score": 0.88})
    s4 = s1.model_copy(update={"signal_id": "snp_sol", "symbol": "SOL/USDT", "confidence_score": 0.71})

    wave = select_top_sniper_wave([s1, s2, s3, s4], max_signals=2)
    assert len(wave) == 2
    assert [w.symbol for w in wave] == ["ETH/USDT", "BTC/USDT"]
    assert wave[1].timeframe == "3m"
