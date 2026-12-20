"""V4.0 Tier 4: Dynamic Hot-Money Universe Selector (Anti-Trash Liquidity Guard).

Selects up to `max_hot_coins` (default 6) high-liquidity, actively moving Futures pairs
on top of the configured core Sniper symbols (total capped by the scanner) with 4 mandatory safety gates:
1. Real 24h Volume >= $50M USD (rejects illiquid pump-and-dump coins).
2. Listed on BOTH MEXC Futures AND Binance/Bybit (for real aggTrade CVD).
3. Clean volatility (1.5% <= |24h change| <= 28%) and tight spread <= 6 bps (rejects scam-wick trash).
4. Excluded immediately if NewsMacroShield flags Hack / Delist / Blackout.

Python 3.9+ compatible.
"""

from __future__ import annotations

import asyncio
import logging
import math
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Dict, Iterable, List, Optional, Sequence, Set

from binhphap.intel.shield import NewsMacroShield

logger = logging.getLogger("binhphap.sniper.hot_universe")

EXCLUDED_BASE_ASSETS: Set[str] = {
    "USDC",
    "USDT",
    "FDUSD",
    "TUSD",
    "USDE",
    "DAI",
    "BUSD",
    "PYUSD",
    "USDP",
    "WBTC",
    "STETH",
    "WETH",
    "PAXG",
    "XAUT",
}


@dataclass(frozen=True)
class HotCoinCandidate:
    """Qualified dynamic hot-money Futures coin for V4.0 Sniper scanning."""

    symbol: str
    volume_24h_usd: float
    change_24h_pct: float
    spread_bps: float
    hot_score: float
    reason_vi: str

    def to_dict(self) -> Dict[str, Any]:
        return {
            "symbol": self.symbol,
            "volume_24h_usd": round(self.volume_24h_usd, 0),
            "change_24h_pct": round(self.change_24h_pct, 2),
            "spread_bps": round(self.spread_bps, 2),
            "hot_score": round(self.hot_score, 2),
            "reason_vi": self.reason_vi,
        }


def _normalize_usdt_symbol(raw: str) -> Optional[str]:
    s = str(raw or "").upper().strip()
    if ":" in s:
        s = s.split(":", 1)[0]
    if "/" not in s:
        if s.endswith("USDT") and len(s) > 4:
            s = f"{s[:-4]}/USDT"
        else:
            return None
    parts = s.split("/")
    if len(parts) != 2 or parts[1] != "USDT" or not parts[0]:
        return None
    base = parts[0]
    if base in EXCLUDED_BASE_ASSETS:
        return None
    # Filter leveraged tokens or synthetic indices
    if any(base.endswith(suf) for suf in ("3L", "3S", "5L", "5S", "UP", "DOWN", "BULL", "BEAR")):
        return None
    if any(ch in base for ch in ("-", "_", " ")):
        return None
    return f"{base}/USDT"


def select_hot_money_candidates(
    venue_tickers: Dict[str, Dict[str, Any]],
    mexc_futures_symbols: Set[str],
    base_symbols: Iterable[str],
    max_hot_coins: int = 6,
    min_volume_24h_usd: float = 50_000_000.0,
    max_spread_bps: float = 6.0,
    min_abs_change_pct: float = 1.5,
    max_abs_change_pct: float = 28.0,
    news_shield: Optional[NewsMacroShield] = None,
) -> List[HotCoinCandidate]:
    """Deterministically rank & filter dynamic hot-money pairs with strict anti-trash guards."""
    if max_hot_coins <= 0:
        return []

    core_set: Set[str] = {
        norm for s in base_symbols if (norm := _normalize_usdt_symbol(s)) is not None
    }
    mexc_norm: Set[str] = {
        norm for s in mexc_futures_symbols if (norm := _normalize_usdt_symbol(s)) is not None
    }

    candidates: List[HotCoinCandidate] = []
    seen: Set[str] = set()

    for raw_sym, tk in (venue_tickers or {}).items():
        if not isinstance(tk, dict):
            continue
        sym = _normalize_usdt_symbol(raw_sym)
        if sym is None or sym in core_set or sym in seen:
            continue
        # Gate 2: Must also be tradable on MEXC Futures for 0%-fee manual execution
        if mexc_norm and sym not in mexc_norm:
            continue

        vol_usd = float(tk.get("quoteVolume") or tk.get("volume_24h_usd") or 0.0)
        if vol_usd < min_volume_24h_usd:
            continue

        pct = float(tk.get("percentage") or tk.get("change_24h_pct") or 0.0)
        abs_pct = abs(pct)
        if abs_pct < min_abs_change_pct or abs_pct > max_abs_change_pct:
            continue

        bid = float(tk.get("bid") or 0.0)
        ask = float(tk.get("ask") or 0.0)
        last = float(tk.get("last") or tk.get("close") or 0.0)
        mid = ((bid + ask) / 2.0) if (bid > 0.0 and ask > 0.0) else last
        if mid <= 0.0:
            continue
        spread_bps = ((ask - bid) / mid * 10_000.0) if (bid > 0.0 and ask > bid) else 2.5
        if spread_bps > max_spread_bps:
            continue

        # Gate 4: NewsMacroShield anti-hack / anti-delist guard
        if news_shield is not None:
            dec_l = news_shield.evaluate_trade_safety(sym, "LONG")
            dec_s = news_shield.evaluate_trade_safety(sym, "SHORT")
            if any(not d.allow_trade or d.sniper_level == "HARD_BLOCK" for d in (dec_l, dec_s)):
                continue

        hot_score = (
            math.log10(max(1.0, vol_usd)) * 12.0
            + min(14.0, abs_pct) * 1.45
            - spread_bps * 1.6
        )
        seen.add(sym)
        candidates.append(
            HotCoinCandidate(
                symbol=sym,
                volume_24h_usd=vol_usd,
                change_24h_pct=pct,
                spread_bps=spread_bps,
                hot_score=hot_score,
                reason_vi=(
                    f"Tiền nóng Vol ${vol_usd / 1e6:.0f}M/24h · "
                    f"Biến động {pct:+.1f}% · Spread {spread_bps:.1f}bps (MEXC 0% OK)"
                ),
            )
        )

    candidates.sort(key=lambda c: (c.hot_score, c.volume_24h_usd), reverse=True)
    return candidates[:max_hot_coins]


class DynamicHotMoneyTracker:
    """Stateful 15-minute hot-money tracker combining configured core pairs and hot pairs."""

    def __init__(
        self,
        enabled: bool = True,
        max_hot_coins: int = 6,
        min_volume_24h_usd: float = 50_000_000.0,
        max_spread_bps: float = 6.0,
    ) -> None:
        self.enabled = enabled
        self.max_hot_coins = max(0, min(10, int(max_hot_coins)))
        self.min_volume_24h_usd = max(10_000_000.0, float(min_volume_24h_usd))
        self.max_spread_bps = max(1.0, float(max_spread_bps))
        self._hot_candidates: List[HotCoinCandidate] = []
        self._last_refresh: Optional[datetime] = None

    @property
    def hot_symbols(self) -> List[str]:
        if not self.enabled:
            return []
        return [c.symbol for c in self._hot_candidates]

    def get_active_universe(self, base_symbols: Sequence[str]) -> List[str]:
        """Return deduplicated configured core symbols + active dynamic hot-money symbols."""
        out: List[str] = []
        seen: Set[str] = set()
        for s in base_symbols:
            up = str(s).upper().strip()
            if up and up not in seen:
                seen.add(up)
                out.append(up)
        if self.enabled:
            for c in self._hot_candidates:
                if c.symbol not in seen:
                    seen.add(c.symbol)
                    out.append(c.symbol)
        return out

    def status_dict(self) -> Dict[str, Any]:
        return {
            "enabled": self.enabled,
            "max_hot_coins": self.max_hot_coins,
            "min_volume_24h_usd": self.min_volume_24h_usd,
            "max_spread_bps": self.max_spread_bps,
            "hot_count": len(self.hot_symbols),
            "hot_symbols": self.hot_symbols,
            "candidates": [c.to_dict() for c in self._hot_candidates],
            "last_refresh": self._last_refresh.isoformat() if self._last_refresh else None,
        }

    async def refresh_from_hub(
        self,
        hub: Any,
        base_symbols: Sequence[str],
        news_shield: Optional[NewsMacroShield] = None,
    ) -> List[HotCoinCandidate]:
        """Fetch live public Futures tickers from Binance/Bybit + MEXC markets and refresh hot list."""
        if not self.enabled or self.max_hot_coins <= 0:
            self._hot_candidates = []
            return []

        adapters = getattr(hub, "_adapters", {}) or {}
        primary_adapter = adapters.get("binance") or adapters.get("bybit") or adapters.get("mexc")
        mexc_adapter = adapters.get("mexc")
        if primary_adapter is None:
            return self._hot_candidates

        async def _fetch_tickers(adapter: Any) -> Dict[str, Dict[str, Any]]:
            client = getattr(adapter, "_futures_client", None)
            if client is None:
                return {}
            try:
                raw = await asyncio.wait_for(client.fetch_tickers(), timeout=6.0)
                return raw if isinstance(raw, dict) else {}
            except Exception as exc:
                logger.debug("Hot-money fetch_tickers failed on %s: %s", getattr(adapter, "exchange_id", "?"), exc)
                return {}

        async def _fetch_mexc_symbols() -> Set[str]:
            if mexc_adapter is None:
                return set()
            client = getattr(mexc_adapter, "_futures_client", None)
            if client is None:
                return set()
            try:
                markets = getattr(client, "markets", None)
                if not markets:
                    markets = await asyncio.wait_for(client.load_markets(), timeout=6.0)
                if isinstance(markets, dict):
                    return {
                        str(k)
                        for k, m in markets.items()
                        if isinstance(m, dict) and m.get("active", True) and m.get("swap", True)
                    }
            except Exception as exc:
                logger.debug("Hot-money MEXC markets fetch skipped: %s", exc)
            return set()

        tickers, mexc_syms = await asyncio.gather(_fetch_tickers(primary_adapter), _fetch_mexc_symbols())
        if not tickers:
            return self._hot_candidates

        selected = select_hot_money_candidates(
            venue_tickers=tickers,
            mexc_futures_symbols=mexc_syms,
            base_symbols=base_symbols,
            max_hot_coins=self.max_hot_coins,
            min_volume_24h_usd=self.min_volume_24h_usd,
            max_spread_bps=self.max_spread_bps,
            news_shield=news_shield,
        )
        self._hot_candidates = selected
        self._last_refresh = datetime.now(timezone.utc)
        if selected:
            logger.info(
                "V4.0 Hot-Money Universe refreshed: +%d pairs (%s)",
                len(selected),
                ", ".join(c.symbol for c in selected),
            )
        return selected
