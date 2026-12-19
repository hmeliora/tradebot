"""High-fidelity Paper Trading Engine with L2 VWAP fills, Funding accrual, and Auto Emergency Close."""

from __future__ import annotations

import logging
from typing import Callable, Dict, List, Optional, Tuple

from binhphap.config.settings import AppConfig
from binhphap.core.domain import (
    ArbitrageOpportunity,
    AuditLogEntry,
    DirectionalSignal,
    MarketVenueSnapshot,
    PaperLeg,
    PaperPosition,
    PendingLimitOrder,
    RiskState,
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
    StrategyKind,
)
from binhphap.defenses.legging_guard import (
    build_maker_taker_execution_plan,
    compute_liquidation_distance_pct,
    estimate_liquidation_price,
    evaluate_emergency_close_trigger,
)
from binhphap.defenses.orderbook_vwap import estimate_vwap_execution
from binhphap.risk.manager import RiskManager
from binhphap.storage.repository import StorageRepository
from binhphap.strategies.arbitrage_v2 import SmartArbitrageV2Engine

logger = logging.getLogger("binhphap.execution.paper")


class PaperTradingEngine:
    """Simulates real-time multi-leg and directional execution against live L2 orderbooks with $0 risk."""

    def __init__(
        self,
        config: AppConfig,
        repo: StorageRepository,
        risk_manager: RiskManager,
        on_position_closed: Optional[Callable[[PaperPosition, str], None]] = None,
    ) -> None:
        self._config = config
        self._repo = repo
        self._risk = risk_manager
        self._on_position_closed = on_position_closed
        self._has_pending_orders_cache: bool = bool(self._repo.list_pending_orders(open_only=True))

    def has_open_pending_orders(self) -> bool:
        return self._has_pending_orders_cache

    def set_on_position_closed(
        self, callback: Optional[Callable[[PaperPosition, str], None]]
    ) -> None:
        self._on_position_closed = callback

    def list_positions(self, open_only: bool = False) -> List[PaperPosition]:
        return self._repo.list_positions(open_only=open_only, limit=150)

    def list_pending_orders(self, open_only: bool = True) -> List[PendingLimitOrder]:
        return self._repo.list_pending_orders(open_only=open_only, limit=100)

    def place_manual_order(
        self,
        exchange: str,
        symbol: str,
        side: PositionSide,
        order_type: str,
        margin_usd: float,
        leverage: float,
        price: float,
        take_profit: Optional[float] = None,
        stop_loss: Optional[float] = None,
        note: str = "",
    ) -> Tuple[Optional[PaperPosition], Optional[PendingLimitOrder], str]:
        """Place an instant MARKET (with same-side DCA) or pending LIMIT order in the local Paper Desk."""
        if side not in (PositionSide.LONG, PositionSide.SHORT):
            return None, None, "Manual order side must be LONG or SHORT."
        if margin_usd <= 0.0 or price <= 0.0:
            return None, None, "Margin and price must be positive."
        lev = max(1.0, min(50.0, float(leverage)))
        if margin_usd > max(1.0, self._risk.state.equity_usd):
            return None, None, f"Insufficient test wallet equity (${self._risk.state.equity_usd:,.2f})."

        sym = symbol.upper()
        notional = round(margin_usd * lev, 2)
        qty = round(notional / price, 8)
        otype = order_type.upper().strip()

        if otype == "LIMIT":
            lim = PendingLimitOrder(
                exchange=exchange.lower(),
                symbol=sym,
                side=side,
                limit_price=float(price),
                margin_usd=round(margin_usd, 2),
                leverage=lev,
                notional_usd=notional,
                quantity=qty,
                take_profit=take_profit,
                stop_loss=stop_loss,
                note=note.strip(),
            )
            self._repo.save_pending_order(lim)
            self._has_pending_orders_cache = True
            self._audit(
                "INFO",
                "PAPER_LIMIT_PLACED",
                f"Placed LIMIT {side.value.upper()} {sym} x{lev:.0f} @ {price} (${notional:,.0f})",
            )
            return None, lim, "LIMIT_PLACED"

        pos = self._fill_manual_entry(
            exchange=exchange.lower(),
            symbol=sym,
            side=side,
            fill_price=float(price),
            notional_usd=notional,
            quantity=qty,
            leverage=lev,
            is_maker=False,
            take_profit=take_profit,
            stop_loss=stop_loss,
            note=note.strip(),
        )
        return pos, None, "FILLED"

    def _fill_manual_entry(
        self,
        exchange: str,
        symbol: str,
        side: PositionSide,
        fill_price: float,
        notional_usd: float,
        quantity: float,
        leverage: float,
        is_maker: bool,
        take_profit: Optional[float] = None,
        stop_loss: Optional[float] = None,
        note: str = "",
    ) -> PaperPosition:
        """Open a single-leg manual Futures test position or DCA into an existing same-side position."""
        ex_cfg = self._config.exchanges.exchanges.get(exchange)
        fee_rate = (
            (ex_cfg.futures_maker_fee if is_maker else ex_cfg.futures_taker_fee)
            if ex_cfg is not None
            else (0.0002 if is_maker else 0.0005)
        )
        fee_usd = round(notional_usd * fee_rate, 6)
        order_side = OrderSide.BUY if side == PositionSide.LONG else OrderSide.SELL

        # Same-symbol, same-side DCA average entry (matching Fione quick-order ergonomics)
        for existing in self._repo.list_positions(open_only=True):
            if existing.symbol == symbol and existing.side == side and len(existing.legs) == 1:
                leg0 = existing.legs[0]
                new_qty = round(leg0.quantity + quantity, 8)
                new_entry = round(((leg0.entry_price * leg0.quantity) + (fill_price * quantity)) / max(1e-12, new_qty), 8)
                leg0.entry_price = new_entry
                leg0.current_price = fill_price
                leg0.quantity = new_qty
                leg0.notional_usd = round(leg0.notional_usd + notional_usd, 2)
                leg0.fee_paid_usd = round(leg0.fee_paid_usd + fee_usd, 6)
                leg0.liquidation_price = estimate_liquidation_price(
                    order_side, new_entry, leg0.leverage, MarketType.FUTURES
                )
                existing.notional_usd = round(existing.notional_usd + notional_usd, 2)
                existing.total_fees_usd = round(existing.total_fees_usd + fee_usd, 6)
                if take_profit is not None:
                    existing.take_profit = take_profit
                if stop_loss is not None:
                    existing.stop_loss = stop_loss
                existing.liquidation_distance_pct = compute_liquidation_distance_pct(
                    leg0.side, leg0.current_price, leg0.liquidation_price
                )
                self._repo.save_position(existing)
                self._risk.sync_open_positions(self._repo.list_positions(open_only=True))
                self._audit(
                    "INFO",
                    "PAPER_MANUAL_DCA",
                    f"DCA {side.value.upper()} {symbol} +${notional_usd:,.0f} -> avg {new_entry} {note}".strip(),
                )
                return existing

        ticket = TradeTicket(
            strategy_kind=StrategyKind.DIRECTIONAL_TREND,
            mode=ExecutionMode.PAPER,
            symbol=symbol,
            title=f"MANUAL {side.value.upper()} {symbol} x{leverage:.0f}",
            side=side,
            primary_exchange=exchange,
            entry_price=fill_price,
            notional_usd=notional_usd,
            quantity=quantity,
            leverage=leverage,
            stop_loss=stop_loss,
            take_profit=take_profit,
            estimated_fee_pct=round(2.0 * fee_rate * 100.0, 4),
            defense_summary=[note or "Local Quick Order Desk"],
        )
        leg = PaperLeg(
            exchange=exchange,
            symbol=symbol,
            market_type=MarketType.FUTURES,
            side=order_side,
            order_type=OrderType.LIMIT_MAKER if is_maker else OrderType.MARKET,
            entry_price=fill_price,
            current_price=fill_price,
            quantity=quantity,
            notional_usd=notional_usd,
            leverage=leverage,
            fee_paid_usd=fee_usd,
            liquidation_price=estimate_liquidation_price(order_side, fill_price, leverage, MarketType.FUTURES),
            status=OrderStatus.FILLED,
        )
        pos = PaperPosition(
            ticket_id=ticket.ticket_id,
            strategy_kind=StrategyKind.DIRECTIONAL_TREND,
            symbol=symbol,
            side=side,
            status=PositionStatus.OPEN,
            leg_state=LegExecutionState.BOTH_FILLED,
            legs=[leg],
            stop_loss=stop_loss,
            take_profit=take_profit,
            notional_usd=notional_usd,
            total_fees_usd=fee_usd,
            unrealized_pnl_usd=round(-fee_usd, 6),
            liquidation_distance_pct=compute_liquidation_distance_pct(
                leg.side, leg.current_price, leg.liquidation_price
            ),
        )
        self._repo.save_ticket(ticket)
        self._repo.save_position(pos)
        self._risk.sync_open_positions(self._repo.list_positions(open_only=True))
        self._audit(
            "INFO",
            "PAPER_MANUAL_OPENED",
            f"Opened {pos.position_id} {side.value.upper()} {symbol} x{leverage:.0f} @ {fill_price} (${notional_usd:,.0f})",
        )
        return pos

    def cancel_pending_order(self, order_id: str) -> bool:
        ord_obj = self._repo.get_pending_order(order_id)
        if ord_obj is None or ord_obj.status != "open":
            return False
        ord_obj.status = "canceled"
        self._repo.save_pending_order(ord_obj)
        self._has_pending_orders_cache = bool(self._repo.list_pending_orders(open_only=True))
        self._audit("INFO", "PAPER_LIMIT_CANCELED", f"Canceled pending limit {order_id} ({ord_obj.symbol})")
        return True

    def update_position_tpsl(
        self,
        position_id: str,
        take_profit: Optional[float],
        stop_loss: Optional[float],
    ) -> Optional[PaperPosition]:
        pos = self._repo.get_position(position_id)
        if pos is None or pos.status != PositionStatus.OPEN:
            return None
        pos.take_profit = take_profit
        pos.stop_loss = stop_loss
        self._repo.save_position(pos)
        self._audit(
            "INFO",
            "PAPER_TPSL_UPDATED",
            f"Updated TP/SL for {pos.position_id} ({pos.symbol}): TP={take_profit} SL={stop_loss}",
        )
        return pos

    def close_position_partial(
        self,
        position_id: str,
        percent: float = 1.0,
        mark_price: Optional[float] = None,
        reason: str = "Manual partial close",
    ) -> Optional[PaperPosition]:
        """Close full (`1.0`) or partial (`0 < percent < 1.0`) open paper position."""
        pos = self._repo.get_position(position_id)
        if pos is None or pos.status != PositionStatus.OPEN:
            return None

        frac = max(0.01, min(1.0, float(percent)))
        if mark_price is not None and mark_price > 0.0 and len(pos.legs) == 1:
            pos.legs[0].current_price = float(mark_price)

        if frac >= 0.99:
            return self._finalize_close(pos, PositionStatus.CLOSED, reason)

        gross_pnl = 0.0
        exit_fees = 0.0
        for leg in pos.legs:
            ex_cfg = self._config.exchanges.exchanges.get(leg.exchange)
            fee_rate = (
                (ex_cfg.spot_taker_fee if leg.market_type == MarketType.SPOT else ex_cfg.futures_taker_fee)
                if ex_cfg is not None
                else 0.0005
            )
            close_qty = leg.quantity * frac
            fee_usd = close_qty * leg.current_price * fee_rate
            exit_fees += fee_usd
            if leg.side == OrderSide.BUY:
                gross_pnl += (leg.current_price - leg.entry_price) * close_qty
            else:
                gross_pnl += (leg.entry_price - leg.current_price) * close_qty

            leg.quantity = round(leg.quantity - close_qty, 8)
            leg.notional_usd = round(leg.notional_usd * (1.0 - frac), 2)
            leg.fee_paid_usd = round(leg.fee_paid_usd + fee_usd, 6)

        net_partial = round(gross_pnl - exit_fees, 4)
        pos.notional_usd = round(pos.notional_usd * (1.0 - frac), 2)
        pos.total_fees_usd = round(pos.total_fees_usd + exit_fees, 6)
        pos.realized_pnl_usd = round(pos.realized_pnl_usd + net_partial, 4)
        self._repo.save_position(pos)

        self._risk.record_realized_pnl(
            net_partial,
            reason=f"{reason} ({int(round(frac * 100))}%)",
            symbol=pos.symbol,
            strategy_kind=pos.strategy_kind,
        )
        self._risk.sync_open_positions(self._repo.list_positions(open_only=True))
        self._audit(
            "INFO",
            "PAPER_PARTIAL_CLOSED",
            f"Closed {int(round(frac * 100))}% of {pos.position_id} ({pos.symbol}) Net PnL ${net_partial:+.2f}",
        )
        return pos

    def refill_paper_wallet(self, target_equity_usd: float = 10000.0) -> RiskState:
        """Reset/refill the local Paper test wallet equity to target_equity_usd and clear paper locks."""
        st = self._risk.state
        st.equity_usd = round(float(target_equity_usd), 2)
        st.starting_day_equity_usd = st.equity_usd
        st.high_water_mark_usd = st.equity_usd
        st.drawdown_from_hwm_pct = 0.0
        st.drawdown_tier = "green"
        st.hwm_red_locked = False
        st.daily_pnl_usd = 0.0
        st.daily_loss_pct = 0.0
        st.daily_limit_breached = False
        st.paused = False
        st.kill_switch_active = False
        st.last_reason = "Paper test wallet refilled"
        st.updated_at = utc_now()
        self._repo.save_risk_state(st)
        self._audit("INFO", "PAPER_WALLET_REFILLED", f"Refilled local paper test wallet to ${st.equity_usd:,.2f}.")
        return st

    def open_arbitrage_position(
        self,
        opp: ArbitrageOpportunity,
        override_notional_usd: Optional[float] = None,
    ) -> Tuple[Optional[PaperPosition], TradeTicket, str]:
        ticket = SmartArbitrageV2Engine.opportunity_to_ticket(opp, ExecutionMode.PAPER)
        if override_notional_usd is not None and override_notional_usd > 0.0:
            ratio = override_notional_usd / max(1e-6, ticket.notional_usd)
            ticket.notional_usd = round(override_notional_usd, 2)
            ticket.quantity = round(ticket.quantity * ratio, 8)

        open_positions = self._repo.list_positions(open_only=True)
        approved, reason = self._risk.approve_ticket(ticket, open_positions)
        if not approved:
            self._audit("WARNING", "PAPER_ARB_REJECTED", f"{opp.symbol}: {reason}")
            return None, ticket, reason

        plan = build_maker_taker_execution_plan(opp.long_leg, opp.short_leg)
        notional = ticket.notional_usd

        long_qty = round(notional / opp.long_leg.vwap_price, 8)
        short_qty = round(notional / opp.short_leg.vwap_price, 8)
        long_fee_usd = round(notional * opp.long_leg.fee_rate, 6)
        short_fee_usd = round(notional * opp.short_leg.fee_rate, 6)

        long_leg = PaperLeg(
            exchange=opp.long_leg.exchange,
            symbol=opp.symbol,
            market_type=opp.long_leg.market_type,
            side=OrderSide.BUY,
            order_type=opp.long_leg.order_type,
            entry_price=opp.long_leg.vwap_price,
            current_price=opp.long_leg.vwap_price,
            quantity=long_qty,
            notional_usd=notional,
            leverage=opp.long_leg.leverage,
            fee_paid_usd=long_fee_usd,
            liquidation_price=estimate_liquidation_price(
                OrderSide.BUY, opp.long_leg.vwap_price, opp.long_leg.leverage, opp.long_leg.market_type
            ),
            status=OrderStatus.FILLED,
        )
        short_leg = PaperLeg(
            exchange=opp.short_leg.exchange,
            symbol=opp.symbol,
            market_type=opp.short_leg.market_type,
            side=OrderSide.SELL,
            order_type=opp.short_leg.order_type,
            entry_price=opp.short_leg.vwap_price,
            current_price=opp.short_leg.vwap_price,
            quantity=short_qty,
            notional_usd=notional,
            leverage=opp.short_leg.leverage,
            fee_paid_usd=short_fee_usd,
            liquidation_price=estimate_liquidation_price(
                OrderSide.SELL, opp.short_leg.vwap_price, opp.short_leg.leverage, opp.short_leg.market_type
            ),
            status=OrderStatus.FILLED,
        )

        # Compute initial min liquidation distance across futures legs
        liq_distances = [
            d
            for leg in (long_leg, short_leg)
            if (d := compute_liquidation_distance_pct(leg.side, leg.current_price, leg.liquidation_price)) is not None
        ]
        min_liq_dist = min(liq_distances) if liq_distances else None

        pos = PaperPosition(
            ticket_id=ticket.ticket_id,
            strategy_kind=opp.strategy_kind,
            symbol=opp.symbol,
            side=PositionSide.DELTA_NEUTRAL,
            status=PositionStatus.OPEN,
            leg_state=LegExecutionState.BOTH_FILLED,
            legs=[long_leg, short_leg],
            notional_usd=notional,
            total_fees_usd=round(long_fee_usd + short_fee_usd, 6),
            unrealized_pnl_usd=round(-(long_fee_usd + short_fee_usd), 6),
            liquidation_distance_pct=min_liq_dist,
        )

        self._repo.save_ticket(ticket)
        self._repo.save_position(pos)
        self._risk.sync_open_positions(self._repo.list_positions(open_only=True))
        self._audit(
            "INFO",
            "PAPER_ARB_OPENED",
            f"Opened {pos.position_id} ({opp.symbol} ${notional:,.0f}) | {plan.rationale}",
        )
        return pos, ticket, "OPENED"

    def open_directional_position(
        self,
        signal: DirectionalSignal,
        notional_override_usd: Optional[float] = None,
    ) -> Tuple[Optional[PaperPosition], TradeTicket, str]:
        open_positions = self._repo.list_positions(open_only=True)
        current_exposure = sum(p.notional_usd for p in open_positions)
        notional = (
            notional_override_usd
            if (notional_override_usd is not None and notional_override_usd > 0.0)
            else self._risk.calculate_directional_notional(
                entry_price=signal.entry_price,
                stop_loss=signal.stop_loss,
                strategy_kind=signal.strategy_kind,
                current_exposure_usd=current_exposure,
            )
        )

        ex_cfg = self._config.exchanges.exchanges.get(signal.exchange)
        is_maker = signal.order_type.value == "limit_maker"
        fee_rate = (
            (ex_cfg.futures_maker_fee if is_maker else ex_cfg.futures_taker_fee)
            if ex_cfg is not None
            else 0.0005
        )
        qty = round(notional / signal.entry_price, 8) if signal.entry_price > 0 else 0.0
        lev = min(2.0, self._risk.max_leverage_for(signal.strategy_kind))

        ticket = TradeTicket(
            strategy_kind=signal.strategy_kind,
            mode=ExecutionMode.PAPER,
            symbol=signal.symbol,
            title=f"{signal.strategy_kind.value.upper()} [{signal.timeframe}] {signal.side.value.upper()} on {signal.exchange.upper()}",
            side=signal.side,
            primary_exchange=signal.exchange,
            entry_price=signal.entry_price,
            notional_usd=notional,
            quantity=qty,
            leverage=lev,
            stop_loss=signal.stop_loss,
            take_profit=signal.take_profit,
            estimated_fee_pct=round(2.0 * fee_rate * 100.0, 4),
            expected_edge_pct=round(abs(signal.take_profit - signal.entry_price) / signal.entry_price * 100.0, 3),
            defense_summary=[signal.reason],
        )

        approved, reason = self._risk.approve_ticket(ticket, open_positions)
        if not approved:
            self._audit("WARNING", "PAPER_DIR_REJECTED", f"{signal.symbol}: {reason}")
            return None, ticket, reason

        order_side = OrderSide.BUY if signal.side == PositionSide.LONG else OrderSide.SELL
        fee_usd = round(notional * fee_rate, 6)
        leg = PaperLeg(
            exchange=signal.exchange,
            symbol=signal.symbol,
            market_type=MarketType.FUTURES,
            side=order_side,
            order_type=signal.order_type,
            entry_price=signal.entry_price,
            current_price=signal.entry_price,
            quantity=qty,
            notional_usd=notional,
            leverage=lev,
            fee_paid_usd=fee_usd,
            liquidation_price=estimate_liquidation_price(order_side, signal.entry_price, lev, MarketType.FUTURES),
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
            notional_usd=notional,
            total_fees_usd=fee_usd,
            unrealized_pnl_usd=round(-fee_usd, 6),
            liquidation_distance_pct=compute_liquidation_distance_pct(
                leg.side, leg.current_price, leg.liquidation_price
            ),
        )

        self._repo.save_ticket(ticket)
        self._repo.save_position(pos)
        self._risk.sync_open_positions(self._repo.list_positions(open_only=True))
        self._audit("INFO", "PAPER_DIR_OPENED", f"Opened {pos.position_id} {signal.symbol} {signal.side.value}")
        return pos, ticket, "OPENED"

    def mark_to_market(
        self,
        snapshots_by_symbol: Dict[str, List[MarketVenueSnapshot]],
        accrue_funding_fraction: float = 0.0,
    ) -> List[PaperPosition]:
        """Match pending local Limit orders, update live unrealized PnL, enforce SL/TP, and trigger Auto Emergency Close."""
        # 0. Match open local pending Limit orders against live market prices
        for lim in self._repo.list_pending_orders(open_only=True):
            venues = snapshots_by_symbol.get(lim.symbol, [])
            matched_venue = next(
                (v for v in venues if v.exchange == lim.exchange and v.market_type == MarketType.FUTURES),
                next((v for v in venues if v.ticker.last_price > 0.0), None),
            )
            if matched_venue is None:
                continue
            ask_px = matched_venue.orderbook.best_ask or matched_venue.ticker.ask or matched_venue.ticker.last_price
            bid_px = matched_venue.orderbook.best_bid or matched_venue.ticker.bid or matched_venue.ticker.last_price
            should_fill = (
                (lim.side == PositionSide.LONG and ask_px > 0.0 and ask_px <= lim.limit_price)
                or (lim.side == PositionSide.SHORT and bid_px > 0.0 and bid_px >= lim.limit_price)
            )
            if should_fill:
                lim.status = "filled"
                self._repo.save_pending_order(lim)
                self._fill_manual_entry(
                    exchange=lim.exchange,
                    symbol=lim.symbol,
                    side=lim.side,
                    fill_price=lim.limit_price,
                    notional_usd=lim.notional_usd,
                    quantity=lim.quantity,
                    leverage=lim.leverage,
                    is_maker=True,
                    take_profit=lim.take_profit,
                    stop_loss=lim.stop_loss,
                    note=lim.note or "Limit Order Filled",
                )

        open_positions = self._repo.list_positions(open_only=True)
        updated: List[PaperPosition] = []
        alert_dist = self._config.risk.emergency_and_defenses.liquidation_distance_alert_pct

        for pos in open_positions:
            venues = snapshots_by_symbol.get(pos.symbol, [])
            venue_map = {(v.exchange, v.market_type): v for v in venues}

            total_unrealized = 0.0
            step_funding_usd = 0.0
            funding_checked = False
            for leg in pos.legs:
                venue = venue_map.get((leg.exchange, leg.market_type))
                if venue is not None:
                    close_side = OrderSide.SELL if leg.side == OrderSide.BUY else OrderSide.BUY
                    vwap_est = estimate_vwap_execution(venue.orderbook, close_side, leg.notional_usd)
                    if vwap_est.vwap_price > 0.0:
                        leg.current_price = vwap_est.vwap_price
                    elif venue.ticker.last_price > 0.0:
                        leg.current_price = venue.ticker.last_price

                    # Funding accrual on futures legs
                    if (
                        accrue_funding_fraction > 0.0
                        and leg.market_type == MarketType.FUTURES
                        and venue.funding is not None
                    ):
                        # Short receives positive funding; Long pays positive funding
                        sign = 1.0 if leg.side == OrderSide.SELL else -1.0
                        delta_f = sign * leg.notional_usd * venue.funding.funding_rate * accrue_funding_fraction
                        step_funding_usd += delta_f
                        funding_checked = True
                        pos.funding_accrued_usd = round(pos.funding_accrued_usd + delta_f, 6)

                if leg.side == OrderSide.BUY:
                    leg_pnl = (leg.current_price - leg.entry_price) * leg.quantity
                else:
                    leg_pnl = (leg.entry_price - leg.current_price) * leg.quantity
                total_unrealized += leg_pnl

            pos.unrealized_pnl_usd = round(total_unrealized + pos.funding_accrued_usd - pos.total_fees_usd, 4)

            # V3.1 Excursion tracking (MAE/MFE): Basis % for Arbitrage, price move % for Directional
            if len(pos.legs) == 1 and pos.legs[0].entry_price > 0.0:
                leg0 = pos.legs[0]
                if pos.side == PositionSide.LONG:
                    excursion_pct = ((leg0.current_price - leg0.entry_price) / leg0.entry_price) * 100.0
                else:
                    excursion_pct = ((leg0.entry_price - leg0.current_price) / leg0.entry_price) * 100.0
            else:
                excursion_pct = (total_unrealized / max(1.0, pos.notional_usd)) * 100.0
            pos.mae_pct = round(min(pos.mae_pct, excursion_pct), 4)
            pos.mfe_pct = round(max(pos.mfe_pct, excursion_pct), 4)

            # Layer 3: Auto Emergency Close.
            # Multi-leg Arbitrage enforces the strict configured 20% liquidation buffer;
            # single-leg Leveraged Directional/Manual positions scale buffer proportionally to leverage while obeying Hard SL.
            eff_alert_dist = alert_dist
            if len(pos.legs) == 1 and pos.legs[0].leverage > 3.0:
                eff_alert_dist = min(alert_dist, max(1.5, 25.0 / pos.legs[0].leverage))
            should_emergency, min_dist, emergency_reason = evaluate_emergency_close_trigger(pos, eff_alert_dist)
            pos.liquidation_distance_pct = min_dist
            if min_dist is not None:
                pos.min_liquidation_distance_pct = (
                    min_dist
                    if pos.min_liquidation_distance_pct is None
                    else min(pos.min_liquidation_distance_pct, min_dist)
                )
            if should_emergency:
                closed = self._finalize_close(pos, PositionStatus.EMERGENCY_CLOSED, emergency_reason)
                updated.append(closed)
                continue

            # V3.3 Arbitrage Smart Exit: (1) Early Spread TP >= 2.5x round-trip friction, (2) 2-period negative funding
            if len(pos.legs) >= 2 and pos.side == PositionSide.DELTA_NEUTRAL:
                est_roundtrip_friction = max(0.5, pos.total_fees_usd * 2.0)
                net_spread_profit = total_unrealized - est_roundtrip_friction
                if net_spread_profit >= 2.5 * est_roundtrip_friction:
                    closed = self._finalize_close(
                        pos,
                        PositionStatus.CLOSED,
                        f"Early Spread Take-Profit (+${net_spread_profit:.2f} >= 2.5x friction ${est_roundtrip_friction:.2f})",
                    )
                    updated.append(closed)
                    continue

                if funding_checked:
                    if step_funding_usd < 0.0:
                        pos.consecutive_neg_funding_periods += 1
                    elif step_funding_usd > 0.0:
                        pos.consecutive_neg_funding_periods = 0
                    if pos.consecutive_neg_funding_periods >= 2:
                        closed = self._finalize_close(
                            pos,
                            PositionStatus.CLOSED,
                            "Early Funding Reversal Exit (2 consecutive negative funding periods)",
                        )
                        updated.append(closed)
                        continue

            # Hard Stop Loss / Take Profit for single-leg directional positions
            if len(pos.legs) == 1 and (pos.stop_loss is not None or pos.take_profit is not None):
                px = pos.legs[0].current_price
                hit_reason = ""
                if pos.side == PositionSide.LONG:
                    if pos.stop_loss is not None and px <= pos.stop_loss:
                        hit_reason = f"Hard Stop Loss hit ({px:.6g} <= {pos.stop_loss:.6g})"
                    elif pos.take_profit is not None and px >= pos.take_profit:
                        hit_reason = f"Take Profit hit ({px:.6g} >= {pos.take_profit:.6g})"
                elif pos.side == PositionSide.SHORT:
                    if pos.stop_loss is not None and px >= pos.stop_loss:
                        hit_reason = f"Hard Stop Loss hit ({px:.6g} >= {pos.stop_loss:.6g})"
                    elif pos.take_profit is not None and px <= pos.take_profit:
                        hit_reason = f"Take Profit hit ({px:.6g} <= {pos.take_profit:.6g})"

                if hit_reason:
                    closed = self._finalize_close(pos, PositionStatus.CLOSED, hit_reason)
                    updated.append(closed)
                    continue

            self._repo.save_position(pos)
            updated.append(pos)

        self._risk.sync_open_positions(self._repo.list_positions(open_only=True))
        return updated

    def mark_to_market_prices(self, live_prices: Dict[str, float]) -> int:
        """Fast 1-second tick update matching pending Limit orders and single-leg Hard SL/TP without full L2 snapshots."""
        if not live_prices:
            return 0
        changes = 0
        # 1. Check pending limit orders against sub-second live prices
        pending_list = self._repo.list_pending_orders(open_only=True)
        self._has_pending_orders_cache = bool(pending_list)
        for lim in pending_list:
            px = live_prices.get(lim.symbol)
            if px is None or px <= 0.0:
                continue
            triggered = (
                (lim.side == PositionSide.LONG and px <= lim.limit_price)
                or (lim.side == PositionSide.SHORT and px >= lim.limit_price)
            )
            if triggered:
                lim.status = "filled"
                self._repo.save_pending_order(lim)
                self._fill_manual_entry(
                    exchange=lim.exchange,
                    symbol=lim.symbol,
                    side=lim.side,
                    fill_price=lim.limit_price,
                    notional_usd=lim.notional_usd,
                    quantity=lim.quantity,
                    leverage=lim.leverage,
                    is_maker=True,
                    take_profit=lim.take_profit,
                    stop_loss=lim.stop_loss,
                    note=f"Limit filled @ {lim.limit_price:g} (1s WS)",
                )
                changes += 1
        if changes > 0:
            self._has_pending_orders_cache = bool(self._repo.list_pending_orders(open_only=True))

        # 2. Update single-leg open positions PnL + Hard SL/TP triggers
        open_positions = self._repo.list_positions(open_only=True)
        for pos in open_positions:
            if len(pos.legs) != 1:
                continue
            px = live_prices.get(pos.symbol)
            if px is None or px <= 0.0:
                continue
            leg = pos.legs[0]
            leg.current_price = px
            leg_pnl = (px - leg.entry_price) * leg.quantity if leg.side == OrderSide.BUY else (leg.entry_price - px) * leg.quantity
            pos.unrealized_pnl_usd = round(leg_pnl + pos.funding_accrued_usd - pos.total_fees_usd, 4)

            hit_reason = ""
            if pos.side == PositionSide.LONG:
                if pos.stop_loss is not None and px <= pos.stop_loss:
                    hit_reason = f"Hard Stop Loss hit ({px:.6g} <= {pos.stop_loss:.6g})"
                elif pos.take_profit is not None and px >= pos.take_profit:
                    hit_reason = f"Take Profit hit ({px:.6g} >= {pos.take_profit:.6g})"
            elif pos.side == PositionSide.SHORT:
                if pos.stop_loss is not None and px >= pos.stop_loss:
                    hit_reason = f"Hard Stop Loss hit ({px:.6g} >= {pos.stop_loss:.6g})"
                elif pos.take_profit is not None and px <= pos.take_profit:
                    hit_reason = f"Take Profit hit ({px:.6g} <= {pos.take_profit:.6g})"

            if hit_reason:
                self._finalize_close(pos, PositionStatus.CLOSED, hit_reason)
                changes += 1
            else:
                self._repo.save_position(pos)
        if changes > 0:
            self._risk.sync_open_positions(self._repo.list_positions(open_only=True))
        return changes

    def close_position(self, position_id: str, reason: str = "Manual close") -> Optional[PaperPosition]:
        pos = self._repo.get_position(position_id)
        if pos is None or pos.status != PositionStatus.OPEN:
            return None
        return self._finalize_close(pos, PositionStatus.CLOSED, reason)

    def close_all_positions(self, reason: str = "Kill Switch / Close All") -> List[PaperPosition]:
        open_positions = self._repo.list_positions(open_only=True)
        closed_list: List[PaperPosition] = []
        for pos in open_positions:
            closed_list.append(self._finalize_close(pos, PositionStatus.EMERGENCY_CLOSED, reason))
        self._risk.sync_open_positions([])
        return closed_list

    def _finalize_close(
        self,
        pos: PaperPosition,
        final_status: PositionStatus,
        reason: str,
    ) -> PaperPosition:
        gross_pnl = 0.0
        exit_fees = 0.0
        for leg in pos.legs:
            ex_cfg = self._config.exchanges.exchanges.get(leg.exchange)
            if ex_cfg is not None:
                fee_rate = (
                    ex_cfg.spot_taker_fee
                    if leg.market_type == MarketType.SPOT
                    else ex_cfg.futures_taker_fee
                )
            else:
                fee_rate = 0.0005
            exit_notional = leg.current_price * leg.quantity
            fee_usd = exit_notional * fee_rate
            exit_fees += fee_usd
            leg.fee_paid_usd = round(leg.fee_paid_usd + fee_usd, 6)
            leg.status = (
                OrderStatus.EMERGENCY_CLOSED
                if final_status == PositionStatus.EMERGENCY_CLOSED
                else OrderStatus.FILLED
            )
            if leg.side == OrderSide.BUY:
                gross_pnl += (leg.current_price - leg.entry_price) * leg.quantity
            else:
                gross_pnl += (leg.entry_price - leg.current_price) * leg.quantity

        pos.total_fees_usd = round(pos.total_fees_usd + exit_fees, 6)
        pos.realized_pnl_usd = round(gross_pnl + pos.funding_accrued_usd - pos.total_fees_usd, 4)
        pos.unrealized_pnl_usd = 0.0
        pos.status = final_status
        pos.leg_state = (
            LegExecutionState.EMERGENCY_CLOSED
            if final_status == PositionStatus.EMERGENCY_CLOSED
            else LegExecutionState.BOTH_FILLED
        )
        pos.close_reason = reason
        pos.closed_at = utc_now()

        self._repo.save_position(pos)
        self._risk.record_realized_pnl(
            pos.realized_pnl_usd,
            reason=reason,
            symbol=pos.symbol,
            strategy_kind=pos.strategy_kind,
        )
        self._risk.sync_open_positions(self._repo.list_positions(open_only=True))
        level = "CRITICAL" if final_status == PositionStatus.EMERGENCY_CLOSED else "INFO"
        self._audit(
            level,
            "PAPER_POS_CLOSED",
            f"Closed {pos.position_id} ({pos.symbol}) Net PnL ${pos.realized_pnl_usd:+.2f} | {reason}",
        )
        if self._on_position_closed is not None:
            try:
                self._on_position_closed(pos, reason)
            except Exception as exc:
                logger.warning("on_position_closed telemetry hook failed safely: %s", exc)
        return pos

    def _audit(self, level: str, event_type: str, message: str) -> None:
        self._repo.add_audit_log(
            AuditLogEntry(
                level=level,
                component="paper_engine",
                event_type=event_type,
                message=message,
            )
        )
