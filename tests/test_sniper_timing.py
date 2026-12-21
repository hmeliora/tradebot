from datetime import datetime, timedelta, timezone

import pytest

from binhphap.core.domain import Candle
from binhphap.sniper.models import SniperSignal
from binhphap.sniper.timing import BOUNDS, market_timing

END = datetime(2026, 12, 21, 1, 0, tzinfo=timezone.utc)


def series(width):
    return [Candle(timestamp=END-timedelta(minutes=i), open=100, close=100,
                   high=100+w, low=100-w, volume=100)
            for i in range(30, 0, -1) for w in [width if i <= 5 else .25]]


@pytest.mark.parametrize("frame", BOUNDS)
@pytest.mark.parametrize("side", ["LONG", "SHORT"])
def test_dynamic_windows(frame, side):
    sign = 1 if side == "LONG" else -1
    sig = SniperSignal(symbol="TEST/USDT", timeframe=frame, setup_name="test", side=side,
                       created_at=END, entry_low=99.9, entry_high=100.1, max_chase_price=100+.2*sign,
                       stop_loss=100-sign, tp1=100+2*sign, tp2=100+3*sign)
    fast = market_timing(sig, series(1))
    slow = market_timing(sig, series(.0625))
    for width, current in [(1, fast), (.0625, slow), (.25, market_timing(sig, series(.25)))]:
        original = market_timing(sig, series(width), version=1)
        previous = market_timing(sig, series(width), version=2)
        v3 = market_timing(sig, series(width), version=3)
        assert current.ttl_seconds > v3.ttl_seconds
        assert current.time_exit_minutes == v3.time_exit_minutes
        assert v3.ttl_seconds == previous.ttl_seconds + {"1m": 30, "3m": 60, "5m": 90}[frame]
        assert previous.ttl_seconds == original.ttl_seconds + {"1m": 15, "3m": 30, "5m": 45}[frame]
        assert current.time_exit_minutes == previous.time_exit_minutes == original.time_exit_minutes
    lo, hi, short, long = BOUNDS[frame]
    assert lo <= fast.ttl_seconds < slow.ttl_seconds <= hi
    assert short <= fast.time_exit_minutes < slow.time_exit_minutes <= long
    assert fast.market_timing["speed"] == 4
    future = series(1)[-1].model_copy(update={"timestamp": END, "high": 999})
    assert market_timing(sig, series(1)+[future]) == fast
    assert market_timing(sig, series(1)[:-1]) is sig
