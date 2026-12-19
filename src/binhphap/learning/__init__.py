"""Binh Phap V3.3 Self-Learning Core package."""

from __future__ import annotations

from binhphap.learning.adwin import ADWINDetector, ADWINStatus
from binhphap.learning.bandit import HierarchicalBandit
from binhphap.learning.calibration import CouncilCalibrator
from binhphap.learning.features import (
    compute_trade_utility,
    extract_arbitrage_features,
    extract_directional_features,
    is_arbitrage_strategy,
)
from binhphap.learning.gate import LearningGate
from binhphap.learning.knn_memory import EpisodicKNNMemory, KNNRecallResult
from binhphap.learning.meta_labeler import (
    MetaLabeler,
    MetaPrediction,
    MetaRetrainReport,
    lopez_de_prado_size_multiplier,
)
from binhphap.learning.models import (
    AgentCalibrationMetric,
    ArbitrageReplayReport,
    BanditArmState,
    BanditEvaluation,
    CalibrationReport,
    ChampionComparisonResult,
    DriftStatus,
    LearningDecision,
    LearningSummary,
    ReflectionMemoryRecord,
    TradeTelemetryRecord,
    WalkForwardFoldResult,
    WalkForwardReport,
)
from binhphap.learning.regime_math import (
    garman_klass_volatility,
    ou_half_life,
    vol_managed_size_multiplier,
)
from binhphap.learning.shadow_evaluator import (
    ShadowBatchReport,
    evaluate_shadow_batch_with_tickers,
    evaluate_shadow_record_with_candles,
)
from binhphap.learning.walk_forward import (
    ArbitrageReplayBar,
    compare_champion_vs_challenger,
    compute_deflated_sharpe_ratio,
    compute_monte_carlo_p95_drawdown,
    run_arbitrage_funding_replay,
    run_directional_walk_forward,
)

__all__ = [
    "ADWINDetector",
    "ADWINStatus",
    "AgentCalibrationMetric",
    "ArbitrageReplayBar",
    "ArbitrageReplayReport",
    "BanditArmState",
    "BanditEvaluation",
    "CalibrationReport",
    "ChampionComparisonResult",
    "CouncilCalibrator",
    "DriftStatus",
    "EpisodicKNNMemory",
    "HierarchicalBandit",
    "KNNRecallResult",
    "LearningDecision",
    "LearningGate",
    "LearningSummary",
    "MetaLabeler",
    "MetaPrediction",
    "MetaRetrainReport",
    "ReflectionMemoryRecord",
    "ShadowBatchReport",
    "TradeTelemetryRecord",
    "WalkForwardFoldResult",
    "WalkForwardReport",
    "compare_champion_vs_challenger",
    "compute_deflated_sharpe_ratio",
    "compute_monte_carlo_p95_drawdown",
    "compute_trade_utility",
    "evaluate_shadow_batch_with_tickers",
    "evaluate_shadow_record_with_candles",
    "extract_arbitrage_features",
    "extract_directional_features",
    "garman_klass_volatility",
    "is_arbitrage_strategy",
    "lopez_de_prado_size_multiplier",
    "ou_half_life",
    "run_arbitrage_funding_replay",
    "run_directional_walk_forward",
    "vol_managed_size_multiplier",
]
