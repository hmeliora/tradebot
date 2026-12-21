import asyncio
import json
from datetime import datetime, timezone
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock

import pytest
from binhphap.core.domain import Candle
from binhphap.sniper import runtime
from binhphap.sniper.candle_review import assess, review
from binhphap.sniper.detector import grade_sniper_signal
from binhphap.sniper.models import SniperSignal

END = 18000
FLOW = dict(cvd_60s_usd=50000, buy_ratio_60s=.75, trade_count_60s=50)


def bars(n=1, ratio=2, reverse=False):
    rows = []
    for i in range(21*n):
        o, c = (101,100) if i < 20*n else (100,103)
        if reverse:
            o, c = 203-o, 203-c
        rows.append(Candle(timestamp=datetime.fromtimestamp(END-(21*n-i)*60, timezone.utc),
                           open=o,close=c,low=min(o,c)-.2,high=max(o,c)+.2,
                           volume=100 if i < 20*n else 100*ratio))
    return rows


@pytest.mark.parametrize("n", [1,3,5])
@pytest.mark.parametrize("side", ["SHORT","LONG"])
def test_direction_volume_and_closed_only(n, side):
    reverse = side == "LONG"
    flow = dict(FLOW,cvd_60s_usd=-50000,buy_ratio_60s=.25) if reverse else FLOW
    for ratio, expected in [(.5,2),(1.3,4),(1.5,7),(2,15)]:
        data = bars(n,ratio,reverse)
        frame = f"{n}m"
        future = data[-1].model_copy(update={"timestamp":datetime.fromtimestamp(END,timezone.utc)})
        result = assess(data+[future], END, frame,side,flow)
        assert (result["rvol"],result["penalty"]) == (ratio,expected)
        assert assess(data[:-1], END,frame,side,flow) is None
        assert assess(data,END,frame,"SHORT" if reverse else "LONG",flow)["penalty"] == 0


def test_absorption_and_no_cvd_double_debit():
    data = bars()
    check = assess(data,END,"1m","SHORT",FLOW)
    sig = SniperSignal(symbol="TEST/USDT",side="SHORT",timeframe="1m",entry_low=99,
        entry_high=100,max_chase_price=98,setup_name="TEST",stop_loss=101,tp1=97,tp2=96,rr_tp1=2)
    graded = grade_sniper_signal(sig,cvd_snapshot=FLOW,candle_check=check)
    assert graded.candle_check["extra"] == 10
    assert graded.candle_check["debited"] == 15
    assert assess(data, END,"1m","SHORT",{})["penalty"] == 10
    data[-1].high = 110
    assert assess(data, END,"1m","SHORT",FLOW)["penalty"] == 0


def test_no_stacking_and_inclusive_threshold():
    card = dict(candle_check=dict(end=END-60,debited=5),confluence_score=75)
    obs = assess(bars(),END,"1m","SHORT",{})
    card["entry_review"] = review(card,obs,70)
    assert not card["entry_review"]["invalid"]
    assert review(card,dict(obs,end=END+60),70)["score"] == 70


@pytest.mark.asyncio
async def test_warning_once_persisted(tmp_path, monkeypatch):
    monkeypatch.setattr(runtime,"utc",lambda: END+2)
    app = NS(config=NS(resolved_db_path=tmp_path/"test.db",env=NS(sniper_telegram_min_score=70,
        resolved_sniper_chat_id="fake")),sniper_enabled=True,telegram=NS(send_message=AsyncMock(return_value=True)),
        realtime_stream=NS(get_cvd_snapshot=lambda sym:FLOW),broadcast_ws=AsyncMock())
    scanner = runtime.SniperRuntime(app)
    scanner.candles = AsyncMock(side_effect=[ValueError("DATA_GAP"),bars()])
    card = dict(symbol="TEST",side="SHORT",confluence_score=78,analysis_only=True,
                telegram_sent=True,telegram_message_id=123,ttl_seconds=135,candle_check=dict(end=END-60,debited=0))
    scanner.store.db.execute("INSERT INTO sniper_cards VALUES(?,?,?)",("test", END-60,json.dumps(card)))
    for _ in range(3):
        scanner.schedule_reviews(END)
        while scanner.tasks:
            await asyncio.gather(*list(scanner.tasks))
    assert scanner.counts["review_data_gap"] == 1
    assert scanner.counts["entry_review"] == 1
    scanner.store.db.close()
    scanner = runtime.SniperRuntime(app)
    scanner.schedule_reviews(END)
    assert not scanner.tasks
    saved = json.loads(scanner.store.db.execute("SELECT payload FROM sniper_cards").fetchone()[0])
    assert saved["entry_review"]["invalid"] and saved["entry_review"]["score"] == 63
    assert saved["confluence_score"] == 78
    app.telegram.send_message.assert_awaited_once()
    assert app.telegram.send_message.await_args.kwargs["reply_to"] == 123
    scanner.store.db.close()
