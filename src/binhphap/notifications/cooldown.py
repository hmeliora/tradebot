"""Alert cooldown guard preventing duplicate Telegram notification spam and hourly FOMO floods."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Dict, List, Optional


class AlertCooldownGuard:
    """In-memory key-based + optional global hourly rate limiter."""

    def __init__(
        self,
        default_cooldown_seconds: int = 1800,
        max_per_hour: Optional[int] = None,
    ) -> None:
        self._default_cooldown = max(1, default_cooldown_seconds)
        self._max_per_hour = max_per_hour if (max_per_hour is None or max_per_hour >= 1) else 1
        self._last_sent: Dict[str, datetime] = {}
        self._sent_timestamps: List[datetime] = []

    def _prune_hour(self, ref_now: datetime) -> None:
        cutoff = ref_now - timedelta(hours=1)
        self._sent_timestamps = [ts for ts in self._sent_timestamps if ts > cutoff]

    def sent_last_hour(self, now: Optional[datetime] = None) -> int:
        ref_now = now or datetime.now(timezone.utc)
        self._prune_hour(ref_now)
        return len(self._sent_timestamps)

    def should_send(
        self,
        key: str,
        cooldown_seconds: Optional[int] = None,
        now: Optional[datetime] = None,
    ) -> bool:
        ref_now = now or datetime.now(timezone.utc)
        if self._max_per_hour is not None:
            self._prune_hour(ref_now)
            if len(self._sent_timestamps) >= self._max_per_hour:
                return False

        window = timedelta(seconds=cooldown_seconds if cooldown_seconds is not None else self._default_cooldown)
        prev = self._last_sent.get(key)
        if prev is not None and (ref_now - prev) < window:
            return False

        self._last_sent[key] = ref_now
        self._sent_timestamps.append(ref_now)
        return True

    def record_sent(self, key: str, now: Optional[datetime] = None) -> None:
        """Record a confirmed outbound alert for hourly telemetry without rejecting."""
        ref_now = now or datetime.now(timezone.utc)
        self._prune_hour(ref_now)
        self._last_sent[key] = ref_now
        self._sent_timestamps.append(ref_now)

    def clear(self) -> None:
        self._last_sent.clear()
        self._sent_timestamps.clear()
