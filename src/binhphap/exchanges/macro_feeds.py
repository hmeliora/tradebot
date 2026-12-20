"""V3.3 Free High-Alpha Public Macro Feeds (Zero API Key, Timeout <=3s, Strict Fail-Open).

Runs exclusively on its own background schedule (5-10m) so it adds 0ms latency to the Radar loop:
1. Hyperliquid `predictedFundings` (cross-venue next-cycle funding forecast: HL / Binance / Bybit).
2. Deribit Public `DVOL` (BTC 30-day implied volatility index).
3. Coinbase Spot Premium (`BTC-USD` vs `BTC/USDT` in bps — institutional US spot flow proxy).
4. Alternative.me daily Bitcoin Fear & Greed Index (display context only, cached for 6 hours).
"""

from __future__ import annotations

import asyncio
import logging
import time
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

import httpx
from pydantic import BaseModel, Field

logger = logging.getLogger("binhphap.exchanges.macro_feeds")

HYPERLIQUID_INFO_URL = "https://api.hyperliquid.xyz/info"
DERIBIT_DVOL_URL = "https://www.deribit.com/api/v2/public/get_volatility_index_data"
COINBASE_BTC_TICKER_URL = "https://api.exchange.coinbase.com/products/BTC-USD/ticker"
ALTERNATIVE_ME_FEAR_GREED_URL = "https://api.alternative.me/fng/"

EXCHANGE_TO_HL_VENUE: Dict[str, str] = {
    "hyperliquid": "HlPerp",
    "binance": "BinPerp",
    "bybit": "BybitPerp",
}


class MacroFeedsSnapshot(BaseModel):
    """Cached snapshot of free public macro alpha indicators."""

    predicted_funding_by_symbol: Dict[str, Dict[str, float]] = Field(default_factory=dict)
    deribit_dvol: Optional[float] = None
    coinbase_btc_price: Optional[float] = None
    coinbase_premium_bps: Optional[float] = None
    fear_greed_value: Optional[int] = Field(default=None, ge=0, le=100)
    fear_greed_label: Optional[str] = None
    fear_greed_timestamp: Optional[datetime] = None
    updated_at: Optional[datetime] = None
    sources_ok: List[str] = Field(default_factory=list)


def parse_hyperliquid_predicted_fundings(payload: Any) -> Dict[str, Dict[str, float]]:
    """Parse Hyperliquid POST /info predictedFundings response into {BASE/USDT: {venue: rate}}."""
    out: Dict[str, Dict[str, float]] = {}
    if not isinstance(payload, list):
        return out
    for row in payload:
        if not isinstance(row, list) or len(row) < 2:
            continue
        coin = str(row[0]).upper().strip()
        venues = row[1]
        if not coin or not isinstance(venues, list):
            continue
        sym = f"{coin}/USDT"
        venue_map: Dict[str, float] = {}
        for item in venues:
            if not isinstance(item, list) or len(item) < 2:
                continue
            venue_name = str(item[0])
            meta = item[1]
            if isinstance(meta, dict) and meta.get("fundingRate") is not None:
                try:
                    venue_map[venue_name] = float(meta["fundingRate"])
                except (TypeError, ValueError):
                    pass
        if venue_map:
            out[sym] = venue_map
    return out


def parse_deribit_dvol(payload: Any) -> Optional[float]:
    """Extract latest BTC DVOL close value from Deribit public volatility index payload."""
    if not isinstance(payload, dict):
        return None
    result = payload.get("result")
    if not isinstance(result, dict):
        return None
    rows = result.get("data")
    if not isinstance(rows, list) or not rows:
        return None
    last_row = rows[-1]
    if isinstance(last_row, list) and len(last_row) >= 5:
        try:
            val = float(last_row[4])
            if 5.0 <= val <= 300.0:
                return round(val, 2)
        except (TypeError, ValueError):
            return None
    return None


def compute_coinbase_premium_bps(coinbase_price: Optional[float], reference_usdt_price: float) -> Optional[float]:
    """Compute Coinbase BTC-USD spot premium over reference USDT price in basis points."""
    if coinbase_price is None or coinbase_price <= 0.0 or reference_usdt_price <= 0.0:
        return None
    bps = ((coinbase_price - reference_usdt_price) / reference_usdt_price) * 10000.0
    if abs(bps) > 1000.0:
        return None
    return round(bps, 2)


def parse_fear_greed_index(payload: Any) -> Optional[Dict[str, Any]]:
    """Parse Alternative.me's latest daily BTC Fear & Greed reading."""
    rows = payload.get("data") if isinstance(payload, dict) else None
    if not isinstance(rows, list) or not rows or not isinstance(rows[0], dict):
        return None
    row = rows[0]
    try:
        value = int(row.get("value"))
        timestamp = datetime.fromtimestamp(int(row.get("timestamp")), tz=timezone.utc)
    except (TypeError, ValueError, OverflowError, OSError):
        return None
    if not 0 <= value <= 100:
        return None
    label = str(row.get("value_classification") or "").strip()
    if not label:
        return None
    return {"value": value, "label": label, "timestamp": timestamp}


class FreeMacroFeedsClient:
    """Out-of-band fail-open macro feeds poller with strict 3s timeout and stale-TTL expiry."""

    def __init__(
        self,
        timeout_seconds: float = 3.0,
        cache_ttl_seconds: float = 300.0,
        max_stale_seconds: float = 1800.0,
    ) -> None:
        self._timeout = max(1.0, min(5.0, timeout_seconds))
        self._cache_ttl = max(60.0, cache_ttl_seconds)
        self._max_stale = max(self._cache_ttl, max_stale_seconds)
        self._snapshot = MacroFeedsSnapshot()
        self._last_fetch_mono: float = 0.0
        self._last_ok_mono: float = 0.0
        self._fear_greed_cache_ttl = 6 * 3600.0
        self._fear_greed_retry_seconds = 300.0
        self._fear_greed_last_attempt_mono: float = 0.0
        self._fear_greed_last_fetch_ok = False

    @property
    def snapshot(self) -> MacroFeedsSnapshot:
        """Return cached snapshot or cleanly expire stale values past max_stale_seconds."""
        if self._last_ok_mono > 0.0 and (time.monotonic() - self._last_ok_mono) > self._max_stale:
            # Keep the daily sentiment reading visible with its original timestamp;
            # intraday feeds expire normally and the UI can mark the daily value stale.
            return MacroFeedsSnapshot(
                fear_greed_value=self._snapshot.fear_greed_value,
                fear_greed_label=self._snapshot.fear_greed_label,
                fear_greed_timestamp=self._snapshot.fear_greed_timestamp,
            )
        return self._snapshot

    def get_predicted_funding(self, symbol: str, exchange: str) -> Optional[float]:
        """Lookup predicted next funding rate for (symbol, exchange) if cached and fresh."""
        snap = self.snapshot
        sym_map = snap.predicted_funding_by_symbol.get(symbol.upper())
        if not sym_map:
            return None
        venue_key = EXCHANGE_TO_HL_VENUE.get(exchange.lower())
        if venue_key and venue_key in sym_map:
            return sym_map[venue_key]
        # Fallback to first available forecast
        for v in sym_map.values():
            return v
        return None

    async def refresh(
        self,
        reference_btc_usdt_price: float = 0.0,
        force: bool = False,
    ) -> MacroFeedsSnapshot:
        """Concurrently fetch live feeds and refresh the cached daily sentiment; never raises."""
        now_mono = time.monotonic()
        if not force and self._last_fetch_mono > 0.0 and (now_mono - self._last_fetch_mono) < self._cache_ttl:
            if reference_btc_usdt_price > 0.0 and self._snapshot.coinbase_btc_price:
                self._snapshot.coinbase_premium_bps = compute_coinbase_premium_bps(
                    self._snapshot.coinbase_btc_price, reference_btc_usdt_price
                )
            return self.snapshot

        self._last_fetch_mono = now_mono
        fear_greed_due = (
            self._fear_greed_last_attempt_mono <= 0.0
            or now_mono - self._fear_greed_last_attempt_mono >= (
                self._fear_greed_cache_ttl if self._fear_greed_last_fetch_ok else self._fear_greed_retry_seconds
            )
        )
        if fear_greed_due:
            self._fear_greed_last_attempt_mono = now_mono
        timeout = httpx.Timeout(self._timeout)
        sources_ok: List[str] = []

        async with httpx.AsyncClient(timeout=timeout) as client:
            requests = [
                self._fetch_hl_predicted(client),
                self._fetch_deribit_dvol(client),
                self._fetch_coinbase_btc(client),
            ]
            if fear_greed_due:
                requests.append(self._fetch_fear_greed(client))
            results = await asyncio.gather(*requests, return_exceptions=False)

        hl_res, dvol_res, cb_res = results[:3]
        fear_greed_res = results[3] if fear_greed_due else None
        if fear_greed_due:
            self._fear_greed_last_fetch_ok = fear_greed_res is not None

        prev = self.snapshot
        predicted = hl_res if hl_res else prev.predicted_funding_by_symbol
        if hl_res:
            sources_ok.append("hyperliquid_predicted")

        dvol = dvol_res if dvol_res is not None else prev.deribit_dvol
        if dvol_res is not None:
            sources_ok.append("deribit_dvol")

        cb_px = cb_res if cb_res is not None else prev.coinbase_btc_price
        if cb_res is not None:
            sources_ok.append("coinbase_spot")

        premium_bps = compute_coinbase_premium_bps(cb_px, reference_btc_usdt_price)

        fng_value = fear_greed_res["value"] if fear_greed_res else prev.fear_greed_value
        fng_label = fear_greed_res["label"] if fear_greed_res else prev.fear_greed_label
        fng_timestamp = fear_greed_res["timestamp"] if fear_greed_res else prev.fear_greed_timestamp
        if fear_greed_res:
            sources_ok.append("alternative_me_fear_greed")

        if sources_ok:
            self._last_ok_mono = now_mono
            self._snapshot = MacroFeedsSnapshot(
                predicted_funding_by_symbol=predicted,
                deribit_dvol=dvol,
                coinbase_btc_price=cb_px,
                coinbase_premium_bps=premium_bps,
                fear_greed_value=fng_value,
                fear_greed_label=fng_label,
                fear_greed_timestamp=fng_timestamp,
                updated_at=datetime.now(timezone.utc),
                sources_ok=sources_ok,
            )
        return self.snapshot

    async def _fetch_hl_predicted(self, client: httpx.AsyncClient) -> Dict[str, Dict[str, float]]:
        try:
            resp = await client.post(HYPERLIQUID_INFO_URL, json={"type": "predictedFundings"})
            resp.raise_for_status()
            return parse_hyperliquid_predicted_fundings(resp.json())
        except Exception as exc:
            logger.debug("Hyperliquid predictedFundings fail-open: %s", exc)
            return {}

    async def _fetch_deribit_dvol(self, client: httpx.AsyncClient) -> Optional[float]:
        try:
            end_ms = int(time.time() * 1000)
            start_ms = end_ms - 6 * 3600 * 1000
            resp = await client.get(
                DERIBIT_DVOL_URL,
                params={
                    "currency": "BTC",
                    "resolution": 3600,
                    "start_timestamp": start_ms,
                    "end_timestamp": end_ms,
                },
            )
            resp.raise_for_status()
            return parse_deribit_dvol(resp.json())
        except Exception as exc:
            logger.debug("Deribit DVOL fail-open: %s", exc)
            return None

    async def _fetch_coinbase_btc(self, client: httpx.AsyncClient) -> Optional[float]:
        try:
            resp = await client.get(COINBASE_BTC_TICKER_URL)
            resp.raise_for_status()
            data = resp.json()
            px = float(data.get("price") or 0.0)
            return px if px > 0.0 else None
        except Exception as exc:
            logger.debug("Coinbase BTC spot ticker fail-open: %s", exc)
            return None

    async def _fetch_fear_greed(self, client: httpx.AsyncClient) -> Optional[Dict[str, Any]]:
        try:
            resp = await client.get(ALTERNATIVE_ME_FEAR_GREED_URL, params={"limit": 1})
            resp.raise_for_status()
            return parse_fear_greed_index(resp.json())
        except Exception as exc:
            logger.debug("Alternative.me Fear & Greed fail-open: %s", exc)
            return None
