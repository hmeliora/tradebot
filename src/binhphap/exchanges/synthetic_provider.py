"""Deterministic synthetic market generator (explicitly flagged is_synthetic=True for offline/test use)."""

from __future__ import annotations

import hashlib
import math
from datetime import datetime, timedelta, timezone
from typing import Dict, List

from binhphap.core.domain import (
    Candle,
    FundingSnapshot,
    MarketTicker,
    MarketVenueSnapshot,
    OrderBookLevel,
    OrderBookSnapshot,
)
from binhphap.core.enums import MarketType

_BASE_PRICES: Dict[str, float] = {
    "BTC/USDT": 94200.0,
    "ETH/USDT": 3380.0,
    "SOL/USDT": 196.5,
    "DOGE/USDT": 0.342,
    "SUI/USDT": 4.25,
    "PEPE/USDT": 0.0000185,
    "WIF/USDT": 2.48,
    "ARB/USDT": 0.94,
    "OP/USDT": 2.12,
    "AVAX/USDT": 41.8,
    "LINK/USDT": 23.4,
    "NEAR/USDT": 5.85,
    "APT/USDT": 11.4,
    "XRP/USDT": 2.32,
}


def _stable_seed(key: str) -> int:
    digest = hashlib.sha256(key.encode("utf-8")).hexdigest()
    return int(digest[:8], 16)


def generate_synthetic_venue_snapshots(
    symbols: List[str],
    exchanges: List[str],
    now: datetime,
) -> Dict[str, List[MarketVenueSnapshot]]:
    """Build realistic multi-exchange Spot+Futures snapshots including normal, high-funding, and anomaly cases."""
    result: Dict[str, List[MarketVenueSnapshot]] = {}
    minute_bucket = int(now.timestamp() // 30)

    for idx, symbol in enumerate(symbols):
        base_price = _BASE_PRICES.get(symbol, 15.0 + idx * 3.5)
        wave = math.sin((minute_bucket + idx * 5) * 0.15) * 0.0025
        ref_price = base_price * (1.0 + wave)
        venues: List[MarketVenueSnapshot] = []

        for ex in exchanges:
            seed = _stable_seed(f"{symbol}:{ex}")
            ex_bias = ((seed % 19) - 9) * 0.00045
            # Create distinct realistic opportunities for demonstration & testing
            if symbol == "SOL/USDT" and ex == "bybit":
                fut_premium = 0.0018
                funding_rate = 0.00042  # 0.042% / 8h -> ~46% APR
                interval_h = 8
            elif symbol == "SUI/USDT" and ex == "binance":
                fut_premium = 0.0026
                funding_rate = 0.00055
                interval_h = 8
            elif symbol == "SUI/USDT" and ex == "mexc":
                fut_premium = -0.0012
                funding_rate = 0.00095  # Very high MEXC futures funding -> triggers Semi-Auto Web Alert
                interval_h = 8
            elif symbol == "WIF/USDT" and ex == "okx":
                fut_premium = 0.0042
                funding_rate = 0.00038
                interval_h = 4
            elif symbol == "WIF/USDT" and ex == "bybit":
                fut_premium = -0.0018
                funding_rate = 0.00005
                interval_h = 8
            elif symbol == "PEPE/USDT" and ex == "mexc":
                # Deliberate >5% anomaly showcase to demonstrate Layer 4 RED ALERT blocking auto-entry
                fut_premium = 0.064
                funding_rate = 0.0012
                interval_h = 8
            elif ex == "hyperliquid":
                # Hyperliquid Perp DEX settles funding every 1h
                fut_premium = 0.0029 if symbol in ("SOL/USDT", "WIF/USDT", "SUI/USDT") else ex_bias
                funding_rate = 0.000065 if symbol in ("SOL/USDT", "WIF/USDT") else 0.000025
                interval_h = 1
            else:
                fut_premium = ex_bias
                funding_rate = 0.00012 + ((seed % 7) * 0.00003)
                interval_h = 8

            vol_base = 12_000_000.0 + (seed % 90) * 1_500_000.0
            if symbol == "APT/USDT" and ex == "mexc":
                vol_base = 2_100_000.0  # Low volume showcase for Layer 1 filter

            # Spot snapshot (Hyperliquid is Perp-focused in this config)
            if ex != "hyperliquid":
                spot_mid = ref_price * (1.0 + (ex_bias * 0.35))
                spot_book = _make_orderbook(ex, symbol, MarketType.SPOT, spot_mid, depth_scale=1.0, now=now)
                venues.append(
                    MarketVenueSnapshot(
                        exchange=ex,
                        symbol=symbol,
                        market_type=MarketType.SPOT,
                        ticker=MarketTicker(
                            exchange=ex,
                            symbol=symbol,
                            market_type=MarketType.SPOT,
                            last_price=spot_mid,
                            bid=spot_book.best_bid,
                            ask=spot_book.best_ask,
                            volume_24h_usd=vol_base * 0.75,
                            timestamp=now,
                        ),
                        orderbook=spot_book,
                        funding=None,
                        is_synthetic=True,
                    )
                )

            # Futures snapshot
            fut_mid = ref_price * (1.0 + fut_premium)
            fut_book = _make_orderbook(ex, symbol, MarketType.FUTURES, fut_mid, depth_scale=1.6, now=now)
            hist_rates = [
                round(funding_rate * (0.85 + 0.05 * k), 6) for k in range(1, 6)
            ]
            venues.append(
                MarketVenueSnapshot(
                    exchange=ex,
                    symbol=symbol,
                    market_type=MarketType.FUTURES,
                    ticker=MarketTicker(
                        exchange=ex,
                        symbol=symbol,
                        market_type=MarketType.FUTURES,
                        last_price=fut_mid,
                        bid=fut_book.best_bid,
                        ask=fut_book.best_ask,
                        volume_24h_usd=vol_base,
                        timestamp=now,
                    ),
                    orderbook=fut_book,
                    funding=FundingSnapshot(
                        exchange=ex,
                        symbol=symbol,
                        funding_rate=funding_rate,
                        interval_hours=interval_h,
                        next_funding_time=None,
                        historical_rates=hist_rates,
                        timestamp=now,
                    ),
                    is_synthetic=True,
                )
            )
        result[symbol] = venues
    return result


def _make_orderbook(
    exchange: str,
    symbol: str,
    market_type: MarketType,
    mid: float,
    depth_scale: float,
    now: datetime,
) -> OrderBookSnapshot:
    half_spread = mid * 0.00025
    bids: List[OrderBookLevel] = []
    asks: List[OrderBookLevel] = []
    for i in range(12):
        step = mid * 0.00018 * i
        bid_p = max(1e-9, mid - half_spread - step)
        ask_p = mid + half_spread + step
        level_usd = (450.0 + i * 650.0) * depth_scale
        bids.append(OrderBookLevel(price=round(bid_p, 8), amount=round(level_usd / bid_p, 6)))
        asks.append(OrderBookLevel(price=round(ask_p, 8), amount=round(level_usd / ask_p, 6)))
    return OrderBookSnapshot(
        exchange=exchange,
        symbol=symbol,
        market_type=market_type,
        bids=bids,
        asks=asks,
        timestamp=now,
    )


def generate_synthetic_ohlcv(
    symbol: str,
    timeframe: str,
    limit: int = 500,
    end_time: datetime | None = None,
) -> List[Candle]:
    """Generate deterministic multi-regime OHLCV (trending + sideways phases) for offline backtests."""
    tf_minutes = {"5m": 5, "15m": 15, "1h": 60, "4h": 240}.get(timeframe, 15)
    anchor = (end_time or datetime.now(timezone.utc)).replace(second=0, microsecond=0)
    base_price = _BASE_PRICES.get(symbol, 100.0)
    seed = _stable_seed(f"ohlcv:{symbol}:{timeframe}")

    candles: List[Candle] = []
    price = base_price
    start = anchor - timedelta(minutes=tf_minutes * limit)
    scale = math.sqrt(tf_minutes / 15.0)

    for i in range(limit):
        ts = start + timedelta(minutes=tf_minutes * i)
        # Alternate between trending regimes and ranging regimes cleanly
        regime_phase = (i // 70) % 3
        pseudo = math.sin((i + (seed % 97)) * 0.37) + 0.5 * math.cos((i * 0.19) + (seed % 31))
        noise = math.sin((i * 1.73) + (seed % 53)) * 0.0022 * scale

        if regime_phase == 0:
            # Bull trend
            drift = 0.0014 * scale
        elif regime_phase == 1:
            # Sideways mean-reverting band
            drift = -0.0025 * math.sin(i * 0.28) * scale
        else:
            # Bear trend
            drift = -0.0013 * scale

        ret = drift + (pseudo * 0.0016 * scale) + noise
        open_p = price
        close_p = max(open_p * 0.5, open_p * (1.0 + ret))
        wick = abs(open_p * (0.0024 * scale + abs(noise)))
        high_p = max(open_p, close_p) + wick * (0.6 + 0.4 * abs(math.sin(i)))
        low_p = max(1e-9, min(open_p, close_p) - wick * (0.6 + 0.4 * abs(math.cos(i))))
        vol = (800_000.0 / max(1e-4, open_p)) * (1.0 + 0.7 * abs(pseudo)) * scale

        candles.append(
            Candle(
                timestamp=ts,
                open=round(open_p, 8),
                high=round(high_p, 8),
                low=round(low_p, 8),
                close=round(close_p, 8),
                volume=round(vol, 4),
            )
        )
        price = close_p

    return candles
