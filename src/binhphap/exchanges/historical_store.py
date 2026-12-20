"""1-Year Live Historical OHLCV Downloader & Atomic Local CSV Cache (Zero Mock)."""

from __future__ import annotations

import asyncio
import csv
import logging
import re
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Dict, List, Optional

from binhphap.core.domain import Candle
from binhphap.core.enums import MarketType

logger = logging.getLogger("binhphap.exchanges.history")

TIMEFRAME_MS: Dict[str, int] = {
    "1m": 60_000,
    "3m": 180_000,
    "5m": 300_000,
    "15m": 900_000,
    "30m": 1_800_000,
    "1h": 3_600_000,
    "4h": 14_400_000,
    "1d": 86_400_000,
}


def timeframe_to_ms(timeframe: str) -> int:
    return TIMEFRAME_MS.get(timeframe.lower().strip(), 900_000)


def closed_candles(
    candles: List[Candle], timeframe: str, as_of: Optional[datetime] = None
) -> List[Candle]:
    """Keep only bars whose close time is known; exchange timestamps are OPEN times."""
    cutoff = as_of or datetime.now(timezone.utc)
    if cutoff.tzinfo is None:
        cutoff = cutoff.replace(tzinfo=timezone.utc)
    duration = timedelta(milliseconds=timeframe_to_ms(timeframe))
    by_open = {}
    for candle in candles:
        opened = candle.timestamp
        if opened.tzinfo is None:
            opened = opened.replace(tzinfo=timezone.utc)
        if opened + duration <= cutoff:
            by_open[opened] = candle
    return [by_open[ts] for ts in sorted(by_open)]


class HistoricalCandleStore:
    """Paginated live exchange OHLCV fetcher backed by atomic local CSV cache in data/history/."""

    def __init__(self, cache_dir: Path) -> None:
        self._cache_dir = cache_dir
        self._cache_dir.mkdir(parents=True, exist_ok=True)

    def _cache_file(self, exchange: str, symbol: str, timeframe: str) -> Path:
        safe_ex = re.sub(r"[^a-z0-9_]", "", exchange.lower())
        safe_sym = re.sub(r"[^A-Z0-9]", "_", symbol.upper())
        safe_tf = re.sub(r"[^a-z0-9]", "", timeframe.lower())
        return self._cache_dir / f"{safe_ex}_{safe_sym}_{safe_tf}.csv"

    def load_cached(self, exchange: str, symbol: str, timeframe: str) -> List[Candle]:
        path = self._cache_file(exchange, symbol, timeframe)
        if not path.exists():
            return []
        candles: List[Candle] = []
        try:
            with path.open("r", encoding="utf-8", newline="") as f:
                reader = csv.reader(f)
                header = next(reader, None)
                _ = header
                for row in reader:
                    if len(row) < 6:
                        continue
                    ts_ms = int(row[0])
                    candles.append(
                        Candle(
                            timestamp=datetime.fromtimestamp(ts_ms / 1000.0, tz=timezone.utc),
                            open=float(row[1]),
                            high=float(row[2]),
                            low=float(row[3]),
                            close=float(row[4]),
                            volume=float(row[5]),
                        )
                    )
        except Exception as exc:
            logger.warning("Failed reading cache %s: %s", path.name, exc)
            return []
        return candles

    def save_cached(self, exchange: str, symbol: str, timeframe: str, candles: List[Candle]) -> int:
        if not candles:
            return 0
        dedup: Dict[int, Candle] = {}
        for c in candles:
            ts_ms = int(round(c.timestamp.timestamp() * 1000.0))
            dedup[ts_ms] = c
        ordered_ts = sorted(dedup.keys())

        path = self._cache_file(exchange, symbol, timeframe)
        tmp_path = path.with_suffix(".csv.tmp")
        with tmp_path.open("w", encoding="utf-8", newline="") as f:
            writer = csv.writer(f)
            writer.writerow(["ts_ms", "open", "high", "low", "close", "volume"])
            for ts_ms in ordered_ts:
                c = dedup[ts_ms]
                writer.writerow([ts_ms, c.open, c.high, c.low, c.close, c.volume])
        # Retry briefly on Windows when Antivirus/Defender transiently locks newly written .csv.tmp
        last_err: Optional[OSError] = None
        for attempt in range(4):
            try:
                tmp_path.replace(path)
                last_err = None
                break
            except PermissionError as exc:
                last_err = exc
                time.sleep(0.08 * (attempt + 1))
        if last_err is not None:
            try:
                tmp_path.unlink(missing_ok=True)
            except OSError:
                pass
            raise last_err
        return len(ordered_ts)

    async def _fetch_span_paginated(
        self,
        adapter: object,
        symbol: str,
        timeframe: str,
        start_ms: int,
        end_ms: int,
        page_limit: int = 1000,
        pace_delay_seconds: float = 0.12,
        max_pages: int = 240,
    ) -> List[Candle]:
        tf_ms = timeframe_to_ms(timeframe)
        cursor_ms = start_ms
        collected: List[Candle] = []
        pages = 0

        while cursor_ms < end_ms - tf_ms and pages < max_pages:
            pages += 1
            batch = await adapter.fetch_ohlcv(
                symbol=symbol,
                timeframe=timeframe,
                limit=page_limit,
                market_type=MarketType.FUTURES,
                since_ms=cursor_ms,
            )
            if not batch:
                break

            batch.sort(key=lambda c: c.timestamp)
            collected.extend(batch)

            last_ts_ms = int(round(batch[-1].timestamp.timestamp() * 1000.0))
            if last_ts_ms <= cursor_ms:
                break
            cursor_ms = last_ts_ms + tf_ms

            if len(batch) < min(200, page_limit // 2):
                break
            if pace_delay_seconds > 0.0:
                await asyncio.sleep(pace_delay_seconds)

        return collected

    async def fetch_history_days(
        self,
        adapter: object,
        exchange: str,
        symbol: str,
        timeframe: str,
        days: int = 365,
        pace_delay_seconds: float = 0.12,
        now_dt: Optional[datetime] = None,
    ) -> List[Candle]:
        """Return up to `days` (e.g. 365 days) of real candles, incrementally updating local CSV cache."""
        tf_ms = timeframe_to_ms(timeframe)
        now = now_dt or datetime.now(timezone.utc)
        now_ms = int(round(now.timestamp() * 1000.0))
        target_start_ms = now_ms - max(1, int(days)) * 86_400_000

        cached = self.load_cached(exchange, symbol, timeframe)
        merged: Dict[int, Candle] = {
            int(round(c.timestamp.timestamp() * 1000.0)): c for c in cached
        }

        if not merged:
            fetched = await self._fetch_span_paginated(
                adapter,
                symbol,
                timeframe,
                start_ms=target_start_ms,
                end_ms=now_ms,
                pace_delay_seconds=pace_delay_seconds,
            )
            for c in fetched:
                merged[int(round(c.timestamp.timestamp() * 1000.0))] = c
        else:
            min_ts = min(merged.keys())
            max_ts = max(merged.keys())
            # 1. Backfill older gap if requested window goes earlier than cache
            if target_start_ms + (2 * tf_ms) < min_ts:
                older = await self._fetch_span_paginated(
                    adapter,
                    symbol,
                    timeframe,
                    start_ms=target_start_ms,
                    end_ms=min_ts,
                    pace_delay_seconds=pace_delay_seconds,
                )
                for c in older:
                    merged[int(round(c.timestamp.timestamp() * 1000.0))] = c

            # 2. Top-up newer bars since last cached timestamp
            if now_ms - max_ts > (2 * tf_ms):
                newer = await self._fetch_span_paginated(
                    adapter,
                    symbol,
                    timeframe,
                    start_ms=max_ts + tf_ms,
                    end_ms=now_ms,
                    pace_delay_seconds=pace_delay_seconds,
                )
                for c in newer:
                    merged[int(round(c.timestamp.timestamp() * 1000.0))] = c

        if merged:
            all_ordered = [merged[ts] for ts in sorted(merged.keys())]
            self.save_cached(exchange, symbol, timeframe, all_ordered)
            return [c for ts, c in sorted(merged.items()) if ts >= target_start_ms]
        return []


def resample_candles(candles: List[Candle], target_timeframe: str) -> List[Candle]:
    """Resample lower-timeframe candles (e.g. 1m or 5m) into higher timeframe (3m, 5m, 15m, 1h)."""
    if not candles:
        return []
    bucket_ms = timeframe_to_ms(target_timeframe)
    buckets: Dict[int, List[Candle]] = {}
    for c in sorted(candles, key=lambda x: x.timestamp):
        ts_ms = int(round(c.timestamp.timestamp() * 1000.0))
        b = (ts_ms // bucket_ms) * bucket_ms
        buckets.setdefault(b, []).append(c)

    out: List[Candle] = []
    for b_ts in sorted(buckets.keys()):
        grp = buckets[b_ts]
        out.append(
            Candle(
                timestamp=datetime.fromtimestamp(b_ts / 1000.0, tz=timezone.utc),
                open=grp[0].open,
                high=max(x.high for x in grp),
                low=min(x.low for x in grp),
                close=grp[-1].close,
                volume=sum(x.volume for x in grp),
            )
        )
    return out
