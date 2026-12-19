"""Production Live Execution Engine: Deterministic CLOID, ContractSize, Fill Polling, Rollback, ADL Reconcile & Dead-Man's Switch."""

from __future__ import annotations

import asyncio
import hashlib
import logging
import re
from typing import Dict, List, Optional, Protocol, Tuple

from binhphap.config.settings import AppConfig
from binhphap.core.domain import (
    ArbitrageOpportunity,
    AuditLogEntry,
    DirectionalSignal,
    PaperLeg,
    PaperPosition,
    TradeTicket,
    utc_now,
)
from binhphap.core.enums import (
    ExecutionMode,
    LegExecutionState,
    MarketType,
    OrderSide,
    OrderStatus,
    OrderType,
    PositionSide,
    PositionStatus,
)
from binhphap.defenses.legging_guard import (
    build_maker_taker_execution_plan,
    estimate_liquidation_price,
)
from binhphap.risk.manager import RiskManager
from binhphap.storage.repository import StorageRepository
from binhphap.strategies.arbitrage_v2 import SmartArbitrageV2Engine

logger = logging.getLogger("binhphap.execution.live")


def make_deterministic_cloid(
    ticket_id: str,
    role: str,
    side: str,
    attempt: int = 0,
) -> str:
    """Generate an idempotent <=28-char exchange-safe Client Order ID preventing retry double-fills."""
    clean_role = re.sub(r"[^a-z0-9]", "", role.lower())[:4] or "ord"
    seed = f"{ticket_id}|{clean_role}|{side.lower()}|{attempt}".encode("utf-8")
    digest = hashlib.sha256(seed).hexdigest()[:16]
    return f"bp_{clean_role}_{digest}"


def is_live_position(pos: PaperPosition) -> bool:
    """Identify positions opened by LiveExecutionEngine via bp_ deterministic clientOrderId prefix."""
    return any(leg.client_order_id.startswith("bp_") for leg in pos.legs)


def convert_base_to_exchange_amount(
    base_qty: float,
    market_type: MarketType,
    contract_size: float = 1.0,
) -> float:
    """Convert base asset quantity to exchange order amount respecting Futures contractSize (critical for OKX/MEXC)."""
    if base_qty <= 0.0:
        return 0.0
    if market_type == MarketType.FUTURES and contract_size > 0.0 and contract_size != 1.0:
        return base_qty / contract_size
    return base_qty


class LiveOrderClient(Protocol):
    """Minimal order lifecycle protocol satisfied by CCXT adapters and unit-test mocks."""

    async def prepare_futures_account(self, exchange: str, symbol: str, leverage: float) -> None: ...

    async def create_order(
        self,
        exchange: str,
        symbol: str,
        market_type: MarketType,
        side: OrderSide,
        order_type: OrderType,
        amount: float,
        price: Optional[float],
        client_order_id: str,
        params: Dict[str, object],
    ) -> Dict[str, object]: ...

    async def fetch_order(
        self,
        exchange: str,
        order_id: str,
        symbol: str,
        market_type: MarketType,
    ) -> Dict[str, object]: ...

    async def cancel_order(
        self,
        exchange: str,
        order_id: str,
        symbol: str,
        market_type: MarketType,
    ) -> None: ...

    async def fetch_open_positions(self, exchange: str) -> List[Dict[str, object]]: ...


class CCXTLiveOrderClient:
    """Real CCXT async order placement wrapper with load_markets, contractSize, and precision formatting."""

    def __init__(self, adapters: Dict[str, object]) -> None:
        self._adapters = adapters

    def _get_ccxt_client(self, exchange: str, market_type: MarketType):
        adapter = self._adapters.get(exchange)
        if adapter is None:
            raise RuntimeError(f"Exchange adapter '{exchange}' is not initialized.")
        return adapter._get_client(market_type)

    @staticmethod
    def _ccxt_symbol(symbol: str, market_type: MarketType) -> str:
        return f"{symbol}:USDT" if (market_type == MarketType.FUTURES and ":USDT" not in symbol) else symbol

    async def prepare_futures_account(self, exchange: str, symbol: str, leverage: float) -> None:
        client = self._get_ccxt_client(exchange, MarketType.FUTURES)
        await client.load_markets()
        ccxt_sym = self._ccxt_symbol(symbol, MarketType.FUTURES)
        try:
            if client.has.get("setMarginMode"):
                await client.set_margin_mode("isolated", ccxt_sym)
        except Exception as exc:
            logger.debug("setMarginMode skipped [%s %s]: %s", exchange, ccxt_sym, exc)
        try:
            if client.has.get("setLeverage"):
                await client.set_leverage(max(1, int(round(leverage))), ccxt_sym)
        except Exception as exc:
            logger.debug("setLeverage skipped [%s %s]: %s", exchange, ccxt_sym, exc)

    async def create_order(
        self,
        exchange: str,
        symbol: str,
        market_type: MarketType,
        side: OrderSide,
        order_type: OrderType,
        amount: float,
        price: Optional[float],
        client_order_id: str,
        params: Dict[str, object],
    ) -> Dict[str, object]:
        client = self._get_ccxt_client(exchange, market_type)
        markets = await client.load_markets()
        ccxt_symbol = self._ccxt_symbol(symbol, market_type)
        market_meta = markets.get(ccxt_symbol, {})
        contract_size = float(market_meta.get("contractSize") or 1.0)

        raw_amount = convert_base_to_exchange_amount(amount, market_type, contract_size)
        formatted_amount = float(client.amount_to_precision(ccxt_symbol, raw_amount))
        formatted_price = (
            float(client.price_to_precision(ccxt_symbol, price))
            if (price is not None and order_type in (OrderType.LIMIT, OrderType.LIMIT_MAKER))
            else None
        )

        ccxt_type = "limit" if order_type in (OrderType.LIMIT, OrderType.LIMIT_MAKER) else "market"
        req_params: Dict[str, object] = {"clientOrderId": client_order_id, **params}
        if order_type == OrderType.LIMIT_MAKER:
            req_params["postOnly"] = True

        res = await client.create_order(
            symbol=ccxt_symbol,
            type=ccxt_type,
            side=side.value,
            amount=formatted_amount,
            price=formatted_price,
            params=req_params,
        )
        # Normalize filled back to base quantity when contract_size != 1
        filled_contracts = float(res.get("filled") or 0.0)
        res["filled_base"] = filled_contracts * contract_size if market_type == MarketType.FUTURES else filled_contracts
        return res

    async def fetch_order(
        self,
        exchange: str,
        order_id: str,
        symbol: str,
        market_type: MarketType,
    ) -> Dict[str, object]:
        client = self._get_ccxt_client(exchange, market_type)
        markets = await client.load_markets()
        ccxt_symbol = self._ccxt_symbol(symbol, market_type)
        contract_size = float(markets.get(ccxt_symbol, {}).get("contractSize") or 1.0)
        res = await client.fetch_order(order_id, ccxt_symbol)
        filled_contracts = float(res.get("filled") or 0.0)
        res["filled_base"] = filled_contracts * contract_size if market_type == MarketType.FUTURES else filled_contracts
        return res

    async def cancel_order(
        self,
        exchange: str,
        order_id: str,
        symbol: str,
        market_type: MarketType,
    ) -> None:
        client = self._get_ccxt_client(exchange, market_type)
        ccxt_symbol = self._ccxt_symbol(symbol, market_type)
        await client.cancel_order(order_id, ccxt_symbol)

    async def fetch_open_positions(self, exchange: str) -> List[Dict[str, object]]:
        client = self._get_ccxt_client(exchange, MarketType.FUTURES)
        if not client.has.get("fetchPositions"):
            return []
        return list(await client.fetch_positions())

    async def arm_dead_man_switch(self, exchange: str, timeout_ms: int = 90000) -> str:
        """Arm exchange-native Dead-Man's Switch (cancelAllOrdersAfter / scheduleCancel) if supported."""
        client = self._get_ccxt_client(exchange, MarketType.FUTURES)
        if hasattr(client, "cancel_all_orders_after") and client.has.get("cancelAllOrdersAfter"):
            try:
                await client.cancel_all_orders_after(timeout_ms)
                return "armed"
            except Exception as exc:
                logger.debug("Dead-man switch failed [%s]: %s", exchange, exc)
                return f"error:{type(exc).__name__}"
        return "unsupported"


class LiveExecutionEngine:
    """Guarded live order execution with Deterministic CLOID, Fill Polling, Rollback, ADL Reconcile, and Dead-Man's Switch."""

    def __init__(
        self,
        config: AppConfig,
        repo: StorageRepository,
        risk_manager: RiskManager,
        order_client: LiveOrderClient,
        poll_interval_seconds: float = 0.5,
    ) -> None:
        self._config = config
        self._repo = repo
        self._risk = risk_manager
        self._client = order_client
        self._poll_interval = max(0.01, poll_interval_seconds)
        self.last_reconcile_report: Dict[str, object] = {"status": "never_run", "mismatches": []}
        self.dead_man_status: Dict[str, str] = {}

    def _assert_live_armed(self) -> Tuple[bool, str]:
        if not self._config.env.live_trading_enabled:
            return False, "BLOCKED: LIVE_TRADING_ENABLED is false."
        if self._risk.state.kill_switch_active:
            return False, "BLOCKED: Global Kill Switch is active."
        if self._risk.state.hwm_red_locked:
            return False, "BLOCKED: HWM RED circuit breaker (>12% drawdown) active."
        return True, "ARMED"

    async def _await_primary_fill_or_cancel(
        self,
        exchange: str,
        symbol: str,
        market_type: MarketType,
        order_res: Dict[str, object],
        requested_qty: float,
        timeout_seconds: float,
    ) -> Tuple[float, float]:
        """Poll a Maker/Limit order until filled or timeout; cancel any unfilled remainder cleanly."""
        filled = float(order_res.get("filled_base") or order_res.get("filled") or 0.0)
        avg = float(order_res.get("average") or order_res.get("price") or 0.0)
        status = str(order_res.get("status") or "").lower()
        order_id = str(order_res.get("id") or "")

        if status == "closed" or filled >= requested_qty * 0.995 or not order_id:
            return filled, avg

        deadline = asyncio.get_running_loop().time() + timeout_seconds
        while asyncio.get_running_loop().time() < deadline:
            await asyncio.sleep(self._poll_interval)
            latest = await self._client.fetch_order(exchange, order_id, symbol, market_type)
            filled = float(latest.get("filled_base") or latest.get("filled") or filled)
            avg = float(latest.get("average") or latest.get("price") or avg)
            status = str(latest.get("status") or "").lower()
            if status in ("closed", "canceled", "rejected") or filled >= requested_qty * 0.995:
                return filled, avg

        # Timeout reached: cancel open remainder before hedging only the filled portion
        try:
            await self._client.cancel_order(exchange, order_id, symbol, market_type)
            final = await self._client.fetch_order(exchange, order_id, symbol, market_type)
            filled = float(final.get("filled_base") or final.get("filled") or filled)
            avg = float(final.get("average") or final.get("price") or avg)
        except Exception as exc:
            logger.warning("Cancel/re-fetch remainder warning [%s %s]: %s", exchange, symbol, exc)
        return filled, avg

    async def execute_arbitrage(
        self,
        opp: ArbitrageOpportunity,
        override_notional_usd: Optional[float] = None,
    ) -> Tuple[Optional[PaperPosition], TradeTicket, str]:
        """Execute two-leg arbitrage with Maker-Taker ordering, fill timeout cancel, and hedge rollback."""
        ticket = SmartArbitrageV2Engine.opportunity_to_ticket(opp, ExecutionMode.LIVE)
        if override_notional_usd is not None and override_notional_usd > 0.0:
            ratio = override_notional_usd / max(1e-6, ticket.notional_usd)
            ticket.notional_usd = round(override_notional_usd, 2)
            ticket.quantity = round(ticket.quantity * ratio, 8)

        armed, armed_msg = self._assert_live_armed()
        if not armed:
            return None, ticket, armed_msg

        if opp.semi_auto_recommended:
            return None, ticket, "BLOCKED: Semi-auto MEXC 0% manual fee recommended; refusing auto API leg."

        open_positions = self._repo.list_positions(open_only=True)
        approved, risk_msg = self._risk.approve_ticket(ticket, open_positions)
        if not approved:
            return None, ticket, risk_msg

        plan = build_maker_taker_execution_plan(opp.long_leg, opp.short_leg)
        for leg in (plan.primary_leg, plan.hedge_leg):
            if leg.market_type == MarketType.FUTURES:
                await self._client.prepare_futures_account(leg.exchange, opp.symbol, leg.leverage)

        primary_cid = make_deterministic_cloid(ticket.ticket_id, "pri", plan.primary_leg.side.value)
        hedge_cid = make_deterministic_cloid(ticket.ticket_id, "hdg", plan.hedge_leg.side.value)
        requested_qty = round(ticket.notional_usd / plan.primary_leg.vwap_price, 6)

        # Step 1: Submit Primary (thin / zero-fee) leg and wait up to rollback_timeout_seconds for fill
        try:
            pri_res = await self._client.create_order(
                exchange=plan.primary_leg.exchange,
                symbol=opp.symbol,
                market_type=plan.primary_leg.market_type,
                side=plan.primary_leg.side,
                order_type=plan.primary_leg.order_type,
                amount=requested_qty,
                price=plan.primary_leg.vwap_price,
                client_order_id=primary_cid,
                params={},
            )
            pri_filled, pri_avg = await self._await_primary_fill_or_cancel(
                exchange=plan.primary_leg.exchange,
                symbol=opp.symbol,
                market_type=plan.primary_leg.market_type,
                order_res=pri_res,
                requested_qty=requested_qty,
                timeout_seconds=plan.rollback_timeout_seconds,
            )
            if pri_avg <= 0.0:
                pri_avg = plan.primary_leg.vwap_price
        except Exception as exc:
            self._audit("ERROR", "LIVE_PRIMARY_FAILED", f"{opp.symbol} primary leg failed: {exc}")
            return None, ticket, f"LIVE_PRIMARY_FAILED: {exc}"

        if pri_filled <= 0.0:
            self._audit("INFO", "LIVE_PRIMARY_UNFILLED_CANCELED", f"{opp.symbol} Maker primary unfilled & canceled cleanly.")
            return None, ticket, "LIVE_PRIMARY_UNFILLED_CANCELED"

        # Step 2: Immediately hedge exact filled quantity on secondary liquid leg
        try:
            hdg_res = await self._client.create_order(
                exchange=plan.hedge_leg.exchange,
                symbol=opp.symbol,
                market_type=plan.hedge_leg.market_type,
                side=plan.hedge_leg.side,
                order_type=OrderType.MARKET,
                amount=pri_filled,
                price=None,
                client_order_id=hedge_cid,
                params={},
            )
            hdg_filled = float(hdg_res.get("filled_base") or hdg_res.get("filled") or pri_filled)
            hdg_avg = float(hdg_res.get("average") or hdg_res.get("price") or plan.hedge_leg.vwap_price)
        except Exception as exc:
            rollback_side = OrderSide.SELL if plan.primary_leg.side == OrderSide.BUY else OrderSide.BUY
            rollback_cid = make_deterministic_cloid(ticket.ticket_id, "rbk", rollback_side.value)
            self._audit(
                "CRITICAL",
                "LIVE_HEDGE_FAILED_ROLLBACK",
                f"{opp.symbol} hedge failed ({exc}); rolling back primary leg {pri_filled} via MARKET.",
            )
            try:
                await self._client.create_order(
                    exchange=plan.primary_leg.exchange,
                    symbol=opp.symbol,
                    market_type=plan.primary_leg.market_type,
                    side=rollback_side,
                    order_type=OrderType.MARKET,
                    amount=pri_filled,
                    price=None,
                    client_order_id=rollback_cid,
                    params={"reduceOnly": plan.primary_leg.market_type == MarketType.FUTURES},
                )
            except Exception as rb_exc:
                self._audit("CRITICAL", "LIVE_ROLLBACK_FAILED", f"Manual intervention required: {rb_exc}")
            return None, ticket, f"LEGGING_ROLLBACK_EXECUTED: hedge error ({exc})"

        # Step 3: Persist both filled live legs cleanly
        pri_leg = PaperLeg(
            client_order_id=primary_cid,
            exchange=plan.primary_leg.exchange,
            symbol=opp.symbol,
            market_type=plan.primary_leg.market_type,
            side=plan.primary_leg.side,
            order_type=plan.primary_leg.order_type,
            entry_price=pri_avg,
            current_price=pri_avg,
            quantity=pri_filled,
            notional_usd=round(pri_filled * pri_avg, 2),
            leverage=plan.primary_leg.leverage,
            fee_paid_usd=round(pri_filled * pri_avg * plan.primary_leg.fee_rate, 6),
            liquidation_price=estimate_liquidation_price(
                plan.primary_leg.side, pri_avg, plan.primary_leg.leverage, plan.primary_leg.market_type
            ),
            status=OrderStatus.FILLED,
        )
        hdg_leg = PaperLeg(
            client_order_id=hedge_cid,
            exchange=plan.hedge_leg.exchange,
            symbol=opp.symbol,
            market_type=plan.hedge_leg.market_type,
            side=plan.hedge_leg.side,
            order_type=OrderType.MARKET,
            entry_price=hdg_avg,
            current_price=hdg_avg,
            quantity=hdg_filled,
            notional_usd=round(hdg_filled * hdg_avg, 2),
            leverage=plan.hedge_leg.leverage,
            fee_paid_usd=round(hdg_filled * hdg_avg * plan.hedge_leg.fee_rate, 6),
            liquidation_price=estimate_liquidation_price(
                plan.hedge_leg.side, hdg_avg, plan.hedge_leg.leverage, plan.hedge_leg.market_type
            ),
            status=OrderStatus.FILLED,
        )
        pos = PaperPosition(
            ticket_id=ticket.ticket_id,
            strategy_kind=opp.strategy_kind,
            symbol=opp.symbol,
            side=PositionSide.DELTA_NEUTRAL,
            status=PositionStatus.OPEN,
            leg_state=LegExecutionState.BOTH_FILLED,
            legs=[pri_leg, hdg_leg],
            notional_usd=round(pri_filled * pri_avg, 2),
            total_fees_usd=round(pri_leg.fee_paid_usd + hdg_leg.fee_paid_usd, 6),
        )
        self._repo.save_ticket(ticket)
        self._repo.save_position(pos)
        self._risk.sync_open_positions(self._repo.list_positions(open_only=True))
        self._audit("INFO", "LIVE_ARB_EXECUTED", f"Live position {pos.position_id} opened on {opp.symbol} (qty={pri_filled}).")
        return pos, ticket, "LIVE_EXECUTED"

    async def execute_directional(
        self,
        signal: DirectionalSignal,
        ticket: TradeTicket,
    ) -> Tuple[Optional[PaperPosition], str]:
        """Configure isolated margin/leverage and place live entry + exchange-native Hard Stop Loss."""
        armed, armed_msg = self._assert_live_armed()
        if not armed:
            return None, armed_msg

        open_positions = self._repo.list_positions(open_only=True)
        approved, risk_msg = self._risk.approve_ticket(ticket, open_positions)
        if not approved:
            return None, risk_msg

        await self._client.prepare_futures_account(signal.exchange, signal.symbol, ticket.leverage)
        side = OrderSide.BUY if signal.side == PositionSide.LONG else OrderSide.SELL
        cid = make_deterministic_cloid(ticket.ticket_id, "dir", side.value)
        try:
            res = await self._client.create_order(
                exchange=signal.exchange,
                symbol=signal.symbol,
                market_type=MarketType.FUTURES,
                side=side,
                order_type=signal.order_type,
                amount=ticket.quantity,
                price=signal.entry_price if signal.order_type != OrderType.MARKET else None,
                client_order_id=cid,
                params={"stopLoss": {"triggerPrice": signal.stop_loss}, "takeProfit": {"triggerPrice": signal.take_profit}},
            )
            avg_px = float(res.get("average") or signal.entry_price)
            filled = float(res.get("filled_base") or res.get("filled") or ticket.quantity)
        except Exception as exc:
            self._audit("ERROR", "LIVE_DIR_FAILED", f"{signal.symbol} failed: {exc}")
            return None, f"LIVE_DIR_FAILED: {exc}"

        leg = PaperLeg(
            client_order_id=cid,
            exchange=signal.exchange,
            symbol=signal.symbol,
            market_type=MarketType.FUTURES,
            side=side,
            order_type=signal.order_type,
            entry_price=avg_px,
            current_price=avg_px,
            quantity=filled,
            notional_usd=round(filled * avg_px, 2),
            leverage=ticket.leverage,
            liquidation_price=estimate_liquidation_price(side, avg_px, ticket.leverage, MarketType.FUTURES),
            status=OrderStatus.FILLED,
        )
        pos = PaperPosition(
            ticket_id=ticket.ticket_id,
            strategy_kind=signal.strategy_kind,
            symbol=signal.symbol,
            side=signal.side,
            status=PositionStatus.OPEN,
            leg_state=LegExecutionState.BOTH_FILLED,
            legs=[leg],
            stop_loss=signal.stop_loss,
            take_profit=signal.take_profit,
            notional_usd=leg.notional_usd,
        )
        self._repo.save_position(pos)
        self._risk.sync_open_positions(self._repo.list_positions(open_only=True))
        self._audit("INFO", "LIVE_DIR_EXECUTED", f"Live {signal.side.value} {signal.symbol} with hard SL={signal.stop_loss}")
        return pos, "LIVE_EXECUTED"

    async def close_live_position(
        self,
        pos: PaperPosition,
        reason: str = "Live Emergency Close",
        skip_legs_on_venues: Optional[set] = None,
    ) -> PaperPosition:
        """Close all live legs simultaneously via idempotent reduceOnly Market orders."""
        skip_set = skip_legs_on_venues or set()
        for idx, leg in enumerate(pos.legs):
            if (leg.exchange, leg.symbol, leg.market_type) in skip_set:
                leg.status = OrderStatus.EMERGENCY_CLOSED
                continue
            close_side = OrderSide.SELL if leg.side == OrderSide.BUY else OrderSide.BUY
            close_cid = make_deterministic_cloid(pos.position_id, f"cl{idx}", close_side.value)
            try:
                res = await self._client.create_order(
                    exchange=leg.exchange,
                    symbol=leg.symbol,
                    market_type=leg.market_type,
                    side=close_side,
                    order_type=OrderType.MARKET,
                    amount=leg.quantity,
                    price=None,
                    client_order_id=close_cid,
                    params={"reduceOnly": leg.market_type == MarketType.FUTURES},
                )
                avg_exit = float(res.get("average") or res.get("price") or leg.current_price)
                if avg_exit > 0.0:
                    leg.current_price = avg_exit
                leg.status = OrderStatus.EMERGENCY_CLOSED
            except Exception as exc:
                self._audit("CRITICAL", "LIVE_CLOSE_LEG_FAILED", f"{leg.exchange} {leg.symbol}: {exc}")

        pos.status = PositionStatus.EMERGENCY_CLOSED
        pos.leg_state = LegExecutionState.EMERGENCY_CLOSED
        pos.close_reason = reason
        pos.closed_at = utc_now()
        self._repo.save_position(pos)
        self._risk.sync_open_positions(self._repo.list_positions(open_only=True))
        self._audit("CRITICAL", "LIVE_POS_CLOSED", f"Closed live position {pos.position_id}: {reason}")
        return pos

    async def close_all_live_positions(self, reason: str = "Kill Switch / Live Close All") -> List[PaperPosition]:
        """Close every open live position on exchanges via reduceOnly Market orders."""
        open_positions = self._repo.list_positions(open_only=True)
        closed: List[PaperPosition] = []
        for pos in open_positions:
            if is_live_position(pos):
                closed.append(await self.close_live_position(pos, reason=reason))
        return closed

    async def refresh_dead_man_switch(
        self,
        active_exchanges: List[str],
        timeout_ms: int = 90000,
    ) -> Dict[str, str]:
        """Send exchange-side Dead-Man's Switch heartbeat to all supporting live venues."""
        if not self._config.env.live_trading_enabled:
            self.dead_man_status = {ex: "disabled" for ex in active_exchanges}
            return dict(self.dead_man_status)

        arm_fn = getattr(self._client, "arm_dead_man_switch", None)
        if arm_fn is None:
            self.dead_man_status = {ex: "unsupported" for ex in active_exchanges}
            return dict(self.dead_man_status)

        statuses: Dict[str, str] = {}
        for ex in active_exchanges:
            try:
                statuses[ex] = str(await arm_fn(ex, timeout_ms))
            except Exception as exc:
                statuses[ex] = f"error:{type(exc).__name__}"
        self.dead_man_status = statuses
        return dict(statuses)

    async def reconcile_positions(
        self,
        active_exchanges: List[str],
        auto_flatten_adl_one_leg: bool = True,
    ) -> Dict[str, object]:
        """Compare local SQLite open positions against live exchange positions & auto-flatten ADL 1-leg arbitrage."""
        if not self._config.env.live_trading_enabled:
            report = {"status": "skipped", "reason": "live_trading_disabled", "mismatches": [], "adl_flattened": []}
            self.last_reconcile_report = report
            return report

        local_open = self._repo.list_positions(open_only=True)
        local_symbols = {
            (leg.exchange, leg.symbol)
            for p in local_open
            for leg in p.legs
            if leg.market_type == MarketType.FUTURES
        }
        remote_symbols = set()
        fetched_exchanges = set()

        for ex in active_exchanges:
            try:
                remote_pos = await self._client.fetch_open_positions(ex)
                fetched_exchanges.add(ex)
                for rp in remote_pos:
                    contracts = float(rp.get("contracts") or rp.get("size") or 0.0)
                    if abs(contracts) > 0.0:
                        sym = str(rp.get("symbol") or "").replace(":USDT", "")
                        remote_symbols.add((ex, sym))
            except Exception as exc:
                self._audit("WARNING", "RECONCILE_FETCH_FAILED", f"{ex}: {exc}")

        orphaned_remote = sorted(remote_symbols - local_symbols)
        missing_remote = sorted(
            (ex, sym) for (ex, sym) in (local_symbols - remote_symbols) if ex in fetched_exchanges
        )
        mismatches = [
            f"ORPHANED_ON_EXCHANGE: {ex} {sym}" for ex, sym in orphaned_remote
        ] + [
            f"MISSING_ON_EXCHANGE: {ex} {sym}" for ex, sym in missing_remote
        ]

        # V3.3 ADL 1-Leg Arbitrage Survival Guard: if a delta-neutral position lost 1 futures leg on an
        # exchange that responded cleanly, immediately flatten the remaining naked leg!
        adl_flattened: List[str] = []
        missing_set = set(missing_remote)
        if auto_flatten_adl_one_leg and missing_set:
            for pos in local_open:
                if pos.side != PositionSide.DELTA_NEUTRAL or len(pos.legs) < 2:
                    continue
                fut_legs = [lg for lg in pos.legs if lg.market_type == MarketType.FUTURES]
                missing_legs = [lg for lg in fut_legs if (lg.exchange, lg.symbol) in missing_set]
                if not missing_legs:
                    continue
                # At least one futures leg vanished while position still has another active leg -> ADL!
                remaining_legs = [
                    lg for lg in pos.legs if (lg.exchange, lg.symbol) not in missing_set
                ]
                if remaining_legs:
                    skip_missing = {(lg.exchange, lg.symbol, lg.market_type) for lg in missing_legs}
                    self._audit(
                        "CRITICAL",
                        "ADL_ONE_LEG_EMERGENCY_FLATTEN",
                        f"ADL detected on {pos.symbol} ({pos.position_id}): missing {[(l.exchange, l.symbol) for l in missing_legs]}; flattening remaining leg(s).",
                    )
                    await self.close_live_position(
                        pos,
                        reason="ADL 1-leg detected by reconciler — auto flattened remaining leg",
                        skip_legs_on_venues=skip_missing,
                    )
                    adl_flattened.append(pos.position_id)

        if mismatches:
            self._audit("CRITICAL", "RECONCILIATION_MISMATCH", "; ".join(mismatches))
        else:
            self._audit("INFO", "RECONCILIATION_OK", f"Reconciled {len(local_open)} open position(s) cleanly.")

        report = {
            "status": "mismatch" if mismatches else "ok",
            "checked_at": utc_now().isoformat(),
            "mismatches": mismatches,
            "adl_flattened": adl_flattened,
        }
        self.last_reconcile_report = report
        return report

    async def reconcile_startup_positions(self, active_exchanges: List[str]) -> Dict[str, object]:
        """Startup reconciliation wrapper preserving backward compatibility."""
        return await self.reconcile_positions(active_exchanges, auto_flatten_adl_one_leg=False)

    def _audit(self, level: str, event_type: str, message: str) -> None:
        self._repo.add_audit_log(
            AuditLogEntry(
                level=level,
                component="live_engine",
                event_type=event_type,
                message=message,
            )
        )
