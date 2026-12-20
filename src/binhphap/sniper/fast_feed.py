"""Public, read-only depth feeds and bounded fallback for the Sniper scanner."""
import asyncio
import logging
import math
from collections import defaultdict
from datetime import datetime, timezone

from binhphap.core.domain import OrderBookSnapshot
from binhphap.core.enums import MarketType
from .portfolio import utc

log = logging.getLogger(__name__)
WINDOW = {"1m": 5, "3m": 8, "5m": 12}


def closing_frames(end):
    return [tf for tf in WINDOW if end % (60 * int(tf[:-1])) == 0]


def snapshot(venue, sym, raw, market):
    if (not market.get("linear") or not market.get("swap") or market.get("active") is False
            or market.get("symbol") != sym + ":USDT" or raw.get("symbol") != market["symbol"]):
        raise ValueError("INVALID_CONTRACT")
    size = float(market.get("contractSize") or 0)
    if not math.isfinite(size) or size <= 0 or not raw.get("timestamp"):
        raise ValueError("INVALID_DEPTH")
    sides = {}
    for side in ("bids","asks"):
        rows = raw[side][:100]
        if not rows:
            raise ValueError("EMPTY_DEPTH")
        sides[side] = [dict(price=float(r[0]), amount=float(r[1])*size) for r in rows]
    return OrderBookSnapshot(exchange=venue, symbol=sym, market_type=MarketType.FUTURES,
        timestamp=datetime.fromtimestamp(raw["timestamp"]/1000, timezone.utc), **sides)


class FastFeed:
    def __init__(self, runtime):
        self.runtime = runtime
        self.books = {}
        self.symbols = ()
        self.slow = {}
        self.gates = defaultdict(lambda: asyncio.Semaphore(4))
        self.locks = defaultdict(asyncio.Lock)
        self.hits = defaultdict(int)

    def latest(self, venue, sym, previous):
        item = self.books.get((venue, sym))
        if item and 0 <= utc()-item.timestamp.timestamp() <= 1 and (
                not previous or not previous.timestamp_verified or item.timestamp>previous.timestamp):
            return item
        return previous

    async def depth(self, venue, sym):
        item = self.books.get((venue, sym))
        if item and 0 <= utc()-item.timestamp.timestamp() <= 1:
            self.hits[venue+"_ws"] += 1
            return item
        async with self.gates[venue]:
            self.hits[venue+"_rest"] += 1
            adapter = self.runtime.app.hub._adapters[venue]
            return await adapter.fetch_orderbook(sym, MarketType.FUTURES, depth=100)

    async def reference(self, kind, sym, warm=False):
        key = kind, sym
        async with self.locks[key]:
            ts, value = self.slow.get(key, (0,None))
            now = utc()
            ttl = 300 if kind=="meta" else 90
            due = getattr(value,"next_funding_time",None)
            if value and 0 <= now-ts < ttl*(.6 if warm else 1) and (not due or due.timestamp()>now):
                return value
            venue = "mexc" if kind=="meta" else "binance"
            async with self.gates[venue]:
                adapter = self.runtime.app.hub._adapters[venue]
                value = await (adapter.fetch_contract_risk_parameters(sym) if kind=="meta" else adapter.fetch_funding(sym))
            if value:
                self.slow[key] = utc(), value
            return value

    async def prepare(self, sym):
        async with self.gates["background"]:
            end = int(utc()//60)*60
            # Leave the close window to the scanner. Do not pin a bar lock over the close.
            if not 12 <= utc()-end <= 51:
                return
            await asyncio.wait_for(asyncio.gather(
                self.reference("meta",sym,True), self.reference("funding",sym,True),
                self.runtime.candles(sym,"1m",end),self.runtime.candles(sym,"1h",end),
                return_exceptions=True), 6)

    async def watch(self, client, venue, sym):
        pair = sym+":USDT"
        while True:
            try:
                raw = await client.watch_order_book(pair,100)
                key = venue, sym
                old = self.books.get(key)
                if old and (raw.get("timestamp") or 0) < old.timestamp.timestamp()*1000+100:
                    continue
                self.books[key] = snapshot(venue,sym,raw,client.market(pair))
            except Exception as exc:
                self.books.pop((venue,sym),None)
                log.debug("Depth %s %s: %s",venue,sym,type(exc).__name__)
                await asyncio.sleep(3)

    async def sync_books(self, client, venue, jobs):
        wanted = set(self.symbols)
        for sym in set(jobs)-wanted:
            job = jobs.pop(sym)
            job.cancel()
            await asyncio.gather(job,return_exceptions=True)
            self.books.pop((venue,sym),None)
            try:
                await asyncio.wait_for(client.un_watch_order_book(sym+":USDT"),2)
            except Exception as exc:
                log.warning("Depth unsubscribe %s %s: %s",venue,sym,type(exc).__name__)
        for sym in sorted(wanted-set(jobs)):
            jobs[sym] = asyncio.create_task(self.watch(client,venue,sym))
            await asyncio.sleep(.1)

    async def stream(self, venue):
        import ccxt.pro as pro
        while True:
            client = getattr(pro,venue)({"enableRateLimit":True,"options":{"defaultType":"swap"}})
            jobs = {}
            try:
                await client.load_markets()
                while True:
                    await self.sync_books(client,venue,jobs)
                    await asyncio.sleep(1)
            except Exception as exc:
                log.warning("Depth %s fallback: %s",venue,type(exc).__name__)
            finally:
                for job in jobs.values():
                    job.cancel()
                await asyncio.gather(*jobs.values(), return_exceptions=True)
                await client.close()
            await asyncio.sleep(5)

    async def run(self):
        streams = []
        try:
            while True:
                app = self.runtime.app
                self.symbols = tuple(sorted(set(app.hot_money.get_active_universe(self.runtime.env.sniper_symbol_list)[:40]))) if (
                    app.sniper_enabled or app.cross_enabled) else ()
                if not self.symbols or any(t.done() for t in streams):
                    for task in streams:
                        task.cancel()
                    await asyncio.gather(*streams,return_exceptions=True)
                    self.books.clear()
                    streams = []
                if self.symbols:
                    if not streams:
                        streams = [asyncio.create_task(self.stream(venue)) for venue in ("binance","mexc")]
                    await asyncio.gather(*(self.prepare(sym) for sym in dict.fromkeys(("BTC/USDT",)+self.symbols)),
                                         return_exceptions=True)
                await asyncio.sleep(10)
        finally:
            for task in streams:
                task.cancel()
            await asyncio.gather(*streams,return_exceptions=True)
