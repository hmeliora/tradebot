"""Closed-bar structure, directional patterns and volume context."""
from math import isfinite

from binhphap.exchanges.historical_store import resample_candles


def frame_bars(bars, end, minutes):
    count = minutes * 21
    tail = [b for b in bars if b.timestamp.timestamp() < end][-count:]
    if end % (60*minutes) or len(tail) != count:
        return []
    for i, b in enumerate(tail):
        if (b.timestamp.timestamp() != end - (count-i)*60 or b.volume < 0
                or not all(isfinite(v) for v in (b.open,b.high,b.low,b.close,b.volume))
                or b.low > min(b.open,b.close) or b.high < max(b.open,b.close)):
            return []
    return resample_candles(tail, f"{minutes}m") if minutes > 1 else tail


def pivots(bars):
    highs, lows = [], []
    for i in range(2,len(bars)-2):
        others = bars[i-2:i]+bars[i+1:i+3]
        if bars[i].high > max(b.high for b in others):
            highs.append(bars[i].high)
        if bars[i].low < min(b.low for b in others):
            lows.append(bars[i].low)
    return highs,lows


def read_frame(bars):
    if len(bars) < 21:
        return None
    past = bars[-21:-1]
    a,b,c = bars[-3:]
    avg = sum(x.volume for x in past)/20
    atr = sum(x.high-x.low for x in past)/20
    if avg <= 0 or atr <= 0:
        return None
    rvol = c.volume/avg
    span = c.high-c.low
    body = abs(c.close-c.open)
    high = max(x.high for x in past[-10:])
    low = min(x.low for x in past[-10:])
    up = c.close > c.open
    direction = 1 if up else -1 if body else 0
    patterns = {}

    def tag(name, sign):
        patterns[name] = sign

    if b.high < a.high and b.low > a.low:
        if c.close > a.high or c.close < a.low:
            tag("Inside Bar", 1 if c.close > a.high else -1)
    mother = bars[-4]
    if a.high < mother.high and a.low > mother.low:
        if b.low < a.low and b.high < a.high and c.close > a.high:
            tag("Hikkake", 1)
        if b.high > a.high and b.low > a.low and c.close < a.low:
            tag("Hikkake", -1)
    if span and body >= .9*span and span >= atr:
        tag("Marubozu", direction)
    if span >= .6*atr and body <= .1*span and rvol >= 1.5:
        tag("Doji volume cao", 0)
    if (b.close-b.open)*direction < 0:
        if (min(c.open,c.close) > min(b.open,b.close) and max(c.open,c.close) < max(b.open,b.close)
                and abs(b.close-b.open) >= .7*atr):
            tag("Harami",direction)
        if body >= .4*atr and (abs(c.low-b.low) if up else abs(c.high-b.high)) <= .1*atr:
            tag("Tweezer Bottom" if up else "Tweezer Top",direction)
    if (direction*(a.open-a.close) > .6*atr and abs(b.close-b.open) < .3*atr
            and body >= .5*atr and direction*(c.close-(a.open+a.close)/2) > 0
            and (b.low <= a.low if up else b.high >= a.high)):
        tag("Morning Star" if up else "Evening Star",direction)
    if (direction and all(direction*(x.close-x.open) >= .5*atr for x in (a,b,c))
            and direction*(c.close-b.close) > 0 and direction*(b.close-a.close) > 0
            and all(min(x.open,x.close) <= y.open <= max(x.open,x.close) for x,y in ((a,b),(b,c)))):
        tag("Three White Soldiers" if up else "Three Black Crows",direction)

    highs,lows = pivots(past)
    trend = 0
    if len(highs)>=2 and len(lows)>=2:
        if highs[-1]>highs[-2] and lows[-1]>lows[-2]:
            trend = 1
        elif highs[-1]<highs[-2] and lows[-1]<lows[-2]:
            trend = -1
    top, bottom = highs[-1] if highs else high, lows[-1] if lows else low
    brk = 1 if b.close <= top < c.close else -1 if b.close >= bottom > c.close else 0
    if span >= atr and rvol >= 2 and body < .25*span:
        if c.high > high and c.close < high and c.low >= low:
            tag("Kiệt sức mua",-1)
        elif c.low < low and c.close > low and c.high <= high:
            tag("Kiệt sức bán",1)
    if brk:
        tag("CHoCH" if trend == -brk else "BOS" if trend == brk else "Phá biên", brk)
    elif c.low < low and c.high <= high and c.close > low and min(c.open,c.close)-c.low >= .35*span:
        tag("Quét đáy",1)
    elif c.high > high and c.low >= low and c.close < high and c.high-max(c.open,c.close) >= .35*span:
        tag("Quét đỉnh",-1)

    # Two closed bars: break beyond the prior range, then reclaim on volume.
    floor = min(x.low for x in past[-11:-1])
    ceiling = max(x.high for x in past[-11:-1])
    if rvol >= 1.2 and b.close<floor<c.close and up:
        tag("Phá đáy thất bại",1)
    if rvol >= 1.2 and b.close>ceiling>c.close and direction==-1:
        tag("Phá đỉnh thất bại",-1)
    wick = rejection(bars[-21:])
    if wick:
        tag("Rút chân volume lớn" if wick>0 else "Rút đầu volume lớn",wick)
    previous = rejection(bars[-21:-1])
    if previous and rvol>=1 and direction==previous and (
            c.close>b.high if previous>0 else c.close<b.low):
        tag("Xác nhận rút chân" if previous>0 else "Xác nhận rút đầu",previous)
    vsa = "Trung tính"
    if rvol >= 1.8 and (span < .7*atr or body <= .25*span):
        vsa = "Có thể hấp thụ"
    elif brk and rvol < .8:
        vsa = "Phá biên ít volume"
    elif rvol >= 1.5 and body >= .65*span and span >= atr:
        vsa = "Đẩy giá mạnh"
    return dict(patterns=patterns, vsa=vsa, rvol=round(rvol,3), direction=direction,
                high=high, low=low, close=c.close)


def enrich(check, primary, secondary, side):
    if not check or not primary:
        return check
    sign = 1 if side == "LONG" else -1
    adverse = [k for k,v in primary["patterns"].items() if v == -sign]
    penalty = check["penalty"]
    if any(k.endswith("thất bại") for k in adverse):
        penalty = max(penalty,8)
    if any(k.startswith("Xác nhận rút") for k in adverse):
        penalty = max(penalty,10)
    elif any(k.startswith("Rút ") for k in adverse):
        penalty = max(penalty,6)
    if adverse and primary["rvol"] >= 1.5 and primary["vsa"] != "Có thể hấp thụ":
        penalty = max(penalty, 12 if "CHoCH" in adverse else 8 if "BOS" in adverse else 6)
    if primary["vsa"] == "Phá biên ít volume" and any(
            primary["patterns"].get(k) == sign for k in ("CHoCH","BOS","Phá biên")):
        penalty = max(penalty,5)
    agreement = "Thiếu MEXC"
    if secondary:
        product = primary["direction"]*secondary["direction"]
        agreement = "Cùng chiều" if product > 0 else "Trái chiều" if product < 0 else "Trung tính"
        if product < 0 and min(primary["rvol"],secondary["rvol"]) >= 1.5:
            penalty = max(penalty,6)
            agreement = "Trái chiều mạnh"
    labels = [f"{k} {'↑' if v>0 else '↓' if v<0 else '·'}" for k,v in primary["patterns"].items()]
    if primary["vsa"] != "Trung tính":
        labels.append(primary["vsa"])
    labels.append(agreement + (f" · MEXC {secondary['rvol']:.2f}×" if secondary else ""))
    return dict(check, primary=primary, secondary=secondary, agreement=agreement, penalty=penalty,
                label=check["label"].replace("RVOL","Binance RVOL")+" · "+" · ".join(labels))


def chart_context(candles, seconds, now, deltas, oi):
    closed = [b for b in candles if b.timestamp.timestamp()+seconds <= now][-120:]
    events = []
    current = None
    for i in range(20,len(closed)):
        window = closed[i-20:i+1]
        stamp = int(window[-1].timestamp.timestamp())
        if stamp-window[0].timestamp.timestamp() != 20*seconds:
            current = None
            continue
        current = read_frame(window)
        if current and current["patterns"]:
            events.append(dict(time=stamp, patterns=current["patterns"]))
    flow = []
    cumulative = 0
    for b in closed:
        t = int(b.timestamp.timestamp())
        if all(k in deltas for k in range(t,t+seconds,60)):
            value = sum(deltas[k] for k in range(t,t+seconds,60))
            cumulative += value
            flow.append(dict(time=t, delta=round(value), cvd=round(cumulative)))
        else:
            cumulative = 0
    return dict(levels=current, events=events, flow=flow, oi=[v for t,v in oi if 0<=now-t<=1260])


def session_trends(bars, end):
    """Same clock horizon across frames. Discard partial or discontinuous frames."""
    result = {}
    for m in (1,3,5):
        close = int(end)//(m*60)*(m*60)
        key = f"M{m}"
        result[key] = {}
        tail = [b for b in bars if b.timestamp.timestamp()<close][-360:]
        if len(tail)!=360 or any(
                b.timestamp.timestamp()!=close-60*(360-i)
                or not all(isfinite(x) and x>0 for x in (b.open,b.close,b.high,b.low))
                or b.low>min(b.open,b.close) or b.high<max(b.open,b.close)
                for i,b in enumerate(tail)):
            continue
        frame = tail if m==1 else resample_candles(tail,f"{m}m")
        half = len(frame)//2
        change = 100*(frame[-1].close/frame[0].open-1)
        # Compare mean closing prices in both halves, normalized by typical range.
        shift = sum(b.close-a.close for a,b in zip(frame[:half],frame[half:]))/half
        unit = sum(b.high-b.low for b in frame)/len(frame)
        direction = ("UP" if shift>unit and change>0 else
                     "DOWN" if shift < -unit and change<0 else "RANGE")
        result[key]["6"] = dict(direction=direction,change=round(change,3),end=close)
    return result


def rejection(bars):
    """Long wick at a ten-bar extreme, reclaim and volume expansion."""
    c = bars[-1]
    history = bars[:-1]
    span = c.high-c.low
    avg = sum(b.volume for b in history)/len(history)
    typical = sum(b.high-b.low for b in history)/len(history)
    if span<=0 or span<1.2*typical or avg<=0 or c.volume<1.5*avg:
        return 0
    low = min(b.low for b in history[-10:])
    high = max(b.high for b in history[-10:])
    if c.low<low<c.close and min(c.open,c.close)-c.low>=.45*span and c.high<=high:
        return 1
    if c.high>high>c.close and c.high-max(c.open,c.close)>=.45*span and c.low>=low:
        return -1
    return 0
