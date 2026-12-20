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
from binhphap.sniper.tracker import classify_outcome_result
from binhphap.sniper.models import SNIPER_STRATEGY_VERSION
from binhphap.storage.repository import StorageRepository


def _parse_utc_dt(raw: Any) -> Optional[datetime]:
    """Parse any ISO-8601 timestamp ('Z' or '+00:00' or naive) strictly into timezone-aware UTC datetime."""
    if raw is None:
        return None
    if isinstance(raw, datetime):
        return raw.astimezone(timezone.utc) if raw.tzinfo is not None else raw.replace(tzinfo=timezone.utc)
    text = str(raw).strip()
    if not text:
        return None
    try:
        dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
        return dt.astimezone(timezone.utc) if dt.tzinfo is not None else dt.replace(tzinfo=timezone.utc)
    except Exception:
        return None


def _norm_utc_iso(raw: Any, fallback_now: bool = True) -> Optional[str]:
    """Normalize timestamp strings into canonical UTC ISO ('...+00:00') so SQLite lexical sorting never mixes 'Z' and '+'."""
    dt = _parse_utc_dt(raw)
    if dt is not None:
        return dt.isoformat()
    return datetime.now(timezone.utc).isoformat() if fallback_now else None


def _report_cutoff_utc(days: Optional[int]) -> Optional[datetime]:
    """Compute exact UTC cutoff for report filters: days=1 means Today in Vietnam (UTC+7 00:00:00)."""
    if days is None or int(days) <= 0:
        return None
    d = int(days)
    now_utc = datetime.now(timezone.utc)
    if d == 1:
        vn_tz = timezone(timedelta(hours=7))
        now_vn = now_utc.astimezone(vn_tz)
        vn_midnight = now_vn.replace(hour=0, minute=0, second=0, microsecond=0)
        return vn_midnight.astimezone(timezone.utc)
    return now_utc - timedelta(days=d)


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

                -- Separate v8 tables keep v7 out of startup reconciliation, resets and pruning.
                CREATE TABLE IF NOT EXISTS cross_paper_events_v8 (
                    version INTEGER PRIMARY KEY,
                    event TEXT UNIQUE NOT NULL,
                    payload TEXT NOT NULL
                );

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

                CREATE TABLE IF NOT EXISTS orderflow_event_archive_v1 (
                    event_id TEXT PRIMARY KEY,
                    captured_at TEXT NOT NULL,
                    event_type TEXT NOT NULL,
                    exchange TEXT NOT NULL,
                    symbol TEXT NOT NULL,
                    side TEXT NOT NULL,
                    price REAL NOT NULL,
                    notional_usd REAL NOT NULL,
                    payload_json TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_orderflow_archive_time
                    ON orderflow_event_archive_v1(captured_at DESC);
                CREATE INDEX IF NOT EXISTS idx_orderflow_archive_symbol_time
                    ON orderflow_event_archive_v1(symbol, captured_at DESC);

                CREATE TABLE IF NOT EXISTS pending_orders (
                    order_id TEXT PRIMARY KEY,
                    status TEXT NOT NULL,
                    symbol TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    payload_json TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_pending_orders_status
                    ON pending_orders(status, created_at DESC);

                CREATE TABLE IF NOT EXISTS sniper_signals_v8 (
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
                CREATE INDEX IF NOT EXISTS idx_sniper_signals_v8_created
                    ON sniper_signals_v8(created_at DESC);
                CREATE INDEX IF NOT EXISTS idx_sniper_signals_v8_dedup
                    ON sniper_signals_v8(symbol, setup_name, side, created_at DESC);

                -- PERMANENT IMMORTAL WIN-RATE LEDGER (NEVER PRUNED BY 5-DAY DB CLEANUP!)
                CREATE TABLE IF NOT EXISTS sniper_outcomes_ledger_v8 (
                    signal_id TEXT PRIMARY KEY,
                    symbol TEXT NOT NULL,
                    setup_name TEXT NOT NULL,
                    timeframe TEXT NOT NULL,
                    side TEXT NOT NULL,
                    grade TEXT NOT NULL,
                    confluence_score REAL NOT NULL,
                    entry_mid REAL NOT NULL,
                    stop_loss REAL NOT NULL,
                    tp1 REAL NOT NULL,
                    tp2 REAL NOT NULL,
                    tp1_close_pct INTEGER NOT NULL DEFAULT 70,
                    suggested_leverage REAL NOT NULL DEFAULT 10.0,
                    sl_distance_pct REAL NOT NULL DEFAULT 0.0,
                    time_exit_minutes INTEGER NOT NULL DEFAULT 12,
                    status TEXT NOT NULL DEFAULT 'PENDING',
                    realized_r REAL,
                    estimated_roe_pct REAL,
                    confluent_setups_json TEXT NOT NULL DEFAULT '[]',
                    created_at TEXT NOT NULL,
                    resolved_at TEXT,
                    ttl_seconds INTEGER NOT NULL DEFAULT 120,
                    strategy_version TEXT NOT NULL DEFAULT 'legacy',
                    exchange TEXT NOT NULL DEFAULT '',
                    cost_bps REAL,
                    cost_source TEXT GENERATED ALWAYS AS (
                        CASE WHEN cost_bps IS NULL THEN 'FEE_ASSUMED_FALLBACK' ELSE 'COST_BPS_ESTIMATE' END
                    ) VIRTUAL
                );
                CREATE INDEX IF NOT EXISTS idx_outcomes_ledger_v8_created
                    ON sniper_outcomes_ledger_v8(created_at DESC);
                CREATE INDEX IF NOT EXISTS idx_outcomes_ledger_v8_setup
                    ON sniper_outcomes_ledger_v8(setup_name, status);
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

    def cross_latest(self):
        with self._lock:
            row = self._get_conn().execute(
                "SELECT payload FROM cross_paper_events_v8 ORDER BY version DESC LIMIT 1"
            ).fetchone()
            return json.loads(row[0]) if row else None

    def cross_append(self, event, state):
        with self._lock, self._get_conn() as conn:
            result = conn.execute(
                "INSERT OR IGNORE INTO cross_paper_events_v8(version,event,payload) VALUES (?,?,?)",
                (state["version"], event, json.dumps(state, allow_nan=False)),
            )
            return result.rowcount == 1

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

    def save_orderflow_events(self, rows: List[Dict[str, object]]) -> int:
        """Persist deduplicated institutional sweeps and liquidation prints for later review."""
        if not rows:
            return 0
        with self._lock:
            conn = self._get_conn()
            values = []
            for row in rows:
                payload = dict(row.get("payload") or {})
                values.append(
                    (
                        str(row["event_id"]),
                        str(row["captured_at"]),
                        str(row["event_type"]),
                        str(row["exchange"]),
                        str(row["symbol"]),
                        str(row["side"]),
                        float(row.get("price") or 0.0),
                        float(row.get("notional_usd") or 0.0),
                        json.dumps(payload, ensure_ascii=False, separators=(",", ":")),
                    )
                )
            conn.executemany(
                """
                INSERT INTO orderflow_event_archive_v1 (
                    event_id, captured_at, event_type, exchange, symbol, side,
                    price, notional_usd, payload_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(event_id) DO UPDATE SET
                    captured_at = excluded.captured_at,
                    price = excluded.price,
                    notional_usd = excluded.notional_usd,
                    payload_json = excluded.payload_json
                WHERE orderflow_event_archive_v1.price != excluded.price
                   OR orderflow_event_archive_v1.notional_usd != excluded.notional_usd
                   OR orderflow_event_archive_v1.payload_json != excluded.payload_json
                """,
                values,
            )
            conn.commit()
            return len(values)

    def list_orderflow_events(
        self,
        symbol: Optional[str] = None,
        since: Optional[str] = None,
        limit: int = 100,
    ) -> List[Dict[str, object]]:
        """Read newest archived events, optionally filtered by symbol and cutoff timestamp."""
        clauses: List[str] = []
        params: List[object] = []
        if symbol:
            clauses.append("symbol = ?")
            params.append(symbol.upper().strip())
        if since:
            clauses.append("captured_at >= ?")
            params.append(since)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        params.append(max(1, min(500, int(limit))))
        with self._lock:
            conn = self._get_conn()
            rows = conn.execute(
                f"""
                SELECT event_id, captured_at, event_type, exchange, symbol, side,
                       price, notional_usd, payload_json
                FROM orderflow_event_archive_v1
                {where}
                ORDER BY captured_at DESC
                LIMIT ?
                """,
                tuple(params),
            ).fetchall()
            out: List[Dict[str, object]] = []
            for row in rows:
                item = dict(row)
                try:
                    item["payload"] = json.loads(str(item.pop("payload_json") or "{}"))
                except (TypeError, ValueError, json.JSONDecodeError):
                    item["payload"] = {}
                out.append(item)
            return out

    def get_orderflow_window_context(
        self,
        symbol: str,
        now: Optional[datetime] = None,
    ) -> Dict[str, float]:
        """Aggregate archived whale and liquidation flow for the last 15 and 60 minutes."""
        ref = now or datetime.now(timezone.utc)
        if ref.tzinfo is None:
            ref = ref.replace(tzinfo=timezone.utc)
        cutoff_15 = (ref - timedelta(minutes=15)).isoformat()
        cutoff_60 = (ref - timedelta(minutes=60)).isoformat()
        normalized = str(symbol or "").upper().strip()
        with self._lock:
            conn = self._get_conn()
            row = conn.execute(
                """
                SELECT
                  COALESCE(SUM(CASE WHEN captured_at >= ? AND event_type='WHALE_SWEEP' AND side='BUY' THEN notional_usd ELSE 0 END),0) AS whale_buy_15m_usd,
                  COALESCE(SUM(CASE WHEN captured_at >= ? AND event_type='WHALE_SWEEP' AND side='SELL' THEN notional_usd ELSE 0 END),0) AS whale_sell_15m_usd,
                  COALESCE(SUM(CASE WHEN captured_at >= ? AND event_type='WHALE_SWEEP' AND side='BUY' THEN notional_usd ELSE 0 END),0) AS whale_buy_60m_usd,
                  COALESCE(SUM(CASE WHEN captured_at >= ? AND event_type='WHALE_SWEEP' AND side='SELL' THEN notional_usd ELSE 0 END),0) AS whale_sell_60m_usd,
                  COALESCE(SUM(CASE WHEN captured_at >= ? AND event_type='LIQUIDATION' AND side='LONG' THEN notional_usd ELSE 0 END),0) AS long_liq_15m_usd,
                  COALESCE(SUM(CASE WHEN captured_at >= ? AND event_type='LIQUIDATION' AND side='SHORT' THEN notional_usd ELSE 0 END),0) AS short_liq_15m_usd,
                  COALESCE(SUM(CASE WHEN captured_at >= ? AND event_type='LIQUIDATION' AND side='LONG' THEN notional_usd ELSE 0 END),0) AS long_liq_60m_usd,
                  COALESCE(SUM(CASE WHEN captured_at >= ? AND event_type='LIQUIDATION' AND side='SHORT' THEN notional_usd ELSE 0 END),0) AS short_liq_60m_usd,
                  SUM(CASE WHEN captured_at >= ? AND event_type='WHALE_SWEEP' THEN 1 ELSE 0 END) AS whale_count_15m,
                  SUM(CASE WHEN event_type='WHALE_SWEEP' THEN 1 ELSE 0 END) AS whale_count_60m,
                  SUM(CASE WHEN captured_at >= ? THEN 1 ELSE 0 END) AS event_count_15m,
                  COUNT(*) AS event_count_60m
                FROM orderflow_event_archive_v1
                WHERE symbol = ? AND captured_at >= ?
                """,
                (
                    cutoff_15, cutoff_15, cutoff_60, cutoff_60,
                    cutoff_15, cutoff_15, cutoff_60, cutoff_60,
                    cutoff_15, cutoff_60, cutoff_15, normalized, cutoff_60,
                ),
            ).fetchone()
            result = {key: float(row[key] or 0.0) for key in row.keys()} if row is not None else {}
        result["whale_net_15m_usd"] = result.get("whale_buy_15m_usd", 0.0) - result.get("whale_sell_15m_usd", 0.0)
        result["whale_net_60m_usd"] = result.get("whale_buy_60m_usd", 0.0) - result.get("whale_sell_60m_usd", 0.0)
        return result

    def prune_orderflow_events(self, retention_days: int = 1, max_rows: int = 100000) -> int:
        """Bound archive growth by age and row count; keep the freshest event rows."""
        cutoff_iso = (datetime.now(timezone.utc) - timedelta(days=max(1, int(retention_days)))).isoformat()
        cap = max(1000, int(max_rows))
        with self._lock:
            conn = self._get_conn()
            cur = conn.execute(
                "DELETE FROM orderflow_event_archive_v1 WHERE captured_at < ?",
                (cutoff_iso,),
            )
            deleted = max(0, int(cur.rowcount or 0))
            cur = conn.execute(
                """
                DELETE FROM orderflow_event_archive_v1
                WHERE event_id NOT IN (
                    SELECT event_id FROM orderflow_event_archive_v1
                    ORDER BY captured_at DESC LIMIT ?
                )
                """,
                (cap,),
            )
            deleted += max(0, int(cur.rowcount or 0))
            conn.commit()
            return deleted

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
                "sniper_signals": _cnt("SELECT COUNT(*) FROM sniper_signals_v8"),
                "sniper_outcomes_ledger": _cnt("SELECT COUNT(*) FROM sniper_outcomes_ledger_v8"),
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
                DELETE FROM sniper_signals_v8
                WHERE created_at < ?
                   OR signal_id NOT IN (
                       SELECT signal_id FROM sniper_signals_v8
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
        created_iso = _norm_utc_iso(signal_dict.get("created_at"), fallback_now=True) or datetime.now(timezone.utc).isoformat()
        created_dt = _parse_utc_dt(created_iso) or datetime.now(timezone.utc)
        if not (sig_id and sym and setup and side):
            return None

        payload = dict(signal_dict)
        payload["confluence_score"] = round(score, 1)
        payload["created_at"] = created_iso

        with self._lock:
            conn = self._get_conn()
            if dedup_window_minutes > 0:
                # Compare strictly around the signal's OWN created_at (NOT wall-clock now!) and check both Z & +00:00 rows
                recent_candidates = conn.execute(
                    """
                    SELECT signal_id, confluence_score, created_at, payload_json
                    FROM sniper_signals_v8
                    WHERE symbol = ? AND setup_name = ? AND side = ?
                    ORDER BY created_at DESC
                    LIMIT 8
                    """,
                    (sym, setup, side),
                ).fetchall()
                existing = None
                window_sec = float(dedup_window_minutes) * 60.0
                for cand in recent_candidates:
                    try:
                        previous = json.loads(cand["payload_json"] or "{}")
                    except (ValueError, TypeError):
                        continue
                    if (previous.get("strategy_version") or "legacy") != (payload.get("strategy_version") or "legacy"):
                        continue
                    if (previous.get("exchange") or "") != (payload.get("exchange") or ""):
                        continue
                    cand_dt = _parse_utc_dt(cand["created_at"])
                    if cand_dt is not None and abs((created_dt - cand_dt).total_seconds()) <= window_sec:
                        existing = cand
                        break
                if existing is not None:
                    # Keep the original signal_id to avoid duplicate clutter while upgrading score/metadata
                    prev_id = str(existing["signal_id"])
                    if payload.get("strategy_version", "legacy") != "legacy":
                        return prev_id  # Never rewrite entry/TTL of an existing actionable ticket.
                    prev_score = float(existing["confluence_score"] or 0.0)
                    try:
                        prev_payload = json.loads(existing["payload_json"] or "{}")
                        if not isinstance(prev_payload, dict):
                            prev_payload = {}
                    except Exception:
                        prev_payload = {}
                    was_sent = bool(prev_payload.get("telegram_sent", False))
                    now_sent = bool(payload.get("telegram_sent", False))
                    merged_sent = was_sent or now_sent
                    if score >= prev_score:
                        payload["signal_id"] = prev_id
                        payload["telegram_sent"] = merged_sent
                        conn.execute(
                            """
                            UPDATE sniper_signals_v8
                            SET timeframe = ?, confluence_score = ?, grade = ?, created_at = ?, payload_json = ?
                            WHERE signal_id = ?
                            """,
                            (tf, round(score, 1), grade, created_iso, json.dumps(payload, ensure_ascii=False), prev_id),
                        )
                        self._upsert_permanent_ledger_row(conn, payload)
                        conn.commit()
                    elif now_sent and not was_sent:
                        prev_payload["telegram_sent"] = True
                        conn.execute(
                            "UPDATE sniper_signals_v8 SET payload_json = ? WHERE signal_id = ?",
                            (json.dumps(prev_payload, ensure_ascii=False), prev_id),
                        )
                        conn.commit()
                    return prev_id

            conn.execute(
                """
                INSERT INTO sniper_signals_v8 (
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
            # Mirror into IMMORTAL permanent win-rate ledger (never deleted by 5-day cleanup!)
            self._upsert_permanent_ledger_row(conn, payload)
            conn.commit()
            return sig_id

    def is_sniper_signal_telegram_sent(self, signal_id: str) -> bool:
        """Check persistent SQLite delivery flag for a canonical Sniper signal card."""
        sig_id = str(signal_id or "").strip()
        if not sig_id:
            return False
        with self._lock:
            row = self._get_conn().execute(
                "SELECT payload_json FROM sniper_signals_v8 WHERE signal_id = ?",
                (sig_id,),
            ).fetchone()
            if not row:
                return False
            try:
                payload = json.loads(row["payload_json"] or "{}")
                return bool(isinstance(payload, dict) and payload.get("telegram_sent", False))
            except Exception:
                return False

    def block_conflicting_retries(self, directions) -> None:
        """Veto unsent tickets across later waves and restarts without changing outcomes."""
        if not directions:
            return
        cutoff = (datetime.now(timezone.utc) - timedelta(minutes=5)).isoformat()
        with self._lock:
            conn = self._get_conn()
            with conn:
                conn.executemany(
                    """UPDATE sniper_signals_v8
                       SET payload_json = json_set(payload_json, '$.retry_blocked', 'DIRECTION_CONFLICT')
                       WHERE symbol = ? AND side = ? AND created_at >= ?
                         AND COALESCE(json_extract(payload_json, '$.telegram_sent'), 0) = 0""",
                    [(symbol, side, cutoff) for symbol, side in directions],
                )

    def mark_sniper_signal_telegram_sent(self, signal_id: str) -> bool:
        """Atomically persist telegram_sent=True after confirmed Telegram Bot API delivery."""
        sig_id = str(signal_id or "").strip()
        if not sig_id:
            return False
        with self._lock:
            conn = self._get_conn()
            row = conn.execute(
                "SELECT payload_json FROM sniper_signals_v8 WHERE signal_id = ?",
                (sig_id,),
            ).fetchone()
            if not row:
                return False
            try:
                payload = json.loads(row["payload_json"] or "{}")
                if not isinstance(payload, dict):
                    payload = {}
            except Exception:
                payload = {}
            if payload.get("telegram_sent") is True:
                return True
            payload["telegram_sent"] = True
            conn.execute(
                "UPDATE sniper_signals_v8 SET payload_json = ? WHERE signal_id = ?",
                (json.dumps(payload, ensure_ascii=False), sig_id),
            )
            conn.commit()
            return True

    def prune_expired_sniper_signals(self, retention_days: int = 5) -> int:
        """Delete persisted Sniper signals older than `retention_days` days."""
        cutoff = (datetime.now(timezone.utc) - timedelta(days=max(1, int(retention_days)))).isoformat()
        with self._lock:
            conn = self._get_conn()
            cur = conn.execute(
                "DELETE FROM sniper_signals_v8 WHERE created_at < ?",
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
        """Persist auto-graded TP1/TP2/SL/TIME_EXIT/UNFILLED outcome directly into sniper_signals_v8."""
        sid = str(signal_id or "").strip()
        if not sid:
            return False
        with self._lock:
            conn = self._get_conn()
            row = conn.execute(
                "SELECT payload_json FROM sniper_signals_v8 WHERE signal_id = ?",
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
                "UPDATE sniper_signals_v8 SET payload_json = ? WHERE signal_id = ?",
                (json.dumps(payload, ensure_ascii=False), sid),
            )
            self._upsert_permanent_ledger_row(conn, payload)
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
                    SELECT payload_json FROM sniper_signals_v8
                    WHERE confluence_score >= ? AND created_at >= ?
                    ORDER BY created_at DESC
                    LIMIT ?
                    """,
                    (float(min_score), cutoff, max(1, int(limit))),
                ).fetchall()
            else:
                rows = conn.execute(
                    """
                    SELECT payload_json FROM sniper_signals_v8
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

    # --- PERMANENT IMMORTAL WIN-RATE LEDGER (NEVER PRUNED BY 5-DAY DB CLEANUP) ---
    @staticmethod
    def _upsert_permanent_ledger_row(conn: sqlite3.Connection, data: Dict[str, Any]) -> None:
        sig_id = str(data.get("signal_id") or "").strip()
        sym = str(data.get("symbol") or "").upper().strip()
        setup = str(data.get("setup_name") or "").strip()
        side = str(data.get("side") or "").upper().strip()
        if not (sig_id and sym and setup and side):
            return
        score = float(data.get("confluence_score") or 0.0)
        grade_up = str(data.get("grade") or ("S" if score >= 90.0 else "A+" if score >= 80.0 else "A")).strip().upper()
        # Never pollute the permanent win-rate ledger with sub-70 shadow setups or AI-vetoed REJECTED signals
        if score < 70.0 or grade_up == "REJECTED":
            return
        e_lo = float(data.get("entry_low") or 0.0)
        e_hi = float(data.get("entry_high") or 0.0)
        entry_mid = float(data.get("entry_mid") or data.get("entry_price") or 0.0) or (
            (e_lo + e_hi) / 2.0 if (e_lo > 0.0 and e_hi > 0.0) else (e_lo or e_hi)
        )
        sl = float(data.get("stop_loss") or 0.0)
        tp1 = float(data.get("tp1") or 0.0)
        tp2 = float(data.get("tp2") or 0.0)
        lev = float(data.get("suggested_leverage") or 10.0)
        sl_dist_pct = float(data.get("sl_distance_pct") or 0.0)
        if sl_dist_pct <= 0.0 and entry_mid > 0.0 and sl > 0.0:
            sl_dist_pct = abs(entry_mid - sl) / entry_mid * 100.0
        status = str(data.get("outcome_status") or data.get("status") or "PENDING").upper().strip()
        if status not in ("PENDING", "HIT_TP2", "HIT_TP1", "HIT_SL", "TIME_EXIT", "UNFILLED"):
            status = "PENDING"
        realized_r = float(data["realized_r"]) if data.get("realized_r") is not None else None
        est_roe = (
            round(realized_r * sl_dist_pct * lev, 2)
            if (realized_r is not None and sl_dist_pct > 0.0)
            else None
        )
        confluent = data.get("confluent_setups") or []
        confluent_json = (
            confluent
            if isinstance(confluent, str)
            else json.dumps(list(confluent), ensure_ascii=False)
        )
        created_iso = _norm_utc_iso(data.get("created_at"), fallback_now=True) or datetime.now(timezone.utc).isoformat()
        resolved_iso = _norm_utc_iso(data.get("resolved_at"), fallback_now=False)
        conn.execute(
            """
            INSERT INTO sniper_outcomes_ledger_v8 (
                signal_id, symbol, setup_name, timeframe, side, grade, confluence_score,
                entry_mid, stop_loss, tp1, tp2, tp1_close_pct, suggested_leverage,
                sl_distance_pct, time_exit_minutes, status, realized_r, estimated_roe_pct,
                confluent_setups_json, created_at, resolved_at,
                ttl_seconds, strategy_version, exchange, cost_bps
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(signal_id) DO UPDATE SET
                grade = excluded.grade,
                confluence_score = MAX(sniper_outcomes_ledger_v8.confluence_score, excluded.confluence_score),
                status = CASE
                    WHEN excluded.status != 'PENDING' THEN excluded.status
                    ELSE sniper_outcomes_ledger_v8.status
                END,
                realized_r = COALESCE(excluded.realized_r, sniper_outcomes_ledger_v8.realized_r),
                estimated_roe_pct = COALESCE(excluded.estimated_roe_pct, sniper_outcomes_ledger_v8.estimated_roe_pct),
                confluent_setups_json = CASE
                    WHEN length(excluded.confluent_setups_json) > 2 THEN excluded.confluent_setups_json
                    ELSE sniper_outcomes_ledger_v8.confluent_setups_json
                END,
                resolved_at = COALESCE(excluded.resolved_at, sniper_outcomes_ledger_v8.resolved_at)
            """,
            (
                sig_id,
                sym,
                setup,
                str(data.get("timeframe") or "5m").lower().strip(),
                side,
                grade_up,
                round(score, 1),
                entry_mid,
                sl,
                tp1,
                tp2,
                int(data.get("tp1_close_pct") or 70),
                lev,
                round(sl_dist_pct, 4),
                int(data.get("time_exit_minutes") or 12),
                status,
                round(realized_r, 3) if realized_r is not None else None,
                est_roe,
                confluent_json,
                created_iso,
                resolved_iso,
                int(data.get("ttl_seconds") or 120),
                str(data.get("strategy_version") or "legacy"),
                str(data.get("exchange") or ""),
                data.get("cost_bps"),
            ),
        )

    def deduplicate_sniper_records(self) -> Dict[str, int]:
        """Remove historical duplicate Sniper rows (same symbol+setup+side within same minute) & normalize Z->+00:00."""
        removed_sig = 0
        removed_led = 0
        with self._lock:
            conn = self._get_conn()
            # 1. Deduplicate sniper_outcomes_ledger_v8 (keep best resolved/highest score row per natural key)
            led_rows = conn.execute("SELECT * FROM sniper_outcomes_ledger_v8").fetchall()
            best_led: Dict[tuple, Dict[str, Any]] = {}
            dup_led_ids: List[str] = []
            for r in led_rows:
                d = dict(r)
                sid = str(d.get("signal_id") or "")
                score = float(d.get("confluence_score") or 0.0)
                grade_up = str(d.get("grade") or "").upper()
                if score < 70.0 or grade_up == "REJECTED":
                    dup_led_ids.append(sid)
                    continue
                dt = _parse_utc_dt(d.get("created_at"))
                minute_key = dt.strftime("%Y-%m-%dT%H:%M") if dt is not None else str(d.get("created_at") or "")[:16]
                nat_key = (
                    str(d.get("symbol") or "").upper(),
                    str(d.get("setup_name") or ""),
                    str(d.get("side") or "").upper(),
                    minute_key,
                    d.get("strategy_version") or "legacy",
                    d.get("exchange") or "",
                )
                rank = (
                    1 if str(d.get("status") or "PENDING") != "PENDING" else 0,
                    score,
                    1 if d.get("resolved_at") else 0,
                    sid,
                )
                prev = best_led.get(nat_key)
                if prev is None:
                    best_led[nat_key] = {"row": d, "rank": rank}
                elif rank > prev["rank"]:
                    dup_led_ids.append(str(prev["row"]["signal_id"]))
                    best_led[nat_key] = {"row": d, "rank": rank}
                else:
                    dup_led_ids.append(sid)
                # Normalize Z -> +00:00 in place
                norm_c = _norm_utc_iso(d.get("created_at"), fallback_now=False)
                norm_r = _norm_utc_iso(d.get("resolved_at"), fallback_now=False)
                if norm_c and norm_c != d.get("created_at"):
                    conn.execute("UPDATE sniper_outcomes_ledger_v8 SET created_at = ? WHERE signal_id = ?", (norm_c, sid))
                if norm_r and norm_r != d.get("resolved_at"):
                    conn.execute("UPDATE sniper_outcomes_ledger_v8 SET resolved_at = ? WHERE signal_id = ?", (norm_r, sid))
            for sid in dup_led_ids:
                conn.execute("DELETE FROM sniper_outcomes_ledger_v8 WHERE signal_id = ?", (sid,))
                removed_led += 1

            # 2. Deduplicate sniper_signals_v8 with the same natural minute key
            sig_rows = conn.execute("SELECT signal_id, symbol, setup_name, side, confluence_score, created_at, payload_json FROM sniper_signals_v8").fetchall()
            best_sig: Dict[tuple, Dict[str, Any]] = {}
            dup_sig_ids: List[str] = []
            for r in sig_rows:
                sid = str(r["signal_id"])
                dt = _parse_utc_dt(r["created_at"])
                minute_key = dt.strftime("%Y-%m-%dT%H:%M") if dt is not None else str(r["created_at"] or "")[:16]
                metadata = json.loads(r["payload_json"] or "{}")
                nat_key = (str(r["symbol"]).upper(), str(r["setup_name"]), str(r["side"]).upper(), minute_key, metadata.get("strategy_version") or "legacy", metadata.get("exchange") or "")
                rank = (float(r["confluence_score"] or 0.0), sid)
                prev = best_sig.get(nat_key)
                if prev is None:
                    best_sig[nat_key] = {"sid": sid, "rank": rank}
                elif rank > prev["rank"]:
                    dup_sig_ids.append(prev["sid"])
                    best_sig[nat_key] = {"sid": sid, "rank": rank}
                else:
                    dup_sig_ids.append(sid)
                norm_c = _norm_utc_iso(r["created_at"], fallback_now=False)
                if norm_c and norm_c != r["created_at"]:
                    try:
                        p = json.loads(r["payload_json"])
                        if isinstance(p, dict):
                            p["created_at"] = norm_c
                            conn.execute(
                                "UPDATE sniper_signals_v8 SET created_at = ?, payload_json = ? WHERE signal_id = ?",
                                (norm_c, json.dumps(p, ensure_ascii=False), sid),
                            )
                    except Exception:
                        conn.execute("UPDATE sniper_signals_v8 SET created_at = ? WHERE signal_id = ?", (norm_c, sid))
            for sid in dup_sig_ids:
                conn.execute("DELETE FROM sniper_signals_v8 WHERE signal_id = ?", (sid,))
                removed_sig += 1
            conn.commit()
        return {"sniper_signals_deduped": removed_sig, "ledger_deduped": removed_led}

    def save_permanent_outcome(self, outcome_dict: Dict[str, Any]) -> None:
        """Upsert any tracked Sniper signal or resolved outcome into the permanent win-rate ledger."""
        with self._lock:
            conn = self._get_conn()
            self._upsert_permanent_ledger_row(conn, outcome_dict)
            conn.commit()

    def reset_sniper_report(self, clear_signals_journal: bool = True) -> Dict[str, int]:
        """Explicit user-requested reset of Sniper Win-Rate ledger (and signal journal so old PENDING rows cannot resurrect)."""
        with self._lock:
            conn = self._get_conn()
            led_cur = conn.execute("DELETE FROM sniper_outcomes_ledger_v8")
            deleted_ledger = int(led_cur.rowcount or 0)
            deleted_signals = 0
            if clear_signals_journal:
                sig_cur = conn.execute("DELETE FROM sniper_signals_v8")
                deleted_signals = int(sig_cur.rowcount or 0)
            conn.commit()
        return {
            "deleted_ledger": max(0, deleted_ledger),
            "deleted_signals": max(0, deleted_signals),
        }

    def list_permanent_outcomes(
        self, days: Optional[int] = None, limit: int = 10000
    ) -> List[Dict[str, Any]]:
        """List deduplicated permanent Sniper ledger rows (never deleted by 5-day DB cleanup)."""
        cutoff_dt = _report_cutoff_utc(days)
        with self._lock:
            conn = self._get_conn()
            rows = conn.execute(
                """
                SELECT * FROM sniper_outcomes_ledger_v8
                ORDER BY created_at DESC
                LIMIT ?
                """,
                (max(1, int(limit) * 2),),
            ).fetchall()
        # Filter cleanly by true UTC datetime (immune to 'Z' vs '+00:00') and dedup natural minute-key duplicates
        dedup_map: Dict[tuple, Dict[str, Any]] = {}
        for r in rows:
            d = dict(r)
            score = float(d.get("confluence_score") or 0.0)
            grade_up = str(d.get("grade") or "").upper()
            if score < 70.0 or grade_up == "REJECTED":
                continue
            dt = _parse_utc_dt(d.get("created_at"))
            if cutoff_dt is not None and (dt is None or dt < cutoff_dt):
                continue
            try:
                d["confluent_setups"] = json.loads(d.pop("confluent_setups_json", "[]") or "[]")
            except Exception:
                d["confluent_setups"] = []
            d["outcome_status"] = d["status"]
            if dt is not None:
                d["created_at"] = dt.isoformat()
            res_dt = _parse_utc_dt(d.get("resolved_at"))
            if res_dt is not None:
                d["resolved_at"] = res_dt.isoformat()

            minute_key = dt.strftime("%Y-%m-%dT%H:%M") if dt is not None else str(d.get("created_at") or "")[:16]
            nat_key = (
                str(d.get("symbol") or "").upper(),
                str(d.get("setup_name") or ""),
                str(d.get("side") or "").upper(),
                minute_key,
                d.get("strategy_version") or "legacy",
                d.get("exchange") or "",
            )
            rank = (1 if d["status"] != "PENDING" else 0, score, str(d.get("signal_id") or ""))
            prev = dedup_map.get(nat_key)
            if prev is None or rank > prev["_rank"]:
                d["_rank"] = rank
                dedup_map[nat_key] = d

        out = sorted(dedup_map.values(), key=lambda x: str(x.get("created_at") or ""), reverse=True)[: max(1, int(limit))]
        for item in out:
            item.pop("_rank", None)
        return out

    def build_permanent_winrate_report(self, days: Optional[int] = None) -> Dict[str, Any]:
        """Compute full All-Time / N-day Win-Rate analytics across 17 Sniper setups & Auto-Bot."""
        all_time_rows = self.list_permanent_outcomes(days=None, limit=20000)
        cutoff_dt = _report_cutoff_utc(days)
        if cutoff_dt is not None:
            all_rows = [
                r for r in all_time_rows
                if (_parse_utc_dt(r.get("created_at")) or datetime.min.replace(tzinfo=timezone.utc)) >= cutoff_dt
            ]
        else:
            all_rows = all_time_rows

        eval_statuses = ("HIT_TP2", "HIT_TP1", "HIT_SL", "TIME_EXIT")
        evaluated = [r for r in all_rows if r.get("status") in eval_statuses]
        pending = [r for r in all_rows if r.get("status") == "PENDING"]
        unfilled = [r for r in all_rows if r.get("status") == "UNFILLED"]

        # Chronological sort for equity curve & streak calculations
        eval_chrono = sorted(evaluated, key=lambda r: str(r.get("resolved_at") or r.get("created_at") or ""))

        def _summarize(group: List[Dict[str, Any]]) -> Dict[str, Any]:
            n = len(group)
            if n == 0:
                return {
                    "evaluated": 0,
                    "wins": 0,
                    "breakevens": 0,
                    "losses": 0,
                    "tp2_hits": 0,
                    "tp1_hits": 0,
                    "sl_hits": 0,
                    "time_exits": 0,
                    "time_exit_wins": 0,
                    "time_exit_flat": 0,
                    "time_exit_losses": 0,
                    "win_rate_pct": 0.0,
                    "tp_hit_rate_pct": 0.0,
                    "total_r": 0.0,
                    "avg_r": 0.0,
                    "profit_factor": 0.0,
                    "avg_roe_pct": 0.0,
                }
            wins = losses = breakevens = 0
            tp2 = tp1 = sl = te = te_w = te_f = te_l = 0
            rs: List[float] = []
            roes: List[float] = []
            for r in group:
                st = str(r.get("status") or "").upper()
                rv = float(r.get("realized_r") or 0.0)
                rs.append(rv)
                cls = classify_outcome_result(st, rv)
                if cls == "WIN":
                    wins += 1
                elif cls == "LOSS":
                    losses += 1
                else:
                    breakevens += 1

                if st == "HIT_TP2":
                    tp2 += 1
                elif st == "HIT_TP1":
                    tp1 += 1
                elif st == "HIT_SL":
                    sl += 1
                elif st == "TIME_EXIT":
                    te += 1
                    if cls == "WIN":
                        te_w += 1
                    elif cls == "LOSS":
                        te_l += 1
                    else:
                        te_f += 1

                if r.get("estimated_roe_pct") is not None:
                    roes.append(float(r["estimated_roe_pct"]))
                else:
                    sl_p = float(r.get("sl_distance_pct") or 0.0)
                    lv = float(r.get("suggested_leverage") or 10.0)
                    if sl_p > 0.0:
                        roes.append(round(rv * sl_p * lv, 2))

            decisive = wins + losses
            wr = round((wins / decisive) * 100.0, 2) if decisive > 0 else 0.0
            tp_hit_rate = round(((tp1 + tp2) / n) * 100.0, 2) if n > 0 else 0.0
            gross_win = sum(x for x in rs if x > 0.0)
            gross_loss = abs(sum(x for x in rs if x < 0.0))
            pf = round(gross_win / gross_loss, 2) if gross_loss > 1e-9 else (9.99 if gross_win > 0.0 else 0.0)
            return {
                "evaluated": n,
                "wins": wins,
                "breakevens": breakevens,
                "losses": losses,
                "tp2_hits": tp2,
                "tp1_hits": tp1,
                "sl_hits": sl,
                "time_exits": te,
                "time_exit_wins": te_w,
                "time_exit_flat": te_f,
                "time_exit_losses": te_l,
                "win_rate_pct": wr,
                "tp_hit_rate_pct": tp_hit_rate,
                "total_r": round(sum(rs), 3),
                "avg_r": round(sum(rs) / n, 3),
                "profit_factor": pf,
                "avg_roe_pct": round(sum(roes) / len(roes), 2) if roes else 0.0,
            }

        # Streaks (breakevens do NOT reset or inflate win/loss streaks) + Cumulative R Equity Curve
        cur_w = cur_l = max_w = max_l = 0
        cum_r = 0.0
        equity_curve: List[Dict[str, Any]] = []
        for idx, r in enumerate(eval_chrono, start=1):
            st = str(r.get("status") or "").upper()
            rv = float(r.get("realized_r") or 0.0)
            cls = classify_outcome_result(st, rv)
            if cls == "WIN":
                cur_w += 1
                cur_l = 0
                max_w = max(max_w, cur_w)
            elif cls == "LOSS":
                cur_l += 1
                cur_w = 0
                max_l = max(max_l, cur_l)
            cum_r = round(cum_r + rv, 3)
            equity_curve.append(
                {
                    "idx": idx,
                    "time": r.get("resolved_at") or r.get("created_at"),
                    "symbol": r.get("symbol"),
                    "setup_name": r.get("setup_name"),
                    "grade": r.get("grade"),
                    "status": st,
                    "r": round(rv, 3),
                    "cum_r": cum_r,
                }
            )

        sliced_curve = equity_curve[-250:]
        curve_start_r = round(sliced_curve[0]["cum_r"] - sliced_curve[0]["r"], 3) if sliced_curve else 0.0

        overall = {
            **_summarize(evaluated),
            "total_tracked": len(all_rows),
            "pending": len(pending),
            "unfilled": len(unfilled),
            "max_win_streak": max_w,
            "max_loss_streak": max_l,
        }

        # Breakdown by Tier: S-Tier (>=90 / grade S), A+ (80-89), A (70-79).
        # Keep a second view for the active strategy version so threshold trials
        # are not blended with older signal and exit logic.
        def _tier_summary(rows: List[Dict[str, Any]]) -> Dict[str, Dict[str, Any]]:
            s_rows = [r for r in rows if r.get("grade") == "S" or float(r.get("confluence_score") or 0.0) >= 90.0]
            ap_rows = [
                r
                for r in rows
                if r not in s_rows and (r.get("grade") == "A+" or float(r.get("confluence_score") or 0.0) >= 80.0)
            ]
            a_rows = [r for r in rows if r not in s_rows and r not in ap_rows]
            return {
                "S_TIER": _summarize(s_rows),
                "A_PLUS": _summarize(ap_rows),
                "A_70_79": _summarize(a_rows),
            }

        by_tier = _tier_summary(evaluated)
        active_evaluated = [
            r for r in evaluated if str(r.get("strategy_version") or "legacy") == SNIPER_STRATEGY_VERSION
        ]
        active_by_tier = _tier_summary(active_evaluated)

        # Breakdown across all Sniper setups (evolution_status ALWAYS computed on All-Time rolling 40 to match live bot!)
        all_setups = [
            "SFP_LIQUIDITY_SWEEP",
            "VWAP_EMA9_PULLBACK",
            "MICRO_FLUSH_RECLAIM",
            "FUNDING_COUNTDOWN_REBOUND",
            "VOLATILITY_SQUEEZE_BREAKOUT",
            "SESSION_ORB_BREAKOUT",
            "BTC_LEADER_ALT_LAGGARD",
            "CVD_ABSORPTION_REVERSAL",
            "VWAP_STRUCTURE_BREAKOUT",
            "BREAK_AND_RETEST_FLIP",
            "FVG_VWAP_MITIGATION",
            "VALUE_AREA_FAILED_AUCTION",
            "OI_TRAPPED_SQUEEZE_CASCADE",
            "WHALE_WALL_BOUNCE",
            "STAT_BTC_ZSCORE_SNAPBACK",
            "DUAL_RSI_CVD_DIVERGENCE",
            "MICRO_FLAG",
            "COMPRESSION_FAKEOUT",
            "NEWS_REACTION_BREAKOUT",
        ]
        seen_names = list(all_setups)
        for r in all_time_rows:
            sn = str(r.get("setup_name") or "")
            if sn and sn not in seen_names:
                seen_names.append(sn)

        all_time_eval = [r for r in all_time_rows if r.get("status") in eval_statuses]

        by_setup: List[Dict[str, Any]] = []
        for sname in seen_names:
            grp = [r for r in evaluated if r.get("setup_name") == sname]
            pend_n = sum(1 for r in pending if r.get("setup_name") == sname)
            st = _summarize(grp)

            # Live Self-Evolution status strictly mirrors SniperHitRateTracker (All-Time last 40 trades)
            evo_grp = [
                r for r in all_time_eval
                if r.get("setup_name") == sname and r.get("strategy_version") == SNIPER_STRATEGY_VERSION
            ][:40]
            evo_st = _summarize(evo_grp)
            evo_n = evo_st["evaluated"]
            evo_decisive = evo_st["wins"] + evo_st["losses"]
            if evo_n < 8:
                evo_state = "COLLECTING"
            elif evo_decisive > 0 and (evo_st["win_rate_pct"] < 52.0 or evo_st["avg_r"] < 0.05):
                evo_state = "SUSPENDED"
            elif evo_n >= 10 and evo_decisive >= 6 and evo_st["win_rate_pct"] >= 65.0 and evo_st["avg_r"] >= 0.35:
                evo_state = "HOT"
            else:
                evo_state = "HEALTHY"
            by_setup.append(
                {
                    "setup_name": sname,
                    "pending": pend_n,
                    "evolution_status": evo_state,
                    "evo_samples": evo_n,
                    **st,
                }
            )
        by_setup.sort(key=lambda x: (x["evaluated"] > 0, x["total_r"], x["win_rate_pct"]), reverse=True)

        # Breakdown by VN Hour (UTC+7) -> discover Golden Trading Hours!
        by_hour_map: Dict[int, List[Dict[str, Any]]] = {}
        for r in evaluated:
            dt = _parse_utc_dt(r.get("created_at"))
            if dt is None:
                continue
            hr_vn = (dt + timedelta(hours=7)).hour
            by_hour_map.setdefault(hr_vn, []).append(r)
        by_hour_vn = [
            {"hour_vn": h, **_summarize(by_hour_map[h])}
            for h in sorted(by_hour_map.keys())
        ]

        # Breakdown by Symbol -> top best & worst coins
        by_sym_map: Dict[str, List[Dict[str, Any]]] = {}
        for r in evaluated:
            sym = str(r.get("symbol") or "")
            if sym:
                by_sym_map.setdefault(sym, []).append(r)
        by_symbol = sorted(
            [{"symbol": s, **_summarize(rows)} for s, rows in by_sym_map.items()],
            key=lambda x: (x["total_r"], x["win_rate_pct"]),
            reverse=True,
        )[:20]

        # Auto-Bot Permanent Closed Trade Telemetry by strategy_kind
        autobot_strategies: List[Dict[str, Any]] = []
        with self._lock:
            conn = self._get_conn()
            if cutoff_dt is not None:
                t_rows = conn.execute(
                    """
                    SELECT strategy_kind, source, net_pnl_usd, label_win
                    FROM trade_telemetry
                    WHERE status = 'closed' AND source != 'backtest' AND opened_at >= ?
                    """,
                    (cutoff_dt.isoformat(),),
                ).fetchall()
            else:
                t_rows = conn.execute(
                    """
                    SELECT strategy_kind, source, net_pnl_usd, label_win
                    FROM trade_telemetry
                    WHERE status = 'closed' AND source != 'backtest'
                    """
                ).fetchall()
        bot_map: Dict[str, List[Dict[str, Any]]] = {}
        for tr in t_rows:
            bot_map.setdefault(str(tr["strategy_kind"]), []).append(dict(tr))
        for sk, rows in sorted(bot_map.items()):
            n = len(rows)
            wins = sum(1 for x in rows if int(x.get("label_win") or 0) == 1)
            pnl = sum(float(x.get("net_pnl_usd") or 0.0) for x in rows)
            autobot_strategies.append(
                {
                    "strategy_kind": sk,
                    "evaluated": n,
                    "wins": wins,
                    "losses": n - wins,
                    "win_rate_pct": round((wins / n) * 100.0, 2) if n else 0.0,
                    "net_pnl_usd": round(pnl, 2),
                }
            )

        versions = sorted({str(r.get("strategy_version") or "legacy") for r in all_rows})
        by_version = [
            {"strategy_version": version, **_summarize([
                r for r in evaluated if str(r.get("strategy_version") or "legacy") == version
            ])}
            for version in versions
        ]
        return {
            "active_strategy_version": SNIPER_STRATEGY_VERSION,
            "by_version": by_version,
            "days": int(days) if (days is not None and int(days) > 0) else 0,
            "permanent_storage": True,
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "overall": overall,
            "by_tier": by_tier,
            "active_by_tier": active_by_tier,
            "by_setup": by_setup,
            "equity_curve": sliced_curve,
            "equity_curve_start_r": curve_start_r,
            "by_hour_vn": by_hour_vn,
            "by_symbol": by_symbol,
            "autobot_strategies": autobot_strategies,
            "recent_resolved": list(reversed(eval_chrono[-30:])),
        }
