"""Closed-frame candidates. All must still pass the common execution policy."""
from .structure import frame_bars, pivots


def relative(bars, btc, end):
    rows = []
    for series in (bars, btc):
        tail = [b for b in series if b.timestamp.timestamp() < end][-61:]
        if len(tail) != 61 or any(b.timestamp.timestamp()!=end-(61-i)*60 or
                                 not 0 < b.close < float("inf") for i,b in enumerate(tail)):
            return []
        rows.append([tail[-1].close/tail[-1-n].close-1 for n in (5,15,60)])
    return [a-b for a,b in zip(*rows)]


def candidates(bars, btc, end, alignment):
    edge = relative(bars, btc or [], end)
    for m in (1,3,5):
        frame = frame_bars(bars,end,m)
        if not frame:
            continue
        history, prev, last = frame[:-1], frame[-2], frame[-1]
        vol = sum(b.volume for b in history)
        atr = sum(b.high-b.low for b in history)/20
        if vol <= 0 or atr <= 0 or last.volume < 1.2*vol/20:
            continue
        mean = sum(b.close*b.volume for b in history)/vol
        sigma = (sum(b.volume*(b.close-mean)**2 for b in history)/vol)**.5
        highs,lows = pivots(history[:-1])
        for sign, direction in ((1,"UP"),(-1,"DOWN")):
            px = last.close
            if sign*(px-last.open) < .25*atr:
                continue
            extreme = last.low if sign==1 else last.high
            stop = extreme-sign*.25*atr
            risk = sign*(px-stop)
            if not .45*atr <= risk <= 2.5*atr:
                continue
            trend = alignment.get("M5")==direction and alignment.get("M15")==direction
            flat = alignment.get("M15")==alignment.get("H1")=="RANGE"
            breaks, sweeps = (highs,lows) if sign==1 else (lows,highs)
            signals = []
            if trend and breaks:
                level = breaks[-1]
                if (sign*(history[-2].close-level)<=0 < sign*(prev.close-level)
                        and abs(extreme-level)<=.25*atr and sign*(px-level)>.15*atr):
                    signals.append(("SWING_RETEST", "Phá swing, kiểm định lại và giữ giá",px+sign*1.5*risk))
            if len(sweeps)>=2 and abs(sweeps[-1]-sweeps[-2])<=.2*atr:
                levels = [sign*x for x in sweeps[-2:]]
                if (sign*extreme < min(levels) and sign*px > max(levels)
                        and sign*(last.open-extreme) >= .35*(last.high-last.low)):
                    signals.append(("EQUAL_LEVEL_FAKEOUT","Quét hai cực trị ngang nhau rồi đóng lại bên trong",px+sign*1.3*risk))
            band = mean-sign*2*sigma
            if (flat and sigma>0 and sign*(extreme-band)<0 < sign*(px-band)
                    and sign*(mean-px)>=risk):
                signals.append(("VWAP_BAND_REVERSION","Rút chân qua biên 2σ, mục tiêu VWAP",mean))
            if (trend and edge and all(sign*x>.001 for x in edge)
                    and sign*(px-(max(b.high for b in history[-5:]) if sign==1
                                  else min(b.low for b in history[-5:])))>0):
                signals.append(("BTC_RELATIVE_BREAK","Phá biên cùng sức mạnh tương đối 5/15/60 phút so với BTC",px+sign*1.5*risk))
            for name,reason,tp in signals:
                pad = min(.1*atr,px*.0005,risk*.2)
                yield dict(timeframe=f"{m}m",setup_name=name,side="LONG" if sign==1 else "SHORT",
                           entry_low=px-pad,entry_high=px+pad,max_chase_price=px+sign*2*pad,
                           stop_loss=stop,tp1=tp,tp2=tp,ts=last.timestamp,
                           reasons=[reason,f"RVOL {20*last.volume/vol:.2f}×"])
