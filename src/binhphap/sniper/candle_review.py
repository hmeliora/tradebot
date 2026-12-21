"""Review closed candles against the original signal without accumulating penalties."""
from math import isfinite
from binhphap.exchanges.historical_store import resample_candles


def assess(bars, end, frame, side, cvd):
    minutes = int(frame[:-1])
    if end % (60 * minutes):
        return None
    count = 21 * minutes
    tail = [b for b in bars if b.timestamp.timestamp() < end][-count:]
    if len(tail) != count or any(
        b.timestamp.timestamp() != end - (count-i)*60 or b.volume < 0
        or not all(isfinite(v) for v in (b.open,b.high,b.low,b.close,b.volume))
        or b.low > min(b.open,b.close) or b.high < max(b.open,b.close)
        for i,b in enumerate(tail)
    ):
        return None
    candles = resample_candles(tail, frame) if minutes > 1 else tail
    prev, bar = candles[-2:]
    avg = sum(b.volume for b in candles[:-1]) / 20
    if avg <= 0:
        return None
    ratio = bar.volume / avg
    sign = 1 if side == "SHORT" else -1
    span = bar.high - bar.low
    body = sign * (bar.close - bar.open)
    edge = (bar.high-bar.close if sign == 1 else bar.close-bar.low)
    engulf = (body > 0 and sign*(prev.close-prev.open) < 0
              and sign*(bar.open-prev.close) <= 0 and sign*(bar.close-prev.open) >= 0
              and body > abs(prev.close-prev.open))
    delta = float(cvd.get("cvd_60s_usd") or 0)
    buy = float(cvd.get("buy_ratio_60s", .5))
    confirmed = (cvd.get("trade_count_60s",0) >= 3 and sign*delta >= 35000
                 and (buy >= .62 if sign == 1 else buy <= .38))
    penalty, label = 0, "Không có nến ngược mạnh"
    if body > 0 and edge >= .4*span and ratio >= 1.5:
        label = "Râu dài, có thể hấp thụ"
    elif engulf:
        label = "Nhấn chìm tăng" if sign == 1 else "Nhấn chìm giảm"
        penalty = 2 if ratio < .7 else 4 if ratio < 1.5 else 7 if ratio < 2 else 10
        if ratio >= 2 and confirmed and edge <= .2*span and body >= .6*span:
            penalty = 15
    elif body > 0 and body >= .65*span and ratio >= 1.5 and edge <= .2*span:
        label, penalty = "Nến thân lớn ngược hướng", 4
    text = f"M{minutes} · {label} · RVOL {ratio:.2f}×"
    if confirmed:
        text += " · CVD 60s ngược hướng"
    return dict(end=end, frame=frame, rvol=round(ratio,3), confirmed=confirmed,
                penalty=penalty, label=text)


def review(card, observation, threshold):
    initial = card["candle_check"]
    previous = card.get("entry_review") or {}
    if previous.get("invalid") or observation["end"] <= previous.get("end", initial["end"]):
        return None
    # The base score already includes the initial candle and possibly the CVD debit.
    debit = max(0, observation["penalty"] - initial["debited"])
    debit = max(debit, previous.get("debit", 0))
    score = round(max(0, card["confluence_score"] - debit), 1)
    worst = observation if debit > previous.get("debit", 0) else previous.get("worst")
    return dict(end=observation["end"], latest=observation, worst=worst, debit=debit,
                score=score, threshold=threshold, invalid=score < threshold)
