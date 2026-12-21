"""Async CCXT exchange adapter supporting MEXC, Bybit, Binance, OKX, and future Hyperliquid."""

from __future__ import annotations

import asyncio
import logging
from decimal import Decimal, InvalidOperation
import math
import time
from datetime import datetime, timezone
from typing import Dict, List, Optional, Tuple

import ccxt.async_support as ccxt_async

from binhphap.config.models import ExchangeFeeConfig
from binhphap.core.domain import (
    Candle,
    FundingSnapshot,
    MarketTicker,
    OrderBookLevel,
    OrderBookSnapshot,
)
from binhphap.core.enums import MarketType
from binhphap.exchanges.base import ExchangeAdapter

logger = logging.getLogger("binhphap.exchanges.ccxt")


class CCXTExchangeAdapter(ExchangeAdapter):
    """Rate-limited async CCXT wrapper separating Spot and Perpetual Futures markets cleanly."""

    def __init__(
        self,
        name: str,
        fee_config: ExchangeFeeConfig,
        api_key: str = "",
        api_secret: str = "",
        passphrase: str = "",
        timeout_ms: int = 8000,
    ) -> None:
        self._name = name
        self._fee_config = fee_config
        self._api_key = api_key
        self._api_secret = api_secret
        self._passphrase = passphrase
        self._timeout_ms = timeout_ms
        self._clients: Dict[MarketType, ccxt_async.Exchange] = {}
        # Cache funding history (changes only every 1h-8h) to cut REST traffic by ~33%
        self._funding_hist_cache: Dict[str, Tuple[float, List[float]]] = {}
        self._funding_hist_ttl_seconds: float = 1800.0
        self._contract_risk_refresh_at: float = 0.0
        self._contract_refresh_lock = None
        self._market_jobs = {}

    @property
    def has_credentials(self) -> bool:
        return bool(self._api_key.strip() and self._api_secret.strip())

    @property
    def exchange_id(self) -> str:
        return self._name

    def _get_client(self, market_type: MarketType) -> ccxt_async.Exchange:
        if market_type not in self._clients:
            exchange_cls = getattr(ccxt_async, self._fee_config.ccxt_id)
            default_type = "spot" if market_type == MarketType.SPOT else "swap"
            params: Dict[str, object] = {
                "enableRateLimit": True,
                "rateLimit": self._fee_config.rate_limit_ms,
                "timeout": self._timeout_ms,
                "options": {"defaultType": default_type},
            }
            if self._api_key and self._api_secret:
                params["apiKey"] = self._api_key
                params["secret"] = self._api_secret
                if self._passphrase:
                    params["password"] = self._passphrase
            self._clients[market_type] = exchange_cls(params)
        return self._clients[market_type]

    async def _ensure_markets(self, client, *, reload=False):
        # CCXT shares a single load task. One timed-out ticker must not cancel
        # that task for every other caller waiting for the same exchange.
        if not hasattr(client, "load_markets"):
            return
        key = id(client)
        job = self._market_jobs.get(key)
        if job is None or job.done():
            if not reload and getattr(client, "markets", None):
                return
            job = asyncio.create_task(client.load_markets(reload=True) if reload else client.load_markets())
            self._market_jobs[key] = job

            def finished(task):
                if self._market_jobs.get(key) is task:
                    self._market_jobs.pop(key, None)
                if not task.cancelled():
                    task.exception()

            job.add_done_callback(finished)
        await asyncio.shield(job)

    @staticmethod
    def _format_symbol(symbol: str, market_type: MarketType) -> str:
        if market_type == MarketType.FUTURES and ":USDT" not in symbol and symbol.endswith("/USDT"):
            return f"{symbol}:USDT"
        return symbol

    async def fetch_ticker(self, symbol: str, market_type: MarketType) -> Optional[MarketTicker]:
        if market_type == MarketType.SPOT and not self._fee_config.supports_spot:
            return None
        if market_type == MarketType.FUTURES and not self._fee_config.supports_futures:
            return None

        client = self._get_client(market_type)
        ccxt_symbol = self._format_symbol(symbol, market_type)
        try:
            await self._ensure_markets(client)
            raw = await client.fetch_ticker(ccxt_symbol)
            last = float(raw.get("last") or raw.get("close") or 0.0)
            bid = float(raw.get("bid") or last or 0.0)
            ask = float(raw.get("ask") or last or 0.0)
            quote_vol = float(raw.get("quoteVolume") or 0.0)
            if quote_vol <= 0.0 and raw.get("baseVolume") and last > 0.0:
                quote_vol = float(raw["baseVolume"]) * last
            return MarketTicker(
                exchange=self._name,
                symbol=symbol,
                market_type=market_type,
                last_price=last,
                bid=bid,
                ask=ask,
                volume_24h_usd=max(0.0, quote_vol),
                mark_price=(float((raw.get("info") or {}).get("fairPrice"))
                            if market_type == MarketType.FUTURES
                            and (raw.get("info") or {}).get("fairPrice") not in (None, "", 0, "0") else None),
                mark_timestamp=(datetime.fromtimestamp(float((raw.get("info") or {}).get("timestamp") or raw.get("timestamp")) / 1000, timezone.utc)
                                if market_type == MarketType.FUTURES
                                and ((raw.get("info") or {}).get("timestamp") or raw.get("timestamp")) else None),
            )
        except Exception as exc:
            logger.debug("fetch_ticker failed [%s %s %s]: %s", self._name, market_type.value, symbol, exc)
            return None

    @staticmethod
    def _extract_futures_contract_size(client: object, ccxt_symbol: str) -> float:
        """Convert CCXT linear swap contract counts (MEXC/OKX) into canonical base-coin units."""
        markets = getattr(client, "markets", None)
        if not isinstance(markets, dict):
            return 1.0
        mkt = markets.get(ccxt_symbol)
        if not isinstance(mkt, dict):
            return 1.0
        if mkt.get("inverse"):
            return 1.0
        cs_raw = mkt.get("contractSize")
        if cs_raw is None:
            return 1.0
        try:
            cs = float(cs_raw)
            return cs if cs > 0.0 else 1.0
        except (TypeError, ValueError):
            return 1.0

    async def fetch_contract_risk_parameters(self, symbol: str) -> Optional[Dict[str, object]]:
        """Read current MEXC public futures contract maintenance tier inputs."""
        if self._name.lower() != "mexc" or not self._fee_config.supports_futures:
            return None
        client = self._get_client(MarketType.FUTURES)
        ccxt_symbol = self._format_symbol(symbol, MarketType.FUTURES)
        try:
            # A single load_markets refresh serves the entire parallel scan.
            if self._contract_refresh_lock is None:
                self._contract_refresh_lock = asyncio.Lock()
            async with self._contract_refresh_lock:
                has_markets = bool(getattr(client, "markets", None))
                if not has_markets or not self._contract_risk_refresh_at or time.monotonic() - self._contract_risk_refresh_at >= 300.0:
                    await self._ensure_markets(client, reload=has_markets)
                    self._contract_risk_refresh_at = time.monotonic()
            market = client.market(ccxt_symbol)
            info = market.get("info") or {}
            if (market.get("inverse") or market.get("linear") is False or market.get("active") is False
                    or market.get("swap") is False or market.get("settle", "USDT") != "USDT"
                    or market.get("symbol", ccxt_symbol) != ccxt_symbol):
                return None
            vals = {
                "maintenance_margin_rate": float(info["maintenanceMarginRate"]),
                "risk_base_volume": float(info.get("riskBaseVol") or 0.0),
                "risk_increment_volume": float(info.get("riskIncrVol") or 0.0),
                "risk_increment_mmr": float(info.get("riskIncrMmr") or 0.0),
                "contract_size": float(market.get("contractSize") or info["contractSize"]),
                "max_leverage": float(info.get("maxLeverage") or 0.0),
            }
            unit = Decimal(str(vals["contract_size"]))
            vals.update(tick_size=float(info.get("priceUnit") or 0),
                        step_size=float(unit*Decimal(str(info.get("volUnit") or 0))),
                        min_qty=float(unit*Decimal(str(info.get("minVol") or 0))),
                        min_notional=float((market.get("limits", {}).get("cost") or {}).get("min") or 0))
            if (not all(math.isfinite(value) and value >= 0 for value in vals.values())
                    or vals["maintenance_margin_rate"] >= 1 or vals["contract_size"] <= 0):
                return None
            vals["risk_limit_type"] = info.get("riskLimitType") or ["BY_VOLUME"]
            vals["source"] = "mexc_contract_detail"
            return vals
        except (KeyError, TypeError, ValueError, AttributeError, InvalidOperation) as exc:
            logger.debug("MEXC contract risk parameters unavailable [%s]: %s", symbol, type(exc).__name__)
            return None

    async def fetch_orderbook(
        self, symbol: str, market_type: MarketType, depth: int = 20
    ) -> Optional[OrderBookSnapshot]:
        if market_type == MarketType.SPOT and not self._fee_config.supports_spot:
            return None
        if market_type == MarketType.FUTURES and not self._fee_config.supports_futures:
            return None

        client = self._get_client(market_type)
        ccxt_symbol = self._format_symbol(symbol, market_type)
        try:
            await self._ensure_markets(client)
            raw = await client.fetch_order_book(ccxt_symbol, limit=depth)
            contract_size = 1.0
            if market_type == MarketType.FUTURES:
                if self._name.lower() == "mexc":
                    market = (getattr(client,"markets",None) or {}).get(ccxt_symbol)
                    if not market or market.get("inverse") or market.get("active") is False:
                        return None
                    size = float(market.get("contractSize") or 0)
                    if not math.isfinite(size) or size <= 0:
                        return None
                contract_size = self._extract_futures_contract_size(client, ccxt_symbol)

            bids = [
                OrderBookLevel(price=float(lv[0]), amount=float(lv[1]) * contract_size)
                for lv in raw.get("bids", [])[:depth]
                if len(lv) >= 2 and float(lv[0]) > 0.0 and float(lv[1]) > 0.0
            ]
            asks = [
                OrderBookLevel(price=float(lv[0]), amount=float(lv[1]) * contract_size)
                for lv in raw.get("asks", [])[:depth]
                if len(lv) >= 2 and float(lv[0]) > 0.0 and float(lv[1]) > 0.0
            ]
            if not bids or not asks:
                return None
            stamp = raw.get("timestamp")
            return OrderBookSnapshot(
                timestamp_verified=bool(stamp),
                timestamp=datetime.fromtimestamp(float(stamp) / 1000, timezone.utc) if stamp else datetime.now(timezone.utc),
                exchange=self._name,
                symbol=symbol,
                market_type=market_type,
                bids=bids,
                asks=asks,
            )
        except Exception as exc:
            logger.debug("fetch_orderbook failed [%s %s %s]: %s", self._name, market_type.value, symbol, exc)
            return None

    async def fetch_funding(self, symbol: str) -> Optional[FundingSnapshot]:
        if not self._fee_config.supports_futures:
            return None

        client = self._get_client(MarketType.FUTURES)
        ccxt_symbol = self._format_symbol(symbol, MarketType.FUTURES)
        try:
            await self._ensure_markets(client)
            raw = await client.fetch_funding_rate(ccxt_symbol)
            if raw.get("fundingRate") in (None, ""):
                return None
            rate = float(raw["fundingRate"])
            if not math.isfinite(rate):
                return None
            next_ts_ms = raw.get("fundingTimestamp") or raw.get("nextFundingTimestamp")
            next_dt = (
                datetime.fromtimestamp(float(next_ts_ms) / 1000.0, tz=timezone.utc)
                if next_ts_ms
                else None
            )
            interval_hours = self._fee_config.default_funding_interval_hours
            if raw.get("interval"):
                raw_int = str(raw["interval"]).lower().replace("h", "")
                if raw_int.isdigit() and 1 <= int(raw_int) <= 24:
                    interval_hours = int(raw_int)

            history: List[float] = []
            now_mono = time.monotonic()
            cached = self._funding_hist_cache.get(symbol)
            if cached is not None and (now_mono - cached[0]) < self._funding_hist_ttl_seconds:
                history = cached[1]
            else:
                try:
                    if client.has.get("fetchFundingRateHistory"):
                        hist_raw = await client.fetch_funding_rate_history(ccxt_symbol, limit=6)
                        history = [float(item.get("fundingRate") or 0.0) for item in hist_raw]
                        self._funding_hist_cache[symbol] = (now_mono, history)
                except Exception:
                    history = cached[1] if cached is not None else []

            return FundingSnapshot(
                exchange=self._name,
                symbol=symbol,
                funding_rate=rate,
                interval_hours=interval_hours,
                next_funding_time=next_dt,
                historical_rates=history,
            )
        except Exception as exc:
            logger.debug("fetch_funding failed [%s %s]: %s", self._name, symbol, exc)
            return None

    async def fetch_ohlcv(
        self,
        symbol: str,
        timeframe: str,
        limit: int = 300,
        market_type: MarketType = MarketType.FUTURES,
        since_ms: Optional[int] = None,
    ) -> List[Candle]:
        client = self._get_client(market_type)
        ccxt_symbol = self._format_symbol(symbol, market_type)
        try:
            await self._ensure_markets(client)
            raw = await client.fetch_ohlcv(
                ccxt_symbol,
                timeframe=timeframe,
                since=since_ms,
                limit=limit,
            )
            candles: List[Candle] = []
            for row in raw:
                if len(row) < 6:
                    continue
                ts_ms, o, h, l, c, v = row[:6]
                if float(o) <= 0.0 or float(h) <= 0.0 or float(l) <= 0.0 or float(c) <= 0.0:
                    continue
                candles.append(
                    Candle(
                        timestamp=datetime.fromtimestamp(float(ts_ms) / 1000.0, tz=timezone.utc),
                        open=float(o),
                        high=float(h),
                        low=float(l),
                        close=float(c),
                        volume=max(0.0, float(v)),
                    )
                )
            return candles
        except Exception as exc:
            logger.debug("fetch_ohlcv failed [%s %s %s]: %s", self._name, symbol, timeframe, exc)
            return []

    async def fetch_all_tickers_summary(
        self, market_type: MarketType
    ) -> Dict[str, Dict[str, float]]:
        """Batch fetch all market tickers in 1 HTTP call for Stage-1 Dynamic Universe scanning."""
        from binhphap.exchanges.universe_scanner import canonicalize_usdt_symbol

        client = self._get_client(market_type)
        if not client.has.get("fetchTickers"):
            return {}
        try:
            await self._ensure_markets(client)
            raw = await client.fetch_tickers()
            out: Dict[str, Dict[str, float]] = {}
            for raw_sym, t in raw.items():
                if not isinstance(t, dict):
                    continue
                sym = canonicalize_usdt_symbol(str(raw_sym))
                if sym is None:
                    continue
                last = float(t.get("last") or t.get("close") or 0.0)
                if last <= 0.0:
                    continue
                q_vol = float(t.get("quoteVolume") or 0.0)
                if q_vol <= 0.0:
                    b_vol = float(t.get("baseVolume") or 0.0)
                    q_vol = b_vol * last
                pct = float(t.get("percentage") or 0.0)
                prev = out.get(sym)
                if prev is None or q_vol > prev["volume_24h_usd"]:
                    out[sym] = {
                        "last_price": last,
                        "volume_24h_usd": max(0.0, q_vol),
                        "change_24h_pct": pct,
                    }
            return out
        except Exception as exc:
            logger.debug("fetch_all_tickers_summary failed [%s %s]: %s", self._name, market_type.value, exc)
            return {}

    async def fetch_all_funding_summary(self) -> Dict[str, Tuple[float, int]]:
        """Batch fetch all futures funding rates in 1 HTTP call for Stage-1 ranking."""
        from binhphap.exchanges.universe_scanner import canonicalize_usdt_symbol

        client = self._get_client(MarketType.FUTURES)
        if not client.has.get("fetchFundingRates"):
            return {}
        try:
            await self._ensure_markets(client)
            raw = await client.fetch_funding_rates()
            out: Dict[str, Tuple[float, int]] = {}
            default_interval = self._fee_config.default_funding_interval_hours
            for raw_sym, item in raw.items():
                if not isinstance(item, dict):
                    continue
                sym = canonicalize_usdt_symbol(str(raw_sym))
                if sym is None:
                    continue
                rate = item.get("fundingRate")
                if rate is None:
                    continue
                interval_h = default_interval
                if item.get("interval"):
                    s_int = str(item["interval"]).lower().replace("h", "")
                    if s_int.isdigit() and 1 <= int(s_int) <= 24:
                        interval_h = int(s_int)
                out[sym] = (float(rate), interval_h)
            return out
        except Exception as exc:
            logger.debug("fetch_all_funding_summary failed [%s]: %s", self._name, exc)
            return {}

    async def close(self) -> None:
        pending = list(self._market_jobs.values())
        for job in pending:
            job.cancel()
        if pending:
            await asyncio.gather(*pending, return_exceptions=True)
        for client in self._clients.values():
            try:
                await client.close()
            except Exception:
                pass
        self._clients.clear()
