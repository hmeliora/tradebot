"""Chronological, read-only diagnostics. No imputation of missing markets or AI opinions."""
import json
import math
from statistics import mean
from collections import defaultdict
from datetime import datetime, timezone

from .research import phase_candidates
from .policy import replay
from .conditioning import conditioned_health, external_traps


def metrics(values):
    total = peak = drawdown = 0
    for r in values:
        total += r
        peak = max(total,peak)
        drawdown = max(drawdown,peak-total)
    loss = -sum(min(0,r) for r in values)
    return dict(n=len(values),ev_r=mean(values) if values else None,
                pf=sum(max(0,r) for r in values)/loss if loss else None,
                drawdown_r=drawdown,total_r=total)


def reproduce(snapshot):
    try:
        return _reproduce(snapshot)
    except (KeyError, TypeError, ValueError, AttributeError, IndexError, ArithmeticError):
        return {"status":"INSUFFICIENT_DATA"}


def _reproduce(snapshot):
    """Rebuild the detector and conflict gate from immutable inputs without new market or AI calls."""
    from binhphap.sniper.detector import detect_sniper_setups, blocked_directions
    from binhphap.config.models import StrategiesConfig
    from binhphap.core.domain import BTCMacroContext, Candle
    from binhphap.intel.models import NewsShieldDecision
    from .policy import context
    if not snapshot.get("detector_inputs"):
        return {"status":"INSUFFICIENT_DATA"}
    args = dict(snapshot["detector_inputs"])
    for key in ("candles_m1","candles_h1","btc_candles_m1"):
        args[key] = [Candle.model_validate(row) for row in args[key]]
    for key,cls in (("btc_context",BTCMacroContext),("strategies",StrategiesConfig),("news_decision",NewsShieldDecision)):
        if args.get(key):
            args[key] = cls.model_validate(args[key])
    for key in ("next_funding_time","decision_time"):
        if args.get(key):
            args[key] = datetime.fromisoformat(args[key].replace("Z","+00:00"))
    if (not args.get("decision_time") or args.get("obi") is None
            or not (snapshot.get("cvd") or {}).get("trade_count_60s")
            or not snapshot.get("cvd") or snapshot.get("obi") is None):
        return {"status":"INSUFFICIENT_DATA"}
    if snapshot.get("version") and (args["obi"] != snapshot["obi"] or args.get("cvd_snapshot") != snapshot["cvd"]):
        return {"status":"NO_MATCH"}
    if args.get("news_by_side"):
        args["news_by_side"] = {k:NewsShieldDecision.model_validate(v) for k,v in args["news_by_side"].items()}
    args["phase_context"] = {}
    ctx = context(args["candles_m1"], args["candles_h1"], snapshot["book"]["spread_bps"])
    ctx = external_traps(ctx, args.get("orderbook_walls") or {}, args.get("btc_context"))
    if snapshot.get("version") in ("9.0","10.0","10.1"):
        if ctx != snapshot["context"] or ctx != args.get("trend_context"):
            return {"status":"NO_MATCH"}
        args["trend_context"] = ctx
    raw = detect_sniper_setups(**args)
    if "eligible_frames" in snapshot:
        raw = [sig for sig in raw if sig.timeframe in snapshot["eligible_frames"]]
    blocked = set() if args.get("independent") else blocked_directions(raw)
    expected = snapshot["signal"]
    v10 = snapshot.get("version") in ("10.0","10.1")
    if v10:
        from . import fusion
        selection = snapshot["selection"]
        if "retry_keys" in selection:
            raw = [sig for sig in raw if fusion.key(sig) in selection["retry_keys"]]
        market = dict(snapshot, symbol=args["symbol"], context=ctx, detected=selection["detected"],
                      levels=selection["levels"])
        if (market["levels"][expected["side"]] != snapshot["news"] or
                market["walls"] != args["orderbook_walls"] or ctx["closed_at"] != expected["created_epoch"]):
            return {"status":"NO_MATCH"}
        plans, checks = fusion.candidates(raw,market,args["candles_m1"],ctx["closed_at"],snapshot["eligible_frames"])
        raw, evidence, blocked = fusion.select(raw,plans,selection["excluded"],selection["overlap"],selection.get("independent_frames",False))
    if snapshot.get("version") in ("9.0","10.0","10.1"):
        raw.extend(phase_candidates(args["symbol"], args["candles_m1"], ctx))
    for sig in raw:
        if sig.grade=="REJECTED" or (sig.grade!="SHADOW" and (sig.symbol,sig.side) in blocked):
            continue
        if (sig.setup_name,sig.timeframe,sig.side)==(expected["setup_name"],expected["timeframe"],expected["side"]):
            if expected.get("symbol",sig.symbol)!=sig.symbol or expected.get("created_epoch",sig.created_at.timestamp())!=sig.created_at.timestamp():
                continue
            data = sig.model_dump(mode="json")
            data["created_epoch"] = sig.created_at.timestamp()
            result = replay(dict(snapshot,signal=data,context=ctx))
            if v10:
                if data["confluence_score"] != expected["confluence_score"]:
                    return {"status":"NO_MATCH"}
                fusion.annotate(result, evidence.get(fusion.key(sig)), checks.get(fusion.key(sig)))
            return result
    return {"status":"NO_MATCH"}


def audit(db, cutoff):
    versions = defaultdict(list)
    ai, veto, missed = [],[],0
    clusters = set()
    late = unavailable = invalid = 0
    for body, verdict, requested, completed in db.execute("""SELECT json_set(p.body,'$.sent_at',json_extract(c.payload,'$.sent_at')),a.verdict,a.requested,a.completed FROM paper_trades p
        LEFT JOIN sniper_cards c ON c.id=p.id
        LEFT JOIN sniper_ai a ON p.id=a.id WHERE p.state='CLOSED' AND p.wallet='Algorithm'
        AND json_extract(p.body,'$.event_time')>=? ORDER BY json_extract(p.body,'$.resolved_at'),p.id""",(cutoff,)):
        p = json.loads(body)
        timeline = [p.get(k) for k in ("event_time","ready_at","first_executable_at","simulated_filled_at","resolved_at")]
        r = p.get("realized_r")
        if (p.get("post_fill_gap") or p.get("funding_gap") or not all(isinstance(x,(float,int)) and math.isfinite(x) for x in timeline+[r])
                or timeline!=sorted(timeline) or timeline[1]>=timeline[2] or not p.get("signal_cluster_id")):
            invalid += 1
            continue
        versions["v8"].append(r)
        clusters.add(p["signal_cluster_id"])
        if (verdict not in ("APPROVE","CAUTION","REJECT") or requested is None
                or completed is None or not p.get("sent_at") or not p["sent_at"]<=requested<=completed):
            unavailable += 1
        elif completed>p["first_executable_at"]:
            late += 1
        else:
            ai.append(r)
            veto.append(0 if verdict=="REJECT" else r)
            missed += int(verdict=="REJECT" and r>0)
    if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='sniper_outcomes_ledger'").fetchone():
        cols = {r[1] for r in db.execute("PRAGMA table_info(sniper_outcomes_ledger)")}
        if {"created_at","resolved_at","strategy_version","realized_r","status"}<=cols:
            # Normalize offsets before filtering and computing chronological drawdown.
            versions["v7"] = [r[0] for r in db.execute("""SELECT realized_r FROM sniper_outcomes_ledger
                WHERE strategy_version LIKE '%-v7' AND typeof(realized_r) IN ('integer','real')
                AND julianday(created_at)>=julianday(?,'unixepoch')
                AND julianday(resolved_at)>=julianday(created_at)
                AND status IN ('HIT_TP1','HIT_TP2','HIT_SL','TIME_EXIT')
                ORDER BY julianday(resolved_at),julianday(created_at)""",(cutoff,)) if math.isfinite(r[0])]
    full = 0
    count = mismatches = insufficient = 0
    for row in db.execute("SELECT id,payload FROM sniper_snapshots WHERE event_time>=?",(cutoff,)):
        try:
            from .portfolio import Portfolio
            snap = Portfolio.decode_snapshot(db,row[0],row[1])
            if not isinstance(snap,dict) or not snap.get("decision"):
                insufficient += 1
                continue
            result = reproduce(snap) if snap.get("detector_inputs") else replay(snap)
        except (KeyError, TypeError, ValueError, AttributeError, IndexError, ArithmeticError):
            insufficient += 1
            continue
        if result["status"]=="INSUFFICIENT_DATA":
            insufficient += 1
            continue
        count += 1
        full += int(bool(snap.get("detector_inputs")))
        mismatches += int(result!=snap["decision"])
    return dict(cutoff=cutoff,combinations=combination_report(db,cutoff),walk_forward=walk_forward(db,cutoff),clusters=len(clusters),replayed=count,mismatches=mismatches,missing=insufficient,
                full_replays=full,policy_only=count-full,invalid_trades=invalid,
                ai_late=late,ai_unavailable=unavailable,paired_code_only=metrics(ai),
                status="INSUFFICIENT_DATA" if (len(clusters)<30 or len(versions["v7"])<30
                    or not full or mismatches or insufficient or invalid) else "DESCRIPTIVE_ONLY",
                v7=metrics(versions["v7"]),code_only=metrics(versions["v8"]),advisory=metrics(ai),
                veto_shadow=metrics(veto),rejected_winners=missed)


def walk_forward(db, cutoff):
    """Expanding-window shadow diagnostic. Freeze learning before each UTC week.
    Simulate only the setup health filter, not a portfolio or live delivery.
    """
    week = 7*86400
    rows = []
    for row in db.execute("""SELECT body FROM paper_trades
           WHERE wallet='Algorithm' AND state='CLOSED'
           AND json_extract(body,'$.event_time')>=?
           ORDER BY json_extract(body,'$.resolved_at'),id""", (cutoff,)):
        trade = json.loads(row[0])
        if (trade.get("version") != "9.0" or trade.get("exit_policy")!="TP1_FULL" or trade.get("post_fill_gap") or trade.get("funding_gap")
                or not trade.get("conditions") or not trade.get("signal_cluster_id") or not trade.get("setup")):
            continue
        times = [trade.get(k) for k in ("event_time","approved_at","first_executable_at","simulated_filled_at","resolved_at")]
        if (all(isinstance(x,(int,float)) and math.isfinite(x) for x in times+[trade.get("realized_r")])
                and times == sorted(times)):
            rows.append(trade)
    folds, seen = [], set()
    by_week = defaultdict(list)
    for t in rows:
        # Monday 00:00 UTC. No future observations used for cohort selection.
        start = int((t["event_time"]+3*86400)//week)*week-3*86400
        by_week[start].append(t)
    train = defaultdict(list)
    train_keys = set()
    cursor = 0
    for start, tests in sorted(by_week.items()):
        while cursor < len(rows) and rows[cursor]["resolved_at"] < start:
            trade = rows[cursor]
            key = trade["signal_cluster_id"]
            train[trade["setup"]].append((key,trade["realized_r"],trade["conditions"]))
            train_keys.add(key)
            cursor += 1
        candidates = []
        cache = {}
        for trade in tests:
            setup = trade["setup"]
            cache_key = setup, json.dumps(trade["conditions"],sort_keys=True)
            if cache_key not in cache:
                cache[cache_key] = conditioned_health(train[setup], trade["conditions"])
            result = cache[cache_key]
            if result["clusters"] < 30 or trade["signal_cluster_id"] in train_keys:
                continue
            candidates.append((trade["realized_r"], result["state"] in ("CAUTION","ACTIVE")))
            seen.add(trade["signal_cluster_id"])
        if candidates:
            folds.append(dict(start=start,end=start+week,train_clusters=len(train_keys),n=len(candidates),
                              eligible=sum(ok for _,ok in candidates),
                              total_r=sum(r for r,ok in candidates if ok),baseline_r=sum(r for r,_ in candidates)))
    status = "DESCRIPTIVE_ONLY" if len(folds)>=3 and len(seen)>=30 else "INSUFFICIENT_DATA"
    return dict(status=status,folds=folds,test_clusters=len(seen),wallet="Algorithm",version="9.0")


def latency(db):
    buckets = defaultdict(list)
    for tf,sent,created in db.execute("""SELECT json_extract(payload,'$.timeframe'),
            json_extract(payload,'$.sent_at'),json_extract(payload,'$.created_at')
            FROM sniper_cards WHERE json_extract(payload,'$.telegram_sent')=1 ORDER BY rowid DESC LIMIT 1000"""):
        if sent and created:
            try:
                start = datetime.fromisoformat(created.replace("Z","+00:00")).timestamp()
                buckets[tf].append(round(1000*(sent-start)))
            except (ValueError,TypeError,AttributeError,OverflowError):
                continue
    return {tf:dict(n=len(seq),p95_ms=sorted(seq)[math.ceil(len(seq)*.95)-1]) for tf,seq in buckets.items()}


def combination_report(db, cutoff):
    """Weekly out-of-sample cohorts. Never rank combinations from the evaluation week."""
    week = 7*86400
    groups = defaultdict(list)
    seen = set()
    for (body,) in db.execute("""SELECT body FROM paper_trades WHERE wallet='Algorithm'
            AND state='CLOSED' AND json_extract(body,'$.version') IN ('10.0','10.1')
            AND json_extract(body,'$.event_time')>=?
            ORDER BY json_extract(body,'$.event_time'),id""", (cutoff,)):
        p = json.loads(body)
        match = p.get("fusion")
        times = [p.get(t) for t in ("event_time","approved_at","first_executable_at","simulated_filled_at","resolved_at")]
        r = p.get("realized_r")
        if (not match or match.get("role") not in ("LEADER","SOLO") or not match.get("members")
                or p.get("exit_policy") != "TP1_FULL"
                or p.get("post_fill_gap") or p.get("funding_gap") or not p.get("signal_cluster_id")
                or not all(isinstance(t,(int,float)) and math.isfinite(t) for t in times+[r])
                or times != sorted(times)):
            continue
        members = [m["timeframe"]+"/"+m["setup"] for m in match["members"]]
        name = " + ".join([members[0]] + sorted(members[1:]))
        cohort = (p["side"], (p.get("conditions") or {}).get("phase","UNKNOWN"), members[0])
        cluster = (p["symbol"], p["signal_cluster_id"])
        if (cohort,cluster) in seen:
            continue
        seen.add((cohort,cluster))
        start = int((times[0]+3*86400)//week)*week-3*86400
        groups[cohort,name].append((start,times[-1],r))

    def stats(rows):
        values = [r for _,_,r in sorted(rows,key=lambda row:row[1])]
        return dict(metrics(values),win_pct=100*sum(r>0 for r in values)/len(values) if values else None)

    output = []
    for (cohort,name), rows in sorted(groups.items()):
        side, phase, primary = cohort
        baseline = groups.get((cohort,primary),[]) if name != primary else []
        weeks = sorted({start for start,_,_ in rows})
        folds, out, solo = [], [], []
        for start in weeks:
            train = [row for row in rows if row[1] < start]
            if len(train) < 30:
                continue
            test = [row for row in rows if row[0] == start]
            control = [row for row in baseline if row[0] == start]
            out.extend(test)
            solo.extend(control)
            folds.append(dict(start=start,train_n=len(train),test=stats(test),solo=stats(control)))
        enough = len(folds)>=3 and len(out)>=30
        output.append(dict(name=name,side=side,phase=phase,observed=len(rows),folds=folds,
                           status="DESCRIPTIVE_ONLY" if enough else "INSUFFICIENT_DATA",
                           test=stats(out),solo=stats(solo)))
    return dict(version="10.1",wallet="Algorithm",rows=output)
