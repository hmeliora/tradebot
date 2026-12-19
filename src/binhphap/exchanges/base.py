"""Abstract exchange adapter contract (CEX via CCXT and future Perp DEX plugins like Hyperliquid)."""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import List, Optional

from binhphap.core.domain import (
    Candle,
    FundingSnapshot,
    MarketTicker,
    OrderBookSnapshot,
)
from binhphap.core.enums import MarketType


class ExchangeAdapter(ABC):
    @property
    @abstractmethod
    def exchange_id(self) -> str:
        """Canonical exchange identifier."""

    @abstractmethod
    async def fetch_ticker(self, symbol: str, market_type: MarketType) -> Optional[MarketTicker]:
        """Fetch latest ticker with 24h USD volume."""

    @abstractmethod
    async def fetch_orderbook(
        self, symbol: str, market_type: MarketType, depth: int = 20
    ) -> Optional[OrderBookSnapshot]:
        """Fetch L2 orderbook snapshot."""

    @abstractmethod
    async def fetch_funding(self, symbol: str) -> Optional[FundingSnapshot]:
        """Fetch current funding rate, interval, next funding timestamp, and recent history."""

    @abstractmethod
    async def fetch_ohlcv(
        self, symbol: str, timeframe: str, limit: int = 300, market_type: MarketType = MarketType.FUTURES
    ) -> List[Candle]:
        """Fetch closed historical OHLCV candles."""

    @abstractmethod
    async def close(self) -> None:
        """Release underlying HTTP/WebSocket sessions cleanly."""
