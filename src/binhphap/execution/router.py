"""Unified Execution Router orchestrating Paper, Signal (Telegram manual), and guarded Live modes."""

from __future__ import annotations

import logging
from typing import Dict, List, Optional, Tuple

from binhphap.ai.advisor import AIAdvisor
from binhphap.config.settings import AppConfig
from binhphap.core.domain import (
    ArbitrageOpportunity,
    AuditLogEntry,
    BTCMacroContext,
    CouncilDecision,
    DirectionalSignal,
    MarketVenueSnapshot,
    OrderBookSnapshot,
    PaperPosition,
    TradeTicket,
    utc_now,
)
from binhphap.core.enums import DefenseSeverity, ExecutionMode, MarketRegime, PositionSide
from binhphap.execution.live_engine import LiveExecutionEngine
from binhphap.execution.paper_engine import PaperTradingEngine
from binhphap.learning.features import compute_trade_utility, is_arbitrage_strategy
from binhphap.learning.gate import LearningGate
from binhphap.learning.models import LearningDecision, TradeTelemetryRecord
from binhphap.notifications.telegram_bot import TelegramController
from binhphap.risk.manager import RiskManager
from binhphap.storage.repository import StorageRepository
from binhphap.strategies.arbitrage_v2 import SmartArbitrageV2Engine

logger = logging.getLogger("binhphap.execution.router")


class ExecutionRouter:
    """Single routing layer ensuring all 4 modes share identical Risk, Defense, AI, and Telegram pipelines."""

    def __init__(
        self,
        config: AppConfig,
        repo: StorageRepository,
        risk_manager: RiskManager,
        paper_engine: PaperTradingEngine,
        telegram: TelegramController,
        ai_advisor: AIAdvisor,
        live_engine: Optional[LiveExecutionEngine] = None,
        learning_gate: Optional[LearningGate] = None,
    ) -> None:
        self._config = config
        self._repo = repo
        self._risk = risk_manager
        self._paper = paper_engine
        self._live = live_engine
        self._telegram = telegram
        self._ai = ai_advisor
        self._learning_gate = learning_gate
        self._mode: ExecutionMode = config.env.execution_mode
        self._pending_directional = set()

    @property
    def mode(self) -> ExecutionMode:
        return self._mode

    def set_mode(self, new_mode: ExecutionMode) -> Tuple[bool, str]:
        if new_mode == ExecutionMode.LIVE and self._risk.state.hwm_red_locked:
            return (
                False,
                "LIVE mode is locked by HWM RED circuit breaker (>12% drawdown). "
                "Complete post-mortem and call audited HWM reset first.",
            )
        if new_mode == ExecutionMode.LIVE and not self._config.env.live_trading_enabled:
            return (
                False,
                "LIVE mode is locked by LIVE_TRADING_ENABLED=false. "
                "Verify API keys (Withdraw OFF) and enable explicitly in .env.",
            )
        self._mode = new_mode
        self._repo.add_audit_log(
            AuditLogEntry(
                level="INFO",
                component="execution_router",
                event_type="MODE_CHANGED",
                message=f"Execution mode switched to {new_mode.value.upper()}",
            )
        )
        return True, f"Execution mode set to {new_mode.value.upper()}"

    @staticmethod
    def _btc_context_to_feature_dict(
        btc_context: Optional[BTCMacroContext],
        alt_1h_return_pct: Optional[float] = None,
    ) -> Optional[Dict[str, Optional[float]]]:
        if btc_context is None:
            return None
        bias_num = (
            1.0
            if btc_context.btc_1h_trend_bias == "bullish"
            else (-1.0 if btc_context.btc_1h_trend_bias == "bearish" else 0.0)
        )
        rs = (
            round(alt_1h_return_pct - btc_context.btc_1h_return_pct, 5)
            if alt_1h_return_pct is not None
            else None
        )
        return {
            "btc_15m_return_pct": btc_context.btc_15m_return_pct,
            "btc_15m_zscore": btc_context.btc_15m_zscore,
            "btc_1h_trend_bias": bias_num,
            "alt_relative_strength_vs_btc": rs,
        }

    async def dispatch_arbitrage_ticket(
        self,
        opp: ArbitrageOpportunity,
        execute_paper: bool = True,
        broadcast_telegram: bool = True,
        notional_usd: Optional[float] = None,
        venues: Optional[List[MarketVenueSnapshot]] = None,
        council: Optional[CouncilDecision] = None,
        regime: MarketRegime = MarketRegime.UNKNOWN,
        btc_context: Optional[BTCMacroContext] = None,
    ) -> Tuple[Optional[PaperPosition], TradeTicket, str]:
        """Process an arbitrage opportunity through LearningGate, AI briefing, Telegram, and Paper/Live."""
        learning_decision: Optional[LearningDecision] = None
        if self._learning_gate is not None:
            learning_decision = self._learning_gate.evaluate_arbitrage(
                opp=opp,
                venues=venues,
                council=council,
                regime=regime,
                btc_context=self._btc_context_to_feature_dict(btc_context),
            )

        effective_notional = notional_usd
        base_notional = notional_usd if (notional_usd is not None and notional_usd > 0.0) else opp.long_leg.notional_usd
        if learning_decision is not None and learning_decision.size_multiplier < 0.999 and learning_decision.allow:
            effective_notional = round(base_notional * learning_decision.size_multiplier, 2)

        ticket = SmartArbitrageV2Engine.opportunity_to_ticket(opp, self._mode)
        if effective_notional is not None and effective_notional > 0.0:
            ratio = effective_notional / max(1e-6, ticket.notional_usd)
            ticket.notional_usd = round(effective_notional, 2)
            ticket.quantity = round(ticket.quantity * ratio, 8)

        # Out-of-band optional AI context briefing (fail-safe: never blocks)
        ai_note = await self._ai.brief_trade_ticket(ticket)
        if ai_note:
            ticket.ai_briefing = ai_note
            ticket.ai_provider = self._config.env.ai_provider

        self._repo.save_ticket(ticket)

        # Always alert Telegram on RED_ALERT anomaly or when broadcast enabled
        if broadcast_telegram or opp.overall_severity == DefenseSeverity.RED_ALERT:
            await self._telegram.send_ticket(ticket)

        if learning_decision is not None and not learning_decision.allow:
            self._record_open_telemetry(
                pos=None,
                ticket=ticket,
                source="shadow",
                regime=regime,
                decision=learning_decision,
                council=council,
                expected_slippage_bps=max(opp.long_leg.slippage_bps, opp.short_leg.slippage_bps),
                expected_funding_daily_pct=opp.funding_diff_daily_pct,
                status="shadow_blocked",
            )
            return None, ticket, "LEARNING_GATE_BLOCKED"

        if self._mode == ExecutionMode.SIGNAL or not execute_paper:
            return None, ticket, "SIGNAL_DISPATCHED"

        if self._mode == ExecutionMode.LIVE:
            if self._live is None:
                return None, ticket, "LIVE engine unavailable; ticket logged & sent to Telegram."
            pos, live_ticket, live_status = await self._live.execute_arbitrage(
                opp=opp,
                override_notional_usd=effective_notional,
            )
            if ai_note:
                live_ticket.ai_briefing = ai_note
                live_ticket.ai_provider = self._config.env.ai_provider
                self._repo.save_ticket(live_ticket)
            if pos is not None:
                self._record_open_telemetry(
                    pos=pos,
                    ticket=live_ticket,
                    source="live",
                    regime=regime,
                    decision=learning_decision,
                    council=council,
                    expected_slippage_bps=max(opp.long_leg.slippage_bps, opp.short_leg.slippage_bps),
                    expected_funding_daily_pct=opp.funding_diff_daily_pct,
                )
            return pos, live_ticket, live_status

        if opp.semi_auto_recommended:
            return (
                None,
                ticket,
                "SEMI_AUTO_ALERT: MEXC 0%-fee manual entry recommended; ticket sent to Telegram.",
            )

        pos, paper_ticket, status_msg = self._paper.open_arbitrage_position(
            opp, override_notional_usd=effective_notional
        )
        if ai_note:
            paper_ticket.ai_briefing = ai_note
            paper_ticket.ai_provider = self._config.env.ai_provider
            self._repo.save_ticket(paper_ticket)
        if pos is not None:
            self._record_open_telemetry(
                pos=pos,
                ticket=paper_ticket,
                source="paper",
                regime=regime,
                decision=learning_decision,
                council=council,
                expected_slippage_bps=max(opp.long_leg.slippage_bps, opp.short_leg.slippage_bps),
                expected_funding_daily_pct=opp.funding_diff_daily_pct,
            )
        return pos, paper_ticket, status_msg

    async def dispatch_directional_signal(
        self,
        signal: DirectionalSignal,
        execute_paper: bool = True,
        broadcast_telegram: bool = True,
        notional_override_usd: Optional[float] = None,
        orderbook: Optional[OrderBookSnapshot] = None,
        council: Optional[CouncilDecision] = None,
        btc_context: Optional[BTCMacroContext] = None,
        alt_1h_return_pct: Optional[float] = None,
    ) -> Tuple[Optional[PaperPosition], TradeTicket, str]:
        """Process a directional/scalp/mean-reversion signal through LearningGate, Risk, AI, Telegram, and Paper."""
        open_positions = self._repo.list_positions(open_only=True)
        current_exposure = sum(p.notional_usd for p in open_positions)
        ex_cfg = self._config.exchanges.exchanges.get(signal.exchange)
        is_maker = signal.order_type.value == "limit_maker"
        maker_fee = ex_cfg.futures_maker_fee if ex_cfg is not None else 0.0002
        taker_fee = ex_cfg.futures_taker_fee if ex_cfg is not None else 0.0005
        fee_rate = maker_fee if is_maker else taker_fee

        learning_decision: Optional[LearningDecision] = None
        if self._learning_gate is not None:
            learning_decision = self._learning_gate.evaluate_directional(
                signal=signal,
                orderbook=orderbook,
                maker_fee_rate=maker_fee,
                taker_fee_rate=taker_fee,
                btc_context=self._btc_context_to_feature_dict(btc_context, alt_1h_return_pct),
            )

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
        if learning_decision is not None and learning_decision.size_multiplier < 0.999 and learning_decision.allow:
            notional = round(notional * learning_decision.size_multiplier, 2)

        ticket = TradeTicket(
            strategy_kind=signal.strategy_kind,
            mode=self._mode,
            symbol=signal.symbol,
            title=f"{signal.strategy_kind.value.upper()} [{signal.timeframe}] {signal.side.value.upper()} ({signal.exchange.upper()})",
            side=signal.side,
            primary_exchange=signal.exchange,
            entry_price=signal.entry_price,
            notional_usd=notional,
            quantity=round(notional / signal.entry_price, 8) if signal.entry_price > 0 else 0.0,
            leverage=min(2.0, self._risk.max_leverage_for(signal.strategy_kind)),
            stop_loss=signal.stop_loss,
            take_profit=signal.take_profit,
            estimated_fee_pct=round(2.0 * fee_rate * 100.0, 4),
            expected_edge_pct=round(abs(signal.take_profit - signal.entry_price) / signal.entry_price * 100.0, 3),
            defense_summary=[signal.reason],
        )

        key = (signal.symbol, signal.side)
        opening = execute_paper and self._mode != ExecutionMode.SIGNAL
        if opening:
            if key in self._pending_directional or any((p.symbol, p.side) == key for p in open_positions):
                return None, ticket, "SAME_SIDE_POSITION_OPEN"
            # Reserve before the first await, including AI and notification latency.
            self._pending_directional.add(key)
        try:
            ai_note = await self._ai.brief_trade_ticket(ticket)
            if ai_note:
                ticket.ai_briefing = ai_note
                ticket.ai_provider = self._config.env.ai_provider

            self._repo.save_ticket(ticket)
            if broadcast_telegram:
                await self._telegram.send_ticket(ticket)

            if learning_decision is not None and not learning_decision.allow:
                self._record_open_telemetry(
                    pos=None,
                    ticket=ticket,
                    source="shadow",
                    regime=signal.regime,
                    decision=learning_decision,
                    council=council,
                    maker_fill_ratio=1.0 if is_maker else 0.0,
                    status="shadow_blocked",
                )
                return None, ticket, "LEARNING_GATE_BLOCKED"

            if self._mode == ExecutionMode.SIGNAL or not execute_paper:
                return None, ticket, "SIGNAL_DISPATCHED"

            if self._mode == ExecutionMode.LIVE:
                if self._live is None:
                    return None, ticket, "LIVE engine unavailable; ticket dispatched to Telegram."
                pos, live_status = await self._live.execute_directional(signal=signal, ticket=ticket)
                if pos is not None:
                    self._record_open_telemetry(
                        pos=pos,
                        ticket=ticket,
                        source="live",
                        regime=signal.regime,
                        decision=learning_decision,
                        council=council,
                        maker_fill_ratio=1.0 if is_maker else 0.0,
                    )
                return pos, ticket, live_status

            effective_dir_notional = notional if (learning_decision is not None and learning_decision.size_multiplier < 0.999) else notional_override_usd
            pos, paper_ticket, status_msg = self._paper.open_directional_position(
                signal, notional_override_usd=effective_dir_notional
            )
            if ai_note:
                paper_ticket.ai_briefing = ai_note
                paper_ticket.ai_provider = self._config.env.ai_provider
                self._repo.save_ticket(paper_ticket)
            if pos is not None:
                self._record_open_telemetry(
                    pos=pos,
                    ticket=paper_ticket,
                    source="paper",
                    regime=signal.regime,
                    decision=learning_decision,
                    council=council,
                    maker_fill_ratio=1.0 if is_maker else 0.0,
                )
            return pos, paper_ticket, status_msg
        finally:
            if opening:
                self._pending_directional.discard(key)

    def _compute_concurrent_same_side(self, side: PositionSide, exclude_position_id: Optional[str] = None) -> int:
        """V3.1 (#008) correlation count across active open positions."""
        open_positions = self._repo.list_positions(open_only=True)
        count = 1
        for p in open_positions:
            if exclude_position_id and p.position_id == exclude_position_id:
                continue
            if side == PositionSide.DELTA_NEUTRAL and p.side == PositionSide.DELTA_NEUTRAL:
                count += 1
            elif side in (PositionSide.LONG, PositionSide.SHORT) and p.side == side:
                count += 1
        return count

    def _record_open_telemetry(
        self,
        pos: Optional[PaperPosition],
        ticket: TradeTicket,
        source: str,
        regime: MarketRegime,
        decision: Optional[LearningDecision],
        council: Optional[CouncilDecision],
        expected_slippage_bps: Optional[float] = None,
        expected_funding_daily_pct: Optional[float] = None,
        maker_fill_ratio: Optional[float] = None,
        status: str = "open",
    ) -> TradeTelemetryRecord:
        actual_fill = pos.legs[0].entry_price if (pos is not None and pos.legs) else ticket.entry_price
        expected_px = ticket.entry_price
        shortfall_bps = (
            round(abs(actual_fill - expected_px) / max(1e-9, expected_px) * 10000.0, 3)
            if expected_px > 0.0
            else 0.0
        )

        # Compute strategy-appropriate risk budget (directional SL risk vs arbitrage round-trip friction)
        if is_arbitrage_strategy(ticket.strategy_kind):
            fee_frac = max(0.0004, ticket.estimated_fee_pct / 100.0)
            slip_frac = (expected_slippage_bps or 5.0) / 10000.0 * 2.0
            risk_budget = round(max(0.5, ticket.notional_usd * (fee_frac + slip_frac)), 4)
        else:
            sl_dist = abs(ticket.entry_price - ticket.stop_loss) if ticket.stop_loss is not None else ticket.entry_price * 0.015
            risk_budget = round(max(1.0, sl_dist * ticket.quantity), 4)

        votes_payload = [v.model_dump(mode="json") for v in council.votes] if council is not None else []
        feats = dict(decision.features) if decision is not None else {}
        if expected_funding_daily_pct is not None and "funding_diff_daily_pct" not in feats:
            feats["funding_diff_daily_pct"] = round(expected_funding_daily_pct, 5)

        rec = TradeTelemetryRecord(
            position_id=pos.position_id if pos is not None else None,
            ticket_id=ticket.ticket_id,
            source=source,
            strategy_kind=ticket.strategy_kind,
            symbol=ticket.symbol,
            exchange=ticket.primary_exchange,
            secondary_exchange=ticket.secondary_exchange,
            regime=regime,
            status=status,
            entry_price=actual_fill,
            notional_usd=ticket.notional_usd,
            leverage=ticket.leverage,
            features=feats,
            council_votes=votes_payload,
            predicted_win_prob=decision.predicted_win_prob if decision is not None else None,
            bandit_score=decision.bandit_score if decision is not None else 0.5,
            size_multiplier=decision.size_multiplier if decision is not None else 1.0,
            model_version=decision.model_version if decision is not None else "cold_start_observe",
            risk_budget_usd=risk_budget,
            expected_entry_price=expected_px,
            actual_fill_price=actual_fill,
            expected_slippage_bps=expected_slippage_bps,
            implementation_shortfall_bps=shortfall_bps,
            maker_fill_ratio=maker_fill_ratio,
            concurrent_same_side_count=self._compute_concurrent_same_side(
                ticket.side,
                exclude_position_id=pos.position_id if pos is not None else None,
            ),
        )
        self._repo.save_telemetry(rec)
        if status == "shadow_blocked" and self._learning_gate is not None:
            self._learning_gate.on_trade_closed(rec)
        return rec

    def finalize_position_telemetry(self, pos: PaperPosition, reason: str) -> Optional[TradeTelemetryRecord]:
        """Close out TradeTelemetryRecord on position close and notify LearningGate."""
        rec = self._repo.get_telemetry_by_position(pos.position_id)
        closed_at = pos.closed_at or utc_now()
        hold_minutes = max(0.0, (closed_at - pos.opened_at).total_seconds() / 60.0)
        entry_px = pos.legs[0].entry_price if pos.legs else 0.0
        primary_ex = pos.legs[0].exchange if pos.legs else ""
        secondary_ex = pos.legs[1].exchange if len(pos.legs) > 1 else None

        if rec is None:
            rec = TradeTelemetryRecord(
                position_id=pos.position_id,
                ticket_id=pos.ticket_id,
                source="paper",
                strategy_kind=pos.strategy_kind,
                symbol=pos.symbol,
                exchange=primary_ex,
                secondary_exchange=secondary_ex,
                regime=MarketRegime.UNKNOWN,
                status="open",
                opened_at=pos.opened_at,
                entry_price=entry_px,
                notional_usd=pos.notional_usd,
                leverage=pos.legs[0].leverage if pos.legs else 1.0,
                expected_entry_price=entry_px,
                actual_fill_price=entry_px,
                implementation_shortfall_bps=0.0,
            )

        risk_b, r_mult, util = compute_trade_utility(
            strategy_kind=pos.strategy_kind,
            net_pnl_usd=pos.realized_pnl_usd,
            notional_usd=pos.notional_usd,
            entry_price=entry_px,
            stop_loss=pos.stop_loss,
            quantity=pos.legs[0].quantity if pos.legs else 0.0,
            expected_roundtrip_friction_usd=rec.risk_budget_usd,
        )

        # Normalize expected funding strictly to actual funding_cycles_held (#007)
        ex_cfg = self._config.exchanges.exchanges.get(secondary_ex or primary_ex)
        interval_hours = ex_cfg.default_funding_interval_hours if ex_cfg is not None else 8
        funding_cycles_held = round(hold_minutes / max(60.0, float(interval_hours) * 60.0), 4)
        daily_funding_pct = rec.features.get("funding_diff_daily_pct")
        funding_expected_usd: Optional[float] = None
        if daily_funding_pct is not None and is_arbitrage_strategy(pos.strategy_kind):
            funding_expected_usd = round(
                pos.notional_usd * (float(daily_funding_pct) / 100.0) * (hold_minutes / 1440.0),
                6,
            )

        rec.status = "closed"
        rec.closed_at = closed_at
        rec.net_pnl_usd = pos.realized_pnl_usd
        rec.return_pct = round((pos.realized_pnl_usd / max(1.0, pos.notional_usd)) * 100.0, 4)
        rec.hold_minutes = round(hold_minutes, 2)
        rec.exit_reason = reason
        rec.label_win = 1 if pos.realized_pnl_usd > 0.0 else 0
        rec.risk_budget_usd = rec.risk_budget_usd or risk_b
        rec.r_multiple = r_mult
        rec.utility_score = util
        rec.mae_pct = pos.mae_pct
        rec.mfe_pct = pos.mfe_pct
        rec.min_liquidation_distance_pct = pos.min_liquidation_distance_pct
        rec.funding_actual_usd = pos.funding_accrued_usd
        rec.funding_cycles_held = funding_cycles_held
        rec.funding_expected_usd = funding_expected_usd

        self._repo.save_telemetry(rec)
        if self._learning_gate is not None:
            self._learning_gate.on_trade_closed(rec)
        return rec
