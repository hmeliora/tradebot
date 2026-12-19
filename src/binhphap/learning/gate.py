"""Unified LearningGate orchestrating Bandit, Council Calibration, k-NN Recall, Meta-Labeler, Drift, Vol & Shortfall.

V3.3 (#004-#015) Iron Laws enforced unconditionally:
1. size_multiplier is ALWAYS <= 1.0 (AI may only block or reduce risk, never increase it).
2. Non-multiplicative sizing: final_multiplier = max(0.25, min(bandit, meta, knn, vol, drift, shortfall)).
3. Cold-start safe: defaults to 'observe' mode; k-NN and Meta-Labeler stay passive until minimum sample gates clear.
4. Separate Drift thresholds for Arbitrage vs Directional to avoid Trend-Following starvation spirals.
"""

from __future__ import annotations

import math
from typing import Callable, Dict, List, Optional

from binhphap.core.domain import (
    ArbitrageOpportunity,
    CouncilDecision,
    DirectionalSignal,
    MarketVenueSnapshot,
    OrderBookSnapshot,
)
from binhphap.core.enums import MarketRegime, StrategyKind
from binhphap.learning.adwin import ADWINDetector
from binhphap.learning.bandit import HierarchicalBandit
from binhphap.learning.calibration import CouncilCalibrator
from binhphap.learning.features import (
    compute_trade_utility,
    extract_arbitrage_features,
    extract_directional_features,
    is_arbitrage_strategy,
)
from binhphap.learning.knn_memory import EpisodicKNNMemory
from binhphap.learning.meta_labeler import MetaLabeler, MetaRetrainReport
from binhphap.learning.models import (
    DriftStatus,
    LearningDecision,
    LearningSummary,
    TradeTelemetryRecord,
    utc_now,
)
from binhphap.learning.regime_math import vol_managed_size_multiplier

PersistStateCallback = Callable[[str, str, str], None]


class LearningGate:
    """Single deterministic-safe adaptive gateway plugged into ExecutionRouter."""

    def __init__(
        self,
        mode: str = "observe",  # 'observe' | 'active'
        bandit: Optional[HierarchicalBandit] = None,
        calibrator: Optional[CouncilCalibrator] = None,
        knn_memory: Optional[EpisodicKNNMemory] = None,
        meta_arb: Optional[MetaLabeler] = None,
        meta_dir: Optional[MetaLabeler] = None,
        adwin_arb: Optional[ADWINDetector] = None,
        adwin_dir: Optional[ADWINDetector] = None,
        shortfall_cap_bps: float = 25.0,
        min_multiplier: float = 0.25,
        default_decay: float = 0.95,
        drift_accelerated_decay: float = 0.80,
        target_bar_vol_pct: float = 1.50,
        persist_callback: Optional[PersistStateCallback] = None,
    ) -> None:
        self._mode = mode if mode in ("observe", "active") else "observe"
        self._bandit = bandit or HierarchicalBandit(
            default_decay=default_decay,
            min_multiplier=min_multiplier,
        )
        self._calibrator = calibrator or CouncilCalibrator()
        self._knn = knn_memory or EpisodicKNNMemory()
        self._meta_arb = meta_arb or MetaLabeler(min_multiplier=min_multiplier)
        self._meta_dir = meta_dir or MetaLabeler(min_multiplier=min_multiplier)
        self._adwin_arb = adwin_arb or ADWINDetector()
        self._adwin_dir = adwin_dir or ADWINDetector()
        self._shortfall_cap_bps = max(5.0, shortfall_cap_bps)
        self._min_multiplier = max(0.25, min(1.0, min_multiplier))
        self._default_decay = default_decay
        self._drift_decay = drift_accelerated_decay
        self._target_bar_vol_pct = max(0.10, target_bar_vol_pct)
        self._persist = persist_callback

        # Rolling trade utility buffers per strategy_kind for Drift Guard
        self._utility_history: Dict[StrategyKind, List[float]] = {}
        self._consecutive_severe: Dict[StrategyKind, int] = {}
        self._drift_states: Dict[StrategyKind, DriftStatus] = {}

        # Rolling EMA of execution shortfall (bps) per "exchange|symbol"
        self._shortfall_ema_bps: Dict[str, float] = {}

        # In-memory closed records ring buffer for on-demand meta retrain
        self._recent_records: List[TradeTelemetryRecord] = []

        # Counters for LearningSummary
        self._total_closed = 0
        self._live_closed = 0
        self._paper_closed = 0
        self._backtest_closed = 0
        self._shadow_blocked_count = 0

    @property
    def mode(self) -> str:
        return self._mode

    def set_mode(self, mode: str) -> None:
        if mode not in ("observe", "active"):
            raise ValueError(f"Unsupported LearningGate mode: {mode}")
        self._mode = mode

    @property
    def bandit(self) -> HierarchicalBandit:
        return self._bandit

    @property
    def calibrator(self) -> CouncilCalibrator:
        return self._calibrator

    @property
    def knn_memory(self) -> EpisodicKNNMemory:
        return self._knn

    @property
    def meta_arb(self) -> MetaLabeler:
        return self._meta_arb

    @property
    def meta_dir(self) -> MetaLabeler:
        return self._meta_dir

    def get_agent_weights(self) -> Dict[str, float]:
        """Return calibrated weights in [0.5, 1.8] for evaluate_opportunity_council / directional_council."""
        return self._calibrator.get_weights()

    def evaluate_arbitrage(
        self,
        opp: ArbitrageOpportunity,
        venues: Optional[List[MarketVenueSnapshot]] = None,
        council: Optional[CouncilDecision] = None,
        regime: MarketRegime = MarketRegime.UNKNOWN,
        btc_context: Optional[Dict[str, Optional[float]]] = None,
        funding_predicted_next_rate: Optional[float] = None,
    ) -> LearningDecision:
        """Evaluate an ArbitrageOpportunity through Bandit, k-NN, Meta-Labeler, Drift, and Shortfall."""
        features = extract_arbitrage_features(
            opp=opp,
            venues=venues,
            council=council,
            regime=regime,
            btc_context=btc_context,
            funding_predicted_next_rate=funding_predicted_next_rate,
        )
        return self._combine_decision(
            strategy_kind=opp.strategy_kind,
            regime=regime,
            symbol=opp.symbol,
            exchanges=[opp.long_leg.exchange, opp.short_leg.exchange],
            features=features,
        )

    def evaluate_directional(
        self,
        signal: DirectionalSignal,
        orderbook: Optional[OrderBookSnapshot] = None,
        maker_fee_rate: float = 0.0002,
        taker_fee_rate: float = 0.0005,
        btc_context: Optional[Dict[str, Optional[float]]] = None,
    ) -> LearningDecision:
        """Evaluate a Directional / Scalp / Mean Reversion signal."""
        features = extract_directional_features(
            signal=signal,
            orderbook=orderbook,
            maker_fee_rate=maker_fee_rate,
            taker_fee_rate=taker_fee_rate,
            btc_context=btc_context,
        )
        return self._combine_decision(
            strategy_kind=signal.strategy_kind,
            regime=signal.regime,
            symbol=signal.symbol,
            exchanges=[signal.exchange],
            features=features,
        )

    def _combine_decision(
        self,
        strategy_kind: StrategyKind,
        regime: MarketRegime,
        symbol: str,
        exchanges: List[str],
        features: Dict[str, Optional[float]],
    ) -> LearningDecision:
        bandit_eval = self._bandit.evaluate(regime=regime, strategy_kind=strategy_kind, symbol=symbol)
        reasons: List[str] = [bandit_eval.reason]

        # 1. Episodic k-NN Failure Recall (strictly soft 0.50x/CAUTION, NEVER Hard Veto)
        knn_res = self._knn.query(strategy_kind=strategy_kind, features=features)
        knn_mult = knn_res.size_multiplier
        if knn_res.neighbor_mean_utility is not None:
            features["knn_neighbor_mean_utility"] = knn_res.neighbor_mean_utility
        if knn_res.triggered:
            reasons.append(knn_res.reason)

        # 2. Small-Sample Meta-Labeler (Platt-calibrated, 0.6/0.4 blended)
        meta_model = self._meta_arb if is_arbitrage_strategy(strategy_kind) else self._meta_dir
        meta_pred = meta_model.predict(features)
        meta_mult = meta_pred.size_multiplier if meta_pred.ready else 1.0
        predicted_win_prob = meta_pred.calibrated_prob if meta_pred.ready else None
        if meta_pred.ready:
            reasons.append(meta_pred.reason)

        # 3. Barroso Volatility-Managed Scaling on Directional atr_pct (strictly <= 1.0)
        vol_mult = 1.0
        if not is_arbitrage_strategy(strategy_kind):
            atr_pct = features.get("atr_pct")
            if atr_pct is not None and atr_pct > self._target_bar_vol_pct:
                vol_mult = vol_managed_size_multiplier(
                    realized_vol_pct=atr_pct,
                    target_vol_pct=self._target_bar_vol_pct,
                    min_multiplier=self._min_multiplier,
                )
                reasons.append(
                    f"Vol-Managed Guard: ATR% {atr_pct:.2f}% > target {self._target_bar_vol_pct:.2f}% -> {vol_mult:.2f}x"
                )

        # 4. Rolling Utility Drift Guard
        drift = self._drift_states.get(strategy_kind)
        drift_mult = 1.0
        if drift is not None and drift.drift_detected:
            drift_mult = drift.recommended_multiplier_cap
            reasons.append(f"Drift Guard ({strategy_kind.value}): {drift.reason}")

        # 5. Live Execution Shortfall Guard
        shortfall_mult = 1.0
        for ex in exchanges:
            key = f"{ex.lower()}|{symbol.upper()}"
            ema_bps = self._shortfall_ema_bps.get(key)
            if ema_bps is not None and ema_bps > self._shortfall_cap_bps:
                shortfall_mult = min(shortfall_mult, 0.50)
                reasons.append(
                    f"Shortfall Guard on {ex.upper()} {symbol}: "
                    f"EMA {ema_bps:.1f}bps > cap {self._shortfall_cap_bps:.1f}bps"
                )

        # V3.3 Non-multiplicative sizing: strictly min(...) clamped to [0.25, 1.0] (or 0.0 on hard meta block)
        if meta_pred.ready and meta_pred.shadow_blocked and meta_mult <= 0.0:
            active_mult = 0.0
            active_action = "SHADOW_BLOCKED"
            active_allow = False
        else:
            raw_mult = min(
                bandit_eval.size_multiplier,
                meta_mult,
                knn_mult,
                vol_mult,
                drift_mult,
                shortfall_mult,
            )
            active_mult = round(max(self._min_multiplier, min(1.0, raw_mult)), 4)
            active_action = "REDUCE_SIZE" if active_mult < 0.999 else "ALLOW"
            active_allow = True

        if self._mode == "observe":
            tag = "SHADOW_BLOCK" if (meta_pred.ready and meta_pred.shadow_blocked) else f"{active_mult:.2f}x"
            reasons.insert(0, f"[OBSERVE] Suggested multiplier={tag} (not enforced)")
            return LearningDecision(
                allow=True,
                action="ALLOW",
                size_multiplier=1.0,
                predicted_win_prob=predicted_win_prob,
                bandit_score=bandit_eval.bandit_score,
                model_version="v3.3_observe" if bandit_eval.cold_start else "v3.3_bandit_observe",
                reasons=reasons,
                features=features,
            )

        return LearningDecision(
            allow=active_allow,
            action=active_action,
            size_multiplier=active_mult,
            predicted_win_prob=predicted_win_prob,
            bandit_score=bandit_eval.bandit_score,
            model_version="v3.3_bandit_brier_meta_knn",
            reasons=reasons,
            features=features,
        )

    def on_trade_closed(self, record: TradeTelemetryRecord) -> None:
        """Ingest a closed telemetry record, update Bandit, Calibration, k-NN, Drift, and Shortfall."""
        if record.status == "shadow_blocked":
            self._shadow_blocked_count += 1
            return

        if record.status != "closed":
            return

        # Compute strategy-aware utility if caller did not pre-populate it
        if record.utility_score is None and record.net_pnl_usd is not None:
            risk_b, r_mult, util = compute_trade_utility(
                strategy_kind=record.strategy_kind,
                net_pnl_usd=record.net_pnl_usd,
                notional_usd=record.notional_usd,
                entry_price=record.entry_price,
                expected_roundtrip_friction_usd=record.risk_budget_usd,
            )
            record.risk_budget_usd = record.risk_budget_usd or risk_b
            record.r_multiple = record.r_multiple if record.r_multiple is not None else r_mult
            record.utility_score = util

        if record.label_win is None and record.net_pnl_usd is not None:
            record.label_win = 1 if record.net_pnl_usd > 0.0 else 0

        self._total_closed += 1
        src = record.source.lower()
        if src == "live":
            self._live_closed += 1
        elif src == "paper":
            self._paper_closed += 1
        elif src == "backtest":
            self._backtest_closed += 1

        self._recent_records.append(record)
        if len(self._recent_records) > 1000:
            del self._recent_records[: len(self._recent_records) - 1000]

        self._bandit.update(record)
        self._calibrator.update(record)
        self._knn.add_record(record)

        if src in ("live", "paper"):
            self._update_drift_monitor(record)
            self._update_shortfall_monitor(record)
            if record.utility_score is not None:
                # Feed bounded observation into family ADWIN drift circuit breaker
                adwin = self._adwin_arb if is_arbitrage_strategy(record.strategy_kind) else self._adwin_dir
                if record.predicted_win_prob is not None and record.label_win is not None:
                    obs = (float(record.predicted_win_prob) - float(record.label_win)) ** 2
                else:
                    # Normalize utility in [-3, +3] -> [0, 1] error-like signal
                    obs = max(0.0, min(1.0, (3.0 - float(record.utility_score)) / 6.0))
                adwin.update(obs)

        self._persist_states()

    def retrain_meta_models(
        self,
        records: Optional[List[TradeTelemetryRecord]] = None,
    ) -> Dict[str, MetaRetrainReport]:
        """Trigger controlled Champion-vs-Challenger OOS retrain for Arbitrage and Directional Meta-Labelers."""
        pool = records if records is not None else self._recent_records
        arb_recs = [r for r in pool if is_arbitrage_strategy(r.strategy_kind)]
        dir_recs = [r for r in pool if not is_arbitrage_strategy(r.strategy_kind)]

        rep_arb = self._meta_arb.fit_and_maybe_promote(arb_recs)
        rep_dir = self._meta_dir.fit_and_maybe_promote(dir_recs)
        self._adwin_arb.acknowledge_retrain()
        self._adwin_dir.acknowledge_retrain()
        if rep_arb.promoted or rep_dir.promoted:
            self._persist_states()
        return {"arbitrage": rep_arb, "directional": rep_dir}

    def _update_drift_monitor(self, record: TradeTelemetryRecord) -> None:
        if record.utility_score is None:
            return

        strat = record.strategy_kind
        util = float(record.utility_score)
        is_arb = is_arbitrage_strategy(strat)
        window = 10 if is_arb else 12

        hist = self._utility_history.setdefault(strat, [])
        hist.append(util)
        if len(hist) > 40:
            del hist[:-40]

        is_emergency = "emergency" in record.exit_reason.lower()
        severe_loss = (util <= -1.0) or is_emergency
        if severe_loss:
            self._consecutive_severe[strat] = self._consecutive_severe.get(strat, 0) + 1
        else:
            self._consecutive_severe[strat] = 0

        recent = hist[-window:]
        recent_mean = sum(recent) / float(len(recent))
        if len(recent) >= 2:
            var = sum((x - recent_mean) ** 2 for x in recent) / float(len(recent) - 1)
            std = max(0.25, math.sqrt(var))
            z_score = recent_mean / (std / math.sqrt(float(len(recent))))
        else:
            z_score = 0.0

        consec = self._consecutive_severe.get(strat, 0)
        if is_arb:
            drift_hit = (consec >= 2) or (len(recent) >= 6 and z_score <= -2.0 and recent_mean < -0.30)
            cap = 0.50 if drift_hit else 1.0
        else:
            drift_hit = (len(recent) >= 8 and z_score <= -2.2 and recent_mean < -0.35)
            cap = 0.65 if drift_hit else 1.0

        prev_drift = self._drift_states.get(strat)
        was_drifting = prev_drift.drift_detected if prev_drift is not None else False

        if drift_hit:
            self._bandit.set_strategy_decay(strat, self._drift_decay)
            if not was_drifting:
                self._bandit.soft_compress_strategy(strat, factor=0.6)
            reason = (
                f"Drift detected (consec_severe={consec}, mean_util={recent_mean:+.2f}, "
                f"z={z_score:+.2f}); decay->{self._drift_decay:.2f}, cap->{cap:.2f}x"
            )
            active_decay = self._drift_decay
        else:
            if was_drifting and recent_mean >= 0.0:
                self._bandit.set_strategy_decay(strat, self._default_decay)
            active_decay = self._bandit.get_decay(strat)
            reason = f"Stable (mean_util={recent_mean:+.2f}, z={z_score:+.2f})"

        self._drift_states[strat] = DriftStatus(
            strategy_kind=strat,
            drift_detected=drift_hit,
            z_score=round(z_score, 3),
            consecutive_severe_losses=consec,
            recent_mean_utility=round(recent_mean, 4),
            active_decay=active_decay,
            recommended_multiplier_cap=cap,
            reason=reason,
        )

    def _update_shortfall_monitor(self, record: TradeTelemetryRecord) -> None:
        if record.implementation_shortfall_bps is None or not record.exchange:
            return
        has_diff = (
            record.expected_entry_price is not None
            and record.actual_fill_price is not None
            and abs(record.actual_fill_price - record.expected_entry_price) > 1e-12
        )
        if record.source.lower() != "live" and not has_diff:
            return

        key = f"{record.exchange.lower()}|{record.symbol.upper()}"
        alpha = 0.30
        prev = self._shortfall_ema_bps.get(key)
        val = float(record.implementation_shortfall_bps)
        self._shortfall_ema_bps[key] = round(val if prev is None else (alpha * val + (1.0 - alpha) * prev), 3)

    def _persist_states(self) -> None:
        if self._persist is None:
            return
        now_iso = utc_now().isoformat()
        self._persist("bandit_v1", self._bandit.to_json(), now_iso)
        self._persist("council_calibration_v1", self._calibrator.to_json(), now_iso)
        self._persist("adwin_arb_v1", self._adwin_arb.to_json(), now_iso)
        self._persist("adwin_dir_v1", self._adwin_dir.to_json(), now_iso)
        if self._meta_arb.is_ready:
            self._persist("meta_champion_arb", self._meta_arb.to_json(), now_iso)
        if self._meta_dir.is_ready:
            self._persist("meta_champion_dir", self._meta_dir.to_json(), now_iso)

    def get_summary(self) -> LearningSummary:
        """Build read-only summary for GET /api/learning/summary and 3D Quantum UI."""
        cal_report = self._calibrator.build_report()
        shortfall_alerts = {
            k: v for k, v in self._shortfall_ema_bps.items() if v > self._shortfall_cap_bps
        }
        knn_pools = {
            s.value: self._knn.pool_size(s)
            for s in StrategyKind
            if self._knn.pool_size(s) > 0
        }
        return LearningSummary(
            mode=self._mode,
            model_version="v3.3_bandit_brier_meta_knn",
            total_closed_trades=self._total_closed,
            live_trades=self._live_closed,
            paper_trades=self._paper_closed,
            backtest_trades=self._backtest_closed,
            shadow_blocked_count=self._shadow_blocked_count,
            bandit_active_arms=self._bandit.active_arms_count,
            bandit_parent_scores=self._bandit.parent_scores_summary(),
            agent_weights=cal_report.weights,
            agent_metrics=cal_report.metrics,
            drift_alerts={k.value: v for k, v in self._drift_states.items()},
            shortfall_alerts=shortfall_alerts,
            meta_arb_ready=self._meta_arb.is_ready,
            meta_dir_ready=self._meta_dir.is_ready,
            meta_arb_brier=self._meta_arb.champion_brier,
            meta_dir_brier=self._meta_dir.champion_brier,
            knn_pool_sizes=knn_pools,
            adwin_retrain_recommended={
                "arbitrage": self._adwin_arb.retrain_recommended,
                "directional": self._adwin_dir.retrain_recommended,
            },
            updated_at=utc_now(),
        )
