"""Prospective signal observations only. No orders, balances or simulated fills."""
from collections import defaultdict
import json
import math


def observe(card, bars, now):
    # Skip the partial minute that started before delivery.
    start = math.ceil(card["sent_at"]/60)*60
    expiry = card["created_epoch"] + card["ttl_seconds"] if "created_epoch" in card else card["candle_check"]["end"] + card["ttl_seconds"]
    data = {int(b.timestamp.timestamp()): b for b in bars if b.timestamp.timestamp()+60 <= now}
    entry = card["entry_price"]
    sign = 1 if card["side"] == "LONG" else -1
    fee = card["fee_rate"]
    touch = None
    best = worst = 0.
    t = start
    while True:
        if touch is None and t >= expiry:
            return dict(status="NO_TOUCH")
        if t+60 > now:
            if touch is not None:
                return dict(status="TRACKING",touch=touch,deadline=touch+card["time_exit_minutes"]*60)
            return None
        b = data.get(t)
        if b is None:
            if now-t > 240:
                return dict(status="GAP", **({"touch":touch} if touch is not None else {}))
            return None
        if touch is None:
            if b.low <= entry <= b.high:
                if t+60 > expiry:
                    return dict(status="AMBIGUOUS")
                touch = t
            else:
                t += 60
                continue
        favorable, adverse = (b.high,b.low) if sign == 1 else (b.low,b.high)
        tp = sign*(favorable-card["tp1"]) >= 0
        sl = sign*(adverse-card["stop_loss"]) <= 0
        if (tp and sl) or (t == touch and (tp or sl)):
            return dict(status="AMBIGUOUS",touch=touch)
        if tp or sl or t+60 >= touch+card["time_exit_minutes"]*60:
            status = "TP" if tp else "SL" if sl else "TIME"
            price = card["tp1"] if tp else card["stop_loss"] if sl else b.close
            move = 100*sign*(price/entry-1)
            best, worst = max(best,move), min(worst,move)
            net = 100*(sign*(price-entry)-fee*(price+entry))/entry
            return dict(status=status, touch=touch, end=t+60, net=round(net,5),
                        mfe=round(best,5), mae=round(worst,5))
        if t > touch:
            best = max(best,100*sign*(favorable/entry-1))
            worst = min(worst,100*sign*(adverse/entry-1))
        t += 60


def report(db):
    groups = defaultdict(list)
    for payload, result in db.execute("""SELECT c.payload,f.result FROM sniper_forward f
            JOIN sniper_cards c ON c.id=f.id ORDER BY c.at DESC LIMIT 1000"""):
        card = json.loads(payload)
        outcome = json.loads(result) if result else dict(status="PENDING")
        score = card["confluence_score"]
        bucket = next(label for floor,label in [(90,"90–100"),(85,"85–89"),(80,"80–84"),
                      (75,"75–79"),(70,"70–74"),(0,"<70")] if score >= floor)
        check = card.get("candle_check") or {}
        names = ["Điểm "+bucket, card["setup_name"], check.get("agreement","Chưa đối chiếu")]
        names.extend((check.get("primary") or {}).get("patterns",{}))
        names.append("Nguồn · "+("MEXC tick" if outcome.get("source") else "M1 cũ"))
        if card.get("parent_id"):
            names.append("Phiếu bồi")
            if card.get("add_mode") in ("LOSS","PROFIT"):
                names.append("Bồi khi lỗ" if card["add_mode"]=="LOSS" else "Bồi khi lãi")
        if card.get("opposite"):
            names.append("Có phiếu đối hướng")
        context = card.get("stop_context") or {}
        if "tight" in context:
            names.append("SL gần cấu trúc" if context["tight"] else "SL ngoài cấu trúc")
        if outcome.get("beyond"):
            names.append("Vượt vùng đã kiểm tra")
        if outcome.get("status")=="CANCELLED":
            names.append("Hủy trước Entry")
        if card.get("net_rr") is not None:
            rr = card["net_rr"]
            names.append("R:R ròng "+("≥1" if rr>=1 else "0,75–<1" if rr>=.75 else "0,5–<0,75" if rr>=.5 else "<0,5"))
        if card.get("grade"):
            names.append("Hạng "+card["grade"])
        regime = (card.get("context") or {}).get("structure")
        if regime:
            names.append("Thị trường "+str(regime))
        if card.get("shadow"):
            test = card["shadow"]["score"]
            names.append("Điểm thử "+("≥80" if test>=80 else "70–79" if test>=70 else "<70"))
            names.append("Đối chứng "+("≥80" if score>=80 else "70–79" if score>=70 else "<70"))
        review = card.get("entry_review") or {}
        if review.get("invalid") and review["end"] <= outcome.get("touch",float("inf")):
            names = ["Hủy trước chạm" if outcome["status"]=="CANCELLED" else "Hủy trước chạm · giả định"]
        for name in names:
            groups[name].append(outcome)
    rows = []
    for name, items in sorted(groups.items()):
        valid = [r for r in items if "net" in r]
        # Newest results are first. Show a separate recent segment only
        # after both chronological samples exist. No score tuning here.
        recent = valid[:len(valid)//5] if len(valid)>=50 else []
        rows.append(dict(name=name, total=len(items), n=len(valid),
            recent_n=len(recent),recent_ev=round(sum(r["net"] for r in recent)/len(recent),4) if recent else None,
            zone=sum("zone" in r for r in items),touch=sum("touch" in r for r in items),
            missing=sum(r["status"] in ("GAP","AMBIGUOUS") for r in items),
            missed=sum(r["status"]=="NO_TOUCH" for r in items),
            tp=sum(r["status"]=="TP" for r in valid), sl=sum(r["status"]=="SL" for r in valid),
            time=sum(r["status"]=="TIME" for r in valid),
            ev=round(sum(r["net"] for r in valid)/len(valid),4) if valid else None))
    return rows


def reached_entry(price, entry, side):
    # Cover only floating-point rounding of VWAP, never a fraction of a price tick.
    return side*(price-entry) <= 8*math.ulp(entry)


def quote_for(card, book, now):
    """Executable side of a fresh public quote, never proof of a fill."""
    if not book or not book.timestamp_verified or book.exchange != "mexc" or book.symbol != card["symbol"]:
        return None
    stamp = book.timestamp.timestamp()
    if not (card["sent_at"] <= stamp < card["created_epoch"]+card["ttl_seconds"]
            and 0 <= now-stamp <= 1 and 0 < book.best_bid < book.best_ask < math.inf):
        return None
    return dict(at=stamp,price=book.best_bid if card["side"]=="SHORT" else book.best_ask,
                spread=10000*(book.best_ask-book.best_bid)/book.mid_price)


def beyond_check(card, prices, quote, at, side):
    entry = card["entry_price"]
    stop = card["stop_loss"]
    if not quote or not 0 <= at-quote["at"] <= 2 or not reached_entry(quote["price"],entry,side):
        return "QUOTE"
    if quote["spread"] > 6:
        return "SPREAD"
    if min(side*(p-stop) for p in prices+[quote["price"]]) < .75*abs(entry-stop):
        return "STOP_DISTANCE"
    review = card.get("entry_review") or {}
    check = review.get("latest") or card.get("candle_check") or {}
    if not check or not 0 <= at-check.get("end",0) < 60:
        return "CANDLE"
    if check.get("penalty",0) >= 6 or check.get("confirmed"):
        return "ADVERSE"
    return None


def ticks(card, previous, trades, now, quote=None, *, continuous=False):
    """Advance only complete millisecond groups, requiring overlapping pages."""
    if previous["status"] not in ("PENDING", "TRACKING"):
        return previous
    state = dict(previous)
    start = math.ceil(card["sent_at"] * 1000)
    cursor = state.get("cursor", start)
    expiry = card["created_epoch"] + card["ttl_seconds"]
    entry = card["entry_price"]
    side = 1 if card["side"] == "LONG" else -1
    review = card.get("entry_review") or {}
    if "touch" not in state:
        if review.get("invalid"):
            return dict(state,status="CANCELLED",reason="REVIEW",end=review["end"])
        state.pop("quote",None)
        if quote and reached_entry(quote["price"],entry,side):
            state["quote"] = quote
    groups = defaultdict(list)
    for trade in trades:
        stamp, price = int(trade["t"]), float(trade["p"])
        if not math.isfinite(price) or price <= 0 or stamp > (now+2)*1000:
            raise ValueError("Invalid MEXC trade")
        groups[stamp].append(price)
    if groups and min(groups) >= cursor and not continuous:
        return dict(state, status="GAP", source="MEXC_TICKS", end=now)
    if groups and max(groups) >= cursor:
        state["cursor"] = max(groups)
    for stamp in sorted(groups)[:-1]:
        if stamp < cursor:
            continue
        at = stamp/1000

        prices = groups[stamp]
        if "touch" not in state:
            if at >= expiry:
                return dict(state, status="NO_TOUCH", end=expiry)
            inside = [p for p in prices if reached_entry(p,card["entry_low"],-1)
                      and reached_entry(p,card["entry_high"],1)]
            if inside:
                state.setdefault("zone", at)
            reached = [p for p in prices if reached_entry(p,entry,side)]
            direct = [p for p in inside if reached_entry(p,entry,side)]
            if any(side*(p-card["stop_loss"]) <= 0 for p in prices):
                if direct:
                    return dict(state,status="AMBIGUOUS",end=at)
                return dict(state,status="CANCELLED",reason="STOP_BEFORE_ENTRY",end=at)
            state.pop("wait_reason",None)
            if not reached:
                continue
            if not direct:
                state.setdefault("crossed",at)
                # Never validate an earlier print with a later quote.
                aligned = quote if quote and quote["at"]<=at else previous.get("quote")
                reason = beyond_check(card,reached,aligned,at,side)
                if reason:
                    state["wait_reason"] = reason
                    continue
                state["beyond"] = True
            state["observed_price"] = min(direct or reached,key=lambda p:abs(p-entry))
            state.pop("quote",None)
            state.update(status="TRACKING", touch=at, deadline=at+60*card["time_exit_minutes"])
        deadline = state["deadline"]
        if at > deadline:
            if deadline-state["last_at"] > 10 or state["last"] is None:
                return dict(state,status="GAP",end=deadline)
            status, price, at = "TIME", state["last"], deadline
        else:
            tp = any(side*(p-card["tp1"]) >= 0 for p in prices)
            sl = any(side*(p-card["stop_loss"]) <= 0 for p in prices)
            if (tp and sl) or (state["touch"] == at and (tp or sl)):
                return dict(state,status="AMBIGUOUS",end=at)
            if not (tp or sl):
                state.update(last=prices[0] if min(prices)==max(prices) else None,last_at=at)
                if at > state["touch"]:
                    moves = [100*side*(p/entry-1) for p in prices]
                    state.update(mfe=max(state.get("mfe",0),max(moves)),
                                 mae=min(state.get("mae",0),min(moves)))
                continue
            status, price = ("TP",card["tp1"]) if tp else ("SL",card["stop_loss"])
        move = 100*side*(price/entry-1)
        net = move-100*card["fee_rate"]*(1+price/entry)
        return dict(state,status=status,end=at,net=round(net,5),
                    mfe=max(state.get("mfe",0),move),mae=min(state.get("mae",0),move))
    if now > state.get("deadline",expiry)+30:
        state.update(status="GAP",end=now)
    return state



def reconcile_gap(card, outcome, bars, now):
    """Resolve a trade-stream gap from complete MEXC M1 OHLC when unambiguous."""
    if outcome.get("status")!="GAP" or "touch" not in outcome:
        return None
    deadline=outcome.get("deadline")
    if not deadline:
        return None
    by_time={int(b.timestamp.timestamp()):b for b in bars if b.timestamp.timestamp()+60<=now}
    start=math.floor(outcome.get("last_at",outcome["touch"])/60)*60
    side=1 if card["side"]=="LONG" else -1
    entry=card["entry_price"]
    fee=card["fee_rate"]
    checked=start
    while checked+60<=now and checked<deadline:
        b=by_time.get(checked)
        if not b or not all(math.isfinite(x) and x>0 for x in (b.open,b.high,b.low,b.close)):
            return None
        tp=side*(b.high if side==1 else b.low)-side*card["tp1"]>=0
        sl=side*(b.low if side==1 else b.high)-side*card["stop_loss"]<=0
        if tp and sl:
            return dict(outcome,status="AMBIGUOUS",source="MEXC_M1_RECOVERED",
                        recovered_at=now,recovered_minute=checked,end=checked+60)
        if checked<deadline<=checked+60 and (tp or sl):
            return dict(outcome,status="AMBIGUOUS",source="MEXC_M1_RECOVERED",
                        recovered_at=now,recovered_minute=checked,end=checked+60,
                        reason="TIME_EXIT_ORDER_UNKNOWN")
        if tp or sl:
            price=card["tp1"] if tp else card["stop_loss"]
            move=100*side*(price/entry-1)
            net=move-100*fee*(1+price/entry)
            return dict(outcome,status="TP" if tp else "SL",source="MEXC_M1_RECOVERED",
                        recovered_at=now,recovered_minute=checked,end=checked+60,
                        net=round(net,5),estimated=False,
                        mfe=max(outcome.get("mfe",0),move),mae=min(outcome.get("mae",0),move))
        if checked+60>=deadline:
            price=b.close
            move=100*side*(price/entry-1)
            net=move-100*fee*(1+price/entry)
            return dict(outcome,status="TIME",source="MEXC_M1_RECOVERED",
                        recovered_at=now,recovered_minute=checked,end=deadline,
                        net=round(net,5),estimated=True,
                        mfe=outcome.get("mfe",0),mae=outcome.get("mae",0))
        checked+=60
    if now>=deadline:
        return None
    return None

def shadow_score(plan):
    """Versioned comparison only. Never used to authorize delivery."""
    display = plan.get("display") or {}
    long = plan["side"] == "LONG"
    sign = 1 if long else -1
    desired = "UP" if long else "DOWN"
    alignment = display.get("alignment",{})
    check = plan.get("candle_check") or {}
    btc = display.get("btc")
    width = max(plan["high"]-plan["low"],1e-12)
    deviation = abs(plan["current_price"]-plan["entry_estimate"])/width
    parts = dict(
        structure=sum(4 if alignment.get(k)==desired else 2 if alignment.get(k)=="RANGE" else 0
                      for k in ("H1","M15","M5","M3","M1")),
        entry=round(20*max(0,1-deviation)),
        candle=max(0,15-check["penalty"]) if "penalty" in check else 0,
        flow=(8 if sign*display.get("cvd",0)>0 else 0)+(7 if sign*plan.get("scan_obi",0)>0 else 0),
        btc=0 if not btc or btc==("dump_shock" if long else "pump_shock") else 10,
        liquidity=round(max(0,min(10,10-display.get("spread",10)))),
        reward=round(max(0,min(10,10*plan["net_rr"]))))
    return dict(version=1,parts=parts,score=sum(parts.values()))
