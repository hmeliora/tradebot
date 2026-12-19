"""ADWIN (Adaptive Windowing) Concept Drift Circuit Breaker (Pure Python/NumPy, Hoeffding bound).

V3.3 Đợt 2B (#019):
- Monitors streaming prediction errors or trade utilities using statistically bounded sub-window splits.
- Only triggers controlled retrain signals once total window reaches min_total_samples (default 100,
  min_subwindow=30) to prevent noisy false positives on small crypto trade counts.
Python 3.9+ compatible.
"""

from __future__ import annotations

import json
import math
from typing import Dict, List, Optional

from pydantic import BaseModel


class ADWINStatus(BaseModel):
    """Read-only diagnostic status of an ADWIN drift detector."""

    window_size: int = 0
    mean: float = 0.0
    drift_count: int = 0
    last_drift_delta: float = 0.0
    retrain_recommended: bool = False


class ADWINDetector:
    """Adaptive Windowing concept drift detector using the Hoeffding / Bernstein cut bound."""

    def __init__(
        self,
        delta: float = 0.002,
        min_total_samples: int = 100,
        min_subwindow: int = 30,
        max_window: int = 400,
        step: int = 5,
    ) -> None:
        self._delta = max(1e-6, min(0.2, delta))
        self._min_total = max(20, min_total_samples)
        self._min_sub = max(10, min_subwindow)
        self._max_window = max(self._min_total, max_window)
        self._step = max(1, step)

        self._window: List[float] = []
        self._drift_count: int = 0
        self._last_drift_delta: float = 0.0
        self._retrain_recommended: bool = False

    @property
    def window_size(self) -> int:
        return len(self._window)

    @property
    def mean(self) -> float:
        if not self._window:
            return 0.0
        return sum(self._window) / float(len(self._window))

    @property
    def drift_count(self) -> int:
        return self._drift_count

    @property
    def retrain_recommended(self) -> bool:
        return self._retrain_recommended

    def acknowledge_retrain(self) -> None:
        """Clear pending retrain flag after controlled Champion-vs-Challenger retrain finishes."""
        self._retrain_recommended = False

    def update(self, value: float) -> bool:
        """Push one bounded observation (e.g. Brier error in [0,1] or scaled utility).

        Returns True iff a statistically significant distribution cut was detected.
        """
        v = float(value)
        if not math.isfinite(v):
            return False

        self._window.append(v)
        if len(self._window) > self._max_window:
            del self._window[: len(self._window) - self._max_window]

        n = len(self._window)
        if n < self._min_total or n < (2 * self._min_sub):
            return False

        # Prefix sums for O(n / step) exact sub-window mean and variance evaluation
        prefix_sum = [0.0] * (n + 1)
        prefix_sq = [0.0] * (n + 1)
        for i, x in enumerate(self._window):
            prefix_sum[i + 1] = prefix_sum[i] + x
            prefix_sq[i + 1] = prefix_sq[i] + (x * x)

        total_mean = prefix_sum[n] / float(n)
        total_var = max(1e-6, (prefix_sq[n] / float(n)) - (total_mean * total_mean))
        val_range = max(1e-6, max(self._window) - min(self._window))
        delta_prime = self._delta / math.log(max(2.0, float(n)))

        best_cut_idx: Optional[int] = None
        best_excess = 0.0

        for cut in range(self._min_sub, n - self._min_sub + 1, self._step):
            n0 = float(cut)
            n1 = float(n - cut)
            m0 = prefix_sum[cut] / n0
            m1 = (prefix_sum[n] - prefix_sum[cut]) / n1
            diff = abs(m0 - m1)

            m_harm = 1.0 / ((1.0 / n0) + (1.0 / n1))
            log_term = math.log(4.0 / max(1e-12, delta_prime))
            # Bernstein-Hoeffding adaptive threshold
            eps_cut = math.sqrt((2.0 / m_harm) * total_var * log_term) + (2.0 / (3.0 * m_harm)) * val_range * log_term
            if diff >= eps_cut and (diff - eps_cut) > best_excess:
                best_excess = diff - eps_cut
                best_cut_idx = cut

        if best_cut_idx is not None:
            # Drop stale left sub-window to adapt immediately to the new regime
            m_old = prefix_sum[best_cut_idx] / float(best_cut_idx)
            m_new = (prefix_sum[n] - prefix_sum[best_cut_idx]) / float(n - best_cut_idx)
            self._window = self._window[best_cut_idx:]
            self._drift_count += 1
            self._last_drift_delta = round(m_new - m_old, 5)
            self._retrain_recommended = True
            return True

        return False

    def status(self) -> ADWINStatus:
        return ADWINStatus(
            window_size=len(self._window),
            mean=round(self.mean, 5),
            drift_count=self._drift_count,
            last_drift_delta=self._last_drift_delta,
            retrain_recommended=self._retrain_recommended,
        )

    def to_json(self) -> str:
        payload: Dict[str, object] = {
            "delta": self._delta,
            "min_total_samples": self._min_total,
            "min_subwindow": self._min_sub,
            "max_window": self._max_window,
            "step": self._step,
            "window": self._window,
            "drift_count": self._drift_count,
            "last_drift_delta": self._last_drift_delta,
            "retrain_recommended": self._retrain_recommended,
        }
        return json.dumps(payload)

    @classmethod
    def from_json(cls, raw: str) -> "ADWINDetector":
        d = json.loads(raw)
        inst = cls(
            delta=float(d.get("delta", 0.002)),
            min_total_samples=int(d.get("min_total_samples", 100)),
            min_subwindow=int(d.get("min_subwindow", 30)),
            max_window=int(d.get("max_window", 400)),
            step=int(d.get("step", 5)),
        )
        inst._window = [float(x) for x in (d.get("window") or [])]
        inst._drift_count = int(d.get("drift_count", 0))
        inst._last_drift_delta = float(d.get("last_drift_delta", 0.0))
        inst._retrain_recommended = bool(d.get("retrain_recommended", False))
        return inst
