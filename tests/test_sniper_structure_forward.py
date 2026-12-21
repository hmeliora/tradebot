from datetime import datetime, timezone
import json
import sqlite3
import pytest
from binhphap.core.domain import Candle
from binhphap.sniper.structure import frame_bars,read_frame,enrich,chart_context
from binhphap.sniper.forward import observe, report


def bar(i,o=100,h=101,l=99,c=100,v=10):
    return Candle(timestamp=datetime.fromtimestamp(60*i,timezone.utc),open=o,high=h,low=l,close=c,volume=v)


def test_closed_only():
    data=[bar(i) for i in range(106)]
    assert len(frame_bars(data,6300,5))==21
    assert not frame_bars(data[1:],6300,5)
    assert not frame_bars(data,6360,5)
    assert not frame_bars(data[:40]+data[41:],6300,5)


def test_change_and_no_double_charge():
    data=[bar(i,103,104,102,103) for i in range(10)]+[bar(i) for i in range(10,20)]
    assert "CHoCH" not in read_frame(data+[bar(20,100,104,100,104,25)])["patterns"]
    data[3]=bar(3,103,105,102,103)
    data[6]=bar(6,103,104,101,103)
    data[12]=bar(12,100,102,99,100)
    data[16]=bar(16,100,101,98,100)
    data.append(bar(20,100,104,100,104,25))
    primary=read_frame(data)
    assert primary["patterns"]["CHoCH"]==1
    assert primary["vsa"]=="Đẩy giá mạnh"
    check=dict(penalty=10,label="RVOL")
    assert enrich(check,primary,None,"SHORT")["penalty"]==12
    assert enrich(check,primary,None,"LONG")["agreement"]=="Thiếu MEXC"
    opposite=dict(primary,direction=-1)
    assert enrich(check,primary,opposite,"SHORT")["penalty"]==12
    assert enrich(dict(check,penalty=0),primary,opposite,"LONG")["penalty"]==6
    ctx=chart_context(data,60,1260,{1140:5,1200:-2},[])
    assert ctx["flow"][-1]["cvd"]==3
    assert ctx["events"][-1]["time"]==1200


@pytest.mark.parametrize("side",["LONG","SHORT"])
def test_outcomes(side):
    s=1 if side=="LONG" else -1
    card=dict(side=side,entry_price=100,stop_loss=100-s*2,tp1=100+s*2,fee_rate=.001,
              ttl_seconds=180,candle_check=dict(end=0),sent_at=20,time_exit_minutes=2)
    first=bar(1)
    assert observe(card,[first],120) == dict(status="TRACKING",touch=60,deadline=180)
    assert observe(card,[first,bar(2)],180)["status"]=="TIME"
    assert observe(card,[first,bar(2,h=103,l=97)],180)["status"]=="AMBIGUOUS"
    assert observe(card,[bar(1,h=103,l=97)],180)["status"]=="AMBIGUOUS"
    assert observe(card,[],400)["status"]=="GAP"
    for high,low,outcome in [(103,99,"TP"),(101,97,"SL")]:
        r=observe(card,[first,bar(2,h=high,l=low)],180)
        assert r["status"]==(outcome if s==1 else ("SL" if outcome=="TP" else "TP"))
        assert r["net"] < (2 if r["status"]=="TP" else -2)


def test_report_denominator():
    db=sqlite3.connect(":memory:")
    db.executescript("CREATE TABLE sniper_cards(id,at,payload); CREATE TABLE sniper_forward(id,result);")
    payload=json.dumps(dict(confluence_score=74,setup_name="ABC",candle_check=dict(agreement="OK",primary={})))
    for i,item in enumerate([dict(status="TP",net=1),dict(status="TIME",net=-.2),dict(status="GAP"),None]):
        db.execute("INSERT INTO sniper_cards VALUES(?,?,?)",(i,i,payload))
        db.execute("INSERT INTO sniper_forward VALUES(?,?)",(i,json.dumps(item) if item else None))
    row=report(db)[0]
    assert (row["total"],row["n"],row["tp"],row["ev"])==(4,2,1,.4)


def test_concurrent_venue_reads(tmp_path):
    import asyncio
    from types import SimpleNamespace as NS
    from binhphap.sniper.runtime import SniperRuntime

    async def fetch(venue,symbol,tf,count):
        assert venue=="mexc"
        await asyncio.sleep(.005)
        return [bar(0),bar(1)]

    scanner=SniperRuntime(NS(config=NS(resolved_db_path=tmp_path/"scan.db"),
                              fast_klines=NS(_fetch_single_exchange=fetch)))
    async def scan():
        return await asyncio.gather(*(scanner.mexc_closed(str(i),60) for i in range(16)))
    loop=asyncio.new_event_loop()
    try:
        assert all(len(result)==1 for result in loop.run_until_complete(scan()))
        assert scanner.counts["mexc_closed_ok"]==16
    finally:
        loop.close()
        scanner.store.db.close()


@pytest.mark.asyncio
async def test_touch_survives_deadline_and_restart(tmp_path):
    from types import SimpleNamespace as NS
    from unittest.mock import AsyncMock
    from binhphap.sniper.runtime import SniperRuntime
    app = NS(config=NS(resolved_db_path=tmp_path/"watch.db"),broadcast_ws=AsyncMock())
    scanner = SniperRuntime(app)
    card = dict(signal_id="test",symbol="TEST",suggested_leverage=50,side="LONG",entry_price=100,stop_loss=98,tp1=102,
                fee_rate=.001,ttl_seconds=125,candle_check=dict(end=0),sent_at=20,time_exit_minutes=5)
    scanner.store.db.execute("INSERT INTO sniper_cards VALUES(?,?,?)",("test",20,json.dumps(card)))
    scanner.store.db.execute("INSERT INTO sniper_forward(id) VALUES('test')")
    assert scanner.cards()[0]["forward"]["status"]=="PENDING"
    scanner.mexc_closed=AsyncMock(return_value=[bar(1),bar(2)])
    await scanner.forward_update(180)
    assert scanner.cards()[0]["forward"]["status"]=="TRACKING"
    scanner.store.db.close()
    scanner=SniperRuntime(app)
    assert scanner.cards()[0]["forward"]["touch"]==60
    scanner.mexc_closed=AsyncMock(return_value=[bar(1),bar(2),bar(3,h=103)])
    await scanner.forward_update(240)
    assert scanner.cards()[0]["forward"]["status"]=="TP"
    await scanner.forward_update(300)
    scanner.mexc_closed.assert_awaited_once()
    scanner.store.db.close()
