"""Point-in-time risk groups for simulated positions. Inputs are closed M1 bars."""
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
