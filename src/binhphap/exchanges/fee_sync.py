"""Exchange Trading Fee Auto-Syncer with strict MEXC API Fee Floor Guard and outlier protection."""

from __future__ import annotations

import logging
import math
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Dict, Optional, Tuple

from binhphap.config.models import ExchangeFeeConfig
from binhphap.config.settings import AppConfig
from binhphap.core.domain import AuditLogEntry
from binhphap.core.enums import MarketType
from binhphap.exchanges.ccxt_adapter import CCXTExchangeAdapter
from binhphap.storage.repository import StorageRepository

logger = logging.getLogger("binhphap.exchanges.fee_sync")


@dataclass
class FeeSyncRecord:
    exchange: str
    source: str  # CONFIG_YAML | PUBLIC_GUARDED | ACCOUNT_LIVE
    synced_at: Optional[str] = None
    note: str = "Loaded from config/exchanges.yaml"


def _is_valid_fee(value: object) -> bool:
    if value is None:
        return False
    try:
        num = float(value)
    except (TypeError, ValueError):
        return False
    if math.isnan(num) or math.isinf(num):
        return False
    # Allow slight negative VIP maker rebates (-0.05%) up to 1.0% max sanity cap
    return -0.0005 <= num <= 0.01


def apply_fee_update_safely(
    fee_cfg: ExchangeFeeConfig,
    market_type: MarketType,
    fetched_maker: Optional[float],
    fetched_taker: Optional[float],
    is_private_account: bool,
    floor_futures_maker: float,
    floor_futures_taker: float,
) -> Tuple[bool, str]:
    """Apply validated fee updates while enforcing conservative floor guards (e.g. MEXC Futures API 0.06%/0.08%)."""
    if not (_is_valid_fee(fetched_maker) and _is_valid_fee(fetched_taker)):
        return False, "Ignored invalid/out-of-range fee response"

    new_maker = float(fetched_maker)  # type: ignore[arg-type]
    new_taker = float(fetched_taker)  # type: ignore[arg-type]

    if market_type == MarketType.SPOT:
        fee_cfg.spot_maker_fee = new_maker
        fee_cfg.spot_taker_fee = new_taker
        return True, f"Spot synced ({new_maker * 100:.4f}% / {new_taker * 100:.4f}%)"

    # Futures fee floor guard: never allow public metadata (often stale 0% web promo) to override MEXC API floor
    if fee_cfg.enforce_futures_fee_floor and not is_private_account:
        guarded_maker = max(new_maker, floor_futures_maker)
        guarded_taker = max(new_taker, floor_futures_taker)
        was_clamped = guarded_maker > new_maker or guarded_taker > new_taker
        fee_cfg.futures_maker_fee = guarded_maker
        fee_cfg.futures_taker_fee = guarded_taker
        if was_clamped:
            return (
                True,
                f"Futures clamped to safe API floor ({guarded_maker * 100:.3f}% / {guarded_taker * 100:.3f}%)",
            )
        return True, f"Futures public synced ({guarded_maker * 100:.3f}% / {guarded_taker * 100:.3f}%)"

    # Even for private API, protect MEXC Futures if exchange returns 0.0 due to web-promo field bleed
    if fee_cfg.enforce_futures_fee_floor and is_private_account and new_maker == 0.0 and new_taker <= 0.0002:
        fee_cfg.futures_maker_fee = max(new_maker, floor_futures_maker)
        fee_cfg.futures_taker_fee = max(new_taker, floor_futures_taker)
        return True, "Private response returned web-promo fee; kept safe MEXC API floor (0.06%/0.08%)"

    fee_cfg.futures_maker_fee = new_maker
    fee_cfg.futures_taker_fee = new_taker
    return True, f"Futures account synced ({new_maker * 100:.4f}% / {new_taker * 100:.4f}%)"


class FeeSyncService:
    """Periodically syncs real exchange trading fees (Account VIP tier when API keys exist, guarded public otherwise)."""

    def __init__(
        self,
        config: AppConfig,
        adapters: Dict[str, object],
        repo: StorageRepository,
    ) -> None:
        self._config = config
        self._adapters = adapters
        self._repo = repo
        # Snapshot initial YAML config floors so floor guard stays anchored to verified truth
        self._floors: Dict[str, Tuple[float, float]] = {
            name: (cfg.futures_maker_fee, cfg.futures_taker_fee)
            for name, cfg in config.exchanges.exchanges.items()
        }
        self._records: Dict[str, FeeSyncRecord] = {
            name: FeeSyncRecord(exchange=name, source="CONFIG_YAML")
            for name in config.exchanges.exchanges
        }

    @property
    def status_map(self) -> Dict[str, Dict[str, Optional[str]]]:
        return {
            name: {
                "source": rec.source,
                "synced_at": rec.synced_at,
                "note": rec.note,
            }
            for name, rec in self._records.items()
        }

    async def sync_all(self) -> Dict[str, Dict[str, Optional[str]]]:
        """Attempt live fee sync across all enabled exchanges without blocking or crashing on offline errors."""
        now_iso = datetime.now(timezone.utc).isoformat()
        for name, fee_cfg in self._config.exchanges.exchanges.items():
            if not fee_cfg.enabled:
                continue
            adapter = self._adapters.get(name)
            if not isinstance(adapter, CCXTExchangeAdapter):
                continue
            await self._sync_exchange(name, fee_cfg, adapter, now_iso)
        return self.status_map

    async def _sync_exchange(
        self,
        name: str,
        fee_cfg: ExchangeFeeConfig,
        adapter: CCXTExchangeAdapter,
        now_iso: str,
    ) -> None:
        floor_maker, floor_taker = self._floors.get(name, (fee_cfg.futures_maker_fee, fee_cfg.futures_taker_fee))
        is_private = adapter.has_credentials
        notes = []
        updated_any = False

        for mtype in (MarketType.SPOT, MarketType.FUTURES):
            if mtype == MarketType.SPOT and not fee_cfg.supports_spot:
                continue
            if mtype == MarketType.FUTURES and not fee_cfg.supports_futures:
                continue

            maker, taker, used_private = await self._fetch_market_fee(adapter, mtype, is_private)
            if maker is None or taker is None:
                continue
            ok, note = apply_fee_update_safely(
                fee_cfg=fee_cfg,
                market_type=mtype,
                fetched_maker=maker,
                fetched_taker=taker,
                is_private_account=used_private,
                floor_futures_maker=floor_maker,
                floor_futures_taker=floor_taker,
            )
            if ok:
                updated_any = True
                notes.append(note)

        if updated_any:
            src = "ACCOUNT_LIVE" if is_private else "PUBLIC_GUARDED"
            self._records[name] = FeeSyncRecord(
                exchange=name,
                source=src,
                synced_at=now_iso,
                note="; ".join(notes),
            )
            self._repo.add_audit_log(
                AuditLogEntry(
                    level="INFO",
                    component="fee_sync",
                    event_type="FEE_SYNCED",
                    message=f"{name.upper()} [{src}]: {'; '.join(notes)}",
                )
            )
        else:
            prev = self._records[name]
            self._records[name] = FeeSyncRecord(
                exchange=name,
                source=prev.source,
                synced_at=prev.synced_at,
                note="Kept config/exchanges.yaml (exchange fee API unreachable or offline)",
            )

    @staticmethod
    async def _fetch_market_fee(
        adapter: CCXTExchangeAdapter,
        market_type: MarketType,
        has_credentials: bool,
    ) -> Tuple[Optional[float], Optional[float], bool]:
        client = adapter._get_client(market_type)
        ref_symbol = "BTC/USDT:USDT" if market_type == MarketType.FUTURES else "BTC/USDT"
        try:
            if has_credentials and client.has.get("fetchTradingFee"):
                raw = await client.fetch_trading_fee(ref_symbol)
                return raw.get("maker"), raw.get("taker"), True
            if has_credentials and client.has.get("fetchTradingFees"):
                all_fees = await client.fetch_trading_fees()
                entry = all_fees.get(ref_symbol) or all_fees.get("BTC/USDT")
                if isinstance(entry, dict):
                    return entry.get("maker"), entry.get("taker"), True
        except Exception as exc:
            logger.debug("Private fee fetch fallback [%s %s]: %s", adapter.exchange_id, market_type.value, exc)

        # Fallback: public load_markets metadata (strictly guarded by floor rules downstream)
        try:
            markets = await client.load_markets()
            meta = markets.get(ref_symbol) or markets.get("BTC/USDT")
            if isinstance(meta, dict):
                return meta.get("maker"), meta.get("taker"), False
        except Exception as exc:
            logger.debug("Public fee metadata unavailable [%s %s]: %s", adapter.exchange_id, market_type.value, exc)
        return None, None, False
