from collections import deque
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from binhphap.api.server import TradingPlatform
from binhphap.config.settings import AppConfig, EnvSettings
from binhphap.core.domain import Candle, OrderBookSnapshot
from binhphap.core.enums import MarketType
from binhphap.intel.realtime_stream import RealtimeMarketStream
from binhphap.sniper.evaluation import audit
from binhphap.sniper.models import SniperSignal
from binhphap.sniper.portfolio import Portfolio, learning, utc
from binhphap.sniper.policy import replay


def snapshot():
    return dict(signal=dict(symbol="SOL/USDT",side="LONG",timeframe="1m",setup_name="MICRO_FLAG",
        entry_low=99.9,entry_high=100.1,max_chase_price=100.1,stop_loss=99,tp1=102,tp2=103,
        time_exit_minutes=5,created_epoch=100,ttl_seconds=90),
        context=dict(atr=.5,compression="NONE",liquidity="GOOD",volatility="NORMAL",momentum="STABLE",structure="TREND",
                     alignment=dict(M1="UP",M3="UP",M5="UP",M15="UP",H1="UP")),
        meta=dict(max_leverage=20,step_size=.01,tick_size=.01,min_qty=.01,maintenance_margin_rate=.005),
        fee=.0005,book=dict(asks=[[100,200]],bids=[[99.99,200]],basis_bps=0,spread_bps=1),
        cvd={"trade_count_60s":1},obi=0,news="CLEAR",budget=10)


def plan(**kwargs):
    p = replay(snapshot())["plan"]
    p.update(id="one",market_event_id="a",signal_cluster_id="a:LONG",detected_at=101,
             approved_at=102,entry_checked_at=102,event_time=100)
    p.update(kwargs)
    return p


@pytest.fixture
def ledger(tmp_path):
    book = Portfolio(tmp_path/"test.db")
    yield book
    book.db.close()


@pytest.mark.parametrize("field,value,result",[
    ("fee",None,"MISSING_WEB_FEE"),("obi",None,"INSUFFICIENT_DATA"),
    ("news","HARD_BLOCK","HARD_BLOCK"),("cvd",{},"INSUFFICIENT_DATA"),
    ("budget",22,"RISK_LIMIT")])
def test_gate(field,value,result):
    snap = snapshot()
    snap[field] = value
    assert replay(snap)["status"]==result


def test_symmetric_risk_and_shadow():
    snap = snapshot()
    snap["signal"].update(side="SHORT",tp1=98,tp2=97,stop_loss=101,max_chase_price=99.9)
    assert replay(snap)["status"]=="SHADOW"
    snap["context"]["alignment"] = dict.fromkeys(snap["context"]["alignment"],"DOWN")
    p = replay(snap)["plan"]
    assert p["stop"]==101.1 and p["expected_risk"]<=10 and p["leverage_setting"]==20
    snap["signal"]["stop_loss"] = 105
    assert replay(snap)["status"]=="REJECTED_STOP_TOO_WIDE"
    snap["signal"]["stop_loss"] = 100.01
    assert replay(snap)["status"]=="REJECTED_STOP_TOO_TIGHT"


def test_immutable_and_audit(ledger):
    snap = snapshot()
    snap["decision"] = replay(snap)
    assert ledger.snapshot("a",100,102,snap)
    assert not ledger.snapshot("a",100,103,{})
    report = audit(ledger.db,0)
    assert report["replayed"]==1 and report["mismatches"]==0
    assert report["status"]=="INSUFFICIENT_DATA"
    with pytest.raises(ValueError):
        ledger.snapshot("b",105,104,snap)


def test_fill_after_delivery_partial_fee_be(ledger):
    with pytest.raises(ValueError):
        ledger.stage("Telegram",plan(),103)
    ledger.stage("Telegram",plan(),107,107)
    assert ledger.observe("Telegram","one",108,106,100,99.99) is None
    assert ledger.observe("Telegram","one",109,109,100,99.99)=="SIMULATED_FILLED"
    ledger.observe("Telegram","one",110,110,102.01,102)
    p = ledger.get("Telegram","one")
    assert p["partial"] and p["stop"]>100
    assert ledger.observe("Telegram","one",112,112,100.01,100)=="CLOSED"
    p = ledger.get("Telegram","one")
    assert p["net"]==pytest.approx(2*p["partial_qty"]-p["fees"])
    assert ledger.summary("Telegram")["net"]==pytest.approx(p["net"])
    assert ledger.summary("Research")["equity"]==1000


@pytest.mark.parametrize("now,buy,sell,amb,status",[
    (105,98,97,False,"INVALIDATED"),(105,103,102,False,"MISSED_ENTRY"),
    (105,100,99,True,"AMBIGUOUS"),(191,None,None,False,"DATA_GAP")])
def test_no_fake_fills(ledger,now,buy,sell,amb,status):
    ledger.stage("Research",plan(),103)
    assert ledger.observe("Research","one",now,now,buy,sell,ambiguous=amb)==status
    assert ledger.summary("Research")["equity"]==1000


def test_cluster_and_global_risk(ledger):
    for i in range(8):
        p = plan(id=str(i),symbol=str(i),market_event_id="a" if i<5 else "b")
        ledger.stage("Algorithm",p,103)
        result = ledger.observe("Algorithm",str(i),105,105,100,99.99)
        assert result==("REJECTED" if i in (4,7) else "SIMULATED_FILLED")
    assert len(ledger.active())==6


def test_topup_flat_and_restart(ledger,tmp_path):
    ledger.db.execute("UPDATE paper_wallets SET cash=501 WHERE name='Algorithm'")
    ledger.stage("Algorithm",plan(),103)
    ledger.observe("Algorithm","one",105,105,100,99.99)
    assert ledger.observe("Algorithm","one",108,None,None,None)=="MARKET_DATA_UNAVAILABLE"
    assert not ledger.summary("Algorithm")["topups"]
    ledger.observe("Algorithm","one",109,109,98.5,98.49)
    other = Portfolio(tmp_path/"test.db")
    other.observe("Algorithm","one",110,110,98.4,98.39)
    row = other.summary("Algorithm")
    assert row["equity"]==1000 and len(row["topups"])==1
    assert row["net"]==pytest.approx(1000-row["injected"])
    assert row["nav"]==pytest.approx((1000-row["topups"][0]["amount"])/1000)
    other.db.close()


def test_learning_counts_events():
    assert learning([("a",1)]*100)["state"]=="LEARNING"
    assert learning([(str(i),-.5) for i in range(40)])["state"]=="SUSPENDED"
    assert learning([(str(i),1) for i in range(40)],True)["state"]=="SUSPENDED"


@pytest.mark.asyncio
async def test_stream_closed_only():
    stream = RealtimeMarketStream()
    msg = dict(data=dict(e="kline",s="SOLUSDT",k=dict(i="1m",t=60000,x=False,o="1",h="2",l="1",c="2",v="15")))
    await stream._market_message(msg)
    assert stream.closed_queue.empty()
    msg["data"]["k"]["x"] = True
    await stream._market_message(msg)
    await stream._market_message(msg)
    assert stream.closed_queue.get_nowait()==("SOL/USDT",120)
    assert stream.closed_queue.empty()


@pytest.mark.asyncio
@pytest.mark.parametrize("with_shadow",[False, True, "all", "fusion", "range"])
async def test_production_pipeline_offline(tmp_path,monkeypatch,with_shadow):
    from binhphap.sniper import runtime
    env = EnvSettings(_env_file=None,DATABASE_PATH=str(tmp_path/"offline.db"),TELEGRAM_ENABLED=False,
                      AI_ENABLED=False,LIVE_TRADING_ENABLED=False,SNIPER_WEB_FEES_BPS={} if with_shadow=="all" else {"SOL/USDT":5})
    a = TradingPlatform(AppConfig.load(env=env),enable_background_tasks=False)
    try:
        a.sniper_enabled = True
        a.hot_money.get_active_universe = lambda _: ["BAD/USDT","SOL/USDT"]
        end = int(utc()//900)*900
        monkeypatch.setattr(runtime,"utc",lambda:end+1)
        a.intel_shield.ingest_data(sources_ok=["offline"],now=datetime.fromtimestamp(end,timezone.utc))

        def stamp(ts):
            return datetime.fromtimestamp(ts,timezone.utc)
        async def bars(ex,symbol,tf,limit,**kw):
            if symbol=="BAD/USDT":
                raise ValueError("BAD")
            period = 60 if tf=="1m" else 3600
            return [Candle(timestamp=stamp(end//period*period-i*period),open=100,high=103 if i%5==0 and with_shadow!="range" else 100.1,low=98,
                           close=100-.002*i,volume=1) for i in range(limit,0,-1)],False
        a.hub.fetch_ohlcv = bars
        def adapter(ex):
            async def depth(symbol,*args,**kw):
                return OrderBookSnapshot(timestamp=stamp(end+1),exchange=ex,symbol=symbol,market_type=MarketType.FUTURES,
                    bids=[dict(price=99.99,amount=100)],asks=[dict(price=100,amount=100)])
            return SimpleNamespace(fetch_orderbook=depth,fetch_contract_risk_parameters=AsyncMock(return_value=snapshot()["meta"]),
                                   fetch_funding=AsyncMock(return_value=None))
        a.hub._adapters = {name:adapter(name) for name in ("binance","mexc")}
        a.realtime_stream._trades_by_symbol["SOL/USDT"] = deque([(utc(),100)])
        a.telegram.send_message = AsyncMock(return_value=True)
        def detect(**kw):
            fields = snapshot()["signal"]
            fields.pop("created_epoch")
            main=SniperSignal(**fields,created_at=stamp(end),grade="A+",confluence_score=88)
            if with_shadow=="fusion":
                return [main.model_copy(update=dict(timeframe=tf, setup_name=name, confluence_score=score))
                        for tf,name,score in [("5m","MICRO_FLAG",69), ("3m","SFP_LIQUIDITY_SWEEP",68),
                                              ("1m","CVD_ABSORPTION_REVERSAL",67)]]
            if with_shadow=="all":
                assert kw["independent"]
                return [main.model_copy(update=dict(setup_name=f"TEST_{i}",timeframe=tf,confluence_score=score))
                        for i,(tf,score) in enumerate([("1m",71),("5m",95),("3m",70.1),("1m",70),("3m",69.9),
                            ("1m",72),("1m",73),("3m",74),("5m",75),("5m",76)])]
            return [main]
        monkeypatch.setattr(runtime,"detect_sniper_setups",detect)
        monkeypatch.setattr(runtime,"context",lambda *args:snapshot()["context"])
        if with_shadow=="range":
            assert not await a.run_manual_sniper_scan_once()
            assert a.sniper_v8.dashboard()["rejected"][0]["reason"]=="TP1_RANGE"
            assert a.sniper_v8.store.active("Research")[0]["fusion"] is None
            a.telegram.send_message.assert_not_awaited()
            return
        if with_shadow=="fusion":
            import json
            from binhphap.sniper import evaluation, detector, policy
            monkeypatch.setattr(runtime,"phase_candidates",lambda *args:[])
            monkeypatch.setattr(detector, "detect_sniper_setups", detect)
            monkeypatch.setattr(policy, "context", lambda *args: dict(snapshot()["context"],closed_at=end))
            monkeypatch.setattr(runtime, "context", policy.context)
            result = await a.run_manual_sniper_scan_once()
            assert len(result)==1 and result[0]["confluence_score"]==83
            assert "Đồng thuận 3 trường phái" in result[0]["telegram_preview"]
            assert result[0]["target_check"]["status"]=="PASS"
            a.telegram.send_message.assert_awaited_once()
            saved = a.sniper_v8.store.load_snapshot(result[0]["signal_id"])
            monkeypatch.setattr(evaluation,"phase_candidates",lambda *args:[])
            assert evaluation.reproduce(saved)==saved["decision"]
            saved["selection"]["excluded"] = ["3m/SFP_LIQUIDITY_SWEEP/LONG"]
            assert evaluation.reproduce(saved)!=saved["decision"]
            return
        if with_shadow is True:
            def shadow(*args):
                return [detect()[0].model_copy(update=dict(setup_name="EMA9_RECLAIM_LONG",
                                                         grade="SHADOW",confluence_score=0))]
            monkeypatch.setattr(runtime,"phase_candidates",shadow)
        if with_shadow=="all":
            assert env.sniper_max_alerts_per_hour==env.sniper_symbol_cooldown_seconds==0
            assert env.sniper_telegram_min_score==70
            result=await a.run_manual_sniper_scan_once()
            assert sorted(x["confluence_score"] for x in result)==[70.1,71,72,73,74,75,76,95]
            assert all(x["telegram_sent"] for x in result)
            assert all(x["tp1_close_pct"] == 100 and "Chốt 100%" in x["telegram_preview"] for x in result)
            assert all(("TP2" in x["telegram_preview"]) == x["show_tp2"] for x in result)
            assert all(x["fee_rate"]==pytest.approx(.00032) and "0.032%" in x["telegram_preview"] for x in result)
            assert all(p["fee"]==pytest.approx(.00032) for p in a.sniper_v8.store.active())
            assert len(a.sniper_v8.store.active("Telegram"))==8
            await a.run_manual_sniper_scan_once()
            assert a.telegram.send_message.await_count==8
            return
        assert await a.run_manual_sniper_scan_once(False)==[]
        assert len(await a.run_manual_sniper_scan_once(dispatch_telegram=False))==1
        assert not a.sniper_v8.store.active()
        assert not a.sniper_v8.cards()
        result = await a.run_manual_sniper_scan_once()
        assert len(result)==1, a.recent_sniper_scan_log
        assert result[0]["fee_rate"]==pytest.approx(.0005)
        await a.run_manual_sniper_scan_once()
        a.telegram.send_message.assert_awaited_once()
        assert len(a.sniper_v8.store.active("Telegram"))==1
        assert not a.sniper_v8.store.active("Algorithm")
        if with_shadow:
            assert len(a.sniper_v8.store.active("Research"))==2
            assert a.sniper_v8.dashboard()["rejected"][0]["reason"]=="SHADOW"
            row=next(x for x in a.recent_sniper_scan_log if x["symbol"]=="SOL/USDT")
            assert row["best_setup"]=="MICRO_FLAG" and row["decision_action"]=="LONG"
        assert a.sniper_v8.cards()[0]["outcome_status"]=="SENT"
    finally:
        await a.sniper_v8.stop()
        a.repo.close()


def test_reproduce_structural_squeeze_from_raw_inputs():
    from datetime import timedelta
    from fastapi.encoders import jsonable_encoder
    from binhphap.core.domain import BTCMacroContext
    from binhphap.sniper.detector import detect_sniper_setups
    from binhphap.sniper.policy import context
    from binhphap.sniper.evaluation import reproduce
    start = datetime(2026,3,6,10,tzinfo=timezone.utc)
    bars = []
    for i in range(600):
        o = 100
        c = 100.04 if i//5%2==0 else 99.96
        h,l,vol = 100.22,99.78,100
        if i>=595:
            o = 100.04 + i%5*.14
            c = 100.18 + i%5*.15
            h,l,vol = c+.04,o-.04,240
        bars.append(Candle(timestamp=start+timedelta(minutes=i),open=o,close=c,high=h,low=l,volume=vol))
    end = start+timedelta(minutes=600)
    hourly = [Candle(timestamp=end-timedelta(hours=i),open=100,close=100,high=101,low=99,volume=500)
              for i in range(120,0,-1)]
    args = dict(symbol="SOL/USDT",candles_m1=bars,candles_h1=hourly,btc_candles_m1=bars,
                btc_context=BTCMacroContext(shock_state="calm",btc_1h_trend_bias="bullish"),
                obi=.22,account_equity_usd=1000,decision_time=end,fast_scalp_profile=False)
    sig = next(s for s in detect_sniper_setups(**args) if s.setup_name=="VOLATILITY_SQUEEZE_BREAKOUT")
    assert sig.stop_loss==pytest.approx(sig.invalidation_price,abs=1e-8) and sig.timeframe=="5m"
    snap = snapshot()
    snap.update(detector_inputs=jsonable_encoder(args),context=context(bars,hourly,1),
                signal=dict(sig.model_dump(mode="json"),created_epoch=end.timestamp()))
    snap["book"].update(asks=[[100.78,200]],bids=[[100.77,200]])
    result = replay(snap)
    assert "plan" in result, result
    assert reproduce(snap)==result


@pytest.mark.parametrize("side", ["LONG", "SHORT"])
@pytest.mark.parametrize("wallet", ["Telegram", "Algorithm", "Research"])
def test_full_tp1_even_when_price_jumps_over_tp2(ledger, side, wallet):
    snap = dict(snapshot(), exit_policy="TP1_FULL")
    long = side == "LONG"
    if not long:
        snap["signal"].update(side=side, tp1=98, tp2=97, stop_loss=101, max_chase_price=99.9)
        snap["book"].update(asks=[[100.01, 200]], bids=[[100, 200]])
        snap["context"]["alignment"] = dict.fromkeys(snap["context"]["alignment"], "DOWN")
    p = plan(**replay(snap)["plan"])
    assert p["partial_qty"] == p["qty"]
    snap["signal"]["tp2"] = 150 if long else 50
    assert replay(snap)["plan"]["net_rr"] == p["net_rr"]
    snap["signal"]["tp1"] = 100.5 if long else 99.5
    assert replay(snap)["status"] == "NET_RR_OR_MARGIN"
    ledger.stage(wallet, p, 103, 103 if wallet == "Telegram" else None)
    assert ledger.observe(wallet, "one", 104, 104, 100 if long else 100.01, 99.99 if long else 100) == "SIMULATED_FILLED"
    price = 106 if long else 94
    assert ledger.observe(wallet, "one", 105, 105, price+.01, price) == "CLOSED"
    closed = ledger.get(wallet, "one")
    assert closed["outcome"] == "TP1" and closed["remaining"] == 0
    assert closed["exit"] == p["tp1"] and closed["stop"] == p["stop"]
    assert closed["net"] == pytest.approx(2*p["qty"] - closed["fees"])


@pytest.mark.parametrize("sign", [1, -1])
def test_reference_tp2_screen(sign):
    from binhphap.sniper.ticket import extension_possible, ticket
    ctx = snapshot()["context"]
    ctx.update(momentum="ACCELERATING", alignment=dict.fromkeys(ctx["alignment"], "UP" if sign == 1 else "DOWN"))
    p = plan(side="LONG" if sign == 1 else "SHORT", tp1=100+2*sign, tp2=100+3*sign, news="CLEAR",
             display=dict(alignment=ctx["alignment"], grade="A", phase="PULLBACK", btc="calm", cvd=sign, spread=1),
             current_price=100, score=79, fee_source="MEXC_TAKER_ESTIMATE")
    bars = [SimpleNamespace(close=100, high=104, low=96)]*26
    cvd = dict(cvd_60s_usd=sign)
    bars[-1] = SimpleNamespace(close=100-sign, high=104, low=96)
    assert not extension_possible(p, ctx, bars, cvd)
    bars[-1].close = 100+sign
    p["show_tp2"] = extension_possible(p, ctx, bars, cvd)
    assert p["show_tp2"] and "Chỉ tham khảo" in ticket(p, 103)
    assert not extension_possible(p, ctx, bars[1:], cvd)
    assert not extension_possible(p, ctx, bars, dict(cvd_60s_usd=-sign))
    assert not extension_possible(dict(p, news="WARNING"), ctx, bars, cvd)
    assert not extension_possible(dict(p, tp2=p["tp1"]), ctx, bars, cvd)
    p["show_tp2"] = extension_possible(dict(p, tp2=100+5*sign), ctx, bars, cvd)
    assert not p["show_tp2"] and "TP2" not in ticket(p, 103)


def test_risk_diagnostics_separate_maintenance_and_reward(monkeypatch):
    from binhphap.sniper.cross_paper import CrossPaper
    from binhphap.sniper.runtime import risk_messages
    snap = dict(snapshot(), exit_policy="TP1_FULL", risk_diagnostics=True)
    snap["context"]["alignment"]["H1"] = "RANGE"
    snap["signal"]["tp1"] = 101.2
    result = replay(snap)
    assert result["status"] == "NET_RR_LOW"
    d = result["risk_check"]
    assert d["gross_rr"] > 1 > d["net_rr"]
    assert d["reward"]/d["risk"] == pytest.approx(d["net_rr"])
    assert "H1 và M15" in risk_messages(result)[-1]
    assert "ký quỹ" not in " ".join(risk_messages(result)).lower()
    monkeypatch.setattr(CrossPaper, "_maintenance_requirement", staticmethod(lambda *_: (999,0)))
    assert "Ký quỹ" in " ".join(risk_messages(replay(snap)))
    snap["signal"]["tp1"] = 102
    result = replay(snap)
    assert result["status"] == "MAINTENANCE_LIMIT"
    assert not any("chỉ đạt" in msg for msg in risk_messages(result))


@pytest.mark.parametrize("sign",[1,-1])
def test_tp1_accepts_one_to_five_only_after_costs(sign):
    from binhphap.sniper.policy import MIN_NET_RR, meets_rr
    from binhphap.sniper.runtime import risk_messages
    assert MIN_NET_RR == .2 and meets_rr(2,10,MIN_NET_RR)
    assert not meets_rr(1.999,10,MIN_NET_RR)
    assert not meets_rr(0,10,MIN_NET_RR)
    snap = dict(snapshot(),exit_policy="TP1_FULL",risk_diagnostics=True)
    if sign == -1:
        snap["signal"].update(side="SHORT",stop_loss=101,tp2=97,max_chase_price=99.9)
        snap["book"].update(asks=[[100.01,200]],bids=[[100,200]])
        snap["context"]["alignment"] = dict.fromkeys(snap["context"]["alignment"],"DOWN")
    snap["signal"]["tp1"] = 100+sign*.37
    assert replay(snap)["status"]=="NET_RR_LOW"
    snap["min_net_rr"] = MIN_NET_RR
    plan = replay(snap)["plan"]
    assert plan["min_net_rr"] == .2 < plan["net_rr"] < .21
    assert plan["expected_risk"] <= 10 and plan["partial_qty"] == plan["qty"]
    snap["signal"]["tp1"] = 100+sign*.36
    result = replay(snap)
    assert result["status"]=="NET_RR_LOW"
    assert "0.2R" in risk_messages(result)[0]
