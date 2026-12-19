"""Component-Level Brier Score Calibration for the 6-Agent Council.

V3.1 (#006/#007) invariants:
- BOOK: ONLY calibrated on live trades or latency-verified fills (expected != actual price).
  Locked strictly at 1.0 on zero-latency Paper fills to avoid fake 100% slippage scores.
- FUND: ONLY calibrated on Arbitrage trades held >= 1 funding cycle (or >= 60 min)
  with duration-normalized funding_expected_usd > 0.
- SCAN / SKEPTIC / SIZER / EXECUTOR: calibrated against realized trade outcome.
- Weights strictly clamped to [0.5, 1.8] and ONLY scale soft confidence (NEVER weaken Hard Veto).
"""

from __future__ import annotations

import json
from typing import Dict, Optional

from binhphap.learning.bandit import SOURCE_WEIGHTS
from binhphap.learning.features import is_arbitrage_strategy
from binhphap.learning.models import (
    AgentCalibrationMetric,
    CalibrationReport,
    TradeTelemetryRecord,
    utc_now,
)

COUNCIL_AGENTS = ("SCAN", "FUND", "MACRO", "BOOK", "SKEPTIC", "SIZER", "EXECUTOR")

_AGENT_DOMAIN: Dict[str, str] = {
    "BOOK": "slippage_accuracy",
    "FUND": "funding_persistence",
    "MACRO": "macro_regime_alignment",
    "SCAN": "trade_outcome",
    "SKEPTIC": "trade_outcome",
    "SIZER": "trade_outcome",
    "EXECUTOR": "trade_outcome",
}

_BOOK_LOCK_MSG = "Locked at 1.0 until live or latency-verified fill data arrives (prevents Paper 0-bps bias)"


class _AgentBrierAccumulator:
    def __init__(
        self,
        sample_count: int = 0,
        effective_n: float = 0.0,
        weighted_brier_sum: float = 0.0,
    ) -> None:
        self.sample_count = sample_count
        self.effective_n = effective_n
        self.weighted_brier_sum = weighted_brier_sum

    @property
    def brier_mean(self) -> Optional[float]:
        if self.effective_n <= 1e-9:
            return None
        return self.weighted_brier_sum / self.effective_n

    def to_dict(self) -> Dict[str, float]:
        return {
            "sample_count": float(self.sample_count),
            "effective_n": self.effective_n,
            "weighted_brier_sum": self.weighted_brier_sum,
        }


class CouncilCalibrator:
    """Online component-level Brier Score calibrator for the 6-Agent Council."""

    def __init__(
        self,
        decay: float = 0.97,
        min_effective_samples: float = 8.0,
        min_weight: float = 0.5,
        max_weight: float = 1.8,
    ) -> None:
        self._decay = max(0.70, min(0.999, decay))
        self._min_effective_samples = max(2.0, min_effective_samples)
        self._min_weight = min_weight
        self._max_weight = max_weight
        self._total_records = 0
        self._accum: Dict[str, _AgentBrierAccumulator] = {
            name: _AgentBrierAccumulator() for name in COUNCIL_AGENTS
        }

    def update(self, record: TradeTelemetryRecord) -> int:
        """Update eligible agent Brier scores from a closed telemetry record. Returns agents updated."""
        if record.status != "closed" or not record.council_votes:
            return 0

        src_w = SOURCE_WEIGHTS.get(record.source.lower(), 0.0)
        if src_w <= 0.0:
            return 0

        sample_w = src_w / float(max(1, record.concurrent_same_side_count))
        self._total_records += 1
        updated_count = 0

        for vote in record.council_votes:
            name = str(vote.get("agent_name", "")).upper().strip()
            if name not in self._accum:
                continue

            raw_score = vote.get("score")
            if raw_score is None:
                continue
            prob = max(0.0, min(1.0, float(raw_score)))

            target = self._resolve_component_target(name, record)
            if target is None:
                continue

            brier = (prob - target) ** 2
            acc = self._accum[name]
            acc.effective_n = (acc.effective_n * self._decay) + sample_w
            acc.weighted_brier_sum = (acc.weighted_brier_sum * self._decay) + (sample_w * brier)
            acc.sample_count += 1
            updated_count += 1

        return updated_count

    @staticmethod
    def _resolve_component_target(agent_name: str, record: TradeTelemetryRecord) -> Optional[float]:
        """Map each agent to its true domain outcome target (None = skip to avoid biased scoring)."""
        if agent_name == "BOOK":
            # Strictly require live fills OR latency-verified paper fills (expected != actual)
            has_latency_diff = (
                record.expected_entry_price is not None
                and record.actual_fill_price is not None
                and abs(record.actual_fill_price - record.expected_entry_price) > 1e-12
            )
            if record.source.lower() != "live" and not has_latency_diff:
                return None
            if record.implementation_shortfall_bps is None:
                return None
            exp_slip = record.expected_slippage_bps if record.expected_slippage_bps is not None else 5.0
            tolerance = max(exp_slip * 1.5, exp_slip + 3.0)
            return 1.0 if record.implementation_shortfall_bps <= tolerance else 0.0

        if agent_name == "FUND":
            if not is_arbitrage_strategy(record.strategy_kind):
                return None
            held_enough = (
                record.funding_cycles_held >= 1.0
                or (record.hold_minutes is not None and record.hold_minutes >= 60.0)
            )
            if not held_enough:
                return None
            if record.funding_expected_usd is None or record.funding_expected_usd <= 0.0:
                return None
            if record.funding_actual_usd is None:
                return None
            return 1.0 if record.funding_actual_usd >= 0.5 * record.funding_expected_usd else 0.0

        if agent_name == "MACRO":
            # MACRO exclusively grades Directional/Scalp/Mean-Reversion regime & BTC alignment
            if is_arbitrage_strategy(record.strategy_kind):
                return None
            if record.utility_score is not None:
                return 1.0 if record.utility_score > 0.0 else 0.0
            if record.label_win is not None:
                return 1.0 if record.label_win == 1 else 0.0
            if record.net_pnl_usd is not None:
                return 1.0 if record.net_pnl_usd > 0.0 else 0.0
            return None

        # SCAN, SKEPTIC, SIZER, EXECUTOR -> realized trade outcome
        if record.utility_score is not None:
            return 1.0 if record.utility_score > 0.0 else 0.0
        if record.label_win is not None:
            return 1.0 if record.label_win == 1 else 0.0
        if record.net_pnl_usd is not None:
            return 1.0 if record.net_pnl_usd > 0.0 else 0.0
        return None

    def get_weights(self) -> Dict[str, float]:
        return self.build_report().weights

    def build_report(self) -> CalibrationReport:
        weights: Dict[str, float] = {}
        metrics: Dict[str, AgentCalibrationMetric] = {}

        for name in COUNCIL_AGENTS:
            acc = self._accum[name]
            brier = acc.brier_mean
            locked_reason: Optional[str] = None

            if acc.effective_n < self._min_effective_samples or brier is None:
                w = 1.0
                if name == "BOOK" and acc.sample_count == 0:
                    locked_reason = _BOOK_LOCK_MSG
                else:
                    locked_reason = (
                        f"Warming up ({acc.effective_n:.1f}/{self._min_effective_samples:.1f} effective samples)"
                    )
            else:
                # Brier skill relative to random coin flip (0.25)
                skill = (0.25 - brier) / 0.25
                raw_w = 1.0 + 0.8 * skill
                w = max(self._min_weight, min(self._max_weight, raw_w))

            w_rounded = round(w, 4)
            weights[name] = w_rounded
            metrics[name] = AgentCalibrationMetric(
                agent_name=name,
                domain_metric=_AGENT_DOMAIN[name],
                sample_count=acc.sample_count,
                effective_n=round(acc.effective_n, 4),
                brier_score=round(brier, 5) if brier is not None else None,
                weight=w_rounded,
                locked_reason=locked_reason,
            )

        return CalibrationReport(
            weights=weights,
            metrics=metrics,
            total_evaluated_records=self._total_records,
            updated_at=utc_now(),
        )

    def to_json(self) -> str:
        payload = {
            "decay": self._decay,
            "min_effective_samples": self._min_effective_samples,
            "min_weight": self._min_weight,
            "max_weight": self._max_weight,
            "total_records": self._total_records,
            "accum": {k: v.to_dict() for k, v in self._accum.items()},
        }
        return json.dumps(payload)

    @classmethod
    def from_json(cls, raw: str) -> "CouncilCalibrator":
        data = json.loads(raw)
        inst = cls(
            decay=float(data.get("decay", 0.97)),
            min_effective_samples=float(data.get("min_effective_samples", 8.0)),
            min_weight=float(data.get("min_weight", 0.5)),
            max_weight=float(data.get("max_weight", 1.8)),
        )
        inst._total_records = int(data.get("total_records", 0))
        accum_data = data.get("accum") or {}
        for name in COUNCIL_AGENTS:
            item = accum_data.get(name)
            if isinstance(item, dict):
                inst._accum[name] = _AgentBrierAccumulator(
                    sample_count=int(item.get("sample_count", 0)),
                    effective_n=float(item.get("effective_n", 0.0)),
                    weighted_brier_sum=float(item.get("weighted_brier_sum", 0.0)),
                )
        return inst
