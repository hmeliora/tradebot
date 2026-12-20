"""Offline 40-symbol timing harness. Run with PYTHONPATH=src, no live adapters."""
import asyncio
from collections import deque
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter
from types import SimpleNamespace
from unittest.mock import patch

from binhphap.api.server import TradingPlatform
from binhphap.config.settings import AppConfig, EnvSettings
from binhphap.core.domain import Candle, OrderBookSnapshot
from binhphap.core.enums import MarketType
from binhphap.sniper import runtime, fast_feed


async def simulate(directory, slow):
    symbols = [f"S{i}/USDT" for i in range(40)]
    env = EnvSettings(_env_file=None,DATABASE_PATH=str(Path(directory)/f"bench-{slow}.db"),
                      TELEGRAM_ENABLED=False,AI_ENABLED=False,LIVE_TRADING_ENABLED=False,
                      SNIPER_WEB_FEES_BPS={s:5 for s in symbols})
    a = TradingPlatform(AppConfig.load(env=env),enable_background_tasks=False)
    r = a.sniper_v8
    end = int(runtime.utc()//900)*900
    stamp = lambda t:datetime.fromtimestamp(t,timezone.utc)
    def bars(count,period):
        rows = []
        for i in range(count):
            c = 100.04 if i//5%2==0 else 99.96
            o,h,l,v = 100,100.22,99.78,100
            if period==60 and i>=595:
                o = 100.04 + i%5*.14
                c = 100.18 + i%5*.15
                h,l,v = c+.04,o-.04,240
            rows.append(Candle(timestamp=stamp(end//period*period-(count-i)*period),open=o,close=c,high=h,low=l,volume=v))
        return rows
    m1,h1 = bars(600,60),bars(120,3600)
    a.intel_shield.ingest_data(sources_ok=["offline"],now=stamp(end))
    async def depth(venue,sym,*args,**kwargs):
        if slow and sym==symbols[0] and venue=="mexc":
            await asyncio.sleep(6)
        return book(venue,sym)
    def book(venue,sym):
        return OrderBookSnapshot(timestamp=stamp(clock()),exchange=venue,symbol=sym,market_type=MarketType.FUTURES,
            bids=[dict(price=100.77-i*.01,amount=160) for i in range(100)],
            asks=[dict(price=100.78+i*.01,amount=100) for i in range(100)])
    a.hub._adapters = {v:SimpleNamespace(fetch_orderbook=lambda *args,v=v,**kwargs:depth(v,*args,**kwargs)) for v in ("binance","mexc")}
    for sym in symbols+["BTC/USDT"]:
        r.cache[sym,"1m"],r.cache[sym,"1h"] = m1,h1
        r.feed.slow["meta",sym] = end,dict(max_leverage=20,step_size=.01,tick_size=.01,min_qty=.01,maintenance_margin_rate=.005)
        r.feed.slow["funding",sym] = end,SimpleNamespace(next_funding_time=None,interval_hours=8)
        a.realtime_stream._trades_by_symbol[sym] = deque([(runtime.utc(),100)])
    a.cross_enabled = False
    clock = lambda:end+perf_counter()-start
    start = perf_counter()
    try:
        with patch.object(runtime,"utc",clock),patch.object(fast_feed,"utc",clock):
            for sym in symbols:
                for venue in ("binance","mexc"):
                    if not (slow and sym==symbols[0] and venue=="mexc"):
                        r.feed.books[venue,sym] = book(venue,sym)
            async def refresh():
                while True:
                    for venue,sym in list(r.feed.books):
                        r.feed.books[venue,sym] = book(venue,sym)
                    await asyncio.sleep(.1)
            stream = asyncio.create_task(refresh())
            try:
                await r.scan(symbols,False,True,end)
            finally:
                stream.cancel()
                await asyncio.gather(stream,return_exceptions=True)
            durations = sorted(x["finished_ms"] for x in r.timings)
            print("snapshot_frames",dict(r.store.db.execute(
                "SELECT json_extract(payload,'$.signal.timeframe'),count(*) FROM sniper_snapshots GROUP BY 1")))
            print("slow",slow,"n",len(durations),"p95_ms",durations[37],"max_ms",durations[-1],
                  "counters",dict(r.counts),"frames_over_deadline",
                  {tf:sum(ms>=s*1000 for ms in durations) for tf,s in fast_feed.WINDOW.items()},
                  "plans",len(r.store.active()),"snapshots",r.store.db.execute("SELECT count(*) FROM sniper_snapshots").fetchone()[0])
    finally:
        await r.stop()
        a.repo.close()


if __name__=="__main__":
    with TemporaryDirectory() as directory:
        for slow in (False,True):
            asyncio.run(simulate(directory,slow))
