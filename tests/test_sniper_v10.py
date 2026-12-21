import json
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

from binhphap.sniper import fusion
from binhphap.sniper.evaluation import combination_report
from binhphap.sniper.models import SniperSignal
from binhphap.sniper.portfolio import Portfolio


def signal(name, tf, score, side="LONG"):
    return SniperSignal(symbol="SOL/USDT", setup_name=name, timeframe=tf, confluence_score=score,
                        created_at=datetime.fromtimestamp(900,timezone.utc), side=side, entry_low=99.9,
                        entry_high=100.1, stop_loss=99, tp1=102, tp2=103, max_chase_price=100.1)


def pool():
    rows = [signal("MICRO_FLAG","5m",77), signal("SFP_LIQUIDITY_SWEEP","3m",72),
            signal("CVD_ABSORPTION_REVERSAL","1m",71)]
    return rows, {fusion.key(s):dict(low=99.9, high=100.1, entry_estimate=100, stop=99,
                    tp1=102, duration=600, side=s.side, symbol=s.symbol, net_rr=1.7) for s in rows}


def test_cross_frame_only_leader_and_no_duplicate_votes():
    rows, plans = pool()
    result, evidence, blocked = fusion.select(rows,plans,[],{})
    assert not blocked and [s.confluence_score for s in result] == [91,72,71]
    assert [evidence[fusion.key(s)]["role"] for s in rows] == ["LEADER","SUPPORT","SUPPORT"]
    assert [m["timeframe"] for m in evidence[fusion.key(rows[0])]["members"]] == ["5m","3m","1m"]
    result, _, _ = fusion.select(rows,plans,[fusion.key(rows[1])],{})
    assert result[0].confluence_score == 86
    same = signal("VWAP_EMA9_PULLBACK","1m",75)
    plans[fusion.key(same)] = plans[fusion.key(rows[0])]
    assert fusion.select([rows[0],same],plans,[],{})[0][0].confluence_score == 77


@pytest.mark.parametrize("change", [dict(stop=97), dict(tp1=105), dict(duration=180),
                                   dict(entry_estimate=100.2, high=100.3), dict(low=100.01)])
def test_incompatible_independent_plans(change):
    rows, plans = pool()
    plans[fusion.key(rows[1])].update(change)
    assert fusion.select(rows[:2],plans,[],{})[0][0].confluence_score == 77


def test_final_overlap_changes_direction_before_conflict():
    rows, plans = pool()
    short = signal("MICRO_FLAG","1m",82,"SHORT")
    plans[fusion.key(short)] = dict(plans[fusion.key(rows[0])], side="SHORT",stop=101,tp1=98)
    raw = rows[:2]+[short]
    history = [(s.setup_name,i*300,s.side) for s in rows[:2] for i in range(30)]
    assert fusion.select(raw,plans,[],{})[2] == {("SOL/USDT","SHORT")}
    assert fusion.select(raw,plans,[],fusion.discounts(history))[2] == {("SOL/USDT","LONG")}
    assert not fusion.discounts(history[:-1])
    short.confluence_score = 80
    assert len(fusion.select(raw,plans,[],fusion.discounts(history))[2]) == 2


@pytest.mark.parametrize("side,wall,px", [("LONG","ask",101), ("SHORT","bid",99)])
def test_directional_range_and_persistent_wall(side,wall,px):
    p = dict(side=side, tp1=102 if side=="LONG" else 98, entry_estimate=100,duration=300)
    bars = [SimpleNamespace(high=103,low=97,close=100)]*26
    walls = {wall+"_wall_price":px,wall+"_wall_usd":200,wall+"_avg_usd":100,wall+"_wall_age_sec":15}
    assert fusion.target_check(p,bars,walls,None,{})["status"] == "TP1_WALL"
    walls[wall+"_wall_age_sec"] = 14
    assert fusion.target_check(p,bars,walls,None,{})["status"] == "PASS"
    assert fusion.target_check(p,bars[1:],walls,None,{})["status"] == "TP1_DATA"
    bars = [SimpleNamespace(high=101,low=99,close=100)]*26
    assert fusion.target_check(p,bars,walls,None,{})["status"] == "TP1_RANGE"


def test_compressed_snapshot_inputs_are_deduplicated_and_recoverable(tmp_path):
    ledger = Portfolio(tmp_path/"snapshots.db")
    inputs = {"candles":[{"timestamp":i,"close":1.2} for i in range(600)]}
    for key in ("a","b"):
        assert ledger.snapshot(key,10,11,{"version":"10.1","detector_inputs":inputs,"signal":{"setup_name":"X"}})
    assert ledger.load_snapshot("a")["detector_inputs"] == inputs
    assert ledger.db.execute("SELECT count(*) FROM sniper_snapshot_inputs").fetchone()[0] == 1
    size = ledger.db.execute("SELECT sum(length(compressed)) FROM sniper_snapshot_inputs").fetchone()[0]
    assert size < len(json.dumps(inputs).encode())
    ledger.db.close()


def test_weekly_combinations_purge_gaps_duplicates_and_future(tmp_path):
    ledger = Portfolio(tmp_path/"report.db")
    db = ledger.db
    def add(i, start, r=1, solo=False, **extra):
        members = [dict(timeframe="5m",setup="MICRO_FLAG"),dict(timeframe="1m",setup="SFP_LIQUIDITY_SWEEP")]
        p = dict(version="10.0", exit_policy="TP1_FULL",symbol="SOL",signal_cluster_id=str(i),
                 side="LONG",conditions={"phase":"PULLBACK"},fusion=dict(members=members[:1] if solo else members,role="SOLO" if solo else "LEADER"),
                 event_time=start,approved_at=start+1,first_executable_at=start+2,simulated_filled_at=start+3,
                 resolved_at=start+10,realized_r=r)
        p.update(extra)
        db.execute("INSERT INTO paper_trades VALUES('Algorithm',?,'SOL','CLOSED',?)",(str(i),json.dumps(p)))
    monday = 4*86400
    for i in range(29):
        add(i, i*300)
    add("dup",10000,signal_cluster_id="0")
    add("gap",11000,funding_gap=True)
    add("support",11200,fusion={"role":"SUPPORT","members":[{"timeframe":"5m","setup":"MICRO_FLAG"}]})
    add("late",monday-5)
    add("test",monday+1,-1)
    add("baseline",monday+350,solo=True)
    report = lambda: next(r for r in combination_report(db,0)["rows"] if "+" in r["name"])
    assert not report()["folds"]
    add("last",12000)
    result = report()
    assert result["solo"]["n"] == 1
    assert result["test"]["ev_r"] == -1 and result["solo"]["win_pct"] == 100
    assert result["folds"][0]["train_n"] == 30 and result["status"] == "INSUFFICIENT_DATA"
    ledger.db.close()
