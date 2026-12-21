"""Pure decisions over point-in-time data. Prices and quantity are in base units."""
import math
from .trend import context
from decimal import Decimal, ROUND_FLOOR, ROUND_CEILING


# New TP1-only plans accept at most five units at risk per unit of net reward.
MIN_NET_RR = 1 / 5


def meets_rr(reward, risk, minimum):
    if not (math.isfinite(reward) and math.isfinite(risk) and reward > 0 and risk > 0
            and math.isfinite(minimum) and minimum >= MIN_NET_RR):
        return False
    return reward >= minimum*risk or math.isclose(reward, minimum*risk, rel_tol=1e-12)


def vwap(levels, qty):
    left, total = qty, 0
    for price, size in levels:
        if not (math.isfinite(price) and price>0 and math.isfinite(size) and size>0):
            return None
        take = min(left,size)
        total += take*price
        left -= take
        if left <= qty*1e-10:
            return total/qty
    return None


def route(sig, ctx, news, reasons=None):
    def shadow(reason):
        if reasons is not None:
            reasons.append(reason)
        return "SHADOW"

    # News stays visible to the signal grader, but never vetoes a Sniper entry.
    if ctx.get("volatility") not in ("LOW","HIGH","NORMAL") or ctx.get("liquidity")!="GOOD":
        return "HARD_BLOCK"
    if any(ctx.get("alignment",{}).get(tf) not in ("UP","DOWN","RANGE") for tf in ("H1","M15","M5","M3","M1")):
        return "HARD_BLOCK"
    if not all(ctx.get(key) for key in ("compression","momentum","structure","atr")):
        return "HARD_BLOCK"
    if sig.get("side") not in ("LONG","SHORT"):
        return "HARD_BLOCK"
    if sig.get("setup_name","").startswith(("EMA9_RECLAIM_", "BREAK_RETEST_", "RANGE_SWEEP_")):
        return shadow("Bài này chỉ dùng để theo dõi")
    traps = set(ctx.get("traps", []))
    blocked = {"BULL_TRAP","FOMO_LONG","BID_SPOOF"} if sig["side"]=="LONG" else {"BEAR_TRAP","FOMO_SHORT","ASK_SPOOF"}
    blocked.update(("FAKE_VOLUME", "BTC_SHOCK", "EXHAUSTION_"+sig["side"]))
    if traps.intersection(blocked):
        return shadow("Phát hiện bẫy giá hoặc biến động BTC")
    desired = "UP" if sig["side"]=="LONG" else "DOWN"
    a = ctx["alignment"]
    if sig["timeframe"] not in ("1m","3m","5m"):
        return shadow("Khung thời gian chưa hỗ trợ")
    if a["H1"]!=a["M15"]:
        return shadow("H1 và M15 chưa đồng thuận")
    if a["H1"] not in ("RANGE",desired) or ctx["momentum"]=="EXHAUSTED":
        return shadow("Ngược hướng H1 hoặc động lượng đã kiệt sức")
    name = sig["setup_name"]
    fade = any(x in name for x in ("SFP","FAKEOUT","RECLAIM","VALUE_AREA","ABSORPTION","REVERSION"))
    if ctx["structure"]=="TRANSITION" and not ("SQUEEZE" in name and ctx["compression"]=="EXPANDING"):
        return shadow("Thị trường đang chuyển pha")
    if not fade and a["M5"]!=desired:
        return shadow("M5 chưa xác nhận hướng giao dịch")
    if a["M"+sig["timeframe"][:-1]] not in (desired,"RANGE") and not fade:
        return shadow("Khung vào lệnh chưa xác nhận")
    return "ACTIVE"


def quantize(value, tick, up):
    step = Decimal(str(tick))
    return float((Decimal(str(value))/step).to_integral_value(rounding=ROUND_CEILING if up else ROUND_FLOOR)*step)


def size(s, ctx, book, meta, fee, budget, *, tp1_only=True, diagnostic=None, min_net_rr=MIN_NET_RR):
    if fee is None or not math.isfinite(fee) or not 0<=fee<.01:
        raise ValueError("MISSING_WEB_FEE")
    if any(not math.isfinite(meta.get(k,0)) or meta.get(k,0)<=0 for k in
           ("tick_size","step_size","min_qty","max_leverage","maintenance_margin_rate")):
        raise ValueError("EXCHANGE_METADATA_UNAVAILABLE")
    if meta["max_leverage"]<1 or meta["maintenance_margin_rate"]>=1:
        raise ValueError("EXCHANGE_METADATA_UNAVAILABLE")
    if not 10<=budget<=20:
        raise ValueError("RISK_LIMIT")
    sign = 1 if s["side"]=="LONG" else -1
    tick,step = meta["tick_size"],meta["step_size"]
    asks,bids = book["asks"],book["bids"]
    buys,sells = (asks,bids) if sign==1 else (bids,asks)
    touch = buys[0][0]
    mid = (s["entry_low"]+s["entry_high"])/2
    if max(abs(book.get("bid_basis_bps",0)),abs(book.get("ask_basis_bps",0)),abs(book["basis_bps"]))>12 or book["spread_bps"]>6:
        raise ValueError("VENUE_SPREAD_WIDE")
    if not s["entry_low"]<=touch<=s["entry_high"] or sign*(touch-s["max_chase_price"])>0:
        raise ValueError("MISSED_ENTRY")
    name = s["setup_name"]
    pad = .25 if "SFP" in name or "FAKEOUT" in name else .15 if "BREAK" in name or "SQUEEZE" in name else .2
    stop = quantize(s["stop_loss"]-sign*pad*ctx["atr"],tick,sign<0)
    t1,t2 = [quantize(s[k],tick,sign<0) for k in ("tp1","tp2")]
    if tp1_only and (t2<=0 or sign*(t2-t1)<=0):
        t2 = t1
    fraction = sign*(mid-stop)/mid
    if fraction<.0012:
        raise ValueError("REJECTED_STOP_TOO_TIGHT")
    if fraction>.04:
        raise ValueError("REJECTED_STOP_TOO_WIDE")
    if stop<=0 or sign*(sells[0][0]-stop)<=0 or sign*(t1-touch)<=0 or sign*(t2-t1)<0:
        raise ValueError("INVALID_TARGET")
    leverage = min(50,meta["max_leverage"])
    lo,hi,best = 1,math.floor(min(budget/abs(mid-stop), 1000*leverage/touch)/step),None
    while lo<=hi:
        n = (lo+hi)//2
        qty = float(Decimal(str(step))*n)
        entry,exit_px = vwap(buys,qty),vwap(sells,qty)
        if entry is None or exit_px is None or not s["entry_low"]<=entry<=s["entry_high"] or sign*(entry-s["max_chase_price"])>0:
            hi = n-1
            continue
        impact = abs(exit_px-sells[0][0]) + touch*.0002
        risk = qty*(sign*(entry-stop)+fee*(entry+stop)+impact)
        if risk>budget or qty*entry/leverage+fee*qty*entry>=1000:
            hi = n-1
            continue
        best = (qty,entry,impact,risk,n)
        lo = n+1
    if not best:
        raise ValueError("INSUFFICIENT_DEPTH_OR_BUDGET")
    qty,entry,impact,risk,n = best
    minimum = max(meta["min_qty"],meta.get("min_notional",0)/(min(entry,t1) if tp1_only else min(entry,t1,t2)))
    if qty < minimum:
        raise ValueError("MIN_NOTIONAL")
    partial = float(Decimal(str(step))*(n//2))
    if tp1_only or min(partial,qty-partial)<minimum or t1==t2:
        partial = qty
    target = t1 if tp1_only else (partial*t1+(qty-partial)*t2)/qty
    reward = qty*(sign*(target-entry)-fee*(entry+target)-impact)
    rr = reward/risk
    from .cross_paper import CrossPaper
    maintenance,_ = CrossPaper._maintenance_requirement({"qty":qty,"risk_parameters":meta},stop)
    low_rr = not meets_rr(reward,risk,min_net_rr)
    if low_rr or maintenance+risk>=1000:
        if diagnostic is None:
            raise ValueError("NET_RR_OR_MARGIN")
        diagnostic.update(net_rr=rr, gross_rr=(target-entry)/(entry-stop),
                          risk=risk, reward=rr*risk, maintenance=maintenance, equity=1000,
                          entry=entry, stop=stop, tp1=target, fee=fee, impact=qty*impact,
                          fees_tp=fee*qty*(entry+target), fees_sl=fee*qty*(entry+stop))
        if min_net_rr != 1:
            diagnostic["min_net_rr"] = min_net_rr
        raise ValueError("NET_RR_LOW" if low_rr else "MAINTENANCE_LIMIT")
    plan = dict(risk_parameters=meta,side=s["side"],symbol=s["symbol"],setup=name,timeframe=s["timeframe"],low=s["entry_low"],
                high=s["entry_high"],chase=s["max_chase_price"],stop=stop,tp1=t1,tp2=t2,qty=qty,
                partial_qty=partial,entry_estimate=entry,fee=fee,impact=impact,budget=budget,expected_risk=risk,
                net_rr=rr,mmr=meta["maintenance_margin_rate"],leverage_setting=leverage,
                duration=s["time_exit_minutes"]*60,expires=s["created_epoch"]+s["ttl_seconds"])
    if min_net_rr != 1:
        plan["min_net_rr"] = min_net_rr
    return plan


def replay(snapshot):
    if not all(snapshot.get(k) for k in ("signal","context","book","meta","cvd","news")) or snapshot.get("obi") is None:
        return {"status":"INSUFFICIENT_DATA"}
    if snapshot["cvd"].get("trade_count_60s",0)<=0:
        return {"status":"INSUFFICIENT_DATA"}
    s = snapshot["signal"]
    reasons = []
    mode = route(s,snapshot["context"],snapshot["news"],reasons)
    diagnostic = {} if snapshot.get("risk_diagnostics") else None
    if mode=="HARD_BLOCK":
        return {"status":mode}
    try:
        plan = size(s,snapshot["context"],snapshot["book"],snapshot["meta"],snapshot.get("fee"),snapshot["budget"],
                    tp1_only=snapshot.get("exit_policy")=="TP1_FULL", diagnostic=diagnostic,
                    min_net_rr=snapshot.get("min_net_rr",1.0))
    except ValueError as exc:
        if diagnostic:
            return dict(status=str(exc),risk_check=diagnostic,route=mode,route_reasons=reasons)
        return {"status":str(exc)}
    return {"status":mode,"plan":plan}
