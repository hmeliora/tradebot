"""Tests for 1-Year Historical Candle Store, O(N) Causal BacktestEngine, and Zero-Mock Replay API."""

from __future__ import annotations

import asyncio
import math
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import List, Optional

from fastapi.testclient import TestClient

from binhphap.api.server import create_app
from binhphap.config.settings import AppConfig, EnvSettings
from binhphap.core.domain import Candle
from binhphap.core.enums import MarketType
from binhphap.exchanges.historical_store import HistoricalCandleStore, resample_candles
from binhphap.execution.backtest_engine import BacktestEngine, _FastCausalEvaluator
from binhphap.strategies.base import candles_to_dataframe
from binhphap.strategies.directional_trend import DirectionalTrendStrategy
from binhphap.strategies.maker_scalp import MakerScalpStrategy
from binhphap.strategies.mean_reversion import MeanReversionStrategy


def _make_wave_candles(
    start_dt: datetime,
    count: int,
    step_minutes: int,
    base_price: float = 100.0,
) -> List[Candle]:
    """Deterministic test fixture series with trend breakouts & range phases (unit tests only)."""
    out: List[Candle] = []
    px = base_price
    for i in range(count):
        ts = start_dt + timedelta(minutes=i * step_minutes)
        regime_phase = (i // 300) % 3
        if regime_phase == 0:
            # Strong uptrend with periodic breakout impulses
            drift = 0.0045 if (i % 18 == 0) else 0.0012
            wick = 1.0005
        elif regime_phase == 1:
            # Strong downtrend with periodic breakdown impulses
            drift = -0.0045 if (i % 18 == 0) else -0.0012
            wick = 1.0005
        else:
            # Quiet ranging oscillation
            drift = 0.0014 * math.sin(i / 6.0)
            wick = 1.001
        nxt = max(1.0, px * (1.0 + drift))
        hi = max(px, nxt) * wick
        lo = min(px, nxt) / wick
        vol = 2800.0 if (i % 18 == 0) else 950.0
        out.append(
            Candle(
                timestamp=ts,
                open=round(px, 6),
                high=round(hi, 6),
                low=round(lo, 6),
                close=round(nxt, 6),
                volume=vol,
            )
        )
        px = nxt
    return out


class _FakePaginatedAdapter:
    """In-memory paginated OHLCV source verifying HistoricalCandleStore backfill & top-up."""

    def __init__(self, all_candles: List[Candle], max_per_call: int = 250) -> None:
        self._candles = sorted(all_candles, key=lambda c: c.timestamp)
        self._max_per_call = max_per_call
        self.calls: int = 0

    async def fetch_ohlcv(
        self,
        symbol: str,
        timeframe: str = "15m",
        limit: int = 1000,
        market_type: MarketType = MarketType.FUTURES,
        since_ms: Optional[int] = None,
    ) -> List[Candle]:
        _ = (symbol, timeframe, market_type)
        self.calls += 1
        cap = min(limit, self._max_per_call)
        if since_ms is None:
            return self._candles[-cap:]
        filtered = [
            c for c in self._candles if int(round(c.timestamp.timestamp() * 1000.0)) >= since_ms
        ]
        return filtered[:cap]


def test_historical_store_pagination_cache_and_resample(tmp_path: Path) -> None:
    store = HistoricalCandleStore(tmp_path / "history")
    now = datetime(2026, 6, 1, 0, 0, tzinfo=timezone.utc)
    # 10 days of 5m candles = 2,880 bars
    full_5m = _make_wave_candles(now - timedelta(days=10), count=2880, step_minutes=5, base_price=50.0)
    adapter = _FakePaginatedAdapter(full_5m, max_per_call=300)

    # First fetch: last 4 days (should paginate & write CSV cache)
    bars_4d = asyncio.run(
        store.fetch_history_days(
            adapter=adapter,
            exchange="bybit",
            symbol="SOL/USDT",
            timeframe="5m",
            days=4,
            pace_delay_seconds=0.0,
            now_dt=now,
        )
    )
    assert len(bars_4d) >= 1100
    first_calls = adapter.calls
    assert first_calls >= 4

    # Second fetch same 4d window: should hit local CSV cache with ZERO new exchange pages
    bars_cached = asyncio.run(
        store.fetch_history_days(
            adapter=adapter,
            exchange="bybit",
            symbol="SOL/USDT",
            timeframe="5m",
            days=4,
            pace_delay_seconds=0.0,
            now_dt=now,
        )
    )
    assert len(bars_cached) == len(bars_4d)
    assert adapter.calls == first_calls

    # Third fetch expanded to 9 days: should backfill only the older gap
    bars_9d = asyncio.run(
        store.fetch_history_days(
            adapter=adapter,
            exchange="bybit",
            symbol="SOL/USDT",
            timeframe="5m",
            days=9,
            pace_delay_seconds=0.0,
            now_dt=now,
        )
    )
    assert len(bars_9d) >= 2500
    assert bars_9d[0].timestamp < bars_4d[0].timestamp

    # Verify exact 5m -> 15m and 5m -> 1h local OHLCV resampling
    bars_15m = resample_candles(bars_9d, "15m")
    bars_1h = resample_candles(bars_9d, "1h")
    assert len(bars_15m) >= 830
    assert len(bars_1h) >= 200
    assert bars_15m[0].open == bars_9d[0].open
    assert bars_15m[0].high == max(c.high for c in bars_9d[:3])
    assert bars_15m[0].low == min(c.low for c in bars_9d[:3])
    assert abs(bars_15m[0].volume - sum(c.volume for c in bars_9d[:3])) < 1e-6


def test_fast_causal_backtest_parity_and_1year_speed() -> None:
    root = Path(__file__).resolve().parents[1]
    config = AppConfig.load(root_dir=root, env=EnvSettings(ALLOW_SYNTHETIC_FALLBACK=False))
    engine = BacktestEngine(config)

    # 1. Exact bar-for-bar causal parity check vs evaluate_latest on full prefix slices
    start = datetime(2025, 1, 1, 0, 0, tzinfo=timezone.utc)
    c15m_small = _make_wave_candles(start, count=420, step_minutes=15, base_price=100.0)
    c1h_small = resample_candles(c15m_small, "1h")
    df_ltf = candles_to_dataframe(c15m_small)
    df_htf = candles_to_dataframe(c1h_small)
    regime_cfg = config.strategies.regime_detector

    strategies = [
        DirectionalTrendStrategy(config.strategies.directional_trend, regime_cfg),
        MakerScalpStrategy(config.strategies.maker_scalp, regime_cfg),
        MeanReversionStrategy(config.strategies.mean_reversion, regime_cfg),
    ]
    for strat in strategies:
        fast = _FastCausalEvaluator(strat, df_ltf, df_htf, "bybit", "BTC/USDT", 0.0002, 0.0005)
        assert fast.is_supported
        for idx in (120, 200, 300, 410):
            bar_close = df_ltf["timestamp"].iloc[idx] + timedelta(minutes=15)
            htf_idx = int(((df_htf["timestamp"] + timedelta(hours=1)) <= bar_close).sum())
            sig_fast = fast.evaluate_at(idx, htf_idx)
            sig_ref = strat.evaluate_latest(
                df_ltf=df_ltf.iloc[: idx + 1],
                df_htf=df_htf.iloc[:htf_idx],
                exchange="bybit",
                symbol="BTC/USDT",
                maker_fee_rate=0.0002,
                taker_fee_rate=0.0005,
            )
            if sig_ref is None:
                assert sig_fast is None
            else:
                assert sig_fast is not None
                assert sig_fast.side == sig_ref.side
                assert sig_fast.entry_price == sig_ref.entry_price
                assert abs(sig_fast.stop_loss - sig_ref.stop_loss) < 1e-6
                assert abs(sig_fast.take_profit - sig_ref.take_profit) < 1e-6

    # 2. Full 1-Year speed test (35,040 M15 bars + 8,760 H1 bars) must complete cleanly under 3.0s
    c15m_1y = _make_wave_candles(start, count=35040, step_minutes=15, base_price=60000.0)
    c1h_1y = resample_candles(c15m_1y, "1h")
    trend_strat = DirectionalTrendStrategy(config.strategies.directional_trend, regime_cfg)

    t0 = time.perf_counter()
    res = engine.run_single(
        strategy=trend_strat,
        candles_ltf=c15m_1y,
        candles_htf=c1h_1y,
        exchange="bybit",
        symbol="BTC/USDT",
        initial_capital_usd=10000.0,
        is_synthetic=False,
    )
    elapsed = time.perf_counter() - t0
    assert elapsed < 3.0, f"1-year O(N) backtest too slow: {elapsed:.2f}s"
    assert res.metrics.total_trades > 0
    assert len(res.equity_curve) <= 360
    assert len(res.trades) <= 500
    first_tr = res.trades[0]
    assert first_tr.stop_loss > 0.0
    assert first_tr.take_profit > 0.0
    assert first_tr.entry_reason != ""


def test_replay_auto_run_one_night_returns_entry_tp_sl(tmp_path: Path) -> None:
    root = Path(__file__).resolve().parents[1]
    env = EnvSettings(
        DATABASE_PATH=str(tmp_path / "replay_1night.db"),
        ALLOW_SYNTHETIC_FALLBACK=False,
    )
    config = AppConfig.load(root_dir=root, env=env)
    # The monotonic fixture runs far beyond EMA21. Exercise replay serialization
    # with a wider limit without loosening the production anti-chase filter.
    config.strategies.directional_trend.donchian_max_extension_atr = 10.0
    app = create_app(config=config, enable_background_tasks=False)

    # Pre-seed local cache with 25 days of deterministic bars (so H1 EMA200 warmup is satisfied)
    hist_dir = tmp_path / "seeded_history"
    store = HistoricalCandleStore(hist_dir)
    now = datetime.now(timezone.utc).replace(second=0, microsecond=0)
    bars_15m = _make_wave_candles(now - timedelta(days=25), count=2400, step_minutes=15, base_price=50000.0)
    store.save_cached("mexc", "BTC/USDT", "15m", bars_15m)
    bars_5m = _make_wave_candles(now - timedelta(days=15), count=4320, step_minutes=5, base_price=50000.0)
    store.save_cached("mexc", "BTC/USDT", "5m", bars_5m)

    platform = app.state.platform
    platform.hub._history_store = store
    platform.hub._adapters.clear()

    with TestClient(app) as client:
        resp = client.post(
            "/api/replay/auto-run",
            json={
                "exchange": "mexc",
                "symbol": "BTC/USDT",
                "strategy_kind": "directional_trend",
                "days": 1,
                "zero_fee_web": True,
                "initial_capital_usd": 10000.0,
            },
        )
        assert resp.status_code == 200
        body = resp.json()
        assert body["is_synthetic"] is False
        assert body["zero_fee_web"] is True
        assert body["display_bars"] <= 192
        assert body["window_note"] != ""
        assert len(body["trades"]) > 0
        tr = body["trades"][0]
        assert tr["stop_loss"] > 0.0
        assert tr["take_profit"] > 0.0
        assert tr["entry_ts"] > 0 and tr["exit_ts"] >= tr["entry_ts"]


def test_replay_auto_run_rejects_offline_zero_mock(tmp_path: Path) -> None:
    root = Path(__file__).resolve().parents[1]
    env = EnvSettings(
        DATABASE_PATH=str(tmp_path / "replay_zero_mock.db"),
        ALLOW_SYNTHETIC_FALLBACK=False,
    )
    config = AppConfig.load(root_dir=root, env=env)
    app = create_app(config=config, enable_background_tasks=False)

    # Isolate cache directory to empty tmp folder and force offline adapters
    platform = app.state.platform
    platform.hub._history_store = HistoricalCandleStore(tmp_path / "empty_history")
    platform.hub._adapters.clear()

    with TestClient(app) as client:
        resp = client.post(
            "/api/replay/auto-run",
            json={
                "exchange": "bybit",
                "symbol": "BTC/USDT",
                "strategy_kind": "directional_trend",
                "days": 365,
                "initial_capital_usd": 10000.0,
            },
        )
        assert resp.status_code == 503
        assert "Mock/synthetic data is permanently disabled" in resp.json()["detail"]
