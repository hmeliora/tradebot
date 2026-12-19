"""Unit tests for isolated RiskManager: sizing, caps, daily loss lock, Kill Switch, and recovery."""

from __future__ import annotations

from pathlib import Path

from binhphap.config.settings import AppConfig
from binhphap.core.domain import TradeTicket
from binhphap.core.enums import DefenseSeverity, ExecutionMode, PositionSide, StrategyKind
from binhphap.risk.manager import RiskManager
from binhphap.storage.sqlite_repo import SQLiteRepository


def _build_risk(tmp_path: Path) -> tuple[RiskManager, SQLiteRepository]:
    cfg = AppConfig.load()
    repo = SQLiteRepository(tmp_path / "risk_test.db")
    repo.initialize()
    return RiskManager(cfg.risk, repo), repo


def test_auto_sizing_and_hard_stop_loss_enforcement(tmp_path: Path) -> None:
    rm, repo = _build_risk(tmp_path)
    try:
        # Equity 10,000, 1% risk = $100; 2% stop distance -> raw notional $5,000 -> capped at $2,000
        sized = rm.calculate_directional_notional(100.0, 98.0, StrategyKind.DIRECTIONAL_TREND)
        assert sized == 2000.0

        # 10% stop distance -> $100 / 0.10 = $1,000
        sized_wide = rm.calculate_directional_notional(100.0, 90.0, StrategyKind.DIRECTIONAL_TREND)
        assert sized_wide == 1000.0

        # Reject directional ticket without hard stop loss
        no_sl_ticket = TradeTicket(
            strategy_kind=StrategyKind.DIRECTIONAL_TREND,
            mode=ExecutionMode.PAPER,
            symbol="BTC/USDT",
            title="Missing SL",
            side=PositionSide.LONG,
            primary_exchange="bybit",
            entry_price=90000.0,
            notional_usd=500.0,
            quantity=0.0055,
            leverage=2.0,
            stop_loss=None,
        )
        ok, reason = rm.approve_ticket(no_sl_ticket, [])
        assert ok is False
        assert "Stop Loss" in reason
    finally:
        repo.close()


def test_leverage_cap_daily_loss_lock_and_crash_recovery(tmp_path: Path) -> None:
    rm, repo = _build_risk(tmp_path)
    try:
        # Arbitrage leverage > 3x must be rejected
        high_lev = TradeTicket(
            strategy_kind=StrategyKind.ARBITRAGE_FUNDING,
            mode=ExecutionMode.PAPER,
            symbol="SOL/USDT",
            title="Excess leverage",
            side=PositionSide.DELTA_NEUTRAL,
            primary_exchange="mexc",
            secondary_exchange="bybit",
            entry_price=200.0,
            notional_usd=500.0,
            quantity=2.5,
            leverage=5.0,
            defense_severity=DefenseSeverity.PASS,
        )
        ok, reason = rm.approve_ticket(high_lev, [])
        assert ok is False
        assert "Leverage" in reason

        # Trigger 3.5% daily loss -> auto-halt
        rm.record_realized_pnl(-350.0, reason="Simulated drawdown")
        assert rm.state.daily_limit_breached is True
        assert rm.state.paused is True

        # Crash recovery: reload RiskManager from same SQLite file
        rm_reloaded = RiskManager(rm.config, repo)
        assert rm_reloaded.state.daily_limit_breached is True
        assert rm_reloaded.state.equity_usd == 9650.0

        # Kill Switch blocks & resets cleanly
        rm_reloaded.activate_kill_switch("Test emergency")
        assert rm_reloaded.state.kill_switch_active is True
        rm_reloaded.reset_kill_switch()
        assert rm_reloaded.state.kill_switch_active is False
        assert rm_reloaded.state.daily_limit_breached is False
    finally:
        repo.close()
