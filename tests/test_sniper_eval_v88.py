import json

import pytest

from binhphap.sniper.evaluation import audit, reproduce
from binhphap.sniper.portfolio import Portfolio


@pytest.fixture
def db(tmp_path):
    store = Portfolio(tmp_path/"evaluation.db")
    yield store.db
    store.db.close()


def trade(db,key,r,req=11,end=12,verdict="APPROVE",event=10):
    body = dict(realized_r=r,event_time=event,sent_at=11,first_executable_at=12,
                simulated_filled_at=13,resolved_at=14,signal_cluster_id="same")
    db.execute("INSERT INTO paper_trades VALUES('Telegram',?,'SOL','CLOSED',?)",(key,json.dumps(body)))
    db.execute("INSERT INTO sniper_ai VALUES(?,?,?,?,?)",(key,req,end,verdict,"model"))


def test_exact_deadline_and_equal_sample_veto(db):
    trade(db,"a",2,verdict="REJECT")
    trade(db,"b",-1,verdict="CAUTION")
    trade(db,"c",3,end=12.1,verdict="REJECT")
    trade(db,"d",4,req=10)
    trade(db,"e",10,event=9)
    trade(db,"f",10,event=14)
    result = audit(db,10)
    assert result["code_only"]["n"]==4
    assert result["paired_code_only"]["total_r"]==1
    assert result["advisory"]["n"]==result["veto_shadow"]["n"]==2
    assert result["veto_shadow"]["total_r"]==-1
    assert result["clusters"]==result["invalid_trades"]==1
    assert result["ai_late"]==result["ai_unavailable"]==result["rejected_winners"]==1


def test_old_version_timezone_cutoff(db):
    db.execute("CREATE TABLE sniper_outcomes_ledger(created_at,resolved_at,status,strategy_version,realized_r)")
    db.executemany("INSERT INTO sniper_outcomes_ledger VALUES(?,'2026-01-02','HIT_TP1',?,?)",[
        ("2026-01-01T06:59:59+07:00","sniper-v7",9),
        ("2025-12-31T21:00:00-03:00","sniper-v7",2),
        ("2026-01-01T08:00:00+07:00","sniper-v8",7)])
    assert audit(db,1767225600)["v7"]["total_r"]==2


def test_partial_archive_no_lookahead(db):
    db.execute("CREATE TABLE sniper_outcomes_ledger(created_at,resolved_at,strategy_version,realized_r)")
    db.execute("INSERT INTO sniper_snapshots VALUES('a',1,2,'{}')")
    db.execute("INSERT INTO sniper_snapshots VALUES('b',1,2,'bad')")
    db.execute("PRAGMA query_only=ON")
    result = audit(db,0)
    assert result["missing"]==2 and result["replayed"]==0
    assert result["status"]=="INSUFFICIENT_DATA"
    assert reproduce({"detector_inputs":{"symbol":"SOL"}})["status"]=="INSUFFICIENT_DATA"
