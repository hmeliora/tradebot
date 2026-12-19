"""Isolated Risk Manager enforcing position sizing, leverage caps, daily loss lock, and Kill Switch."""

from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from typing import List, Optional, Tuple

from binhphap.config.models import RiskConfig
from binhphap.core.domain import AuditLogEntry, PaperPosition, RiskState, TradeTicket, utc_now
from binhphap.core.enums import DefenseSeverity, ExecutionMode, StrategyKind
from binhphap.storage.repository import StorageRepository

logger = logging.getLogger("binhphap.risk")


class RiskManager:
    """Authoritative gatekeeper for all trading modes (Paper, Signal, Live)."""

    def __init__(self, risk_cfg: RiskConfig, repo: StorageRepository) -> None:
        self._cfg = risk_cfg
        self._repo = repo
        loaded = repo.load_risk_state()
        if loaded is not None:
            self._state = loaded
            if self._state.high_water_mark_usd <= 0.0:
                self._state.high_water_mark_usd = max(
                    self._state.equity_usd,
                    risk_cfg.account.initial_paper_equity_usd,
                )
        else:
            initial_eq = risk_cfg.account.initial_paper_equity_usd
            self._state = RiskState(
                equity_usd=initial_eq,
                starting_day_equity_usd=initial_eq,
                high_water_mark_usd=initial_eq,
            )
            self._repo.save_risk_state(self._state)

    @property
    def state(self) -> RiskState:
        return self._state

    @property
    def config(self) -> RiskConfig:
        return self._cfg

    @staticmethod
    def is_core_strategy(strategy_kind: StrategyKind) -> bool:
        return strategy_kind in (StrategyKind.ARBITRAGE_FUNDING, StrategyKind.ARBITRAGE_SPREAD)

    def _refresh_hwm_tier(self) -> str:
        """Update High-Water-Mark drawdown tier (GREEN / YELLOW / ORANGE / RED >12%)."""
        if self._state.equity_usd > self._state.high_water_mark_usd:
            self._state.high_water_mark_usd = round(self._state.equity_usd, 4)

        hwm = max(1e-6, self._state.high_water_mark_usd)
        dd_pct = max(0.0, ((hwm - self._state.equity_usd) / hwm) * 100.0)
        self._state.drawdown_from_hwm_pct = round(dd_pct, 3)

        tiers = self._cfg.drawdown_tiers
        prev_tier = self._state.drawdown_tier
        if dd_pct >= tiers.red_dd_pct:
            new_tier = "red"
            if not self._state.hwm_red_locked:
                self._state.hwm_red_locked = True
                self._state.paused = True
                msg = (
                    f"HWM RED CIRCUIT BREAKER: Drawdown {dd_pct:.2f}% >= {tiers.red_dd_pct:.1f}% from "
                    f"HWM ${hwm:,.2f}. Live locked & engine forced to PAPER/PAUSED until audited reset."
                )
                self._state.last_reason = msg
                logger.critical(msg)
                self._audit("CRITICAL", "HWM_RED_CIRCUIT_BREAKER", msg)
        elif dd_pct >= tiers.orange_dd_pct:
            new_tier = "orange"
            if prev_tier != "orange":
                self._audit(
                    "WARNING",
                    "HWM_TIER_ORANGE",
                    f"Drawdown {dd_pct:.2f}% entered ORANGE tier (>= {tiers.orange_dd_pct:.1f}%): Satellite capped 50%, new Directional blocked.",
                )
        elif dd_pct >= tiers.yellow_dd_pct:
            new_tier = "yellow"
            if prev_tier == "green":
                self._audit(
                    "WARNING",
                    "HWM_TIER_YELLOW",
                    f"Drawdown {dd_pct:.2f}% entered YELLOW tier (>= {tiers.yellow_dd_pct:.1f}%): leverage -25%, size -30%.",
                )
        else:
            new_tier = "green"

        self._state.drawdown_tier = new_tier
        return new_tier

    def core_exposure_cap_usd(self) -> float:
        return round(
            self._cfg.position_sizing.max_total_exposure_usd
            * (self._cfg.capital_allocation.core_arb_max_exposure_pct / 100.0),
            2,
        )

    def satellite_exposure_cap_usd(self) -> float:
        base_cap = (
            self._cfg.position_sizing.max_total_exposure_usd
            * (self._cfg.capital_allocation.satellite_dir_max_exposure_pct / 100.0)
        )
        if self._state.drawdown_tier == "orange":
            base_cap *= self._cfg.drawdown_tiers.orange_satellite_cap_scale
        elif self._state.drawdown_tier == "red":
            base_cap = 0.0
        return round(base_cap, 2)

    def max_leverage_for(self, strategy_kind: StrategyKind) -> float:
        if self.is_core_strategy(strategy_kind):
            base = self._cfg.leverage.arbitrage_max_leverage
        elif strategy_kind == StrategyKind.MAKER_SCALP:
            base = self._cfg.leverage.scalp_max_leverage
        else:
            base = self._cfg.leverage.directional_max_leverage

        tier = self._state.drawdown_tier
        if tier == "yellow":
            return round(max(1.0, base * self._cfg.drawdown_tiers.yellow_leverage_scale), 2)
        if tier in ("orange", "red"):
            return round(max(1.0, base * 0.50), 2)
        return base

    def calculate_directional_notional(
        self,
        entry_price: float,
        stop_loss: float,
        strategy_kind: StrategyKind,
        current_exposure_usd: float = 0.0,
    ) -> float:
        """Compute risk-based notional size with V3.3 4-Tier HWM & Satellite 40% cap."""
        if entry_price <= 0.0 or stop_loss <= 0.0:
            return 0.0
        if self._state.hwm_red_locked or self._state.drawdown_tier == "red":
            return 0.0
        if self._state.drawdown_tier == "orange" and self._cfg.drawdown_tiers.orange_block_new_directional:
            return 0.0

        stop_dist_pct = abs(entry_price - stop_loss) / entry_price
        if stop_dist_pct <= 1e-6:
            return 0.0

        size_scale = (
            self._cfg.drawdown_tiers.yellow_size_scale
            if self._state.drawdown_tier == "yellow"
            else 1.0
        )
        risk_usd = self._state.equity_usd * (self._cfg.position_sizing.risk_per_trade_pct / 100.0) * size_scale
        raw_notional = risk_usd / stop_dist_pct
        max_lev = self.max_leverage_for(strategy_kind)
        leverage_cap = self._state.equity_usd * max_lev
        remaining_total = max(0.0, self._cfg.position_sizing.max_total_exposure_usd - current_exposure_usd)
        remaining_sat = max(0.0, self.satellite_exposure_cap_usd() - self._state.satellite_exposure_usd)

        notional = min(
            raw_notional,
            self._cfg.position_sizing.max_notional_per_position_usd * size_scale,
            leverage_cap,
            remaining_total,
            remaining_sat,
        )
        return round(max(0.0, notional), 2)

    def sync_open_positions(self, open_positions: List[PaperPosition]) -> RiskState:
        self._state.open_positions_count = len(open_positions)
        core_exp = sum(p.notional_usd for p in open_positions if self.is_core_strategy(p.strategy_kind))
        sat_exp = sum(p.notional_usd for p in open_positions if not self.is_core_strategy(p.strategy_kind))
        self._state.core_exposure_usd = round(core_exp, 2)
        self._state.satellite_exposure_usd = round(sat_exp, 2)
        self._state.total_exposure_usd = round(core_exp + sat_exp, 2)
        self._state.updated_at = utc_now()
        self._repo.save_risk_state(self._state)
        return self._state

    def approve_ticket(
        self,
        ticket: TradeTicket,
        open_positions: List[PaperPosition],
    ) -> Tuple[bool, str]:
        """Validate a TradeTicket against all hard risk guardrails before execution."""
        self.sync_open_positions(open_positions)

        if self._state.kill_switch_active:
            return False, "BLOCKED: Global Kill Switch is active."

        if self._state.hwm_red_locked or self._state.drawdown_tier == "red":
            return (
                False,
                f"BLOCKED (HWM RED): Drawdown {self._state.drawdown_from_hwm_pct:.2f}% >= "
                f"{self._cfg.drawdown_tiers.red_dd_pct:.1f}% requires audited HWM reset.",
            )

        if self._state.paused and ticket.mode in (ExecutionMode.PAPER, ExecutionMode.LIVE):
            return False, "BLOCKED: Trading engine is paused."

        if self._state.daily_limit_breached:
            return (
                False,
                f"BLOCKED: Daily max loss limit ({self._cfg.drawdown_and_limits.daily_max_loss_pct:.1f}%) breached.",
            )

        is_core = self.is_core_strategy(ticket.strategy_kind)
        if not is_core and self._state.drawdown_tier == "orange" and self._cfg.drawdown_tiers.orange_block_new_directional:
            return (
                False,
                f"BLOCKED (HWM ORANGE): Drawdown {self._state.drawdown_from_hwm_pct:.2f}% pauses new Satellite/Directional entries.",
            )

        locked_until = self.get_symbol_cooldown_until(ticket.symbol)
        if locked_until is not None:
            return (
                False,
                f"BLOCKED (StoplossGuard): {ticket.symbol} locked until {locked_until} after consecutive losses.",
            )

        if ticket.defense_severity in (DefenseSeverity.BLOCKED, DefenseSeverity.RED_ALERT):
            return False, f"BLOCKED: Defense layer rejected ticket ({ticket.defense_severity.value})."

        if len(open_positions) >= self._cfg.drawdown_and_limits.max_concurrent_positions:
            return (
                False,
                f"BLOCKED: Max concurrent positions ({self._cfg.drawdown_and_limits.max_concurrent_positions}) reached.",
            )

        max_lev = self.max_leverage_for(ticket.strategy_kind)
        if ticket.leverage > max_lev:
            return False, f"BLOCKED: Leverage {ticket.leverage:.1f}x exceeds {max_lev:.1f}x cap."

        if ticket.notional_usd <= 0.0:
            return False, "BLOCKED: Notional size must be positive."

        if ticket.notional_usd > self._cfg.position_sizing.max_notional_per_position_usd:
            return (
                False,
                f"BLOCKED: Notional ${ticket.notional_usd:,.2f} exceeds per-position cap "
                f"${self._cfg.position_sizing.max_notional_per_position_usd:,.2f}.",
            )

        projected_exposure = self._state.total_exposure_usd + ticket.notional_usd
        if projected_exposure > self._cfg.position_sizing.max_total_exposure_usd:
            return (
                False,
                f"BLOCKED: Projected exposure ${projected_exposure:,.2f} exceeds cap "
                f"${self._cfg.position_sizing.max_total_exposure_usd:,.2f}.",
            )

        # V3.3 Core 60% / Satellite 40% Budget Enforcement
        if is_core:
            proj_core = self._state.core_exposure_usd + ticket.notional_usd
            core_cap = self.core_exposure_cap_usd()
            if proj_core > core_cap:
                return (
                    False,
                    f"BLOCKED (Core 60% Budget): Projected Core exposure ${proj_core:,.2f} exceeds ${core_cap:,.2f}.",
                )
        else:
            proj_sat = self._state.satellite_exposure_usd + ticket.notional_usd
            sat_cap = self.satellite_exposure_cap_usd()
            if proj_sat > sat_cap:
                return (
                    False,
                    f"BLOCKED (Satellite 40% Budget): Projected Satellite exposure ${proj_sat:,.2f} exceeds ${sat_cap:,.2f}.",
                )

        if not is_core and self._cfg.drawdown_and_limits.hard_stop_loss_required and ticket.stop_loss is None:
            return False, "BLOCKED: Directional/Scalp/Range order requires a hard Stop Loss."

        return True, "APPROVED"

    def get_symbol_cooldown_until(self, symbol: str, now: Optional[datetime] = None) -> Optional[str]:
        ref_now = now or utc_now()
        raw_until = self._state.symbol_cooldowns.get(symbol)
        if not raw_until:
            return None
        try:
            until_dt = datetime.fromisoformat(raw_until)
            if until_dt.tzinfo is None:
                until_dt = until_dt.replace(tzinfo=timezone.utc)
            if ref_now < until_dt:
                return raw_until
        except ValueError:
            pass
        # Expired cooldown -> clean up
        self._state.symbol_cooldowns.pop(symbol, None)
        return None

    def record_realized_pnl(
        self,
        pnl_usd: float,
        reason: str = "",
        symbol: str = "",
        strategy_kind: Optional[StrategyKind] = None,
    ) -> RiskState:
        self._state.equity_usd = round(max(0.0, self._state.equity_usd + pnl_usd), 4)
        self._state.daily_pnl_usd = round(self._state.daily_pnl_usd + pnl_usd, 4)
        if strategy_kind is not None and self.is_core_strategy(strategy_kind):
            self._state.core_realized_yield_usd = round(self._state.core_realized_yield_usd + pnl_usd, 4)

        if pnl_usd < 0.0:
            self._state.consecutive_losses += 1
            limit = self._cfg.drawdown_and_limits.stoploss_guard_consecutive_limit
            if symbol and self._state.consecutive_losses >= limit:
                cooldown_min = self._cfg.drawdown_and_limits.stoploss_guard_cooldown_minutes
                until_iso = (utc_now() + timedelta(minutes=cooldown_min)).isoformat()
                self._state.symbol_cooldowns[symbol] = until_iso
                self._audit(
                    "WARNING",
                    "STOPLOSS_GUARD_LOCK",
                    f"StoplossGuard locked {symbol} for {cooldown_min}m after {self._state.consecutive_losses} consecutive losses.",
                )
        elif pnl_usd > 0.0:
            self._state.consecutive_losses = 0

        if self._state.starting_day_equity_usd > 0.0:
            loss_pct = max(0.0, (-self._state.daily_pnl_usd / self._state.starting_day_equity_usd) * 100.0)
        else:
            loss_pct = 0.0
        self._state.daily_loss_pct = round(loss_pct, 3)

        if self._state.daily_loss_pct >= self._cfg.drawdown_and_limits.daily_max_loss_pct:
            if not self._state.daily_limit_breached:
                self._state.daily_limit_breached = True
                self._state.paused = True
                self._state.last_reason = (
                    f"Auto-halt: Daily loss {self._state.daily_loss_pct:.2f}% >= "
                    f"{self._cfg.drawdown_and_limits.daily_max_loss_pct:.2f}% limit."
                )
                logger.warning(self._state.last_reason)
                self._audit("WARNING", "DAILY_LOSS_BREACH", self._state.last_reason)
        elif reason:
            self._state.last_reason = reason

        # Evaluate 4-Tier High-Water-Mark Drawdown throttle (GREEN / YELLOW / ORANGE / RED)
        self._refresh_hwm_tier()

        self._state.updated_at = utc_now()
        self._repo.save_risk_state(self._state)
        return self._state

    def reset_hwm_lock(self, reason: str = "Audited HWM reset by operator") -> RiskState:
        """Explicit audited reset of RED (>12% HWM) circuit breaker."""
        self._state.high_water_mark_usd = self._state.equity_usd
        self._state.drawdown_from_hwm_pct = 0.0
        self._state.drawdown_tier = "green"
        self._state.hwm_red_locked = False
        self._state.paused = False
        self._state.daily_limit_breached = False
        self._state.starting_day_equity_usd = self._state.equity_usd
        self._state.daily_pnl_usd = 0.0
        self._state.daily_loss_pct = 0.0
        self._state.last_reason = reason
        self._state.updated_at = utc_now()
        self._repo.save_risk_state(self._state)
        self._audit("CRITICAL", "HWM_RED_RESET_AUDITED", reason)
        return self._state

    def activate_kill_switch(self, reason: str = "Manual Kill Switch triggered") -> RiskState:
        self._state.kill_switch_active = True
        self._state.paused = True
        self._state.last_reason = reason
        self._state.updated_at = utc_now()
        self._repo.save_risk_state(self._state)
        self._audit("CRITICAL", "KILL_SWITCH_ON", reason)
        return self._state

    def reset_kill_switch(self, reason: str = "Manual Kill Switch reset") -> RiskState:
        self._state.kill_switch_active = False
        self._state.daily_limit_breached = False
        self._state.paused = False
        self._state.starting_day_equity_usd = self._state.equity_usd
        self._state.daily_pnl_usd = 0.0
        self._state.daily_loss_pct = 0.0
        self._state.consecutive_losses = 0
        self._state.symbol_cooldowns = {}
        self._state.last_reason = reason
        self._state.updated_at = utc_now()
        self._repo.save_risk_state(self._state)
        self._audit("INFO", "KILL_SWITCH_RESET", reason)
        return self._state

    def set_paused(self, paused: bool, reason: str = "") -> RiskState:
        self._state.paused = paused
        self._state.last_reason = reason or ("Engine paused" if paused else "Engine resumed")
        self._state.updated_at = utc_now()
        self._repo.save_risk_state(self._state)
        self._audit("INFO", "PAUSE_STATE", self._state.last_reason)
        return self._state

    def _audit(self, level: str, event_type: str, message: str) -> None:
        self._repo.add_audit_log(
            AuditLogEntry(
                level=level,
                component="risk_manager",
                event_type=event_type,
                message=message,
            )
        )
