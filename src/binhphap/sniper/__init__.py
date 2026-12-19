"""Zero-interference Manual M1/M3/M5 Scalp Sniper V2 -> Telegram package."""

from __future__ import annotations

from binhphap.sniper.detector import (
    detect_sniper_setups,
    evaluate_a_plus_sniper_wave,
    grade_sniper_signal,
    select_a_plus_sniper_wave,
    select_top_sniper_wave,
)
from binhphap.sniper.formatter import (
    format_sniper_abstention_digest,
    format_sniper_telegram_message,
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
    "SniperHitRateTracker",
    "SniperScorecard",
    "SniperSetupStats",
    "SniperSignal",
    "SniperTrackedOutcome",
    "detect_sniper_setups",
    "evaluate_a_plus_sniper_wave",
    "format_sniper_abstention_digest",
    "format_sniper_telegram_message",
    "grade_sniper_signal",
    "select_a_plus_sniper_wave",
    "select_top_sniper_wave",
]
