"""Point-in-time Sniper timing. Each published plan keeps its original deadlines."""
from math import isfinite

# Entry seconds and holding minutes. Bounds are policy limits, not forecasts.
V1_BOUNDS = {"1m": (30, 90, 5, 15), "3m": (60, 180, 10, 30), "5m": (90, 300, 15, 45)}


# Keep the original windows for replay of already issued tickets.
V2_BOUNDS = {"1m": (45, 105, 5, 15), "3m": (90, 210, 10, 30), "5m": (135, 345, 15, 45)}


V3_BOUNDS = {"1m": (75, 135, 5, 15), "3m": (150, 270, 10, 30), "5m": (225, 435, 15, 45)}
BOUNDS = {"1m": (120, 240, 5, 15), "3m": (240, 420, 10, 30), "5m": (360, 600, 15, 45)}
TIMING_VERSION = 4
WINDOWS = {1: V1_BOUNDS, 2: V2_BOUNDS, 3: V3_BOUNDS, TIMING_VERSION: BOUNDS}


def market_timing(signal, closed, *, version=TIMING_VERSION):
    """Use 5 recent true ranges versus the preceding 24, aligned to signal close."""
    end = signal.created_at.timestamp()
    bars = [bar for bar in closed if bar.timestamp.timestamp() + 60 <= end][-30:]
    if len(bars) != 30 or any(end - bar.timestamp.timestamp() != 60*(30-i)
                              for i, bar in enumerate(bars)):
        return signal
    ranges = [(max(b.high, a.close) - min(b.low, a.close)) / a.close
              for a, b in zip(bars, bars[1:])]
    recent, baseline = sum(ranges[-5:])/5, sum(ranges[:-5])/24
    if not (0 < recent and 0 < baseline and isfinite(recent + baseline)):
        return signal

    lo, hi, short, long = WINDOWS[version][signal.timeframe]
    speed = recent / baseline
    sign = 1 if signal.side == "LONG" else -1
    drift = sign * (bars[-1].close / bars[-6].close - 1) / (5 * recent)
    drift = max(-1., min(1., drift))
    center = (signal.entry_low + signal.entry_high) / 2
    if center <= 0:
        return signal
    target = abs(signal.tp1 / center - 1) / recent
    # Faster markets shorten both windows. Directional movement makes a quote
    # stale sooner, while adverse drift reduces the time allowed for a recovery.
    entry_weight = 1 / (1 + speed**1.5) - .18 * abs(drift)
    hold_weight = .55 / (1 + speed) + .45 * target / (target + 4) + .18 * min(0, drift)
    ttl = round(lo + (hi-lo) * max(0., min(1., entry_weight)))
    minutes = round(short + (long-short) * max(0., min(1., hold_weight)))
    return signal.model_copy(update=dict(ttl_seconds=ttl, time_exit_minutes=minutes,
        market_timing=dict(speed=round(speed, 4), drift=round(drift, 4),
                           target_ranges=round(target, 3), recent_pct=round(100*recent, 5))))
