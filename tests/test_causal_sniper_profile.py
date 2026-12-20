"""Regression coverage for executable TP1, expiry and closed-candle decisions."""

from datetime import datetime, timedelta, timezone

import pytest

from binhphap.config.settings import AppConfig, EnvSettings
from binhphap.core.domain import Candle
from binhphap.core.enums import StrategyKind
from binhphap.exchanges.historical_store import closed_candles
from binhphap.execution.backtest_engine import BacktestEngine
from binhphap.sniper.detector import _build_signal, _candles_to_df, _resample_ohlcv, _classify_m15_regime
from binhphap.sniper.formatter import format_sniper_telegram_message
from binhphap.sniper.models import SNIPER_STRATEGY_VERSION
from binhphap.sniper.tracker import SniperHitRateTracker
from binhphap.storage.sqlite_repo import SQLiteRepository
from binhphap.strategies.base import BaseDirectionalStrategy


START = datetime(2026, 1, 1, tzinfo=timezone.utc)


def signal(side="LONG"):
    result = _build_signal(
        symbol="SOL/USDT", timeframe="1m", setup_name="SFP_LIQUIDITY_SWEEP",
        side=side, entry_low=100, entry_high=100, max_chase_price=100,
        stop_loss=98 if side == "LONG" else 102,
        tp1=101 if side == "LONG" else 99, tp2=103 if side == "LONG" else 97,
        ttl_seconds=90, time_exit_minutes=14, confidence_score=0.82,
        ts=START, btc_context=None, obi=0, mexc_ref_price=100,
        account_equity_usd=10000, reasons=[],
    )
    assert result is not None
    return result.model_copy(update={"grade": "A+", "confluence_score": 85, "exchange": "mexc"})


def candle(ts, low=99.9, high=100.1, close=100, opened=100):
    return Candle(timestamp=ts, open=opened, high=high, low=low, close=close, volume=100)


@pytest.mark.parametrize("side,sl,tp", [("LONG", 94.0, 102.0), ("SHORT", 106.0, 98.0)])
def test_roe_targets_full_exit_and_reference_only_message(side, sl, tp):
    sig = signal(side)
    assert sig.stop_loss == pytest.approx(sl)
    assert sig.tp1 == pytest.approx(tp)
    assert sig.sl_distance_pct == 6.0 and sig.tp1_distance_pct == 2.0
    assert sig.tp1_close_pct == 100 and sig.tp2_reference_only
    assert sig.suggested_leverage == 50.0 and sig.margin_mode == "CROSS"
    assert sig.expected_tp1_roe_pct == 100.0 and sig.expected_sl_roe_pct == 300.0
    msg = format_sniper_telegram_message(sig)
    assert "chốt 100%, đóng hết" in msg and "chỉ tham khảo" in msg
    assert "Kéo SL hòa vốn" not in msg and "chốt 0%" not in msg


@pytest.mark.parametrize("side", ["LONG", "SHORT"])
@pytest.mark.parametrize("beyond_tp2", [False, True])
def test_tp1_closes_all_even_if_tp2_or_later_stop_is_touched(side, beyond_tp2):
    sig = signal(side)
    tracker = SniperHitRateTracker()
    tracker.record_signal(sig)
    ts = sig.created_at
    if side == "LONG":
        first = candle(ts, low=99.9, high=104 if beyond_tp2 else 102.2, close=102.1)
    else:
        first = candle(ts, low=96 if beyond_tp2 else 97.8, high=100.1, close=97.9)
    result = tracker.evaluate_with_candles(sig.symbol, [first])
    assert len(result) == 1 and result[0].status == "HIT_TP1"
    assert result[0].realized_r == pytest.approx((2 - 0.02) / 6)
    assert result[0].cost_source == "FEE_ASSUMED_FALLBACK"
    assert tracker.evaluate_with_candles(sig.symbol, [first, candle(ts + timedelta(minutes=1), low=90, high=110)]) == []
    assert tracker.get_outcome(sig.signal_id).status == "HIT_TP1"


def test_same_bar_stop_wins_over_tp_and_expired_entry_cannot_be_a_win():
    sig = signal()
    tracker = SniperHitRateTracker()
    tracker.record_signal(sig)
    both = candle(sig.created_at, low=93, high=104)
    assert tracker.evaluate_with_candles(sig.symbol, [both])[0].status == "HIT_SL"

    tracker = SniperHitRateTracker()
    tracker.record_signal(sig)
    bars = [candle(sig.created_at + timedelta(minutes=i), low=100.7, high=101, close=100.8, opened=100.8) for i in range(10)]
    bars.append(candle(sig.created_at + timedelta(minutes=10), low=100, high=104))
    expired = tracker.evaluate_with_candles(sig.symbol, bars)[0]
    assert expired.status == "UNFILLED" and expired.realized_r == 0
    assert expired.resolved_at == sig.created_at + timedelta(seconds=90)


def test_partial_expiry_candle_and_missing_history_are_not_assumed_fills():
    sig = signal()
    first = candle(sig.created_at, low=100.7, high=101, opened=100.8, close=100.8)
    straddles = candle(sig.created_at + timedelta(minutes=1), low=100, high=104, opened=100.8)
    tracker = SniperHitRateTracker()
    tracker.record_signal(sig)
    assert tracker.evaluate_with_candles(sig.symbol, [first, straddles])[0].status == "UNFILLED"
    tracker = SniperHitRateTracker()
    tracker.record_signal(sig)
    assert tracker.evaluate_with_candles(sig.symbol, [straddles]) == []


def test_unclosed_candle_and_wrong_exchange_cannot_resolve_signal():
    sig = signal()
    bar = candle(sig.created_at, low=99.9, high=104)
    tracker = SniperHitRateTracker()
    tracker.record_signal(sig)
    assert tracker.evaluate_with_candles(sig.symbol, [bar], as_of=sig.created_at + timedelta(seconds=30)) == []
    assert tracker.evaluate_with_candles(sig.symbol, [bar], exchange="bybit") == []
    assert tracker.evaluate_with_candles(sig.symbol, [bar], exchange="mexc")[0].status == "HIT_TP1"


def test_version_and_ttl_survive_restart_without_merging_old_strategy(tmp_path):
    repo = SQLiteRepository(tmp_path / "profile.db")
    repo.initialize()
    # Use the detector's structural TP1 (101) for the active profile, keep legacy at 102.
    fixed = signal()
    sig = fixed.model_copy(update={"tp1":101, "stop_loss":98, "tp2":103, "tp1_close_pct":50})
    old = fixed.model_copy(update={"signal_id": "old", "strategy_version": "legacy", "tp1_close_pct": 70})
    repo.save_sniper_signal(old.model_dump(mode="json"))
    repo.save_sniper_signal(sig.model_dump(mode="json"))
    assert repo.deduplicate_sniper_records() == {"sniper_signals_deduped": 0, "ledger_deduped": 0}
    repo.close()
    repo = SQLiteRepository(tmp_path / "profile.db")
    repo.initialize()
    try:
        rows = repo.list_permanent_outcomes()
        assert len(rows) == 2
        tracker = SniperHitRateTracker()
        tracker.restore_from_journal(rows)
        restored = tracker.get_outcome(sig.signal_id)
        assert (restored.ttl_seconds, restored.tp1_close_pct, restored.exchange) == (90, 50, "mexc")
        assert restored.strategy_version == SNIPER_STRATEGY_VERSION
        result = tracker.evaluate_with_candles(sig.symbol, [candle(sig.created_at, high=101.1), candle(sig.created_at + timedelta(minutes=1), low=99.8, high=100.4)])
        new_result = next(r for r in result if r.signal_id == sig.signal_id)
        repo.save_permanent_outcome(new_result.model_dump(mode="json"))
        report = repo.build_permanent_winrate_report()
        by_version = {r["strategy_version"]: r for r in report["by_version"]}
        assert by_version[SNIPER_STRATEGY_VERSION]["evaluated"] == 1
        assert by_version["legacy"]["evaluated"] == 0
    finally:
        repo.close()


def test_new_profile_health_does_not_learn_from_legacy_losses():
    tracker = SniperHitRateTracker(min_samples_for_suspension=3)
    for i in range(3):
        old = signal().model_copy(update={"signal_id": str(i), "strategy_version": "legacy"})
        tracker.record_signal(old)
        result = tracker.evaluate_with_candles(old.symbol, [candle(old.created_at, low=93, high=101)])
        assert result[0].status == "HIT_SL"
    assert not tracker.is_setup_healthy(old.setup_name, "legacy")[0]
    assert tracker.is_setup_healthy(old.setup_name, SNIPER_STRATEGY_VERSION)[0]


def test_closed_candles_and_complete_m15_history():
    bars = [candle(START + timedelta(minutes=i), opened=100+i, high=102+i, low=99+i, close=101+i) for i in range(601)]
    closed = closed_candles(bars, "1m", START + timedelta(minutes=600))
    assert len(closed) == 600
    df, _ = _resample_ohlcv(_candles_to_df(closed), 15, closed_only=True)
    assert len(df) == 40 and _classify_m15_regime(df) == "TRENDING_BULL"
    missing = closed[1:35] + closed[36:]
    df, _ = _resample_ohlcv(_candles_to_df(missing), 15, closed_only=True)
    assert len(df) == 38


def test_backtest_never_exposes_h1_close_before_ltf_decision():
    class Probe(BaseDirectionalStrategy):
        strategy_kind = StrategyKind.DIRECTIONAL_TREND
        timeframe = "15m"

        def __init__(self):
            self.decisions = []

        def evaluate_latest(self, df_ltf, df_htf, **kwargs):
            decision = df_ltf.timestamp.iloc[-1] + timedelta(minutes=15)
            available = df_htf.timestamp.iloc[-1] + timedelta(hours=1)
            self.decisions.append((decision, available))
            return None

    cfg = AppConfig.load(env=EnvSettings(_env_file=None))
    probe = Probe()
    ltf = [candle(START + timedelta(minutes=i * 15)) for i in range(400)]
    htf = [candle(START + timedelta(hours=i)) for i in range(100)]
    BacktestEngine(cfg).run_single(probe, ltf, htf, "bybit", "BTC/USDT")
    assert len(probe.decisions) > 100
    assert all(available <= decision for decision, available in probe.decisions)
    assert any(available == decision for decision, available in probe.decisions)
