"""Contract V3.1 Pydantic models for Binh Phap Self-Learning Core.

Zero circular imports: depends ONLY on stdlib, pydantic, and binhphap.core.enums.
Python 3.9+ compatible (from __future__ import annotations, typing generics).
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Dict, List, Optional
from uuid import uuid4

from pydantic import BaseModel, Field

from binhphap.core.enums import MarketRegime, StrategyKind


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def new_learning_id(prefix: str) -> str:
    return f"{prefix}_{uuid4().hex[:12]}"


class TradeTelemetryRecord(BaseModel):
    """Unified trade telemetry snapshot (entry context + realized execution truth + outcome)."""

    telemetry_id: str = Field(default_factory=lambda: new_learning_id("tel"))
    position_id: Optional[str] = None
    ticket_id: Optional[str] = None
    source: str = "paper"  # 'backtest' | 'paper' | 'live' | 'shadow'
    strategy_kind: StrategyKind
    symbol: str
    exchange: str = ""
    secondary_exchange: Optional[str] = None
    regime: MarketRegime = MarketRegime.UNKNOWN
    status: str = "open"  # 'open' | 'closed' | 'shadow_blocked'
    opened_at: datetime = Field(default_factory=utc_now)
    closed_at: Optional[datetime] = None

    entry_price: float = 0.0
    notional_usd: float = 0.0
    leverage: float = 1.0

    # Entry feature snapshot & council votes
    features: Dict[str, Optional[float]] = Field(default_factory=dict)
    council_votes: List[Dict[str, Any]] = Field(default_factory=list)
    predicted_win_prob: Optional[float] = None
    bandit_score: float = 0.5
    size_multiplier: float = 1.0
    model_version: str = "cold_start_observe"

    # Realized trade outcome
    net_pnl_usd: Optional[float] = None
    return_pct: Optional[float] = None
    hold_minutes: Optional[float] = None
    exit_reason: str = ""
    label_win: Optional[int] = None  # 1 if net_pnl_usd > 0 else 0, None while open

    # --- V3.1 Risk & Excursion (6 fields) ---
    risk_budget_usd: Optional[float] = None
    utility_score: Optional[float] = None
    r_multiple: Optional[float] = None
    mae_pct: Optional[float] = None
    mfe_pct: Optional[float] = None
    min_liquidation_distance_pct: Optional[float] = None

    # --- V3.1 Execution Quality & Funding Truth (8 fields) ---
    expected_entry_price: Optional[float] = None
    actual_fill_price: Optional[float] = None
    expected_slippage_bps: Optional[float] = None
    implementation_shortfall_bps: Optional[float] = None
    funding_expected_usd: Optional[float] = None
    funding_actual_usd: Optional[float] = None
    funding_cycles_held: float = 0.0
    maker_fill_ratio: Optional[float] = None

    # --- V3.1 Correlation Guard (1 field) ---
    concurrent_same_side_count: int = Field(default=1, ge=1)


class ReflectionMemoryRecord(BaseModel):
    """Structured post-trade reflection lesson and OOS-verifiable hypothesis."""

    memory_id: str = Field(default_factory=lambda: new_learning_id("ref"))
    created_at: datetime = Field(default_factory=utc_now)
    scope: str = "daily"  # 'daily' | 'weekly' | 'strategy'
    strategy_kind: Optional[StrategyKind] = None
    summary: str = ""
    lessons: List[str] = Field(default_factory=list)
    candidate_params: Dict[str, Any] = Field(default_factory=dict)
    oos_verified: bool = False


class LearningDecision(BaseModel):
    """Gate decision returned by LearningGate to ExecutionRouter.

    Iron Law #1: size_multiplier is ALWAYS <= 1.0 (AI may only block or down-scale risk).
    """

    allow: bool = True
    action: str = "ALLOW"  # 'ALLOW' | 'REDUCE_SIZE' | 'SHADOW_BLOCKED' | 'BLOCK'
    size_multiplier: float = Field(default=1.0, ge=0.0, le=1.0)
    predicted_win_prob: Optional[float] = None
    bandit_score: float = 0.5
    model_version: str = "cold_start_observe"
    reasons: List[str] = Field(default_factory=list)
    features: Dict[str, Optional[float]] = Field(default_factory=dict)


class BanditArmState(BaseModel):
    """Exponentially-discounted online sufficient statistics for one bandit arm."""

    arm_key: str
    raw_count: int = 0
    effective_n: float = 0.0
    weighted_sum: float = 0.0
    weighted_sq_sum: float = 0.0
    recent_utilities: List[float] = Field(default_factory=list)
    last_updated_at: datetime = Field(default_factory=utc_now)

    @property
    def mean_utility(self) -> float:
        if self.effective_n <= 1e-9:
            return 0.0
        return self.weighted_sum / self.effective_n

    @property
    def variance(self) -> float:
        if self.effective_n <= 1e-9:
            return 1.0
        mean = self.mean_utility
        var = (self.weighted_sq_sum / self.effective_n) - (mean * mean)
        return max(0.05, var)


class BanditEvaluation(BaseModel):
    """Evaluation output from the 2-tier Hierarchical Bandit + Local Demote Override."""

    parent_key: str
    child_key: str
    parent_mean: float
    child_mean: float
    blended_utility: float
    bandit_score: float  # normalized 0.0..1.0
    size_multiplier: float  # strictly clamped in [0.25, 1.0]
    parent_effective_n: float
    child_effective_n: float
    shrinkage_weight: float
    local_demote_active: bool = False
    cold_start: bool = True
    reason: str = ""


class AgentCalibrationMetric(BaseModel):
    """Component-level Brier calibration state for one Council Agent."""

    agent_name: str
    domain_metric: str  # 'slippage_accuracy' | 'funding_persistence' | 'trade_outcome'
    sample_count: int = 0
    effective_n: float = 0.0
    brier_score: Optional[float] = None
    weight: float = 1.0  # clamped in [0.5, 1.8]
    locked_reason: Optional[str] = None


class CalibrationReport(BaseModel):
    """Calibrated weights across all 6 Council Agents (never weakens Hard Veto)."""

    weights: Dict[str, float] = Field(default_factory=dict)
    metrics: Dict[str, AgentCalibrationMetric] = Field(default_factory=dict)
    total_evaluated_records: int = 0
    updated_at: datetime = Field(default_factory=utc_now)


class DriftStatus(BaseModel):
    """Rolling Utility Z-Score drift monitor state per strategy kind."""

    strategy_kind: StrategyKind
    drift_detected: bool = False
    z_score: float = 0.0
    consecutive_severe_losses: int = 0
    recent_mean_utility: float = 0.0
    active_decay: float = 0.95
    recommended_multiplier_cap: float = 1.0
    reason: str = "Normal regime"


class WalkForwardFoldResult(BaseModel):
    """Single purged train/OOS-test fold summary."""

    fold_index: int
    train_start: datetime
    train_end: datetime
    test_start: datetime
    test_end: datetime
    oos_trades: int
    oos_win_rate_pct: float
    oos_net_pnl_usd: float
    oos_profit_factor: float
    oos_max_drawdown_pct: float
    oos_sharpe_ratio: float
    oos_total_fees_usd: float


class WalkForwardReport(BaseModel):
    """Aggregated directional Walk-Forward Out-of-Sample validation report."""

    exchange: str
    symbol: str
    strategy_kind: StrategyKind
    timeframe: str
    folds: List[WalkForwardFoldResult] = Field(default_factory=list)
    total_oos_trades: int = 0
    oos_win_rate_pct: float = 0.0
    oos_net_pnl_usd: float = 0.0
    oos_profit_factor: float = 0.0
    oos_max_drawdown_pct: float = 0.0
    stability_ratio: float = 0.0  # fraction of OOS folds with net_pnl > 0
    deflated_sharpe_prob: Optional[float] = None  # Bailey & Lopez de Prado DSR in [0, 1]
    monte_carlo_p95_dd_pct: Optional[float] = None  # 95th-percentile block-bootstrap MaxDD %
    mexc_fee_floor_enforced: bool = True
    passed_oos_gate: bool = False
    verdict: str = ""


class ArbitrageReplayReport(BaseModel):
    """Out-of-sample funding & cross-exchange replay report with conservative friction stress."""

    symbol: str
    long_exchange: str
    short_exchange: str
    tier: str
    fidelity_label: str  # 'HIGH_FIDELITY' (Tier 1/2) | 'INDICATIVE_ONLY' (Tier 3)
    periods_evaluated: int = 0
    trades_executed: int = 0
    emergency_closes: int = 0
    win_rate_pct: float = 0.0
    gross_funding_usd: float = 0.0
    gross_spread_pnl_usd: float = 0.0
    total_fees_usd: float = 0.0
    total_stress_slippage_usd: float = 0.0
    net_pnl_usd: float = 0.0
    oos_net_apr_pct: float = 0.0
    max_drawdown_pct: float = 0.0
    stability_ratio: float = 0.0
    mexc_fee_floor_enforced: bool = True
    passed_oos_gate: bool = False
    verdict: str = ""


class ChampionComparisonResult(BaseModel):
    """Champion vs Challenger OOS promotion gate decision."""

    promote_challenger: bool = False
    champion_score: float = 0.0
    challenger_score: float = 0.0
    reasons: List[str] = Field(default_factory=list)


class LearningSummary(BaseModel):
    """Read-only summary payload for GET /api/learning/summary and 3D Quantum UI."""

    mode: str = "observe"  # 'observe' | 'active'
    model_version: str = "v3.1_bandit_brier"
    total_closed_trades: int = 0
    live_trades: int = 0
    paper_trades: int = 0
    backtest_trades: int = 0
    shadow_blocked_count: int = 0
    bandit_active_arms: int = 0
    bandit_parent_scores: Dict[str, float] = Field(default_factory=dict)
    agent_weights: Dict[str, float] = Field(default_factory=dict)
    agent_metrics: Dict[str, AgentCalibrationMetric] = Field(default_factory=dict)
    drift_alerts: Dict[str, DriftStatus] = Field(default_factory=dict)
    shortfall_alerts: Dict[str, float] = Field(default_factory=dict)
    meta_arb_ready: bool = False
    meta_dir_ready: bool = False
    meta_arb_brier: Optional[float] = None
    meta_dir_brier: Optional[float] = None
    knn_pool_sizes: Dict[str, int] = Field(default_factory=dict)
    adwin_retrain_recommended: Dict[str, bool] = Field(default_factory=dict)
    updated_at: datetime = Field(default_factory=utc_now)
