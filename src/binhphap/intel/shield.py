"""News, Macro Calendar & AI Devil's Advocate advisory context.

News and macro headlines remain visible to the trader and news-reaction strategy.
They do not lock entries; deterministic setup, price, liquidity, and account risk checks
continue to govern execution.
- Provides an optional AI Devil's Advocate veto on top A+ setups (may ONLY confirm,
  caution, or REJECT — NEVER force a trade or weaken deterministic risk rules).

Python 3.9+ compatible.
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Dict, List, Optional, Tuple

from binhphap.intel.feeds import (
    AICaller,
    _extract_json_block,
    fetch_all_public_intel,
    refine_headline_with_ai,
)
from binhphap.intel.models import (
    AIDevilsAdvocateResult,
    IntelSnapshot,
    MacroEvent,
    NewsItem,
    NewsShieldDecision,
    PolymarketMacroOdds,
)

logger = logging.getLogger("binhphap.intel.shield")


def _normalize_symbol(symbol: str) -> str:
    s = symbol.upper().strip()
    if "/" not in s and s.endswith("USDT") and len(s) > 4:
        return f"{s[:-4]}/USDT"
    return s


def _ensure_utc(dt: datetime) -> datetime:
    return dt.astimezone(timezone.utc) if dt.tzinfo is not None else dt.replace(tzinfo=timezone.utc)


def format_critical_news_telegram_alert(item: NewsItem) -> str:
    """Format an urgent breaking-news / exchange notice alert for Telegram."""
    cat_labels = {
        "HACK_EXPLOIT": "🚨 CẢNH BÁO ĐỎ: HACK / EXPLOIT / DEPEG",
        "DELIST": "⛔ CẢNH BÁO ĐỎ: SÀN HỦY NIÊM YẾT (DELIST)",
        "LISTING": "🚀 TIN NÓNG: NIÊM YẾT SÀN LỚN (LISTING)",
        "MACRO_SHOCK": "⚡ BÃO VĨ MÔ / TIN SỐC THỊ TRƯỜNG",
        "REGULATORY": "⚖️ TIN PHÁP LÝ / SEC",
    }
    header = cat_labels.get(item.category, "📰 TIN NÓNG THỊ TRƯỜNG")
    coins = ", ".join(item.symbols_mentioned) if item.symbols_mentioned else "TOÀN THỊ TRƯỜNG"
    lines = [
        header,
        f"Mức độ: {item.severity_score:.1f}/10 | Hướng: {item.sentiment} | Coin: {coins}",
        f"Nguồn: {item.source}",
        f"Tiêu đề: {item.title}",
    ]
    if item.ai_summary_vi:
        lines.append(f"🤖 AI tóm tắt: {item.ai_summary_vi}")
    if item.category in ("HACK_EXPLOIT", "DELIST"):
        lines.append("🛡 Hành động tự động: ĐÃ KHÓA kèo LONG / chống bắt dao rơi trên coin liên quan!")
    elif item.category == "LISTING":
        lines.append("🛡 Hành động tự động: ĐÃ KHÓA kèo SHORT ngược sóng niêm yết!")
    elif item.category == "MACRO_SHOCK":
        lines.append("🛡 Hành động tự động: CẨN TRỌNG BÃO BIẾN ĐỘNG — hạn chế đòn bẩy cao!")
    if item.url:
        lines.append(f"🔗 {item.url}")
    return "\n".join(lines)


class NewsMacroShield:
    """Stateful background cache for advisory News, Macro & Polymarket context."""

    def __init__(
        self,
        max_cached_news: int = 80,
        critical_severity_threshold: float = 8.0,
        polymarket_shock_delta_pct: float = 10.0,
    ) -> None:
        self.max_cached_news = max(20, max_cached_news)
        self.critical_severity_threshold = critical_severity_threshold
        self.polymarket_shock_delta_pct = polymarket_shock_delta_pct

        self._macro_events: List[MacroEvent] = []
        self._news_by_id: Dict[str, NewsItem] = {}
        self._seen_alert_ids: List[str] = []
        self._poly_prev_prob: Dict[str, float] = {}
        self._poly_odds: List[PolymarketMacroOdds] = []
        self._sources_ok: List[str] = []
        self._updated_at: Optional[datetime] = None

    def ingest_data(
        self,
        macro_events: Optional[List[MacroEvent]] = None,
        news_items: Optional[List[NewsItem]] = None,
        polymarket_odds: Optional[List[PolymarketMacroOdds]] = None,
        sources_ok: Optional[List[str]] = None,
        now: Optional[datetime] = None,
    ) -> List[NewsItem]:
        """Synchronously update internal cache (used by both refresh() and deterministic tests).

        Returns brand-new critical NewsItems (severity >= critical_severity_threshold)
        that have not been emitted before.
        """
        ts = _ensure_utc(now) if now is not None else datetime.now(timezone.utc)
        if macro_events is not None:
            self._macro_events = sorted(macro_events, key=lambda e: _ensure_utc(e.event_time_utc))

        new_critical: List[NewsItem] = []
        if news_items:
            for item in news_items:
                is_new = item.item_id not in self._news_by_id
                self._news_by_id[item.item_id] = item
                age_sec = (ts - _ensure_utc(item.published_at)).total_seconds()
                # Ignore stale historical articles (> 6h old) from triggering breaking Telegram blasts
                is_fresh = -600.0 <= age_sec <= (6 * 3600.0)
                # Routine DELIST/LISTING notices for unrelated micro-cap coins (no tracked coin matched) must NOT spam Telegram
                is_relevant_critical = (
                    item.category not in ("DELIST", "LISTING")
                    or bool(item.symbols_mentioned)
                )
                if (
                    is_new
                    and is_fresh
                    and is_relevant_critical
                    and item.severity_score >= self.critical_severity_threshold
                    and item.item_id not in self._seen_alert_ids
                ):
                    self._seen_alert_ids.append(item.item_id)
                    new_critical.append(item)

            # Prune cache to newest N items
            ordered = sorted(
                self._news_by_id.values(),
                key=lambda x: _ensure_utc(x.published_at),
                reverse=True,
            )[: self.max_cached_news]
            self._news_by_id = {x.item_id: x for x in ordered}
            if len(self._seen_alert_ids) > 400:
                self._seen_alert_ids = self._seen_alert_ids[-200:]

        if polymarket_odds is not None:
            updated_poly: List[PolymarketMacroOdds] = []
            for pm in polymarket_odds:
                key = f"{pm.event_slug}|{pm.market_question}"
                prev = self._poly_prev_prob.get(key)
                delta = 0.0 if prev is None else round(pm.yes_probability_pct - prev, 2)
                self._poly_prev_prob[key] = pm.yes_probability_pct
                updated_poly.append(
                    pm.model_copy(
                        update={
                            "delta_15m_pct": delta,
                            "shock_alert": abs(delta) >= self.polymarket_shock_delta_pct,
                            "updated_at": ts,
                        }
                    )
                )
            self._poly_odds = updated_poly

        if sources_ok is not None:
            self._sources_ok = list(sources_ok)
        self._updated_at = ts
        return new_critical

    async def refresh(
        self,
        ai_caller: Optional[AICaller] = None,
        timeout_seconds: float = 4.0,
        max_ai_refines_per_cycle: int = 3,
    ) -> Tuple[IntelSnapshot, List[NewsItem]]:
        """Pull all free public feeds, optionally refine unseen high-severity headlines via AI."""
        macro_events, raw_news, poly_odds, sources_ok = await fetch_all_public_intel(
            timeout_seconds=timeout_seconds
        )

        # Refine only brand-new high-priority headlines (severity >= 6.0) to protect AI quota
        refined_news: List[NewsItem] = []
        ai_calls_used = 0
        for item in raw_news:
            if (
                ai_caller is not None
                and item.item_id not in self._news_by_id
                and item.severity_score >= 6.0
                and ai_calls_used < max_ai_refines_per_cycle
            ):
                item = await refine_headline_with_ai(item, ai_caller)
                ai_calls_used += 1
            refined_news.append(item)

        new_critical = self.ingest_data(
            macro_events=macro_events if "faireconomy_calendar" in sources_ok else None,
            news_items=refined_news,
            polymarket_odds=poly_odds if "polymarket_gamma" in sources_ok else None,
            sources_ok=sources_ok,
        )
        return self.snapshot(), new_critical

    def snapshot(self) -> IntelSnapshot:
        ordered_news = sorted(
            self._news_by_id.values(),
            key=lambda x: _ensure_utc(x.published_at),
            reverse=True,
        )
        critical = [n for n in ordered_news if n.severity_score >= self.critical_severity_threshold][:10]
        return IntelSnapshot(
            macro_events=list(self._macro_events[:15]),
            recent_news=ordered_news[:25],
            critical_alerts=critical,
            polymarket_odds=list(self._poly_odds[:10]),
            updated_at=self._updated_at,
            sources_ok=list(self._sources_ok),
        )

    def evaluate_trade_safety(
        self,
        symbol: str,
        side: str,
        now: Optional[datetime] = None,
        blackout_before_min: int = 25,
        blackout_after_min: int = 20,
        caution_before_min: int = 60,
        global_shock_ttl_minutes: int = 120,
        coin_shock_ttl_minutes: int = 240,
    ) -> NewsShieldDecision:
        """Collect macro and breaking-news context without blocking or scaling a proposed trade."""
        ts = _ensure_utc(now) if now is not None else datetime.now(timezone.utc)
        norm_sym = _normalize_symbol(symbol)
        norm_side = side.upper().strip()

        allow_trade = True
        risk_level = "CLEAR"
        size_cap = 1.0
        block_reasons: List[str] = []
        macro_blackout = False
        next_event_title: Optional[str] = None
        next_event_mins: Optional[float] = None
        active_alerts: List[NewsItem] = []

        # 1. Macro Economic Calendar Blackout Check (CPI / FOMC / NFP / PPI)
        for ev in self._macro_events:
            ev_time = _ensure_utc(ev.event_time_utc)
            diff_min = (ev_time - ts).total_seconds() / 60.0

            # Track nearest upcoming high-impact event
            if diff_min >= -blackout_after_min and (next_event_mins is None or abs(diff_min) < abs(next_event_mins)):
                next_event_title = ev.title
                next_event_mins = round(diff_min, 1)

            if -blackout_after_min <= diff_min <= blackout_before_min:
                macro_blackout = True
                allow_trade = False
                risk_level = "BLACKOUT"
                size_cap = 0.0
                if diff_min >= 0:
                    block_reasons.append(
                        f"Tin Mỹ '{ev.title}' sắp ra sau {diff_min:.0f} phút"
                    )
                else:
                    block_reasons.append(
                        f"Tin Mỹ '{ev.title}' vừa ra cách đây {abs(diff_min):.0f} phút"
                    )
            elif blackout_before_min < diff_min <= caution_before_min and allow_trade:
                risk_level = "CAUTION"
                size_cap = min(size_cap, 0.5)
                block_reasons.append(
                    f"Sắp ra tin Mỹ '{ev.title}' sau {diff_min:.0f} phút -> hạ size 50%"
                )

        # 2. Breaking News & Exchange Notice Shield
        for item in self._news_by_id.values():
            age_min = (ts - _ensure_utc(item.published_at)).total_seconds() / 60.0
            if age_min < -5.0 or age_min > max(global_shock_ttl_minutes, coin_shock_ttl_minutes):
                continue

            mentions_coin = norm_sym in item.symbols_mentioned
            is_global_event = (
                not item.symbols_mentioned
                or "BTC/USDT" in item.symbols_mentioned
                or "USDT/USDT" in item.symbols_mentioned
                or "USDC/USDT" in item.symbols_mentioned
            )

            # Record global critical headlines as visible advisory alerts.
            if (
                item.category in ("HACK_EXPLOIT", "MACRO_SHOCK")
                and is_global_event
                and item.severity_score >= self.critical_severity_threshold
                and age_min <= global_shock_ttl_minutes
            ):
                allow_trade = False
                risk_level = "CRITICAL_BLOCK"
                size_cap = 0.0
                active_alerts.append(item)
                block_reasons.append(
                    f"Tin sốc toàn thị trường ({item.severity_score:.1f}/10): {item.ai_summary_vi or item.title[:70]}"
                )
                continue

            # Keep major global headlines available to the reaction setup even when they are
            # below the critical blocking threshold. News is advisory; M1 price/flow confirms entry.
            elif (
                item.category in ("HACK_EXPLOIT", "MACRO_SHOCK")
                and is_global_event
                and item.severity_score >= 7.0
                and age_min <= global_shock_ttl_minutes
            ):
                active_alerts.append(item)

            # Coin-specific Hack or Delisting
            if mentions_coin and item.category in ("HACK_EXPLOIT", "DELIST") and age_min <= coin_shock_ttl_minutes:
                active_alerts.append(item)
                if norm_side == "LONG" or item.category == "DELIST":
                    allow_trade = False
                    risk_level = "CRITICAL_BLOCK"
                    size_cap = 0.0
                    block_reasons.append(
                        f"Tin {norm_sym} ({item.category}): {item.ai_summary_vi or item.title[:70]}"
                    )
                else:
                    if allow_trade:
                        risk_level = "CAUTION"
                        size_cap = min(size_cap, 0.5)
                        block_reasons.append(
                            f"Thận trọng {norm_sym} ({item.category}): {item.ai_summary_vi or item.title[:65]}"
                        )

            # Fresh Listing pump shield -> block SHORTing into a Binance/Upbit listing rocket!
            elif mentions_coin and item.category == "LISTING" and age_min <= global_shock_ttl_minutes:
                active_alerts.append(item)
                if norm_side == "SHORT":
                    allow_trade = False
                    risk_level = "CRITICAL_BLOCK"
                    size_cap = 0.0
                    block_reasons.append(
                        f"Tin niêm yết {norm_sym} ({item.source})"
                    )
                elif allow_trade:
                    risk_level = "CAUTION"
                    size_cap = min(size_cap, 0.7)
                    block_reasons.append(
                        f"Thận trọng {norm_sym} mới có tin niêm yết ({item.source})"
                    )

            # Medium regulatory / coin warning -> caution
            elif mentions_coin and item.severity_score >= 6.5 and age_min <= global_shock_ttl_minutes:
                active_alerts.append(item)
                if allow_trade:
                    risk_level = "CAUTION"
                    size_cap = min(size_cap, 0.6)
                    block_reasons.append(
                        f"Tin chú ý {norm_sym} ({item.severity_score:.1f}/10): {item.ai_summary_vi or item.title[:60]}"
                    )

        # 3. Polymarket sudden macro odds jump -> caution
        for pm in self._poly_odds:
            if pm.shock_alert:
                if allow_trade:
                    risk_level = "CAUTION"
                    size_cap = min(size_cap, 0.65)
                block_reasons.append(
                    f"Polymarket '{pm.market_question[:45]}' giật {pm.delta_15m_pct:+.1f}%"
                )

        # Sniper has its own veto. Keep the advisory API for unrelated consumers.
        sniper_level = "HARD_BLOCK" if not allow_trade else "WARN" if risk_level=="CAUTION" else "CLEAR"
        if any(item.category in ("HACK_EXPLOIT", "DELIST") for item in active_alerts):
            sniper_level = "HARD_BLOCK"
        if not allow_trade:
            allow_trade = True
            risk_level = "CAUTION"
            size_cap = 1.0


        # Build concise 1-line Vietnamese summary for Telegram / Web HUD
        first_reason = block_reasons[0] if block_reasons else "Có cảnh báo tin tức biến động mạnh"
        if risk_level == "CAUTION":
            summary_vi = f"⚠️ THẬN TRỌNG TIN: {first_reason}"
        elif next_event_title and next_event_mins is not None and next_event_mins > 0:
            hrs = next_event_mins / 60.0
            if hrs < 24.0:
                summary_vi = f"✅ Tin sạch · Tin Mỹ kế tiếp: {next_event_title} (còn {hrs:.1f}h)"
            else:
                summary_vi = "✅ Tin tức sạch (Không có CPI/FOMC hay tin sốc)"
        else:
            summary_vi = "✅ Tin tức sạch (Không có CPI/FOMC hay tin sốc)"

        return NewsShieldDecision(
            sniper_level=sniper_level,
            allow_trade=allow_trade,
            risk_level=risk_level,
            size_cap_multiplier=round(size_cap, 3),
            block_reasons=block_reasons,
            macro_blackout_active=macro_blackout,
            next_macro_event_title=next_event_title,
            minutes_to_next_macro_event=next_event_mins,
            active_breaking_alerts=active_alerts[:5],
            summary_line_vi=summary_vi,
        )


async def run_ai_devils_advocate(
    symbol: str,
    side: str,
    setup_name: str,
    timeframe: str,
    confluence_score: float,
    sl_distance_pct: float,
    rr_tp2: float,
    btc_zscore: float,
    obi: float,
    news_summary_vi: str,
    reasons: List[str],
    ai_caller: Optional[AICaller],
) -> AIDevilsAdvocateResult:
    """Ask Gemini to play Devil's Advocate on top A+ setups only.

    Iron rule: AI can ONLY return APPROVE (0 adj), CAUTION (-6 pts), or REJECT (-25 pts).
    If AI is disabled/timed out/malformed, fails open with APPROVE (used_ai=False) so
    pure deterministic A+ math stays uninterrupted.
    """
    if ai_caller is None:
        return AIDevilsAdvocateResult(verdict="APPROVE", used_ai=False)

    prompt = (
        "Bạn là Hội đồng Tranh luận 2 phe (Bull vs Bear Debate) kiêm Giám đốc Rủi ro quỹ Crypto Futures.\n"
        "Nguyên tắc sắt: Thà bỏ lỡ kèo còn hơn thua tiền! Hãy phản biện kèo A+ dưới đây trong 1 lượt:\n"
        "1) Phe Ủng Hộ nêu 1 điểm mạnh nhất (tối đa 14 từ).\n"
        "2) Phe Phản Biện nêu 1 cái bẫy chết người lớn nhất (tối đa 14 từ).\n"
        "3) Giám đốc Rủi ro chốt: APPROVE (vào được) | CAUTION (có gợn rủi ro) | REJECT (chặn ngay).\n"
        "Trả về DUY NHẤT 1 JSON hợp lệ:\n"
        '{"verdict": "APPROVE"|"CAUTION"|"REJECT", "bull_case_vi": "...", "bear_case_vi": "...", "fatal_flaw_vi": "kết luận tối đa 18 từ"}\n'
        f"- Cặp: {symbol} | Hướng: {side} | Khung: {timeframe} | Setup: {setup_name}\n"
        f"- Điểm hội tụ toán học: {confluence_score:.1f}/100 | SL: {sl_distance_pct:.2f}% | Lợi nhuận mục tiêu theo tỷ trọng chốt thực: {rr_tp2:.2f}R (không dùng TP2 tham khảo)\n"
        f"- BTC 15m Z-score: {btc_zscore:+.2f} | Sổ lệnh OBI: {obi:+.2f}\n"
        f"- Trạng thái tin tức: {news_summary_vi}\n"
        f"- Lý do vào lệnh: {'; '.join(reasons[:4])}"
    )
    try:
        raw = await ai_caller(prompt)
        if not raw:
            return AIDevilsAdvocateResult(verdict="APPROVE", used_ai=False)
        parsed = _extract_json_block(raw)
        if not parsed:
            return AIDevilsAdvocateResult(verdict="APPROVE", used_ai=False)

        verdict = str(parsed.get("verdict", "APPROVE")).upper().strip()
        if verdict not in ("APPROVE", "CAUTION", "REJECT"):
            verdict = "APPROVE"
        bull_vi = str(parsed.get("bull_case_vi") or "").strip()[:120]
        bear_vi = str(parsed.get("bear_case_vi") or "").strip()[:120]
        note = str(parsed.get("fatal_flaw_vi") or "").strip()[:180]
        if not note and (bull_vi or bear_vi):
            note = f"Ủng hộ: {bull_vi} | Bẫy: {bear_vi}"[:180]
        adj = 0.0 if verdict == "APPROVE" else (-6.0 if verdict == "CAUTION" else -25.0)
        return AIDevilsAdvocateResult(
            verdict=verdict,
            fatal_flaw_vi=note,
            bull_case_vi=bull_vi,
            bear_case_vi=bear_vi,
            confidence_adjustment=adj,
            used_ai=True,
        )
    except Exception as exc:
        logger.debug("AI Devil's Advocate fail-open: %s", exc)
        return AIDevilsAdvocateResult(verdict="APPROVE", used_ai=False)
