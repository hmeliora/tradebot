"""Production-hardened SQLite WAL repository with parameterized queries and lock safety."""

from __future__ import annotations

import json
import sqlite3
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from binhphap.core.domain import AuditLogEntry, PaperPosition, PendingLimitOrder, RiskState, TradeTicket
from binhphap.learning.models import ReflectionMemoryRecord, TradeTelemetryRecord
from binhphap.storage.repository import StorageRepository


class SQLiteRepository(StorageRepository):
    """Thread-safe SQLite WAL storage backing positions, tickets, risk state, and audit trails."""

    def __init__(self, db_path: Path) -> None:
        self._db_path = db_path
        self._lock = threading.RLock()
        self._conn: Optional[sqlite3.Connection] = None

    def initialize(self) -> None:
        with self._lock:
            self._db_path.parent.mkdir(parents=True, exist_ok=True)
            conn = self._get_conn()
            conn.execute("PRAGMA journal_mode=WAL;")
            conn.execute("PRAGMA synchronous=NORMAL;")
            conn.execute("PRAGMA busy_timeout=5000;")
            conn.execute("PRAGMA foreign_keys=ON;")
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS positions (
                    position_id TEXT PRIMARY KEY,
                    status TEXT NOT NULL,
                    symbol TEXT NOT NULL,
                    strategy_kind TEXT NOT NULL,
                    opened_at TEXT NOT NULL,
                    payload_json TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_positions_status_opened
                    ON positions(status, opened_at DESC);

                CREATE TABLE IF NOT EXISTS trade_tickets (
                    ticket_id TEXT PRIMARY KEY,
                    symbol TEXT NOT NULL,
                    strategy_kind TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    payload_json TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_tickets_created
                    ON trade_tickets(created_at DESC);

                CREATE TABLE IF NOT EXISTS risk_state (
                    id INTEGER PRIMARY KEY CHECK (id = 1),
                    updated_at TEXT NOT NULL,
                    payload_json TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS audit_logs (
                    entry_id TEXT PRIMARY KEY,
                    timestamp TEXT NOT NULL,
                    level TEXT NOT NULL,
                    component TEXT NOT NULL,
                    event_type TEXT NOT NULL,
                    payload_json TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_audit_timestamp
                    ON audit_logs(timestamp DESC);

                CREATE TABLE IF NOT EXISTS trade_telemetry (
                    telemetry_id TEXT PRIMARY KEY,
                    position_id TEXT,
                    ticket_id TEXT,
                    source TEXT NOT NULL,
                    strategy_kind TEXT NOT NULL,
                    symbol TEXT NOT NULL,
                    regime TEXT NOT NULL,
                    status TEXT NOT NULL,
                    opened_at TEXT NOT NULL,
                    closed_at TEXT,
                    net_pnl_usd REAL,
                    label_win INTEGER,
                    payload_json TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_telemetry_lookup
                    ON trade_telemetry(source, strategy_kind, status, opened_at DESC);
                CREATE INDEX IF NOT EXISTS idx_telemetry_position
                    ON trade_telemetry(position_id);
                CREATE INDEX IF NOT EXISTS idx_telemetry_ticket
                    ON trade_telemetry(ticket_id);

                CREATE TABLE IF NOT EXISTS learning_state (
                    state_key TEXT PRIMARY KEY,
                    updated_at TEXT NOT NULL,
                    payload_json TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS reflection_memories (
                    memory_id TEXT PRIMARY KEY,
                    created_at TEXT NOT NULL,
                    scope TEXT NOT NULL,
                    strategy_kind TEXT,
                    payload_json TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_reflection_created
                    ON reflection_memories(created_at DESC);

                CREATE TABLE IF NOT EXISTS l2_microstructure_snapshots (
                    snapshot_id TEXT PRIMARY KEY,
                    captured_at TEXT NOT NULL,
                    exchange TEXT NOT NULL,
                    symbol TEXT NOT NULL,
                    market_type TEXT NOT NULL,
                    best_bid REAL NOT NULL,
                    best_ask REAL NOT NULL,
                    vwap_500 REAL NOT NULL,
                    obi REAL NOT NULL,
                    funding_rate REAL,
                    volume_24h_usd REAL NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_l2_symbol_captured
                    ON l2_microstructure_snapshots(symbol, captured_at DESC);
                CREATE INDEX IF NOT EXISTS idx_l2_captured_at
                    ON l2_microstructure_snapshots(captured_at);

                CREATE TABLE IF NOT EXISTS pending_orders (
                    order_id TEXT PRIMARY KEY,
                    status TEXT NOT NULL,
                    symbol TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    payload_json TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_pending_orders_status
                    ON pending_orders(status, created_at DESC);

                CREATE TABLE IF NOT EXISTS sniper_signals (
                    signal_id TEXT PRIMARY KEY,
                    symbol TEXT NOT NULL,
                    setup_name TEXT NOT NULL,
                    side TEXT NOT NULL,
                    timeframe TEXT NOT NULL,
                    confluence_score REAL NOT NULL,
                    grade TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    payload_json TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_sniper_signals_created
                    ON sniper_signals(created_at DESC);
                CREATE INDEX IF NOT EXISTS idx_sniper_signals_dedup
                    ON sniper_signals(symbol, setup_name, side, created_at DESC);
                """
            )
            conn.commit()

    def close(self) -> None:
        with self._lock:
            if self._conn is not None:
                self._conn.close()
                self._conn = None

    def _get_conn(self) -> sqlite3.Connection:
        if self._conn is None:
            self._conn = sqlite3.connect(
                str(self._db_path),
                check_same_thread=False,
                timeout=5.0,
            )
            self._conn.row_factory = sqlite3.Row
        return self._conn

    def save_position(self, position: PaperPosition) -> None:
        with self._lock:
            conn = self._get_conn()
            conn.execute(
                """
                INSERT INTO positions (position_id, status, symbol, strategy_kind, opened_at, payload_json)
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(position_id) DO UPDATE SET
                    status = excluded.status,
                    payload_json = excluded.payload_json
                """,
                (
                    position.position_id,
                    position.status.value,
                    position.symbol,
                    position.strategy_kind.value,
                    position.opened_at.isoformat(),
                    position.model_dump_json(),
                ),
            )
            conn.commit()

    def get_position(self, position_id: str) -> Optional[PaperPosition]:
        with self._lock:
            conn = self._get_conn()
            row = conn.execute(
                "SELECT payload_json FROM positions WHERE position_id = ?",
                (position_id,),
            ).fetchone()
            if row is None:
                return None
            return PaperPosition.model_validate_json(row["payload_json"])

    def list_positions(self, open_only: bool = False, limit: int = 100) -> List[PaperPosition]:
        with self._lock:
            conn = self._get_conn()
            if open_only:
                rows = conn.execute(
                    """
                    SELECT payload_json FROM positions
                    WHERE status = 'open'
                    ORDER BY opened_at DESC
                    LIMIT ?
                    """,
                    (limit,),
                ).fetchall()
            else:
                rows = conn.execute(
                    """
                    SELECT payload_json FROM positions
                    ORDER BY opened_at DESC
                    LIMIT ?
                    """,
                    (limit,),
                ).fetchall()
            return [PaperPosition.model_validate_json(r["payload_json"]) for r in rows]

    def save_ticket(self, ticket: TradeTicket) -> None:
        with self._lock:
            conn = self._get_conn()
            conn.execute(
                """
                INSERT OR REPLACE INTO trade_tickets
                    (ticket_id, symbol, strategy_kind, created_at, payload_json)
                VALUES (?, ?, ?, ?, ?)
                """,
                (
                    ticket.ticket_id,
                    ticket.symbol,
                    ticket.strategy_kind.value,
                    ticket.created_at.isoformat(),
                    ticket.model_dump_json(),
                ),
            )
            conn.commit()

    def list_tickets(self, limit: int = 50) -> List[TradeTicket]:
        with self._lock:
            conn = self._get_conn()
            rows = conn.execute(
                """
                SELECT payload_json FROM trade_tickets
                ORDER BY created_at DESC
                LIMIT ?
                """,
                (limit,),
            ).fetchall()
            return [TradeTicket.model_validate_json(r["payload_json"]) for r in rows]

    def save_risk_state(self, state: RiskState) -> None:
        with self._lock:
            conn = self._get_conn()
            conn.execute(
                """
                INSERT INTO risk_state (id, updated_at, payload_json)
                VALUES (1, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    updated_at = excluded.updated_at,
                    payload_json = excluded.payload_json
                """,
                (state.updated_at.isoformat(), state.model_dump_json()),
            )
            conn.commit()

    def load_risk_state(self) -> Optional[RiskState]:
        with self._lock:
            conn = self._get_conn()
            row = conn.execute("SELECT payload_json FROM risk_state WHERE id = 1").fetchone()
            if row is None:
                return None
            return RiskState.model_validate_json(row["payload_json"])

    def add_audit_log(self, entry: AuditLogEntry) -> None:
        with self._lock:
            conn = self._get_conn()
            conn.execute(
                """
                INSERT OR REPLACE INTO audit_logs
                    (entry_id, timestamp, level, component, event_type, payload_json)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    entry.entry_id,
                    entry.timestamp.isoformat(),
                    entry.level,
                    entry.component,
                    entry.event_type,
                    entry.model_dump_json(),
                ),
            )
            conn.commit()

    def list_audit_logs(self, limit: int = 100) -> List[AuditLogEntry]:
        with self._lock:
            conn = self._get_conn()
            rows = conn.execute(
                """
                SELECT payload_json FROM audit_logs
                ORDER BY timestamp DESC
                LIMIT ?
                """,
                (limit,),
            ).fetchall()
            return [AuditLogEntry.model_validate_json(r["payload_json"]) for r in rows]

    # --- V3.1 Self-Learning Telemetry, State & Reflection Contracts ---
    def save_telemetry(self, record: TradeTelemetryRecord) -> None:
        with self._lock:
            conn = self._get_conn()
            conn.execute(
                """
                INSERT INTO trade_telemetry (
                    telemetry_id, position_id, ticket_id, source, strategy_kind,
                    symbol, regime, status, opened_at, closed_at,
                    net_pnl_usd, label_win, payload_json
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(telemetry_id) DO UPDATE SET
                    position_id = excluded.position_id,
                    ticket_id = excluded.ticket_id,
                    status = excluded.status,
                    closed_at = excluded.closed_at,
                    net_pnl_usd = excluded.net_pnl_usd,
                    label_win = excluded.label_win,
                    payload_json = excluded.payload_json
                """,
                (
                    record.telemetry_id,
                    record.position_id,
                    record.ticket_id,
                    record.source,
                    record.strategy_kind.value,
                    record.symbol,
                    record.regime.value,
                    record.status,
                    record.opened_at.isoformat(),
                    record.closed_at.isoformat() if record.closed_at else None,
                    record.net_pnl_usd,
                    record.label_win,
                    record.model_dump_json(),
                ),
            )
            conn.commit()

    def get_telemetry_by_position(self, position_id: str) -> Optional[TradeTelemetryRecord]:
        with self._lock:
            conn = self._get_conn()
            row = conn.execute(
                """
                SELECT payload_json FROM trade_telemetry
                WHERE position_id = ?
                ORDER BY opened_at DESC
                LIMIT 1
                """,
                (position_id,),
            ).fetchone()
            if row is None:
                return None
            return TradeTelemetryRecord.model_validate_json(row["payload_json"])

    def list_telemetry(
        self,
        source: Optional[str] = None,
        strategy_kind: Optional[str] = None,
        status: Optional[str] = None,
        limit: int = 500,
    ) -> List[TradeTelemetryRecord]:
        with self._lock:
            conn = self._get_conn()
            clauses: List[str] = []
            params: List[object] = []
            if source is not None:
                clauses.append("source = ?")
                params.append(source)
            if strategy_kind is not None:
                clauses.append("strategy_kind = ?")
                params.append(strategy_kind)
            if status is not None:
                clauses.append("status = ?")
                params.append(status)

            where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
            params.append(limit)
            rows = conn.execute(
                f"""
                SELECT payload_json FROM trade_telemetry
                {where_sql}
                ORDER BY opened_at DESC
                LIMIT ?
                """,
                tuple(params),
            ).fetchall()
            return [TradeTelemetryRecord.model_validate_json(r["payload_json"]) for r in rows]

    def save_learning_state(self, state_key: str, payload_json: str, updated_at_iso: str) -> None:
        with self._lock:
            conn = self._get_conn()
            conn.execute(
                """
                INSERT INTO learning_state (state_key, updated_at, payload_json)
                VALUES (?, ?, ?)
                ON CONFLICT(state_key) DO UPDATE SET
                    updated_at = excluded.updated_at,
                    payload_json = excluded.payload_json
                """,
                (state_key, updated_at_iso, payload_json),
            )
            conn.commit()

    def load_learning_state(self, state_key: str) -> Optional[str]:
        with self._lock:
            conn = self._get_conn()
            row = conn.execute(
                "SELECT payload_json FROM learning_state WHERE state_key = ?",
                (state_key,),
            ).fetchone()
            return str(row["payload_json"]) if row is not None else None

    def save_reflection_memory(self, memory: ReflectionMemoryRecord) -> None:
        with self._lock:
            conn = self._get_conn()
            conn.execute(
                """
                INSERT INTO reflection_memories (memory_id, created_at, scope, strategy_kind, payload_json)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(memory_id) DO UPDATE SET
                    payload_json = excluded.payload_json
                """,
                (
                    memory.memory_id,
                    memory.created_at.isoformat(),
                    memory.scope,
                    memory.strategy_kind.value if memory.strategy_kind else None,
                    memory.model_dump_json(),
                ),
            )
            conn.commit()

    def list_reflection_memories(self, limit: int = 50) -> List[ReflectionMemoryRecord]:
        with self._lock:
            conn = self._get_conn()
            rows = conn.execute(
                """
                SELECT payload_json FROM reflection_memories
                ORDER BY created_at DESC
                LIMIT ?
                """,
                (limit,),
            ).fetchall()
            return [ReflectionMemoryRecord.model_validate_json(r["payload_json"]) for r in rows]

    # --- V3.3 Batch 2B Live L2 Microstructure Recorder ---
    def save_l2_snapshots(self, rows: List[Dict[str, object]]) -> int:
        if not rows:
            return 0
        with self._lock:
            conn = self._get_conn()
            tuples = [
                (
                    str(r["snapshot_id"]),
                    str(r["captured_at"]),
                    str(r["exchange"]),
                    str(r["symbol"]),
                    str(r["market_type"]),
                    float(r.get("best_bid") or 0.0),
                    float(r.get("best_ask") or 0.0),
                    float(r.get("vwap_500") or 0.0),
                    float(r.get("obi") or 0.0),
                    float(r["funding_rate"]) if r.get("funding_rate") is not None else None,
                    float(r.get("volume_24h_usd") or 0.0),
                )
                for r in rows
            ]
            conn.executemany(
                """
                INSERT OR REPLACE INTO l2_microstructure_snapshots (
                    snapshot_id, captured_at, exchange, symbol, market_type,
                    best_bid, best_ask, vwap_500, obi, funding_rate, volume_24h_usd
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                tuples,
            )
            conn.commit()
            return len(tuples)

    def count_l2_snapshots(self) -> int:
        with self._lock:
            conn = self._get_conn()
            row = conn.execute("SELECT COUNT(*) AS cnt FROM l2_microstructure_snapshots").fetchone()
            return int(row["cnt"]) if row is not None else 0

    def prune_l2_snapshots(self, retention_days: int = 14) -> int:
        cutoff_iso = (datetime.now(timezone.utc) - timedelta(days=max(1, retention_days))).isoformat()
        with self._lock:
            conn = self._get_conn()
            cur = conn.execute(
                "DELETE FROM l2_microstructure_snapshots WHERE captured_at < ?",
                (cutoff_iso,),
            )
            conn.commit()
            return int(cur.rowcount if cur.rowcount is not None and cur.rowcount > 0 else 0)

    def prune_operational_tables(
        self, max_audit_rows: int = 2000, max_ticket_rows: int = 1000
    ) -> Dict[str, int]:
        cap_audit = max(100, int(max_audit_rows))
        cap_tickets = max(100, int(max_ticket_rows))
        with self._lock:
            conn = self._get_conn()
            cur_a = conn.execute(
                """
                DELETE FROM audit_logs
                WHERE entry_id NOT IN (
                    SELECT entry_id FROM audit_logs
                    ORDER BY timestamp DESC
                    LIMIT ?
                )
                """,
                (cap_audit,),
            )
            cur_t = conn.execute(
                """
                DELETE FROM trade_tickets
                WHERE ticket_id NOT IN (
                    SELECT ticket_id FROM trade_tickets
                    ORDER BY created_at DESC
                    LIMIT ?
                )
                """,
                (cap_tickets,),
            )
            conn.commit()
            return {
                "audit_deleted": int(cur_a.rowcount if cur_a.rowcount is not None and cur_a.rowcount > 0 else 0),
                "tickets_deleted": int(cur_t.rowcount if cur_t.rowcount is not None and cur_t.rowcount > 0 else 0),
            }

    def get_db_stats(self) -> Dict[str, Any]:
        """Return table counts & on-disk SQLite size (KB) for transparent memory curation."""
        with self._lock:
            conn = self._get_conn()
            def _cnt(sql: str) -> int:
                row = conn.execute(sql).fetchone()
                return int(row[0]) if row is not None else 0

            stats: Dict[str, Any] = {
                "trade_telemetry_total": _cnt("SELECT COUNT(*) FROM trade_telemetry"),
                "trade_telemetry_live": _cnt("SELECT COUNT(*) FROM trade_telemetry WHERE source = 'live'"),
                "l2_snapshots": _cnt("SELECT COUNT(*) FROM l2_microstructure_snapshots"),
                "audit_logs": _cnt("SELECT COUNT(*) FROM audit_logs"),
                "trade_tickets": _cnt("SELECT COUNT(*) FROM trade_tickets"),
                "reflection_memories": _cnt("SELECT COUNT(*) FROM reflection_memories"),
                "positions": _cnt("SELECT COUNT(*) FROM positions"),
                "pending_orders": _cnt("SELECT COUNT(*) FROM pending_orders"),
            }
        size_bytes = 0
        if str(self._db_path) != ":memory:":
            for suffix in ("", "-wal", "-shm"):
                p = Path(f"{self._db_path}{suffix}")
                if p.exists():
                    try:
                        size_bytes += p.stat().st_size
                    except OSError:
                        pass
        stats["db_size_kb"] = round(size_bytes / 1024.0, 1)
        return stats

    def curate_and_prune_database(
        self,
        l2_retention_days: int = 7,
        backtest_retention_days: int = 7,
        paper_retention_days: int = 30,
        keep_recent_telemetry: int = 300,
        keep_high_impact_lessons: int = 250,
        max_audit_rows: int = 800,
        max_ticket_rows: int = 500,
        max_reflections: int = 200,
        sniper_retention_days: int = 5,
        run_vacuum: bool = True,
    ) -> Dict[str, Any]:
        """Smart periodic database curation: prune noisy bloat while KEEPING high-value AI learning samples.

        Preserved unconditionally in `trade_telemetry`:
        1. 100% of `source = 'live'` trades (real-money ground truth).
        2. The newest `keep_recent_telemetry` rows (unbiased recent distribution).
        3. The top `keep_high_impact_lessons` biggest wins & biggest loss traps (|net_pnl_usd|) for k-NN recall.
        """
        before = self.get_db_stats()
        now = datetime.now(timezone.utc)
        l2_cutoff = (now - timedelta(days=max(1, l2_retention_days))).isoformat()
        bt_cutoff = (now - timedelta(days=max(1, backtest_retention_days))).isoformat()
        paper_cutoff = (now - timedelta(days=max(1, paper_retention_days))).isoformat()
        sniper_cutoff = (now - timedelta(days=max(1, sniper_retention_days))).isoformat()
        order_cutoff = (now - timedelta(days=14)).isoformat()

        deleted: Dict[str, int] = {}
        with self._lock:
            conn = self._get_conn()

            # 1. Prune old L2 microstructure snapshots (largest disk consumer)
            c_l2 = conn.execute(
                "DELETE FROM l2_microstructure_snapshots WHERE captured_at < ?",
                (l2_cutoff,),
            )
            deleted["l2_snapshots"] = max(0, int(c_l2.rowcount or 0))

            # 2. Prune old backtest noise from trade_telemetry (keep recent 7d)
            c_bt = conn.execute(
                "DELETE FROM trade_telemetry WHERE source = 'backtest' AND opened_at < ?",
                (bt_cutoff,),
            )
            deleted["telemetry_old_backtest"] = max(0, int(c_bt.rowcount or 0))

            # 3. Curate old low-signal paper/shadow telemetry while KEEPING live + recent + top big win/loss lessons
            c_tel = conn.execute(
                """
                DELETE FROM trade_telemetry
                WHERE source != 'live'
                  AND opened_at < ?
                  AND telemetry_id NOT IN (
                      SELECT telemetry_id FROM trade_telemetry
                      ORDER BY opened_at DESC, telemetry_id DESC
                      LIMIT ?
                  )
                  AND telemetry_id NOT IN (
                      SELECT telemetry_id FROM trade_telemetry
                      WHERE net_pnl_usd IS NOT NULL AND ABS(net_pnl_usd) >= 1.0
                      ORDER BY ABS(net_pnl_usd) DESC, opened_at DESC
                      LIMIT ?
                  )
                """,
                (paper_cutoff, max(10, keep_recent_telemetry), max(10, keep_high_impact_lessons)),
            )
            deleted["telemetry_low_signal"] = max(0, int(c_tel.rowcount or 0))

            # 4. Prune noisy INFO audit logs while preserving recent WARNING/ERROR/CRITICAL entries
            c_aud = conn.execute(
                """
                DELETE FROM audit_logs
                WHERE entry_id NOT IN (
                    SELECT entry_id FROM audit_logs
                    ORDER BY timestamp DESC
                    LIMIT ?
                )
                AND entry_id NOT IN (
                    SELECT entry_id FROM audit_logs
                    WHERE UPPER(level) IN ('WARNING', 'ERROR', 'CRITICAL')
                    ORDER BY timestamp DESC
                    LIMIT 300
                )
                """,
                (max(100, max_audit_rows),),
            )
            deleted["audit_logs"] = max(0, int(c_aud.rowcount or 0))

            # 5. Prune old trade tickets
            c_tkt = conn.execute(
                """
                DELETE FROM trade_tickets
                WHERE ticket_id NOT IN (
                    SELECT ticket_id FROM trade_tickets
                    ORDER BY created_at DESC
                    LIMIT ?
                )
                """,
                (max(100, max_ticket_rows),),
            )
            deleted["trade_tickets"] = max(0, int(c_tkt.rowcount or 0))

            # 6. Prune closed/cancelled pending orders older than 14d (never touch open orders)
            c_ord = conn.execute(
                "DELETE FROM pending_orders WHERE status != 'open' AND created_at < ?",
                (order_cutoff,),
            )
            deleted["pending_orders"] = max(0, int(c_ord.rowcount or 0))

            # 7. Cap reflection memories to newest N
            c_ref = conn.execute(
                """
                DELETE FROM reflection_memories
                WHERE memory_id NOT IN (
                    SELECT memory_id FROM reflection_memories
                    ORDER BY created_at DESC
                    LIMIT ?
                )
                """,
                (max(50, max_reflections),),
            )
            deleted["reflection_memories"] = max(0, int(c_ref.rowcount or 0))

            # 8. Keep >=70pt Sniper journal for `sniper_retention_days` (default 5 days), then prune expired
            c_snp = conn.execute(
                """
                DELETE FROM sniper_signals
                WHERE created_at < ?
                   OR signal_id NOT IN (
                       SELECT signal_id FROM sniper_signals
                       ORDER BY created_at DESC
                       LIMIT 2000
                   )
                """,
                (sniper_cutoff,),
            )
            deleted["sniper_signals"] = max(0, int(c_snp.rowcount or 0))

            conn.commit()
            total_deleted = sum(deleted.values())

            # Compact WAL and reclaim disk space when meaningful rows were pruned
            if str(self._db_path) != ":memory:":
                try:
                    conn.execute("PRAGMA wal_checkpoint(TRUNCATE);")
                    if run_vacuum and total_deleted >= 50:
                        conn.execute("VACUUM;")
                except sqlite3.Error:
                    pass

        after = self.get_db_stats()
        return {
            "total_deleted": total_deleted,
            "deleted_by_table": deleted,
            "size_before_kb": before["db_size_kb"],
            "size_after_kb": after["db_size_kb"],
            "kept_telemetry_total": after["trade_telemetry_total"],
            "kept_telemetry_live": after["trade_telemetry_live"],
            "curated_at": now.isoformat(),
        }

    def prune_operational_tables(
        self, max_audit_rows: int = 2000, max_ticket_rows: int = 1000
    ) -> Dict[str, int]:
        cap_audit = max(100, int(max_audit_rows))
        cap_tickets = max(100, int(max_ticket_rows))
        with self._lock:
            conn = self._get_conn()
            cur_a = conn.execute(
                """
                DELETE FROM audit_logs
                WHERE entry_id NOT IN (
                    SELECT entry_id FROM audit_logs
                    ORDER BY timestamp DESC
                    LIMIT ?
                )
                """,
                (cap_audit,),
            )
            cur_t = conn.execute(
                """
                DELETE FROM trade_tickets
                WHERE ticket_id NOT IN (
                    SELECT ticket_id FROM trade_tickets
                    ORDER BY created_at DESC
                    LIMIT ?
                )
                """,
                (cap_tickets,),
            )
            conn.commit()
            return {
                "audit_deleted": int(cur_a.rowcount if cur_a.rowcount is not None and cur_a.rowcount > 0 else 0),
                "tickets_deleted": int(cur_t.rowcount if cur_t.rowcount is not None and cur_t.rowcount > 0 else 0),
            }

    # --- Local Paper Trading Desk: Pending Limit Orders ---
    def save_pending_order(self, order: PendingLimitOrder) -> None:
        with self._lock:
            conn = self._get_conn()
            conn.execute(
                """
                INSERT INTO pending_orders (order_id, status, symbol, created_at, payload_json)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(order_id) DO UPDATE SET
                    status = excluded.status,
                    payload_json = excluded.payload_json
                """,
                (
                    order.order_id,
                    order.status,
                    order.symbol,
                    order.created_at.isoformat(),
                    order.model_dump_json(),
                ),
            )
            conn.commit()

    def get_pending_order(self, order_id: str) -> Optional[PendingLimitOrder]:
        with self._lock:
            conn = self._get_conn()
            row = conn.execute(
                "SELECT payload_json FROM pending_orders WHERE order_id = ?",
                (order_id,),
            ).fetchone()
            if row is None:
                return None
            return PendingLimitOrder.model_validate_json(row["payload_json"])

    def list_pending_orders(self, open_only: bool = True, limit: int = 100) -> List[PendingLimitOrder]:
        with self._lock:
            conn = self._get_conn()
            if open_only:
                rows = conn.execute(
                    """
                    SELECT payload_json FROM pending_orders
                    WHERE status = 'open'
                    ORDER BY created_at DESC
                    LIMIT ?
                    """,
                    (limit,),
                ).fetchall()
            else:
                rows = conn.execute(
                    """
                    SELECT payload_json FROM pending_orders
                    ORDER BY created_at DESC
                    LIMIT ?
                    """,
                    (limit,),
                ).fetchall()
            return [PendingLimitOrder.model_validate_json(r["payload_json"]) for r in rows]

    # --- Persistent Manual Sniper >=70pt Signal Journal (Never wiped on next scan or restart) ---
    def save_sniper_signal(
        self, signal_dict: Dict[str, Any], dedup_window_minutes: int = 5
    ) -> Optional[str]:
        score = float(signal_dict.get("confluence_score") or 0.0)
        if score < 70.0:
            return None
        sig_id = str(signal_dict.get("signal_id") or "").strip()
        sym = str(signal_dict.get("symbol") or "").upper().strip()
        setup = str(signal_dict.get("setup_name") or "").strip()
        side = str(signal_dict.get("side") or "").upper().strip()
        tf = str(signal_dict.get("timeframe") or "5m").lower().strip()
        grade = str(signal_dict.get("grade") or ("A+" if score >= 80.0 else "A")).strip()
        created_iso = str(signal_dict.get("created_at") or datetime.now(timezone.utc).isoformat())
        if not (sig_id and sym and setup and side):
            return None

        payload = dict(signal_dict)
        payload["confluence_score"] = round(score, 1)
        payload["created_at"] = created_iso

        with self._lock:
            conn = self._get_conn()
            if dedup_window_minutes > 0:
                cutoff = (datetime.now(timezone.utc) - timedelta(minutes=dedup_window_minutes)).isoformat()
                existing = conn.execute(
                    """
                    SELECT signal_id, confluence_score, payload_json
                    FROM sniper_signals
                    WHERE symbol = ? AND setup_name = ? AND side = ? AND created_at >= ?
                    ORDER BY created_at DESC
                    LIMIT 1
                    """,
                    (sym, setup, side, cutoff),
                ).fetchone()
                if existing is not None:
                    # Keep the original signal_id to avoid duplicate clutter while upgrading score/metadata
                    prev_id = str(existing["signal_id"])
                    prev_score = float(existing["confluence_score"] or 0.0)
                    if score >= prev_score:
                        payload["signal_id"] = prev_id
                        conn.execute(
                            """
                            UPDATE sniper_signals
                            SET timeframe = ?, confluence_score = ?, grade = ?, payload_json = ?
                            WHERE signal_id = ?
                            """,
                            (tf, round(score, 1), grade, json.dumps(payload, ensure_ascii=False), prev_id),
                        )
                        conn.commit()
                    return prev_id

            conn.execute(
                """
                INSERT INTO sniper_signals (
                    signal_id, symbol, setup_name, side, timeframe,
                    confluence_score, grade, created_at, payload_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(signal_id) DO UPDATE SET
                    confluence_score = excluded.confluence_score,
                    grade = excluded.grade,
                    payload_json = excluded.payload_json
                """,
                (
                    sig_id,
                    sym,
                    setup,
                    side,
                    tf,
                    round(score, 1),
                    grade,
                    created_iso,
                    json.dumps(payload, ensure_ascii=False),
                ),
            )
            conn.commit()
            return sig_id

    def prune_expired_sniper_signals(self, retention_days: int = 5) -> int:
        """Delete persisted Sniper signals older than `retention_days` days."""
        cutoff = (datetime.now(timezone.utc) - timedelta(days=max(1, int(retention_days)))).isoformat()
        with self._lock:
            conn = self._get_conn()
            cur = conn.execute(
                "DELETE FROM sniper_signals WHERE created_at < ?",
                (cutoff,),
            )
            conn.commit()
            return max(0, int(cur.rowcount or 0))

    def update_sniper_signal_outcome(
        self,
        signal_id: str,
        outcome_status: str,
        realized_r: Optional[float] = None,
        resolved_at: Optional[str] = None,
    ) -> bool:
        """Persist auto-graded TP1/TP2/SL/TIME_EXIT/UNFILLED outcome directly into sniper_signals."""
        sid = str(signal_id or "").strip()
        if not sid:
            return False
        with self._lock:
            conn = self._get_conn()
            row = conn.execute(
                "SELECT payload_json FROM sniper_signals WHERE signal_id = ?",
                (sid,),
            ).fetchone()
            if row is None:
                return False
            try:
                payload = json.loads(row["payload_json"])
                if not isinstance(payload, dict):
                    return False
            except Exception:
                return False
            payload["outcome_status"] = str(outcome_status).upper().strip()
            payload["realized_r"] = round(float(realized_r), 3) if realized_r is not None else None
            if resolved_at:
                payload["resolved_at"] = str(resolved_at)
            conn.execute(
                "UPDATE sniper_signals SET payload_json = ? WHERE signal_id = ?",
                (json.dumps(payload, ensure_ascii=False), sid),
            )
            conn.commit()
            return True

    def list_sniper_signals(
        self,
        min_score: float = 70.0,
        limit: int = 300,
        max_age_days: Optional[int] = None,
    ) -> List[Dict[str, Any]]:
        with self._lock:
            conn = self._get_conn()
            if max_age_days is not None and int(max_age_days) >= 1:
                cutoff = (datetime.now(timezone.utc) - timedelta(days=int(max_age_days))).isoformat()
                rows = conn.execute(
                    """
                    SELECT payload_json FROM sniper_signals
                    WHERE confluence_score >= ? AND created_at >= ?
                    ORDER BY created_at DESC
                    LIMIT ?
                    """,
                    (float(min_score), cutoff, max(1, int(limit))),
                ).fetchall()
            else:
                rows = conn.execute(
                    """
                    SELECT payload_json FROM sniper_signals
                    WHERE confluence_score >= ?
                    ORDER BY created_at DESC
                    LIMIT ?
                    """,
                    (float(min_score), max(1, int(limit))),
                ).fetchall()
            out: List[Dict[str, Any]] = []
            for r in rows:
                try:
                    item = json.loads(r["payload_json"])
                    if isinstance(item, dict):
                        out.append(item)
                except Exception:
                    continue
            return out
