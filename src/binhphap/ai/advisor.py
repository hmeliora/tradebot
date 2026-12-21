"""Optional fail-safe AI Advisor with Gemini multi-key auto-rotation on 429/403/5xx."""

from __future__ import annotations

import asyncio
from email.utils import parsedate_to_datetime
import hashlib
import json
import logging
import re
import time
from typing import Dict, List, Optional, Set, Tuple

import httpx

from binhphap.config.settings import EnvSettings, mask_secret
from binhphap.core.domain import BacktestComparisonReport, TradeTicket

logger = logging.getLogger("binhphap.ai")

GROQ_BASE_URL = "https://api.groq.com/openai/v1"
DEFAULT_GROQ_MODEL = "openai/gpt-oss-120b"
FALLBACK_GROQ_MODEL = "openai/gpt-oss-20b"
DEFAULT_GEMINI_MODEL = "gemini-2.5-flash"

# Officially deprecated/retired Groq models -> auto-upgraded transparently so old .env files never hit 404
RETIRED_GROQ_MODELS = {
    "llama-3.3-70b-versatile",
    "llama-3.1-8b-instant",
    "llama3-70b-8192",
    "llama3-8b-8192",
    "llama3-groq-70b-8192-tool-use-preview",
    "llama3-groq-8b-8192-tool-use-preview",
    "llama-3.2-90b-vision-preview",
    "llama-3.2-11b-vision-preview",
    "mixtral-8x7b-32768",
    "gemma2-9b-it",
    "gemma-7b-it",
}

GROQ_PREFERRED_CHAT_MODELS = (
    "openai/gpt-oss-120b",
    "openai/gpt-oss-20b",
    "qwen/qwen3-32b",
    "meta-llama/llama-4-maverick-17b-128e-instruct",
    "meta-llama/llama-4-scout-17b-16e-instruct",
    "moonshotai/kimi-k2-instruct",
    "deepseek-r1-distill-llama-70b",
)

_GROQ_NON_CHAT_TOKENS = (
    "whisper",
    "tts",
    "orpheus",
    "playai",
    "guard",
    "safeguard",
    "safety",
    "moderation",
    "embed",
    "rerank",
    "audio",
    "speech",
    "transcrib",
    "allam",
)


def _is_usable_groq_chat_model(model_id: str) -> bool:
    low = (model_id or "").strip().lower()
    if not low:
        return False
    return not any(tok in low for tok in _GROQ_NON_CHAT_TOKENS)


def _rank_groq_chat_model(model_id: str) -> Tuple[int, str]:
    low = (model_id or "").strip().lower()
    for idx, pref in enumerate(GROQ_PREFERRED_CHAT_MODELS):
        if low == pref:
            return (idx, low)
    if "gpt-oss-120b" in low:
        return (10, low)
    if "gpt-oss" in low:
        return (11, low)
    if "qwen" in low:
        return (12, low)
    if "llama-4" in low:
        return (13, low)
    if "kimi" in low:
        return (14, low)
    if "llama-3" in low or "llama3" in low:
        return (15, low)
    if "deepseek" in low:
        return (16, low)
    if "compound" in low:
        return (50, low)
    return (25, low)


def _is_groq_reasoning_model(model_name: str) -> bool:
    low = (model_name or "").strip().lower()
    return any(tok in low for tok in ("gpt-oss", "qwen3", "qwen-3", "deepseek-r1", "reasoning"))


def _strip_thinking_tags(text: str) -> str:
    cleaned = re.sub(r"<think>.*?</think>", "", text or "", flags=re.IGNORECASE | re.DOTALL)
    return cleaned.strip()


def _is_groq_model_unavailable(status_code: int, body_text: str) -> bool:
    if status_code == 404:
        return True
    if status_code == 400:
        low = (body_text or "").lower()
        return any(
            tok in low
            for tok in (
                "decommission",
                "does not exist",
                "not found",
                "do not have access",
                "model_not_found",
                "no longer supported",
            )
        )
    return False


def _extract_short_api_error(body_text: str) -> str:
    """Extract concise human-readable provider error message without ever leaking secrets."""
    raw = (body_text or "").strip()
    if not raw:
        return ""
    msg = raw
    try:
        parsed = json.loads(raw)
        if isinstance(parsed, dict):
            err = parsed.get("error")
            if isinstance(err, dict) and err.get("message"):
                msg = str(err["message"])
            elif parsed.get("message"):
                msg = str(parsed["message"])
    except Exception:
        pass
    # Scrub any accidental key fragments
    msg = re.sub(r"(?:gsk_|AIza)[A-Za-z0-9_\-]{8,}", "••••", msg)
    msg = re.sub(r"\s+", " ", msg).strip()
    return msg[:140]


def _detect_key_provider(raw_key: str, configured_provider: str) -> str:
    """Detect whether an API key belongs to Groq (`gsk_...`) or Gemini (`AIza...`)."""
    k = raw_key.strip()
    if k.startswith("gsk_"):
        return "groq"
    if k.startswith("AIza"):
        return "gemini"
    pref = configured_provider.lower().strip()
    return "gemini" if pref == "auto" else pref


class AIAdvisor:
    """Out-of-band LLM advisor supporting Gemini (auto-rotating key pool), OpenAI-compatible, and local Ollama."""

    def __init__(self, env: EnvSettings) -> None:
        self._env = env
        self._keys: List[str] = []
        self._active_index: int = 0
        self._cooldown_until: Dict[int, float] = {}
        self._status_by_idx: Dict[int, str] = {}
        self._last_error_by_idx: Dict[int, str] = {}
        self._success_count_by_idx: Dict[int, int] = {}
        self._resolved_groq_model: str = ""
        self._discovered_groq_models_cache: Dict[str, Tuple[float, List[str]]] = {}
        self.reload_from_env()

    def reload_from_env(self) -> None:
        """Hot-reload key pool from EnvSettings without dropping existing pool cleanly."""
        keys = self._env.resolved_ai_api_keys
        self._keys = list(keys)
        self._active_index = 0
        self._cooldown_until = {}
        self._status_by_idx = {i: ("ACTIVE" if i == 0 else "READY") for i in range(len(self._keys))}
        self._last_error_by_idx = {}
        self._success_count_by_idx = {i: 0 for i in range(len(self._keys))}
        self._resolved_groq_model = ""
        self._discovered_groq_models_cache = {}

    @property
    def active_model(self) -> str:
        """Return effective active model (auto-upgrading retired Groq IDs for UI display)."""
        provider = self._env.ai_provider.lower().strip()
        active_key_prov = (
            _detect_key_provider(self._keys[self._active_index], provider)
            if self._keys and 0 <= self._active_index < len(self._keys)
            else provider
        )
        if active_key_prov == "groq":
            return self._resolved_groq_model or self._resolve_groq_model()
        if active_key_prov == "gemini":
            return self._resolve_gemini_model()
        return self._env.ai_model

    @property
    def is_available(self) -> bool:
        if not self._env.ai_enabled:
            return False
        provider = self._env.ai_provider.lower().strip()
        if provider == "ollama":
            return True
        return len(self._keys) > 0

    def get_key_pool_status(self) -> List[Dict[str, object]]:
        """Return safe masked status badges for every configured API key (never exposes raw keys)."""
        now = time.monotonic()
        pool: List[Dict[str, object]] = []
        for idx, raw_key in enumerate(self._keys):
            cd_until = self._cooldown_until.get(idx, 0.0)
            rem_sec = max(0, int(round(cd_until - now)))
            st = self._status_by_idx.get(idx, "READY")
            if st in ("COOLDOWN", "INVALID", "ERROR") and rem_sec <= 0:
                st = "ACTIVE" if idx == self._active_index else "READY"
            elif rem_sec > 0 and st not in ("COOLDOWN", "INVALID", "ERROR"):
                st = "COOLDOWN"
            elif idx == self._active_index and rem_sec <= 0:
                st = "ACTIVE"
            pool.append(
                {
                    "index": idx + 1,
                    "provider": _detect_key_provider(raw_key, self._env.ai_provider),
                    "masked": mask_secret(raw_key),
                    "status": st,
                    "cooldown_remaining_seconds": rem_sec,
                    "success_count": self._success_count_by_idx.get(idx, 0),
                    "last_error": self._last_error_by_idx.get(idx, ""),
                }
            )
        return pool

    def _ordered_candidate_indices(self) -> List[int]:
        """Return indices of currently available (non-cooled-down) keys starting from active_index."""
        n = len(self._keys)
        if n == 0:
            return []
        now = time.monotonic()
        ordered = [(self._active_index + offset) % n for offset in range(n)]
        return [idx for idx in ordered if self._cooldown_until.get(idx, 0.0) <= now]

    def _mark_key_success(self, idx: int) -> None:
        self._active_index = idx
        self._cooldown_until.pop(idx, None)
        self._status_by_idx[idx] = "ACTIVE"
        self._last_error_by_idx[idx] = ""
        self._success_count_by_idx[idx] = self._success_count_by_idx.get(idx, 0) + 1
        for other in range(len(self._keys)):
            if other != idx and self._status_by_idx.get(other) == "ACTIVE":
                self._status_by_idx[other] = "READY"

    def _mark_key_failure(self, idx: int, status_code: Optional[int], body_text: str, retry_after: Optional[str]) -> None:
        now = time.monotonic()
        body_low = (body_text or "").lower()
        short_reason = _extract_short_api_error(body_text)
        masked_cur = mask_secret(self._keys[idx]) if idx < len(self._keys) else "••••"

        if status_code in (401, 403):
            cooldown = 86400.0
            self._status_by_idx[idx] = "INVALID"
            self._last_error_by_idx[idx] = f"HTTP {status_code}: {short_reason or 'invalid/revoked or Cloudflare blocked'}"
        elif status_code == 429 or "resource_exhausted" in body_low or "quota" in body_low or "rate_limit" in body_low:
            parsed_ra = 0.0
            if retry_after and retry_after.strip().isdigit():
                parsed_ra = float(int(retry_after.strip()))
            elif retry_after:
                try:
                    parsed_ra = parsedate_to_datetime(retry_after).timestamp()-time.time()
                except (ValueError,TypeError,OverflowError):
                    pass
            is_daily = "limit: 0" in body_low or "per day" in body_low or "daily" in body_low
            cooldown = parsed_ra if parsed_ra > 0.0 else (3600.0 if is_daily else 60.0)
            self._status_by_idx[idx] = "COOLDOWN"
            self._last_error_by_idx[idx] = f"HTTP 429 ({int(cooldown)}s): {short_reason or 'rate/quota limit'}"
        elif status_code in (400, 404):
            cooldown = 10.0
            self._status_by_idx[idx] = "ERROR"
            self._last_error_by_idx[idx] = f"HTTP {status_code}: {short_reason or 'bad request / model not found'}"
        else:
            cooldown = 15.0
            self._status_by_idx[idx] = "ERROR"
            self._last_error_by_idx[idx] = (
                f"HTTP {status_code}: {short_reason or 'server error'}"
                if status_code
                else f"Lỗi kết nối/timeout: {short_reason or 'network error'}"
            )

        self._cooldown_until[idx] = now + cooldown
        n = len(self._keys)
        if n > 1:
            next_idx = (idx + 1) % n
            self._active_index = next_idx
            masked_nxt = mask_secret(self._keys[next_idx])
            logger.warning(
                "AI key #%d (%s) %s -> auto-rotated to key #%d (%s)",
                idx + 1,
                masked_cur,
                self._last_error_by_idx[idx],
                next_idx + 1,
                masked_nxt,
            )
        else:
            logger.warning("AI key #%d (%s) failed: %s", idx + 1, masked_cur, self._last_error_by_idx[idx])

    async def test_connection(self) -> Dict[str, object]:
        """Run a fresh live connectivity & key-rotation smoke test with exact error diagnostics."""
        provider = self._env.ai_provider.lower().strip()
        if not self.is_available:
            return {
                "ok": False,
                "provider": provider,
                "model": self._env.ai_model,
                "active_key_index": None,
                "masked_key": "",
                "reply": "",
                "error": "AI đang tắt hoặc chưa nạp API Key.",
                "key_pool": self.get_key_pool_status(),
            }
        # Clear cached cooldowns & model discovery cache so clicking Test AI ALWAYS probes live
        self._cooldown_until.clear()
        self._last_error_by_idx.clear()
        self._resolved_groq_model = ""
        self._discovered_groq_models_cache.clear()
        reply = await self._call_provider("Reply with exactly two letters: OK", timeout_override=15.0)
        ok = bool(reply)
        active_idx = self._active_index + 1 if self._keys else None
        masked = mask_secret(self._keys[self._active_index]) if self._keys else ""
        active_key_prov = (
            _detect_key_provider(self._keys[self._active_index], provider)
            if self._keys and 0 <= self._active_index < len(self._keys)
            else provider
        )
        if active_key_prov == "groq":
            effective_model = self._resolved_groq_model or self._resolve_groq_model()
        elif active_key_prov == "gemini":
            effective_model = self._resolve_gemini_model()
        else:
            effective_model = self._env.ai_model
        err_details = "; ".join(
            f"#{i + 1}: {msg}" for i, msg in sorted(self._last_error_by_idx.items()) if msg
        )
        return {
            "ok": ok,
            "provider": provider,
            "model": effective_model,
            "active_key_index": active_idx,
            "masked_key": masked,
            "reply": (reply or "")[:120],
            "error": "" if ok else (err_details or "Không gọi được AI (kiểm tra mạng hoặc API Key)."),
            "key_pool": self.get_key_pool_status(),
        }

    async def brief_trade_ticket(self, ticket: TradeTicket) -> Optional[str]:
        """Generate a concise 3-line Vietnamese trade briefing; returns None cleanly on disabled/timeout/error."""
        if not self.is_available:
            return None

        prompt = (
            "Bạn là cố vấn quản trị rủi ro Algo Trading Crypto Futures. "
            "Hãy đọc phiếu lệnh toán học sau và viết ĐÚNG 3 gạch đầu dòng ngắn gọn bằng Tiếng Việt "
            "(1. Điểm mạnh, 2. Rủi ro lớn nhất cần canh, 3. Khuyến nghị bấm tay/bỏ qua). Không bịa thêm số liệu.\n"
            f"- Chiến lược: {ticket.strategy_kind.value}\n"
            f"- Tiêu đề: {ticket.title}\n"
            f"- Cặp coin: {ticket.symbol} | Hướng: {ticket.side.value}\n"
            f"- Entry chính: {ticket.entry_price} | Entry phụ: {ticket.secondary_entry_price}\n"
            f"- Size: ${ticket.notional_usd:.2f} | Đòn bẩy: {ticket.leverage}x\n"
            f"- Stop Loss: {ticket.stop_loss} | Take Profit: {ticket.take_profit}\n"
            f"- Phí vòng ước tính: {ticket.estimated_fee_pct}% | Edge ước tính: {ticket.expected_edge_pct}%\n"
            f"- Payback cycles: {ticket.payback_cycles}\n"
            f"- Gợi ý Semi-Auto: {ticket.semi_auto_manual_hint or 'Không'}\n"
            f"- Kiểm tra phòng thủ: {'; '.join(ticket.defense_summary)}"
        )
        return await self._call_provider(prompt)

    async def review_backtest_comparison(self, report: BacktestComparisonReport) -> Optional[str]:
        """Generate a brief analytical review comparing M15 Trend vs M5 Scalp vs M15 Mean Reversion."""
        if not self.is_available:
            return None

        lines = [
            f"- {r.strategy_kind.value} ({r.timeframe}): Trades={r.metrics.total_trades}, "
            f"WinRate={r.metrics.win_rate_pct}%, NetPnL=${r.metrics.net_pnl_usd:+.2f}, "
            f"PF={r.metrics.profit_factor}, MaxDD={r.metrics.max_drawdown_pct}%, "
            f"Fees=${r.metrics.total_fees_usd:.2f}, FeeDrag={r.metrics.fee_drag_pct}%"
            for r in report.results
        ]
        prompt = (
            "Bạn là Quant Researcher. Hãy nhận xét đúng 3 câu ngắn bằng Tiếng Việt về kết quả backtest đối chứng sau "
            f"cho {report.symbol} trên {report.exchange.upper()}, chỉ rõ chiến lược nào bị phí ăn mòn nhiều nhất "
            "và nên ưu tiên chiến lược nào:\n" + "\n".join(lines)
        )
        return await self._call_provider(prompt)

    @staticmethod
    def _build_quant_local_pulse(snapshot: Dict[str, object]) -> Dict[str, object]:
        """Deterministic 0-API fallback tactical briefing whenever LLM is disabled or rate-limited."""
        btc_z = float(snapshot.get("btc_z_score", 0.0) or 0.0)
        btc_px = float(snapshot.get("btc_price", 0.0) or 0.0)
        news_allow = bool(snapshot.get("news_allow_trade", True))
        news_reason = str(snapshot.get("news_reason_vi", "") or "")
        candidates = snapshot.get("top_candidates") or []
        if not isinstance(candidates, list):
            candidates = []

        if not news_allow:
            stance = "THẬN TRỌNG"
            summary = f"Có cảnh báo tin tức ({news_reason or 'sự kiện vĩ mô/tin nóng'}); entry vẫn mở, chờ nến đóng và xác nhận dòng tiền."
        elif abs(btc_z) >= 2.2:
            stance = "PHÒNG THỦ"
            summary = f"BTC biến động mạnh (z={btc_z:+.2f}, ${btc_px:,.0f}). Tránh bắt đáy/đỉnh ngược sóng, chờ nến đóng ổn định."
        else:
            top_score = float(candidates[0].get("best_score", 0.0)) if candidates else 0.0
            if top_score >= 60.0:
                bias_top = str(candidates[0].get("best_side", "")).upper()
                stance = "CANH MUA" if bias_top == "LONG" else ("CANH BÁN" if bias_top == "SHORT" else "ĐỨNG NGOÀI")
                summary = (
                    f"Thị trường có {len([c for c in candidates if float(c.get('best_score', 0)) >= 50])} cặp tiệm cận chuẩn A+ "
                    f"(dẫn đầu {candidates[0].get('symbol', '')} {top_score:.0f}/100đ). Chờ đủ 6 cửa ải đóng nến."
                )
            else:
                stance = "ĐỨNG NGOÀI"
                summary = (
                    f"BTC đi ngang (z={btc_z:+.2f}, ${btc_px:,.0f}), các cặp đang theo dõi chưa hình thành điểm nổ A+ (≥80đ). "
                    "Tiếp tục quan sát, bảo toàn vốn."
                )

        watch_symbols: List[Dict[str, str]] = []
        for c in candidates[:3]:
            if not isinstance(c, dict) or not c.get("symbol"):
                continue
            sym = str(c["symbol"])
            sc = float(c.get("best_score", 0.0) or 0.0)
            obi = float(c.get("obi", 0.0) or 0.0)
            side_txt = "MUA" if obi >= 0.15 else ("BÁN" if obi <= -0.15 else "THEO DÕI")
            watch_symbols.append(
                {
                    "symbol": sym,
                    "bias": side_txt,
                    "trigger_vi": (
                        f"{c.get('best_setup')} ({sc:.0f}đ)"
                        if sc >= 40.0 and c.get("best_setup")
                        else f"OBI {obi:+.2f} · chờ quét râu/phá biên"
                    ),
                }
            )

        return {
            "source": "quant_local",
            "stance": stance,
            "summary_vi": summary,
            "watch_symbols": watch_symbols,
            "risk_note_vi": news_reason if not news_allow else "Không đuổi giá khi nến chưa đóng; phiếu tay từ 70đ cần xác nhận entry, AI/CrossPaper yêu cầu 80đ.",
        }

    async def run_tactical_market_pulse(self, snapshot: Dict[str, object]) -> Dict[str, object]:
        """Run 1 compact LLM call (every 10 min) summarizing tracked pairs + macro; strictly advisory, never places orders."""
        fallback = self._build_quant_local_pulse(snapshot)
        if not self.is_available:
            return fallback

        candidates = snapshot.get("top_candidates") or []
        cand_lines: List[str] = []
        if isinstance(candidates, list):
            for c in candidates[:6]:
                if not isinstance(c, dict):
                    continue
                tfb = c.get("tf_bias") if isinstance(c.get("tf_bias"), dict) else {}
                cand_lines.append(
                    f"- {c.get('symbol')}: gia=${float(c.get('price', 0) or 0):g}, "
                    f"score={float(c.get('best_score', 0) or 0):.0f}/100, "
                    f"setup={c.get('best_setup') or 'none'}, "
                    f"OBI={float(c.get('obi', 0) or 0):+.2f}, "
                    f"M15={tfb.get('15m', '-')}/M5={tfb.get('5m', '-')}/M1={tfb.get('1m', '-')}"
                )
        arb_top = snapshot.get("top_arb") or []
        arb_txt = ", ".join(
            f"{a.get('symbol')} APR {float(a.get('net_apr_pct', 0) or 0):.1f}%"
            for a in arb_top[:2]
            if isinstance(a, dict)
        ) or "không có"

        prompt = (
            "Bạn là Trưởng bàn Quant Crypto Futures (chỉ đánh chuẩn A+ ≥80đ, tuyệt đối không FOMO). "
            "Dựa vào dữ liệu THẬT dưới đây (không bịa số), hãy trả về DUY NHẤT 1 JSON hợp lệ (không markdown) "
            "với các khóa:\n"
            '{"stance":"CANH MUA|CANH BÁN|ĐỨNG NGOÀI|PHÒNG THỦ",'
            '"summary_vi":"tối đa 2 câu ngắn tiếng Việt giải thích trạng thái thị trường & vì sao chưa/có kèo",'
            '"watch_symbols":[{"symbol":"BTC/USDT","bias":"MUA|BÁN|THEO DÕI","trigger_vi":"điều kiện chờ ngắn <60 ký tự"}],'
            '"risk_note_vi":"1 câu cảnh báo rủi ro ngắn"}\n'
            f"BTC: ${float(snapshot.get('btc_price', 0) or 0):,.1f} | z={float(snapshot.get('btc_z_score', 0) or 0):+.2f} | "
            f"DVOL={snapshot.get('dvol', 'N/A')} | CB_Prem={snapshot.get('cb_premium_bps', 'N/A')}bps | "
            f"Chay60s=${float(snapshot.get('liq_60s_usd', 0) or 0):,.0f}\n"
            f"TinTuc: allow={snapshot.get('news_allow_trade', True)} ({snapshot.get('news_reason_vi', 'Sạch')})\n"
            f"TopArb: {arb_txt}\n"
            f"TopCapDangSoi ({snapshot.get('scanned_count', 0)}/{snapshot.get('configured_symbol_count', '—')}):\n"
            + ("\n".join(cand_lines) if cand_lines else "- Chưa có cặp nào nổi bật")
        )

        raw = await self._call_provider(prompt)
        if not raw:
            return fallback

        try:
            cleaned = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw.strip(), flags=re.IGNORECASE | re.DOTALL)
            m = re.search(r"\{.*\}", cleaned, flags=re.DOTALL)
            parsed = json.loads(m.group(0) if m else cleaned)
            if not isinstance(parsed, dict):
                return fallback

            allowed_stances = {"CANH MUA", "CANH BÁN", "ĐỨNG NGOÀI", "PHÒNG THỦ"}
            raw_stance = str(parsed.get("stance", "")).strip().upper()
            stance = raw_stance if raw_stance in allowed_stances else fallback["stance"]
            summary_vi = str(parsed.get("summary_vi", "")).strip()[:280] or str(fallback["summary_vi"])
            risk_note_vi = str(parsed.get("risk_note_vi", "")).strip()[:180] or str(fallback["risk_note_vi"])

            sym_re = re.compile(r"^[A-Z0-9]{2,12}/USDT$")
            watch_out: List[Dict[str, str]] = []
            raw_watch = parsed.get("watch_symbols")
            if isinstance(raw_watch, list):
                for w in raw_watch[:3]:
                    if not isinstance(w, dict):
                        continue
                    s = str(w.get("symbol", "")).strip().upper().replace("-", "/")
                    if "/" not in s and s.endswith("USDT") and len(s) > 4:
                        s = f"{s[:-4]}/USDT"
                    if not sym_re.match(s):
                        continue
                    b_raw = str(w.get("bias", "THEO DÕI")).strip().upper()
                    bias = b_raw if b_raw in {"MUA", "BÁN", "THEO DÕI"} else "THEO DÕI"
                    trig = str(w.get("trigger_vi", "")).strip()[:85] or "Chờ đóng nến xác nhận"
                    watch_out.append({"symbol": s, "bias": bias, "trigger_vi": trig})

            return {
                "source": "ai_llm",
                "provider": self._env.ai_provider.lower().strip(),
                "stance": stance,
                "summary_vi": summary_vi,
                "watch_symbols": watch_out or fallback["watch_symbols"],
                "risk_note_vi": risk_note_vi,
            }
        except Exception as exc:
            logger.warning("AI pulse JSON parse failed; using quant_local fallback: %s", exc)
            return fallback

    def queue_health(self):
        waits = [max(0,self._cooldown_until.get(i,0)-time.monotonic()) for i in range(len(self._keys))]
        return dict(waiting=getattr(self,"_waiting",0), cooling=sum(t>0 for t in waits),
                    retry_seconds=int(min(waits,default=0)+.999))

    async def _call_provider(self, prompt, timeout_override=None, *, priority=False):
        loop = asyncio.get_running_loop()
        if getattr(self,"_queue_loop",None) is not loop:
            self._queue_loop = loop
            self._condition = asyncio.Condition()
            self._urgent = self._waiting = 0
            self._busy = False
        async with self._condition:
            if self._waiting >= (12 if priority else 8):
                return None
            self._waiting += 1
            self._urgent += int(priority)
            try:
                await self._condition.wait_for(lambda: not self._busy and (priority or not self._urgent))
                self._busy = True
            finally:
                self._waiting -= 1
                self._urgent -= int(priority)
                self._condition.notify_all()
        try:
            return await self._request_provider(prompt,timeout_override)
        finally:
            async with self._condition:
                self._busy = False
                self._condition.notify_all()

    async def _request_provider(self, prompt: str, timeout_override: Optional[float] = None) -> Optional[str]:
        provider = self._env.ai_provider.lower().strip()
        eff_timeout = max(10.0, float(timeout_override or self._env.ai_timeout_seconds))
        timeout = httpx.Timeout(eff_timeout)
        try:
            async with httpx.AsyncClient(timeout=timeout) as client:
                if provider == "auto":
                    return await self._call_auto_pool_with_rotation(client, prompt)
                if provider == "groq":
                    return await self._call_groq_with_rotation(client, prompt)
                if provider == "gemini":
                    return await self._call_gemini_with_rotation(client, prompt)
                if provider == "ollama":
                    return await self._call_ollama(client, prompt)
                return await self._call_openai_compat_with_rotation(client, prompt)
        except Exception as exc:
            logger.warning("AI advisor call failed (fail-safe fallback activated): %s", exc)
            return None

    def _resolve_groq_model(self) -> str:
        if self._resolved_groq_model:
            return self._resolved_groq_model
        raw = (self._env.ai_model or "").strip()
        raw_low = raw.lower()
        if not raw or raw_low.startswith(("gemini", "gpt-")) or raw_low in RETIRED_GROQ_MODELS:
            return DEFAULT_GROQ_MODEL
        return raw

    def _resolve_gemini_model(self) -> str:
        raw = (self._env.ai_model or "").strip()
        raw_low = raw.lower()
        if not raw or raw_low.startswith(
            ("llama", "mixtral", "qwen", "deepseek", "gpt-", "openai/", "meta-llama/", "moonshotai/", "groq/")
        ):
            return DEFAULT_GEMINI_MODEL
        return raw

    @staticmethod
    def _build_groq_payload(
        model_name: str,
        prompt: str,
        use_reasoning_params: bool = True,
    ) -> Dict[str, object]:
        payload: Dict[str, object] = {
            "model": model_name,
            "messages": [{"role": "user", "content": prompt}],
            "temperature": 0.2,
        }
        m_low = (model_name or "").strip().lower()
        if use_reasoning_params and _is_groq_reasoning_model(model_name):
            # Reasoning models share token budget between hidden chain-of-thought and final content
            payload["max_completion_tokens"] = 1024
            if "gpt-oss" in m_low:
                payload["reasoning_effort"] = "low"
        else:
            payload["max_tokens"] = 512
        return payload

    async def _discover_groq_chat_models(
        self,
        client: httpx.AsyncClient,
        base_url: str,
        raw_key: str,
    ) -> Optional[List[str]]:
        """Query GET /openai/v1/models with the user's key to auto-discover live chat models."""
        if not hasattr(client, "get"):
            return None
        key_hash = hashlib.sha256(raw_key.encode("utf-8")).hexdigest()[:16]
        now = time.monotonic()
        cached = self._discovered_groq_models_cache.get(key_hash)
        if cached and (now - cached[0]) < 600.0:
            return list(cached[1])
        try:
            resp = await client.get(
                f"{base_url}/models",
                headers={
                    "Authorization": f"Bearer {raw_key}",
                    "Accept": "application/json",
                    "User-Agent": "TradeProMax/4.0",
                },
            )
            if resp.status_code != 200:
                return None
            payload = resp.json()
            items = payload.get("data") if isinstance(payload, dict) else []
            if not isinstance(items, list):
                return None
            found: List[str] = []
            seen: Set[str] = set()
            for entry in items:
                if not isinstance(entry, dict):
                    continue
                if entry.get("active") is False:
                    continue
                mid = str(entry.get("id", "") or "").strip()
                if not mid or mid in seen or not _is_usable_groq_chat_model(mid):
                    continue
                seen.add(mid)
                found.append(mid)
            found.sort(key=_rank_groq_chat_model)
            self._discovered_groq_models_cache[key_hash] = (now, list(found))
            return found
        except Exception as exc:
            logger.warning("Groq live model discovery failed: %s", exc)
            return None

    async def _call_groq_single_key(self, client: httpx.AsyncClient, idx: int, key: str, prompt: str) -> Optional[str]:
        base_url = (
            self._env.ai_base_url.rstrip("/")
            if (self._env.ai_base_url and "groq.com" in self._env.ai_base_url.lower())
            else GROQ_BASE_URL
        )
        url = f"{base_url}/chat/completions"
        headers = {
            "Authorization": f"Bearer {key}",
            "Content-Type": "application/json",
            "Accept": "application/json",
            "User-Agent": "TradeProMax/4.0",
        }
        primary_model = self._resolve_groq_model()
        models_queue: List[str] = [primary_model]
        if primary_model != FALLBACK_GROQ_MODEL:
            models_queue.append(FALLBACK_GROQ_MODEL)

        tried_models: Set[str] = set()
        discovered_once = False
        attempts = 0
        max_attempts = 5
        last_status: Optional[int] = None
        last_body = ""
        last_ra: Optional[str] = None

        while models_queue and attempts < max_attempts:
            model_name = models_queue.pop(0)
            if not model_name or model_name in tried_models:
                continue
            tried_models.add(model_name)
            attempts += 1
            use_reasoning_params = True

            while True:
                try:
                    resp = await client.post(
                        url,
                        headers=headers,
                        json=self._build_groq_payload(
                            model_name,
                            prompt,
                            use_reasoning_params=use_reasoning_params,
                        ),
                    )
                except Exception as exc:
                    last_status = None
                    last_body = f"{type(exc).__name__}: {exc}"
                    last_ra = None
                    models_queue.clear()
                    break

                if resp.status_code == 200:
                    data = resp.json()
                    choices = data.get("choices") or []
                    raw_content = str(choices[0].get("message", {}).get("content", "") or "") if choices else ""
                    cleaned = _strip_thinking_tags(raw_content)
                    if cleaned:
                        self._resolved_groq_model = model_name
                        self._mark_key_success(idx)
                        return cleaned
                    # Empty output (e.g., reasoning budget exhausted): try next fallback model if available
                    last_status = 200
                    last_body = f"Model {model_name} trả về nội dung rỗng"
                    last_ra = None
                    break

                last_status = resp.status_code
                last_body = resp.text[:400]
                last_ra = resp.headers.get("Retry-After")
                body_low = last_body.lower()

                # Compatibility guard: if a specific model rejects reasoning_effort/max_completion_tokens, retry plain payload once
                if (
                    resp.status_code == 400
                    and use_reasoning_params
                    and ("reasoning_effort" in body_low or "max_completion_tokens" in body_low)
                ):
                    use_reasoning_params = False
                    continue

                # On 401/403 (bad key / Cloudflare block), no point retrying other models on the same key
                if resp.status_code in (401, 403):
                    models_queue.clear()
                    break

                # Model retired / 404 / no access -> live auto-discovery via GET /openai/v1/models
                if _is_groq_model_unavailable(resp.status_code, last_body):
                    if self._resolved_groq_model == model_name:
                        self._resolved_groq_model = ""
                    if not discovered_once:
                        discovered_once = True
                        live_models = await self._discover_groq_chat_models(client, base_url, key)
                        if live_models is not None:
                            fresh = [m for m in live_models if m not in tried_models]
                            if fresh:
                                logger.info(
                                    "Groq model '%s' unavailable (HTTP %d); auto-discovered live models: %s",
                                    model_name,
                                    resp.status_code,
                                    ", ".join(fresh[:4]),
                                )
                                models_queue = fresh[:3]
                                break
                            # Groq responded 200 to /models with ZERO usable chat models for this project/key
                            last_body = (
                                "Key Groq chưa có quyền model chat nào "
                                "(vào console.groq.com/settings/limits -> bật Model Access hoặc tạo key mới)."
                            )
                            models_queue.clear()
                            break
                    # Otherwise keep draining any remaining untried fallback model
                    break

                # On 503 on flagship model, fall back to faster high-quota model once
                if resp.status_code == 503 and models_queue:
                    break

                models_queue.clear()
                break

        self._mark_key_failure(idx, last_status, last_body, last_ra)
        return None

    async def _call_groq_with_rotation(self, client: httpx.AsyncClient, prompt: str) -> Optional[str]:
        candidates = self._ordered_candidate_indices()
        if not candidates:
            return None
        for idx in candidates:
            res = await self._call_groq_single_key(client, idx, self._keys[idx], prompt)
            if res is not None:
                return res
        return None

    async def _call_auto_pool_with_rotation(self, client: httpx.AsyncClient, prompt: str) -> Optional[str]:
        """Smart hybrid pool: automatically routes `gsk_*` keys to Groq and `AIza*` keys to Gemini."""
        candidates = self._ordered_candidate_indices()
        if not candidates:
            return None
        gemini_model = self._resolve_gemini_model()
        gemini_url = f"https://generativelanguage.googleapis.com/v1beta/models/{gemini_model}:generateContent"

        for idx in candidates:
            key = self._keys[idx]
            key_prov = _detect_key_provider(key, "auto")
            if key_prov == "groq":
                res = await self._call_groq_single_key(client, idx, key, prompt)
                if res is not None:
                    return res
                continue

            # Gemini route via x-goog-api-key header
            try:
                resp = await client.post(
                    gemini_url,
                    headers={"x-goog-api-key": key},
                    json={"contents": [{"parts": [{"text": prompt}]}]},
                )
                if resp.status_code == 200:
                    data = resp.json()
                    candidates_json = data.get("candidates") or []
                    self._mark_key_success(idx)
                    if not candidates_json:
                        return None
                    parts = candidates_json[0].get("content", {}).get("parts") or []
                    text = "".join(str(p.get("text", "")) for p in parts).strip()
                    return text or None
                self._mark_key_failure(
                    idx,
                    resp.status_code,
                    resp.text[:300],
                    resp.headers.get("Retry-After"),
                )
            except Exception as exc:
                self._mark_key_failure(idx, None, str(exc), None)
        return None

    async def _call_gemini_with_rotation(self, client: httpx.AsyncClient, prompt: str) -> Optional[str]:
        candidates = self._ordered_candidate_indices()
        if not candidates:
            return None
        model = self._env.ai_model or "gemini-2.5-flash"
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"

        for idx in candidates:
            key = self._keys[idx]
            try:
                # Security: pass API key strictly via header (never query string ?key=...)
                resp = await client.post(
                    url,
                    headers={"x-goog-api-key": key},
                    json={"contents": [{"parts": [{"text": prompt}]}]},
                )
                if resp.status_code == 200:
                    data = resp.json()
                    candidates_json = data.get("candidates") or []
                    if not candidates_json:
                        self._mark_key_success(idx)
                        return None
                    parts = candidates_json[0].get("content", {}).get("parts") or []
                    text = "".join(str(p.get("text", "")) for p in parts).strip()
                    self._mark_key_success(idx)
                    return text or None

                self._mark_key_failure(
                    idx,
                    resp.status_code,
                    resp.text[:300],
                    resp.headers.get("Retry-After"),
                )
            except Exception as exc:
                self._mark_key_failure(idx, None, str(exc), None)
        return None

    async def _call_openai_compat_with_rotation(self, client: httpx.AsyncClient, prompt: str) -> Optional[str]:
        candidates = self._ordered_candidate_indices()
        if not candidates:
            return None
        base_url = (self._env.ai_base_url or "https://api.openai.com/v1").rstrip("/")
        url = f"{base_url}/chat/completions"

        for idx in candidates:
            key = self._keys[idx]
            try:
                resp = await client.post(
                    url,
                    headers={"Authorization": f"Bearer {key}"},
                    json={
                        "model": self._env.ai_model or "gpt-4o-mini",
                        "messages": [{"role": "user", "content": prompt}],
                        "temperature": 0.2,
                        "max_tokens": 280,
                    },
                )
                if resp.status_code == 200:
                    data = resp.json()
                    choices = data.get("choices") or []
                    self._mark_key_success(idx)
                    if not choices:
                        return None
                    return str(choices[0].get("message", {}).get("content", "")).strip() or None

                self._mark_key_failure(
                    idx,
                    resp.status_code,
                    resp.text[:300],
                    resp.headers.get("Retry-After"),
                )
            except Exception as exc:
                self._mark_key_failure(idx, None, str(exc), None)
        return None

    async def _call_ollama(self, client: httpx.AsyncClient, prompt: str) -> Optional[str]:
        base_url = (self._env.ai_base_url or "http://127.0.0.1:11434").rstrip("/")
        resp = await client.post(
            f"{base_url}/api/generate",
            json={
                "model": self._env.ai_model or "llama3.1:8b",
                "prompt": prompt,
                "stream": False,
            },
        )
        resp.raise_for_status()
        return str(resp.json().get("response", "")).strip() or None
