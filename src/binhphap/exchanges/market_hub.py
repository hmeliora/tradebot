"""Multi-exchange Market Data Hub with concurrent polling, caching, and transparent offline fallback."""

from __future__ import annotations

import asyncio
import logging
import time
from datetime import datetime, timezone
from typing import Dict, List, Optional, Tuple

from binhphap.config.settings import AppConfig
from binhphap.core.domain import Candle, DynamicUniverseSnapshot, MarketVenueSnapshot
from binhphap.core.enums import MarketType
from binhphap.exchanges.base import ExchangeAdapter
from binhphap.exchanges.ccxt_adapter import CCXTExchangeAdapter
from binhphap.exchanges.historical_store import HistoricalCandleStore, closed_candles
from binhphap.exchanges.synthetic_provider import (
    generate_synthetic_ohlcv,
    generate_synthetic_venue_snapshots,
)
from binhphap.exchanges.universe_scanner import DynamicUniverseScanner, Stage1VenueEntry

logger = logging.getLogger("binhphap.exchanges.hub")


class MarketDataHub:
    """Coordinates live public market feeds across exchanges with rate-limit guards."""

    def __init__(self, config: AppConfig, allow_synthetic_fallback: Optional[bool] = None) -> None:
        self._config = config
        # Production strict rule: never allow synthetic fallback in prod or when live trading is armed
        strict_prod = (
            config.env.app_env.lower() == "prod"
            or config.env.execution_mode.value == "live"
            or config.env.live_trading_enabled
        )
        if strict_prod:
            self._allow_synthetic_fallback = False
        elif allow_synthetic_fallback is not None:
            self._allow_synthetic_fallback = allow_synthetic_fallback
        else:
            self._allow_synthetic_fallback = bool(config.env.allow_synthetic_fallback)
        self._adapters: Dict[str, ExchangeAdapter] = {}
        self._semaphore: Optional[asyncio.Semaphore] = None
        self._universe_scanner = DynamicUniverseScanner(config.exchanges.dynamic_universe)
        self._universe_last_mono: float = 0.0
        self._live_feed_offline: bool = False
        self._history_store = HistoricalCandleStore(config.root_dir / "data" / "history")
        self._init_adapters()

    @property
    def allow_synthetic_fallback(self) -> bool:
        return self._allow_synthetic_fallback

    @property
    def live_feed_offline(self) -> bool:
        return self._live_feed_offline

    def _get_semaphore(self) -> asyncio.Semaphore:
        if self._semaphore is None:
            self._semaphore = asyncio.Semaphore(20)
        return self._semaphore

    def _init_adapters(self) -> None:
        env = self._config.env
        creds: Dict[str, Tuple[str, str, str]] = {
            "mexc": (env.mexc_api_key, env.mexc_api_secret, ""),
            "bybit": (env.bybit_api_key, env.bybit_api_secret, ""),
            "binance": (env.binance_api_key, env.binance_api_secret, ""),
            "okx": (env.okx_api_key, env.okx_api_secret, env.okx_passphrase),
        }
        for name, ex_cfg in self._config.exchanges.exchanges.items():
            if not ex_cfg.enabled:
                continue
            api_key, api_secret, passphrase = creds.get(name, ("", "", ""))
            self._adapters[name] = CCXTExchangeAdapter(
                name=name,
                fee_config=ex_cfg,
                api_key=api_key,
                api_secret=api_secret,
                passphrase=passphrase,
            )

    @property
    def active_exchanges(self) -> List[str]:
        return list(self._adapters.keys())

    @property
    def universe_snapshot(self) -> DynamicUniverseSnapshot:
        snap = self._universe_scanner.last_snapshot
        if snap is not None:
            return snap
        wl = self._config.exchanges.watchlist
        return DynamicUniverseSnapshot(
            enabled=self._config.exchanges.dynamic_universe.enabled,
            total_symbols_scanned=len(set(wl.arbitrage_symbols + wl.directional_symbols)),
            arbitrage_symbols=list(wl.arbitrage_symbols),
            directional_symbols=list(wl.directional_symbols),
            pinned_symbols=[],
            filtered_trash_count=0,
            last_refreshed_at=None,
            is_fallback_static=True,
        )

    def get_active_directional_symbols(self) -> List[str]:
        snap = self._universe_scanner.last_snapshot
        if snap is not None and snap.directional_symbols:
            return list(snap.directional_symbols)
        return list(self._config.exchanges.watchlist.directional_symbols)

    async def refresh_dynamic_universe(
        self,
        open_position_symbols: Optional[List[str]] = None,
        prefer_live: bool = True,
        force: bool = False,
    ) -> DynamicUniverseSnapshot:
        """Stage-1 batch universe discovery across all active exchanges with TTL cache."""
        cfg = self._config.exchanges.dynamic_universe
        wl = self._config.exchanges.watchlist
        now_mono = time.monotonic()

        if not cfg.enabled or not prefer_live:
            return self._universe_scanner.select_universes(
                entries=[],
                open_position_symbols=open_position_symbols,
                fallback_arb=wl.arbitrage_symbols,
                fallback_dir=wl.directional_symbols,
            )

        if (
            not force
            and self._universe_scanner.last_snapshot is not None
            and not self._universe_scanner.last_snapshot.is_fallback_static
            and (now_mono - self._universe_last_mono) < float(cfg.refresh_interval_seconds)
        ):
            # Still ensure any newly opened position is pinned immediately
            snap = self._universe_scanner.last_snapshot
            if open_position_symbols:
                for sym in open_position_symbols:
                    u = sym.upper()
                    if u not in snap.arbitrage_symbols:
                        snap.arbitrage_symbols.insert(0, u)
                    if u not in snap.directional_symbols:
                        snap.directional_symbols.insert(0, u)
                    if u not in snap.pinned_symbols:
                        snap.pinned_symbols.append(u)
            return snap

        async def _fetch_exchange_stage1(ex_name: str, adapter: ExchangeAdapter) -> List[Stage1VenueEntry]:
            if not isinstance(adapter, CCXTExchangeAdapter):
                return []
            ex_cfg = self._config.exchanges.exchanges[ex_name]
            entries: List[Stage1VenueEntry] = []
            try:
                fut_task = (
                    adapter.fetch_all_tickers_summary(MarketType.FUTURES)
                    if ex_cfg.supports_futures
                    else asyncio.sleep(0, result={})
                )
                spot_task = (
                    adapter.fetch_all_tickers_summary(MarketType.SPOT)
                    if ex_cfg.supports_spot
                    else asyncio.sleep(0, result={})
                )
                fund_task = (
                    adapter.fetch_all_funding_summary()
                    if ex_cfg.supports_futures
                    else asyncio.sleep(0, result={})
                )
                fut_tickers, spot_tickers, funding_map = await asyncio.wait_for(
                    asyncio.gather(fut_task, spot_task, fund_task),
                    timeout=6.0,
                )
                for sym, t in fut_tickers.items():
                    f_info = funding_map.get(sym)
                    entries.append(
                        Stage1VenueEntry(
                            exchange=ex_name,
                            symbol=sym,
                            market_type=MarketType.FUTURES,
                            last_price=t["last_price"],
                            volume_24h_usd=t["volume_24h_usd"],
                            change_24h_pct=t["change_24h_pct"],
                            funding_rate=f_info[0] if f_info is not None else None,
                            funding_interval_hours=f_info[1] if f_info is not None else ex_cfg.default_funding_interval_hours,
                        )
                    )
                for sym, t in spot_tickers.items():
                    entries.append(
                        Stage1VenueEntry(
                            exchange=ex_name,
                            symbol=sym,
                            market_type=MarketType.SPOT,
                            last_price=t["last_price"],
                            volume_24h_usd=t["volume_24h_usd"],
                            change_24h_pct=t["change_24h_pct"],
                        )
                    )
            except Exception as exc:
                logger.debug("Stage-1 dynamic universe fetch failed [%s]: %s", ex_name, exc)
            return entries

        nested = await asyncio.gather(
            *(_fetch_exchange_stage1(name, adp) for name, adp in self._adapters.items()),
            return_exceptions=False,
        )
        all_entries: List[Stage1VenueEntry] = [item for chunk in nested for item in chunk]
        snap = self._universe_scanner.select_universes(
            entries=all_entries,
            open_position_symbols=open_position_symbols,
            fallback_arb=wl.arbitrage_symbols,
            fallback_dir=wl.directional_symbols,
        )
        if not snap.is_fallback_static:
            self._universe_last_mono = now_mono
        return snap

    async def fetch_arbitrage_market_snapshot(
        self,
        symbols: Optional[List[str]] = None,
        prefer_live: bool = True,
        open_position_symbols: Optional[List[str]] = None,
    ) -> Tuple[Dict[str, List[MarketVenueSnapshot]], bool]:
        """Return multi-venue snapshots and a boolean flag indicating if synthetic fallback was used."""
        if symbols is not None:
            target_symbols = symbols
        elif prefer_live and self._config.exchanges.dynamic_universe.enabled:
            uni = await self.refresh_dynamic_universe(
                open_position_symbols=open_position_symbols,
                prefer_live=True,
            )
            target_symbols = uni.arbitrage_symbols or self._config.exchanges.watchlist.arbitrage_symbols
        else:
            target_symbols = self._config.exchanges.watchlist.arbitrage_symbols
        if not prefer_live:
            if (
                not self._allow_synthetic_fallback
                or self._config.env.app_env.lower() == "prod"
                or self._config.env.execution_mode.value == "live"
                or self._config.env.live_trading_enabled
            ):
                self._live_feed_offline = True
                logger.error("PRODUCTION DATA INTEGRITY GUARD: synthetic data disabled (ALLOW_SYNTHETIC_FALLBACK=false).")
                return {s: [] for s in target_symbols}, False
            return (
                generate_synthetic_venue_snapshots(
                    target_symbols, self.active_exchanges, datetime.now(timezone.utc)
                ),
                True,
            )

        snapshots: Dict[str, List[MarketVenueSnapshot]] = {s: [] for s in target_symbols}
        tasks = []
        for symbol in target_symbols:
            for ex_name, adapter in self._adapters.items():
                ex_cfg = self._config.exchanges.exchanges[ex_name]
                if ex_cfg.supports_spot:
                    tasks.append(self._fetch_single_venue(adapter, symbol, MarketType.SPOT))
                if ex_cfg.supports_futures:
                    tasks.append(self._fetch_single_venue(adapter, symbol, MarketType.FUTURES))

        results = await asyncio.gather(*tasks, return_exceptions=False)
        live_count = 0
        for item in results:
            if item is not None:
                snapshots[item.symbol].append(item)
                live_count += 1

        if live_count == 0:
            self._live_feed_offline = True
            if self._allow_synthetic_fallback:
                logger.warning(
                    "Live exchange fetch returned 0 venues (offline or blocked). "
                    "Using clearly-flagged synthetic fallback data."
                )
                return (
                    generate_synthetic_venue_snapshots(
                        target_symbols, self.active_exchanges, datetime.now(timezone.utc)
                    ),
                    True,
                )
            logger.error(
                "PRODUCTION DATA INTEGRITY GUARD: Live exchange fetch returned 0 venues and synthetic fallback is DISABLED."
            )
            return snapshots, False

        self._live_feed_offline = False
        return snapshots, False

    async def _fetch_single_venue(
        self,
        adapter: ExchangeAdapter,
        symbol: str,
        market_type: MarketType,
    ) -> Optional[MarketVenueSnapshot]:
        async with self._get_semaphore():
            try:
                ticker_task = adapter.fetch_ticker(symbol, market_type)
                book_task = adapter.fetch_orderbook(symbol, market_type, depth=20)
                funding_task = (
                    adapter.fetch_funding(symbol)
                    if market_type == MarketType.FUTURES
                    else asyncio.sleep(0, result=None)
                )
                ticker, book, funding = await asyncio.wait_for(
                    asyncio.gather(ticker_task, book_task, funding_task),
                    timeout=5.0,
                )
            except asyncio.TimeoutError:
                logger.debug("Venue fetch timed out [%s %s %s]", adapter.exchange_id, market_type.value, symbol)
                return None
            if ticker is None or book is None:
                return None
            return MarketVenueSnapshot(
                exchange=adapter.exchange_id,
                symbol=symbol,
                market_type=market_type,
                ticker=ticker,
                orderbook=book,
                funding=funding,
                is_synthetic=False,
            )

    async def fetch_ohlcv(
        self,
        exchange: str,
        symbol: str,
        timeframe: str,
        limit: int = 400,
        prefer_live: bool = True,
    ) -> Tuple[List[Candle], bool]:
        """Fetch historical OHLCV candles from exchange; never fabricate live data when synthetic is disabled."""
        adapter = self._adapters.get(exchange)
        if prefer_live:
            if adapter is not None:
                candles = await adapter.fetch_ohlcv(symbol, timeframe=timeframe, limit=limit + 1)
                candles = closed_candles(candles, timeframe)[-limit:]
                if len(candles) >= 80:
                    return candles, False
            if self._allow_synthetic_fallback:
                return generate_synthetic_ohlcv(symbol=symbol, timeframe=timeframe, limit=limit), True
            return [], False

        # Explicit non-live request (allowed ONLY when synthetic fallback is explicitly enabled outside prod/live)
        if (
            not self._allow_synthetic_fallback
            or self._config.env.app_env.lower() == "prod"
            or self._config.env.execution_mode.value == "live"
            or self._config.env.live_trading_enabled
        ):
            return [], False
        return generate_synthetic_ohlcv(symbol=symbol, timeframe=timeframe, limit=limit), True

    async def fetch_ohlcv_history_days(
        self,
        exchange: str,
        symbol: str,
        timeframe: str,
        days: int = 365,
        pace_delay_seconds: float = 0.12,
    ) -> List[Candle]:
        """Fetch up to `days` (e.g. 365d) of 100% REAL historical OHLCV with local CSV caching (zero mock)."""
        adapter = self._adapters.get(exchange)
        if adapter is None:
            return self._history_store.load_cached(exchange, symbol, timeframe)
        return await self._history_store.fetch_history_days(
            adapter=adapter,
            exchange=exchange,
            symbol=symbol,
            timeframe=timeframe,
            days=days,
            pace_delay_seconds=pace_delay_seconds,
        )

    async def reload_adapters(self) -> None:
        """Close existing CCXT clients and rebuild adapters from updated config.env credentials."""
        await self.close()
        self._adapters.clear()
        self._init_adapters()

    async def close(self) -> None:
        await asyncio.gather(*(a.close() for a in self._adapters.values()), return_exceptions=True)
