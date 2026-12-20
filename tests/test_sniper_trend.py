from datetime import datetime, timedelta, timezone

import pytest

from binhphap.core.domain import Candle
from binhphap.sniper.detector import detect_sniper_setups
from binhphap.sniper.policy import context, route


END = datetime(2026,1,15,12,tzinfo=timezone.utc)


def series(count, minutes, sign=0):
    bars = []
    for i in reversed(range(1,count+1)):
        price = 100-sign*i*.03
        bars.append(Candle(timestamp=END-timedelta(minutes=i*minutes),open=price,close=price,
                           high=price+.08,low=price-.08,volume=10))
    return bars


@pytest.mark.parametrize("sign,direction",[(1,"UP"),(-1,"DOWN")])
def test_primary_tf_and_closed_context(sign,direction):
    bars,hours = series(600,1,sign),series(100,60,-sign)
    ctx = context(bars,hours,2)
    assert ctx["phase"]=="TREND_"+direction
    assert ctx["alignment"]["H1"]!=direction
    assert ctx["phase_age"]==12
    assert ctx["frames"]["M1"]["strength"]>0
    assert len(ctx["explanations"])==5
    # M1 can update while M3/M5/M15/H1 are still in progress.
    next_bar = bars[-1].model_copy(update={"timestamp":END,"high":130,"close":129})
    next_hour = next_bar.model_copy(update={"high":200})
    after = context(bars+[next_bar],hours+[next_hour],2)
    for key in ("M3","M5","M15","H1"):
        assert after["frames"][key]==ctx["frames"][key]
    assert after["phase"]=="EXTREME" and after["previous_phase"]==ctx["phase"]
    assert after["phase_age"]==1 and after["shadow_setups"]==[]
    with pytest.raises(ValueError,match="DATA_GAP"):
        context(bars[:-2]+bars[-1:],hours,2)


@pytest.mark.parametrize("side,trap",[("LONG","BEAR_TRAP"),("SHORT","BULL_TRAP")])
def test_range_sweep_research_only(side,trap):
    bars,hours = series(600,1),series(100,60)
    values = dict(low=99.82,close=100.06) if side=="LONG" else dict(high=100.18,close=99.94)
    bars[-1] = bars[-1].model_copy(update=values)
    ctx = context(bars,hours,1)
    assert ctx["phase"]=="RANGE"
    assert ctx["traps"]==[trap]
    assert ctx["shadow_setups"]==["RANGE_SWEEP_"+side]
    opposite = "LONG" if side=="SHORT" else "SHORT"
    assert route(dict(side=opposite,timeframe="1m",setup_name="SFP"),ctx,"CLEAR")=="SHADOW"
    assert all(x.setup_name not in ctx["shadow_setups"] for x in detect_sniper_setups(
        symbol="BTC/USDT",candles_m1=bars,candles_h1=hours,trend_context=ctx,decision_time=END))


def test_research_ema_reclaim():
    bars = series(600,1,1)
    bars[-1] = bars[-1].model_copy(update=dict(low=99.74,close=100.04))
    ctx = context(bars,series(100,60,1),2)
    assert ctx["shadow_setups"]==["EMA9_RECLAIM_LONG"]
    assert route(dict(side="LONG",timeframe="1m",setup_name="EMA9_RECLAIM_LONG"),ctx,"CLEAR")=="SHADOW"


def test_expansion_retest_and_spoof():
    bars = series(600,1)
    bars[-2] = bars[-2].model_copy(update=dict(high=100.36,close=100.29))
    bars[-1] = bars[-1].model_copy(update=dict(open=100.28,low=100.08,high=100.40,close=100.33))
    ctx = context(bars,series(100,60),1)
    assert ctx["phase"]=="EXPANSION"
    assert ctx["shadow_setups"]==["BREAK_RETEST_LONG"]
    ctx["traps"].append("BID_SPOOF")
    assert route(dict(side="LONG",timeframe="1m",setup_name="SFP"),ctx,"CLEAR")=="SHADOW"


def test_adx_structure_break_and_single_close_debounce():
    bars, hours = series(600,1), series(100,60)
    bars[-1] = bars[-1].model_copy(update=dict(close=100.55,high=100.56))
    frame = context(bars,hours,1)["frames"]["M1"]
    assert frame["break_event"]=="BOS_UP"
    assert frame["direction"]=="RANGE"
    trending = series(600,1,1)
    before = context(trending,hours,1)["frames"]["M1"]
    assert before["adx"]==100 and before["adx_ready"]
    trending[-1] = trending[-1].model_copy(update=dict(close=99.4,low=99.39))
    assert context(trending,hours,1)["frames"]["M1"]["break_event"]=="CHOCH_DOWN"


def test_exhaustion_and_suspicious_volume_quarantine():
    bars, hours = series(600,1), series(100,60)
    bars[-1] = bars[-1].model_copy(update=dict(volume=40))
    ctx = context(bars,hours,1)
    assert "FAKE_VOLUME" in ctx["traps"]
    for side in ("LONG","SHORT"):
        assert route(dict(side=side,timeframe="1m",setup_name="SFP"),ctx,"CLEAR")=="SHADOW"
    bars = series(600,1,1)
    bars[-2] = bars[-2].model_copy(update=dict(close=100.01))
    bars[-1] = bars[-1].model_copy(update=dict(volume=25,high=100.22,close=99.94))
    assert "EXHAUSTION_LONG" in context(bars,hours,1)["traps"]


def test_no_future_context_reuse_or_subsecond_bars():
    bars, hours = series(600,1), series(100,60)
    ctx = context(bars,hours,1)
    assert detect_sniper_setups(symbol="BTC/USDT",candles_m1=bars,trend_context=ctx,
                                decision_time=END-timedelta(seconds=1))==[]
    bars[-1] = bars[-1].model_copy(update=dict(timestamp=bars[-1].timestamp+timedelta(milliseconds=1)))
    with pytest.raises(ValueError,match="DATA_GAP"):
        context(bars,hours,1)
