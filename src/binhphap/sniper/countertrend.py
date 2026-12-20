"""Countertrend observations only. No order or SniperSignal is produced."""
from __future__ import annotations

import json
from datetime import timedelta

import pandas as pd


def reversal(frame, minutes, phase, fee):
    """Require a completed confirmation candle after a failed move."""
    if len(frame) < 52 or not frame.timestamp.tail(52).diff().dropna().eq(timedelta(minutes=minutes)).all():
        return None
    frame = frame.reset_index(drop=True)
    # Reflect downtrends so both sides use the same rejection geometry.
    d = 1 if phase.endswith("_uptrend") else -1
    high = d * (frame.high if d == 1 else frame.low)
    low = d * (frame.low if d == 1 else frame.high)
    close, opens = d * frame.close, d * frame.open
    peak, floor = high.iloc[-2], low.iloc[-2]
    last = close.iloc[-1]
    if last >= opens.iloc[-1] or high.iloc[-1] > peak:
        return None
    prev = close.shift()
    tr = pd.concat([high-low, (high-prev).abs(), (low-prev).abs()], axis=1).max(axis=1)
    atr = tr.iloc[-16:-2].mean()
    volume = frame.volume.iloc[-22:-2].mean()
    if not (atr > 0 and volume > 0 and frame.volume.iloc[-1] > 0):
        return None
    ratio = frame.volume.iloc[-2] / volume
    ema9 = close.ewm(span=9, adjust=False).mean()
    strong = phase.startswith("strong_")
    if strong:
        edge = high.iloc[-22:-2].max()
        wick = peak - max(close.iloc[-2], opens.iloc[-2])
        if not (peak > edge > close.iloc[-2] and peak-floor >= 2.5*atr
                and wick >= 0.5*(peak-floor) and ratio >= 2 and last < floor):
            return None
        setup = "Kiệt lực sau quét biên"
    else:
        prior = high.iloc[-22:-5].idxmax()
        delta = close.diff()
        gains = delta.clip(lower=0).ewm(alpha=1/14, adjust=False).mean()
        moves = delta.abs().ewm(alpha=1/14, adjust=False).mean()
        rsi = 100*gains/moves
        if (peak > high.loc[prior] and peak >= high.iloc[-5:-2].max()
                and rsi.iloc[-2] < rsi.loc[prior]-5 and last < low.loc[prior+1:len(frame)-2].min()):
            setup = "Phân kỳ RSI và gãy cấu trúc"
        elif (low.iloc[-2] <= ema9.iloc[-2] < close.iloc[-2] and close.iloc[-2] > opens.iloc[-2]
              and close.iloc[-2]-opens.iloc[-2] < 0.4*atr and ratio < 0.8
              and last < min(floor, ema9.iloc[-1]) and frame.volume.iloc[-1] >= volume):
            setup = "Hồi EMA9 thất bại"
        else:
            return None
    stop = peak + 0.15*atr
    target = close.ewm(span=50, adjust=False).mean().iloc[-1]
    cost = 2*abs(last)*(max(0, fee)+0.0005)
    if not (d*target > 0 and d*stop > 0 and last-target-cost >= stop-last+cost):
        return None
    return dict(setup=setup, side="SHORT" if d == 1 else "LONG", minutes=minutes,
                entry=float(d*last), stop=float(d*stop), target=float(d*target),
                risk_r=0.25 if strong else 0.5, status="OPEN")


class CounterWatch:
    """One hypothetical position per market, marked on subsequent closed M1 bars."""

    def __init__(self, state=None):
        self.active = None
        self.last = None
        self.blocked = {}
        self.result = None
        self.deadline = None
        self.history = []
        self.stats = {}
        if state:
            data = json.loads(state)
            self.active = data["active"]
            self.history = data["history"]
            self.result = self.history[-1] if self.history else None
            self.stats = data["stats"]
            self.last = pd.Timestamp(data["last"]) if data["last"] else None
            self.deadline = pd.Timestamp(data["deadline"]) if data["deadline"] else None
            self.blocked = {k: pd.Timestamp(v) for k, v in data["blocked"].items()}

    def dump(self):
        return json.dumps(dict(active=self.active, history=self.history, stats=self.stats,
                               last=self.last, deadline=self.deadline, blocked=self.blocked),
                          default=lambda ts: ts.isoformat(), allow_nan=False, ensure_ascii=False)

    def settle(self, trade, bar, status):
        result = dict(trade, status=status, ended_at=(bar.timestamp + timedelta(minutes=1)).isoformat())
        if status != "GAP":
            long = trade["side"] == "LONG"
            if status == "SL":
                exit_px = (min if long else max)(bar.open, trade["stop"])
            else:
                exit_px = trade["target"] if status == "TP" else bar.close
            entry = trade["entry"]
            cost = trade["cost_rate"]
            risk = abs(entry-trade["stop"]) + cost*(entry+trade["stop"])
            pnl = (exit_px-entry)*(1 if long else -1) - cost*(entry+exit_px)
            net_r = round(trade["risk_r"]*pnl/risk, 5)
            result.update(exit_price=float(exit_px), net_r=net_r)
            stats = self.stats.setdefault(trade["setup"], dict(count=0, wins=0, net_r=0.0))
            stats["count"] += 1
            stats["wins"] += int(net_r > 0)
            stats["net_r"] = round(stats["net_r"]+net_r, 5)
        self.result = result
        self.history = (self.history + [result])[-100:]
        self.active = None

    def scan(self, frames, context, fee):
        m1 = frames[0][1]
        now = m1.timestamp.iloc[-1]
        if self.last is not None and now <= self.last:
            return self.active or self.result
        if self.active:
            trade = self.active
            long = trade["side"] == "LONG"
            for bar in m1[m1.timestamp > self.last].itertuples():
                if bar.timestamp != self.last + timedelta(minutes=1):
                    status = "GAP"
                elif (bar.low <= trade["stop"] if long else bar.high >= trade["stop"]):
                    status = "SL"
                    self.blocked[trade["side"]] = bar.timestamp + timedelta(minutes=8*trade["minutes"])
                elif (bar.high >= trade["target"] if long else bar.low <= trade["target"]):
                    status = "TP"
                elif bar.timestamp >= self.deadline:
                    status = "TIME"
                else:
                    self.last = bar.timestamp
                    continue
                self.settle(trade, bar, status)
                break
        self.last = now
        phase = context.get("h1", "")
        if self.active or not phase.startswith(("strong_", "developing_")):
            return self.active or self.result
        up = phase.endswith("_uptrend")
        if context.get("m15") != ("TRENDING_BULL" if up else "TRENDING_BEAR"):
            return self.result
        if context.get("m5") not in ("strong_uptrend", "strong_downtrend", "developing_uptrend",
                                     "developing_downtrend", "ranging", "volatility_compression"):
            return self.result
        for minutes, frame, closed in reversed(frames):
            if minutes not in (1, 3, 5) or not closed or frame.empty or frame.timestamp.iloc[-1] + timedelta(minutes=minutes-1) != now:
                continue
            trade = reversal(frame, minutes, phase, fee)
            if trade and now >= self.blocked.get(trade["side"], now):
                self.deadline = now + timedelta(minutes=8*minutes)
                self.active = dict(trade, cost_rate=max(0, fee)+0.0005, context=dict(context),
                                   opened_at=(now+timedelta(minutes=1)).isoformat())
                return self.active
        return self.result
