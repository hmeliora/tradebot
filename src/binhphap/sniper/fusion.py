"""Point-in-time V10 selection. Only combine plans from one symbol and closing event."""
from collections import defaultdict
from itertools import combinations

from .detector import blocked_directions, get_setup_school
from .policy import replay
from .fast_feed import closing_frames


def key(sig):
    return f"{sig.timeframe}/{sig.setup_name}/{sig.side}"


def excursions(bars, minutes, sign, required):
    """Directional excursions from prior closes, never overlapping, never a win rate."""
    if minutes < 1:
        return 0, 0
    n = min(20, max(0, (len(bars)-1)//minutes))
    hits = 0
    for i in range(n):
        end = len(bars)-i*minutes
        start = end-minutes
        base = bars[start-1].close
        if base <= 0:
            return 0, 0
        best = max(sign*((b.high if sign == 1 else b.low)/base-1) for b in bars[start:end])
        hits += best + 1e-12 >= required
    return hits, n


def target_check(plan, bars, walls, source, book):
    sign = 1 if plan["side"] == "LONG" else -1
    entry = plan["entry_estimate"]
    required = sign*(plan["tp1"]/entry-1)
    hits, n = excursions(bars, plan["duration"]//60, sign, required)
    side = "ask" if sign == 1 else "bid"
    price = walls.get(side+"_wall_price", 0)
    avg = walls.get(side+"_avg_usd", 0)
    # Convert the Binance wall into MEXC prices using the contemporaneous mid basis.
    if price and source:
        price *= ((book["asks"][0][0]+book["bids"][0][0]) /
                  (source["asks"][0][0]+source["bids"][0][0]))
    wall = (avg > 0 and walls.get(side+"_wall_usd", 0) >= 1.8*avg
            and walls.get(side+"_wall_age_sec", 0) >= 15 and not walls.get(side+"_spoof_pulled")
            and 0 < sign*(price-entry) < sign*(plan["tp1"]-entry))
    reason = ("TP1_WALL" if wall else "TP1_DATA" if n < 5 else
              "TP1_RANGE" if hits == 0 else "PASS")
    return dict(status=reason, hits=hits, windows=n, wall=price if wall else None)


def compatible(a, b):
    if (a["symbol"], a["side"]) != (b["symbol"], b["side"]):
        return False
    low, high = max(a["low"], b["low"]), min(a["high"], b["high"])
    if not all(low <= p["entry_estimate"] <= high for p in (a, b)):
        return False
    if max(a["duration"], b["duration"]) > 2*min(a["duration"], b["duration"]):
        return False
    for field in ("stop", "tp1"):
        distances = [abs(p[field]-p["entry_estimate"]) for p in (a, b)]
        if max(distances) > 1.5*min(distances):
            return False
    return True


def discounts(rows):
    """Jaccard overlap of raw eligible events, never of already-merged labels."""
    events = defaultdict(set)
    for name, event, side in rows:
        events[(name, side)].add(int(event//300))
    result = {}
    for (a, side), (b, other) in combinations(sorted(events), 2):
        x, y = events[a, side], events[b, other]
        if side == other and min(len(x), len(y)) >= 30:
            result[f"{side}/{a}/{b}"] = len(x & y)/len(x | y)
    return result


def candidates(raw, market, bars, end, frames):
    plans, checks = {}, {}
    for sig in raw:
        if (sig.grade in ("SHADOW", "REJECTED") or sig.created_at.timestamp() != end
                or sig.timeframe not in frames or sig.timeframe not in closing_frames(end)
                or sig.symbol != market["symbol"]):
            continue
        data = dict(sig.model_dump(mode="json"), created_epoch=end)
        result = replay(dict(market, signal=data, news=market["levels"][sig.side]))
        if result["status"] != "ACTIVE" or "plan" not in result:
            continue
        plan = result["plan"]
        if plan["expires"] <= market["detected"]+5:
            continue
        check = target_check(plan, bars, market["walls"], market["source"], market["book"])
        checks[key(sig)] = check
        if check["status"] == "PASS":
            plans[key(sig)] = plan
    return plans, checks


def select(raw, plans, excluded, overlap, independent_frames=False):
    pool = {key(s): s for s in raw if key(s) in plans and key(s) not in excluded}
    order = sorted(pool, key=lambda k: (-pool[k].confluence_score, -pool[k].confidence_score,
                                        -plans[k]["net_rr"], k))
    evidence, scored, assigned = {}, {}, set()
    for k in order:
        sig = pool[k]
        conflict = any(s.side != sig.side and s.timeframe == sig.timeframe for s in pool.values())
        group = [k]
        if k not in assigned and not conflict:
            for j in order:
                peer = pool[j]
                if j == k or j in assigned or peer.side != sig.side:
                    continue
                if any(s.side != peer.side and s.timeframe == peer.timeframe for s in pool.values()):
                    continue
                if all(compatible(plans[j], plans[m]) for m in group):
                    group.append(j)
        names = sorted({pool[m].setup_name for m in group})
        schools = {get_setup_school(name) for name in names}
        if len(schools) < 2:
            group, names = [k], [sig.setup_name]
        else:
            assigned.update(group)
        bonus = 14 if len(schools) >= 3 else 9 if len(schools) == 2 else 0
        discount = max((overlap.get(f"{sig.side}/{a}/{b}", 0) for a,b in combinations(names,2)
                        if get_setup_school(a) != get_setup_school(b)), default=0)
        score = round(min(100, max(0, sig.confluence_score + bonus*(1-discount) - 10*conflict)), 1)
        members = [dict(timeframe=pool[m].timeframe, setup=pool[m].setup_name,
                        school=get_setup_school(pool[m].setup_name)) for m in group]
        role = ("LEADER" if bonus else "SUPPORT" if k in assigned else
                "SOLO" if len(pool) == 1 else "OTHER")
        evidence[k] = dict(members=members, role=role, base=sig.confluence_score, bonus=bonus,
                           overlap=discount, conflict=conflict, score=score)
        scored[k] = sig.model_copy(update=dict(confluence_score=score, confluent_setups=names,
                                                confluent_schools_count=len(schools)))
    if independent_frames:
        # Resolve conflict per closing frame. A losing frame cannot vote on
        # behalf of the same direction on another timeframe.
        for tf in {s.timeframe for s in scored.values()}:
            conflict = blocked_directions([s for s in scored.values() if s.timeframe==tf])
            for k,s in scored.items():
                if s.timeframe==tf and (s.symbol,s.side) in conflict:
                    evidence.pop(k,None)
        blocked = set()
    else:
        blocked = blocked_directions(list(scored.values()))
    return [scored.get(key(s), s) for s in raw], evidence, blocked


def annotate(decision, match, check):
    decision.update(fusion=match, target_check=check)
    if decision["status"] == "ACTIVE" and match is None:
        decision["status"] = "SHADOW"
    return decision
