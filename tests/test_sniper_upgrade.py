import asyncio
import json
from datetime import datetime, timezone
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock

import pytest
from binhphap.core.domain import Candle
from binhphap.sniper import forward, runtime, setups
from binhphap.exchanges.shared_read import shared_read
from binhphap.ai.advisor import AIAdvisor

CARD = dict(signal_id="x",symbol="X/USDT",side="LONG",entry_price=100,entry_low=99.9,entry_high=100.1,
            fee_rate=.001,stop_loss=98,tp1=102,created_epoch=90,ttl_seconds=120,time_exit_minutes=1,
            sent_at=100,suggested_leverage=50,analysis_only=True,telegram_preview="test",confluence_score=71,setup_name="X")
PENDING = dict(status="PENDING",source="MEXC_TICKS")


def trades(*pairs):
    return [dict(p=p,t=int(1000*t)) for t,p in pairs]


@pytest.mark.parametrize("side",["LONG","SHORT"])
@pytest.mark.parametrize("first",["TP","SL"])
def test_order(side,first):
    sign = 1 if side=="LONG" else -1
    a = 2*sign if first=="TP" else -2*sign
    card = dict(CARD,side=side,tp1=100+2*sign,stop_loss=100-2*sign)
    data = trades((99,100),(101,100+.05*sign),(102,100),(103,100+a),(104,100-a),(105,100))
    state = forward.ticks(card,PENDING,data[::-1],106)
    assert (state["zone"],state["touch"],state["status"])==(101,102,first)
    assert forward.ticks(card,state,[],500)==state


def test_gap_expiry_tie_time():
    for pairs,status in [
        ([(101,100)],"GAP"),
        ([(99,100),(210,100),(211,99)],"NO_TOUCH"),
        ([(99,100),(101,100),(102,102),(102,98),(103,101)],"AMBIGUOUS"),
        ([(99,100),(101,100),(160,101),(162,102),(163,99)],"TIME")]:
        state = forward.ticks(CARD,PENDING,trades(*pairs),220)
        assert state["status"]==status
        if status=="TIME":
            assert state["net"]==.799


@pytest.mark.asyncio
async def test_sent_restart_stop_report(tmp_path,monkeypatch):
    monkeypatch.setattr(runtime,"utc",lambda:100)
    env=NS(sniper_symbol_cooldown_seconds=300,sniper_max_alerts_per_hour=6,resolved_sniper_chat_id="fake")
    app=NS(config=NS(resolved_db_path=tmp_path/"tmp.db",env=env),broadcast_ws=AsyncMock(),
           telegram=NS(send_message=AsyncMock(return_value=True)),ai=NS(is_available=False),
           sniper_cooldown=NS(record_sent=lambda *args:None),
           fast_klines=NS(recent_deals=AsyncMock(return_value=trades((99,100),(101,100),(102,101)))))
    scan=runtime.SniperRuntime(app)
    card=dict(CARD)
    plan=dict(symbol=card["symbol"],id="x",deadline=200)
    scan.store.db.execute("INSERT INTO sniper_cards VALUES('x',90,?)",(json.dumps(card),))
    scan.refresh_delivery_plan=AsyncMock(return_value=(plan,card))
    await scan.publish(plan,card)
    assert scan.cards()[0]["forward"]==PENDING
    await scan.tick_update()
    await asyncio.gather(*list(scan.tasks))
    scan.store.db.close()
    scan=runtime.SniperRuntime(app)
    assert scan.cards()[0]["forward"]["touch"]==101
    monkeypatch.setattr(runtime,"utc",lambda:104)
    app.fast_klines.recent_deals.return_value=trades((101,100),(102,101),(103,102),(104,98))
    await scan.tick_update()
    await scan.tick_update()
    assert app.fast_klines.recent_deals.await_count==2
    assert scan.cards()[0]["forward"]["status"]=="TP"
    db=scan.store.db
    assert all(r["n"]==1 and r["tp"]==1 for r in forward.report(db))
    card["entry_review"]=dict(invalid=True,end=100)
    db.execute("UPDATE sniper_cards SET payload=?",(json.dumps(card),))
    assert [r["name"] for r in forward.report(db)]==["Hủy trước chạm · giả định"]
    await asyncio.gather(*list(scan.tasks))
    db.close()


def bar(i,o=100,h=101,l=99,c=100,v=10):
    return Candle(timestamp=datetime.fromtimestamp(i*60,timezone.utc),open=o,high=h,low=l,close=c,volume=v)


@pytest.mark.parametrize("name",["SWING_RETEST","BTC_RELATIVE_BREAK","EQUAL_LEVEL_FAKEOUT","VWAP_BAND_REVERSION"])
def test_candidates(name):
    btc=[bar(i) for i in range(61)]
    bars=btc.copy()
    align={"M5":"UP","M15":"UP","H1":"UP"}
    if name=="SWING_RETEST":
        bars[49]=bar(49,h=102)
        bars[59]=bar(59,100,103,99,102.5)
        bars[60]=bar(60,102,104,101.9,103,20)
    elif name=="EQUAL_LEVEL_FAKEOUT":
        bars[45]=bar(45,l=98)
        bars[52]=bar(52,l=98)
        bars[60]=bar(60,100,101,97,101,20)
    elif name=="VWAP_BAND_REVERSION":
        align={"H1":"RANGE","M15":"RANGE"}
        bars[40:60]=[bar(i,100,102,98,102 if i%2 else 98) for i in range(40,60)]
        bars[60]=bar(60,96,98,95.9,97.3,20)
    else:
        bars[60]=bar(60,100,103,99,102,20)
    def names():
        return [s["setup_name"] for s in setups.candidates(bars,btc,3660,align)]
    assert name in names()
    bars[-1]=bars[-1].model_copy(update={"volume":5})
    assert name not in names()


@pytest.mark.asyncio
async def test_coalesce():
    callback=AsyncMock(return_value=11)
    owner=NS()
    assert await asyncio.gather(*(shared_read(owner,"key",callback,1) for _ in range(5)))==[11]*5
    callback.assert_awaited_once()
    with pytest.raises(ConnectionError):
        await shared_read(owner,"key",AsyncMock(side_effect=asyncio.CancelledError()),1)


@pytest.mark.asyncio
async def test_priority():
    ai=object.__new__(AIAdvisor)
    order=[]
    async def work(prompt,timeout):
        order.append(prompt)
        await asyncio.sleep(.01)
    ai._request_provider=work
    await asyncio.gather(ai._call_provider("a"),ai._call_provider("b"),ai._call_provider("c",priority=True))
    assert order==["a","c","b"]
    assert runtime.parse_debate('```json\n{"verdict":"caution"}\n```')["verdict"]=="CAUTION"
    with pytest.raises(ValueError):
        runtime.parse_debate("[]")


def test_detector_opt_in_and_shadow():
    from binhphap.sniper.detector import detect_sniper_setups
    bars=[bar(i) for i in range(61)]
    ctx=dict(alignment=dict(M5="UP",M15="UP",H1="UP",M3="UP",M1="UP"),closed_at=3660)
    inputs=dict(symbol="TEST/USDT",candles_m1=bars[:-1]+[bar(60,100,103,99,102,20)],
                btc_candles_m1=bars,fast_scalp_profile=False,independent=True,trend_context=ctx,
                tp1_only=True,defer_rr=True,decision_time=datetime.fromtimestamp(3660,timezone.utc))
    for enabled in (True,False):
        rejected=[]
        seen=detect_sniper_setups(**inputs,swing_v2=enabled,rejected_signals=rejected)+rejected
        matches=[s for s in seen if s.setup_name=="BTC_RELATIVE_BREAK"]
        assert bool(matches)==enabled
        if enabled:
            assert matches[0].created_at.timestamp()==3660
    plan=dict(side="LONG",high=101,low=99,current_price=100,entry_estimate=100,
              scan_obi=.2,net_rr=1,candle_check={"penalty":0},
              display=dict(alignment=ctx["alignment"],cvd=1,spread=0,btc="calm"))
    assert forward.shadow_score(plan)["score"]==100


@pytest.mark.asyncio
async def test_live_book_overtakes_slow_rest():
    from binhphap.sniper.fast_feed import FastFeed
    feed=FastFeed(None)
    ready=asyncio.Event()
    async def slow(*args):
        ready.set()
        await asyncio.sleep(60)
    feed._rest_depth=slow
    task=asyncio.create_task(feed.depth("mexc","SOL"))
    await ready.wait()
    key="mexc","SOL"
    feed.books[key]=NS(timestamp_verified=True,timestamp=datetime.now(timezone.utc))
    feed.depth_waiters[key].set_result(None)
    assert await asyncio.wait_for(task,.5) is feed.books[key]
    assert not feed.depth_waiters


@pytest.mark.parametrize("side",["SHORT","LONG"])
def test_jump_entry(side):
    sign = 1 if side=="SHORT" else -1
    card=dict(CARD,side=side,stop_loss=100+2*sign,tp1=100-2*sign,candle_check=dict(end=60,penalty=0))
    def check(move,quote,**extra):
        return forward.ticks(dict(card,**extra),PENDING,trades((99,100),(101,100+sign*move),(102,100)),102,quote)
    q=dict(price=100+.2*sign,spread=1,at=100.5)
    assert check(.2,None)["wait_reason"]=="QUOTE"
    assert check(.2,dict(q,at=101.1))["wait_reason"]=="QUOTE"
    assert check(.2,dict(q,spread=10))["wait_reason"]=="SPREAD"
    assert check(.2,q,candle_check=dict(end=60,penalty=6))["wait_reason"]=="ADVERSE"
    assert check(.2,q,candle_check=None)["wait_reason"]=="CANDLE"
    assert check(.8,q)["wait_reason"]=="STOP_DISTANCE"
    assert check(2,q)["status"]=="CANCELLED"
    assert check(.2,q,entry_review=dict(invalid=True,end=100))["status"]=="CANCELLED"
    state=check(.2,q)
    assert state["beyond"] and state["touch"]==101 and "zone" not in state
    assert state["observed_price"]==100+.2*sign
    assert check(.05,None)["touch"]==101
    assert "touch" not in check(-.2,q)
    assert forward.ticks(card,dict(PENDING,quote=q),trades((99,100),(101,100+.2*sign),(102,100)),102)["beyond"]


def test_quote_side_age():
    book=NS(symbol=CARD["symbol"],exchange="mexc",timestamp_verified=True,
            timestamp=datetime.fromtimestamp(101,timezone.utc),best_bid=99.99,best_ask=100.01,mid_price=100)
    assert forward.quote_for(CARD,book,101)["price"]==100.01
    assert forward.quote_for(dict(CARD,side="SHORT"),book,101)["price"]==99.99
    assert forward.quote_for(CARD,book,103) is None


def test_wicks_and_follow_through():
    from binhphap.sniper.structure import read_frame,enrich
    data=[bar(i) for i in range(21)]
    check=dict(label="M1",penalty=0)
    for side,wick,follow in [
        ("SHORT",bar(20,100.8,101,96,99.5,20),bar(21,99.5,103,99,102,15)),
        ("LONG",bar(20,99.2,104,99,100.5,20),bar(21,100.5,101,97,98,15))]:
        data[-1]=wick
        assert enrich(check,read_frame(data),None,side)["penalty"]==6
        assert enrich(check,read_frame(data[1:]+[follow]),None,side)["penalty"]==10
        data[-1]=wick.model_copy(update={"volume":5})
        assert enrich(check,read_frame(data),None,side)["penalty"]==0


def test_session_complete_only():
    from binhphap.sniper.structure import session_trends
    bars=[bar(i,100+i,101+i,99+i,100+i) for i in range(361)]
    trends=session_trends(bars,360*60)
    assert all(set(t)=={"6"} and t["6"]["direction"]=="UP" for t in trends.values())
    assert trends==session_trends(bars[:-1],360*60)
    assert not any(session_trends(bars[1:],360*60).values())
    assert not any(session_trends(bars[:-2],360*60).values())


@pytest.mark.parametrize("side,entry", [("SHORT",0.10867000000000002),("LONG",0.10866999999999999)])
def test_entry_vwap_float(side,entry):
    sign=1 if side=="LONG" else -1
    card=dict(CARD,side=side,entry_price=entry,entry_low=.10864,entry_high=.1089,
              tp1=.10867+sign*.002,stop_loss=.10867-sign*.003)
    prints=trades((99,.10867),(100,.10867+sign*.00001),(101,.10867),(102,.10867))
    assert forward.ticks(card,PENDING,prints,102)["touch"]==101
