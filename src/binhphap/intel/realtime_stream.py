"""Sub-second (<0.2s) Free Public Exchange WebSocket Streams (Zero API Key).

Provides two resilient auto-reconnecting background streams with zero paid keys:
1. Real-Time Liquidation Stream:
   - Primary: Binance USD-M Futures `wss://fstream.binance.com/ws/!forceOrder@arr`
   - Secondary parser: Bybit Linear `allLiquidation.<SYMBOL>`
   Tracks exact rolling 60s/300s forced liquidation bursts in USD per symbol & side,
   feeding directly into Sniper V2's `liquidation_burst_usd` A+ Confluence pillar.

2. Sub-Second Live Ticker & Funding Stream:
   - Primary: Binance USD-M combined stream `!miniTicker@arr` + `!markPrice@arr@1s`
     (1 single public WebSocket delivering 1-second prices & live funding for all symbols)
   - Fallback: Bybit Public Linear `wss://stream.bybit.com/v5/public/linear` (`tickers.<SYM>`)
   Feeds live 1-second prices to the Web UI (`/ws/live`), Limit/TP/SL watcher, and Basis check.

Python 3.9+ compatible. No asyncio primitives instantiated in __init__.
"""

from __future__ import annotations

import asyncio
import json
import logging
import math
from collections import deque
from datetime import datetime, timedelta, timezone
from typing import Any, Awaitable, Callable, Deque, Dict, Iterable, List, Optional, Set, Tuple

from pydantic import BaseModel, Field

logger = logging.getLogger("binhphap.intel.realtime")

BINANCE_LIQUIDATION_WS_URL = "wss://fstream.binance.com/ws/!forceOrder@arr"
BINANCE_TICKER_COMBINED_WS_URL = (
    "wss://fstream.binance.com/stream?streams=!miniTicker@arr/!markPrice@arr@1s"
)
BYBIT_PUBLIC_LINEAR_WS_URL = "wss://stream.bybit.com/v5/public/linear"

TickBatchCallback = Callable[[Dict[str, "RealtimeTickerPoint"]], Awaitable[None]]
LiquidationCallback = Callable[["LiquidationEvent"], Awaitable[None]]


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _ensure_utc(dt: datetime) -> datetime:
    return dt.astimezone(timezone.utc) if dt.tzinfo is not None else dt.replace(tzinfo=timezone.utc)


def _from_ms(ms: Any) -> datetime:
    try:
        val = float(ms)
        if val > 1e12:
            val /= 1000.0
        return datetime.fromtimestamp(val, tz=timezone.utc)
    except Exception:
        return _utc_now()


def normalize_exchange_symbol(raw: str) -> str:
    """Convert raw exchange futures symbol ('BTCUSDT', 'SOL/USDT:USDT') -> canonical 'BTC/USDT'."""
    s = str(raw or "").upper().strip()
    if ":" in s:
        s = s.split(":", 1)[0]
    if "/" in s:
        return s
    for quote in ("USDT", "USDC", "BUSD", "USD"):
        if s.endswith(quote) and len(s) > len(quote):
            return f"{s[: -len(quote)]}/{quote}"
    return s


def canonical_to_raw_usdt(symbol: str) -> str:
    return normalize_exchange_symbol(symbol).replace("/", "")


def whale_trade_threshold_usd(symbol: str) -> float:
    """Institutional 4-tier whale/sweep threshold scaled by real futures liquidity."""
    norm = normalize_exchange_symbol(symbol)
    if norm == "BTC/USDT":
        return 80_000.0
    if norm == "ETH/USDT":
        return 60_000.0
    if norm in ("SOL/USDT", "XRP/USDT", "BNB/USDT", "DOGE/USDT", "SUI/USDT", "AVAX/USDT", "LINK/USDT", "PEPE/USDT"):
        return 25_000.0
    return 15_000.0


def mega_whale_threshold_usd(symbol: str) -> float:
    """Mega-whale institutional block/sweep threshold."""
    norm = normalize_exchange_symbol(symbol)
    if norm == "BTC/USDT":
        return 350_000.0
    if norm == "ETH/USDT":
        return 250_000.0
    if norm in ("SOL/USDT", "XRP/USDT", "BNB/USDT", "DOGE/USDT", "SUI/USDT", "AVAX/USDT", "LINK/USDT", "PEPE/USDT"):
        return 100_000.0
    return 60_000.0


class WhaleSweepEvent(BaseModel):
    """Institutional single block or 350ms aggregated multi-tick directional sweep."""

    sweep_id: str
    exchange: str = "binance"
    symbol: str
    is_buy_aggressor: bool
    price: float  # end/latest execution price
    start_price: float = 0.0
    notional_usd: float
    fills_count: int = 1
    impact_bps: float = 0.0
    tier: str = "WHALE"  # 'WHALE' | 'SWEEP' | 'MEGA' | 'MEGA_SWEEP'
    timestamp: datetime = Field(default_factory=_utc_now)


class LiquidationEvent(BaseModel):
    """Single real-time forced liquidation print from exchange WebSocket."""

    exchange: str  # 'binance' | 'bybit'
    symbol: str  # canonical 'BTC/USDT'
    liquidated_side: str  # 'LONG' (forced sell into bids) | 'SHORT' (forced buy into asks)
    price: float
    qty: float
    notional_usd: float
    timestamp: datetime = Field(default_factory=_utc_now)


class RealtimeTickerPoint(BaseModel):
    """Sub-second live price & funding snapshot from public exchange WebSocket."""

    exchange: str = "binance"
    symbol: str
    last_price: float = 0.0
    mark_price: Optional[float] = None
    funding_rate_8h: Optional[float] = None
    volume_24h_usd: Optional[float] = None
    updated_at: datetime = Field(default_factory=_utc_now)


class RealtimeStreamStatus(BaseModel):
    """Health & live telemetry summary of background WebSocket streams."""

    running: bool = False
    connected_liquidation: bool = False
    connected_ticker: bool = False
    connected_cvd: bool = False
    ticker_exchange: str = "binance"
    cvd_exchange: str = "binance"
    liq_exchange: str = "binance"
    tracked_symbols_count: int = 0
    cvd_subscribed_count: int = 0
    total_liq_events: int = 0
    total_ticker_updates: int = 0
    total_agg_trades: int = 0
    reconnect_count: int = 0
    last_liq_at: Optional[datetime] = None
    last_ticker_at: Optional[datetime] = None
    global_60s_liq_usd: float = 0.0
    top_60s_liq_by_symbol: Dict[str, float] = Field(default_factory=dict)


class AggTradeEvent(BaseModel):
    """Single real-time aggressive trade print for CVD (Buy - Sell aggressor) calculation."""

    exchange: str = "binance"
    symbol: str
    price: float
    qty: float
    notional_usd: float
    is_buy_aggressor: bool
    timestamp: datetime = Field(default_factory=_utc_now)


def parse_binance_agg_trade(payload: Any) -> Optional[AggTradeEvent]:
    """Parse Binance USD-M `<sym>@aggTrade` event JSON (`m=False` => aggressive BUY)."""
    if not isinstance(payload, dict):
        return None
    data = payload.get("data") if isinstance(payload.get("data"), dict) else payload
    if str(data.get("e") or "") not in ("aggTrade", ""):
        return None
    raw_sym = str(data.get("s") or "").strip()
    if not raw_sym:
        return None
    try:
        price = float(data.get("p") or 0.0)
        qty = float(data.get("q") or 0.0)
    except (TypeError, ValueError):
        return None
    if price <= 0.0 or qty <= 0.0:
        return None
    is_buyer_maker = bool(data.get("m", False))
    ts = _from_ms(data.get("T") or data.get("E"))
    return AggTradeEvent(
        exchange="binance",
        symbol=normalize_exchange_symbol(raw_sym),
        price=price,
        qty=qty,
        notional_usd=round(price * qty, 2),
        is_buy_aggressor=not is_buyer_maker,
        timestamp=ts,
    )


def parse_bybit_public_trade(payload: Any) -> List[AggTradeEvent]:
    """Parse Bybit V5 `publicTrade.<SYM>` message (`S='Buy'` => aggressive BUY)."""
    if not isinstance(payload, dict):
        return []
    rows = payload.get("data")
    if not isinstance(rows, list):
        return []
    out: List[AggTradeEvent] = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        raw_sym = str(row.get("s") or "").strip()
        if not raw_sym:
            continue
        side_raw = str(row.get("S") or "").upper().strip()
        if side_raw not in ("BUY", "SELL"):
            continue
        try:
            price = float(row.get("p") or 0.0)
            qty = float(row.get("v") or 0.0)
        except (TypeError, ValueError):
            continue
        if price <= 0.0 or qty <= 0.0:
            continue
        out.append(
            AggTradeEvent(
                exchange="bybit",
                symbol=normalize_exchange_symbol(raw_sym),
                price=price,
                qty=qty,
                notional_usd=round(price * qty, 2),
                is_buy_aggressor=(side_raw == "BUY"),
                timestamp=_from_ms(row.get("T") or payload.get("ts")),
            )
        )
    return out


def parse_binance_force_order(payload: Any) -> Optional[LiquidationEvent]:
    """Parse Binance USD-M `!forceOrder@arr` event JSON.

    Binance convention:
    - `o.S == "SELL"` -> forced market sell -> a LONG position was liquidated.
    - `o.S == "BUY"`  -> forced market buy  -> a SHORT position was liquidated.
    """
    if not isinstance(payload, dict):
        return None
    data = payload.get("data") if isinstance(payload.get("data"), dict) else payload
    order = data.get("o")
    if not isinstance(order, dict):
        return None

    raw_sym = str(order.get("s") or "").strip()
    if not raw_sym:
        return None
    symbol = normalize_exchange_symbol(raw_sym)
    order_side = str(order.get("S") or "").upper().strip()
    if order_side == "SELL":
        liq_side = "LONG"
    elif order_side == "BUY":
        liq_side = "SHORT"
    else:
        return None

    try:
        price = float(order.get("ap") or order.get("p") or 0.0)
        qty = float(order.get("z") or order.get("l") or order.get("q") or 0.0)
    except (TypeError, ValueError):
        return None
    if price <= 0.0 or qty <= 0.0:
        return None

    ts = _from_ms(order.get("T") or data.get("E"))
    return LiquidationEvent(
        exchange="binance",
        symbol=symbol,
        liquidated_side=liq_side,
        price=price,
        qty=qty,
        notional_usd=round(price * qty, 2),
        timestamp=ts,
    )


def parse_bybit_liquidation(payload: Any) -> List[LiquidationEvent]:
    """Parse Bybit V5 `allLiquidation.<SYMBOL>` message (supports dict or list data)."""
    if not isinstance(payload, dict):
        return []
    raw_data = payload.get("data")
    rows = raw_data if isinstance(raw_data, list) else ([raw_data] if isinstance(raw_data, dict) else [])
    events: List[LiquidationEvent] = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        raw_sym = str(row.get("s") or row.get("symbol") or "").strip()
        if not raw_sym:
            continue
        side_raw = str(row.get("S") or row.get("side") or "").upper().strip()
        # Bybit: Sell = LONG liquidated; Buy = SHORT liquidated
        if side_raw == "SELL":
            liq_side = "LONG"
        elif side_raw == "BUY":
            liq_side = "SHORT"
        else:
            continue
        try:
            price = float(row.get("p") or row.get("price") or 0.0)
            qty = float(row.get("v") or row.get("size") or 0.0)
        except (TypeError, ValueError):
            continue
        if price <= 0.0 or qty <= 0.0:
            continue
        ts = _from_ms(row.get("T") or row.get("updatedTime") or payload.get("ts"))
        events.append(
            LiquidationEvent(
                exchange="bybit",
                symbol=normalize_exchange_symbol(raw_sym),
                liquidated_side=liq_side,
                price=price,
                qty=qty,
                notional_usd=round(price * qty, 2),
                timestamp=ts,
            )
        )
    return events


def parse_binance_ticker_stream_message(
    payload: Any,
    tracked_symbols: Optional[Set[str]] = None,
) -> List[RealtimeTickerPoint]:
    """Parse Binance combined stream (`!miniTicker@arr` or `!markPrice@arr@1s`)."""
    if not isinstance(payload, dict):
        return []
    stream = str(payload.get("stream") or "")
    data = payload.get("data")
    if not isinstance(data, list):
        return []

    is_mark = "markPrice" in stream
    out: List[RealtimeTickerPoint] = []
    for item in data:
        if not isinstance(item, dict):
            continue
        raw_sym = str(item.get("s") or "").strip()
        if not raw_sym or not raw_sym.endswith("USDT"):
            continue
        symbol = normalize_exchange_symbol(raw_sym)
        if tracked_symbols and symbol not in tracked_symbols:
            continue

        ts = _from_ms(item.get("E"))
        try:
            if is_mark:
                mark_p = float(item.get("p") or 0.0)
                if mark_p <= 0.0:
                    continue
                fr_raw = item.get("r")
                fr = float(fr_raw) if fr_raw is not None and str(fr_raw) != "" else None
                out.append(
                    RealtimeTickerPoint(
                        exchange="binance",
                        symbol=symbol,
                        last_price=0.0,  # merge preserves existing last_price
                        mark_price=mark_p,
                        funding_rate_8h=fr,
                        updated_at=ts,
                    )
                )
            else:
                last_p = float(item.get("c") or 0.0)
                if last_p <= 0.0:
                    continue
                vol_q = float(item.get("q") or 0.0)
                out.append(
                    RealtimeTickerPoint(
                        exchange="binance",
                        symbol=symbol,
                        last_price=last_p,
                        volume_24h_usd=vol_q if vol_q > 0.0 else None,
                        updated_at=ts,
                    )
                )
        except (TypeError, ValueError):
            continue
    return out


def parse_bybit_ticker_message(payload: Any) -> Optional[RealtimeTickerPoint]:
    """Parse Bybit V5 public linear `tickers.<SYM>` WebSocket update."""
    if not isinstance(payload, dict):
        return None
    data = payload.get("data")
    if not isinstance(data, dict):
        return None
    raw_sym = str(data.get("symbol") or "").strip()
    if not raw_sym:
        return None
    try:
        last_p = float(data.get("lastPrice") or 0.0)
        mark_raw = data.get("markPrice")
        mark_p = float(mark_raw) if mark_raw not in (None, "") else None
        fr_raw = data.get("fundingRate")
        fr = float(fr_raw) if fr_raw not in (None, "") else None
        vol_raw = data.get("turnover24h")
        vol_usd = float(vol_raw) if vol_raw not in (None, "") else None
    except (TypeError, ValueError):
        return None
    if last_p <= 0.0 and (mark_p is None or mark_p <= 0.0):
        return None
    return RealtimeTickerPoint(
        exchange="bybit",
        symbol=normalize_exchange_symbol(raw_sym),
        last_price=last_p,
        mark_price=mark_p,
        funding_rate_8h=fr,
        volume_24h_usd=vol_usd,
        updated_at=_from_ms(payload.get("ts")),
    )


class RealtimeMarketStream:
    """Resilient zero-key sub-second WebSocket hub for Liquidations + Live Tickers."""

    def __init__(
        self,
        tracked_symbols: Optional[Iterable[str]] = None,
        max_window_seconds: int = 300,
        max_liq_events: int = 5000,
        tick_callback_interval_seconds: float = 1.0,
        on_tick_batch: Optional[TickBatchCallback] = None,
        on_large_liquidation: Optional[LiquidationCallback] = None,
        large_liquidation_usd: float = 500_000.0,
    ) -> None:
        self.closed_bars = {}
        self._last_trade_ids = {}
        self._closed_queue = None
        self._tracked_symbols: Set[str] = {
            normalize_exchange_symbol(s) for s in (tracked_symbols or []) if str(s).strip()
        }
        self.max_window_seconds = max(60, max_window_seconds)
        self.max_liq_events = max(500, max_liq_events)
        self.tick_callback_interval_seconds = max(0.25, tick_callback_interval_seconds)
        self._on_tick_batch = on_tick_batch
        self._on_large_liquidation = on_large_liquidation
        self.large_liquidation_usd = large_liquidation_usd

        self._liq_events: Deque[LiquidationEvent] = deque()
        self._tickers: Dict[str, RealtimeTickerPoint] = {}
        self._dirty_tickers: Dict[str, RealtimeTickerPoint] = {}
        self.minute_delta = {}
        self.delta_start = {}
        self._trades_by_symbol: Dict[str, Deque[Tuple[float, float]]] = {}
        self._whales_global: Deque[WhaleSweepEvent] = deque(maxlen=150)
        self._whales_by_symbol: Dict[str, Deque[WhaleSweepEvent]] = {}
        self._active_sweeps: Dict[str, Dict[str, Any]] = {}
        self._sweep_seq: int = 0
        self.sweep_window_seconds: float = 0.35
        self.whale_tape_ttl_seconds: float = 900.0

        self._running: bool = False
        self._connected_liq: bool = False
        self._connected_ticker: bool = False
        self._connected_cvd: bool = False
        self._ticker_exchange: str = "binance"
        self._cvd_exchange: str = "binance"
        self._liq_exchange: str = "binance"
        self._symbols_version: int = 0
        self.max_cvd_symbols: int = 36
        self._cvd_subscribed_symbols: Set[str] = set()
        self._total_liq_events: int = 0
        self._total_ticker_updates: int = 0
        self._total_agg_trades: int = 0
        self._reconnect_count: int = 0
        self._last_liq_at: Optional[datetime] = None
        self._last_ticker_at: Optional[datetime] = None

        self._liq_task: Optional[asyncio.Task[None]] = None
        self._ticker_task: Optional[asyncio.Task[None]] = None
        self._cvd_task: Optional[asyncio.Task[None]] = None
        self._flush_task: Optional[asyncio.Task[None]] = None

    @staticmethod
    async def _send_bybit_subscribe(ws: Any, topics: List[str], batch_size: int = 10) -> None:
        """Bybit V5 public WS limits each subscribe frame to <=10 topics; chunk cleanly."""
        step = max(1, min(10, int(batch_size)))
        for idx in range(0, len(topics), step):
            chunk = topics[idx : idx + step]
            if chunk:
                await ws.send(json.dumps({"op": "subscribe", "args": chunk}))

    def set_tracked_symbols(self, symbols: Iterable[str]) -> bool:
        """Update tracked universe & trigger hot re-subscription on CVD/Bybit streams if changed."""
        normalized = {normalize_exchange_symbol(s) for s in symbols if str(s).strip()}
        if normalized == self._tracked_symbols:
            return False
        self._tracked_symbols = normalized
        self._symbols_version += 1
        if self._running and self._liq_task is None and self._cvd_task is None and self._tracked_symbols:
            try:
                self._cvd_task = asyncio.create_task(self._agg_trade_loop(), name="realtime-cvd-aggtrade-ws")
            except RuntimeError:
                pass
        return True

    def ingest_liquidation_event(self, event: LiquidationEvent) -> None:
        """Record a liquidation event and prune expired entries (thread/test safe)."""
        self._liq_events.append(event)
        self._total_liq_events += 1
        self._last_liq_at = _ensure_utc(event.timestamp)
        self._prune_liquidations(now=self._last_liq_at)

    def _prune_liquidations(self, now: Optional[datetime] = None) -> None:
        ref = _ensure_utc(now) if now is not None else _utc_now()
        cutoff = ref - timedelta(seconds=self.max_window_seconds)
        while self._liq_events and _ensure_utc(self._liq_events[0].timestamp) < cutoff:
            self._liq_events.popleft()
        while len(self._liq_events) > self.max_liq_events:
            self._liq_events.popleft()

    def ingest_ticker(self, update: RealtimeTickerPoint) -> RealtimeTickerPoint:
        """Merge partial ticker/markPrice update into canonical live ticker cache."""
        sym = normalize_exchange_symbol(update.symbol)
        prev = self._tickers.get(sym)
        if prev is None:
            merged = update.model_copy(
                update={
                    "symbol": sym,
                    "last_price": update.last_price if update.last_price > 0.0 else (update.mark_price or 0.0),
                }
            )
        else:
            merged = prev.model_copy(
                update={
                    "exchange": update.exchange,
                    "last_price": update.last_price if update.last_price > 0.0 else prev.last_price,
                    "mark_price": update.mark_price if update.mark_price is not None else prev.mark_price,
                    "funding_rate_8h": (
                        update.funding_rate_8h
                        if update.funding_rate_8h is not None
                        else prev.funding_rate_8h
                    ),
                    "volume_24h_usd": (
                        update.volume_24h_usd
                        if update.volume_24h_usd is not None
                        else prev.volume_24h_usd
                    ),
                    "updated_at": update.updated_at,
                }
            )
        self._tickers[sym] = merged
        self._dirty_tickers[sym] = merged
        self._total_ticker_updates += 1
        self._last_ticker_at = _ensure_utc(merged.updated_at)
        return merged

    def _classify_whale_tier(self, symbol: str, total_usd: float, fills_count: int) -> str:
        is_mega = total_usd >= mega_whale_threshold_usd(symbol)
        is_sweep = fills_count >= 2
        if is_mega and is_sweep:
            return "MEGA_SWEEP"
        if is_mega:
            return "MEGA"
        if is_sweep:
            return "SWEEP"
        return "WHALE"

    def _upsert_whale_sweep(self, sym: str, sweep_ev: WhaleSweepEvent) -> None:
        """Insert or update an in-progress institutional sweep in-place (zero duplicate spam, <50ms latency)."""
        wdq = self._whales_by_symbol.get(sym)
        if wdq is None:
            wdq = deque(maxlen=45)
            self._whales_by_symbol[sym] = wdq

        updated_sym = False
        for idx in range(len(wdq) - 1, max(-1, len(wdq) - 6), -1):
            if wdq[idx].sweep_id == sweep_ev.sweep_id:
                wdq[idx] = sweep_ev
                updated_sym = True
                break
        if not updated_sym:
            wdq.append(sweep_ev)

        updated_glob = False
        for idx in range(len(self._whales_global) - 1, max(-1, len(self._whales_global) - 12), -1):
            if self._whales_global[idx].sweep_id == sweep_ev.sweep_id:
                self._whales_global[idx] = sweep_ev
                updated_glob = True
                break
        if not updated_glob:
            self._whales_global.append(sweep_ev)

    def ingest_trade(self, event: AggTradeEvent) -> None:
        """Record aggressive trade into 180s CVD ring buffer & aggregate 350ms same-side institutional sweeps."""
        sym = normalize_exchange_symbol(event.symbol)
        ev_dt = _ensure_utc(event.timestamp)
        ts_sec = ev_dt.timestamp()
        signed_usd = event.notional_usd if event.is_buy_aggressor else -event.notional_usd
        dq = self._trades_by_symbol.get(sym)
        if dq is None:
            dq = deque()
            self._trades_by_symbol[sym] = dq
        minute = int(ts_sec//60)*60
        first = self.delta_start.setdefault(sym,minute)
        buckets = self.minute_delta.setdefault(sym,{})
        if minute > first:
            buckets[minute] = buckets.get(minute,0.) + signed_usd
        if len(buckets)>600:
            buckets.pop(min(buckets))
        dq.append((ts_sec, signed_usd))
        self._total_agg_trades += 1
        cutoff = ts_sec - 185.0
        while dq and dq[0][0] < cutoff:
            dq.popleft()
        while len(dq) > 4000:
            dq.popleft()

        # Institutional 350ms Sweep Aggregator: merges split market-order fills in the same direction
        acc = self._active_sweeps.get(sym)
        if (
            acc is not None
            and acc["is_buy"] == event.is_buy_aggressor
            and 0.0 <= (ts_sec - float(acc["last_ts"])) <= self.sweep_window_seconds
        ):
            acc["total_usd"] = float(acc["total_usd"]) + event.notional_usd
            acc["fills_count"] = int(acc["fills_count"]) + 1
            acc["end_price"] = event.price
            acc["last_ts"] = ts_sec
            acc["last_dt"] = ev_dt
        else:
            self._sweep_seq += 1
            acc = {
                "sweep_id": f"swp_{self._sweep_seq}",
                "exchange": event.exchange,
                "is_buy": event.is_buy_aggressor,
                "start_price": event.price,
                "end_price": event.price,
                "total_usd": event.notional_usd,
                "fills_count": 1,
                "last_ts": ts_sec,
                "last_dt": ev_dt,
            }
            self._active_sweeps[sym] = acc

        thresh = whale_trade_threshold_usd(sym)
        tot_usd = float(acc["total_usd"])
        if tot_usd >= thresh:
            s_px = float(acc["start_price"])
            e_px = float(acc["end_price"])
            impact_bps = round(((e_px - s_px) / s_px) * 10_000.0, 2) if s_px > 0.0 else 0.0
            fills_n = int(acc["fills_count"])
            sw_ev = WhaleSweepEvent(
                sweep_id=str(acc["sweep_id"]),
                exchange=str(acc["exchange"]),
                symbol=sym,
                is_buy_aggressor=bool(acc["is_buy"]),
                price=e_px,
                start_price=s_px,
                notional_usd=round(tot_usd, 2),
                fills_count=fills_n,
                impact_bps=impact_bps,
                tier=self._classify_whale_tier(sym, tot_usd, fills_n),
                timestamp=acc["last_dt"],
            )
            self._upsert_whale_sweep(sym, sw_ev)

    def get_orderflow_snapshot(
        self,
        symbol: str,
        limit_symbol: int = 12,
        limit_global: int = 18,
        now: Optional[datetime] = None,
    ) -> Dict[str, Any]:
        """Return live Orderflow tape (CVD, 350ms Institutional Whale Sweeps with live age, and Liquidations)."""
        ref = _ensure_utc(now) if now is not None else _utc_now()
        ref_sec = ref.timestamp()
        norm_sym = normalize_exchange_symbol(symbol)
        cvd = self.get_cvd_snapshot(norm_sym, now=ref)

        cutoff_60s = ref_sec - 60.0
        cutoff_ttl = ref_sec - self.whale_tape_ttl_seconds
        sym_whales_dq = self._whales_by_symbol.get(norm_sym) or deque()
        whale_buy_60s = 0.0
        whale_sell_60s = 0.0
        whale_cnt_60s = 0
        whale_sweeps_60s = 0
        for ev in sym_whales_dq:
            if _ensure_utc(ev.timestamp).timestamp() >= cutoff_60s:
                whale_cnt_60s += 1
                if ev.fills_count >= 2:
                    whale_sweeps_60s += 1
                if ev.is_buy_aggressor:
                    whale_buy_60s += ev.notional_usd
                else:
                    whale_sell_60s += ev.notional_usd

        def _fmt_whale(ev: WhaleSweepEvent) -> Dict[str, Any]:
            ev_ts = _ensure_utc(ev.timestamp)
            age_s = max(0, int(round(ref_sec - ev_ts.timestamp())))
            return {
                "sweep_id": ev.sweep_id,
                "symbol": ev.symbol,
                "side": "BUY" if ev.is_buy_aggressor else "SELL",
                "price": ev.price,
                "start_price": ev.start_price or ev.price,
                "notional_usd": round(ev.notional_usd, 0),
                "fills_count": int(ev.fills_count),
                "impact_bps": round(float(ev.impact_bps), 2),
                "tier": ev.tier,
                "age_seconds": age_s,
                "exchange": ev.exchange,
                "timestamp": ev_ts.isoformat(),
            }

        fresh_sym_whales = [
            ev for ev in list(sym_whales_dq) if _ensure_utc(ev.timestamp).timestamp() >= cutoff_ttl
        ]
        fresh_global_whales = [
            ev for ev in list(self._whales_global) if _ensure_utc(ev.timestamp).timestamp() >= cutoff_ttl
        ]
        symbol_whales = [_fmt_whale(ev) for ev in fresh_sym_whales[-max(1, limit_symbol) :][::-1]]
        global_whales = [_fmt_whale(ev) for ev in fresh_global_whales[-max(1, limit_global) :][::-1]]

        self._prune_liquidations(now=ref)
        recent_liqs = [
            {
                "symbol": ev.symbol,
                "liquidated_side": ev.liquidated_side,
                "price": ev.price,
                "notional_usd": round(ev.notional_usd, 0),
                "age_seconds": max(0, int(round(ref_sec - _ensure_utc(ev.timestamp).timestamp()))),
                "exchange": ev.exchange,
                "timestamp": _ensure_utc(ev.timestamp).isoformat(),
            }
            for ev in list(self._liq_events)[-100:][::-1]
        ]

        return {
            "symbol": norm_sym,
            "connected_cvd": self._connected_cvd,
            "connected_liquidation": self._connected_liq,
            "cvd_exchange": self._cvd_exchange,
            "liq_exchange": self._liq_exchange,
            "tracked_symbols_count": len(self._tracked_symbols),
            "cvd_subscribed_count": len(self._cvd_subscribed_symbols) or min(len(self._tracked_symbols), self.max_cvd_symbols),
            "symbol_tracked_for_cvd": (
                norm_sym in self._cvd_subscribed_symbols
                if self._cvd_subscribed_symbols
                else norm_sym in self._tracked_symbols
            ),
            "cvd_60s_usd": cvd["cvd_60s_usd"],
            "cvd_3m_usd": cvd["cvd_3m_usd"],
            "buy_ratio_60s": cvd["buy_ratio_60s"],
            "trade_count_60s": cvd["trade_count_60s"],
            "whale_threshold_usd": whale_trade_threshold_usd(norm_sym),
            "mega_whale_threshold_usd": mega_whale_threshold_usd(norm_sym),
            "whale_buy_60s_usd": round(whale_buy_60s, 0),
            "whale_sell_60s_usd": round(whale_sell_60s, 0),
            "whale_net_60s_usd": round(whale_buy_60s - whale_sell_60s, 0),
            "whale_count_60s": whale_cnt_60s,
            "whale_sweeps_60s": whale_sweeps_60s,
            "symbol_whales": symbol_whales,
            "global_whales": global_whales,
            "symbol_liq_60s_usd": self.get_liquidation_burst(norm_sym, window_seconds=60, now=ref),
            "global_liq_60s_usd": self.get_global_liquidation_burst(window_seconds=60, now=ref),
            "recent_liquidations": recent_liqs,
        }

    def get_cvd_snapshot(
        self,
        symbol: str,
        now: Optional[datetime] = None,
    ) -> Dict[str, float]:
        """Compute rolling 60s & 3m Cumulative Volume Delta (Buy - Sell USD) & buy ratio."""
        norm_sym = normalize_exchange_symbol(symbol)
        dq = self._trades_by_symbol.get(norm_sym)
        if not dq:
            return {"cvd_60s_usd": 0.0, "cvd_3m_usd": 0.0, "buy_ratio_60s": 0.5, "trade_count_60s": 0}
        ref_sec = (_ensure_utc(now) if now is not None else _utc_now()).timestamp()
        cutoff_3m = ref_sec - 180.0
        cutoff_60s = ref_sec - 60.0
        while dq and dq[0][0] < cutoff_3m:
            dq.popleft()

        cvd_3m = 0.0
        cvd_60s = 0.0
        buy_60s = 0.0
        sell_60s = 0.0
        cnt_60s = 0
        for t_sec, s_usd in dq:
            cvd_3m += s_usd
            if t_sec >= cutoff_60s:
                cvd_60s += s_usd
                cnt_60s += 1
                if s_usd >= 0.0:
                    buy_60s += s_usd
                else:
                    sell_60s += -s_usd
        tot_60s = buy_60s + sell_60s
        buy_ratio = (buy_60s / tot_60s) if tot_60s > 0.0 else 0.5
        return {
            "cvd_60s_usd": round(cvd_60s, 2),
            "cvd_3m_usd": round(cvd_3m, 2),
            "buy_ratio_60s": round(buy_ratio, 4),
            "trade_count_60s": cnt_60s,
        }

    def get_liquidation_burst(
        self,
        symbol: str,
        window_seconds: int = 60,
        liquidated_side: Optional[str] = None,
        now: Optional[datetime] = None,
    ) -> float:
        """Return total USD liquidated for `symbol` over the trailing `window_seconds`."""
        ref = _ensure_utc(now) if now is not None else _utc_now()
        self._prune_liquidations(now=ref)
        cutoff = ref - timedelta(seconds=max(5, window_seconds))
        norm_sym = normalize_exchange_symbol(symbol)
        side_filter = liquidated_side.upper().strip() if liquidated_side else None

        total = 0.0
        for ev in self._liq_events:
            if _ensure_utc(ev.timestamp) < cutoff:
                continue
            if ev.symbol != norm_sym:
                continue
            if side_filter is not None and ev.liquidated_side != side_filter:
                continue
            total += ev.notional_usd
        return round(total, 2)

    def get_aligned_liquidation_burst_for_sniper(
        self,
        symbol: str,
        sniper_side: str,
        window_seconds: int = 60,
        now: Optional[datetime] = None,
    ) -> float:
        """Return forced-liquidation USD that confirms exhaustion for a Sniper reversal entry.

        - For a LONG rebound: returns USD of LONG liquidations (forced selling flushed weak longs).
        - For a SHORT fade:   returns USD of SHORT liquidations (forced buying squeezed weak shorts).
        """
        target_liq_side = "LONG" if sniper_side.upper().strip() == "LONG" else "SHORT"
        return self.get_liquidation_burst(
            symbol=symbol,
            window_seconds=window_seconds,
            liquidated_side=target_liq_side,
            now=now,
        )

    def get_global_liquidation_burst(
        self,
        window_seconds: int = 60,
        now: Optional[datetime] = None,
    ) -> float:
        ref = _ensure_utc(now) if now is not None else _utc_now()
        self._prune_liquidations(now=ref)
        cutoff = ref - timedelta(seconds=max(5, window_seconds))
        return round(
            sum(ev.notional_usd for ev in self._liq_events if _ensure_utc(ev.timestamp) >= cutoff),
            2,
        )

    def get_live_price(self, symbol: str, max_age_seconds: float = 15.0, now: Optional[datetime] = None) -> Optional[float]:
        """Return sub-second live price if fresh within `max_age_seconds`, else None."""
        t = self.get_live_ticker(symbol, max_age_seconds=max_age_seconds, now=now)
        if t is None:
            return None
        return t.last_price if t.last_price > 0.0 else t.mark_price

    def get_live_ticker(
        self,
        symbol: str,
        max_age_seconds: float = 15.0,
        now: Optional[datetime] = None,
    ) -> Optional[RealtimeTickerPoint]:
        norm_sym = normalize_exchange_symbol(symbol)
        t = self._tickers.get(norm_sym)
        if t is None:
            return None
        ref = _ensure_utc(now) if now is not None else _utc_now()
        if (ref - _ensure_utc(t.updated_at)).total_seconds() > max_age_seconds:
            return None
        return t

    def get_all_live_tickers(
        self,
        max_age_seconds: float = 15.0,
        now: Optional[datetime] = None,
    ) -> Dict[str, RealtimeTickerPoint]:
        ref = _ensure_utc(now) if now is not None else _utc_now()
        out: Dict[str, RealtimeTickerPoint] = {}
        for sym, t in self._tickers.items():
            if (ref - _ensure_utc(t.updated_at)).total_seconds() <= max_age_seconds:
                out[sym] = t
        return out

    def status(self, now: Optional[datetime] = None) -> RealtimeStreamStatus:
        ref = _ensure_utc(now) if now is not None else _utc_now()
        self._prune_liquidations(now=ref)
        cutoff = ref - timedelta(seconds=60)
        by_sym: Dict[str, float] = {}
        total_60s = 0.0
        for ev in self._liq_events:
            if _ensure_utc(ev.timestamp) >= cutoff:
                total_60s += ev.notional_usd
                by_sym[ev.symbol] = by_sym.get(ev.symbol, 0.0) + ev.notional_usd
        top_syms = dict(
            sorted(((k, round(v, 2)) for k, v in by_sym.items()), key=lambda kv: kv[1], reverse=True)[:8]
        )
        return RealtimeStreamStatus(
            running=self._running,
            connected_liquidation=self._connected_liq,
            connected_ticker=self._connected_ticker,
            connected_cvd=self._connected_cvd,
            ticker_exchange=self._ticker_exchange,
            cvd_exchange=self._cvd_exchange,
            liq_exchange=self._liq_exchange,
            tracked_symbols_count=len(self._tracked_symbols),
            cvd_subscribed_count=len(self._cvd_subscribed_symbols),
            total_liq_events=self._total_liq_events,
            total_ticker_updates=self._total_ticker_updates,
            total_agg_trades=self._total_agg_trades,
            reconnect_count=self._reconnect_count,
            last_liq_at=self._last_liq_at,
            last_ticker_at=self._last_ticker_at,
            global_60s_liq_usd=round(total_60s, 2),
            top_60s_liq_by_symbol=top_syms,
        )

    async def start(self) -> None:
        """Start background auto-reconnecting WebSocket tasks."""
        if self._running:
            return
        self._running = True
        self._liq_task = asyncio.create_task(self._combined_market(), name="binance-market")
        if self._on_tick_batch is not None:
            self._flush_task = asyncio.create_task(self._tick_flush_loop(), name="realtime-tick-flush")

    async def stop(self) -> None:
        """Gracefully cancel all background WebSocket tasks."""
        self._running = False
        self._connected_liq = False
        self._connected_ticker = False
        self._connected_cvd = False
        tasks = [t for t in (self._liq_task, self._ticker_task, self._cvd_task, self._flush_task) if t is not None]
        for t in tasks:
            t.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        self._liq_task = None
        self._ticker_task = None
        self._cvd_task = None
        self._flush_task = None

    async def _tick_flush_loop(self) -> None:
        """Deliver throttled sub-second ticker batches to downstream WebSocket clients."""
        while self._running:
            try:
                await asyncio.sleep(self.tick_callback_interval_seconds)
                if self._dirty_tickers and self._on_tick_batch is not None:
                    batch = dict(self._dirty_tickers)
                    self._dirty_tickers.clear()
                    await self._on_tick_batch(batch)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.debug("Tick batch callback error: %s", exc)

    @property
    def closed_queue(self):
        if self._closed_queue is None:
            self._closed_queue = asyncio.Queue(maxsize=256)
        return self._closed_queue

    async def _market_message(self, msg):
        from binhphap.core.domain import Candle
        data = msg.get("data", {})
        if isinstance(data, list):
            if msg.get("stream") not in ("!miniTicker@arr", "!markPrice@arr@1s"):
                return
            now_ms = _utc_now().timestamp() * 1000
            msg = dict(msg, data=[item for item in data if isinstance(item, dict)
                       and str(item.get("st", "1")) == "1" and isinstance(item.get("E"), (int, float))
                       and -1000 <= now_ms-item["E"] <= 15000])
            for point in parse_binance_ticker_stream_message(msg,self._tracked_symbols or None):
                prev = self._tickers.get(point.symbol)
                if (prev is None or point.updated_at >= prev.updated_at) and all(
                    v is None or math.isfinite(v) for v in (point.mark_price, point.last_price, point.funding_rate_8h)
                ):
                    self.ingest_ticker(point)
            return
        if not isinstance(data, dict) or str(data.get("st","1")) != "1":
            return
        if data.get("e")=="kline":
            k = data["k"]
            interval = {"1m":60000,"3m":180000,"5m":300000,"1h":3600000}.get(k.get("i"))
            if (k.get("x") is not True or not interval or k["t"] % interval
                    or k.get("s", data["s"]) != data["s"]
                    or k.get("T", k["t"] + interval - 1) != k["t"] + interval - 1
                    or k["t"] + interval > _utc_now().timestamp()*1000 + 1000):
                return
            sym = normalize_exchange_symbol(data["s"])
            bar = Candle(timestamp=datetime.fromtimestamp(k["t"]/1000,timezone.utc),
                         open=float(k["o"]),high=float(k["h"]),low=float(k["l"]),
                         close=float(k["c"]),volume=float(k["v"]))
            if (not all(math.isfinite(v) for v in (bar.open,bar.high,bar.low,bar.close,bar.volume))
                    or bar.low > min(bar.open,bar.close) or bar.high < max(bar.open,bar.close)):
                return
            series = self.closed_bars.setdefault((sym,k["i"]),deque(maxlen=600))
            if not series or series[-1].timestamp<bar.timestamp:
                series.append(bar)
                if k["i"]=="1m" and not self.closed_queue.full():
                    self.closed_queue.put_nowait((sym,k["t"]/1000+60))
        elif data.get("e")=="aggTrade":
            trade = parse_binance_agg_trade(data)
            if (trade and isinstance(data.get("m"),bool) and isinstance(data.get("T"),int)
                    and -1 <= (_utc_now()-trade.timestamp).total_seconds() <= 60
                    and math.isfinite(trade.notional_usd)):
                ident = data.get("a")
                if isinstance(ident,int):
                    if ident <= self._last_trade_ids.get(trade.symbol,-1):
                        return
                    self._last_trade_ids[trade.symbol] = ident
                self.ingest_trade(trade)
        elif data.get("e")=="forceOrder":
            ev = parse_binance_force_order(data)
            if (ev and isinstance(data["o"].get("T"),int) and math.isfinite(ev.notional_usd)
                    and -1 <= (_utc_now()-ev.timestamp).total_seconds() <= 60):
                self.ingest_liquidation_event(ev)
                if self._on_large_liquidation and ev.notional_usd>=self.large_liquidation_usd:
                    await self._on_large_liquidation(ev)

    async def _combined_market(self):
        import websockets
        backoff = 1
        while self._running:
            version = self._symbols_version
            symbols = sorted(self._tracked_symbols | {"BTC/USDT"})
            streams = ["!forceOrder@arr","!miniTicker@arr","!markPrice@arr@1s"]
            streams.extend(canonical_to_raw_usdt(sym).lower()+"@"+topic for sym in symbols
                           for topic in ("aggTrade","kline_1m","kline_3m","kline_5m","kline_1h"))
            try:
                async with websockets.connect("wss://fstream.binance.com/market/stream",open_timeout=8,
                                              close_timeout=4,max_size=2**23) as ws:
                    await ws.send(json.dumps(dict(method="SUBSCRIBE",params=streams,id=1)))
                    ack_by = asyncio.get_running_loop().time()+10
                    deadline = asyncio.get_running_loop().time()+23*3600+50*60
                    while self._running and version==self._symbols_version and asyncio.get_running_loop().time()<deadline:
                        timeout = 30 if self._connected_cvd else ack_by - asyncio.get_running_loop().time()
                        if timeout <= 0:
                            raise asyncio.TimeoutError
                        raw = await asyncio.wait_for(ws.recv(), timeout)
                        try:
                            msg = json.loads(raw)
                        except (ValueError,TypeError):
                            continue
                        if not isinstance(msg,dict):
                            continue
                        if "code" in msg or "error" in msg:
                            raise ValueError("Subscription rejected")
                        if msg.get("id")==1:
                            if msg.get("result", False) is not None:
                                raise ValueError("Invalid subscription acknowledgement")
                            self._connected_liq = self._connected_cvd = self._connected_ticker = True
                            self._liq_exchange = self._cvd_exchange = self._ticker_exchange = "binance"
                            self._cvd_subscribed_symbols = set(symbols)
                            backoff = 1
                        elif "data" in msg and self._connected_cvd:
                            try:
                                await self._market_message(msg)
                            except (KeyError,TypeError,ValueError,OverflowError,AttributeError):
                                logger.debug("Ignoring malformed Binance frame")
            except Exception as exc:
                logger.warning("Market stream reconnect: %s",type(exc).__name__)
            finally:
                self._connected_liq = self._connected_cvd = self._connected_ticker = False
                self._cvd_subscribed_symbols.clear()
                self._trades_by_symbol.clear()
                self.minute_delta.clear()
                self.delta_start.clear()
            if self._running:
                await asyncio.sleep(backoff)
            backoff = min(backoff*2,30)

    async def _liquidation_loop(self) -> None:
        """Auto-reconnecting Liquidation WS (Binance `!forceOrder@arr` primary, Bybit `allLiquidation` fallback)."""
        backoff = 1.0
        consecutive_binance_failures = 0

        async def _dispatch_liq(ev: LiquidationEvent) -> None:
            self.ingest_liquidation_event(ev)
            if self._on_large_liquidation is not None and ev.notional_usd >= self.large_liquidation_usd:
                try:
                    await self._on_large_liquidation(ev)
                except Exception as cb_exc:
                    logger.debug("Large liquidation callback skipped: %s", cb_exc)

        while self._running:
            use_bybit = consecutive_binance_failures >= 2 and bool(self._tracked_symbols)
            resubscribe_requested = False
            try:
                import websockets  # type: ignore[import-not-found]

                if not use_bybit:
                    self._liq_exchange = "binance"
                    async with websockets.connect(
                        BINANCE_LIQUIDATION_WS_URL,
                        ping_interval=20,
                        ping_timeout=20,
                        open_timeout=8,
                        close_timeout=4,
                        max_size=2**21,
                    ) as ws:
                        self._connected_liq = True
                        backoff = 1.0
                        consecutive_binance_failures = 0
                        logger.info("Connected real-time Liquidation WebSocket (Binance !forceOrder@arr)")
                        async for raw in ws:
                            if not self._running:
                                break
                            try:
                                msg = json.loads(raw)
                            except Exception:
                                continue
                            ev = parse_binance_force_order(msg)
                            if ev is not None:
                                await _dispatch_liq(ev)
                else:
                    self._liq_exchange = "bybit"
                    active_ver = self._symbols_version
                    syms = sorted(self._tracked_symbols)[: self.max_cvd_symbols]
                    async with websockets.connect(
                        BYBIT_PUBLIC_LINEAR_WS_URL,
                        ping_interval=20,
                        ping_timeout=20,
                        open_timeout=8,
                        close_timeout=4,
                        max_size=2**21,
                    ) as ws:
                        self._connected_liq = True
                        backoff = 1.0
                        args = [f"allLiquidation.{canonical_to_raw_usdt(s)}" for s in syms]
                        await self._send_bybit_subscribe(ws, args, batch_size=10)
                        logger.info("Connected real-time Liquidation WS fallback (Bybit Linear, %d pairs)", len(args))
                        while self._running:
                            if self._symbols_version != active_ver:
                                resubscribe_requested = True
                                break
                            try:
                                raw = await asyncio.wait_for(ws.recv(), timeout=5.0)
                            except asyncio.TimeoutError:
                                continue
                            try:
                                msg = json.loads(raw)
                            except Exception:
                                continue
                            for ev in parse_bybit_liquidation(msg):
                                await _dispatch_liq(ev)
            except asyncio.CancelledError:
                self._connected_liq = False
                raise
            except Exception as exc:
                self._connected_liq = False
                self._reconnect_count += 1
                if not use_bybit:
                    consecutive_binance_failures += 1
                else:
                    consecutive_binance_failures = 0
                logger.debug("Liquidation WS (%s) reconnect in %.1fs: %s", self._liq_exchange, backoff, exc)
                await asyncio.sleep(backoff)
                backoff = min(30.0, backoff * 2.0)
                continue
            if resubscribe_requested:
                await asyncio.sleep(0.15)

    async def _ticker_loop(self) -> None:
        """Auto-reconnecting 1-second Ticker & Funding WS (Binance primary, Bybit fallback)."""
        backoff = 1.0
        consecutive_binance_failures = 0

        while self._running:
            use_bybit = consecutive_binance_failures >= 2 and bool(self._tracked_symbols)
            resubscribe_requested = False
            try:
                import websockets  # type: ignore[import-not-found]

                if not use_bybit:
                    self._ticker_exchange = "binance"
                    async with websockets.connect(
                        BINANCE_TICKER_COMBINED_WS_URL,
                        ping_interval=20,
                        ping_timeout=20,
                        open_timeout=8,
                        close_timeout=4,
                        max_size=2**23,
                    ) as ws:
                        self._connected_ticker = True
                        backoff = 1.0
                        consecutive_binance_failures = 0
                        logger.info("Connected 1s Realtime Ticker & Funding WS (Binance Futures)")
                        async for raw in ws:
                            if not self._running:
                                break
                            try:
                                msg = json.loads(raw)
                            except Exception:
                                continue
                            updates = parse_binance_ticker_stream_message(
                                msg,
                                tracked_symbols=self._tracked_symbols or None,
                            )
                            for upd in updates:
                                self.ingest_ticker(upd)
                else:
                    self._ticker_exchange = "bybit"
                    active_ver = self._symbols_version
                    syms = sorted(self._tracked_symbols)[: self.max_cvd_symbols]
                    async with websockets.connect(
                        BYBIT_PUBLIC_LINEAR_WS_URL,
                        ping_interval=20,
                        ping_timeout=20,
                        open_timeout=8,
                        close_timeout=4,
                        max_size=2**21,
                    ) as ws:
                        self._connected_ticker = True
                        backoff = 1.0
                        args = [f"tickers.{canonical_to_raw_usdt(s)}" for s in syms]
                        await self._send_bybit_subscribe(ws, args, batch_size=10)
                        logger.info("Connected 1s Realtime Ticker WS fallback (Bybit Linear, %d pairs)", len(args))
                        while self._running:
                            if self._symbols_version != active_ver:
                                resubscribe_requested = True
                                break
                            try:
                                raw = await asyncio.wait_for(ws.recv(), timeout=5.0)
                            except asyncio.TimeoutError:
                                continue
                            try:
                                msg = json.loads(raw)
                            except Exception:
                                continue
                            upd = parse_bybit_ticker_message(msg)
                            if upd is not None:
                                self.ingest_ticker(upd)
            except asyncio.CancelledError:
                self._connected_ticker = False
                raise
            except Exception as exc:
                self._connected_ticker = False
                self._reconnect_count += 1
                if not use_bybit:
                    consecutive_binance_failures += 1
                else:
                    consecutive_binance_failures = 0  # retry Binance next cycle
                logger.debug("Ticker WS (%s) reconnect in %.1fs: %s", self._ticker_exchange, backoff, exc)
                await asyncio.sleep(backoff)
                backoff = min(30.0, backoff * 2.0)
                continue
            if resubscribe_requested:
                await asyncio.sleep(0.15)

    async def _agg_trade_loop(self) -> None:
        """Auto-reconnecting public aggTrade WS for real-time CVD (up to 36 pairs + hot re-subscribe on universe change)."""
        backoff = 1.0
        consecutive_binance_failures = 0

        while self._running:
            active_ver = self._symbols_version
            syms = sorted(self._tracked_symbols)[: self.max_cvd_symbols]
            if not syms:
                self._cvd_subscribed_symbols = set()
                await asyncio.sleep(5.0)
                continue
            use_bybit = consecutive_binance_failures >= 2
            resubscribe_requested = False
            try:
                import websockets  # type: ignore[import-not-found]

                if not use_bybit:
                    self._cvd_exchange = "binance"
                    streams = "/".join(f"{canonical_to_raw_usdt(s).lower()}@aggTrade" for s in syms)
                    url = f"wss://fstream.binance.com/stream?streams={streams}"
                    async with websockets.connect(
                        url,
                        ping_interval=20,
                        ping_timeout=20,
                        open_timeout=8,
                        close_timeout=4,
                        max_size=2**22,
                    ) as ws:
                        self._connected_cvd = True
                        self._cvd_subscribed_symbols = set(syms)
                        backoff = 1.0
                        consecutive_binance_failures = 0
                        logger.info("Connected real-time CVD aggTrade WS (Binance Futures, %d pairs)", len(syms))
                        while self._running:
                            if self._symbols_version != active_ver:
                                resubscribe_requested = True
                                logger.info(
                                    "CVD aggTrade WS hot-reloading universe (v%d -> v%d, %d pairs)",
                                    active_ver,
                                    self._symbols_version,
                                    len(self._tracked_symbols),
                                )
                                break
                            try:
                                raw = await asyncio.wait_for(ws.recv(), timeout=5.0)
                            except asyncio.TimeoutError:
                                continue
                            try:
                                msg = json.loads(raw)
                            except Exception:
                                continue
                            ev = parse_binance_agg_trade(msg)
                            if ev is not None:
                                self.ingest_trade(ev)
                else:
                    self._cvd_exchange = "bybit"
                    async with websockets.connect(
                        BYBIT_PUBLIC_LINEAR_WS_URL,
                        ping_interval=20,
                        ping_timeout=20,
                        open_timeout=8,
                        close_timeout=4,
                        max_size=2**22,
                    ) as ws:
                        self._connected_cvd = True
                        self._cvd_subscribed_symbols = set(syms)
                        backoff = 1.0
                        args = [f"publicTrade.{canonical_to_raw_usdt(s)}" for s in syms]
                        await self._send_bybit_subscribe(ws, args, batch_size=10)
                        logger.info("Connected real-time CVD publicTrade WS fallback (Bybit, %d pairs)", len(args))
                        while self._running:
                            if self._symbols_version != active_ver:
                                resubscribe_requested = True
                                break
                            try:
                                raw = await asyncio.wait_for(ws.recv(), timeout=5.0)
                            except asyncio.TimeoutError:
                                continue
                            try:
                                msg = json.loads(raw)
                            except Exception:
                                continue
                            for ev in parse_bybit_public_trade(msg):
                                self.ingest_trade(ev)
            except asyncio.CancelledError:
                self._connected_cvd = False
                raise
            except Exception as exc:
                self._connected_cvd = False
                self._reconnect_count += 1
                if not use_bybit:
                    consecutive_binance_failures += 1
                else:
                    consecutive_binance_failures = 0
                logger.debug("CVD aggTrade WS (%s) reconnect in %.1fs: %s", self._cvd_exchange, backoff, exc)
                await asyncio.sleep(backoff)
                backoff = min(30.0, backoff * 2.0)
                continue
            if resubscribe_requested:
                await asyncio.sleep(0.15)
