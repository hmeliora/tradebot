"""Zero-cost public feeds & deterministic + optional-AI news classifier.

Sources (all public, zero paid API key required, zero extra pip dependencies):
1. FairEconomy / ForexFactory weekly JSON (High-Impact USD CPI / FOMC / NFP / PPI).
2. Binance CMS official announcement API (Listing / Delisting / Maintenance).
3. Upbit official notice API (Korean exchange listing / delisting catalyst).
4. Major Crypto RSS feeds (CoinDesk, Cointelegraph, The Block) parsed via stdlib XML.
5. Polymarket public Gamma API (Fed / FOMC implied rate-cut probabilities).

Python 3.9+ compatible. Strict timeout <= 4s, fail-open on every feed.
"""

from __future__ import annotations

import asyncio
import email.utils
import hashlib
import json
import logging
import re
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from typing import Any, Awaitable, Callable, Dict, List, Optional, Tuple

import httpx

from binhphap.intel.models import MacroEvent, NewsItem, PolymarketMacroOdds

logger = logging.getLogger("binhphap.intel.feeds")

FAIRECONOMY_WEEKLY_URL = "https://nfs.faireconomy.media/ff_calendar_thisweek.json"
BINANCE_CMS_LISTING_URL = (
    "https://www.binance.com/bapi/composite/v1/public/cms/article/list/query"
    "?type=1&catalogId=48&pageNo=1&pageSize=12"
)
BINANCE_CMS_DELIST_URL = (
    "https://www.binance.com/bapi/composite/v1/public/cms/article/list/query"
    "?type=1&catalogId=161&pageNo=1&pageSize=10"
)
UPBIT_NOTICE_URL = "https://api-manager.upbit.com/api/v1/notices?page=1&per_page=10&thread_name=general"
BYBIT_ANNOUNCEMENTS_URL = "https://api.bybit.com/v5/announcements/index?locale=en-US&limit=10"
OKX_ANNOUNCEMENTS_URL = "https://www.okx.com/api/v5/support/announcements"
CRYPTOCOMPARE_NEWS_URL = "https://min-api.cryptocompare.com/data/v2/news/?lang=EN"
POLYMARKET_FED_EVENTS_URL = (
    "https://gamma-api.polymarket.com/events?active=true&closed=false&limit=8&tag_slug=fed-rates"
)

RSS_FEEDS: Dict[str, str] = {
    "rss_coindesk": "https://www.coindesk.com/arc/outboundfeeds/rss/",
    "rss_cointelegraph": "https://cointelegraph.com/rss",
    "rss_theblock": "https://www.theblock.co/rss.xml",
    "rss_decrypt": "https://decrypt.co/feed",
    "rss_blockworks": "https://blockworks.co/feed",
    "rss_dlnews": "https://www.dlnews.com/arc/outboundfeeds/rss/",
    "rss_cryptoslate": "https://cryptoslate.com/feed/",
    "rss_thedefiant": "https://thedefiant.io/feed/",
}

HIGH_IMPACT_MACRO_KEYWORDS = (
    "cpi",
    "fomc",
    "federal funds",
    "fed ",
    "powell",
    "non-farm",
    "nonfarm",
    "nfp",
    "ppi",
    "core pce",
    "gdp",
    "unemployment rate",
    "interest rate",
    "payroll",
)

HACK_EXPLOIT_KEYWORDS = (
    "hack",
    "hacked",
    "exploit",
    "exploited",
    "drained",
    "security breach",
    "rug pull",
    "insolvent",
    "bankrupt",
    "bankruptcy",
    "halted withdrawals",
    "suspends withdrawals",
    "depeg",
    "depegged",
    "stolen",
)

DELIST_KEYWORDS = (
    "delist",
    "delisting",
    "will remove",
    "removal of",
    "cease trading",
    "trading termination",
    "notice of removal",
)

LISTING_KEYWORDS = (
    "will list",
    "new listing",
    "adds support for",
    "launches usd",
    "perpetual contract",
    "market support for",
    "krw market",
)

MACRO_SHOCK_KEYWORDS = (
    "emergency rate",
    "sec sues",
    "sec charges",
    "doj charges",
    "indicted",
    "arrested",
    "missile",
    "invasion",
    "sanctions",
    "tariff",
    "tariffs",
    "flash crash",
    "black swan",
    "etf approved",
    "etf rejected",
    "spot etf",
)

TRACKED_TICKERS = (
    "BTC",
    "ETH",
    "SOL",
    "XRP",
    "DOGE",
    "SUI",
    "BNB",
    "AVAX",
    "PEPE",
    "LINK",
    "ADA",
    "ARB",
    "OP",
    "NEAR",
    "APT",
    "WIF",
    "TON",
    "TRX",
    "LTC",
    "BCH",
    "USDT",
    "USDC",
)

_TICKER_NAME_MAP: Dict[str, str] = {
    "bitcoin": "BTC",
    "ethereum": "ETH",
    "solana": "SOL",
    "ripple": "XRP",
    "dogecoin": "DOGE",
    "cardano": "ADA",
    "avalanche": "AVAX",
    "chainlink": "LINK",
    "tether": "USDT",
    "bnb chain": "BNB",
    "bnb smart chain": "BNB",
}

AICaller = Callable[[str], Awaitable[Optional[str]]]


def _make_item_id(source: str, title: str, url: str = "") -> str:
    raw = f"{source}|{title.strip().lower()}|{url.strip().lower()}".encode("utf-8", errors="ignore")
    return hashlib.sha1(raw).hexdigest()[:16]


def _parse_iso_or_rfc_datetime(raw: Any) -> datetime:
    if isinstance(raw, datetime):
        return raw if raw.tzinfo is not None else raw.replace(tzinfo=timezone.utc)
    if isinstance(raw, (int, float)):
        val = float(raw)
        if val > 1e12:
            val = val / 1000.0
        return datetime.fromtimestamp(val, tz=timezone.utc)
    text = str(raw or "").strip()
    if not text:
        return datetime.now(timezone.utc)
    # Exchange support APIs commonly serialize millisecond timestamps as strings.
    # Parse these before ISO/RFC handling so stale notices keep their real age.
    if re.fullmatch(r"\d+(?:\.\d+)?", text):
        val = float(text)
        if val > 1e12:
            val /= 1000.0
        return datetime.fromtimestamp(val, tz=timezone.utc)
    # Try ISO 8601 first (handles FairEconomy '2026-12-19T08:30:00-05:00' and Z suffix)
    try:
        iso_norm = text.replace("Z", "+00:00")
        dt = datetime.fromisoformat(iso_norm)
        return dt.astimezone(timezone.utc) if dt.tzinfo is not None else dt.replace(tzinfo=timezone.utc)
    except ValueError:
        pass
    # Try RFC 2822 (standard RSS pubDate)
    try:
        dt = email.utils.parsedate_to_datetime(text)
        return dt.astimezone(timezone.utc) if dt.tzinfo is not None else dt.replace(tzinfo=timezone.utc)
    except Exception:
        return datetime.now(timezone.utc)


def extract_mentioned_symbols(title: str) -> List[str]:
    """Extract canonical BASE/USDT tickers mentioned in a headline."""
    found: List[str] = []
    upper = title.upper()
    lower = title.lower()

    for ticker in TRACKED_TICKERS:
        # Match standalone token like BTC, (BTC), BTC/USDT, $SOL
        if re.search(rf"(?<![A-Z0-9])\$?{re.escape(ticker)}(?![A-Z0-9])", upper):
            sym = f"{ticker}/USDT"
            if sym not in found:
                found.append(sym)

    for word, ticker in _TICKER_NAME_MAP.items():
        if re.search(rf"\b{re.escape(word)}\b", lower):
            sym = f"{ticker}/USDT"
            if sym not in found:
                found.append(sym)

    return found


_HACK_REGEX = re.compile(
    r"\b(hack|hacked|hacks|hacking|exploit|exploited|exploits|drained|rug\s*pull|insolvent|bankrupt|bankruptcy|depeg|depegged|stolen)\b"
    r"|security\s+breach|halted\s+withdrawals|suspends\s+withdrawals",
    re.IGNORECASE,
)
_HACK_FALSE_POSITIVE_REGEX = re.compile(
    r"\b(hackathon|hackathons|life\s+hack|bug\s+bounty|white[-\s]?hat|mock\s+attack|false\s+alarm)\b",
    re.IGNORECASE,
)
_DELIST_REGEX = re.compile(
    r"\b(delist|delisting|delisted)\b|will\s+remove|removal\s+of|cease\s+trading|trading\s+termination|notice\s+of\s+removal",
    re.IGNORECASE,
)
_LISTING_REGEX = re.compile(
    r"will\s+list|new\s+listing|adds\s+support\s+for|launches\s+usd|perpetual\s+contract|market\s+support\s+for|krw\s+market",
    re.IGNORECASE,
)
_MACRO_SHOCK_REGEX = re.compile(
    r"emergency\s+rate|sec\s+sues|sec\s+charges|doj\s+charges|\b(indicted|arrested|missile|invasion|sanctions|tariff|tariffs)\b"
    r"|flash\s+crash|black\s+swan|etf\s+approved|etf\s+rejected|spot\s+etf",
    re.IGNORECASE,
)
_REGULATORY_REGEX = re.compile(
    r"\b(sec|cftc|doj|regulation|regulatory|lawsuit|sued|ban|banned|banning|crackdown)\b",
    re.IGNORECASE,
)


def classify_headline_deterministic(title: str, source: str = "") -> Tuple[str, float, str]:
    """Fast zero-cost deterministic headline classifier using word-boundary regexes (zero substring false positives)."""
    lower = title.lower()

    if _HACK_REGEX.search(title) and not _HACK_FALSE_POSITIVE_REGEX.search(title):
        return "HACK_EXPLOIT", 9.0, "BEARISH"

    if _DELIST_REGEX.search(title) or source == "binance_cms_delist":
        return "DELIST", 8.5, "BEARISH"

    if _MACRO_SHOCK_REGEX.search(title):
        sentiment = "BULLISH" if "etf approved" in lower else "BEARISH"
        return "MACRO_SHOCK", 8.0, sentiment

    if _LISTING_REGEX.search(title) or (
        source in ("binance_cms", "upbit_notice") and ("list" in lower or "신규 거래지원" in title or "원화" in title)
    ):
        return "LISTING", 7.5, "BULLISH"

    if _REGULATORY_REGEX.search(title):
        return "REGULATORY", 6.5, "BEARISH"

    return "GENERAL", 2.0, "NEUTRAL"


def parse_faireconomy_calendar(payload: Any) -> List[MacroEvent]:
    """Parse FairEconomy / ForexFactory weekly JSON into High-Impact USD MacroEvents."""
    if not isinstance(payload, list):
        return []
    events: List[MacroEvent] = []
    for row in payload:
        if not isinstance(row, dict):
            continue
        currency = str(row.get("country") or row.get("currency") or "").upper().strip()
        impact = str(row.get("impact") or "").strip()
        title = str(row.get("title") or "").strip()
        date_raw = row.get("date")
        if not title or not date_raw:
            continue
        if currency != "USD":
            continue
        is_high = impact.lower() == "high" or any(k in title.lower() for k in HIGH_IMPACT_MACRO_KEYWORDS)
        if not is_high:
            continue
        events.append(
            MacroEvent(
                title=title,
                currency=currency,
                impact="High" if impact.lower() == "high" else "Medium",
                event_time_utc=_parse_iso_or_rfc_datetime(date_raw),
                forecast=str(row.get("forecast") or ""),
                previous=str(row.get("previous") or ""),
                source="faireconomy",
            )
        )
    events.sort(key=lambda e: e.event_time_utc)
    return events


def parse_binance_cms_notices(payload: Any, source_name: str = "binance_cms") -> List[NewsItem]:
    """Parse Binance official public CMS announcement JSON."""
    if not isinstance(payload, dict):
        return []
    data = payload.get("data") or {}
    articles: List[Dict[str, Any]] = []
    if isinstance(data, dict):
        if isinstance(data.get("articles"), list):
            articles.extend(data["articles"])
        for cat in data.get("catalogs") or []:
            if isinstance(cat, dict) and isinstance(cat.get("articles"), list):
                articles.extend(cat["articles"])

    items: List[NewsItem] = []
    for art in articles[:12]:
        if not isinstance(art, dict):
            continue
        title = str(art.get("title") or "").strip()
        if not title:
            continue
        code = str(art.get("code") or "")
        url = f"https://www.binance.com/en/support/announcement/{code}" if code else ""
        pub = _parse_iso_or_rfc_datetime(art.get("releaseDate"))
        cat, sev, sent = classify_headline_deterministic(title, source=source_name)
        items.append(
            NewsItem(
                item_id=_make_item_id(source_name, title, url),
                source=source_name,
                title=title,
                url=url,
                published_at=pub,
                symbols_mentioned=extract_mentioned_symbols(title),
                category=cat,
                severity_score=sev,
                sentiment=sent,
            )
        )
    return items


def parse_upbit_notices(payload: Any) -> List[NewsItem]:
    """Parse Upbit public notice JSON (detects Korean exchange listing/delist catalysts)."""
    if not isinstance(payload, dict):
        return []
    data = payload.get("data") or {}
    rows = data.get("list") if isinstance(data, dict) else []
    if not isinstance(rows, list):
        return []
    items: List[NewsItem] = []
    for row in rows[:10]:
        if not isinstance(row, dict):
            continue
        title = str(row.get("title") or "").strip()
        if not title:
            continue
        nid = row.get("id")
        url = f"https://upbit.com/service_center/notice?id={nid}" if nid else ""
        pub = _parse_iso_or_rfc_datetime(row.get("created_at") or row.get("listed_at"))
        cat, sev, sent = classify_headline_deterministic(title, source="upbit_notice")
        items.append(
            NewsItem(
                item_id=_make_item_id("upbit_notice", title, url),
                source="upbit_notice",
                title=title,
                url=url,
                published_at=pub,
                symbols_mentioned=extract_mentioned_symbols(title),
                category=cat,
                severity_score=sev,
                sentiment=sent,
            )
        )
    return items


def parse_bybit_announcements(payload: Any) -> List[NewsItem]:
    """Parse Bybit V5 public announcements JSON (Listings, Delistings, Maintenance)."""
    if not isinstance(payload, dict):
        return []
    res = payload.get("result") or {}
    rows = res.get("list") if isinstance(res, dict) else []
    if not isinstance(rows, list):
        return []
    items: List[NewsItem] = []
    for row in rows[:10]:
        if not isinstance(row, dict):
            continue
        title = str(row.get("title") or "").strip()
        if not title:
            continue
        url = str(row.get("url") or "").strip()
        pub = _parse_iso_or_rfc_datetime(row.get("publishTime") or row.get("dateTimestamp"))
        cat, sev, sent = classify_headline_deterministic(title, source="bybit_notice")
        items.append(
            NewsItem(
                item_id=_make_item_id("bybit_notice", title, url),
                source="bybit_notice",
                title=title,
                url=url,
                published_at=pub,
                symbols_mentioned=extract_mentioned_symbols(title),
                category=cat,
                severity_score=sev,
                sentiment=sent,
            )
        )
    return items


def parse_okx_announcements(payload: Any) -> List[NewsItem]:
    """Parse OKX V5 public support announcements JSON (supports nested `details` & flat `data` formats)."""
    if not isinstance(payload, dict):
        return []
    raw_data = payload.get("data")
    if not isinstance(raw_data, list):
        return []
    rows: List[Dict[str, Any]] = []
    for entry in raw_data:
        if not isinstance(entry, dict):
            continue
        if isinstance(entry.get("details"), list):
            for det in entry["details"]:
                if isinstance(det, dict):
                    rows.append(det)
        elif entry.get("title"):
            rows.append(entry)

    items: List[NewsItem] = []
    for row in rows[:10]:
        title = str(row.get("title") or "").strip()
        if not title:
            continue
        url = str(row.get("url") or "").strip()
        pub = _parse_iso_or_rfc_datetime(row.get("pTime") or row.get("publishTime"))
        ann_type = str(row.get("annType") or "").lower()
        src = "okx_delist" if "delist" in ann_type else "okx_notice"
        cat, sev, sent = classify_headline_deterministic(title, source=src)
        if "delist" in ann_type and cat == "GENERAL":
            cat, sev, sent = "DELIST", 8.5, "BEARISH"
        items.append(
            NewsItem(
                item_id=_make_item_id("okx_notice", title, url),
                source="okx_notice",
                title=title,
                url=url,
                published_at=pub,
                symbols_mentioned=extract_mentioned_symbols(title),
                category=cat,
                severity_score=sev,
                sentiment=sent,
            )
        )
    return items


def parse_cryptocompare_news(payload: Any) -> List[NewsItem]:
    """Parse CryptoCompare free public aggregated news JSON (30+ crypto newsrooms in 1 call)."""
    if not isinstance(payload, dict):
        return []
    rows = payload.get("Data")
    if not isinstance(rows, list):
        return []
    items: List[NewsItem] = []
    for row in rows[:20]:
        if not isinstance(row, dict):
            continue
        title = str(row.get("title") or "").strip()
        if not title:
            continue
        url = str(row.get("url") or row.get("guid") or "").strip()
        pub_raw = row.get("published_on")
        pub = _parse_iso_or_rfc_datetime(pub_raw)
        outlet = str(row.get("source") or "cryptocompare").lower().strip()
        src_name = f"cc_{outlet[:20]}" if outlet else "cryptocompare"
        cat, sev, sent = classify_headline_deterministic(title, source=src_name)
        items.append(
            NewsItem(
                item_id=_make_item_id("cryptocompare", title, url),
                source=src_name,
                title=title,
                url=url,
                published_at=pub,
                symbols_mentioned=extract_mentioned_symbols(title),
                category=cat,
                severity_score=sev,
                sentiment=sent,
            )
        )
    return items


def parse_rss_xml(xml_text: str, source_name: str) -> List[NewsItem]:
    """Parse standard RSS 2.0 or Atom XML safely using stdlib ElementTree."""
    if not xml_text or not xml_text.strip():
        return []
    try:
        root = ET.fromstring(xml_text.strip())
    except ET.ParseError:
        return []

    items: List[NewsItem] = []
    # RSS 2.0 <item> or Atom <entry>
    nodes = root.findall(".//item")
    if not nodes:
        nodes = root.findall(".//{http://www.w3.org/2005/Atom}entry")

    for node in nodes[:12]:
        title_el = node.find("title")
        if title_el is None:
            title_el = node.find("{http://www.w3.org/2005/Atom}title")
        title = (title_el.text or "").strip() if title_el is not None else ""
        if not title:
            continue

        link_el = node.find("link")
        if link_el is None:
            link_el = node.find("{http://www.w3.org/2005/Atom}link")
        url = ""
        if link_el is not None:
            url = (link_el.text or link_el.attrib.get("href") or "").strip()

        pub_el = node.find("pubDate")
        if pub_el is None:
            pub_el = node.find("{http://www.w3.org/2005/Atom}updated")
        pub = _parse_iso_or_rfc_datetime(pub_el.text if pub_el is not None else None)

        cat, sev, sent = classify_headline_deterministic(title, source=source_name)
        items.append(
            NewsItem(
                item_id=_make_item_id(source_name, title, url),
                source=source_name,
                title=title,
                url=url,
                published_at=pub,
                symbols_mentioned=extract_mentioned_symbols(title),
                category=cat,
                severity_score=sev,
                sentiment=sent,
            )
        )
    return items


def parse_polymarket_events(payload: Any) -> List[PolymarketMacroOdds]:
    """Parse Polymarket public Gamma API events into implied probability snapshots."""
    if not isinstance(payload, list):
        return []
    out: List[PolymarketMacroOdds] = []
    for event in payload[:8]:
        if not isinstance(event, dict):
            continue
        slug = str(event.get("slug") or "")
        for m in (event.get("markets") or [])[:4]:
            if not isinstance(m, dict):
                continue
            question = str(m.get("question") or "").strip()
            if not question:
                continue
            try:
                outcomes_raw = m.get("outcomes", "[]")
                prices_raw = m.get("outcomePrices", "[]")
                outcomes = json.loads(outcomes_raw) if isinstance(outcomes_raw, str) else outcomes_raw
                prices = json.loads(prices_raw) if isinstance(prices_raw, str) else prices_raw
                if not isinstance(outcomes, list) or not isinstance(prices, list) or not prices:
                    continue
                yes_idx = 0
                for idx, label in enumerate(outcomes):
                    if str(label).strip().lower() == "yes":
                        yes_idx = idx
                        break
                prob_pct = max(0.0, min(100.0, float(prices[yes_idx]) * 100.0))
                out.append(
                    PolymarketMacroOdds(
                        event_slug=slug,
                        market_question=question,
                        yes_probability_pct=round(prob_pct, 2),
                    )
                )
            except Exception:
                continue
    return out


def _extract_json_block(text: str) -> Optional[Dict[str, Any]]:
    cleaned = text.strip()
    if not cleaned:
        return None
    # Strip markdown code fences if present
    cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned)
    cleaned = re.sub(r"\s*```$", "", cleaned)
    start = cleaned.find("{")
    end = cleaned.rfind("}")
    if start < 0 or end <= start:
        return None
    try:
        parsed = json.loads(cleaned[start : end + 1])
        return parsed if isinstance(parsed, dict) else None
    except json.JSONDecodeError:
        return None


async def refine_headline_with_ai(item: NewsItem, ai_caller: Optional[AICaller]) -> NewsItem:
    """Optionally ask Gemini/LLM to score severity & write a 1-line Vietnamese alert.

    Only called on unseen high-priority headlines (severity >= 6.0) to conserve API quota.
    Strictly fail-open: returns the deterministic NewsItem untouched if AI is off/errors.
    """
    if ai_caller is None or item.severity_score < 6.0:
        return item

    prompt = (
        "Bạn là chuyên gia quản trị rủi ro tin tức Crypto Futures. "
        "Đọc tiêu đề tin sau và trả về DUY NHẤT 1 JSON hợp lệ (không giải thích ngoài JSON):\n"
        '{"severity": 0..10, "sentiment": "BEARISH"|"BULLISH"|"NEUTRAL", '
        '"category": "HACK_EXPLOIT"|"DELIST"|"LISTING"|"MACRO_SHOCK"|"REGULATORY"|"GENERAL", '
        '"summary_vi": "tóm tắt tối đa 18 từ Tiếng Việt"}\n'
        f"Nguồn: {item.source}\n"
        f"Tiêu đề: {item.title}"
    )
    try:
        raw = await ai_caller(prompt)
        if not raw:
            return item
        parsed = _extract_json_block(raw)
        if not parsed:
            return item
        sev = float(parsed.get("severity", item.severity_score))
        sev = max(0.0, min(10.0, sev))
        sent = str(parsed.get("sentiment", item.sentiment)).upper().strip()
        if sent not in ("BULLISH", "BEARISH", "NEUTRAL"):
            sent = item.sentiment
        cat = str(parsed.get("category", item.category)).upper().strip()
        if cat not in ("HACK_EXPLOIT", "DELIST", "LISTING", "MACRO_SHOCK", "REGULATORY", "GENERAL"):
            cat = item.category
        summary_vi = str(parsed.get("summary_vi") or "").strip()[:180] or None
        return item.model_copy(
            update={
                "severity_score": round(sev, 2),
                "sentiment": sent,
                "category": cat,
                "ai_summary_vi": summary_vi,
                "classified_by": "gemini_ai",
            }
        )
    except Exception as exc:
        logger.debug("AI headline refine fail-open: %s", exc)
        return item


async def fetch_all_public_intel(
    timeout_seconds: float = 4.0,
) -> Tuple[List[MacroEvent], List[NewsItem], List[PolymarketMacroOdds], List[str]]:
    """Fetch all free public intel feeds CONCURRENTLY via asyncio.gather (<= timeout_seconds total)."""
    timeout = httpx.Timeout(timeout_seconds)
    headers = {"User-Agent": "TradeProMax-IntelShield/3.3 (+https://local)"}

    macro_events: List[MacroEvent] = []
    news_items: List[NewsItem] = []
    poly_odds: List[PolymarketMacroOdds] = []
    sources_ok: List[str] = []

    async with httpx.AsyncClient(timeout=timeout, headers=headers, follow_redirects=True) as client:

        async def _get_macro() -> Tuple[str, List[MacroEvent]]:
            r = await client.get(FAIRECONOMY_WEEKLY_URL)
            if r.status_code == 200:
                return "faireconomy_calendar", parse_faireconomy_calendar(r.json())
            return "", []

        async def _get_binance(src_key: str, url: str) -> Tuple[str, List[NewsItem]]:
            r = await client.get(url)
            if r.status_code == 200:
                return src_key, parse_binance_cms_notices(r.json(), source_name=src_key)
            return "", []

        async def _get_upbit() -> Tuple[str, List[NewsItem]]:
            r = await client.get(UPBIT_NOTICE_URL)
            if r.status_code == 200:
                return "upbit_notice", parse_upbit_notices(r.json())
            return "", []

        async def _get_bybit() -> Tuple[str, List[NewsItem]]:
            r = await client.get(BYBIT_ANNOUNCEMENTS_URL)
            if r.status_code == 200:
                return "bybit_notice", parse_bybit_announcements(r.json())
            return "", []

        async def _get_okx() -> Tuple[str, List[NewsItem]]:
            r = await client.get(OKX_ANNOUNCEMENTS_URL)
            if r.status_code == 200:
                return "okx_notice", parse_okx_announcements(r.json())
            return "", []

        async def _get_cryptocompare() -> Tuple[str, List[NewsItem]]:
            r = await client.get(CRYPTOCOMPARE_NEWS_URL)
            if r.status_code == 200:
                return "cryptocompare_agg", parse_cryptocompare_news(r.json())
            return "", []

        async def _get_rss(src_key: str, url: str) -> Tuple[str, List[NewsItem]]:
            r = await client.get(url)
            if r.status_code == 200 and r.text:
                return src_key, parse_rss_xml(r.text, source_name=src_key)
            return "", []

        async def _get_poly() -> Tuple[str, List[PolymarketMacroOdds]]:
            r = await client.get(POLYMARKET_FED_EVENTS_URL)
            if r.status_code == 200:
                return "polymarket_gamma", parse_polymarket_events(r.json())
            return "", []

        tasks = [
            _get_macro(),
            _get_binance("binance_cms", BINANCE_CMS_LISTING_URL),
            _get_binance("binance_cms_delist", BINANCE_CMS_DELIST_URL),
            _get_upbit(),
            _get_bybit(),
            _get_okx(),
            _get_cryptocompare(),
            _get_poly(),
            *[_get_rss(src_key, url) for src_key, url in RSS_FEEDS.items()],
        ]
        results = await asyncio.gather(*tasks, return_exceptions=True)

        # Unpack results safely (fail-open per source)
        if not isinstance(results[0], BaseException):
            src, evs = results[0]
            if src:
                macro_events = evs
                sources_ok.append(src)
        for idx in (1, 2, 3, 4, 5, 6):
            res = results[idx]
            if not isinstance(res, BaseException):
                src, items = res
                if src:
                    news_items.extend(items)
                    sources_ok.append(src)
        if not isinstance(results[7], BaseException):
            src, odds = results[7]
            if src:
                poly_odds = odds
                sources_ok.append(src)
        for res in results[8:]:
            if not isinstance(res, BaseException):
                src, items = res
                if src:
                    news_items.extend(items)
                    sources_ok.append(src)

    return macro_events, news_items, poly_odds, sources_ok
