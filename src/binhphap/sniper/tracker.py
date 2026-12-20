"""Autonomous Self-Evaluating Real Hit-Rate Tracker for Manual M1/M3/M5 Sniper.

Evaluates emitted & shadow signals against subsequent real M1 candles using
conservative SL-before-TP ordering (zero optimism bias). Automatically suspends
any setup whose empirical win-rate or R-expectancy falls below strict thresholds.

Python 3.9+ compatible.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Tuple

from binhphap.core.domain import Candle
from binhphap.exchanges.historical_store import closed_candles
from binhphap.sniper.models import (
    SNIPER_STRATEGY_VERSION,
    SniperScorecard,
    SniperSetupStats,
    SniperSignal,
    SniperTrackedOutcome,
)


# Every filled & closed trade counts toward Win-Rate: profit (> 0R) = WIN, loss (< 0R) = LOSS, exact 0R = BREAKEVEN.
WIN_R_THRESHOLD = 0.0
LOSS_R_THRESHOLD = 0.0


def classify_outcome_result(status: str, realized_r: Optional[float]) -> str:
    """Classify every filled & closed trade strictly as 'WIN' or 'LOSS' (no fake 'draw').

    - HIT_TP2 / HIT_TP1 -> 'WIN' (or 'LOSS' only if negative realized_r)
    - HIT_SL            -> 'LOSS'
    - TIME_EXIT         -> 'WIN' if realized_r > 0 else 'LOSS'
    - UNFILLED/PENDING  -> 'BREAKEVEN' (sentinel: not filled / not closed yet; excluded from Win-Rate)
    """
    st = str(status or "").upper().strip()
    rv = float(realized_r) if realized_r is not None else 0.0
    if st in ("HIT_TP2", "HIT_TP1"):
        return "WIN" if rv >= 0.0 else "LOSS"
    if st == "HIT_SL":
        return "LOSS"
    if st == "TIME_EXIT":
        return "WIN" if rv > 0.0 else "LOSS"
    return "BREAKEVEN"


def _ensure_utc(dt: datetime) -> datetime:
    return dt.astimezone(timezone.utc) if dt.tzinfo is not None else dt.replace(tzinfo=timezone.utc)


class SniperHitRateTracker:
    """Tracks real candle outcomes of Sniper setups and auto-suspends losing setups."""

    def __init__(
        self,
        min_samples_for_suspension: int = 8,
        min_win_rate_pct: float = 52.0,
        min_expectancy_r: float = 0.05,
        rolling_window_per_setup: int = 40,
        max_records: int = 5000,
    ) -> None:
        self.min_samples_for_suspension = max(3, min_samples_for_suspension)
        self.min_win_rate_pct = min_win_rate_pct
        self.min_expectancy_r = min_expectancy_r
        self.rolling_window_per_setup = max(10, rolling_window_per_setup)
        self.max_records = max(50, max_records)
        self._records: Dict[str, SniperTrackedOutcome] = {}

    def record_signal(self, signal: SniperSignal) -> SniperTrackedOutcome:
        """Register a Sniper signal for automatic post-signal candle grading."""
        if signal.signal_id in self._records:
            return self._records[signal.signal_id]
        entry_mid = (signal.entry_low + signal.entry_high) / 2.0
        rec = SniperTrackedOutcome(
            signal_id=signal.signal_id,
            strategy_version=signal.strategy_version,
            exchange=signal.exchange,
            symbol=signal.symbol,
            setup_name=signal.setup_name,
            timeframe=signal.timeframe,
            side=signal.side.upper(),
            grade=signal.grade,
            confluence_score=signal.confluence_score,
            entry_mid=entry_mid,
            stop_loss=signal.stop_loss,
            tp1=signal.tp1,
            tp2=signal.tp2,
            tp1_close_pct=int(getattr(signal, "tp1_close_pct", 70) or 70),
            suggested_leverage=float(getattr(signal, "suggested_leverage", 10.0) or 10.0),
            sl_distance_pct=float(getattr(signal, "sl_distance_pct", 0.0) or 0.0),
            confluent_setups=list(getattr(signal, "confluent_setups", []) or []),
            time_exit_minutes=signal.time_exit_minutes,
            cost_bps=signal.cost_bps,
            ttl_seconds=signal.ttl_seconds,
            created_at=_ensure_utc(signal.created_at),
        )
        self._records[rec.signal_id] = rec
        self._prune()
        return rec

    def restore_from_journal(self, rows: List[Dict[str, Any]]) -> int:
        """Hydrate tracker from persisted SQLite sniper_signals so TP/SL grading & Scorecard survive restarts."""
        restored = 0
        for row in rows:
            if not isinstance(row, dict):
                continue
            sig_id = str(row.get("signal_id") or "").strip()
            if not sig_id or sig_id in self._records:
                continue
            sym = str(row.get("symbol") or "").upper().strip()
            setup = str(row.get("setup_name") or "").strip()
            side = str(row.get("side") or "").upper().strip()
            e_lo = float(row.get("entry_low") or 0.0)
            e_hi = float(row.get("entry_high") or 0.0)
            entry_mid = float(row.get("entry_mid") or row.get("entry_price") or 0.0) or (
                (e_lo + e_hi) / 2.0 if (e_lo > 0.0 and e_hi > 0.0) else (e_lo or e_hi)
            )
            sl = float(row.get("stop_loss") or 0.0)
            tp1 = float(row.get("tp1") or 0.0)
            tp2 = float(row.get("tp2") or 0.0)
            if not (sym and setup and side and entry_mid > 0.0 and sl > 0.0 and tp1 > 0.0 and tp2 > 0.0):
                continue
            try:
                raw_ts = row.get("created_at")
                created_dt = (
                    datetime.fromisoformat(str(raw_ts).replace("Z", "+00:00"))
                    if raw_ts
                    else datetime.now(timezone.utc)
                )
                created_dt = _ensure_utc(created_dt)
            except Exception:
                created_dt = datetime.now(timezone.utc)

            raw_res_ts = row.get("resolved_at")
            resolved_dt: Optional[datetime] = None
            if raw_res_ts:
                try:
                    resolved_dt = _ensure_utc(datetime.fromisoformat(str(raw_res_ts).replace("Z", "+00:00")))
                except Exception:
                    resolved_dt = None

            status = str(row.get("outcome_status") or row.get("status") or "PENDING").upper().strip()
            if status not in ("PENDING", "HIT_TP2", "HIT_TP1", "HIT_SL", "TIME_EXIT", "UNFILLED"):
                status = "PENDING"
            realized_r = float(row["realized_r"]) if row.get("realized_r") is not None else None

            self._records[sig_id] = SniperTrackedOutcome(
                signal_id=sig_id,
                strategy_version=str(row.get("strategy_version") or "legacy"),
                exchange=str(row.get("exchange") or ""),
                symbol=sym,
                setup_name=setup,
                timeframe=str(row.get("timeframe") or "5m"),
                side=side,
                grade=str(row.get("grade") or ("A+" if float(row.get("confluence_score") or 0.0) >= 80.0 else "A")),
                confluence_score=float(row.get("confluence_score") or 0.0),
                entry_mid=entry_mid,
                stop_loss=sl,
                tp1=tp1,
                tp2=tp2,
                tp1_close_pct=int(row.get("tp1_close_pct") or 70),
                suggested_leverage=float(row.get("suggested_leverage") or 10.0),
                sl_distance_pct=float(row.get("sl_distance_pct") or 0.0),
                confluent_setups=list(row.get("confluent_setups") or []),
                time_exit_minutes=int(row.get("time_exit_minutes") or 12),
                cost_bps=row.get("cost_bps"),
                ttl_seconds=int(row.get("ttl_seconds") or 120),
                created_at=created_dt,
                status=status,
                realized_r=realized_r,
                resolved_at=resolved_dt,
            )
            restored += 1
        self._prune()
        return restored

    def get_outcome(self, signal_id: str) -> Optional[SniperTrackedOutcome]:
        """Return live tracked outcome for a signal_id if present."""
        return self._records.get(signal_id)

    def get_pending_outcomes(
        self,
        only_expired: bool = False,
        now: Optional[datetime] = None,
    ) -> List[SniperTrackedOutcome]:
        """Return PENDING tracked outcomes sorted oldest-first for startup/historical catch-up grading."""
        ref = _ensure_utc(now) if now is not None else datetime.now(timezone.utc)
        out: List[SniperTrackedOutcome] = []
        for rec in self._records.values():
            if rec.status != "PENDING":
                continue
            if only_expired:
                deadline = _ensure_utc(rec.created_at) + timedelta(minutes=max(3, rec.time_exit_minutes) + 1)
                if ref < deadline:
                    continue
            out.append(rec)
        out.sort(key=lambda r: _ensure_utc(r.created_at))
        return out

    def drop_duplicate(self, duplicate_id: str, canonical_id: Optional[str]) -> None:
        """Remove a short-window duplicate record when SQLite merged it into `canonical_id`."""
        if canonical_id and duplicate_id and duplicate_id != canonical_id:
            self._records.pop(duplicate_id, None)

    def _prune(self) -> None:
        if len(self._records) <= self.max_records:
            return
        ordered = sorted(
            self._records.values(),
            key=lambda r: _ensure_utc(r.created_at),
            reverse=True,
        )[: self.max_records]
        self._records = {r.signal_id: r for r in ordered}

    def evaluate_with_candles(
        self,
        symbol: str,
        candles_m1: List[Candle],
        assumed_round_trip_fee_pct: float = 0.02,
        as_of: Optional[datetime] = None,
        exchange: Optional[str] = None,
    ) -> List[SniperTrackedOutcome]:
        """Conservatively resolve PENDING records for `symbol` using real subsequent M1 bars.

        Rules (Zero-Optimism Bias):
        - Entry must be touched inside its TTL, separately from the holding deadline.
        - On the same candle, Hard SL is ALWAYS checked BEFORE TP1/TP2.
        - Once TP1 hits, tp1_close_pct is locked and the remainder's SL moves to entry_mid.
        - If neither SL nor TP2 hits before time_exit_minutes, closes at candle close (TIME_EXIT).
        """
        if not candles_m1:
            return []

        norm_sym = symbol.upper().strip()
        sorted_bars = closed_candles(candles_m1, "1m", as_of)
        if not sorted_bars:
            return []
        earliest_ts = _ensure_utc(sorted_bars[0].timestamp)
        latest_ts = _ensure_utc(sorted_bars[-1].timestamp)
        newly_resolved: List[SniperTrackedOutcome] = []

        for rec in list(self._records.values()):
            if rec.status != "PENDING" or rec.symbol.upper().strip() != norm_sym:
                continue
            if exchange and rec.exchange and exchange != rec.exchange:
                continue

            created = _ensure_utc(rec.created_at)
            deadline = created + timedelta(minutes=max(3, rec.time_exit_minutes))
            entry_deadline = created + timedelta(seconds=rec.ttl_seconds)
            sl_dist = abs(rec.entry_mid - rec.stop_loss)
            if sl_dist <= 1e-12:
                continue

            # Coverage guard: NEVER grade an old signal using a recent slice that starts AFTER its entry window!
            # Without the first eligible minute we cannot know whether entry/SL
            # already happened. Leave pending for historical reconciliation.
            first_entry_bar = created.replace(second=0, microsecond=0)
            if first_entry_bar < created:
                first_entry_bar += timedelta(minutes=1)
            legacy_grading = rec.strategy_version == "legacy"
            coverage_allowance = timedelta(minutes=1) if legacy_grading else timedelta(0)
            if earliest_ts > first_entry_bar + coverage_allowance:
                continue

            fee_r = (rec.cost_bps / 10000 if rec.cost_bps is not None else assumed_round_trip_fee_pct / 100) * rec.entry_mid / sl_dist
            is_long = rec.side == "LONG"
            tp1_w = max(0.30, min(1.0, float(getattr(rec, "tp1_close_pct", 70) or 70) / 100.0))
            tp2_w = 1.0 - tp1_w

            future_bars = [b for b in sorted_bars if _ensure_utc(b.timestamp) >= created]
            if not future_bars:
                continue

            filled = False
            tp1_hit = False
            resolved_status: Optional[str] = None
            realized_r: Optional[float] = None
            resolved_ts: Optional[datetime] = None
            previous_bar_ts: Optional[datetime] = None
            coverage_gap = False

            for bar in future_bars:
                b_ts = _ensure_utc(bar.timestamp)
                if not legacy_grading and (
                    (previous_bar_ts is None and b_ts != first_entry_bar)
                    or (previous_bar_ts is not None and b_ts - previous_bar_ts != timedelta(minutes=1))
                ):
                    coverage_gap = True
                    break
                previous_bar_ts = b_ts
                bar_end = b_ts + timedelta(minutes=1)
                if b_ts >= deadline:
                    break
                b_low = float(bar.low)
                b_high = float(bar.high)
                b_close = float(bar.close)

                # A straddling TTL candle can prove a fill only at its open.
                # Its full high/low may have happened after expiry.
                if not filled:
                    if b_ts >= entry_deadline:
                        resolved_status = "UNFILLED"
                        realized_r = 0.0
                        resolved_ts = entry_deadline
                        break
                    touches_entry = b_low <= rec.entry_mid <= b_high
                    known_in_time = bar_end <= entry_deadline or abs(float(bar.open) - rec.entry_mid) <= 1e-12
                    if touches_entry and known_in_time:
                        filled = True
                        # The favorable extreme may precede the fill. Only the close is certain.
                        if rec.tp1_close_pct == 100 and abs(float(bar.open) - rec.entry_mid) > 1e-12:
                            if is_long:
                                b_high = max(rec.entry_mid, b_close)
                            else:
                                b_low = min(rec.entry_mid, b_close)
                    elif bar_end >= entry_deadline:
                        resolved_status = "UNFILLED"
                        realized_r = 0.0
                        resolved_ts = entry_deadline
                        break
                    else:
                        continue

                # Once filled, evaluate conservative SL-before-TP
                if is_long:
                    active_sl = rec.entry_mid if tp1_hit else rec.stop_loss
                    if b_low <= active_sl:
                        if tp1_hit:
                            tp1_r = abs(rec.tp1 - rec.entry_mid) / sl_dist
                            resolved_status = "HIT_TP1"
                            realized_r = round(tp1_w * tp1_r - fee_r, 3)
                        else:
                            resolved_status = "HIT_SL"
                            realized_r = round(-1.0 - fee_r, 3)
                        resolved_ts = b_ts
                        break
                    if not tp1_hit and b_high >= rec.tp1:
                        tp1_hit = True
                        if tp1_w == 1.0:
                            resolved_status = "HIT_TP1"
                            realized_r = round(abs(rec.tp1 - rec.entry_mid) / sl_dist - fee_r, 3)
                            resolved_ts = b_ts + timedelta(minutes=1)
                            break
                    if b_high >= rec.tp2:
                        tp1_r = abs(rec.tp1 - rec.entry_mid) / sl_dist
                        tp2_r = abs(rec.tp2 - rec.entry_mid) / sl_dist
                        resolved_status = "HIT_TP2"
                        realized_r = round(tp1_w * tp1_r + tp2_w * tp2_r - fee_r, 3)
                        resolved_ts = b_ts
                        break
                else:
                    active_sl = rec.entry_mid if tp1_hit else rec.stop_loss
                    if b_high >= active_sl:
                        if tp1_hit:
                            tp1_r = abs(rec.entry_mid - rec.tp1) / sl_dist
                            resolved_status = "HIT_TP1"
                            realized_r = round(tp1_w * tp1_r - fee_r, 3)
                        else:
                            resolved_status = "HIT_SL"
                            realized_r = round(-1.0 - fee_r, 3)
                        resolved_ts = b_ts
                        break
                    if not tp1_hit and b_low <= rec.tp1:
                        tp1_hit = True
                        if tp1_w == 1.0:
                            resolved_status = "HIT_TP1"
                            realized_r = round(abs(rec.tp1 - rec.entry_mid) / sl_dist - fee_r, 3)
                            resolved_ts = b_ts + timedelta(minutes=1)
                            break
                    if b_low <= rec.tp2:
                        tp1_r = abs(rec.entry_mid - rec.tp1) / sl_dist
                        tp2_r = abs(rec.entry_mid - rec.tp2) / sl_dist
                        resolved_status = "HIT_TP2"
                        realized_r = round(tp1_w * tp1_r + tp2_w * tp2_r - fee_r, 3)
                        resolved_ts = b_ts
                        break

                if bar_end >= deadline:
                    if tp1_hit:
                        tp1_r = abs(rec.tp1 - rec.entry_mid) / sl_dist
                        rem_r = ((b_close - rec.entry_mid) if is_long else (rec.entry_mid - b_close)) / sl_dist
                        resolved_status = "HIT_TP1"
                        realized_r = round(tp1_w * tp1_r + tp2_w * rem_r - fee_r, 3)
                    else:
                        raw_r = ((b_close - rec.entry_mid) if is_long else (rec.entry_mid - b_close)) / sl_dist
                        resolved_status = "TIME_EXIT"
                        realized_r = round(raw_r - fee_r, 3)
                    resolved_ts = bar_end
                    break

            if resolved_status is None and not coverage_gap and latest_ts + timedelta(minutes=1) >= entry_deadline and not filled:
                resolved_status = "UNFILLED"
                realized_r = 0.0
                resolved_ts = entry_deadline

            if resolved_status is not None:
                updated = rec.model_copy(
                    update={
                        "status": resolved_status,
                        "realized_r": realized_r,
                        "resolved_at": resolved_ts,
                    }
                )
                self._records[rec.signal_id] = updated
                newly_resolved.append(updated)

        return newly_resolved

    def _evaluated_for_setup(self, setup_name: str, strategy_version: Optional[str] = None) -> List[SniperTrackedOutcome]:
        rows = [
            r
            for r in self._records.values()
            if r.setup_name == setup_name
            and (strategy_version is None or r.strategy_version == strategy_version)
            and str(r.grade or "").upper() != "REJECTED"
            and r.status in ("HIT_TP2", "HIT_TP1", "HIT_SL", "TIME_EXIT")
        ]
        rows.sort(key=lambda r: _ensure_utc(r.created_at), reverse=True)
        return rows[: self.rolling_window_per_setup]

    @staticmethod
    def _decisive_win_rate(rows: List[SniperTrackedOutcome]) -> Tuple[int, int, int, float]:
        wins = sum(1 for r in rows if classify_outcome_result(r.status, r.realized_r) == "WIN")
        losses = sum(1 for r in rows if classify_outcome_result(r.status, r.realized_r) == "LOSS")
        breakevens = len(rows) - wins - losses
        decisive = wins + losses
        wr = (wins / decisive) * 100.0 if decisive > 0 else 0.0
        return wins, losses, breakevens, wr

    def is_setup_healthy(self, setup_name: str, strategy_version: Optional[str] = None) -> Tuple[bool, str]:
        """Return (healthy, Vietnamese explanation) for autonomous self-suspension."""
        rows = self._evaluated_for_setup(setup_name, strategy_version)
        if strategy_version == SNIPER_STRATEGY_VERSION:
            cutoff = datetime.now(timezone.utc) - timedelta(hours=24)
            rows = [r for r in rows if _ensure_utc(r.resolved_at or r.created_at) >= cutoff]
        n = len(rows)
        if n < self.min_samples_for_suspension:
            return True, f"Đang học thực chiến ({n}/{self.min_samples_for_suspension} mẫu)"

        wins, losses, _, win_rate = self._decisive_win_rate(rows)
        avg_r = sum(r.realized_r or 0.0 for r in rows) / n

        if (wins + losses) > 0 and (win_rate < self.min_win_rate_pct or avg_r < self.min_expectancy_r):
            return (
                False,
                f"Tự khóa setup '{setup_name}': WinRate {win_rate:.1f}% (<{self.min_win_rate_pct:.0f}%) "
                f"hoặc kỳ vọng {avg_r:+.2f}R (<+{self.min_expectancy_r:.2f}R) trên {n} kèo gần nhất",
            )
        return True, f"Khỏe mạnh: WinRate {win_rate:.1f}% · Kỳ vọng {avg_r:+.2f}R ({n} kèo)"

    def get_setup_score_bonus(self, setup_name: str, strategy_version: Optional[str] = None) -> Tuple[float, str]:
        """V4.0 Self-Evolution: award +8pt HOT SETUP bonus when empirical performance excels (>=10 trades, >=65% WR, >=+0.35R)."""
        rows = self._evaluated_for_setup(setup_name, strategy_version)
        n = len(rows)
        if n < max(10, self.min_samples_for_suspension):
            return 0.0, ""
        wins, losses, _, wr = self._decisive_win_rate(rows)
        if (wins + losses) < 6:
            return 0.0, ""
        avg_r = sum(r.realized_r or 0.0 for r in rows) / n
        if wr >= 65.0 and avg_r >= 0.35:
            return 8.0, f"👑 HOT SETUP (+8đ): WinRate thật {wr:.1f}% · Kỳ vọng {avg_r:+.2f}R ({n} kèo)"
        if wr >= 60.0 and avg_r >= 0.20:
            return 4.0, f"⭐ Bài đánh đang vào form (+4đ): WinRate {wr:.1f}% ({n} kèo)"
        return 0.0, ""

    def get_scorecard(self) -> SniperScorecard:
        all_recs = [r for r in self._records.values() if str(r.grade or "").upper() != "REJECTED"]
        pending = sum(1 for r in all_recs if r.status == "PENDING")
        evaluated = [r for r in all_recs if r.status in ("HIT_TP2", "HIT_TP1", "HIT_SL", "TIME_EXIT")]

        _, _, _, overall_wr = self._decisive_win_rate(evaluated)
        overall_avg_r = (
            sum(r.realized_r or 0.0 for r in evaluated) / len(evaluated)
            if evaluated
            else 0.0
        )
        a_plus_eval = [r for r in evaluated if r.grade in ("S", "A+")]
        _, _, _, a_plus_wr = self._decisive_win_rate(a_plus_eval)

        setup_names = sorted({r.setup_name for r in all_recs})
        by_setup: Dict[str, SniperSetupStats] = {}
        suspended: List[str] = []

        for sname in setup_names:
            rows = self._evaluated_for_setup(sname)
            n = len(rows)
            wins, losses, _, wr = self._decisive_win_rate(rows)
            tp1_hits = sum(1 for r in rows if r.status in ("HIT_TP1", "HIT_TP2"))
            tp2_hits = sum(1 for r in rows if r.status == "HIT_TP2")
            avg_r = sum(r.realized_r or 0.0 for r in rows) / n if n else 0.0
            healthy, reason = self.is_setup_healthy(sname)
            bonus, _ = self.get_setup_score_bonus(sname)
            if not healthy:
                suspended.append(sname)
            by_setup[sname] = SniperSetupStats(
                setup_name=sname,
                evaluated_count=n,
                wins=wins,
                losses=losses,
                tp1_hits=tp1_hits,
                tp2_hits=tp2_hits,
                win_rate_pct=round(wr, 2),
                avg_r=round(avg_r, 3),
                healthy=healthy,
                hot_setup=bool(bonus >= 8.0),
                health_reason=reason,
            )

        return SniperScorecard(
            total_tracked=len(all_recs),
            pending_count=pending,
            evaluated_count=len(evaluated),
            overall_win_rate_pct=round(overall_wr, 2),
            a_plus_win_rate_pct=round(a_plus_wr, 2),
            overall_avg_r=round(overall_avg_r, 3),
            suspended_setups=suspended,
            by_setup=by_setup,
        )

    def clear(self) -> int:
        """Clear all in-memory tracked outcomes (used when user explicitly resets the Win-Rate report)."""
        removed = len(self._records)
        self._records.clear()
        return removed

    def to_dict(self) -> Dict[str, Any]:
        return {
            "min_samples_for_suspension": self.min_samples_for_suspension,
            "min_win_rate_pct": self.min_win_rate_pct,
            "min_expectancy_r": self.min_expectancy_r,
            "records": [r.model_dump(mode="json") for r in self._records.values()],
        }

    @classmethod
    def from_dict(cls, payload: Dict[str, Any]) -> "SniperHitRateTracker":
        tracker = cls(
            min_samples_for_suspension=int(payload.get("min_samples_for_suspension", 8)),
            min_win_rate_pct=float(payload.get("min_win_rate_pct", 52.0)),
            min_expectancy_r=float(payload.get("min_expectancy_r", 0.05)),
        )
        for item in payload.get("records") or []:
            try:
                rec = SniperTrackedOutcome.model_validate(item)
                tracker._records[rec.signal_id] = rec
            except Exception:
                continue
        return tracker
