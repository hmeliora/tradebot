"""Multi-venue Sniper. All fills are simulations on read-only market data."""
import asyncio
from collections import defaultdict, deque
from datetime import datetime, timezone
import json
import logging
import math

from binhphap.core.enums import MarketType
from binhphap.core.agent_council import compute_btc_macro_context
from binhphap.exchanges.historical_store import resample_candles
from binhphap.exchanges.orderflow import cluster_l2_liquidity_zones
from .evaluation import latency
from .ticket import ticket, extension_possible
from .fast_feed import FastFeed, WINDOW, closing_frames
import os
from .research import phase_candidates
from .conditioning import conditioned_health, conditions, external_traps, risk_band
from .exposure import exposure, same_exposure
from binhphap.sniper.countertrend import CounterWatch
from binhphap.sniper.detector import detect_sniper_setups
from . import fusion
from binhphap.sniper.portfolio import Portfolio, WALLETS, utc, encode
from binhphap.sniper.policy import MIN_NET_RR, context, replay, vwap

log = logging.getLogger(__name__)
MAX_SCAN_SECONDS = 60
ENTRY_BUFFER = 5


def risk_messages(decision):
    d = decision["risk_check"]
    messages = []
    minimum = d.get("min_net_rr",1.0)
    if d["net_rr"] < minimum:
        messages.append(f"TP1 sau chi phí chỉ đạt {d['net_rr']:.3f}R, cần ít nhất {minimum:g}R")
        messages.append(f"R:R trước chi phí {d['gross_rr']:.3f}R · Lãi ròng tại TP1 {d['reward']:.2f} USDT · Rủi ro tại SL {d['risk']:.2f} USDT")
        messages.append(f"Phí dự kiến khi chốt TP1 {d['fees_tp']:.3f} USDT · Dự phòng tác động giá {d['impact']:.3f} USDT")
    if d["maintenance"] + d["risk"] >= d["equity"]:
        messages.append(f"Ký quỹ duy trì tại SL và rủi ro cần {d['maintenance']+d['risk']:.2f} USDT, vốn mô phỏng {d['equity']} USDT")
    messages.extend("Chỉ theo dõi · "+reason for reason in decision["route_reasons"])
    return messages


def levels(book, symbol, venue, now):
    if (not book or not book.timestamp_verified or book.symbol!=symbol or book.exchange!=venue
            or book.market_type!=MarketType.FUTURES or not 0<book.best_bid<book.best_ask
            or not 0<=now-book.timestamp.timestamp()<=3):
        raise ValueError("MARKET_DATA_UNAVAILABLE")
    result = {}
    for name,order in (("bids",-1),("asks",1)):
        ladder = [[level.price,level.amount] for level in getattr(book,name)]
        if any(order*(b[0]-a[0])<0 for a,b in zip(ladder,ladder)):
            raise ValueError("INVALID_DEPTH")
        result[name] = ladder
    result.update(stamp=book.timestamp.timestamp(),spread_bps=(book.best_ask-book.best_bid)/book.mid_price*10000)
    return result


class SniperRuntime:
    def __init__(self, platform):
        self.app = platform
        self.store = Portfolio(platform.config.resolved_db_path)
        self.cache = {}
        self.rings = defaultdict(lambda:deque(maxlen=12))
        self.locks = defaultdict(asyncio.Lock)
        self.tasks = set()
        self.feed = FastFeed(self)
        self.pool = None
        self.timings = deque(maxlen=500)
        self.counts = defaultdict(int)
        self.btc_cache = {}
        self.btc_jobs = {}
        self.batch = []
        self.telegram_batch = []
        self.watch = {}
        self.risk_details = {}
        self.stats_cache = None
        self.store.db.execute("CREATE INDEX IF NOT EXISTS snapshot_event_time ON sniper_snapshots(event_time)")
        self.store.db.execute("CREATE TABLE IF NOT EXISTS sniper_funding(symbol TEXT PRIMARY KEY,due REAL,rate REAL)")
        self.store.db.execute("""CREATE TABLE IF NOT EXISTS sniper_rejections(
            id TEXT PRIMARY KEY, at REAL, symbol TEXT, reason TEXT, setup TEXT,
            timeframe TEXT, side TEXT, score REAL)""")
        self.store.db.execute("CREATE INDEX IF NOT EXISTS rejection_time ON sniper_rejections(at)")
        self.store.db.execute("""CREATE TABLE IF NOT EXISTS sniper_confirmations(
            symbol TEXT, event REAL, setup TEXT, side TEXT, PRIMARY KEY(symbol,event,setup,side))""")
        self.quote_jobs = {}
        self.funding_jobs = {}
        self.funding = {sym:(due,rate) for sym,due,rate in self.store.db.execute("SELECT * FROM sniper_funding")}

    @property
    def env(self):
        return self.app.config.env

    def safe(self):
        return not any(getattr(self.app.risk.state,k,False) for k in ("paused","kill_switch_active","daily_limit_breached"))

    def spawn(self, coro):
        task = asyncio.create_task(coro)
        self.tasks.add(task)
        def done(t):
            self.tasks.discard(t)
            if not t.cancelled() and t.exception():
                log.error("Sniper worker: %s",type(t.exception()).__name__)
        task.add_done_callback(done)

    async def stop(self):
        for task in list(self.tasks):
            task.cancel()
        await asyncio.gather(*list(self.tasks),return_exceptions=True)
        self.store.db.close()

    async def candles(self, symbol, tf, end):
        async with self.locks[("bars", symbol, tf)]:
            return await self._candles(symbol,tf,end)

    async def _candles(self, symbol, tf, end):
        period = 60 if tf=="1m" else 3600
        count = 600 if period==60 else 120
        last = end//period*period-period
        key = symbol,tf
        data = {b.timestamp.timestamp():b for b in self.cache.get(key,[])}
        for bar in self.app.realtime_stream.closed_bars.get(key,[]):
            data[bar.timestamp.timestamp()] = bar
        if last not in data or len(data)<count//2 or any(last-i*period not in data for i in range(count//2)):
            bars,synthetic = await self.app.hub.fetch_ohlcv("binance",symbol,tf,limit=count,prefer_live=True)
            if synthetic:
                raise ValueError("SYNTHETIC")
            data = {b.timestamp.timestamp():b for b in bars}
        result = [data[k] for k in sorted(data) if k<=last][-count:]
        if len(result)<count//2 or any(b.timestamp.timestamp()!=last-i*period for i,b in enumerate(reversed(result))):
            raise ValueError("DATA_GAP")
        self.cache[key] = result
        return result

    def row(self,sym,reason,**extra):
        app = self.app
        item = dict(symbol=sym,best_score=0,decision_action="QUAN SÁT",short_reason_vi=reason,
                    missing_reasons=[reason],type="sniper_scan_progress",timestamp=datetime.now(timezone.utc).isoformat())
        item.update(extra)
        app.recent_sniper_scan_log = [item]+[r for r in app.recent_sniper_scan_log if r["symbol"]!=sym][:49]
        app.last_sniper_scan = datetime.now(timezone.utc)
        app.last_sniper_abstention_vi = f"{sym} · {reason}"
        self.spawn(app.broadcast_ws(item))

    def reject(self, sig, reason):
        identity = f"{sig.symbol}:{sig.setup_name}:{sig.timeframe}:{sig.side}:{int(sig.created_at.timestamp())}"
        self.store.db.execute("INSERT OR IGNORE INTO sniper_rejections VALUES(?,?,?,?,?,?,?,?)",
            (identity, utc(), sig.symbol, reason, sig.setup_name, sig.timeframe, sig.side, sig.confluence_score))

    async def scan(self,symbols,dispatch,paper_only=False,end=None):
        scheduled = end is not None
        end = end or int(utc()//60)*60
        preview = not dispatch and not paper_only
        if self.pool is None:
            self.pool = asyncio.Semaphore(min(16,max(4,(os.cpu_count() or 4)*2)))
        frames = closing_frames(end)
        async def worker(sym):
            timing = dict(scheduled=scheduled,symbol=sym, end=end, frames=frames, queued_ms=round((utc()-end)*1000))
            async def run():
                async with self.locks[sym], self.pool:
                    timing["started_ms"] = round((utc()-end)*1000)
                    return await self.coin(sym,end,dispatch,paper_only,timing)
            try:
                result = await asyncio.wait_for(run(),12 if preview else MAX_SCAN_SECONDS)
                timing["status"] = "DONE"
                return result
            except Exception as exc:
                reason = ("SCAN_TIMEOUT" if isinstance(exc,asyncio.TimeoutError) and not preview
                          else str(exc) if isinstance(exc,ValueError) else type(exc).__name__)
                timing["status"] = reason
                if reason != "SCAN_TIMEOUT":
                    log.warning("Sniper %s: %s",sym,reason)
                self.row(sym,reason)
                return []
            finally:
                if not preview:
                    timing["finished_ms"] = round((utc()-end)*1000)
                    self.timings.append(timing)
                    self.counts[timing.get("status","CANCELLED")] += 1
        return [s for group in await asyncio.gather(*(worker(sym) for sym in dict.fromkeys(symbols))) for s in group]

    async def _load_btc(self, end):
        bars,hours = await asyncio.gather(self.candles("BTC/USDT","1m",end),self.candles("BTC/USDT","1h",end))
        closed = [bar for bar in resample_candles(bars,"15m") if bar.timestamp.timestamp()+900<=end]
        value = bars,compute_btc_macro_context(closed,hours)
        self.btc_cache = {end:value}
        return value

    async def btc(self,end):
        # Share a single fetch (including its failure) per close. No repeated REST
        # queue when the BTC feed is down. Cancellation of one scan is isolated.
        if end in self.btc_cache:
            return self.btc_cache[end]
        job = self.btc_jobs.get(end)
        if job is None:
            job = asyncio.create_task(asyncio.wait_for(self._load_btc(end), 2))
            self.btc_jobs = {end:job}
            self.tasks.add(job)
            def done(t):
                self.tasks.discard(t)
                if not t.cancelled():
                    t.exception()
            job.add_done_callback(done)
        try:
            return await asyncio.shield(job)
        except Exception as exc:
            raise ValueError("BTC_CONTEXT_UNAVAILABLE") from exc

    async def loop(self):
        self.spawn(self.feed.run())
        queue = self.app.realtime_stream.closed_queue
        seen = {}
        while True:
            try:
                sym,end = await asyncio.wait_for(queue.get(),.25)
            except asyncio.TimeoutError:
                sym,end = None,0
            a = self.app
            if not (a.sniper_enabled or a.cross_enabled):
                continue
            symbols = a.hot_money.get_active_universe(self.env.sniper_symbol_list)[:40]
            current = int(utc()//60)*60
            if sym=="BTC/USDT" and end==current and end not in self.btc_cache:
                # A real close can recover a previously failed fallback.
                job = self.btc_jobs.get(end)
                if job is not None and job.done():
                    self.btc_jobs.pop(end,None)
                self.spawn(self.btc(end))
            todo = [sym] if sym in symbols and end==current else []
            if .8<utc()-current<5:
                todo = symbols
            for name in todo:
                if seen.get(name)!=current:
                    seen[name] = current
                    self.spawn(self.scan([name],a.sniper_enabled,not a.sniper_enabled,current))

    async def coin(self,sym,end,dispatch,paper_only,timing,rechecking=None):
        a = self.app
        adapters = a.hub._adapters
        if not all(v in adapters for v in ("binance","mexc")):
            raise ValueError("EXCHANGE_METADATA_UNAVAILABLE")
        preview_only = not dispatch and not paper_only
        candles,hourly,(btc,btc_context),meta,funding = await asyncio.gather(
            self.candles(sym,"1m",end), self.candles(sym,"1h",end), self.btc(end),
            self.feed.reference("meta",sym),self.feed.reference("funding",sym))
        if not meta:
            raise ValueError("EXCHANGE_METADATA_UNAVAILABLE")
        for attempt in range(2):
            try:
                source,target = await asyncio.gather(*(
                    asyncio.wait_for(self.feed.depth(venue,sym),3) for venue in ("binance","mexc")))
                source = self.feed.latest("binance",sym,source)
                target = self.feed.latest("mexc",sym,target)
                now = utc()
                src = levels(source,sym,"binance",now)
                book = levels(target,sym,"mexc",now)
                break
            except Exception:
                if attempt:
                    raise
                self.counts["scan_depth_retry"] += 1
                await asyncio.sleep(.25)
        timing["inputs_ms"] = round((now-end)*1000)
        book["basis_bps"] = (target.mid_price/source.mid_price-1)*10000
        book["bid_basis_bps"] = (target.best_bid/source.best_bid-1)*10000
        book["ask_basis_bps"] = (target.best_ask/source.best_ask-1)*10000
        b,s = [sum(x[1] for x in src[k][:20]) for k in ("bids","asks")]
        obi = (b-s)/(b+s)
        cvd = a.realtime_stream.get_cvd_snapshot(sym)
        ctx = context(candles,hourly,book["spread_bps"])
        self.rings[sym].append(dict(event_time=src["stamp"],available_at=now,obi=obi,cvd=cvd,price=source.mid_price))
        phase = {}
        key = "counter:v8.8:"+sym
        if sym not in self.watch:
            self.watch[sym] = CounterWatch(a.repo.load_learning_state(key))
        watch = CounterWatch(self.watch[sym].dump())
        custom = sym in self.env.sniper_web_fees_bps
        fee_source = "MEXC_WEB_CONFIG" if custom else "MEXC_TAKER_ESTIMATE"
        fee = self.env.sniper_web_fees_bps.get(sym, self.env.sniper_default_taker_bps)/10000
        news = {side:a.intel_shield.evaluate_trade_safety(sym,side) for side in ("LONG","SHORT")}
        flow = {side:a.realtime_stream.get_aligned_liquidation_burst_for_sniper(sym,side,window_seconds=60) for side in news}
        ticker = a.realtime_stream.get_live_ticker(sym,max_age_seconds=15)
        # derive yesterday's UTC levels directly from closed H1s, independent of chart visits
        midnight = int(end//86400)*86400
        prior = [b for b in hourly if midnight-86400 <= b.timestamp.timestamp() < midnight]
        pd = (max(b.high for b in prior), min(b.low for b in prior)) if len(prior)==24 else (None,None)
        samples = a._oi_history.get(sym)
        oi = a._oi_delta_cache.get(sym) if samples and 0<=now-samples[-1][0]<=180 else None
        zones = a._l2_wall_tracker.update("binance",sym,cluster_l2_liquidity_zones(source,max_dist_pct=.0065),
                                          now_mono=asyncio.get_running_loop().time())
        walls = {}
        for side in ("bid","ask"):
            wall = zones.get(side+"_wall") or {}
            walls[side+"_spoof_pulled"] = bool(zones.get(side+"_spoof_pulled"))
            walls[side+"_wall_price"] = wall.get("price",0)
            walls[side+"_wall_usd"] = 0 if zones.get(side+"_spoof_pulled") else wall.get("usd",0)
            walls[side+"_wall_age_sec"] = wall.get("age_sec") or 0
            walls[side+"_avg_usd"] = zones.get(side+"_avg_usd") or 0
        of_snapshot = a.realtime_stream.get_orderflow_snapshot(sym)
        walls["whale_net_60s_usd"] = of_snapshot.get("whale_net_60s_usd",0)
        orderflow_history = a.repo.get_orderflow_window_context(sym)
        orderflow_history["whale_threshold_usd"] = float(of_snapshot.get("whale_threshold_usd") or 15_000.0)
        ctx = external_traps(ctx, walls, btc_context)
        intel = a.intel_shield.snapshot()
        news_fresh = intel.updated_at and intel.sources_ok and 0<=now-intel.updated_at.timestamp()<=900
        news_levels = {side:("WARN" if not news_fresh and shield.sniper_level=="CLEAR"
                             else shield.sniper_level) for side,shield in news.items()}
        inputs = dict(symbol=sym,candles_m1=candles,candles_h1=hourly,decision_time=datetime.fromtimestamp(now,timezone.utc),
            orderbook_walls=walls,next_funding_time=getattr(funding,"next_funding_time",None),
            funding_interval_hours=getattr(funding,"interval_hours",None),
            btc_candles_m1=btc,btc_context=btc_context,strategies=a.config.strategies,phase_context=phase,
            news_decision=news["LONG"],account_equity_usd=1000,fast_scalp_profile=False,obi=obi,cvd_snapshot=cvd,
            mexc_ref_price=target.mid_price,liquidation_by_side=flow,oi_delta_5m_pct=oi,
            orderflow_history=orderflow_history,
            pdh_price=pd[0],pdl_price=pd[1],funding_rate_8h=getattr(ticker,"funding_rate_8h",None),
            taker_fee=fee,trend_context=ctx,tp1_only=True,defer_rr=True,independent=True,news_by_side=news)
        rejected = []
        raw = await asyncio.to_thread(detect_sniper_setups,**inputs,rejected_signals=rejected,counter_watch=watch)
        if watch.active and "alignment" not in watch.active:
            watch.active["alignment"] = ctx["alignment"]
        detected = utc()
        details = dict(price=source.mid_price,obi=obi,tf_bias={k[1:]+"m":v for k,v in ctx["alignment"].items() if k.startswith("M")},
                       phase_context=phase,context=ctx,counter_watch=watch.active or watch.result)
        timing["detected_ms"] = round((detected-end)*1000)
        frames = closing_frames(end)
        raw = [sig for sig in raw if sig.timeframe in frames and sig.created_at.timestamp()==end]
        if "retry_keys" in timing:
            allowed = timing["retry_keys"]
            raw = [sig for sig in raw if fusion.key(sig) in allowed]
            remaining = {fusion.key(sig) for sig in raw+rejected}
            for ident,candidate in rechecking.items():
                if ident not in remaining:
                    self.reject(candidate,"SETUP_CHANGED")
            if book["stamp"]-timing["last_retry_stamp"]>3 or book["stamp"]<timing["last_retry_stamp"]:
                for sig in raw:
                    self.reject(sig,"DATA_GAP")
                self.row(sym,"DATA_GAP",**details)
                return []
        market = dict(symbol=sym, min_net_rr=MIN_NET_RR,exit_policy="TP1_FULL",context=ctx,book=book,cvd=cvd,obi=obi,meta=meta,
                      fee=fee,budget=self.env.sniper_risk_usd,source=src,walls=walls,detected=detected,
                      levels=news_levels)
        plans, checks = fusion.candidates(raw,market,candles,end,frames)
        # Retry before committing the watch, snapshot or votes. Recompute all inputs once.
        if not preview_only and raw and not timing.get("retry") and detected < end+55:
            stale = detected-min(src["stamp"],book["stamp"]) > 3
            missed = []
            if not plans and not stale and not checks:
                for candidate in raw:
                    if candidate.grade in ("SHADOW","REJECTED"):
                        continue
                    data = dict(candidate.model_dump(mode="json"),created_epoch=end)
                    result = replay(dict(market,signal=data,news=news_levels[candidate.side]))
                    if result["status"]=="MISSED_ENTRY" and end+candidate.ttl_seconds>detected+8:
                        missed.append(candidate)
            if missed and len(missed)!=len(raw):
                # Preserve the other candidates and their original decisions.
                missed.clear()
            if stale or missed:
                timing["retry"] = "STALE_QUOTE" if stale else "MISSED_ENTRY"
                self.counts["retry_"+timing["retry"]] += 1
                pending = None
                if missed:
                    # Only retry the original setup while its stop and target remain intact.
                    pending = {fusion.key(c):c for c in missed}
                    last_stamp = book["stamp"]
                    quote = target
                    until = min(end+55,detected+6)
                    while pending:
                        for ident,c in list(pending.items()):
                            long = c.side=="LONG"
                            sign = 1 if long else -1
                            touch = quote.best_ask if long else quote.best_bid
                            exit_px = quote.best_bid if long else quote.best_ask
                            if (utc()+ENTRY_BUFFER >= end+c.ttl_seconds or
                                    sign*(exit_px-(c.invalidation_price or c.stop_loss))<=0 or
                                    sign*(touch-c.tp1)>=0):
                                pending.pop(ident)
                                self.reject(c,"INVALIDATED")
                        if not pending or utc()>=until:
                            break
                        if any(c.entry_low <= (quote.best_ask if c.side=="LONG" else quote.best_bid)
                               <= c.entry_high for c in pending.values()):
                            break
                        await asyncio.sleep(.6)
                        try:
                            quote = await asyncio.wait_for(self.feed.depth("mexc",sym),1.5)
                            stamp = levels(quote,sym,"mexc",utc())["stamp"]
                            if stamp-last_stamp>3 or stamp<last_stamp:
                                raise ValueError("DATA_GAP")
                            last_stamp = stamp
                        except Exception:
                            for c in pending.values():
                                self.reject(c,"DATA_GAP")
                            pending.clear()
                    timing["retry_keys"] = list(pending)
                    timing["last_retry_stamp"] = last_stamp
                return await self.coin(sym,end,dispatch,paper_only,timing,rechecking=pending)
        if watch.last is not None and not preview_only:
            self.watch[sym] = watch
            a.repo.save_learning_state(key,watch.dump(),datetime.now(timezone.utc).isoformat())
        health_by_setup, excluded = {}, []
        for sig in raw:
            if fusion.key(sig) not in plans:
                continue
            data = dict(sig.model_dump(mode="json"),created_epoch=end)
            health = self.health(sig.setup_name,conditions(data,ctx,book,plans[fusion.key(sig)]),end)
            health_by_setup[(sig.setup_name,sig.timeframe,sig.side)] = health
            if health["state"] in ("SHADOW","SUSPENDED","RECOVERY"):
                excluded.append(fusion.key(sig))
        voters = [s for s in raw if fusion.key(s) in plans and fusion.key(s) not in excluded]
        overlap = {}
        if len(voters)>1:
            history = self.store.db.execute("""SELECT setup,event,side FROM sniper_confirmations
                WHERE symbol=? AND event<? ORDER BY event DESC,setup,side LIMIT 3000""",(sym,end))
            names = {s.setup_name for s in voters}
            overlap = fusion.discounts(row for row in history if row[0] in names)
        if not preview_only:
            self.store.db.executemany("INSERT OR IGNORE INTO sniper_confirmations VALUES(?,?,?,?)",
                [(sym,end,s.setup_name,s.side) for s in voters])
        selection = dict(excluded=excluded,overlap=overlap,detected=detected,levels=market["levels"])
        if "retry_keys" in timing:
            selection["retry_keys"] = timing["retry_keys"]
        raw, evidence, blocked = fusion.select(raw,plans,excluded,overlap)
        if not preview_only:
            for sig in raw + rejected:
                if (sym, sig.side) in blocked:
                    self.reject(sig, "DIRECTION_CONFLICT")
                elif sig.grade == "REJECTED":
                    self.reject(sig, ", ".join(sig.failed_gates) or "REJECTED")
        if blocked and not preview_only:
            self.store.db.execute("INSERT INTO sniper_events(id,wallet,at,state,data) VALUES(?,?,?,?,?)",
                (sym+":"+str(end),"Scanner",detected,"DIRECTION_CONFLICT",encode(sorted(blocked))))
        viable = [x for x in raw if (sym,x.side) not in blocked and x.grade!="REJECTED"]
        viable.extend(phase_candidates(sym, candles, ctx))
        if not viable:
            reason = "DIRECTION_CONFLICT" if blocked else "Chưa đủ điều kiện"
            self.row(sym,reason,**details)
            return []
        cards = []
        publications = []
        best = None
        # Publish one summary per symbol. Later Shadow candidates cannot mask an eligible setup.
        def summary(reason, score, eligible=False, **extra):
            nonlocal best
            priority = (eligible, score)
            if best is None or priority > best[0]:
                best = priority, reason, dict(details, best_score=score, **extra)

        from fastapi.encoders import jsonable_encoder
        frozen = None
        for sig in sorted(viable,key=lambda x:(x.grade=="SHADOW",WINDOW[x.timeframe],-x.confluence_score)):
            data = sig.model_dump(mode="json")
            event = sig.created_at.timestamp()
            if event!=end:
                continue
            if event+sig.ttl_seconds<=detected+ENTRY_BUFFER:
                if not preview_only:
                    self.reject(sig,"SIGNAL_EXPIRED")
                summary("SIGNAL_EXPIRED",sig.confluence_score)
                continue
            data["created_epoch"] = event
            identity = f"{sym}:{sig.setup_name}:{sig.timeframe}:{sig.side}:{int(event)}"
            shield = news[sig.side]
            if frozen is None:
                frozen = await asyncio.to_thread(jsonable_encoder,inputs)
            snapshot = dict(min_net_rr=MIN_NET_RR,exit_policy="TP1_FULL",risk_diagnostics=True,fee_source=fee_source,detector_inputs=frozen,eligible_frames=frames,selection=selection,signal=data,context=ctx,book=book,source=src,cvd=cvd,obi=obi,meta=meta,fee=fee,
                news=news_levels[sig.side],budget=self.env.sniper_risk_usd,history=list(self.rings[sym]),
                phase=phase,liquidations=flow,
                news_reasons=shield.block_reasons,news_fresh=bool(news_fresh),walls=walls,
                version="10.1")
            decision = replay(snapshot)
            match = evidence.get(fusion.key(sig))
            target_check = checks.get(fusion.key(sig))
            fusion.annotate(decision,match,target_check)
            snapshot["decision"] = decision
            if not preview_only and not self.store.snapshot(identity,event,detected,snapshot):
                continue
            if "plan" not in decision:
                if not preview_only:
                    self.reject(sig, decision["status"])
                reasons = risk_messages(decision) if decision.get("risk_check") else [decision["status"]]
                summary(reasons[0], sig.confluence_score, best_setup=sig.setup_name, best_tf=sig.timeframe,
                        missing_reasons=reasons, risk_check=decision.get("risk_check"), preliminary=True)
                continue
            plan = decision["plan"]
            group = conditions(data, ctx, book, plan)
            health = health_by_setup.get((sig.setup_name,sig.timeframe,sig.side)) or self.health(sig.setup_name, group, event)
            score = sig.confluence_score
            components = dict(setup=round(sig.confidence_score*100),context=100 if decision["status"]=="ACTIVE" else 40,
                execution=round(max(0,100-abs(book["basis_bps"])*2-book["spread_bps"]*4)),
                historical=None if health["clusters"]<30 else round(max(0,min(100,50+health["ev"]*50))))
            cluster = str(int(event//300))
            approved = utc()
            if approved >= plan["expires"]-ENTRY_BUFFER:
                if not preview_only:
                    self.reject(sig,"SIGNAL_EXPIRED")
                summary("SIGNAL_EXPIRED",score)
                continue
            if approved-min(src["stamp"],book["stamp"])>3:
                if not preview_only:
                    self.reject(sig, "STALE_QUOTE")
                summary("STALE_QUOTE", sig.confluence_score)
                continue
            plan = dict(plan)
            plan.update(fusion=match,target_check=target_check,exit_policy="TP1_FULL",tp1_close_pct=100,tp2_reference_only=True,fee_source=fee_source,deadline=plan["expires"]-ENTRY_BUFFER,conditions=group,exposure=exposure(candles,btc),version="10.1",
                id=identity,market_snapshot_id=identity,market_event_id=cluster,signal_cluster_id=cluster+":"+sig.side,
                detected_at=detected,approved_at=approved,entry_checked_at=approved,score=score,components=components,
                quote_at=min(src["stamp"],book["stamp"]),news=news_levels[sig.side],news_fresh=bool(news_fresh),paper="ON" if a.cross_enabled else "OFF",health=health,event_time=event)
            safe = self.safe()
            active = match is not None and sig.grade!="SHADOW" and safe and decision["status"]=="ACTIVE" and health["state"] not in ("SHADOW","SUSPENDED","RECOVERY")
            eligible = active and score>=self.env.sniper_telegram_min_score
            if not eligible and not preview_only:
                reason = ("RISK_LOCK" if not safe else target_check["status"] if target_check and target_check["status"]!="PASS"
                          else health["state"] if fusion.key(sig) in excluded
                          else "SHADOW" if decision["status"]!="ACTIVE" or sig.grade=="SHADOW"
                          else health["state"] if not active else "BELOW_THRESHOLD")
                self.reject(sig, reason)
            summary("Đủ điều kiện" if eligible else "Chỉ quan sát",score,eligible,components=components,
                     decision_action=sig.side if eligible else "QUAN SÁT",best_setup=sig.setup_name)
            if not preview_only and eligible and a.cross_enabled:
                self.batch.append(plan)
                if len(self.batch)==1:
                    self.spawn(self.rank())
            if not eligible:
                continue
            grade = "S" if score>=90 and sig.confluent_schools_count>=2 else "A+" if score>=80 else "A" if score>=68 else "B"
            plan.update(current_price=target.best_ask if sig.side=="LONG" else target.best_bid,
                        show_tp2=extension_possible(plan,ctx,candles,cvd),
                        display=dict(grade=grade,alignment=ctx["alignment"],phase=ctx.get("phase"),
                                     btc=btc_context.shock_state,cvd=cvd.get("cvd_60s_usd",0),spread=book["spread_bps"]))
            preview = ticket(plan,approved)
            card = dict(data,paper_enabled=bool(a.cross_enabled),fusion=match,target_check=target_check,context=ctx,components=components,health=health,confluence_score=score,signal_id=identity,exchange="mexc",strategy_version="10.1",telegram_preview=preview,
                stop_loss=plan["stop"],tp1=plan["tp1"],tp2=plan["tp2"],tp1_close_pct=100,tp2_reference_only=True,
                show_tp2=plan["show_tp2"],grade=grade,net_rr=plan["net_rr"],min_net_rr=MIN_NET_RR,exit_policy="TP1_FULL",
                tp1_distance_pct=abs(plan["tp1"]/plan["entry_estimate"]-1)*100,
                suggested_notional_usd=plan["qty"]*plan["entry_estimate"],suggested_leverage=plan["leverage_setting"],
                suggested_margin_usd=plan["qty"]*plan["entry_estimate"]/plan["leverage_setting"],
                risk_pct=plan["expected_risk"]/10,sl_distance_pct=abs(plan["stop"]/plan["entry_estimate"]-1)*100,
                rr_tp1=abs(plan["tp1"]-plan["entry_estimate"])/abs(plan["stop"]-plan["entry_estimate"]),
                rr_tp2=abs(plan["tp2"]-plan["entry_estimate"])/abs(plan["stop"]-plan["entry_estimate"]),
                cost_source=fee_source,fee_rate=fee,estimated_roundtrip_fee_usd=2*fee*plan["qty"]*plan["entry_estimate"],margin_mode="CROSS",telegram_sent=False,entry_price=plan["entry_estimate"])
            if not preview_only:
                self.store.db.execute("INSERT OR IGNORE INTO sniper_cards VALUES(?,?,?)",(identity,approved,encode(card)))
                if dispatch and not paper_only and a.sniper_enabled and self.safe():
                    if timing.get("scheduled"):
                        self.spawn(self.queue_publication(plan,card))
                    else:
                        publications.append((plan,card))
            cards.append(card)
        if publications:
            await asyncio.gather(*(self.queue_publication(plan,card) for plan,card in publications))
        if best is not None:
            self.row(sym, best[1], **best[2])
        return cards

    @staticmethod
    def priority(plan):
        ev = plan["health"]["ev"] if plan["health"]["clusters"]>=30 else 0
        return (ev or 0,plan["components"]["execution"],plan["score"])

    async def queue_publication(self, plan, card):
        waiter = asyncio.get_running_loop().create_future()
        self.telegram_batch.append((plan,card,waiter))
        if len(self.telegram_batch)==1:
            self.spawn(self.flush_publications())
        try:
            return await asyncio.wait_for(waiter, max(.1,plan["deadline"]-utc()+.2))
        except asyncio.TimeoutError:
            self.counts["queue_timeout"] += 1
            return False

    async def flush_publications(self):
        await asyncio.sleep(.08)
        group,self.telegram_batch = self.telegram_batch,[]
        valid = []
        for plan,card,waiter in group:
            try:
                key = (-plan["deadline"],*self.priority(plan))
                if not all(math.isfinite(v) for v in key):
                    raise ValueError("invalid priority")
                valid.append((key,plan,card,waiter))
            except Exception:
                self.counts["queue_errors"] += 1
                if not waiter.done():
                    waiter.set_result(False)
        for _,plan,card,waiter in sorted(valid,key=lambda row:row[0],reverse=True):
            if waiter.done():
                continue
            try:
                if utc() >= plan["deadline"]:
                    self.expired(plan,card)
                elif (self.safe() and self.app.sniper_enabled
                      and self.app.intel_shield.evaluate_trade_safety(plan["symbol"],plan["side"]).sniper_level!="HARD_BLOCK"):
                    self.spawn(self.deliver(plan,card,waiter))
                    await asyncio.sleep(.04)
                    continue
            except Exception:
                self.counts["queue_errors"] += 1
                log.exception("Sniper queue rejected %s",plan.get("id"))
            if not waiter.done():
                waiter.set_result(False)

    async def deliver(self,plan,card,waiter):
        try:
            await self.publish(plan,card)
        except Exception:
            self.counts["delivery_errors"] += 1
            log.exception("Sniper delivery failed %s",plan.get("id"))
        finally:
            if not waiter.done():
                waiter.set_result(bool(card.get("telegram_sent")))

    def expired(self,plan,card):
        card["delivery"] = "SIGNAL_EXPIRED"
        self.counts["signal_expired"] += 1
        self.store.db.execute("UPDATE sniper_cards SET payload=? WHERE id=?",(encode(card),plan["id"]))
        self.store.db.execute("INSERT OR IGNORE INTO sniper_rejections VALUES(?,?,?,?,?,?,?,?)",
            (plan["id"],utc(),plan["symbol"],"SIGNAL_EXPIRED",plan["setup"],plan["timeframe"],plan["side"],plan["score"]))

    async def refresh_delivery_plan(self,plan,card):
        snap = self.store.load_snapshot(plan["id"])
        if not snap:
            raise ValueError("MISSING_SNAPSHOT")
        if (not self.safe() or not self.app.sniper_enabled
                or self.app.intel_shield.evaluate_trade_safety(plan["symbol"],plan["side"]).sniper_level=="HARD_BLOCK"):
            raise ValueError("RISK_OR_NEWS_CHANGED")
        src_ob,ob = await asyncio.gather(asyncio.wait_for(self.feed.depth("binance",plan["symbol"]),2.5),
                                          asyncio.wait_for(self.feed.depth("mexc",plan["symbol"]),2.5))
        levels(src_ob,plan["symbol"],"binance",utc())
        book = levels(ob,plan["symbol"],"mexc",utc())
        book["basis_bps"] = (ob.mid_price/src_ob.mid_price-1)*10000
        book["bid_basis_bps"] = (ob.best_bid/src_ob.best_bid-1)*10000
        book["ask_basis_bps"] = (ob.best_ask/src_ob.best_ask-1)*10000
        snap["book"] = book
        snap["min_net_rr"] = plan.get("min_net_rr",MIN_NET_RR)
        result = replay(snap)
        if result.get("status") != "ACTIVE" or "plan" not in result:
            status = result.get("status","INVALID")
            card["delivery_reason"] = ("R:R sau phí "+format(result["risk_check"].get("net_rr",0),".3f")+"R"
                                       if status in ("NET_RR_LOW","NET_RR_OR_MARGIN") and result.get("risk_check")
                                       else status)
            raise ValueError("PRE_SEND_"+status)
        fresh = dict(plan)
        fresh.update(result["plan"])
        for name in ("id","market_event_id","market_snapshot_id","signal_cluster_id","score","components",
                     "conditions","exposure","deadline","event_time","approved_at","detected_at","health",
                     "display","show_tp2","fusion","target_check","version","fee_source","paper"):
            if name in plan:
                fresh[name] = plan[name]
        fresh["quote_at"] = book["stamp"]
        if fresh.get("display"):
            fresh["display"] = dict(fresh["display"],spread=book["spread_bps"])
        fresh["current_price"] = ob.best_ask if fresh["side"]=="LONG" else ob.best_bid
        card.update(stop_loss=fresh["stop"],tp1=fresh["tp1"],tp2=fresh["tp2"],tp1_close_pct=100,
                    entry_price=fresh["entry_estimate"],entry_low=fresh["low"],entry_high=fresh["high"],
                    max_chase_price=fresh["chase"],net_rr=fresh["net_rr"],min_net_rr=fresh.get("min_net_rr",MIN_NET_RR),
                    risk_pct=fresh["expected_risk"]/10,suggested_notional_usd=fresh["qty"]*fresh["entry_estimate"],
                    suggested_margin_usd=fresh["qty"]*fresh["entry_estimate"]/fresh["leverage_setting"],
                    fee_rate=fresh["fee"],estimated_roundtrip_fee_usd=2*fresh["fee"]*fresh["qty"]*fresh["entry_estimate"],
                    current_price=fresh["current_price"],
                    rr_tp1=abs(fresh["tp1"]-fresh["entry_estimate"])/abs(fresh["stop"]-fresh["entry_estimate"]),
                    rr_tp2=abs(fresh["tp2"]-fresh["entry_estimate"])/abs(fresh["stop"]-fresh["entry_estimate"]))
        if "display" in fresh:
            card["telegram_preview"] = ticket(fresh,utc())
        return fresh,card

    async def publish(self,plan,card):
        symbol,key = plan["symbol"],plan["id"]
        start = utc()
        if start>=plan["deadline"]:
            self.expired(plan,card)
            return
        try:
            plan,card = await asyncio.wait_for(self.refresh_delivery_plan(plan,card),
                                                min(2.5,max(.05,plan["deadline"]-utc())))
        except Exception as exc:
            card["delivery"] = "PRE_SEND_REJECTED"
            card["delivery_reason"] = str(exc)[:160]
            self.store.db.execute("UPDATE sniper_cards SET payload=? WHERE id=?",(encode(card),key))
            self.store.release(symbol,key)
            self.counts["pre_send_rejected"] += 1
            return
        if not self.store.reserve(symbol,key,utc(),self.env.sniper_symbol_cooldown_seconds,self.env.sniper_max_alerts_per_hour):
            card["delivery"] = "RATE_LIMITED"
            self.counts["rate_limited"] += 1
            self.store.db.execute("UPDATE sniper_cards SET payload=? WHERE id=?",(encode(card),key))
            return
        receipt = {}
        card["delivery"] = "UNKNOWN"
        try:
            remaining = plan["deadline"]-utc()
            if remaining<=0:
                self.expired(plan,card)
                self.store.release(symbol,key)
                return
            if "display" in plan:
                card["telegram_preview"] = ticket(plan,utc())
            delivered = False
            delivery_unknown = False
            while utc() < plan["deadline"]:
                receipt = {}
                try:
                    delivered = await asyncio.wait_for(self.app.telegram.send_message(card["telegram_preview"],
                        category="manual_sniper",chat_id_override=self.env.resolved_sniper_chat_id,receipt=receipt),
                        plan["deadline"]-utc())
                except asyncio.TimeoutError:
                    self.counts["delivery_unknown"] += 1
                    delivery_unknown = True
                    break
                if delivered:
                    break
                retry_after = receipt.get("retry_after")
                if retry_after is None:
                    if receipt.get("uncertain"):
                        self.counts["delivery_unknown"] += 1
                        delivery_unknown = True
                    break
                if utc()+retry_after >= plan["deadline"]:
                    break
                await asyncio.sleep(retry_after)
                try:
                    plan,card = await asyncio.wait_for(self.refresh_delivery_plan(plan,card),
                                                        min(2.5,max(.05,plan["deadline"]-utc())))
                except Exception as exc:
                    card["delivery"] = "PRE_SEND_REJECTED"
                    card["delivery_reason"] = str(exc)[:160]
                    break
            if delivered:
                sent = utc()
                card.update(telegram_sent=True,sent_at=sent,delivery="SENT",telegram_latency_ms=round(1000*(sent-start)))
                self.app.sniper_cooldown.record_sent("sniper:"+symbol)
                if self.app.ai.is_available and receipt.get("message_id"):
                    self.spawn(self.debate(key,receipt["message_id"]))
            elif delivery_unknown or receipt.get("uncertain"):
                card["delivery"] = "UNKNOWN"
            elif not receipt.get("uncertain"):
                if card.get("delivery") != "PRE_SEND_REJECTED":
                    card["delivery"] = "RATE_LIMITED" if receipt.get("retry_after") else "FAILED"
                self.store.release(symbol,key)
        finally:
            self.store.db.execute("UPDATE sniper_cards SET payload=? WHERE id=?",(encode(card),key))
            self.spawn(self.app.broadcast_ws(dict(type="sniper_update",timestamp=datetime.now(timezone.utc).isoformat(),
                                                  latest_signal=card)))

    async def rank(self):
        await asyncio.sleep(.8)
        batch,self.batch = self.batch,[]
        # Reserve the risk of pending candidates in rank order, even when quotes return out of order.
        selected = self.store.active("Algorithm")
        for plan in sorted(batch,key=self.priority,reverse=True):
            reason = None
            if not self.safe() or not self.app.cross_enabled:
                reason = "RISK_LOCK"
            elif utc() >= plan["deadline"]:
                reason = "SIGNAL_EXPIRED"
            elif utc()-plan["quote_at"]>3:
                reason = "STALE_QUOTE"
            elif any(x["symbol"]==plan["symbol"] for x in selected):
                reason = "SYMBOL_BUSY"
            elif sum(x["budget"] for x in selected)+plan["budget"]>60:
                reason = "PORTFOLIO_LIMIT"
            else:
                cluster = [x for x in selected if x["side"]==plan["side"] and same_exposure(x, plan)]
                if sum(x["budget"] for x in cluster)+plan["budget"]>40:
                    reason = "CLUSTER_LIMIT"
            if reason:
                self.store.db.execute("INSERT OR IGNORE INTO sniper_rejections VALUES(?,?,?,?,?,?,?,?)",
                    (plan["id"],utc(),plan["symbol"],"Algorithm · "+reason,plan["setup"],
                     plan["timeframe"],plan["side"],plan["score"]))
                continue
            if self.store.stage("Algorithm",plan,utc()):
                selected.append(plan)
        if batch:
            self.stats_cache = None
            self.spawn(self.app.broadcast_ws(dict(type="sniper_update",paper_state="RANKED")))

    async def debate(self,key,message_id):
        row = None
        snap = json.loads(row[0])
        prompt = "Đánh giá dữ liệu sau. Chỉ trả APPROVE, CAUTION hoặc REJECT. "+encode(
            {k:snap[k] for k in ("context","cvd","obi","decision","news")})
        start = utc()
        try:
            verdict = (await self.app.ai._call_provider(prompt) or "").strip().upper()
        except Exception:
            verdict = "UNAVAILABLE"
        if verdict not in ("APPROVE","CAUTION","REJECT"):
            verdict = "UNAVAILABLE"
        self.store.db.execute("INSERT OR IGNORE INTO sniper_ai VALUES(?,?,?,?,?)",
            (key,start,utc(),verdict,self.env.ai_provider+":"+self.env.ai_model+":v10.1-p1"))
        if verdict!="UNAVAILABLE" and self.app.sniper_enabled and utc()<snap["decision"]["plan"]["expires"]:
            await self.app.telegram.send_message("AI tham khảo · "+verdict,category="manual_sniper",
                chat_id_override=self.env.resolved_sniper_chat_id,reply_to=message_id)

    def health(self, setup, target=None, before=None):
        rows = self.store.db.execute("""SELECT json_extract(body,'$.signal_cluster_id'),
            json_extract(body,'$.realized_r'),json_extract(body,'$.conditions'),
            json_extract(body,'$.symbol'),json_extract(body,'$.net_rr'),json_extract(body,'$.min_net_rr')
            FROM paper_trades WHERE wallet='Algorithm' AND state='CLOSED'
            AND NOT coalesce(json_extract(body,'$.funding_gap'),0)
            AND NOT coalesce(json_extract(body,'$.post_fill_gap'),0)
            AND json_extract(body,'$.version') IN ('9.0','10.0','10.1') AND json_extract(body,'$.exit_policy')='TP1_FULL'
            AND json_extract(body,'$.setup')=? AND json_extract(body,'$.resolved_at')<?
            ORDER BY json_extract(body,'$.resolved_at'),id""",(setup, utc() if before is None else before))
        history = []
        for key,r,context_json,symbol,net_rr,min_rr in rows:
            target_conditions = json.loads(context_json) if context_json else {}
            target_conditions.setdefault("symbol",symbol or "UNKNOWN")
            target_conditions.setdefault("setup",setup)
            target_conditions.setdefault("setup",setup)
            target_conditions.setdefault("risk_policy","TP1_FULL/"+format(min_rr if min_rr is not None else 1.0,".2f"))
            target_conditions.setdefault("rr_band",risk_band(net_rr) if net_rr is not None else "INVALID")
            history.append((key,r,target_conditions))
        locked = self.app.repo.load_learning_state("technical_lock:"+setup)=="true"
        return conditioned_health(history, target, locked)

    async def monitor(self):
        while True:
            groups = defaultdict(list)
            for p in self.store.active():
                groups[p["symbol"]].append(p)
            for sym, group in groups.items():
                running = self.quote_jobs.get(sym)
                if running is None or running.done():
                    task = asyncio.create_task(self.quote(sym,group),name="sniper-quote:"+sym)
                    self.quote_jobs[sym] = task
                    self.tasks.add(task)
                    def done(t, symbol=sym):
                        self.tasks.discard(t)
                        if self.quote_jobs.get(symbol) is t:
                            self.quote_jobs.pop(symbol,None)
                        if not t.cancelled() and t.exception():
                            log.exception("Sniper quote worker %s",symbol,exc_info=t.exception())
                    task.add_done_callback(done)
            await asyncio.sleep(1)

    async def refresh_funding(self,sym):
        try:
            adapter = self.app.hub._adapters["mexc"]
            funding = await asyncio.wait_for(adapter.fetch_funding(sym),2)
            if (funding and funding.next_funding_time and funding.next_funding_time.timestamp()>utc()
                    and math.isfinite(funding.funding_rate)):
                self.funding[sym] = (funding.next_funding_time.timestamp(),funding.funding_rate)
                self.store.db.execute("INSERT OR REPLACE INTO sniper_funding VALUES(?,?,?)",
                                      (sym,*self.funding[sym]))
        except Exception as exc:
            log.debug("Funding refresh %s: %s",sym,type(exc).__name__)

    def ensure_funding_refresh(self,sym):
        job = self.funding_jobs.get(sym)
        if job is None or job.done():
            task = asyncio.create_task(self.refresh_funding(sym),name="sniper-funding:"+sym)
            self.funding_jobs[sym] = task
            self.tasks.add(task)
            def done(t, symbol=sym):
                self.tasks.discard(t)
                if self.funding_jobs.get(symbol) is t:
                    self.funding_jobs.pop(symbol,None)
            task.add_done_callback(done)

    async def quote(self,sym,group):
        book,mark,due = None,None,None
        # A schedule first seen after the fill cannot prove an earlier funding interval.
        had_schedule = sym in self.funding
        try:
            adapter = self.app.hub._adapters["mexc"]
            ob,ticker = await asyncio.gather(
                asyncio.wait_for(self.feed.depth("mexc",sym),2),
                asyncio.wait_for(adapter.fetch_ticker(sym,MarketType.FUTURES),1),
                return_exceptions=True)
            if not isinstance(ticker,BaseException) and ticker and ticker.mark_timestamp and 0<=utc()-ticker.mark_timestamp.timestamp()<=3:
                mark = ticker.mark_price
            try:
                if isinstance(ob,BaseException):
                    raise ValueError("MARKET_DATA_UNAVAILABLE")
                book = levels(self.feed.latest("mexc",sym,ob),sym,"mexc",utc())
            except ValueError:
                self.counts["paper_depth_retry"] += 1
                book = levels(await asyncio.wait_for(self.feed.depth("mexc",sym),2),sym,"mexc",utc())
            previous = self.funding.get(sym)
            if previous and previous[0]<=utc():
                due = previous
            if not previous or due:
                self.ensure_funding_refresh(sym)
        except Exception as exc:
            log.debug("Paper %s %s",sym,type(exc).__name__)
        for p in group:
            qty = p.get("remaining",p["qty"])
            try:
                if p["state"]!="SIMULATED_FILLED" and (p["wallet"] not in WALLETS or
                    not self.safe() or not self.app.cross_enabled
                    or self.app.intel_shield.evaluate_trade_safety(sym,p["side"]).sniper_level=="HARD_BLOCK"):
                    with self.store.atomic():
                        self.store._save(p,"INVALIDATED",utc(),reason="RISK_LOCK" if p["wallet"] in WALLETS else "WALLET_RETIRED")
                    if p["wallet"] in WALLETS:
                        self.spawn(self.app.broadcast_ws(dict(type="sniper_update",signal_id=p["id"],paper_state="INVALIDATED")))
                    continue
                missing = not had_schedule or (due is not None and self.funding.get(sym)==due and utc()-due[0]>8)
                if due and (not mark or not book or book["stamp"]<due[0] or utc()-due[0]>8 or utc()-book["stamp"]>3):
                    missing = missing or p.get("funded_at",p.get("simulated_filled_at") or utc()) < due[0]
                if missing and p["state"]=="SIMULATED_FILLED" and not p.get("funding_gap"):
                    with self.store.atomic():
                        self.store.db.execute("UPDATE paper_trades SET body=json_set(body,'$.funding_gap',1) WHERE wallet=? AND id=?",
                                              (p["wallet"],p["id"]))
                        self.store.db.execute("INSERT INTO sniper_events(id,wallet,at,state,data) VALUES(?,?,?,?,?)",
                                              (p["id"],p["wallet"],utc(),"FUNDING_GAP",encode(dict(due=due[0] if due else None))))
                outcome = self.store.observe(p["wallet"],p["id"],utc(),book and book["stamp"],
                    book and vwap(book["asks"],qty),book and vwap(book["bids"],qty),mark,
                    funding=due if due and utc()-due[0]<=8 else None,
                    exit_levels=book and book["bids" if p["side"]=="LONG" else "asks"])
                if p["wallet"]=="Algorithm" and outcome and outcome not in (p["state"],"MARKET_DATA_UNAVAILABLE"):
                    self.stats_cache = None
                    self.spawn(self.app.broadcast_ws(dict(type="sniper_update",signal_id=p["id"],paper_state=outcome)))
                if outcome == "SIMULATED_FILLED" and sym not in self.funding and p["state"]!="SIMULATED_FILLED":
                    self.store.db.execute("UPDATE paper_trades SET body=json_set(body,'$.funding_gap',1) WHERE wallet=? AND id=?",
                                          (p["wallet"],p["id"]))
            except Exception:
                log.exception("Paper settlement failed %s",p["id"])

    def cards(self, signal_id=None):
        # Telegram delivery is independent of simulated execution.
        sql = """SELECT c.payload,p.body,r.reason FROM sniper_cards c
            LEFT JOIN paper_trades p ON p.id=c.id AND p.wallet='Algorithm'
            LEFT JOIN sniper_rejections r ON r.id=c.id"""
        if signal_id is not None:
            sql += " WHERE c.id=?"
        rows = self.store.db.execute(sql+" ORDER BY c.at DESC LIMIT 200",
                                     (signal_id,) if signal_id is not None else ())
        cards = []
        for payload,body,reason in rows:
            card = json.loads(payload)
            trade = json.loads(body) if body else {}
            if trade:
                card.update(outcome_status=trade["state"],exit_reason=trade.get("outcome"),
                            fill_price=trade.get("entry"),exit_price=trade.get("exit"),
                            net_usdt=trade.get("net") if trade["state"]=="CLOSED" else None,
                            fees_usdt=trade.get("fees"),filled_at=trade.get("simulated_filled_at"),
                            resolved_at=trade.get("resolved_at"),realized_r=trade.get("realized_r"),
                            post_fill_gap=bool(trade.get("post_fill_gap")),funding_gap=bool(trade.get("funding_gap")),
                            suggested_leverage=trade["leverage_setting"],stop_loss=trade["stop"],
                            tp1=trade["tp1"],tp2=trade["tp2"],entry_low=trade["low"],entry_high=trade["high"],
                            max_chase_price=trade["chase"],entry_price=trade.get("entry") or trade["entry_estimate"])
            else:
                card.update(outcome_status="REJECTED" if reason else "SIGNAL_ONLY",
                            paper_reason=reason)
            entry = card.get("entry_price")
            if entry:
                for name,price in (("sl","stop_loss"),("tp1","tp1"),("tp2","tp2")):
                    if card.get(price):
                        distance = abs(card[price]/entry-1)*100
                        card[name+"_distance_pct"] = distance
                        card["expected_"+name+"_roe_pct"] = distance*card["suggested_leverage"]
            cards.append(card)
        return cards

    def rejection_details(self, key):
        if key in self.risk_details:
            return self.risk_details[key]
        snap = self.store.load_snapshot(key)
        if not snap:
            return []
        try:
            result = snap.get("decision") or {}
            if result.get("status")=="NET_RR_OR_MARGIN" and snap.get("exit_policy")=="TP1_FULL":
                result = replay(dict(snap,risk_diagnostics=True))
            details = risk_messages(result) if result.get("risk_check") else []
        except (ValueError, TypeError, KeyError, AttributeError, IndexError, ArithmeticError):
            return []
        if len(self.risk_details) >= 100:
            self.risk_details.pop(next(iter(self.risk_details)))
        self.risk_details[key] = details
        return details

    def diagnostics(self):
        now = utc()
        if self.stats_cache and now-self.stats_cache["at"] < 15:
            return self.stats_cache
        reasons = [dict(row) for row in self.store.db.execute("""
            SELECT reason, sum(at>=?) h1, sum(at>=?) h6, count(*) h24
            FROM sniper_rejections WHERE at>=? GROUP BY reason ORDER BY h24 DESC, reason
            """,(now-3600,now-21600,now-86400))]
        groups = {}
        rows = self.store.db.execute("""
            SELECT wallet,json_extract(body,'$.setup'),json_extract(body,'$.score'),
                   json_extract(body,'$.net')
            FROM paper_trades WHERE wallet='Algorithm' AND state='CLOSED'
              AND NOT coalesce(json_extract(body,'$.post_fill_gap'),0)
              AND NOT coalesce(json_extract(body,'$.funding_gap'),0)
            ORDER BY json_extract(body,'$.resolved_at'),id""")
        for wallet,setup,score,net in rows:
            if net is None or not math.isfinite(net):
                continue
            band = ("—" if score is None else "<70" if score<70 else "70–<75" if score<75
                    else "75–<80" if score<80 else "80–<85" if score<85 else "85–<90" if score<90 else "90–100")
            for kind,label in (("score",band),("setup",setup or "—")):
                g = groups.setdefault((wallet,kind,label),dict(wallet=wallet,kind=kind,label=label,
                    n=0,wins=0,net=0,peak=0,drawdown=0))
                g["n"] += 1
                g["wins"] += int(net>0)
                g["net"] += net
                g["peak"] = max(g["peak"],g["net"])
                g["drawdown"] = max(g["drawdown"],g["peak"]-g["net"])
        self.stats_cache = dict(at=now,reasons=reasons,groups=list(groups.values()))
        return self.stats_cache

    def dashboard(self):
        wallets = [self.store.summary(w) for w in WALLETS]
        rejected = [dict(row) for row in self.store.db.execute(
            """SELECT id,at,symbol,reason,setup,timeframe,side,score
               FROM sniper_rejections ORDER BY at DESC LIMIT 50""")]
        for item in rejected:
            if item["reason"] not in ("NET_RR_OR_MARGIN","NET_RR_LOW","MAINTENANCE_LIMIT"):
                continue
            details = self.rejection_details(item["id"])
            if details:
                item["details"] = details
        recent = []
        for row in self.store.db.execute("""SELECT body FROM paper_trades WHERE wallet='Algorithm' AND state='CLOSED'
              ORDER BY json_extract(body,'$.resolved_at') DESC LIMIT 50"""):
            trade = json.loads(row[0])
            recent.append({key:trade.get(key) for key in ("id","entry","exit","net","wallet","symbol","setup","post_fill_gap","funding_gap",
                "mfe_r","mae_r","outcome","realized_r","resolved_at","side","timeframe","conditions")})
        for wallet in wallets:
            for item in wallet["positions"]:
                item.pop("exposure", None)
        intel = self.app.intel_shield.snapshot()
        fresh = bool(intel.updated_at and intel.sources_ok and 0<=utc()-intel.updated_at.timestamp()<=900)
        return dict(diagnostics=self.diagnostics(),news_fresh=fresh,version="10.1",min_net_rr=MIN_NET_RR,hourly_limit=self.env.sniper_max_alerts_per_hour,symbol_cooldown=self.env.sniper_symbol_cooldown_seconds,scan_performance=dict(timeout_seconds=MAX_SCAN_SECONDS,counts=dict(self.counts),
                    feeds=dict(self.feed.hits),recent=list(self.timings)[-40:]),rejected=rejected,recent_closed=recent,threshold=self.env.sniper_telegram_min_score,balance=wallets[0]["equity"],
                    latency=latency(self.store.db), wallets=wallets,default_taker_bps=self.env.sniper_default_taker_bps,fee_pairs=sorted(self.env.sniper_web_fees_bps))
