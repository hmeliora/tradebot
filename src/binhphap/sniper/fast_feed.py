"""Public, read-only depth feeds and bounded fallback for the Sniper scanner."""
import asyncio
import logging
import math
from collections import defaultdict, deque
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
        self.depth_waiters = {}
        self.deals = {}
        self.deal_keys = {}
        self.deal_started = {}
        self.deal_connected = {}
        self.deal_last = {}
        self.symbols = ()
        self.slow = {}
        self.gates = defaultdict(lambda: asyncio.Semaphore(4))
        self.locks = defaultdict(asyncio.Lock)
        self.hits = defaultdict(int)

    def latest(self, venue, sym, previous):
        item = self.books.get((venue, sym))
        if item and item.timestamp_verified and 0 <= utc()-item.timestamp.timestamp() <= 1 and (
                not previous or not previous.timestamp_verified or item.timestamp>previous.timestamp):
            return item
        return previous

    async def depth(self, venue, sym):
        item = self.books.get((venue, sym))
        if item and item.timestamp_verified and 0 <= utc()-item.timestamp.timestamp() <= 1:
            self.hits[venue+"_ws"] += 1
            return item
        from binhphap.exchanges.shared_read import shared_read
        return await shared_read(self,(venue,sym),lambda: self._depth(venue,sym),3)

    async def _depth(self,venue,sym):
        # A fresh stream update can arrive while the adapter is rate-limited.
        # The shared read owns both branches, including cancellation cleanup.
        key = venue,sym
        stream = self.depth_waiters[key] = asyncio.get_running_loop().create_future()
        rest = asyncio.create_task(self._rest_depth(venue,sym))
        try:
            await asyncio.wait({stream,rest},return_when=asyncio.FIRST_COMPLETED)
            if stream.done():
                live = self.latest(venue,sym,None)
                if live is not None:
                    self.hits[venue+"_ws_recovered"] += 1
                    return live
            return await rest
        finally:
            self.depth_waiters.pop(key,None)
            stream.cancel()
            rest.cancel()
            await asyncio.gather(rest,return_exceptions=True)

    async def _rest_depth(self,venue,sym):
        async with self.gates[venue]:
            item = self.latest(venue, sym, None)
            if item:
                self.hits[venue+"_ws"] += 1
                return item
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
                waiter = self.depth_waiters.get(key)
                if waiter and not waiter.done() and self.latest(venue,sym,None):
                    waiter.set_result(None)
            except Exception as exc:
                self.books.pop((venue,sym),None)
                log.debug("Depth %s %s: %s",venue,sym,type(exc).__name__)
                await asyncio.sleep(3)

    async def watch_deals(self,client,sym):
        pair=sym+":USDT"
        delay=.5
        while True:
            try:
                # CCXT Pro subscribes to MEXC's public sub.deal channel and
                # automatically restores its websocket connection.
                self.deal_started[sym]=utc()
                self.deal_connected[sym]=False
                self.deals[sym]=deque(maxlen=20000)
                self.deal_keys[sym]=set()
                while True:
                    rows=await client.watch_trades(pair,limit=1000)
                    self.deal_connected[sym]=True
                    for item in rows:
                        stamp=item.get("timestamp")
                        price=item.get("price")
                        if stamp is None or price is None:
                            continue
                        stamp=int(stamp)
                        price=float(price)
                        if stamp<self.deal_started[sym]*1000-1000 or not math.isfinite(price) or price<=0:
                            continue
                        key=str(item.get("id") or (stamp,price,item.get("side"),item.get("amount")))
                        if key in self.deal_keys[sym]:
                            continue
                        self.deal_keys[sym].add(key)
                        self.deals[sym].append(dict(t=stamp,p=price,id=key))
                        self.deal_last[sym]=utc()
                        if len(self.deal_keys[sym])>22000:
                            self.deal_keys[sym]={x["id"] for x in self.deals[sym]}
                    delay=.5
            except asyncio.CancelledError:
                self.deal_connected[sym]=False
                raise
            except Exception as exc:
                self.deal_connected[sym]=False
                # A reconnect starts a new coverage interval. Never present
                # data after the gap as a continuous tape.
                self.deal_started[sym]=utc()
                self.deals[sym]=deque(maxlen=20000)
                self.deal_keys[sym]=set()
                log.warning("MEXC deal stream %s reconnecting: %s",sym,type(exc).__name__)
                await asyncio.sleep(delay)
                delay=min(delay*2,8)

    def deal_snapshot(self,sym,cursor):
        if not self.deal_connected.get(sym) or sym not in self.deal_started:
            return None
        if self.deal_started[sym]*1000 > cursor:
            return None
        return list(self.deals.get(sym,()))

    def active_trade_symbols(self):
        if not self.runtime or not getattr(self.runtime.app,"sniper_enabled",False):
            return set()
        return {row[0] for row in self.runtime.store.db.execute("""SELECT DISTINCT json_extract(c.payload,'$.symbol')
            FROM sniper_forward f JOIN sniper_cards c ON c.id=f.id
            WHERE json_extract(f.result,'$.status') IN ('PENDING','TRACKING')
            AND json_extract(f.result,'$.source')='MEXC_TICKS'""")}

    async def sync_deals(self,client,jobs):
        wanted=self.active_trade_symbols()
        for sym in set(jobs)-wanted:
            job=jobs.pop(sym)
            job.cancel()
            await asyncio.gather(job,return_exceptions=True)
            self.deal_connected[sym]=False
            self.deals.pop(sym,None)
            self.deal_keys.pop(sym,None)
            self.deal_last.pop(sym,None)
            try:
                await asyncio.wait_for(client.un_watch_trades(sym+":USDT"),2)
            except Exception:
                pass
        for sym in sorted(wanted-set(jobs)):
            jobs[sym]=asyncio.create_task(self.watch_deals(client,sym))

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
            deal_jobs = {}
            try:
                await client.load_markets()
                while True:
                    await self.sync_books(client,venue,jobs)
                    if venue=="mexc":
                        await self.sync_deals(client,deal_jobs)
                    await asyncio.sleep(.5)
            except Exception as exc:
                log.warning("Depth %s fallback: %s",venue,type(exc).__name__)
            finally:
                for job in list(jobs.values())+list(deal_jobs.values()):
                    job.cancel()
                await asyncio.gather(*jobs.values(),*deal_jobs.values(), return_exceptions=True)
                for sym in deal_jobs:
                    self.deal_connected[sym]=False
                await client.close()
            await asyncio.sleep(5)

    async def run(self):
        streams = []
        try:
            while True:
                app = self.runtime.app
                self.symbols = tuple(sorted({sym for sym in app.hot_money.get_active_universe(self.runtime.env.sniper_symbol_list)[:40] if self.runtime.available(sym)})) if (
                    app.sniper_enabled) else ()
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
