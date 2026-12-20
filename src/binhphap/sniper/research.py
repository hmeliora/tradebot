"""Isolated phase experiments. Never pass these observations into primary fusion."""
from datetime import datetime, timezone

from .models import SniperSignal


def phase_candidates(symbol, bars, ctx):
    if not ctx.get("shadow_setups") or not bars:
        return []
    close = bars[-1].close
    atr = ctx["atr"]
    signals = []
    for name in ctx["shadow_setups"]:
        family, _, side = name.rpartition("_")
        if family not in ("EMA9_RECLAIM", "BREAK_RETEST", "RANGE_SWEEP") or side not in ("LONG","SHORT"):
            continue
        sign = 1 if side == "LONG" else -1
        # Hypotheses for Paper only. Use the sweep/retest wick for invalidation.
        window = bars[-2:] if family == "BREAK_RETEST" else bars[-1:]
        stop = min(b.low for b in window) if sign == 1 else max(b.high for b in window)
        risk = sign*(close-stop)
        if risk <= 0 or min(close,stop) <= 0 or atr <= 0:
            continue
        pad = .15*atr
        unit = risk + .2*atr
        signals.append(SniperSignal(symbol=symbol,setup_name=name,timeframe="1m",side=side,
            entry_low=close-pad,entry_high=close+pad,max_chase_price=close+sign*pad,
            stop_loss=stop,tp1=close+sign*1.5*unit,tp2=close+sign*2.5*unit,
            created_at=datetime.fromtimestamp(ctx["closed_at"], timezone.utc),
            tp1_close_pct=100,tp2_reference_only=True,ttl_seconds=60,time_exit_minutes=10,fast_scalp_profile=False,grade="SHADOW",
            confidence_score=0,confluence_score=0,strategy_version="phase-shadow-v9"))
    return signals
