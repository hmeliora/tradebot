import asyncio
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock

import pytest

from binhphap.sniper import runtime, fast_feed
from binhphap.sniper.fast_feed import snapshot,closing_frames
from binhphap.sniper.portfolio import Portfolio


@pytest.fixture
def scanner(tmp_path):
    env=NS(sniper_symbol_cooldown_seconds=300,sniper_max_alerts_per_hour=6,resolved_sniper_chat_id="fake")
    app=NS(config=NS(resolved_db_path=tmp_path/"test.sqlite",env=env),recent_sniper_scan_log=[],
           broadcast_ws=AsyncMock(),telegram=NS(send_message=AsyncMock(return_value=True)),
           ai=NS(is_available=False),sniper_cooldown=NS(record_sent=lambda *args:None))
    r=runtime.SniperRuntime(app)
    yield r
    r.store.db.close()


@pytest.mark.parametrize("at,expected",[(60,["1m"]),(180,["1m","3m"]),(300,["1m","5m"]),(900,["1m","3m","5m"])])
def test_frame_close(at,expected):
    assert closing_frames(at)==expected


@pytest.mark.asyncio
async def test_deadline_includes_worker_queue(scanner,monkeypatch):
    monkeypatch.setattr(runtime,"utc",lambda:64.97)
    monkeypatch.setattr(runtime,"MAX_SCAN_SECONDS",.08)
    scanner.pool=asyncio.Semaphore(0)
    scanner.coin=AsyncMock()
    assert await scanner.scan(["A"],True,end=60)==[]
    scanner.coin.assert_not_awaited()
    assert scanner.counts["SCAN_TIMEOUT"]==1
    scanner.pool.release()
    monkeypatch.setattr(runtime,"utc",lambda:906)
    scanner.coin.return_value=[]
    await scanner.scan(["B"],True,end=900)
    scanner.coin.assert_awaited_once()


@pytest.mark.asyncio
async def test_publication_age_and_cap(scanner,monkeypatch):
    scanner.refresh_delivery_plan=AsyncMock(side_effect=lambda plan,card:(plan,card))
    monkeypatch.setattr(runtime,"utc",lambda:906)
    def plan(k,tf):
        return dict(symbol=str(k),id=str(k),deadline=900+fast_feed.WINDOW[tf],timeframe=tf,
                    event_time=900,setup="TEST",side="LONG",score=90,detected_at=901,approved_at=902)
    late={}
    await scanner.publish(plan("late","1m"),late)
    assert late["delivery"]=="SIGNAL_EXPIRED"
    await asyncio.gather(*(scanner.publish(plan(k,"3m"),dict(telegram_preview="mock")) for k in range(7)))
    assert scanner.app.telegram.send_message.await_count==6
    assert scanner.store.db.execute("SELECT count(*) FROM sniper_hourly").fetchone()[0]==6
    await asyncio.sleep(0)


def test_hourly_persistent_release_and_expiry(tmp_path):
    path=tmp_path/"hour.sqlite"
    p=Portfolio(path)
    assert p.reserve("A","first",1,300,1)
    p.db.close()
    p=Portfolio(path)
    assert not p.reserve("B","second",10,300,1)
    p.release("A","first")
    assert p.reserve("B","second",12,300,1)
    assert not p.reserve("C","third",3611,300,1)
    assert p.reserve("C","third",3612,300,1)
    p.db.close()


@pytest.mark.asyncio
async def test_public_depth_stale_fallback_units_and_contract(scanner,monkeypatch):
    raw=dict(symbol="A/USDT:USDT",timestamp=900000,bids=[[99,20]],asks=[[100,10]])
    market=dict(linear=True,swap=True,contractSize=.1,symbol=raw["symbol"])
    book=snapshot("mexc","A/USDT",raw,market)
    assert book.bids[0].amount==2
    with pytest.raises(ValueError):
        snapshot("mexc","B/USDT",raw,market)
    scanner.feed.books["mexc","A/USDT"]=book
    method=AsyncMock(return_value=None)
    scanner.app.hub=NS(_adapters={"mexc":NS(fetch_orderbook=method)})
    monkeypatch.setattr(fast_feed,"utc",lambda:900.5)
    assert await scanner.feed.depth("mexc","A/USDT") is book
    method.assert_not_awaited()
    monkeypatch.setattr(fast_feed,"utc",lambda:902)
    assert await scanner.feed.depth("mexc","A/USDT") is None
    method.assert_awaited_once()


@pytest.mark.asyncio
async def test_shared_metadata_requests(scanner,monkeypatch):
    method=AsyncMock(return_value={"min_qty":1})
    scanner.app.hub=NS(_adapters={"mexc":NS(fetch_contract_risk_parameters=method)})
    monkeypatch.setattr(fast_feed,"utc",lambda:900)
    await asyncio.gather(*(scanner.feed.reference("meta","A") for _ in range(10)))
    method.assert_awaited_once()
    monkeypatch.setattr(fast_feed,"utc",lambda:1201)
    await scanner.feed.reference("meta","A")
    assert method.await_count==2


@pytest.mark.asyncio
async def test_unknown_receipt_keeps_slot_and_prevents_retry(scanner,monkeypatch):
    scanner.refresh_delivery_plan=AsyncMock(side_effect=lambda plan,card:(plan,card))
    monkeypatch.setattr(runtime,"utc",lambda:904.98)
    async def delayed(*args,**kwargs):
        await asyncio.sleep(.3)
        return True
    scanner.app.telegram.send_message=delayed
    card={"telegram_preview":"mock"}
    plan=dict(symbol="X",id="X",deadline=905,timeframe="1m",event_time=900)
    await scanner.publish(plan,card)
    assert card["delivery"]=="UNKNOWN"
    assert not scanner.store.reserve("X","Y",905,300,6)
    assert not scanner.store.db.execute("SELECT 1 FROM sniper_forward").fetchone()
    await asyncio.sleep(0)


@pytest.mark.asyncio
async def test_hourly_close_joins_cache_without_triggering_m1():
    from binhphap.intel.realtime_stream import RealtimeMarketStream
    stream=RealtimeMarketStream()
    await stream._market_message(dict(data=dict(e="kline",s="SOLUSDT",k=dict(
        i="1h",t=3600000,x=True,o="100",h="101",l="99",c="100",v="50"))))
    assert len(stream.closed_bars["SOL/USDT","1h"])==1
    assert stream.closed_queue.empty()


@pytest.mark.asyncio
async def test_stalled_symbol_does_not_expire_independent_frames(scanner,monkeypatch):
    scanner.refresh_delivery_plan=AsyncMock(side_effect=lambda plan,card:(plan,card))
    """M1 has expired at +6s. Both higher-frame plans still enter the real publication queue."""
    monkeypatch.setattr(runtime,"utc",lambda:906)
    scanner.app.sniper_enabled=True
    scanner.app.risk=NS(state=NS())
    scanner.app.intel_shield=NS(evaluate_trade_safety=lambda *a:NS(sniper_level="CLEAR"))
    cards={tf:dict(telegram_preview="mock",telegram_sent=False) for tf in fast_feed.WINDOW}
    def plan(tf):
        return dict(symbol=tf,id=tf,deadline=900+fast_feed.WINDOW[tf],timeframe=tf,event_time=900,
                    setup="TEST",side="LONG",score=90,detected_at=906,approved_at=906,quote_at=906,
                    health={"clusters":0},components={"execution":90},expires=960)
    await asyncio.gather(*(scanner.queue_publication(plan(tf),card) for tf,card in cards.items()))
    assert cards["1m"]["delivery"]=="SIGNAL_EXPIRED"
    assert cards["3m"]["delivery"]==cards["5m"]["delivery"]=="SENT"
    assert scanner.app.telegram.send_message.await_count==2
    await asyncio.gather(*list(scanner.tasks))


@pytest.mark.asyncio
async def test_bad_ticket_isolated_and_distinct_same_symbol_sent(scanner,monkeypatch):
    scanner.refresh_delivery_plan=AsyncMock(side_effect=lambda plan,card:(plan,card))
    monkeypatch.setattr(runtime,"utc",lambda:901)
    scanner.env.sniper_max_alerts_per_hour=0
    scanner.env.sniper_symbol_cooldown_seconds=0
    scanner.app.sniper_enabled=True
    scanner.app.risk=NS(state=NS())
    scanner.app.intel_shield=NS(evaluate_trade_safety=lambda *a:NS(sniper_level="CLEAR"))
    def plan(tf,score,ev):
        return dict(symbol="SOL/USDT",id=tf,deadline=900+fast_feed.WINDOW[tf],timeframe=tf,event_time=900,
                    setup="TEST",side="LONG",score=score,detected_at=901,approved_at=901,quote_at=901,
                    health={"clusters":35,"ev":ev},components={"execution":score},expires=960)
    cards=[dict(telegram_preview="mock",telegram_sent=False) for _ in range(3)]
    plans=[plan("1m",71,-.05),plan("3m",80,0),plan("5m",95,.6)]
    del plans[1]["side"]
    await asyncio.wait_for(asyncio.gather(*(scanner.queue_publication(p,c) for p,c in zip(plans,cards))),1)
    assert [c["telegram_sent"] for c in cards]==[True,False,True]
    assert scanner.counts["queue_errors"]==1
    assert not scanner.store.reserve("SOL/USDT","1m",902,0,0)
    await asyncio.gather(*list(scanner.tasks))


@pytest.mark.asyncio
async def test_slow_btc_shared_failure_and_recovery_next_close(scanner):
    scanner._load_btc=AsyncMock(side_effect=asyncio.TimeoutError())
    rows=await asyncio.gather(*(scanner.btc(900) for _ in range(40)),return_exceptions=True)
    assert all(str(r)=="BTC_CONTEXT_UNAVAILABLE" for r in rows)
    scanner._load_btc.assert_awaited_once()
    scanner._load_btc=AsyncMock(return_value=("bars","context"))
    assert await scanner.btc(960)==("bars","context")


@pytest.mark.asyncio
async def test_hot_swap_keeps_unaffected_book(scanner):
    feed=scanner.feed
    client=NS(un_watch_order_book=AsyncMock())
    jobs={}
    feed.watch=lambda *args: asyncio.sleep(10)
    try:
        feed.symbols=("A","B")
        await feed.sync_books(client,"binance",jobs)
        kept=jobs["B"]
        feed.books["binance","B"]="warm"
        feed.symbols=("B","C")
        await feed.sync_books(client,"binance",jobs)
        assert set(jobs)=={"B","C"} and jobs["B"] is kept
        assert feed.books["binance","B"]=="warm"
        client.un_watch_order_book.assert_awaited_once_with("A:USDT")
    finally:
        for job in jobs.values():
            job.cancel()
        await asyncio.gather(*jobs.values(),return_exceptions=True)


@pytest.mark.asyncio
async def test_monitor_does_not_wait_for_slow_coin(scanner,monkeypatch):
    calls=[]
    release=asyncio.Event()
    async def quote(symbol):
        calls.append(symbol)
        if symbol=="SLOW":
            await release.wait()
        return []
    import json
    for name in ("SLOW","FAST"):
        card=dict(symbol=name,sent_at=100,created_epoch=100,ttl_seconds=120,entry_price=100,side="LONG")
        scanner.store.db.execute("INSERT INTO sniper_cards VALUES(?,?,?)",(name,100,json.dumps(card)))
        scanner.store.db.execute("INSERT INTO sniper_forward VALUES(?,?)",
            (name,json.dumps(dict(status="PENDING",source="MEXC_TICKS"))))
    monkeypatch.setattr(runtime,"utc",lambda:105)
    scanner.app.fast_klines=NS(recent_deals=quote)
    task=asyncio.create_task(scanner.tick_update())
    try:
        for _ in range(30):
            if "FAST" in calls:
                break
            await asyncio.sleep(.02)
        assert "FAST" in calls and "SLOW" in calls
        assert not task.done()
    finally:
        release.set()
        task.cancel()
        await asyncio.gather(task,return_exceptions=True)
        await asyncio.sleep(0)


@pytest.mark.asyncio
async def test_telegram_429_retries_with_same_reserved_slot(scanner,monkeypatch):
    scanner.refresh_delivery_plan=AsyncMock(side_effect=lambda plan,card:(plan,card))
    import time
    start=time.monotonic()
    base=900
    monkeypatch.setattr(runtime,"utc",lambda:base+time.monotonic()-start)
    calls=0
    async def send(*args,receipt=None,**kwargs):
        nonlocal calls
        calls+=1
        if calls==1:
            receipt["retry_after"]=.05
            return False
        return True
    scanner.app.telegram.send_message=send
    plan=dict(symbol="retry",id="retry",deadline=base+5,timeframe="3m",event_time=base-1,
              detected_at=base-1,approved_at=base-1,side="LONG",expires=base+10,qty=1,partial_qty=1,
              low=99,high=101,chase=101,fee=.001,impact=.01,budget=10,leverage_setting=10,
              stop=98,tp1=103,tp2=105,mmr=.005,market_event_id="one",duration=60,setup="TEST",
              score=90,quote_at=base-1,components={"execution":90},health={"clusters":0,"ev":0})
    card={"telegram_preview":"mock"}
    await scanner.publish(plan,card)
    assert calls==2 and card["delivery"]=="SENT"
    assert scanner.store.db.execute("SELECT count(*) FROM sniper_hourly").fetchone()[0]==1


@pytest.mark.asyncio
async def test_pre_send_fresh_price_outside_entry_cancels_delivery(scanner,monkeypatch):
    from datetime import datetime,timezone
    from types import SimpleNamespace
    from binhphap.core.domain import OrderBookSnapshot
    from binhphap.core.enums import MarketType
    from binhphap.sniper.policy import replay
    now=103.0
    monkeypatch.setattr(runtime,"utc",lambda:now)
    raw=dict(signal=dict(symbol="SOL/USDT",side="LONG",timeframe="1m",setup_name="MICRO_FLAG",
        entry_low=99.9,entry_high=100.1,max_chase_price=100.1,stop_loss=99,tp1=102,tp2=103,
        time_exit_minutes=5,created_epoch=100,ttl_seconds=90),
        context=dict(atr=.5,compression="NONE",liquidity="GOOD",volatility="NORMAL",momentum="STABLE",
                     structure="TREND",alignment=dict(M1="UP",M3="UP",M5="UP",M15="UP",H1="UP")),
        meta=dict(max_leverage=20,step_size=.01,tick_size=.01,min_qty=.01,maintenance_margin_rate=.005),
        fee=.0005,book=dict(asks=[[100,200]],bids=[[99.99,200]],basis_bps=0,spread_bps=1,
                            ask_basis_bps=0,bid_basis_bps=0),cvd={"trade_count_60s":1},obi=0,news="CLEAR",
        budget=10,exit_policy="TP1_FULL",min_net_rr=.2)
    raw["signal"]["created_epoch"]=100
    raw["decision"]=replay(raw)
    plan=raw["decision"]["plan"]
    plan.update(id="fresh",deadline=150,quote_at=102,detected_at=101,approved_at=102,
                event_time=100,score=90,components={"execution":90},health={"clusters":0,"ev":0},
                conditions={},exposure={},version="10.1",fee_source="TEST",paper="ON")
    card={"telegram_preview":"should not send","delivery":"NOT_SENT"}
    scanner.store.snapshot("fresh",100,101,raw)
    scanner.store.db.execute("INSERT INTO sniper_cards VALUES('fresh',102,?)",(__import__("json").dumps(card),))
    scanner.app.sniper_enabled=True
    scanner.app.cross_enabled=False
    scanner.app.risk=SimpleNamespace(state=SimpleNamespace(paused=False,kill_switch_active=False,daily_limit_breached=False))
    scanner.app.intel_shield=SimpleNamespace(evaluate_trade_safety=lambda *_:SimpleNamespace(sniper_level="CLEAR"))
    def order(venue):
        px=120 if venue=="mexc" else 100
        return OrderBookSnapshot(timestamp=datetime.fromtimestamp(now,timezone.utc),exchange=venue,
            symbol="SOL/USDT",market_type=MarketType.FUTURES,
            bids=[dict(price=px-.01,amount=100)],asks=[dict(price=px,amount=100)])
    async def depth(venue,symbol):
        return order(venue)
    scanner.feed.depth=depth
    await scanner.publish(plan,card)
    assert scanner.app.telegram.send_message.await_count==0
    saved=__import__("json").loads(scanner.store.db.execute(
        "SELECT payload FROM sniper_cards WHERE id='fresh'").fetchone()[0])
    assert saved["delivery"]=="PRE_SEND_REJECTED"
    assert not scanner.store.db.execute("SELECT 1 FROM sniper_forward").fetchone()
