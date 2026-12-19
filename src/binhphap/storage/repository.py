"""Abstract repository contract (SQLite WAL now, PostgreSQL/TimescaleDB upgrade ready)."""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Dict, List, Optional

from binhphap.core.domain import AuditLogEntry, PaperPosition, PendingLimitOrder, RiskState, TradeTicket
from binhphap.learning.models import ReflectionMemoryRecord, TradeTelemetryRecord


class StorageRepository(ABC):
    @abstractmethod
    def initialize(self) -> None:
        """Create tables and apply WAL/index settings."""

    @abstractmethod
    def save_position(self, position: PaperPosition) -> None:
        """Insert or update a paper/live position."""

    @abstractmethod
    def get_position(self, position_id: str) -> Optional[PaperPosition]:
        """Fetch position by ID."""

    @abstractmethod
    def list_positions(self, open_only: bool = False, limit: int = 100) -> List[PaperPosition]:
        """List stored positions ordered by opened_at descending."""

    @abstractmethod
    def save_ticket(self, ticket: TradeTicket) -> None:
        """Persist generated actionable trade ticket."""

    @abstractmethod
    def list_tickets(self, limit: int = 50) -> List[TradeTicket]:
        """List recent generated trade tickets."""

    @abstractmethod
    def save_risk_state(self, state: RiskState) -> None:
        """Persist latest risk manager state."""

    @abstractmethod
    def load_risk_state(self) -> Optional[RiskState]:
        """Load latest risk state for crash recovery."""

    @abstractmethod
    def add_audit_log(self, entry: AuditLogEntry) -> None:
        """Persist structured audit event."""

    @abstractmethod
    def list_audit_logs(self, limit: int = 100) -> List[AuditLogEntry]:
        """Fetch latest structured audit logs."""

    # --- V3.1 Self-Learning Telemetry, State & Reflection Contracts ---
    @abstractmethod
    def save_telemetry(self, record: TradeTelemetryRecord) -> None:
        """Upsert a unified trade telemetry record by telemetry_id."""

    @abstractmethod
    def get_telemetry_by_position(self, position_id: str) -> Optional[TradeTelemetryRecord]:
        """Fetch the latest telemetry record linked to a position_id."""

    @abstractmethod
    def list_telemetry(
        self,
        source: Optional[str] = None,
        strategy_kind: Optional[str] = None,
        status: Optional[str] = None,
        limit: int = 500,
    ) -> List[TradeTelemetryRecord]:
        """Query telemetry records with optional source/strategy/status filters."""

    @abstractmethod
    def save_learning_state(self, state_key: str, payload_json: str, updated_at_iso: str) -> None:
        """Persist serialized bandit / calibration / champion model state."""

    @abstractmethod
    def load_learning_state(self, state_key: str) -> Optional[str]:
        """Load serialized learning state JSON by state_key."""

    @abstractmethod
    def save_reflection_memory(self, memory: ReflectionMemoryRecord) -> None:
        """Persist a post-trade reflection lesson and OOS candidate hypothesis."""

    @abstractmethod
    def list_reflection_memories(self, limit: int = 50) -> List[ReflectionMemoryRecord]:
        """Fetch recent reflection memory entries ordered newest first."""

    # --- V3.3 Batch 2B Live L2 Microstructure Recorder ---
    @abstractmethod
    def save_l2_snapshots(self, rows: List[Dict[str, object]]) -> int:
        """Batch-persist live L2 orderbook microstructure summary rows."""

    @abstractmethod
    def count_l2_snapshots(self) -> int:
        """Return total number of recorded L2 microstructure snapshots."""

    @abstractmethod
    def prune_l2_snapshots(self, retention_days: int = 14) -> int:
        """Delete L2 snapshots older than retention_days and return deleted row count."""

    @abstractmethod
    def prune_operational_tables(
        self, max_audit_rows: int = 2000, max_ticket_rows: int = 1000
    ) -> Dict[str, int]:
        """Cap audit_logs and trade_tickets row counts so 24/7 operation never bloats SQLite."""

    # --- Local Paper Trading Desk: Pending Limit Orders ---
    @abstractmethod
    def save_pending_order(self, order: PendingLimitOrder) -> None:
        """Insert or update a pending limit order."""

    @abstractmethod
    def get_pending_order(self, order_id: str) -> Optional[PendingLimitOrder]:
        """Fetch a pending limit order by ID."""

    @abstractmethod
    def list_pending_orders(self, open_only: bool = True, limit: int = 100) -> List[PendingLimitOrder]:
        """List pending limit orders ordered newest first."""

    # --- Persistent Manual Sniper >=70pt Signal Log (Never auto-wiped across scans/restarts) ---
    def save_sniper_signal(
        self, signal_dict: Dict[str, object], dedup_window_minutes: int = 5
    ) -> Optional[str]:
        """Persist a qualifying (>=70pt) Sniper signal and return canonical signal_id."""
        return None

    def list_sniper_signals(
        self,
        min_score: float = 70.0,
        limit: int = 300,
        max_age_days: Optional[int] = None,
    ) -> List[Dict[str, object]]:
        """List persisted Sniper signals with confluence_score >= min_score ordered newest first."""
        return []

    def prune_expired_sniper_signals(self, retention_days: int = 5) -> int:
        """Delete persisted Sniper signals older than `retention_days` days."""
        return 0

    def update_sniper_signal_outcome(
        self,
        signal_id: str,
        outcome_status: str,
        realized_r: Optional[float] = None,
        resolved_at: Optional[str] = None,
    ) -> bool:
        """Persist resolved TP/SL/TIME_EXIT/UNFILLED outcome into sniper_signals journal."""
        return False

    # --- PERMANENT IMMORTAL Win-Rate Performance Ledger (NEVER deleted by 5-day DB cleanup) ---
    def save_permanent_outcome(self, outcome_dict: Dict[str, object]) -> None:
        """Upsert a Sniper signal outcome into the permanent win-rate ledger (never pruned)."""
        return None

    def list_permanent_outcomes(
        self, days: Optional[int] = None, limit: int = 10000
    ) -> List[Dict[str, object]]:
        """List permanent win-rate ledger entries ordered newest first."""
        return []

    def build_permanent_winrate_report(self, days: Optional[int] = None) -> Dict[str, object]:
        """Compute full per-strategy permanent win-rate analytics report."""
        return {}
