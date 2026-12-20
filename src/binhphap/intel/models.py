"""Pydantic models for the autonomous News, Macro Calendar & Market Event Shield.

Zero API-key required for base feeds; fail-open by design; Python 3.9+ compatible.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import List, Optional

from pydantic import BaseModel, Field


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


class MacroEvent(BaseModel):
    """Scheduled high-impact macroeconomic release (CPI, FOMC, NFP, PPI, Powell, etc.)."""

    title: str
    currency: str = "USD"
    impact: str = "High"  # 'High' | 'Medium' | 'Low'
    event_time_utc: datetime
    forecast: str = ""
    previous: str = ""
    source: str = "faireconomy"


class NewsItem(BaseModel):
    """Normalized breaking crypto news or exchange notice item."""

    item_id: str
    source: str  # 'binance_cms' | 'upbit_notice' | 'rss_coindesk' | 'rss_cointelegraph' | 'rss_theblock'
    title: str
    url: str = ""
    published_at: datetime = Field(default_factory=utc_now)
    symbols_mentioned: List[str] = Field(default_factory=list)
    category: str = "GENERAL"  # 'HACK_EXPLOIT' | 'DELIST' | 'LISTING' | 'MACRO_SHOCK' | 'REGULATORY' | 'GENERAL'
    severity_score: float = Field(default=0.0, ge=0.0, le=10.0)
    sentiment: str = "NEUTRAL"  # 'BULLISH' | 'BEARISH' | 'NEUTRAL'
    ai_summary_vi: Optional[str] = None
    classified_by: str = "rules"  # 'rules' | 'gemini_ai'


class PolymarketMacroOdds(BaseModel):
    """Implied probability snapshot from Polymarket public Gamma API."""

    event_slug: str
    market_question: str
    yes_probability_pct: float = Field(ge=0.0, le=100.0)
    delta_15m_pct: float = 0.0
    shock_alert: bool = False
    updated_at: datetime = Field(default_factory=utc_now)


class NewsShieldDecision(BaseModel):
    """Advisory news and macro context attached to a trade or signal."""

    sniper_level: str = "CLEAR"
    allow_trade: bool = True
    risk_level: str = "CLEAR"  # 'CLEAR' | 'CAUTION' | 'BLACKOUT' | 'CRITICAL_BLOCK'
    size_cap_multiplier: float = Field(default=1.0, ge=0.0, le=1.0)
    block_reasons: List[str] = Field(default_factory=list)
    macro_blackout_active: bool = False
    next_macro_event_title: Optional[str] = None
    minutes_to_next_macro_event: Optional[float] = None
    active_breaking_alerts: List[NewsItem] = Field(default_factory=list)
    summary_line_vi: str = "Tin tức sạch (Không có CPI/FOMC hay tin sốc)"


class AIDevilsAdvocateResult(BaseModel):
    """Result of the optional AI Bull-vs-Bear Debate / Devil's Advocate check on top A+ setups.

    Iron quant rule: AI may ONLY confirm, caution, or REJECT a setup that already
    passed deterministic math gates — it may NEVER override a hard veto or force a trade.
    """

    verdict: str = "APPROVE"  # 'APPROVE' | 'CAUTION' | 'REJECT'
    fatal_flaw_vi: str = ""
    bull_case_vi: str = ""
    bear_case_vi: str = ""
    confidence_adjustment: float = Field(default=0.0, ge=-25.0, le=0.0)
    used_ai: bool = False


class IntelSnapshot(BaseModel):
    """Cached background snapshot of free public news, macro calendar & Polymarket feeds."""

    macro_events: List[MacroEvent] = Field(default_factory=list)
    recent_news: List[NewsItem] = Field(default_factory=list)
    critical_alerts: List[NewsItem] = Field(default_factory=list)
    polymarket_odds: List[PolymarketMacroOdds] = Field(default_factory=list)
    updated_at: Optional[datetime] = None
    sources_ok: List[str] = Field(default_factory=list)
