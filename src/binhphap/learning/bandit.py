"""2-Tier Hierarchical Empirical Bayes Bandit with Local Demote Override and Correlation Weighting.

V3.1 (#007/#008) invariants:
- Parent tier: (regime, strategy_kind) -> converges fast (~15-20 trades).
- Child tier: (strategy_kind, symbol) with shrinkage k_shrink=5.0 on decayed n_eff.
- Local Demote Override: toxic symbol with >=5 recent negative trades cannot hide behind parent.
- Correlation weighting: sample_weight = source_weight / max(1, concurrent_same_side_count).
- Iron Law #1: size_multiplier strictly clamped in [0.25, 1.0].
"""

from __future__ import annotations

import json
import math
from typing import Dict, Optional

from binhphap.core.enums import MarketRegime, StrategyKind
from binhphap.learning.models import (
    BanditArmState,
    BanditEvaluation,
    TradeTelemetryRecord,
    utc_now,
)

SOURCE_WEIGHTS: Dict[str, float] = {
    "live": 1.0,
    "paper": 0.7,
    "backtest": 0.25,
    "shadow": 0.0,
}


class HierarchicalBandit:
    """Discounted 2-tier contextual bandit for safe, non-overfitting strategy/symbol sizing."""

    def __init__(
        self,
        default_decay: float = 0.95,
        k_shrink: float = 5.0,
        min_effective_samples: float = 5.0,
        local_demote_min_trades: int = 5,
        local_demote_threshold: float = -0.25,
        min_multiplier: float = 0.25,
    ) -> None:
        self._default_decay = max(0.50, min(1.0, default_decay))
        self._k_shrink = max(1.0, k_shrink)
        self._min_effective_samples = max(1.0, min_effective_samples)
        self._local_demote_min_trades = max(3, local_demote_min_trades)
        self._local_demote_threshold = local_demote_threshold
        self._min_multiplier = max(0.25, min(1.0, min_multiplier))

        self._parent_arms: Dict[str, BanditArmState] = {}
        self._child_arms: Dict[str, BanditArmState] = {}
        self._strategy_decay: Dict[str, float] = {}

    @staticmethod
    def parent_key(regime: MarketRegime, strategy_kind: StrategyKind) -> str:
        return f"{regime.value}|{strategy_kind.value}"

    @staticmethod
    def child_key(strategy_kind: StrategyKind, symbol: str) -> str:
        return f"{strategy_kind.value}|{symbol.upper()}"

    def get_decay(self, strategy_kind: StrategyKind) -> float:
        return self._strategy_decay.get(strategy_kind.value, self._default_decay)

    def set_strategy_decay(self, strategy_kind: StrategyKind, decay: float) -> None:
        self._strategy_decay[strategy_kind.value] = max(0.50, min(1.0, decay))

    def soft_compress_strategy(self, strategy_kind: StrategyKind, factor: float = 0.5) -> None:
        """Compress historical effective weight on sudden concept drift without erasing structure."""
        clamped = max(0.2, min(1.0, factor))
        suffix = f"|{strategy_kind.value}"
        prefix = f"{strategy_kind.value}|"
        for key, arm in self._parent_arms.items():
            if key.endswith(suffix):
                arm.effective_n *= clamped
                arm.weighted_sum *= clamped
                arm.weighted_sq_sum *= clamped
        for key, arm in self._child_arms.items():
            if key.startswith(prefix):
                arm.effective_n *= clamped
                arm.weighted_sum *= clamped
                arm.weighted_sq_sum *= clamped

    def update(self, record: TradeTelemetryRecord) -> bool:
        """Update parent and child arms from a closed telemetry record. Returns True if applied."""
        if record.status != "closed" or record.utility_score is None:
            return False

        src_w = SOURCE_WEIGHTS.get(record.source.lower(), 0.0)
        if src_w <= 0.0:
            return False

        sample_w = src_w / float(max(1, record.concurrent_same_side_count))
        utility = float(record.utility_score)
        decay = self.get_decay(record.strategy_kind)

        p_key = self.parent_key(record.regime, record.strategy_kind)
        c_key = self.child_key(record.strategy_kind, record.symbol)

        self._update_arm(self._parent_arms, p_key, utility, sample_w, decay)
        self._update_arm(self._child_arms, c_key, utility, sample_w, decay)
        return True

    @staticmethod
    def _update_arm(
        store: Dict[str, BanditArmState],
        key: str,
        utility: float,
        sample_w: float,
        decay: float,
    ) -> None:
        arm = store.get(key)
        if arm is None:
            arm = BanditArmState(arm_key=key)
            store[key] = arm

        arm.effective_n = (arm.effective_n * decay) + sample_w
        arm.weighted_sum = (arm.weighted_sum * decay) + (sample_w * utility)
        arm.weighted_sq_sum = (arm.weighted_sq_sum * decay) + (sample_w * utility * utility)
        arm.raw_count += 1
        arm.recent_utilities = (arm.recent_utilities + [round(utility, 4)])[-20:]
        arm.last_updated_at = utc_now()

    def evaluate(
        self,
        regime: MarketRegime,
        strategy_kind: StrategyKind,
        symbol: str,
    ) -> BanditEvaluation:
        """Compute empirical-Bayes blended utility and strictly bounded size_multiplier in [0.25, 1.0]."""
        p_key = self.parent_key(regime, strategy_kind)
        c_key = self.child_key(strategy_kind, symbol)

        parent = self._parent_arms.get(p_key) or BanditArmState(arm_key=p_key)
        child = self._child_arms.get(c_key) or BanditArmState(arm_key=c_key)

        p_mean = parent.mean_utility
        c_mean = child.mean_utility

        # Empirical Bayes shrinkage on effective_n (k_shrink=5 fits decay=0.95 ceiling n_eff<=20)
        shrink_w = child.effective_n / (child.effective_n + self._k_shrink) if child.effective_n > 0.0 else 0.0
        blended = (shrink_w * c_mean) + ((1.0 - shrink_w) * p_mean)

        # Local Demote Override: toxic symbol cannot hide behind a healthy parent arm
        local_demote = False
        if child.raw_count >= self._local_demote_min_trades and len(child.recent_utilities) >= self._local_demote_min_trades:
            tail = child.recent_utilities[-self._local_demote_min_trades :]
            recent_mean = sum(tail) / float(len(tail))
            if recent_mean < self._local_demote_threshold:
                local_demote = True
                blended = min(blended, recent_mean)

        cold_start = (parent.effective_n < self._min_effective_samples) and (not local_demote)
        bandit_score = round(1.0 / (1.0 + math.exp(-1.2 * max(-5.0, min(5.0, blended)))), 4)

        if cold_start:
            size_mult = 1.0
            reason = (
                f"Bandit cold-start (parent n_eff={parent.effective_n:.1f} < "
                f"{self._min_effective_samples:.1f}); neutral 1.0x"
            )
        else:
            # Map blended utility [-1.0 .. +0.25] -> [min_multiplier .. 1.0], NEVER > 1.0
            if blended >= 0.25:
                size_mult = 1.0
            elif blended <= -1.0:
                size_mult = self._min_multiplier
            else:
                frac = (blended + 1.0) / 1.25
                size_mult = self._min_multiplier + (1.0 - self._min_multiplier) * frac

            if local_demote:
                size_mult = min(size_mult, 0.40)
                reason = (
                    f"Local Demote Override on {symbol} ({strategy_kind.value}): "
                    f"recent mean utility {blended:+.2f} -> cap {size_mult:.2f}x"
                )
            else:
                reason = (
                    f"Bandit blended utility {blended:+.2f} "
                    f"(parent={p_mean:+.2f}, child={c_mean:+.2f}, shrink={shrink_w:.2f}) -> {size_mult:.2f}x"
                )

        size_mult = round(max(self._min_multiplier, min(1.0, size_mult)), 4)

        return BanditEvaluation(
            parent_key=p_key,
            child_key=c_key,
            parent_mean=round(p_mean, 4),
            child_mean=round(c_mean, 4),
            blended_utility=round(blended, 4),
            bandit_score=bandit_score,
            size_multiplier=size_mult,
            parent_effective_n=round(parent.effective_n, 4),
            child_effective_n=round(child.effective_n, 4),
            shrinkage_weight=round(shrink_w, 4),
            local_demote_active=local_demote,
            cold_start=cold_start,
            reason=reason,
        )

    @property
    def active_arms_count(self) -> int:
        return len(self._parent_arms) + len(self._child_arms)

    def parent_scores_summary(self) -> Dict[str, float]:
        out: Dict[str, float] = {}
        for key, arm in self._parent_arms.items():
            score = 1.0 / (1.0 + math.exp(-1.2 * max(-5.0, min(5.0, arm.mean_utility))))
            out[key] = round(score, 4)
        return out

    def to_json(self) -> str:
        payload = {
            "default_decay": self._default_decay,
            "k_shrink": self._k_shrink,
            "min_effective_samples": self._min_effective_samples,
            "local_demote_min_trades": self._local_demote_min_trades,
            "local_demote_threshold": self._local_demote_threshold,
            "min_multiplier": self._min_multiplier,
            "strategy_decay": self._strategy_decay,
            "parent_arms": {k: v.model_dump(mode="json") for k, v in self._parent_arms.items()},
            "child_arms": {k: v.model_dump(mode="json") for k, v in self._child_arms.items()},
        }
        return json.dumps(payload)

    @classmethod
    def from_json(cls, raw: str) -> "HierarchicalBandit":
        data = json.loads(raw)
        inst = cls(
            default_decay=float(data.get("default_decay", 0.95)),
            k_shrink=float(data.get("k_shrink", 5.0)),
            min_effective_samples=float(data.get("min_effective_samples", 5.0)),
            local_demote_min_trades=int(data.get("local_demote_min_trades", 5)),
            local_demote_threshold=float(data.get("local_demote_threshold", -0.25)),
            min_multiplier=float(data.get("min_multiplier", 0.25)),
        )
        inst._strategy_decay = {str(k): float(v) for k, v in (data.get("strategy_decay") or {}).items()}
        for k, v in (data.get("parent_arms") or {}).items():
            inst._parent_arms[k] = BanditArmState.model_validate(v)
        for k, v in (data.get("child_arms") or {}).items():
            inst._child_arms[k] = BanditArmState.model_validate(v)
        return inst
