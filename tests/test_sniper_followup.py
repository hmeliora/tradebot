import asyncio
from datetime import datetime,timezone
import json
import pytest
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock
from binhphap.core.domain import Candle
from binhphap.sniper import runtime, followup, fusion, structure, forward
from binhphap.sniper.models import SniperSignal


def bar(i,h=101,l=99,c=100,o=100,v=1):
    return Candle(timestamp=datetime.fromtimestamp(i*60,timezone.utc),open=o,high=h,low=l,close=c,volume=v)


def scanner(path):
    env=NS(sniper_symbol_cooldown_seconds=300,sniper_max_alerts_per_hour=6,resolved_sniper_chat_id="fake")
    return runtime.SniperRuntime(NS(config=NS(resolved_db_path=path,env=env),broadcast_ws=AsyncMock(),
        telegram=NS(send_message=AsyncMock(return_value=True)),ai=NS(is_available=False),
        sniper_cooldown=NS(record_sent=lambda *args:None)))


def card(side="LONG"):
    sign=1 if side=="LONG" else -1
    return dict(signal_id="x",symbol="X/USDT",side=side,entry_price=100,fee_rate=.001,
                stop_loss=100-sign*2,tp1=100+sign*2,created_epoch=60,ttl_seconds=120,
                sent_at=70,suggested_leverage=50,analysis_only=True,telegram_sent=True,
                telegram_preview="test",confluence_score=71,setup_name="X",timeframe="1m")


def insert(db,c,obs):
    db.execute("INSERT INTO sniper_cards VALUES(?,?,?)",(c["signal_id"],60,json.dumps(c)))
    db.execute("INSERT INTO sniper_forward VALUES(?,?)",(c["signal_id"],json.dumps(obs)))


@pytest.mark.asyncio
@pytest.mark.parametrize("side",["SHORT","LONG"])
async def test_stop_report_durable(tmp_path,side):
    path=tmp_path/"stop.db"
    scan=scanner(path)
    c=card(side)
    obs=dict(status="SL",end=125,touch=71,net=-2.198)
    insert(scan.store.db,c,obs)
    bars=[bar(2,104,96)]+[bar(i,100.1,99.9) for i in range(3,8)]
    bars.extend(bar(i) for i in range(8,32))
    bars.append(bar(32,103,97))
    scan.mexc_closed=AsyncMock(return_value=bars)
    await scan.post_stop_update(7*60)
    scan.mexc_closed.assert_not_awaited()
    await scan.post_stop_update(8*60)
    assert scan.cards()[0]["forward"]["post_sl"]=={"5":dict(before_return=[0,0],entry=True,flat=False,tp=False,excess=0)}
    await asyncio.gather(*list(scan.tasks))
    scan.store.db.close()
    scan=scanner(path)
    scan.mexc_closed=AsyncMock(return_value=bars)
    await scan.post_stop_update(33*60)
    await scan.post_stop_update(34*60)
    scan.mexc_closed.assert_awaited_once()
    out=scan.cards()[0]["forward"]
    assert {k:out[k] for k in obs}==obs
    assert out["post_sl"]["15"]["flat"] and not out["post_sl"]["15"]["tp"]
    assert out["post_sl"]["30"]["tp"]
    assert len(followup.stop_report(scan.store.db))==6
    await asyncio.gather(*list(scan.tasks))
    scan.store.db.close()


def test_no_gap_inference():
    result=followup.observe_stop(card(),dict(end=125),[],33*60)
    assert result=={"5":{"gap":True},"15":{"gap":True}}


@pytest.mark.parametrize("side",["LONG","SHORT"])
def test_add(tmp_path,side):
    scan=scanner(tmp_path/"add.db")
    db=scan.store.db
    c=card(side)
    sign=1 if side=="LONG" else -1
    price=100+sign
    insert(db,c,dict(status="TRACKING",touch=71,last=price,last_at=120,deadline=400))
    plan=dict(symbol=c["symbol"],side=side,setup="Y",score=80,event_time=120,timeframe="1m")
    assert followup.relation(db,plan,122,price)["parent_id"]=="x"
    assert followup.relation(db,plan,122,price)["add_mode"]=="PROFIT"
    for change in [dict(score=79),dict(event_time=70),dict(setup="X"),dict(stop_context={"tight":True})]:
        with pytest.raises(ValueError,match="ADD_CONFIRMATION"):
            followup.relation(db,dict(plan,**change),122,price)
    with pytest.raises(ValueError,match="ADD_UNCLEAR"):
        followup.relation(db,plan,122,100+sign*.05)
    other=dict(plan,side="SHORT" if side=="LONG" else "LONG")
    assert followup.relation(db,other,122,price)==dict(opposite=["x"])
    insert(db,dict(c,parent_id="x",signal_id="addon"),dict(status="TP"))
    with pytest.raises(ValueError,match="ADD_LIMIT"):
        followup.relation(db,plan,122,price)
    db.close()


def test_structure_failed_break():
    data=[bar(i) for i in range(21)]
    data[4]=bar(4,l=98)
    data[12]=bar(12,l=98.1)
    ctx=followup.stop_context(dict(side="LONG",entry_estimate=100,stop=98,timeframe="1m"),data,1260)
    assert ctx["tight"] and ctx["cluster"] and ctx["reference"]<98
    data[-2]=bar(19,l=97,c=97)
    data[-1]=bar(20,l=97,o=97,c=100,v=2)
    frame=structure.read_frame(data)
    assert frame["patterns"]["Phá đáy thất bại"]==1
    assert structure.enrich(dict(penalty=0,label=""),frame,None,"SHORT")["penalty"]>=8


def test_independent_directions():
    for tf in ("1m","3m"):
        rows=[SniperSignal(symbol="SOL/USDT",setup_name="MICRO_FLAG",timeframe=t,confluence_score=85,
             side=side,entry_low=99,entry_high=101,stop_loss=98,tp1=102,tp2=104,max_chase_price=101)
             for t,side in (("1m","LONG"),(tf,"SHORT"))]
        plans={fusion.key(s):dict(net_rr=1.2) for s in rows}
        _,evidence,_=fusion.select(rows,plans,[],{},True)
        assert len(evidence)==(0 if tf=="1m" else 2)


@pytest.mark.asyncio
async def test_parallel_delivery(tmp_path,monkeypatch):
    scan=scanner(tmp_path/"both.db")
    monkeypatch.setattr(runtime,"utc",lambda:120)
    async def refresh(plan,c):
        c.update(followup.relation(scan.store.db,plan,120,100))
        return plan,c
    scan.refresh_delivery_plan=refresh
    async def publish(side):
        c=dict(card(side),signal_id=side,telegram_sent=False)
        scan.store.db.execute("INSERT INTO sniper_cards VALUES(?,?,?)",(side,100,json.dumps(c)))
        await scan.publish(dict(symbol=c["symbol"],id=side,side=side,deadline=150),c)
        return c
    a,b=await asyncio.gather(publish("SHORT"),publish("LONG"))
    assert a["telegram_sent"] and b["telegram_sent"] and b["opposite"]==["SHORT"]
    assert len(scan.cards())==2
    await asyncio.gather(*list(scan.tasks))
    scan.store.db.close()


@pytest.mark.parametrize("side",["LONG","SHORT"])
def test_loss_followup(tmp_path,side):
    scan=scanner(tmp_path/"loss.db")
    db=scan.store.db
    c=card(side)
    sign=1 if side=="LONG" else -1
    px=100-sign
    insert(db,c,dict(status="TRACKING",touch=71,last=px,last_at=120,deadline=400))
    plan=dict(symbol=c["symbol"],side=side,setup="Y",score=85,event_time=120,timeframe="1m",
              entry_estimate=px,candle_check=dict(end=120,primary=dict(direction=sign,rvol=1)))
    info=followup.relation(db,plan,122,px)
    assert info["parent_id"]=="x" and info["add_mode"]=="LOSS" and info["parent_net_pct"]<0
    for change,reason in [
        (dict(score=84.9),"ADD_LOSS_SCORE"),
        (dict(entry_estimate=100),"ADD_PRICE"),
        (dict(entry_estimate=c["stop_loss"]),"ADD_PRICE"),
        (dict(candle_check=dict(end=120,primary=dict(direction=sign,rvol=.99))),"ADD_CANDLE"),
        (dict(candle_check=dict(end=120,primary=dict(direction=-sign,rvol=2))),"ADD_CANDLE"),
        (dict(candle_check=dict(end=120,primary=dict(direction=sign,rvol=2),penalty=6)),"ADD_CANDLE"),
        (dict(candle_check=None),"ADD_CANDLE"),
        (dict(stop_context={"tight":True}),"ADD_CONFIRMATION")]:
        with pytest.raises(ValueError,match=reason):
            followup.relation(db,dict(plan,**change),122,px)
    with pytest.raises(ValueError,match="ADD_CLOSED"):
        followup.relation(db,plan,122,c["stop_loss"])
    with pytest.raises(ValueError,match="ADD_STALE"):
        followup.relation(db,plan,135,px)
    insert(db,dict(c,signal_id="second",**info),dict(status="SL"))
    with pytest.raises(ValueError,match="ADD_LIMIT"):
        followup.relation(db,plan,122,px)
    db.close()


@pytest.mark.parametrize("side,hit", [("SHORT","TP"),("SHORT","SL"),("LONG","TP"),("LONG","SL")])
def test_reconnect_gap_recovery(side,hit):
    c=card(side)
    c.update(entry_price=100,stop_loss=98 if side=="LONG" else 102,
             tp1=102 if side=="LONG" else 98,time_exit_minutes=2)
    obs=dict(status="GAP",source="MEXC_WS",touch=125,last_at=160,deadline=280,
             end=170,last=100,mfe=0,mae=0)
    # Full M1 bars from the last observed minute onward.
    obs["deadline"]=500
    bars=[bar(2,101,99),bar(3,101,99)]
    if hit=="TP":
        bars.append(bar(4,103,99) if side=="LONG" else bar(4,101,97))
    else:
        bars.append(bar(4,101,97) if side=="LONG" else bar(4,103,99))
    result=forward.reconcile_gap(c,obs,bars,300)
    assert result["status"]==hit and result["source"]=="MEXC_M1_RECOVERED"


@pytest.mark.parametrize("side",["LONG","SHORT"])
def test_gap_recovery_ambiguous_and_timeout(side):
    c=card(side)
    c.update(entry_price=100,stop_loss=98 if side=="LONG" else 102,
             tp1=102 if side=="LONG" else 98)
    obs=dict(status="GAP",source="MEXC_WS",touch=125,last_at=160,deadline=280,end=170)
    both=bar(2,103,97)
    assert forward.reconcile_gap(c,obs,[both,bar(3),bar(4)],300)["status"]=="AMBIGUOUS"
    c["time_exit_minutes"]=2
    c["tp1"]=110 if side=="LONG" else 90
    c["stop_loss"]=90 if side=="LONG" else 110
    bars=[bar(2,101,99),bar(3,101,99),bar(4,101,99)]
    result=forward.reconcile_gap(c,obs,bars,300)
    assert result["status"]=="TIME" and result["estimated"]


def test_websocket_trade_buffer_coverage(tmp_path):
    from collections import deque
    from binhphap.sniper.fast_feed import FastFeed
    feed=FastFeed(None)
    feed.deal_connected["BTC/USDT"]=True
    feed.deal_started["BTC/USDT"]=100
    feed.deals["BTC/USDT"]=deque([dict(t=101000,p=100,id="1")])
    assert feed.deal_snapshot("BTC/USDT",100000)==[dict(t=101000,p=100,id="1")]
    assert feed.deal_snapshot("BTC/USDT",99000) is None
    feed.deal_connected["BTC/USDT"]=False
    assert feed.deal_snapshot("BTC/USDT",100000) is None


@pytest.mark.asyncio
async def test_gap_recovery_updates_saved_result(tmp_path):
    scan=scanner(tmp_path/"recover.db")
    c=card("SHORT")
    c.update(time_exit_minutes=2)
    obs=dict(status="GAP",source="MEXC_WS",touch=125,last_at=160,deadline=500,
             end=170,last=100,mfe=0,mae=0)
    insert(scan.store.db,c,obs)
    scan.mexc_closed=AsyncMock(return_value=[bar(2,101,99),bar(3,101,99),bar(4,101,97)])
    await scan.recover_gap_update(300)
    assert scan.cards()[0]["forward"]["status"]=="TP"
    assert scan.cards()[0]["forward"]["source"]=="MEXC_M1_RECOVERED"
    assert scan.counts["gap_recovered_TP"]==1
    await asyncio.gather(*list(scan.tasks))
    scan.store.db.close()


@pytest.mark.asyncio
async def test_ws_watch_reconnects_and_keeps_active_trade_tape():
    from binhphap.sniper.fast_feed import FastFeed
    from collections import deque
    feed=FastFeed(None)
    ready=asyncio.Event()
    from binhphap.sniper.portfolio import utc
    class Client:
        async def watch_trades(self,symbol,limit=None):
            ready.set()
            if not hasattr(self,"sent"):
                self.sent=True
                stamp=int(utc()*1000)
                return [dict(timestamp=stamp,price=100,id="a"),
                        dict(timestamp=stamp,price=101,id="b")]
            await asyncio.Future()
    task=asyncio.create_task(feed.watch_deals(Client(),"BTC/USDT"))
    await ready.wait()
    for _ in range(10):
        snap=feed.deal_snapshot("BTC/USDT",feed.deal_started.get("BTC/USDT",0)*1000)
        if snap:
            break
        await asyncio.sleep(.005)
    assert [x["id"] for x in snap]==["a","b"]
    assert feed.deal_connected["BTC/USDT"]
    task.cancel()
    await asyncio.gather(task,return_exceptions=True)
    assert not feed.deal_connected["BTC/USDT"]


def test_stream_gap_does_not_false_gap_on_no_overlap():
    c=dict(card("LONG"),entry_low=99.9,entry_high=100.1,time_exit_minutes=20)
    state=forward.ticks(c,dict(status="PENDING",source="MEXC_TICKS",cursor=100000),
                        [dict(t=101000,p=100,id="a"),dict(t=102000,p=100,id="b")],
                        103,continuous=True)
    assert state["status"]=="TRACKING" and state["touch"]==101


@pytest.mark.asyncio
async def test_ws_watch_reconnects_after_exception(monkeypatch):
    from binhphap.sniper.fast_feed import FastFeed
    from binhphap.sniper.portfolio import utc
    feed=FastFeed(None)
    ready=asyncio.Event()
    class Client:
        calls=0
        async def watch_trades(self,symbol,limit=None):
            self.calls+=1
            if self.calls==1:
                raise ConnectionError("dropped")
            if self.calls==2:
                now=int(utc()*1000)
                ready.set()
                return [dict(timestamp=now,price=100,id="after-reconnect")]
            await asyncio.Future()
    client=Client()
    task=asyncio.create_task(feed.watch_deals(client,"BTC/USDT"))
    try:
        await asyncio.wait_for(ready.wait(),1.5)
        for _ in range(20):
            snapshot=feed.deal_snapshot("BTC/USDT",feed.deal_started["BTC/USDT"]*1000)
            if snapshot:
                break
            await asyncio.sleep(.01)
        assert client.calls>=2 and feed.deal_connected["BTC/USDT"]
        assert snapshot[0]["id"]=="after-reconnect"
    finally:
        task.cancel()
        await asyncio.gather(task,return_exceptions=True)
