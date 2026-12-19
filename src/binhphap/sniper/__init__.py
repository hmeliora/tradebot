"""Zero-interference Manual M1/M3/M5 Scalp Sniper V2 -> Telegram package."""

from __future__ import annotations

from binhphap.sniper.detector import (
    SETUP_SCHOOL_MAP,
    detect_sniper_setups,
    evaluate_a_plus_sniper_wave,
    fuse_multi_school_signals,
    get_setup_school,
    grade_sniper_signal,
    select_a_plus_sniper_wave,
    select_top_sniper_wave,
)
from binhphap.sniper.formatter import (
    format_sniper_abstention_digest,
    format_sniper_telegram_message,
)
from binhphap.sniper.hot_universe import (
    DynamicHotMoneyTracker,
    HotCoinCandidate,
    select_hot_money_candidates,
)
from binhphap.sniper.models import (
    APlusWaveResult,
    SniperScorecard,
    SniperSetupStats,
    SniperSignal,
    SniperTrackedOutcome,
)
from binhphap.sniper.tracker import SniperHitRateTracker

__all__ = [
    "APlusWaveResult",
    "DynamicHotMoneyTracker",
    "HotCoinCandidate",
    "SETUP_SCHOOL_MAP",
    "SniperHitRateTracker",
    "SniperScorecard",
    "SniperSetupStats",
    "SniperSignal",
    "SniperTrackedOutcome",
    "detect_sniper_setups",
    "evaluate_a_plus_sniper_wave",
    "format_sniper_abstention_digest",
    "format_sniper_telegram_message",
    "fuse_multi_school_signals",
    "get_setup_school",
    "grade_sniper_signal",
    "select_a_plus_sniper_wave",
    "select_hot_money_candidates",
    "select_top_sniper_wave",
]
