"""Independent signal relationships and read-only post-stop measurements."""
from collections import defaultdict
import json
import math

from .structure import frame_bars, pivots

WINDOWS = (5, 15, 30)


def stop_context(plan, minutes, end):
    bars = frame_bars(minutes,end,int(plan["timeframe"][:-1]))
    if not bars:
        return None
    atr = sum(max(b.high,a.close)-min(b.low,a.close) for a,b in zip(bars[-15:],bars[-14:]))/14
    if atr <= 0:
        return None
    long = plan["side"]=="LONG"
    sign = 1 if long else -1
    entry, stop = plan["entry_estimate"],plan["stop"]
    highs,lows = pivots(bars[:-1])
    levels = lows if long else highs
    # Most recent confirmed swing on the loss side. Do not move an issued stop.
    level = next((p for p in reversed(levels) if sign*(entry-p)>0),None)
    if level is None:
        return dict(atr=atr,level=None)
    near = sum(abs(p-level)<=.2*atr for p in levels)
    latest = bars[-1]
    extreme = latest.low if long else latest.high
    sweep = sign*(extreme-level)<0<sign*(latest.close-level)
    anchor = extreme if sweep else level
    clearance = sign*(anchor-stop)/atr
    return dict(atr=atr,level=level,cluster=near>=2,sweep=sweep,
                clearance=round(clearance,3),tight=clearance<.25,
                reference=anchor-sign*.25*atr)


def observe_stop(card, outcome, bars, end):
    """Use the first whole M1 after SL. No assumption about the stop candle."""
    start = math.ceil(outcome["end"]/60)*60
    by_time = {b.timestamp.timestamp(): b for b in bars}
    sign = 1 if card["side"]=="LONG" else -1
    entry,stop = card["entry_price"],card["stop_loss"]
    fee = card["fee_rate"]
    breakeven = entry*(1+sign*fee)/(1-sign*fee)
    result = dict(outcome.get("post_sl",{}))
    for n in WINDOWS:
        if (str(n) in result and not result[str(n)].get("gap")) or end < start+n*60:
            continue
        subset = [by_time.get(start+i*60) for i in range(n)]
        if any(not b or not 0<b.low<=b.high<math.inf for b in subset):
            if end >= start+n*60+180:
                result[str(n)] = dict(gap=True)
            continue
        best = max(b.high for b in subset) if sign==1 else min(b.low for b in subset)
        worst = min(b.low for b in subset) if sign==1 else max(b.high for b in subset)
        # In the first candle returning to Entry, the order of its extremes
        # is unknown. Report bounds rather than assume the wick occurred first.
        before = 0.
        bounds = None
        for bar in subset:
            adverse = bar.low if sign==1 else bar.high
            after = max(before,sign*(stop-adverse)*100/stop)
            favorable = bar.high if sign==1 else bar.low
            if sign*(favorable-entry)>=0:
                bounds = [round(before,4),round(after,4)]
                break
            before = after
        result[str(n)] = dict(before_return=bounds,entry=sign*(best-entry)>=0,flat=sign*(best-breakeven)>=0,
                              tp=sign*(best-card["tp1"])>=0,
                              excess=round(max(0,sign*(stop-worst)/stop*100),4))
    return result


def stop_report(db):
    groups = defaultdict(list)
    for payload,result in db.execute("""SELECT c.payload,f.result FROM sniper_forward f
            JOIN sniper_cards c ON c.id=f.id WHERE json_extract(f.result,'$.status')='SL'
            AND json_extract(f.result,'$.post_sl') IS NOT NULL ORDER BY c.at DESC LIMIT 1000"""):
        card,outcome = json.loads(payload),json.loads(result)
        for name in ("Tất cả",card["setup_name"]):
            for n,item in outcome["post_sl"].items():
                groups[name,int(n)].append(item)
    rows = []
    for (name,n),items in sorted(groups.items(),key=lambda x:(x[0][0]!="Tất cả",x[0])):
        valid = [x for x in items if not x.get("gap")]
        rows.append(dict(name=name,minutes=n,n=len(valid),missing=len(items)-len(valid),
                         entry=sum(x["entry"] for x in valid),flat=sum(x["flat"] for x in valid),
                         tp=sum(x["tp"] for x in valid),
                         max_excess=max((x["excess"] for x in valid),default=None)))
    return rows


def relation(db, plan, now, exit_quote):
    """Classify a single independent follow-up at send time using the original signal."""
    rows = db.execute("""SELECT c.id,c.payload,f.result FROM sniper_cards c
        JOIN sniper_forward f ON c.id=f.id WHERE json_extract(c.payload,'$.symbol')=?
        AND json_extract(f.result,'$.status') IN ('TRACKING','PENDING')
        ORDER BY c.at DESC""",(plan["symbol"],))
    same,opposite = [],[]
    for key,payload,result in rows:
        card,obs = json.loads(payload),json.loads(result)
        if (card.get("entry_review") or {}).get("invalid") or not card.get("telegram_sent"):
            continue
        if now >= obs.get("deadline",card["created_epoch"]+card["ttl_seconds"]):
            continue
        if card["side"]==plan["side"]:
            same.append((key,card,obs))
        else:
            opposite.append(key)
    info = dict(opposite=opposite)
    if not same:
        return info
    key,base,obs = same[0]
    if len(same)>1 or base.get("parent_id") or obs["status"]!="TRACKING":
        raise ValueError("ADD_BUSY")
    if db.execute("""SELECT 1 FROM sniper_cards WHERE json_extract(payload,'$.parent_id')=?
            AND json_extract(payload,'$.telegram_sent')=1""",(key,)).fetchone():
        raise ValueError("ADD_LIMIT")
    if (plan["score"]<80 or plan["event_time"]<=obs["touch"]
            or (plan["setup"],plan["timeframe"])==(base["setup_name"],base["timeframe"])
            or (plan.get("fusion") or {}).get("conflict")
            or (plan.get("stop_context") or {}).get("tight")):
        raise ValueError("ADD_CONFIRMATION")
    sign = 1 if plan["side"]=="LONG" else -1
    entry = base["entry_price"]
    if not 0<=now-obs.get("last_at",0)<=10 or not obs.get("last"):
        raise ValueError("ADD_STALE")
    prices = (obs["last"],exit_quote)
    if any(not math.isfinite(px) or sign*(px-base["stop_loss"])<=0
           or sign*(px-base["tp1"])>=0 for px in prices):
        raise ValueError("ADD_CLOSED")
    net = [sign*(px-entry)-base["fee_rate"]*(px+entry) for px in prices]
    if min(net)>0:
        mode = "PROFIT"
    elif max(net)<0:
        mode = "LOSS"
        if plan["score"]<85:
            raise ValueError("ADD_LOSS_SCORE")
        new_entry = plan.get("entry_estimate")
        if (not new_entry or not math.isfinite(new_entry)
                or sign*(new_entry-base["stop_loss"])<=0
                or sign*(entry-new_entry)<=8*math.ulp(entry)):
            raise ValueError("ADD_PRICE")
        check = plan.get("candle_check") or {}
        primary = check.get("primary") or {}
        wick = "Rút chân volume lớn" if sign==1 else "Rút đầu volume lớn"
        aligned = primary.get("direction")==sign or primary.get("patterns",{}).get(wick)==sign
        if (not aligned or primary.get("rvol",0)<1 or check.get("penalty",0)>0
                or check.get("end")!=plan["event_time"]):
            raise ValueError("ADD_CANDLE")
    else:
        raise ValueError("ADD_UNCLEAR")
    info.update(parent_id=key,parent_entry=entry,add_mode=mode,
                parent_net_pct=round(100*net[1]/entry,5))
    return info
