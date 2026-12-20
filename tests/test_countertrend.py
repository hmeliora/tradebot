import pandas as pd
import pytest

from binhphap.sniper.countertrend import CounterWatch, reversal
from binhphap.storage.sqlite_repo import SQLiteRepository


def bars(pattern, minutes=1, mirror=False):
    prices = [70.0]*40 + [100.0]*20
    if pattern == "div":
        prices[-15] = 102
        prices[-14:-2] = [99, 101]*6
    df = pd.DataFrame(dict(timestamp=pd.date_range("2026-01-01", periods=60, freq=f"{minutes}min", tz="UTC"),
                           open=prices, close=prices, volume=100.0))
    df["high"], df["low"] = df.close+0.5, df.close-0.5
    cols = ["open", "high", "low", "close", "volume"]
    df.loc[58, cols] = dict(sweep=[100,103,99.8,100,250], div=[101,103,100,101,150],
                            fail=[100,100.3,99.55,100.2,50])[pattern]
    df.loc[59, cols] = [100,100.1,97.9,98,120] if pattern == "div" else [100,100.1,99.4,99.5,120]
    if mirror:
        df["open"], df["close"] = 200-df.open, 200-df.close
        df["high"], df["low"] = 200-df.low, 200-df.high
    return df


@pytest.mark.parametrize("mirror", [False, True])
@pytest.mark.parametrize("minutes", [1, 3, 5])
@pytest.mark.parametrize("pattern,name", [("sweep","Kiệt"), ("div","Phân"), ("fail","Hồi")])
def test_reversals(pattern, name, minutes, mirror):
    df = bars(pattern, minutes, mirror)
    phase = ("strong_" if pattern == "sweep" else "developing_") + ("downtrend" if mirror else "uptrend")
    trade = reversal(df, minutes, phase, 0.0005)
    assert trade and trade["setup"].startswith(name)
    assert trade["side"] == ("LONG" if mirror else "SHORT")
    df.loc[59, "close"] = df.loc[59, "open"]
    assert reversal(df, minutes, phase, 0.0005) is None


CTX = dict(h1="strong_uptrend", m15="TRENDING_BULL", m5="ranging")


@pytest.mark.parametrize("status", ["SL", "TP", "TIME", "GAP"])
def test_restart_and_settle(tmp_path, status):
    df = bars("sweep")
    w = CounterWatch()
    trade = w.scan([(1, df, True)], CTX, 0.0005)
    assert trade["status"] == "OPEN"
    repo = SQLiteRepository(tmp_path / "test.db")
    repo.initialize()
    repo.save_learning_state("test", w.dump(), w.last.isoformat())
    w = CounterWatch(repo.load_learning_state("test"))
    for n in range(8 if status == "TIME" else 1):
        row = df.iloc[-1].copy()
        row.timestamp += pd.Timedelta(minutes=2 if status == "GAP" else 1)
        row.high = 110 if status == "SL" else 100
        row.low = 70 if status in ("SL", "TP") else 99
        df.loc[len(df)] = row
    result = w.scan([(1,df,True)], {}, 0.0005)
    assert result["status"] == status
    if status == "SL":
        assert result["net_r"] == -0.25
        assert CounterWatch(w.dump()).blocked["SHORT"] > w.last
    elif status == "GAP":
        assert not w.stats
    else:
        assert (result["net_r"] > 0) == (status == "TP")
    w.scan([(1,df,True)], {}, 0.0005)
    assert len(w.history) == 1


def test_missing_context_and_unclosed():
    df = bars("sweep")
    for context in [{}, dict(CTX, m5="transition"), dict(CTX, m15="RANGING")]:
        assert CounterWatch().scan([(1,df,True)], context, 0) is None
    assert CounterWatch().scan([(1,df,False)], CTX, 0) is None


def test_counter_failure_isolated_from_sniper(monkeypatch):
    from binhphap.config.settings import AppConfig
    from binhphap.core.domain import Candle
    from binhphap.sniper.detector import detect_sniper_setups

    frame = bars("sweep")
    candles = [Candle(**row) for row in frame.to_dict("records")]
    kwargs = dict(symbol="BTC/USDT", candles_m1=candles, strategies=AppConfig.load().strategies,
                  phase_context={})
    expected = detect_sniper_setups(**kwargs)
    calls = []

    def broken(frames, context, fee):
        calls.append([m for m, _, closed in frames if closed])
        raise RuntimeError("simulated failure")

    watch = CounterWatch()
    monkeypatch.setattr(watch, "scan", broken)
    actual = detect_sniper_setups(counter_watch=watch, **kwargs)
    assert calls == [[1, 3, 5]]
    assert [(s.setup_name, s.side) for s in actual] == [(s.setup_name, s.side) for s in expected]


def test_no_reentry_during_cooldown():
    df = bars("sweep")
    watch = CounterWatch()
    watch.blocked["SHORT"] = df.timestamp.iloc[-1] + pd.Timedelta(minutes=1)
    assert watch.scan([(1, df, True)], CTX, 0) is None
    assert watch.active is None
