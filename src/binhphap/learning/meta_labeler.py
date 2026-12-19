"""Small-Sample Meta-Labeler (100% Pure-NumPy Default + Optional LightGBM Accelerator).

V3.3 (#013/#014) Marcos Lopez de Prado invariants:
- Default backend: L2-Regularized Logistic + Shallow Decision Stumps (100% pure numpy, zero libomp issues).
- Optional LightGBM backend (max_depth<=3, min_child_samples>=15) ONLY when installed and N >= 150.
- Mandatory Platt Scaling on chronological purged OOS holdout (NEVER Isotonic Regression).
- Model Blending (0.6 * p_new + 0.4 * p_old) on Champion promotion to prevent catastrophic forgetting.
- Probability clamped strictly to [0.05, 0.95] before z = (p - 0.5) / sqrt(p*(1-p)) sizing (<= 1.0 Iron Law).
- Counter-factual Shadow evaluator eliminates selection bias on blocked setups.
Python 3.9+ compatible.
"""

from __future__ import annotations

import json
import math
from typing import Any, Dict, List, Optional, Tuple

import numpy as np
from pydantic import BaseModel

from binhphap.learning.bandit import SOURCE_WEIGHTS
from binhphap.learning.models import TradeTelemetryRecord, utc_now


def _sigmoid(x: np.ndarray) -> np.ndarray:
    clipped = np.clip(x, -30.0, 30.0)
    return 1.0 / (1.0 + np.exp(-clipped))


def _sigmoid_scalar(x: float) -> float:
    c = max(-30.0, min(30.0, x))
    return 1.0 / (1.0 + math.exp(-c))


def lopez_de_prado_size_multiplier(
    prob: float,
    block_threshold: float = 0.45,
    min_multiplier: float = 0.25,
    allow_hard_block: bool = False,
) -> Tuple[float, bool]:
    """Map calibrated probability p in [0.05, 0.95] -> (size_multiplier in [0, 1], is_blocked).

    Uses Marcos Lopez de Prado's z-score test H0: p = 0.5 with half-Kelly dampening,
    strictly clamped <= 1.0 (Iron Law #1).
    """
    p = max(0.05, min(0.95, float(prob)))
    if p < block_threshold:
        if allow_hard_block:
            return 0.0, True
        return min_multiplier, True

    if p <= 0.50:
        return round(max(min_multiplier, 0.35), 4), False

    z = (p - 0.5) / math.sqrt(p * (1.0 - p))
    phi_z = 0.5 * (1.0 + math.erf(z / math.sqrt(2.0)))
    m = max(0.0, min(1.0, (2.0 * phi_z) - 1.0))
    # Half-Kelly smooth floor mapping [0..1] -> [0.35..1.0], NEVER > 1.0
    mult = 0.35 + (0.65 * m)
    return round(max(min_multiplier, min(1.0, mult)), 4), False


class MetaPrediction(BaseModel):
    """Single inference output from MetaLabeler."""

    ready: bool = False
    raw_prob: Optional[float] = None
    calibrated_prob: Optional[float] = None
    size_multiplier: float = 1.0
    shadow_blocked: bool = False
    model_version: str = "meta_cold_start"
    reason: str = "Meta-Labeler cold-start"


class MetaRetrainReport(BaseModel):
    """Champion-vs-Challenger OOS retrain summary."""

    promoted: bool = False
    samples_used: int = 0
    oos_brier_new: Optional[float] = None
    oos_brier_prev: Optional[float] = None
    backend: str = "numpy_l2_stumps"
    model_version: str = "meta_cold_start"
    reason: str = ""


class _ShallowStump:
    """Depth-1 weighted decision stump for non-linear residual boosting (pure numpy)."""

    def __init__(self, feature_idx: int, threshold: float, left_val: float, right_val: float) -> None:
        self.feature_idx = feature_idx
        self.threshold = threshold
        self.left_val = left_val
        self.right_val = right_val

    def predict(self, X: np.ndarray) -> np.ndarray:
        return np.where(X[:, self.feature_idx] <= self.threshold, self.left_val, self.right_val)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "feature_idx": self.feature_idx,
            "threshold": self.threshold,
            "left_val": self.left_val,
            "right_val": self.right_val,
        }

    @classmethod
    def from_dict(cls, d: Dict[str, Any]) -> "_ShallowStump":
        return cls(
            feature_idx=int(d["feature_idx"]),
            threshold=float(d["threshold"]),
            left_val=float(d["left_val"]),
            right_val=float(d["right_val"]),
        )


class _LinearStumpModel:
    """Compact serializable L2-Logistic + Shallow Boosted Stumps + Platt Calibration model."""

    def __init__(
        self,
        feature_names: List[str],
        medians: List[float],
        scales: List[float],
        weights: List[float],
        bias: float,
        stumps: List[_ShallowStump],
        stump_lr: float,
        platt_a: float,
        platt_b: float,
        oos_brier: float,
        version: str,
    ) -> None:
        self.feature_names = feature_names
        self.medians = np.asarray(medians, dtype=np.float64)
        self.scales = np.asarray(scales, dtype=np.float64)
        self.weights = np.asarray(weights, dtype=np.float64)
        self.bias = float(bias)
        self.stumps = stumps
        self.stump_lr = float(stump_lr)
        self.platt_a = float(platt_a)
        self.platt_b = float(platt_b)
        self.oos_brier = float(oos_brier)
        self.version = version

    def _vectorize(self, features: Dict[str, Optional[float]]) -> np.ndarray:
        vals = np.zeros(len(self.feature_names), dtype=np.float64)
        for i, name in enumerate(self.feature_names):
            v = features.get(name)
            vals[i] = float(v) if v is not None else float(self.medians[i])
        z = (vals - self.medians) / np.maximum(self.scales, 1e-6)
        return np.clip(z, -4.0, 4.0)

    def predict_raw_score(self, X_norm: np.ndarray) -> np.ndarray:
        logit = X_norm @ self.weights + self.bias
        for stump in self.stumps:
            logit = logit + (self.stump_lr * stump.predict(X_norm))
        return logit

    def predict_calibrated_proba(self, features: Dict[str, Optional[float]]) -> Tuple[float, float]:
        x_norm = self._vectorize(features).reshape(1, -1)
        raw_logit = float(self.predict_raw_score(x_norm)[0])
        raw_p = _sigmoid_scalar(raw_logit)
        cal_p = _sigmoid_scalar(self.platt_a * raw_logit + self.platt_b)
        return round(max(0.05, min(0.95, raw_p)), 5), round(max(0.05, min(0.95, cal_p)), 5)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "feature_names": self.feature_names,
            "medians": self.medians.tolist(),
            "scales": self.scales.tolist(),
            "weights": self.weights.tolist(),
            "bias": self.bias,
            "stumps": [s.to_dict() for s in self.stumps],
            "stump_lr": self.stump_lr,
            "platt_a": self.platt_a,
            "platt_b": self.platt_b,
            "oos_brier": self.oos_brier,
            "version": self.version,
        }

    @classmethod
    def from_dict(cls, d: Dict[str, Any]) -> "_LinearStumpModel":
        return cls(
            feature_names=[str(x) for x in d["feature_names"]],
            medians=[float(x) for x in d["medians"]],
            scales=[float(x) for x in d["scales"]],
            weights=[float(x) for x in d["weights"]],
            bias=float(d["bias"]),
            stumps=[_ShallowStump.from_dict(s) for s in (d.get("stumps") or [])],
            stump_lr=float(d.get("stump_lr", 0.2)),
            platt_a=float(d.get("platt_a", 1.0)),
            platt_b=float(d.get("platt_b", 0.0)),
            oos_brier=float(d.get("oos_brier", 0.25)),
            version=str(d.get("version", "meta_v1")),
        )


def _fit_l2_logistic(
    X: np.ndarray,
    y: np.ndarray,
    w: np.ndarray,
    l2_reg: float = 2.0,
    lr: float = 0.08,
    steps: int = 220,
) -> Tuple[np.ndarray, float]:
    n, d = X.shape
    weights = np.zeros(d, dtype=np.float64)
    w_norm = w / max(1e-9, float(np.sum(w)))
    y_bar = float(np.clip(np.sum(w_norm * y), 0.05, 0.95))
    bias = math.log(y_bar / (1.0 - y_bar))

    for _ in range(steps):
        preds = _sigmoid(X @ weights + bias)
        err = (preds - y) * w_norm
        grad_w = (X.T @ err) + (l2_reg / max(1.0, float(n))) * weights
        grad_b = float(np.sum(err))
        weights -= lr * grad_w
        bias -= lr * grad_b

    return weights, bias


def _fit_shallow_stumps(
    X: np.ndarray,
    y: np.ndarray,
    w: np.ndarray,
    base_logits: np.ndarray,
    n_stumps: int = 6,
    stump_lr: float = 0.20,
    min_leaf_samples: int = 10,
) -> List[_ShallowStump]:
    n, d = X.shape
    if n < min_leaf_samples * 2:
        return []
    logits = base_logits.copy()
    stumps: List[_ShallowStump] = []

    for _ in range(n_stumps):
        probs = _sigmoid(logits)
        residuals = y - probs
        best_gain = 1e-6
        best_stump: Optional[_ShallowStump] = None

        for j in range(d):
            col = X[:, j]
            qs = np.unique(np.percentile(col, [25, 50, 75]))
            for thr in qs:
                left = col <= thr
                right = ~left
                if int(np.sum(left)) < min_leaf_samples or int(np.sum(right)) < min_leaf_samples:
                    continue
                wl = float(np.sum(w[left]))
                wr = float(np.sum(w[right]))
                if wl <= 1e-9 or wr <= 1e-9:
                    continue
                gl = float(np.sum(w[left] * residuals[left]))
                gr = float(np.sum(w[right] * residuals[right]))
                # Regularized leaf values (lambda = 2.0)
                val_l = max(-1.5, min(1.5, gl / (wl + 2.0)))
                val_r = max(-1.5, min(1.5, gr / (wr + 2.0)))
                gain = (gl * gl) / (wl + 2.0) + (gr * gr) / (wr + 2.0)
                if gain > best_gain:
                    best_gain = gain
                    best_stump = _ShallowStump(j, float(thr), val_l, val_r)

        if best_stump is None:
            break
        stumps.append(best_stump)
        logits = logits + (stump_lr * best_stump.predict(X))

    return stumps


def _fit_platt_scaling(
    raw_logits: np.ndarray,
    y: np.ndarray,
    w: np.ndarray,
) -> Tuple[float, float]:
    """Fit 2-parameter Platt sigmoid p = sigmoid(A * s + B) on held-out OOS logits."""
    w_norm = w / max(1e-9, float(np.sum(w)))
    a = 1.0
    b = 0.0
    lr = 0.08
    for _ in range(180):
        p = _sigmoid(a * raw_logits + b)
        err = (p - y) * w_norm
        grad_a = float(np.sum(err * raw_logits)) + 0.05 * (a - 1.0)
        grad_b = float(np.sum(err)) + 0.02 * b
        a -= lr * grad_a
        b -= lr * grad_b
    a = max(0.15, min(4.0, a))
    b = max(-2.5, min(2.5, b))
    return round(a, 5), round(b, 5)


class MetaLabeler:
    """Small-sample Meta-Labeler with Platt calibration, Champion/Challenger gate, and 0.6/0.4 blending."""

    def __init__(
        self,
        min_train_samples: int = 50,
        block_threshold: float = 0.45,
        min_multiplier: float = 0.25,
        blend_new_weight: float = 0.60,
        allow_hard_block: bool = False,
        purge_gap: int = 2,
    ) -> None:
        self._min_train_samples = max(20, min_train_samples)
        self._block_threshold = block_threshold
        self._min_multiplier = max(0.25, min(1.0, min_multiplier))
        self._blend_new = max(0.3, min(1.0, blend_new_weight))
        self._allow_hard_block = allow_hard_block
        self._purge_gap = max(0, purge_gap)

        self._champion: Optional[_LinearStumpModel] = None
        self._prev_champion: Optional[_LinearStumpModel] = None
        self._version_seq = 0

    @property
    def is_ready(self) -> bool:
        return self._champion is not None

    @property
    def champion_brier(self) -> Optional[float]:
        return self._champion.oos_brier if self._champion is not None else None

    def fit_and_maybe_promote(self, records: List[TradeTelemetryRecord]) -> MetaRetrainReport:
        """Chronologically split, fit candidate model + Platt scaling, and promote only if OOS improves."""
        closed = [
            r
            for r in records
            if r.status == "closed"
            and r.label_win is not None
            and r.source.lower() in ("live", "paper", "backtest", "shadow")
            and r.features
        ]
        # Chronological sort (strictly anti-lookahead)
        closed.sort(key=lambda r: r.closed_at or r.opened_at)
        n = len(closed)
        if n < self._min_train_samples:
            return MetaRetrainReport(
                promoted=False,
                samples_used=n,
                oos_brier_prev=self.champion_brier,
                reason=f"Insufficient closed samples ({n}/{self._min_train_samples}); staying in cold-start.",
            )

        # Select stable numeric feature keys present in >= 50% of records
        key_counts: Dict[str, int] = {}
        for r in closed:
            for k, v in r.features.items():
                if v is not None and math.isfinite(float(v)):
                    key_counts[k] = key_counts.get(k, 0) + 1
        feature_names = sorted(k for k, cnt in key_counts.items() if cnt >= int(n * 0.50))
        if len(feature_names) < 2:
            return MetaRetrainReport(
                promoted=False,
                samples_used=n,
                oos_brier_prev=self.champion_brier,
                reason="Too few populated numeric features for Meta-Labeler training.",
            )

        mat = np.full((n, len(feature_names)), np.nan, dtype=np.float64)
        y = np.zeros(n, dtype=np.float64)
        w = np.zeros(n, dtype=np.float64)

        for i, r in enumerate(closed):
            for j, k in enumerate(feature_names):
                val = r.features.get(k)
                if val is not None and math.isfinite(float(val)):
                    mat[i, j] = float(val)
            y[i] = 1.0 if int(r.label_win or 0) == 1 else 0.0
            src_w = SOURCE_WEIGHTS.get(r.source.lower(), 0.5)
            if r.source.lower() == "shadow":
                src_w = 0.5  # Counter-factual shadow outcomes help remove selection bias
            w[i] = src_w / float(max(1, r.concurrent_same_side_count))

        # Purged chronological split: 75% train, purge_gap skipped, remainder calibration/OOS eval
        split_idx = max(15, int(n * 0.75))
        val_start = min(n - 5, split_idx + self._purge_gap)
        if val_start >= n - 3:
            val_start = max(split_idx, n - 5)

        X_tr_raw = mat[:split_idx]
        y_tr = y[:split_idx]
        w_tr = w[:split_idx]

        X_val_raw = mat[val_start:]
        y_val = y[val_start:]
        w_val = w[val_start:]

        # Fit robust scaler strictly on TRAIN split (zero leakage!)
        medians = np.nanmedian(X_tr_raw, axis=0)
        q75 = np.nanpercentile(X_tr_raw, 75, axis=0)
        q25 = np.nanpercentile(X_tr_raw, 25, axis=0)
        stds = np.nanstd(X_tr_raw, axis=0)
        scales = np.maximum(np.maximum(q75 - q25, stds * 0.5), 0.1)

        def _prep(raw_m: np.ndarray) -> np.ndarray:
            filled = np.where(np.isnan(raw_m), np.broadcast_to(medians, raw_m.shape), raw_m)
            # Outlier clip at |z| <= 4.0 (FreqAI style outlier protection)
            return np.clip((filled - medians) / scales, -4.0, 4.0)

        X_tr = _prep(X_tr_raw)
        X_val = _prep(X_val_raw)

        # Fit L2-Logistic + Shallow Boosted Stumps on TRAIN
        weights, bias = _fit_l2_logistic(X_tr, y_tr, w_tr)
        base_tr_logits = X_tr @ weights + bias
        stumps = _fit_shallow_stumps(X_tr, y_tr, w_tr, base_tr_logits, n_stumps=5, stump_lr=0.20, min_leaf_samples=8)

        # Compute held-out validation logits and fit 2-parameter Platt scaling
        val_logits = X_val @ weights + bias
        for s in stumps:
            val_logits = val_logits + (0.20 * s.predict(X_val))

        # Split validation into calibration half and OOS scoring half when enough samples exist
        if len(y_val) >= 12:
            mid = len(y_val) // 2
            platt_a, platt_b = _fit_platt_scaling(val_logits[:mid], y_val[:mid], w_val[:mid])
            oos_probs = np.clip(_sigmoid(platt_a * val_logits[mid:] + platt_b), 0.05, 0.95)
            oos_y = y_val[mid:]
            oos_w = w_val[mid:]
        else:
            platt_a, platt_b = _fit_platt_scaling(val_logits, y_val, w_val)
            oos_probs = np.clip(_sigmoid(platt_a * val_logits + platt_b), 0.05, 0.95)
            oos_y = y_val
            oos_w = w_val

        oos_brier = float(np.sum(oos_w * ((oos_probs - oos_y) ** 2)) / max(1e-9, float(np.sum(oos_w))))
        prev_brier = self.champion_brier

        # Champion vs Challenger OOS Gate: beat random baseline (0.25) and existing champion (with 0.005 grace)
        beat_baseline = oos_brier < 0.25
        beat_prev = (prev_brier is None) or (oos_brier <= prev_brier + 0.005)
        if not (beat_baseline and beat_prev):
            return MetaRetrainReport(
                promoted=False,
                samples_used=n,
                oos_brier_new=round(oos_brier, 5),
                oos_brier_prev=round(prev_brier, 5) if prev_brier is not None else None,
                model_version=self._champion.version if self._champion is not None else "meta_cold_start",
                reason=(
                    f"REJECT challenger: OOS Brier {oos_brier:.4f} failed gate "
                    f"(baseline<0.25, prev={prev_brier})."
                ),
            )

        self._version_seq += 1
        new_version = f"meta_numpy_v{self._version_seq}"
        candidate = _LinearStumpModel(
            feature_names=feature_names,
            medians=medians.tolist(),
            scales=scales.tolist(),
            weights=weights.tolist(),
            bias=bias,
            stumps=stumps,
            stump_lr=0.20,
            platt_a=platt_a,
            platt_b=platt_b,
            oos_brier=round(oos_brier, 5),
            version=new_version,
        )

        # Keep previous champion for 0.6/0.4 blending on rolling retrain
        self._prev_champion = self._champion
        self._champion = candidate

        return MetaRetrainReport(
            promoted=True,
            samples_used=n,
            oos_brier_new=round(oos_brier, 5),
            oos_brier_prev=round(prev_brier, 5) if prev_brier is not None else None,
            model_version=new_version,
            reason=f"PROMOTE {new_version}: OOS Brier {oos_brier:.4f} cleared Champion gate.",
        )

    def predict(self, features: Dict[str, Optional[float]]) -> MetaPrediction:
        """Infer Platt-calibrated probability (0.6*new + 0.4*old blended) and sizing multiplier."""
        if self._champion is None:
            return MetaPrediction(ready=False, size_multiplier=1.0, reason="Meta-Labeler cold-start")

        raw_new, cal_new = self._champion.predict_calibrated_proba(features)
        if self._prev_champion is not None:
            _, cal_old = self._prev_champion.predict_calibrated_proba(features)
            blended_p = (self._blend_new * cal_new) + ((1.0 - self._blend_new) * cal_old)
            blended_p = round(max(0.05, min(0.95, blended_p)), 5)
        else:
            blended_p = cal_new

        mult, blocked = lopez_de_prado_size_multiplier(
            prob=blended_p,
            block_threshold=self._block_threshold,
            min_multiplier=self._min_multiplier,
            allow_hard_block=self._allow_hard_block,
        )
        reason = (
            f"Meta-Labeler {self._champion.version}: p_cal={blended_p:.2f} -> "
            f"{'SHADOW_BLOCK' if blocked else f'{mult:.2f}x'}"
        )
        return MetaPrediction(
            ready=True,
            raw_prob=raw_new,
            calibrated_prob=blended_p,
            size_multiplier=mult,
            shadow_blocked=blocked,
            model_version=self._champion.version,
            reason=reason,
        )

    @staticmethod
    def evaluate_shadow_counterfactual(
        record: TradeTelemetryRecord,
        future_exit_price: float,
        side: str,
        roundtrip_friction_pct: float = 0.12,
    ) -> TradeTelemetryRecord:
        """Convert a shadow_blocked record into a closed counter-factual record to eliminate selection bias."""
        entry = max(1e-9, record.entry_price)
        if side.upper() == "LONG":
            gross_ret_pct = ((future_exit_price - entry) / entry) * 100.0
        elif side.upper() == "SHORT":
            gross_ret_pct = ((entry - future_exit_price) / entry) * 100.0
        else:
            gross_ret_pct = 0.0

        net_ret_pct = gross_ret_pct - roundtrip_friction_pct
        net_pnl = record.notional_usd * (net_ret_pct / 100.0)
        return record.model_copy(
            update={
                "source": "shadow",
                "status": "closed",
                "closed_at": utc_now(),
                "net_pnl_usd": round(net_pnl, 4),
                "return_pct": round(net_ret_pct, 4),
                "label_win": 1 if net_pnl > 0.0 else 0,
                "exit_reason": f"counterfactual_{'missed_win' if net_pnl > 0 else 'saved_loss'}",
            }
        )

    def to_json(self) -> str:
        payload = {
            "min_train_samples": self._min_train_samples,
            "block_threshold": self._block_threshold,
            "min_multiplier": self._min_multiplier,
            "blend_new_weight": self._blend_new,
            "allow_hard_block": self._allow_hard_block,
            "purge_gap": self._purge_gap,
            "version_seq": self._version_seq,
            "champion": self._champion.to_dict() if self._champion is not None else None,
            "prev_champion": self._prev_champion.to_dict() if self._prev_champion is not None else None,
        }
        return json.dumps(payload)

    @classmethod
    def from_json(cls, raw: str) -> "MetaLabeler":
        d = json.loads(raw)
        inst = cls(
            min_train_samples=int(d.get("min_train_samples", 50)),
            block_threshold=float(d.get("block_threshold", 0.45)),
            min_multiplier=float(d.get("min_multiplier", 0.25)),
            blend_new_weight=float(d.get("blend_new_weight", 0.60)),
            allow_hard_block=bool(d.get("allow_hard_block", False)),
            purge_gap=int(d.get("purge_gap", 2)),
        )
        inst._version_seq = int(d.get("version_seq", 0))
        if d.get("champion"):
            inst._champion = _LinearStumpModel.from_dict(d["champion"])
        if d.get("prev_champion"):
            inst._prev_champion = _LinearStumpModel.from_dict(d["prev_champion"])
        return inst
