"""Point-in-time risk groups for simulated positions. Inputs are closed M1 bars."""
from datetime import datetime
from math import isfinite, sqrt


def _returns(bars):
    tail = bars[-61:]
    result = {}
    for a, b in zip(tail, tail[1:]):
        if (b.timestamp - a.timestamp).total_seconds() == 60 and a.close > 0 and b.close > 0:
            value = b.close / a.close - 1
            if isfinite(value):
                result[str(int(b.timestamp.timestamp()))] = value
    return result


def _correlation(left, right):
    times = sorted(left.keys() & right.keys())
    if len(times) < 30:
        return None
    x, y = ([series[t] for t in times] for series in (left, right))
    mx, my = sum(x)/len(x), sum(y)/len(y)
    xx = sum((v-mx)**2 for v in x)
    yy = sum((v-my)**2 for v in y)
    if min(xx, yy) < 1e-18:
        return None
    return sum((a-mx)*(b-my) for a, b in zip(x, y))/sqrt(xx*yy)


def exposure(bars, btc):
    series = _returns(bars)
    return dict(returns=series, btc_corr=_correlation(series, _returns(btc)))


def same_exposure(left, right):
    """Caller checks direction. Keep the legacy cluster floor for existing positions."""
    if left["market_event_id"] == right["market_event_id"]:
        return True
    a, b = left.get("exposure"), right.get("exposure")
    if not a and not b:
        return False
    if abs(left["event_time"] - right["event_time"]) <= 300:
        return True
    if not a or not b:
        return False
    ca, cb = a.get("btc_corr"), b.get("btc_corr")
    if ca is not None and cb is not None and ca * cb > 0 and min(abs(ca), abs(cb)) >= .75:
        return True
    corr = _correlation(a["returns"], b["returns"])
    return corr is not None and corr >= .8


def _series(bars):
    """Closed M1 returns, using the same timestamps for live and archived inputs."""
    if not bars or not isinstance(bars[-1], dict):
        return _returns(bars or [])
    from types import SimpleNamespace
    return _returns([SimpleNamespace(timestamp=datetime.fromisoformat(b["timestamp"].replace("Z", "+00:00")),
                                     close=float(b["close"])) for b in bars[-61:]])


def _comparison(left, right, symbol, side=None, same_side=True):
    n = len(left.keys() & right.keys())
    r = _correlation(left, right)
    if r is None:
        return dict(symbol=symbol, side=side, samples=n, r=None, warning=False,
                    label=f"{symbol} · " + ("thiếu mẫu" if n < 30 else "giá ít biến động") + f" ({n}/60)")
    r = max(-1., min(1., r))
    strength = "mạnh" if abs(r) >= .7 else "vừa" if abs(r) >= .4 else "yếu"
    direction = "dương" if r > 0 else "âm" if r < 0 else "bằng 0"
    warning = bool(side and (r if same_side else -r) >= .4)
    name = f"{symbol} {side}" if side else symbol
    label = f"{name} · {r:+.3f} · {direction} {strength} · {n}/60"
    if warning:
        label += " · ⚠ Rủi ro trùng hướng"
    return dict(symbol=symbol, side=side, samples=n, r=r, strength=strength,
                direction=direction, warning=warning, label=label)


class SignalCorrelations:
    """Bounded in-memory index. Never used to qualify or score a signal."""
    def __init__(self):
        self.rows = {}

    def add(self, key, symbol, side, end, bars, btc, *, preview=False):
        series = _series(bars)
        market = None if symbol == "BTC/USDT" else _comparison(series, _series(btc), "BTC/USDT")
        row = (symbol, side, end, series, market)
        if not preview:
            self.rows[key] = row
            if len(self.rows) > 200:
                del self.rows[next(iter(self.rows))]
        return self.summary(key, row)

    def summary(self, key, row=None):
        row = row or self.rows.get(key)
        if row is None:
            return None
        symbol, side, end, series, market = row
        peers = {}
        for other, direction, stamp, returns, _ in reversed(self.rows.values()):
            if other == symbol or abs(end-stamp) > 300 or (other, direction) in peers:
                continue
            peers[other, direction] = _comparison(series, returns, other, direction, side == direction)
        items = sorted(peers.values(), key=lambda x: (x["warning"], abs(x["r"] or 0)), reverse=True)
        return dict(btc=market, peers=items, warning=any(i["warning"] for i in items))
