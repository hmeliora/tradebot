"""Free derivatives orderflow intelligence: L2 Orderbook Imbalance (OBI), Binance OI, and Hyperliquid live stats."""

from __future__ import annotations

import logging
from typing import Dict, Optional

import httpx

from binhphap.core.domain import OrderBookSnapshot

logger = logging.getLogger("binhphap.exchanges.orderflow")


def compute_orderbook_imbalance(orderbook: OrderBookSnapshot, levels: int = 10) -> float:
    """Compute Orderbook Imbalance (OBI) in [-1.0, +1.0]: >0 indicates bid pressure, <0 ask pressure."""
    bid_usd = sum(lvl.price * lvl.amount for lvl in orderbook.bids[:levels])
    ask_usd = sum(lvl.price * lvl.amount for lvl in orderbook.asks[:levels])
    total = bid_usd + ask_usd
    if total <= 1e-9:
        return 0.0
    return round((bid_usd - ask_usd) / total, 4)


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
