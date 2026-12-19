"""V3.2 2-Stage Dynamic Universe Scanner (500+ pairs -> Hysteresis, Auto-Pin, Anti-Trash, Capped APR).

Stage 1 consumes ultra-light batch tickers & funding rates across all exchanges (1-2 API calls/venue)
to maintain dynamic Directional ($100M/$75M hysteresis) and Arbitrage ($25M real-venue futures,
capped APR ranking, anti-squeeze filter) baskets without exhausting L2 orderbook rate limits.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Dict, List, Optional, Set, Tuple

from binhphap.config.models import DynamicUniverseConfig
from binhphap.core.domain import DynamicUniverseSnapshot
from binhphap.core.enums import MarketType

STABLECOIN_BASES: Set[str] = {
    "USDT",
    "USDC",
    "FDUSD",
    "USDE",
    "BUSD",
    "DAI",
    "TUSD",
    "USDP",
    "PYUSD",
    "EUR",
    "EURC",
    "TRY",
    "BRL",
    "USTC",
    "USD1",
    "RLUSD",
}

LEVERAGED_SUFFIXES: Tuple[str, ...] = ("3L", "3S", "5L", "5S", "2L", "2S", "UP", "DOWN", "BULL", "BEAR")


@dataclass(frozen=True)
class Stage1VenueEntry:
    exchange: str
    symbol: str  # Canonical BASE/USDT
    market_type: MarketType
    last_price: float
    volume_24h_usd: float
    change_24h_pct: float = 0.0
    funding_rate: Optional[float] = None
    funding_interval_hours: int = 8


def canonicalize_usdt_symbol(raw_symbol: str) -> Optional[str]:
    """Normalize CCXT symbol variants ('SOL/USDT:USDT', 'SOL/USDC:USDC', 'SOLUSDT') to 'SOL/USDT'."""
    sym = raw_symbol.upper().strip()
    if ":" in sym:
        pair, settle = sym.split(":", 1)
        if settle not in ("USDT", "USDC"):
            return None
        sym = pair
    if "/" not in sym:
        if sym.endswith("USDT") and len(sym) > 4:
            sym = f"{sym[:-4]}/USDT"
        else:
            return None
    base, quote = sym.split("/", 1)
    if quote not in ("USDT", "USDC"):
        return None
    if not base or not base.isalnum():
        return None
    return f"{base}/USDT"


def is_trash_symbol(symbol: str) -> bool:
    """Reject stablecoins, fiat crosses, and leveraged tokens from Stage-1 universe."""
    if "/" not in symbol:
        return True
    base, quote = symbol.upper().split("/", 1)
    if quote != "USDT":
        return True
    if base in STABLECOIN_BASES:
        return True
    if len(base) >= 4 and any(base.endswith(suf) for suf in LEVERAGED_SUFFIXES):
        return True
    return False


class DynamicUniverseScanner:
    """Stateful Stage-1 funnel with Hysteresis ($100M/$75M), Auto-Pin, and Anti-Trash scoring."""

    def __init__(self, config: DynamicUniverseConfig) -> None:
        self._cfg = config
        self._dir_entered_at: Dict[str, datetime] = {}
        self._active_directional: List[str] = []
        self._last_snapshot: Optional[DynamicUniverseSnapshot] = None

    @property
    def last_snapshot(self) -> Optional[DynamicUniverseSnapshot]:
        return self._last_snapshot

    def select_universes(
        self,
        entries: List[Stage1VenueEntry],
        open_position_symbols: Optional[List[str]] = None,
        fallback_arb: Optional[List[str]] = None,
        fallback_dir: Optional[List[str]] = None,
        now: Optional[datetime] = None,
    ) -> DynamicUniverseSnapshot:
        """Select dynamic Arbitrage and Directional baskets from Stage-1 batch snapshots."""
        ts = now or datetime.now(timezone.utc)
        open_pins: Set[str] = {s.upper() for s in (open_position_symbols or []) if s}
        cfg_pins: Set[str] = {s.upper() for s in self._cfg.pinned_symbols if s}
        real_venues: Set[str] = {v.lower() for v in self._cfg.real_liquidity_venues}

        if not entries:
            arb_list = list(dict.fromkeys(list(open_pins) + list(fallback_arb or [])))
            dir_list = list(dict.fromkeys(list(open_pins) + list(cfg_pins) + list(fallback_dir or [])))
            snap = DynamicUniverseSnapshot(
                enabled=self._cfg.enabled,
                total_symbols_scanned=0,
                arbitrage_symbols=arb_list[: self._cfg.max_arbitrage_symbols],
                directional_symbols=dir_list[: self._cfg.max_directional_symbols],
                pinned_symbols=sorted(open_pins),
                filtered_trash_count=0,
                last_refreshed_at=ts,
                is_fallback_static=True,
            )
            self._last_snapshot = snap
            return snap

        by_symbol: Dict[str, List[Stage1VenueEntry]] = {}
        trash_symbols: Set[str] = set()
        for e in entries:
            sym = e.symbol.upper()
            if is_trash_symbol(sym) and sym not in open_pins:
                trash_symbols.add(sym)
                continue
            by_symbol.setdefault(sym, []).append(e)

        # --- 1. Directional Universe: Real-Venue Futures Vol Hysteresis ($100M in / $75M out) ---
        dir_candidates: List[Tuple[float, str]] = []
        retained_dir: Set[str] = set()
        prev_active_set = set(self._active_directional)

        for sym, sym_entries in by_symbol.items():
            real_fut_vols = [
                e.volume_24h_usd
                for e in sym_entries
                if e.market_type == MarketType.FUTURES and e.exchange.lower() in real_venues
            ]
            max_real_fut_vol = max(real_fut_vols) if real_fut_vols else 0.0
            max_abs_chg = max((abs(e.change_24h_pct) for e in sym_entries if e.market_type == MarketType.FUTURES), default=0.0)

            is_pinned = sym in open_pins or sym in cfg_pins
            if is_pinned:
                retained_dir.add(sym)
                self._dir_entered_at.setdefault(sym, ts)
                dir_candidates.append((max(max_real_fut_vol, 1e12 if sym in open_pins else 5e11), sym))
                continue

            if sym in prev_active_set:
                entered = self._dir_entered_at.get(sym, ts)
                held_minutes = (ts - entered).total_seconds() / 60.0
                if held_minutes < float(self._cfg.min_hold_minutes) or max_real_fut_vol >= self._cfg.directional_exit_volume_usd:
                    retained_dir.add(sym)
                    score = max_real_fut_vol * (1.0 + min(0.35, max_abs_chg / 40.0))
                    dir_candidates.append((score, sym))
            else:
                if max_real_fut_vol >= self._cfg.directional_entry_volume_usd:
                    retained_dir.add(sym)
                    self._dir_entered_at[sym] = ts
                    score = max_real_fut_vol * (1.0 + min(0.35, max_abs_chg / 40.0))
                    dir_candidates.append((score, sym))

        # Prune stale entry timestamps for symbols that exited directional hysteresis
        for old_sym in list(self._dir_entered_at.keys()):
            if old_sym not in retained_dir:
                self._dir_entered_at.pop(old_sym, None)

        dir_candidates.sort(key=lambda x: x[0], reverse=True)
        selected_dir = [sym for _, sym in dir_candidates[: self._cfg.max_directional_symbols]]
        # Ensure all open positions are always present even if they exceeded max_directional_symbols
        for pin in sorted(open_pins):
            if pin not in selected_dir:
                selected_dir.insert(0, pin)
        self._active_directional = list(selected_dir)

        # --- 2. Arbitrage Universe: Anti-Trash + Real Liquidity + Capped APR Ranking ---
        arb_candidates: List[Tuple[float, str]] = []
        for sym, sym_entries in by_symbol.items():
            is_open_pin = sym in open_pins
            fut_entries = [e for e in sym_entries if e.market_type == MarketType.FUTURES and e.last_price > 0.0]
            spot_entries = [e for e in sym_entries if e.market_type == MarketType.SPOT and e.last_price > 0.0]

            if not fut_entries:
                if is_open_pin:
                    arb_candidates.append((1e9, sym))
                continue

            # Require cross-venue presence OR spot+futures pair on real venues
            unique_exchanges = {e.exchange.lower() for e in sym_entries}
            if len(unique_exchanges) < 2 and not (spot_entries and fut_entries) and not is_open_pin:
                continue

            # Anti-wash-volume: enforce real liquidity on Tier-1 venues (Binance/Bybit/OKX)
            real_fut_vols = [e.volume_24h_usd for e in fut_entries if e.exchange.lower() in real_venues]
            real_fut_vol = max(real_fut_vols) if real_fut_vols else 0.0
            if real_fut_vol < self._cfg.arbitrage_min_futures_volume_usd and not is_open_pin:
                trash_symbols.add(sym)
                continue

            # Anti-squeeze filter: exclude insane >35% 24h pumps/dumps from Arb funding carry
            max_abs_chg = max((abs(e.change_24h_pct) for e in fut_entries), default=0.0)
            if max_abs_chg > self._cfg.max_24h_abs_change_pct_for_arb and not is_open_pin:
                trash_symbols.add(sym)
                continue

            # Compute capped APR & raw ticker spread penalty
            aprs: List[float] = []
            for fe in fut_entries:
                if fe.funding_rate is not None:
                    periods_day = 24.0 / max(1, fe.funding_interval_hours)
                    aprs.append(abs(fe.funding_rate) * periods_day * 365.0 * 100.0)
            max_abs_apr = max(aprs) if aprs else 0.0
            capped_apr = min(max_abs_apr, self._cfg.apr_ranking_cap_pct)

            prices = [e.last_price for e in fut_entries + spot_entries if e.last_price > 0.0]
            max_spread_pct = 0.0
            if len(prices) >= 2:
                p_min = min(prices)
                p_max = max(prices)
                if p_min > 0.0:
                    max_spread_pct = ((p_max - p_min) / p_min) * 100.0

            # Penalize anomalous >3% spreads strongly (potential wallet lock / short squeeze trap)
            if max_spread_pct > 3.0:
                anomaly_mult = max(0.15, 1.0 - (max_spread_pct - 3.0) * 0.45)
                score = (capped_apr * math.log10(max(real_fut_vol, 10.0))) * anomaly_mult
            else:
                healthy_spread_bonus = min(2.5, max(0.0, max_spread_pct - 0.15)) * 25.0
                score = (capped_apr + healthy_spread_bonus) * math.log10(max(real_fut_vol, 10.0))

            if is_open_pin:
                score += 1e7
            arb_candidates.append((score, sym))

        arb_candidates.sort(key=lambda x: x[0], reverse=True)
        selected_arb = [sym for _, sym in arb_candidates[: self._cfg.max_arbitrage_symbols]]
        for pin in sorted(open_pins):
            if pin not in selected_arb:
                selected_arb.insert(0, pin)

        if not selected_arb and fallback_arb:
            selected_arb = list(fallback_arb)[: self._cfg.max_arbitrage_symbols]
        if not selected_dir and fallback_dir:
            selected_dir = list(fallback_dir)[: self._cfg.max_directional_symbols]

        snap = DynamicUniverseSnapshot(
            enabled=self._cfg.enabled,
            total_symbols_scanned=len(by_symbol) + len(trash_symbols),
            arbitrage_symbols=selected_arb,
            directional_symbols=selected_dir,
            pinned_symbols=sorted(open_pins),
            filtered_trash_count=len(trash_symbols),
            last_refreshed_at=ts,
            is_fallback_static=False,
        )
        self._last_snapshot = snap
        return snap
