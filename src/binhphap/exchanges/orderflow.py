"""Free derivatives orderflow intelligence: L2 Clustered Liquidity Walls, Anti-Spoof Persistence, OBI, Binance OI, and Hyperliquid pulse."""

from __future__ import annotations

import logging
import time
from typing import Any, Dict, List, Optional, Tuple

import httpx

from binhphap.core.domain import OrderBookLevel, OrderBookSnapshot

logger = logging.getLogger("binhphap.exchanges.orderflow")


def compute_orderbook_imbalance(orderbook: OrderBookSnapshot, levels: int = 10) -> float:
    """Compute Orderbook Imbalance (OBI) in [-1.0, +1.0]: >0 indicates bid pressure, <0 ask pressure."""
    bid_usd = sum(lvl.price * lvl.amount for lvl in orderbook.bids[:levels])
    ask_usd = sum(lvl.price * lvl.amount for lvl in orderbook.asks[:levels])
    total = bid_usd + ask_usd
    if total <= 1e-9:
        return 0.0
    return round((bid_usd - ask_usd) / total, 4)


def l2_zone_step_pct(symbol: str) -> float:
    """Adaptive liquidity clustering zone width (% of price) scaled by market liquidity."""
    sym = str(symbol or "").upper().strip()
    if sym in ("BTC/USDT", "ETH/USDT"):
        return 0.0004  # 4 bps (~$38 bucket on BTC)
    if sym in ("SOL/USDT", "XRP/USDT", "BNB/USDT", "DOGE/USDT", "SUI/USDT", "AVAX/USDT", "LINK/USDT", "LTC/USDT"):
        return 0.0006  # 6 bps
    return 0.0010  # 10 bps on thinner alts / meme coins


def cluster_l2_liquidity_zones(
    orderbook: OrderBookSnapshot,
    max_dist_pct: float = 0.0065,
) -> Dict[str, Any]:
    """Aggregate deep L2 orderbook ticks (depth=50..100) into institutional price zones within ±0.65% of mid."""
    mid = orderbook.mid_price
    if mid <= 0.0 or not orderbook.bids or not orderbook.asks:
        return {
            "exchange": orderbook.exchange,
            "mid_price": mid,
            "spread_bps": 0.0,
            "obi": 0.0,
            "obi_near": 0.0,
            "bid_depth_usd": 0.0,
            "ask_depth_usd": 0.0,
            "bid_avg_usd": 0.0,
            "ask_avg_usd": 0.0,
            "coverage_pct": 0.0,
            "bid_wall": None,
            "ask_wall": None,
            "bid_walls": [],
            "ask_walls": [],
            "top_bids": [],
            "top_asks": [],
        }

    spread_bps = ((orderbook.best_ask - orderbook.best_bid) / mid * 10_000.0) if orderbook.best_ask >= orderbook.best_bid else 0.0
    step_pct = l2_zone_step_pct(orderbook.symbol)
    step_px = max(1e-12, mid * step_pct)

    def _cluster_side(levels: List[OrderBookLevel], is_bid: bool) -> Tuple[List[Dict[str, Any]], float, float, float]:
        in_range: List[OrderBookLevel] = [
            lv
            for lv in levels
            if lv.price > 0.0 and lv.amount > 0.0 and abs(lv.price - mid) / mid <= max_dist_pct
        ]
        # Fallback to available levels if spread/book sits slightly outside max_dist_pct
        if not in_range:
            in_range = [lv for lv in levels[:25] if lv.price > 0.0 and lv.amount > 0.0]
        if not in_range:
            return [], 0.0, 0.0, 0.0

        buckets: Dict[int, Dict[str, float]] = {}
        total_usd = 0.0
        near_usd = 0.0
        max_cov = 0.0
        for lv in in_range:
            usd = lv.price * lv.amount
            total_usd += usd
            dist = abs(lv.price - mid) / mid
            if dist <= 0.0015:
                near_usd += usd
            if dist > max_cov:
                max_cov = dist
            b_idx = int(lv.price / step_px)
            b = buckets.get(b_idx)
            if b is None:
                buckets[b_idx] = {
                    "usd": usd,
                    "wpx": lv.price * usd,
                    "min_px": lv.price,
                    "max_px": lv.price,
                    "cnt": 1.0,
                }
            else:
                b["usd"] += usd
                b["wpx"] += lv.price * usd
                b["min_px"] = min(b["min_px"], lv.price)
                b["max_px"] = max(b["max_px"], lv.price)
                b["cnt"] += 1.0

        zones: List[Dict[str, Any]] = []
        avg_zone_usd = total_usd / max(1, len(buckets))
        for b in buckets.values():
            z_usd = b["usd"]
            center_px = b["wpx"] / max(1e-12, z_usd)
            signed_dist_pct = ((center_px - mid) / mid) * 100.0
            ratio = z_usd / max(1.0, avg_zone_usd)
            zones.append(
                {
                    "price": center_px,
                    "zone_low": b["min_px"],
                    "zone_high": b["max_px"],
                    "usd": round(z_usd, 0),
                    "dist_pct": round(signed_dist_pct, 3),
                    "ratio": round(ratio, 2),
                    "levels_count": int(b["cnt"]),
                    "side": "BID" if is_bid else "ASK",
                }
            )
        zones.sort(key=lambda z: z["usd"], reverse=True)
        return zones, total_usd, near_usd, max_cov * 100.0

    bid_zones, bid_total, bid_near, bid_cov = _cluster_side(orderbook.bids, is_bid=True)
    ask_zones, ask_total, ask_near, ask_cov = _cluster_side(orderbook.asks, is_bid=False)

    tot_depth = bid_total + ask_total
    obi = ((bid_total - ask_total) / tot_depth) if tot_depth > 1e-9 else 0.0
    tot_near = bid_near + ask_near
    obi_near = ((bid_near - ask_near) / tot_near) if tot_near > 1e-9 else 0.0

    bid_avg = (bid_total / len(bid_zones)) if bid_zones else 0.0
    ask_avg = (ask_total / len(ask_zones)) if ask_zones else 0.0

    top_bids = [
        {"price": lv.price, "usd": round(lv.price * lv.amount, 0)}
        for lv in orderbook.bids[:6]
        if lv.price > 0.0 and lv.amount > 0.0
    ]
    top_asks = [
        {"price": lv.price, "usd": round(lv.price * lv.amount, 0)}
        for lv in orderbook.asks[:6]
        if lv.price > 0.0 and lv.amount > 0.0
    ]

    return {
        "exchange": orderbook.exchange,
        "mid_price": mid,
        "spread_bps": round(spread_bps, 2),
        "obi": round(obi, 4),
        "obi_near": round(obi_near, 4),
        "bid_depth_usd": round(bid_total, 0),
        "ask_depth_usd": round(ask_total, 0),
        "bid_avg_usd": round(bid_avg, 1),
        "ask_avg_usd": round(ask_avg, 1),
        "coverage_pct": round(max(bid_cov, ask_cov), 2),
        "zone_step_bps": round(step_pct * 10_000.0, 1),
        "bid_wall": bid_zones[0] if bid_zones else None,
        "ask_wall": ask_zones[0] if ask_zones else None,
        "bid_walls": bid_zones[:2],
        "ask_walls": ask_zones[:2],
        "top_bids": top_bids,
        "top_asks": top_asks,
    }


class L2WallTracker:
    """Stateful Anti-Spoofing Wall Persistence & Spoof-Pull Detector across live L2 snapshots."""

    def __init__(self, max_keys: int = 256) -> None:
        self._max_keys = max(32, max_keys)
        self._walls: Dict[Tuple[str, str, str], Dict[str, Any]] = {}
        self._spoof_alerts: Dict[Tuple[str, str, str], Dict[str, Any]] = {}

    def update(
        self,
        exchange: str,
        symbol: str,
        clustered: Dict[str, Any],
        now_mono: Optional[float] = None,
    ) -> Dict[str, Any]:
        """Enrich clustered L2 walls with live wall age (seconds), reloading/real status, and spoof-pull flags."""
        now = time.monotonic() if now_mono is None else float(now_mono)
        ex = str(exchange or "mexc").lower().strip()
        sym = str(symbol or "").upper().strip()
        mid = float(clustered.get("mid_price") or 0.0)
        if mid <= 0.0:
            return clustered

        if len(self._walls) > self._max_keys:
            self._walls.clear()
            self._spoof_alerts.clear()

        out = dict(clustered)
        spoof_flags = {"BID": False, "ASK": False}
        active_spoof_msgs: List[str] = []

        for side_key, field_name in (("BID", "bid_wall"), ("ASK", "ask_wall")):
            wall = out.get(field_name)
            state_key = (ex, sym, side_key)
            prev = self._walls.get(state_key)

            # Check if a previously strong wall vanished without price crossing it (Spoof Pull!)
            if prev is not None:
                prev_age = max(0.0, now - float(prev["first_seen"]))
                prev_px = float(prev["price"])
                prev_peak = float(prev["peak_usd"])
                prev_ratio = float(prev["ratio"])
                crossed = (mid <= prev_px) if side_key == "BID" else (mid >= prev_px)
                same_zone = (
                    isinstance(wall, dict)
                    and abs(float(wall["price"]) - prev_px) / mid <= 0.0012
                )
                cur_usd = float(wall["usd"]) if same_zone and isinstance(wall, dict) else 0.0
                pulled_significantly = (not same_zone) or (cur_usd < prev_peak * 0.35)

                if (
                    pulled_significantly
                    and not crossed
                    and prev_peak >= 50_000.0
                    and prev_ratio >= 2.2
                    and prev_age <= 25.0
                ):
                    self._spoof_alerts[state_key] = {
                        "detected_at": now,
                        "side": side_key,
                        "price": prev_px,
                        "usd": round(prev_peak, 0),
                        "age_before_pull_sec": round(prev_age, 1),
                    }

            if isinstance(wall, dict) and float(wall.get("usd") or 0.0) > 0.0:
                w_copy = dict(wall)
                w_px = float(w_copy["price"])
                w_usd = float(w_copy["usd"])
                w_ratio = float(w_copy.get("ratio") or 1.0)
                same_zone = prev is not None and abs(w_px - float(prev["price"])) / mid <= 0.0012
                if same_zone and prev is not None:
                    first_seen = float(prev["first_seen"])
                    initial_usd = float(prev["initial_usd"])
                    peak_usd = max(float(prev["peak_usd"]), w_usd)
                    seen_cnt = int(prev["seen_count"]) + 1
                else:
                    first_seen = now
                    initial_usd = w_usd
                    peak_usd = w_usd
                    seen_cnt = 1

                age_sec = max(0, int(round(now - first_seen)))
                self._walls[state_key] = {
                    "price": w_px,
                    "usd": w_usd,
                    "initial_usd": initial_usd,
                    "peak_usd": peak_usd,
                    "ratio": w_ratio,
                    "first_seen": first_seen,
                    "seen_count": seen_cnt,
                }

                if age_sec >= 8 and w_usd >= initial_usd * 1.15 and w_ratio >= 1.8:
                    status = "RELOADING"
                    status_vi = f"🧊 Bồi {age_sec}s"
                elif age_sec >= 15 and w_ratio >= 1.8:
                    status = "REAL"
                    status_vi = f"🛡 Bền {age_sec}s"
                elif w_ratio >= 1.8:
                    status = "NEW"
                    status_vi = f"⏳ Mới {age_sec}s"
                else:
                    status = "THIN"
                    status_vi = f"Mỏng {age_sec}s"

                w_copy["age_sec"] = age_sec
                w_copy["status"] = status
                w_copy["status_vi"] = status_vi
                out[field_name] = w_copy
                # Sync enriched primary wall back into bid_walls[0] / ask_walls[0]
                list_field = "bid_walls" if side_key == "BID" else "ask_walls"
                w_list = list(out.get(list_field) or [])
                if w_list:
                    w_list[0] = w_copy
                    out[list_field] = w_list
            else:
                self._walls.pop(state_key, None)

            # Check active spoof alert (valid 45s)
            sp = self._spoof_alerts.get(state_key)
            if sp is not None:
                sp_age = now - float(sp["detected_at"])
                if sp_age <= 45.0:
                    spoof_flags[side_key] = True
                    side_vi = "MUA" if side_key == "BID" else "BÁN"
                    active_spoof_msgs.append(
                        f"👻 Rút tường {side_vi} ${float(sp['usd'])/1000.0:.0f}K @ {sp['price']:g} (sau {sp['age_before_pull_sec']:.0f}s)"
                    )
                else:
                    self._spoof_alerts.pop(state_key, None)

        out["bid_spoof_pulled"] = spoof_flags["BID"]
        out["ask_spoof_pulled"] = spoof_flags["ASK"]
        out["spoof_alert_vi"] = " · ".join(active_spoof_msgs) if active_spoof_msgs else ""
        return out


async def fetch_public_open_interest_usd(symbol: str, last_price: float) -> Optional[float]:
    """Fetch free Binance Futures Open Interest (USD) with short fail-safe timeout."""
    clean_sym = symbol.replace("/", "").replace(":USDT", "")
    url = f"https://fapi.binance.com/fapi/v1/openInterest?symbol={clean_sym}"
    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(3.0)) as client:
            resp = await client.get(url)
            resp.raise_for_status()
            oi_contracts = float(resp.json().get("openInterest") or 0.0)
            return round(oi_contracts * last_price, 2) if (oi_contracts > 0 and last_price > 0) else None
    except Exception as exc:
        logger.debug("Public OI fetch skipped [%s]: %s", symbol, exc)
        return None


async def fetch_hyperliquid_market_pulse(base_coin: str) -> Dict[str, Optional[float]]:
    """Query free Hyperliquid public info API for live on-chain OI and 1h funding rate."""
    coin = base_coin.split("/")[0].upper()
    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(3.5)) as client:
            resp = await client.post(
                "https://api.hyperliquid.xyz/info",
                json={"type": "metaAndAssetCtxs"},
            )
            resp.raise_for_status()
            payload = resp.json()
            if not isinstance(payload, list) or len(payload) < 2:
                return {"open_interest_usd": None, "funding_1h_pct": None}
            universe = payload[0].get("universe", [])
            ctxs = payload[1]
            for idx, meta in enumerate(universe):
                if str(meta.get("name", "")).upper() == coin and idx < len(ctxs):
                    ctx = ctxs[idx]
                    oi_base = float(ctx.get("openInterest") or 0.0)
                    mark_px = float(ctx.get("markPx") or 0.0)
                    funding = float(ctx.get("funding") or 0.0)
                    return {
                        "open_interest_usd": round(oi_base * mark_px, 2),
                        "funding_1h_pct": round(funding * 100.0, 5),
                    }
    except Exception as exc:
        logger.debug("Hyperliquid pulse unavailable [%s]: %s", coin, exc)
    return {"open_interest_usd": None, "funding_1h_pct": None}
