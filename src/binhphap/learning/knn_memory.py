"""Episodic k-NN Failure Recall for SKEPTIC (V3.3 — Pure NumPy, Robust Euclidean, Time-Decayed).

V3.3 (#010/#014) invariants:
- Uses ONLY 6-7 core normalized features per strategy family (excludes day_of_week noise).
- Robust standardization via median / IQR prevents large-scale features from dominating.
- Exponential time-decay avoids stale regime PTSD.
- Requires N_pool >= min_pool_size (default 40) before triggering.
- STRICTLY soft-only: may ONLY emit CAUTION / reduce size to 0.50x, NEVER Hard Veto!
"""

from __future__ import annotations

import math
from datetime import datetime, timezone
from typing import Dict, List, Optional, Tuple

import numpy as np
from pydantic import BaseModel

from binhphap.core.enums import StrategyKind
from binhphap.learning.features import is_arbitrage_strategy
from binhphap.learning.models import TradeTelemetryRecord

ARB_CORE_FEATURES: Tuple[str, ...] = (
    "net_apr_pct",
    "spread_pct",
    "payback_cycles",
    "stability_score",
    "obi",
    "funding_spike_zscore",
    "btc_15m_zscore",
)

DIR_CORE_FEATURES: Tuple[str, ...] = (
    "adx",
    "atr_pct",
    "rr_ratio",
    "confidence_score",
    "fee_to_edge_ratio",
    "btc_15m_zscore",
    "alt_relative_strength_vs_btc",
)


class KNNRecallResult(BaseModel):
    """Output of Episodic k-NN Failure Recall (soft size cap only, never Hard Veto)."""

    triggered: bool = False
    action: str = "PASS"  # 'PASS' | 'CAUTION_REDUCE'
    size_multiplier: float = 1.0  # strictly in [0.50, 1.0]
    pool_size: int = 0
    matched_neighbors: int = 0
    neighbor_mean_utility: Optional[float] = None
    avg_distance: Optional[float] = None
    reason: str = "k-NN cold-start or no similar failure cluster"


class EpisodicKNNMemory:
    """Fast (<2ms) pure-NumPy episodic failure recall indexed by strategy_kind."""

    def __init__(
        self,
        min_pool_size: int = 40,
        k_neighbors: int = 5,
        min_matched_neighbors: int = 4,
        max_distance_radius: float = 2.6,
        failure_utility_threshold: float = -0.60,
        half_life_days: float = 21.0,
        reduce_multiplier: float = 0.50,
        max_history_per_strategy: int = 500,
    ) -> None:
        self._min_pool_size = max(5, min_pool_size)
        self._k = max(3, k_neighbors)
        self._min_matched = max(2, min(k_neighbors, min_matched_neighbors))
        self._max_radius = max(0.5, max_distance_radius)
        self._failure_threshold = failure_utility_threshold
        self._half_life_days = max(1.0, half_life_days)
        self._reduce_mult = max(0.50, min(1.0, reduce_multiplier))
        self._max_history = max(50, max_history_per_strategy)

        # Stored tuples per strategy_kind: (feature_dict, utility, closed_at_utc, sample_weight)
        self._memory: Dict[StrategyKind, List[Tuple[Dict[str, Optional[float]], float, datetime, float]]] = {}

    def add_record(self, record: TradeTelemetryRecord) -> bool:
        """Append a closed live/paper telemetry record into episodic memory."""
        if record.status != "closed" or record.utility_score is None:
            return False
        if record.source.lower() not in ("live", "paper"):
            return False

        ts = record.closed_at or record.opened_at
        if ts.tzinfo is None:
            ts = ts.replace(tzinfo=timezone.utc)
        w = (1.0 if record.source.lower() == "live" else 0.7) / float(max(1, record.concurrent_same_side_count))
        bucket = self._memory.setdefault(record.strategy_kind, [])
        bucket.append((dict(record.features), float(record.utility_score), ts, w))
        if len(bucket) > self._max_history:
            del bucket[: len(bucket) - self._max_history]
        return True

    def pool_size(self, strategy_kind: StrategyKind) -> int:
        return len(self._memory.get(strategy_kind, []))

    def query(
        self,
        strategy_kind: StrategyKind,
        features: Dict[str, Optional[float]],
        now: Optional[datetime] = None,
    ) -> KNNRecallResult:
        """Query top-K robust-standardized neighbors and emit soft 0.50x caution on failure clusters."""
        bucket = self._memory.get(strategy_kind, [])
        pool_n = len(bucket)
        if pool_n < self._min_pool_size:
            return KNNRecallResult(
                triggered=False,
                action="PASS",
                size_multiplier=1.0,
                pool_size=pool_n,
                reason=f"k-NN warming up ({pool_n}/{self._min_pool_size} closed trades)",
            )

        keys = ARB_CORE_FEATURES if is_arbitrage_strategy(strategy_kind) else DIR_CORE_FEATURES
        # Only use dimensions present in the current query
        active_keys = [k for k in keys if features.get(k) is not None]
        if len(active_keys) < 3:
            return KNNRecallResult(
                triggered=False,
                action="PASS",
                size_multiplier=1.0,
                pool_size=pool_n,
                reason="Insufficient active core features for k-NN recall",
            )

        ref_now = now or datetime.now(timezone.utc)
        if ref_now.tzinfo is None:
            ref_now = ref_now.replace(tzinfo=timezone.utc)

        mat = np.full((pool_n, len(active_keys)), np.nan, dtype=np.float64)
        utils = np.zeros(pool_n, dtype=np.float64)
        weights = np.zeros(pool_n, dtype=np.float64)

        decay_lambda = math.log(2.0) / self._half_life_days
        for idx, (f_dict, util, ts, base_w) in enumerate(bucket):
            for j, k in enumerate(active_keys):
                val = f_dict.get(k)
                if val is not None:
                    mat[idx, j] = float(val)
            utils[idx] = util
            age_days = max(0.0, (ref_now - ts).total_seconds() / 86400.0)
            weights[idx] = base_w * math.exp(-decay_lambda * age_days)

        # Robust standardization (median / IQR) per dimension (all-NaN safe -> zero RuntimeWarning)
        n_dims = len(active_keys)
        medians = np.zeros(n_dims, dtype=np.float64)
        scales = np.ones(n_dims, dtype=np.float64)
        for j in range(n_dims):
            col = mat[:, j]
            finite = col[np.isfinite(col)]
            if len(finite) == 0:
                medians[j] = float(features[active_keys[j]])
                scales[j] = 1.0
            else:
                medians[j] = float(np.median(finite))
                q75_j = float(np.percentile(finite, 75))
                q25_j = float(np.percentile(finite, 25))
                std_j = float(np.std(finite))
                scales[j] = max(q75_j - q25_j, std_j * 0.5, 0.1)

        # Impute missing historical coordinates to median -> standardized 0
        nan_mask = np.isnan(mat)
        if np.any(nan_mask):
            mat = np.where(nan_mask, np.broadcast_to(medians, mat.shape), mat)

        mat_norm = (mat - medians) / scales
        q_vec = np.asarray([float(features[k]) for k in active_keys], dtype=np.float64)
        q_norm = (q_vec - medians) / scales

        dists = np.linalg.norm(mat_norm - q_norm, axis=1)
        order = np.argsort(dists)[: self._k]
        within = [int(i) for i in order if float(dists[i]) <= self._max_radius]

        if not within:
            return KNNRecallResult(
                triggered=False,
                action="PASS",
                size_multiplier=1.0,
                pool_size=pool_n,
                matched_neighbors=0,
                reason="No historical contexts inside k-NN radius",
            )

        w_sel = weights[within]
        u_sel = utils[within]
        d_sel = dists[within]
        w_sum = float(np.sum(w_sel))
        mean_util = float(np.sum(w_sel * u_sel) / w_sum) if w_sum > 1e-9 else float(np.mean(u_sel))
        avg_dist = float(np.mean(d_sel))

        if len(within) >= self._min_matched and mean_util <= self._failure_threshold:
            return KNNRecallResult(
                triggered=True,
                action="CAUTION_REDUCE",
                size_multiplier=self._reduce_mult,
                pool_size=pool_n,
                matched_neighbors=len(within),
                neighbor_mean_utility=round(mean_util, 4),
                avg_distance=round(avg_dist, 4),
                reason=(
                    f"SKEPTIC k-NN recall: {len(within)} similar past setups had "
                    f"mean utility {mean_util:+.2f} (dist={avg_dist:.2f}) -> soft {self._reduce_mult:.2f}x"
                ),
            )

        return KNNRecallResult(
            triggered=False,
            action="PASS",
            size_multiplier=1.0,
            pool_size=pool_n,
            matched_neighbors=len(within),
            neighbor_mean_utility=round(mean_util, 4),
            avg_distance=round(avg_dist, 4),
            reason=f"k-NN clear ({len(within)} neighbors, mean util {mean_util:+.2f})",
        )
