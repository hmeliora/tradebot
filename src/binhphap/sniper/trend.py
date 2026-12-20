"""Causal Sniper trend state. All timestamps refer to UTC candle opens."""
from datetime import timezone
from math import isfinite
from typing import NamedTuple


class Bar(NamedTuple):
    t: int
    open: float
    high: float
    low: float
    close: float
    volume: float


def _bar(b):
    ts = b.timestamp if b.timestamp.tzinfo else b.timestamp.replace(tzinfo=timezone.utc)
    if ts.microsecond:
        raise ValueError("DATA_GAP")
    return Bar(int(ts.timestamp()), b.open, b.high, b.low, b.close, b.volume)


def _check(rows, period):
    for i, bar in enumerate(rows):
        if bar.t % period or (i and bar.t != rows[i-1].t+period):
            raise ValueError("DATA_GAP")
        if (not all(isfinite(x) for x in bar[1:]) or bar.volume < 0 or bar.low <= 0
                or bar.high < max(bar.open, bar.close) or bar.low > min(bar.open, bar.close)):
            raise ValueError("INVALID_CANDLE")


def _closed(rows, n):
    # Input is contiguous. Drop the first and last incomplete UTC buckets.
    start = (-rows[0].t//60) % n
    result = []
    for i in range(start, len(rows)-n+1, n):
        group = rows[i:i+n]
        result.append(Bar(group[0].t, group[0].open, max(x.high for x in group),
                          min(x.low for x in group), group[-1].close, sum(x.volume for x in group)))
    return result


def _ranges(rows):
    return [max(b.high, a.close)-min(b.low, a.close) for a,b in zip(rows,rows[1:])]


def _adx14(rows):
    """Wilder smoothed directional movement. The TR divisor cancels in DX."""
    if len(rows) < 28:
        return 0.0
    plus = minus = adx = 0.0
    for i, (prev, cur) in enumerate(zip(rows, rows[1:]), 1):
        up, down = cur.high-prev.high, prev.low-cur.low
        if i > 14:
            plus *= 13/14
            minus *= 13/14
        plus += up if up > max(0,down) else 0
        minus += down if down > max(0,up) else 0
        if i >= 14:
            dx = 100*abs(plus-minus)/(plus+minus) if plus+minus else 0
            adx = adx+dx/14 if i <= 27 else adx+(dx-adx)/14
    return round(adx,2)


def _frame(rows, diagnostics=True):
    rows = rows[-55:]
    atr = sum(_ranges(rows[-15:]))/14
    fast = slow = rows[0].close
    gaps = []
    for bar in rows:
        fast += (bar.close-fast)/5
        slow += (bar.close-slow)/11
        gaps.append((fast, fast-slow))
    old, new = rows[-8:-4], rows[-4:]
    high = max(x.high for x in new)-max(x.high for x in old)
    low = min(x.low for x in new)-min(x.low for x in old)
    swing = 1 if min(high,low)>0 else -1 if max(high,low)<0 else 0
    scale = max(atr, rows[-1].close*1e-9)
    slope, gap = (fast-gaps[-4][0])/scale, (fast-slow)/scale
    # Only accept a direction after consecutive closes on the same side of the EMA band.
    sign = 1 if gap>.18 and slope>.06 else -1 if gap<-.18 and slope<-.06 else 0
    if swing == -sign or sign*gaps[-2][1] < .12*scale:
        sign = 0
    direction = {1:"UP",-1:"DOWN",0:"RANGE"}[sign]
    adx = _adx14(rows) if diagnostics else 0
    strength = min(100,round(30*abs(gap)+20*abs(slope)+15*int(sign!=0 and sign==swing)+.25*adx))
    # Confirm a break with a close beyond the previous 12-bar range, never with the wick alone.
    prior = rows[-13:-1]
    edge = 1 if rows[-1].close>max(b.high for b in prior) else -1 if rows[-1].close<min(b.low for b in prior) else 0
    event = "NONE"
    if edge:
        event = ("CHOCH_" if edge*gaps[-2][1]<-.18*scale else "BOS_")+("UP" if edge==1 else "DOWN")
    state = "volatility_compression" if atr/rows[-1].close < .0045 else "ranging"
    if sign:
        state = ("strong_" if strength>=70 else "developing_")+direction.lower()+"trend"
    elif abs(gap)>.35:
        state = "transition"
    if atr/rows[-1].close >= .025:
        state = "high_volatility"
    return dict(direction=direction, state=state, strength=strength, atr=atr, ema9=fast, ema21=slow,
                adx=adx, adx_ready=len(rows)>=28, break_event=event,
                structure={1:"HH_HL",-1:"LH_LL",0:"MIXED"}[swing], open_time=rows[-1].t)


def _phase(rows, frames):
    ranges = _ranges(rows[-61:])
    atr = frames["M1"]["atr"]
    if atr<=0:
        raise ValueError("INSUFFICIENT_DATA")
    ratio = sum(ranges[-5:])*11/max(sum(ranges[:-5]),1e-12)
    move = abs(rows[-1].close-rows[-4].close)/atr
    v = "EXTREME" if ratio>3 or max(ranges[-3:])>6*atr else "HIGH" if ratio>1.6 else "NORMAL"
    comp = "COMPRESSED" if ratio<.65 else "EXPANDING" if ratio>1.3 else "NONE"
    momentum = "EXHAUSTED" if move>4 else "ACCELERATING" if move>1 else "STABLE"
    fast, mid, slow = [frames[k]["direction"] for k in ("M1","M3","M5")]
    if v=="EXTREME" or frames["M5"]["state"]=="high_volatility":
        phase, v = "EXTREME", "EXTREME"
    elif move>4:
        phase = "EXHAUSTION"
    elif comp=="COMPRESSED":
        phase = "COMPRESSION"
    elif comp=="EXPANDING" and move>1:
        phase = "EXPANSION"
    elif mid!=slow:
        phase = "TRANSITION"
    elif slow=="RANGE":
        phase = "RANGE"
    elif fast!=slow:
        phase = "PULLBACK"
    else:
        phase = "TREND_"+slow
    structure = "TRANSITION" if mid!=slow else "PULLBACK" if fast!=slow else "RANGE" if slow=="RANGE" else "TREND"
    return phase, structure, v, comp, momentum


def _research(rows, phase, frames):
    """Observations only. Never construct live SniperSignal objects."""
    prev, last = rows[-2:]
    before = rows[-22:-2]
    upper, lower = max(b.high for b in before), min(b.low for b in before)
    atr = frames["M1"]["atr"]
    traps, setups = [], []
    typical = sum(x.volume for x in before)/len(before)
    relative_volume = last.volume/typical if typical else 0
    # A volume spike with no displacement is a warning, not proof of manipulation.
    if relative_volume>=3 and abs(last.close-last.open)<.15*atr and abs(last.close-prev.close)<.3*atr:
        traps.append("FAKE_VOLUME")
    for side, d, edge, extreme in (("LONG",1,upper,last.high), ("SHORT",-1,lower,last.low)):
        if d*(extreme-edge)>.1*atr and d*(last.close-edge)<0:
            traps.append("BULL_TRAP" if d==1 else "BEAR_TRAP")
        if d*(last.close-rows[-4].close)>3*atr:
            traps.append("FOMO_"+side)
        if (relative_volume>=2 and d*(prev.close-rows[-7].close)>atr
                and d*(extreme-last.close)>.65*atr and d*(last.close-last.open)<=0):
            traps.append("EXHAUSTION_"+side)
        pull = last.low if d==1 else last.high
        if phase in ("TREND_UP","TREND_DOWN","PULLBACK") and frames["M5"]["direction"]==("UP" if d==1 else "DOWN"):
            ema = frames["M1"]["ema9"]
            if d*(pull-ema)<=0 and d*(last.close-ema)>.1*atr and d*(last.close-prev.close)>0:
                setups.append("EMA9_RECLAIM_"+side)
        if phase in ("EXPANSION","TRANSITION") and d*(prev.close-edge)>0 and abs(pull-edge)<=.25*atr and d*(last.close-edge)>0:
            setups.append("BREAK_RETEST_"+side)
        if phase in ("RANGE","COMPRESSION") and lower<last.close<upper:
            boundary = lower if d==1 else upper
            if d*(pull-boundary)<-.1*atr and d*(last.close-last.open)>.2*atr:
                setups.append("RANGE_SWEEP_"+side)
    return traps, setups


def context(bars, hourly, spread):
    if len(bars)<300 or len(hourly)<57:
        raise ValueError("INSUFFICIENT_DATA")
    rows = [_bar(x) for x in bars]
    _check(rows,60)
    end = rows[-1].t+60
    hours = [b for b in map(_bar,hourly) if b.t+3600<=end]
    if len(hours)<57 or hours[-1].t+3600!=end//3600*3600:
        raise ValueError("INSUFFICIENT_DATA")
    _check(hours,3600)
    series = {"M1":rows, **{f"M{n}":_closed(rows,n) for n in (3,5,15)}, "H1":hours}
    frames = {key:_frame(seq) for key,seq in series.items()}
    alignment = {key:frame["direction"] for key,frame in frames.items()}
    phase, structure, volatility, compression, momentum = _phase(rows,frames)
    previous, age = phase, 1
    # Reconstruct up to 12 closed M1 observations to make restarts and replay identical.
    for offset in range(1,12):
        prior = {}
        for n in (1,3,5):
            key = f"M{n}"
            drop = end//(60*n)-(end-60*offset)//(60*n)
            prior[key] = _frame(series[key][:-drop],diagnostics=False) if drop else frames[key]
        if prior["M1"]["atr"]<=0:
            break
        previous = _phase(rows[:-offset],prior)[0]
        if previous!=phase:
            break
        age += 1
    traps, setups = _research(rows,phase,frames)
    return dict(direction=alignment["M5"], alignment=alignment, atr=frames["M1"]["atr"],
                structure=structure, volatility=volatility, compression=compression,
                liquidity="GOOD" if isfinite(spread) and 0<=spread<=6 else "THIN", momentum=momentum,
                frames=frames, phase=phase, previous_phase=previous, phase_age=age,
                traps=traps, shadow_setups=setups, closed_at=end,
                explanations=[f"{tf} {f['direction']} · {f['structure']} · ADX {f['adx'] if f['adx_ready'] else '—'} · {f['break_event']} · sức mạnh {f['strength']}/100"
                              for tf,f in frames.items()])
