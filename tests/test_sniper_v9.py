"""v9 integration checks, using isolated SQLite stores and no network."""
from datetime import datetime, timezone, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock
import json

import pytest

from binhphap.sniper.exposure import exposure, same_exposure
from binhphap.sniper.conditioning import conditioned_health, external_traps
from binhphap.sniper.evaluation import audit, walk_forward, reproduce
from binhphap.sniper.runtime import SniperRuntime
from binhphap.sniper.policy import context, replay
from binhphap.sniper.research import phase_candidates
from binhphap.sniper.portfolio import encode
from binhphap.core.domain import Candle, BTCMacroContext

@pytest.fixture
def runtime(tmp_path):
    config = SimpleNamespace(resolved_db_path=tmp_path/"paper.sqlite",
                             env=SimpleNamespace(sniper_telegram_min_score=70,sniper_web_fees_bps={},sniper_default_taker_bps=3.2,sniper_max_alerts_per_hour=0,sniper_symbol_cooldown_seconds=0))
    app = SimpleNamespace(config=config,repo=SimpleNamespace(load_learning_state=lambda _:None))
    rt = SniperRuntime(app)
    yield rt
    rt.store.db.close()


def plan(key="a", **fields):
    return dict(dict(id=key, symbol=key,event_time=99,detected_at=100, approved_at=101,side="LONG",
                     expires=180,qty=8,partial_qty=4,low=99,high=101,chase=101,fee=.0005,
                     impact=.01,budget=10,leverage_setting=20,stop=99,tp1=102,tp2=105,
                     mmr=.005,market_event_id="one",signal_cluster_id="one:LONG",duration=60,
                     timeframe="1m",setup="TEST",version="9.0"), **fields)


def test_original_29s_outage_excluded_everywhere(runtime):
    store = runtime.store
    for wallet in ["Telegram","Research"]:
        store.stage(wallet,plan(),102,102 if wallet=="Telegram" else None)
        assert store.observe(wallet,"a",103,103,100,100)=="SIMULATED_FILLED"
        assert store.observe(wallet,"a",104,None,None,None)=="MARKET_DATA_UNAVAILABLE"
        assert store.observe(wallet,"a",133,133,106,106)=="CLOSED"
        t = store.get(wallet,"a")
        assert t["post_fill_gap"] and t["outcome"]=="TP2"
        assert [leg["price"] for leg in t["exit_legs"]]==[102,105]
        assert store.summary(wallet)["coins"][0]["n"]==0
    assert runtime.health("TEST")["clusters"]==0
    report = audit(store.db, 0)
    assert report["invalid_trades"]==1 and report["code_only"]["n"]==0
    assert runtime.dashboard()["recent_closed"][0]["post_fill_gap"]
    store.db.execute("INSERT INTO sniper_cards VALUES('a',102,'{}')")
    assert runtime.cards()[0]["outcome_status"]=="AMBIGUOUS" and runtime.cards()[0]["realized_r"] is None


def test_rolling_window_at_five_minute_boundary(runtime):
    store = runtime.store
    for i in range(5):
        row = plan(str(i),event_time=299 if i<4 else 301,market_event_id=str(i//4),
                   detected_at=302,approved_at=303,expires=400,exposure={"returns":{}})
        store.stage("Algorithm",row,304)
        state = store.observe("Algorithm",str(i),305,305,100,100)
        assert state == ("SIMULATED_FILLED" if i<4 else "REJECTED")


def test_aligned_closed_returns_and_btc_dependence():
    def series(sign,skip=0):
        return [SimpleNamespace(timestamp=datetime.fromtimestamp(i*60,timezone.utc),
                   close=100+sign*(i%5)) for i in range(skip,61+skip)]
    a=plan(event_time=3600,exposure=exposure(series(1),series(1)))
    b=plan(event_time=4200,market_event_id="two",exposure=exposure(series(1,10),series(-1,10)))
    assert same_exposure(a,b)  # overlapping aligned returns, despite opposite BTC dependence
    b["exposure"]=exposure(series(-1,10),series(1,10))
    assert not same_exposure(a,b)
    b["exposure"]=exposure(series(1,50),series(1,50))
    assert same_exposure(a,b)  # insufficient direct overlap, strong common BTC dependence
    assert exposure(series(1)[:20],series(1))["btc_corr"] is None


def test_condition_specific_fallback_and_lock():
    fields = dict(phase="RANGE",timeframe="1m",side="LONG",spread="TIGHT",utc_session="00-08")
    losses=[(str(i),-1,fields) for i in range(30)]
    wins=[(str(30+i),1,dict(fields,phase="TREND_UP")) for i in range(50)]
    result=conditioned_health(losses+wins,fields)
    assert result["state"]=="SUSPENDED" and result["scope"]=="session"
    assert conditioned_health(losses[:-1]+wins,fields)["scope"]=="setup"
    assert conditioned_health(wins,fields,True)["state"]=="SUSPENDED"


def add_research(runtime,key,event,resolved,r,**fields):
    data=plan(key,exit_policy="TP1_FULL",event_time=event,approved_at=event+1,first_executable_at=event+2,
              simulated_filled_at=event+3,resolved_at=resolved,conditions={"phase":"RANGE"},
              signal_cluster_id=key,realized_r=r,**fields)
    runtime.store.db.execute("INSERT INTO paper_trades VALUES('Research',?,'SOL','CLOSED',?)",(key,encode(data)))


def test_walk_forward_purges_unresolved_and_bad_rows(runtime):
    monday=4*86400
    for i in range(29):
        add_research(runtime,str(i),i*300,i*300+30,-1)
    add_research(runtime,"gap",10001,10005,2,post_fill_gap=True)
    add_research(runtime,"funding",10101,10105,2,funding_gap=True)
    add_research(runtime,"overlap",monday-5,monday+2,2)
    add_research(runtime,"future",monday+10,monday+20,2)
    assert runtime.health("TEST",before=monday)["clusters"]==29
    assert not walk_forward(runtime.store.db,0)["folds"]
    add_research(runtime,"last",11001,11005,-1)
    report=walk_forward(runtime.store.db,0)
    fold=report["folds"][0]
    assert fold["train_clusters"]==30 and fold["eligible"]==0 and fold["baseline_r"]==2
    assert fold["total_r"]==0 and report["status"]=="INSUFFICIENT_DATA"


def test_research_replay_and_journal(runtime):
    from fastapi.encoders import jsonable_encoder
    end=datetime(2026,1,15,12,tzinfo=timezone.utc)
    def bars(n,minutes):
        return [Candle(timestamp=end-timedelta(minutes=minutes*i),open=100,close=100,
                       high=100.08,low=99.92,volume=10) for i in range(n,0,-1)]
    m1,h1=bars(600,1),bars(100,60)
    m1[-1]=m1[-1].model_copy(update=dict(low=99.82,close=100.06))
    walls={"bid_spoof_pulled":True}
    btc=BTCMacroContext(shock_state="dump_shock")
    ctx=external_traps(context(m1,h1,1),walls,btc)
    assert {"BTC_SHOCK","BID_SPOOF"} <= set(ctx["traps"])
    sig=phase_candidates("SOL/USDT",m1,ctx)[0]
    assert sig.grade=="SHADOW"
    runtime.reject(sig,"SHADOW")
    runtime.reject(sig,"SHADOW")
    assert len(runtime.dashboard()["rejected"])==1
    cvd={"trade_count_60s":1}
    args=dict(symbol=sig.symbol,candles_m1=m1,candles_h1=h1,btc_candles_m1=m1,btc_context=btc,
              decision_time=end,trend_context=ctx,orderbook_walls=walls,obi=.1,cvd_snapshot=cvd)
    snap=dict(signal=dict(sig.model_dump(mode="json"),created_epoch=end.timestamp()),context=ctx,
              detector_inputs=jsonable_encoder(args),version="9.0",fee=.0001,news="CLEAR",obi=.1,cvd=cvd,budget=10,
              book=dict(spread_bps=1,basis_bps=0,asks=[[100.06,500]],bids=[[100.05,500]]),
              meta=dict(max_leverage=20,step_size=.01,tick_size=.01,min_qty=.01,maintenance_margin_rate=.005))
    result=replay(snap)
    assert result["status"]=="SHADOW" and "plan" in result
    assert reproduce(json.loads(encode(snap)))==result
    snap["context"]["phase"]="EXTREME"
    assert reproduce(snap)["status"]=="NO_MATCH"


@pytest.mark.asyncio
async def test_missing_funding_schedule_quarantines_closed_trade(runtime):
    store=runtime.store
    store.stage("Research",plan(),102)
    store.observe("Research","a",103,103,100,100)
    runtime.app.hub=SimpleNamespace(_adapters={"mexc":SimpleNamespace(
        fetch_orderbook=AsyncMock(return_value=None),fetch_ticker=AsyncMock(return_value=None))})
    await runtime.quote("a",store.active())
    assert store.get("Research","a")["funding_gap"]
