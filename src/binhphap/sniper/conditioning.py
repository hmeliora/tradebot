"""Group observations without using the outcome or any future market attributes."""
from math import isfinite
from .portfolio import learning


def risk_band(value):
    if not isinstance(value,(int,float)) or not isfinite(value) or value < .2:
        return "INVALID"
    for edge,label in ((.25,"0.20-0.25"),(.333333,"0.25-0.33"),(.5,"0.33-0.50"),
                       (1.0,"0.50-1.00"),(2.0,"1.00-2.00")):
        if value < edge:
            return label
    return "2.00+"


def conditions(signal, context, book, plan=None):
    hour = int(signal["created_epoch"] // 3600) % 24
    plan = plan or {}
    minimum = plan.get("min_net_rr",signal.get("min_net_rr",1.0))
    ratio = plan.get("net_rr",signal.get("rr_tp1",0))
    return {
        "symbol": signal.get("symbol","UNKNOWN"),
        "setup": signal.get("setup_name","UNKNOWN"),
        "risk_policy": "TP1_FULL/"+format(minimum,".2f"),
        "rr_band": risk_band(ratio),
        "phase": context.get("phase", "UNKNOWN"),
        "timeframe": signal["timeframe"],
        "side": signal["side"],
        "spread": "TIGHT" if book["spread_bps"] <= 2 else "NORMAL",
        "utc_session": ("00-08", "08-16", "16-24")[hour // 8],
    }


def conditioned_health(history, target, technical=False):
    """Compare only trades with the same exit policy and reward-to-risk band."""
    base = dict(target or {})
    base.setdefault("risk_policy","TP1_FULL/1.00")
    scopes = [
        ("session", ("risk_policy","rr_band","symbol","phase","timeframe","side","spread","utc_session")),
        ("spread", ("risk_policy","rr_band","phase","timeframe","side","spread")),
        ("direction", ("risk_policy","rr_band","phase","timeframe","side")),
        ("phase", ("risk_policy","phase")),
        ("setup", ("risk_policy","rr_band","setup")),
    ]
    if not base.get("symbol"):
        scopes[0] = ("session", tuple(f for f in scopes[0][1] if f!="symbol"))
    if not base.get("rr_band"):
        scopes = [(name,tuple(f for f in fields if f!="rr_band")) for name,fields in scopes]
    if not base.get("setup"):
        scopes[-1] = ("setup",("risk_policy",))
    rows = []
    for k,r,c in history:
        if not k or not isinstance(r,(int,float)) or not isfinite(r):
            continue
        c = dict(c or {})
        c.setdefault("risk_policy",base["risk_policy"])
        rows.append((k,r,c))
    for name, fields in scopes:
        if name in ("session","spread","direction","phase") and base.get("phase") in (None,"UNKNOWN"):
            continue
        sample = [(k,r) for k,r,c in rows if all(f in base and c.get(f)==base[f] for f in fields)]
        if name=="setup" or len({k for k,_ in sample})>=30:
            return dict(learning(sample,technical),scope=name)
    return dict(learning([],technical),scope="insufficient")


def external_traps(ctx, walls, btc):
    flags = list(ctx.get("traps", []))
    for side in ("bid", "ask"):
        if walls.get(side + "_spoof_pulled"):
            flags.append(side.upper() + "_SPOOF")
    if getattr(btc, "shock_state", None) in ("dump_shock", "pump_shock"):
        flags.append("BTC_SHOCK")
    return dict(ctx, traps=list(dict.fromkeys(flags)))
