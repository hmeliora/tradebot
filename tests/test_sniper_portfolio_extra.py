import pytest

from binhphap.sniper.portfolio import Portfolio


@pytest.fixture
def wallet(tmp_path):
    ledger = Portfolio(tmp_path/"portfolio.db")
    yield ledger
    ledger.db.close()


def stage(wallet, key="a", **updates):
    p = dict(id=key, symbol=key, detected_at=100, approved_at=101, side="LONG", expires=180,
             qty=8, partial_qty=4, low=99, high=101, chase=101, fee=.0005, impact=.01,
             budget=10, leverage_setting=20, stop=99, tp1=102, tp2=105, mmr=.005,
             market_event_id="one", duration=60)
    wallet.stage("Algorithm",dict(p,**updates),102)


def tick(wallet, stamp, key="a", price=100, **kwargs):
    return wallet.observe("Algorithm",key,stamp,stamp,price,price,**kwargs)


@pytest.mark.parametrize("side,sign",[("LONG",1),("SHORT",-1)])
def test_funding_once_and_time_exit(wallet,side,sign):
    stage(wallet,side=side,stop=100-sign,tp1=100+2*sign,tp2=100+5*sign,chase=100+sign)
    tick(wallet,103)
    for t in (105,106):
        tick(wallet,t,mark=100,funding=(104,.001))
    assert tick(wallet,163)=="CLOSED"
    p = wallet.get("Algorithm","a")
    assert p["outcome"]=="TIME_EXIT"
    assert p["funding"]==pytest.approx(-.8*sign)
    assert p["net"]==pytest.approx(-.8-.8*sign)


def test_mmr_retiers_after_partial(wallet):
    stage(wallet,risk_parameters={"maintenance_margin_rate":.005,"risk_increment_mmr":.01,
                                  "risk_base_volume":500,"risk_increment_volume":500,
                                  "risk_limit_type":["BY_VALUE"]})
    tick(wallet,103,mark=100)
    assert wallet.get("Algorithm","a")["maintenance"]==pytest.approx(7)
    tick(wallet,104,mark=102,price=102)
    p = wallet.get("Algorithm","a")
    assert p["maintenance"]==pytest.approx(2.04)
    assert p["margin"]==20


def test_missing_cross_mark_cannot_trigger_liquidation(wallet):
    stage(wallet)
    tick(wallet,103)
    stage(wallet,key="b")
    tick(wallet,104,key="b",mark=100)
    wallet.db.execute("UPDATE paper_wallets SET cash=5 WHERE name='Algorithm'")
    tick(wallet,105,key="b",mark=100)
    assert wallet.get("Algorithm","b")["state"]=="SIMULATED_FILLED"
    tick(wallet,106,mark=100)
    assert wallet.get("Algorithm","a")["outcome"]=="LIQ"
    assert not wallet.summary("Algorithm")["topups"]


def test_stale_open_position_blocks_new_margin(wallet):
    stage(wallet)
    tick(wallet,103,mark=100)
    stage(wallet,key="b")
    assert tick(wallet,107,key="b")=="REJECTED"


def test_contract_cap_rechecked(wallet):
    stage(wallet,risk_parameters={"max_leverage":10,"maintenance_margin_rate":.005})
    assert tick(wallet,103)=="REJECTED"


def test_topup_rollback_on_ledger_failure(wallet):
    wallet.db.execute("UPDATE paper_wallets SET cash=501 WHERE name='Algorithm'")
    stage(wallet)
    tick(wallet,103)
    wallet.db.execute("""CREATE TRIGGER fail_close BEFORE INSERT ON sniper_events
        WHEN NEW.state='CLOSED' BEGIN SELECT RAISE(ABORT,'test interruption'); END""")
    import sqlite3
    with pytest.raises(sqlite3.IntegrityError):
        tick(wallet,104,price=98)
    assert not wallet.summary("Algorithm")["topups"]
    assert wallet.get("Algorithm","a")["state"]=="SIMULATED_FILLED"
    wallet.db.execute("DROP TRIGGER fail_close")
    assert tick(wallet,104,price=98)=="CLOSED"
    assert len(wallet.summary("Algorithm")["topups"])==1


@pytest.mark.parametrize("quote", [(100,100),(103,103),(98,98),(None,None)])
def test_pending_cannot_resurrect_after_gap(wallet,quote):
    stage(wallet)
    assert wallet.observe("Algorithm","a",111,111,*quote)=="DATA_GAP"
    assert tick(wallet,112) is None
    p = wallet.get("Algorithm","a")
    assert p["simulated_filled_at"] is None
    assert wallet.summary("Algorithm")["cash"]==1000


def test_fill_uses_last_quote_not_age_of_signal(wallet):
    stage(wallet)
    for t in (105,110,115):
        assert tick(wallet,t,price=101.1)=="APPROVED"
    assert tick(wallet,120)=="SIMULATED_FILLED"
    p = wallet.get("Algorithm","a")
    assert p["net_rr_at_fill"] == pytest.approx((3.5-.0005*203.5-.01)/(1+.0005*199+.01))


@pytest.mark.parametrize("side,sign",[("LONG",1),("SHORT",-1)])
def test_rr_uses_weighted_targets_after_price_drift(wallet,side,sign):
    stage(wallet,side=side,qty=4,partial_qty=3,stop=100-sign,tp1=100+sign,
          tp2=100+2*sign,chase=100+sign)
    assert tick(wallet,103,price=100+.1*sign)=="REJECTED"
    assert wallet.summary("Algorithm")["cash"]==1000
    assert "NET_RR_AT_FILL" in wallet.db.execute("SELECT data FROM sniper_events ORDER BY seq DESC LIMIT 1").fetchone()[0]


def test_entry_slippage_exceeds_risk(wallet):
    stage(wallet)
    assert tick(wallet,103,price=100.3)=="REJECTED"
    assert wallet.summary("Algorithm")["cash"]==1000


@pytest.mark.parametrize("side,sign",[("LONG",1),("SHORT",-1)])
def test_single_jump_splits_targets_and_fees(wallet,side,sign):
    stage(wallet,side=side,stop=100-sign,tp1=100+sign*2,tp2=100+sign*5,chase=100+sign)
    tick(wallet,103)
    assert tick(wallet,104,price=100+sign*7)=="CLOSED"
    p = wallet.get("Algorithm","a")
    assert [leg["reason"] for leg in p["exit_legs"]]==["TP1","TP2"]
    assert [leg["price"] for leg in p["exit_legs"]]==[p["tp1"],p["tp2"]]
    assert p["net"]==pytest.approx(4*7-p["fees"])
    assert p["fees"]==pytest.approx(.0005*4*(200+p["tp1"]+p["tp2"]))


def test_split_uses_nonoverlapping_ladder(wallet):
    stage(wallet)
    tick(wallet,103)
    assert tick(wallet,104,price=105,exit_levels=[[106,4],[104,4]])=="SIMULATED_FILLED"
    p = wallet.get("Algorithm","a")
    assert p["remaining"]==4 and p["exit_legs"][0]["vwap"]==106
    assert tick(wallet,105,price=106,exit_levels=[[106,4]])=="CLOSED"
    assert wallet.get("Algorithm","a")["exit"]==105


def test_post_fill_gap_survives_and_settles(wallet):
    stage(wallet)
    tick(wallet,103)
    tick(wallet,104,price=101)
    for t in [113,114]:
        assert wallet.observe("Algorithm","a",t,None,None,None)=="MARKET_DATA_UNAVAILABLE"
    assert wallet.get("Algorithm","a")["post_fill_gap"]
    assert tick(wallet,115,price=98)=="CLOSED"
    p = wallet.get("Algorithm","a")
    assert p["outcome"]=="SL" and p["post_fill_gap"]
    assert p["mae_r"]==pytest.approx(p["realized_r"])
    assert p["mfe_r"]>0
    assert wallet.summary("Algorithm")["coins"][0]["gaps"]==1
    assert wallet.db.execute("SELECT COUNT(*) FROM sniper_events WHERE state='POST_FILL_DATA_GAP'").fetchone()[0]==1


def test_uncertain_funding_changes_cash_but_not_clean_stats(wallet):
    stage(wallet)
    tick(wallet,103)
    assert tick(wallet,104,price=106,funding=(104,.001))=="CLOSED"
    row = wallet.summary("Algorithm")
    assert row["uncertain"]==1 and row["coins"][0]["funding_gaps"]==1
    assert row["coins"][0]["wins"]==row["coins"][0]["n"]==row["coins"][0]["net"]==0
    assert row["equity"]>1000
    assert wallet.get("Algorithm","a")["funding_gap"]


@pytest.mark.parametrize("sign", [1,-1])
@pytest.mark.parametrize("move,expected", [(0,"SIMULATED_FILLED"),(.02,"REJECTED")])
def test_tp1_minimum_rechecked_at_fill(wallet,sign,move,expected):
    stage(wallet,side="LONG" if sign==1 else "SHORT",qty=4,partial_qty=4,stop=100-sign,
          tp1=100+sign*.34,tp2=100+sign*3,chase=100+sign,min_net_rr=.2)
    assert tick(wallet,103,price=100+sign*move)==expected
    if move:
        assert wallet.summary("Algorithm")["cash"]==1000
    else:
        assert .2 <= wallet.get("Algorithm","a")["net_rr_at_fill"] < .25


@pytest.mark.parametrize("side,sign,levels", [
    ("LONG",1,[[103,4],[101,4]]),("SHORT",-1,[[97,4],[99,4]])
])
def test_tp1_requires_full_target_side_depth(wallet,side,sign,levels):
    stage(wallet,side=side,qty=8,partial_qty=8,stop=100-sign,tp1=100+2*sign,tp2=100+5*sign,chase=100+sign,
          version="10.0",exit_policy="TP1_FULL",min_net_rr=.2)
    tick(wallet,103)
    px=100+sign*3
    assert tick(wallet,104,price=px,exit_levels=levels)=="SIMULATED_FILLED"
    p=wallet.get("Algorithm","a")
    assert p["remaining"]==4 and [leg["reason"] for leg in p["exit_legs"]]==["TP1"]
    assert p["exit_legs"][0]["qty"]==4 and p["exit_legs"][0]["price"]==100+sign*2
    assert tick(wallet,105,price=px,exit_levels=[[px,4]])=="CLOSED"
    p=wallet.get("Algorithm","a")
    assert p["outcome"]=="TP1" and sum(x["qty"] for x in p["exit_legs"])==8
    assert all(x["reason"]=="TP1" for x in p["exit_legs"])


@pytest.mark.parametrize("side,sign,target_level", [("LONG",1,[[103,8]]),("SHORT",-1,[[97,8]])])
def test_tp1_settles_at_limit_before_time_exit(wallet,side,sign,target_level):
    stage(wallet,side=side,qty=8,partial_qty=8,stop=100-sign,tp1=100+2*sign,tp2=100+5*sign,chase=100+sign,
          duration=60,version="10.0",exit_policy="TP1_FULL",min_net_rr=.2)
    tick(wallet,103)
    assert tick(wallet,163,price=100+sign*3,exit_levels=target_level)=="CLOSED"
    p=wallet.get("Algorithm","a")
    assert p["outcome"]=="TP1" and p["exit"]==p["tp1"] and not p.get("ambiguous_deadline")


def test_late_quote_does_not_credit_price_beyond_tp1(wallet):
    stage(wallet,qty=8,partial_qty=8,stop=99,tp1=102,tp2=105,chase=101,duration=60,
          version="10.0",exit_policy="TP1_FULL",min_net_rr=.2)
    tick(wallet,103)
    assert tick(wallet,164,price=106,exit_levels=[[106,8]])=="CLOSED"
    p=wallet.get("Algorithm","a")
    assert p["outcome"]=="TIME_EXIT" and p["exit"]==p["tp1"] and p["post_fill_gap"]
    assert p["ambiguous_deadline"] and wallet.summary("Algorithm")["coins"][0]["n"]==0
