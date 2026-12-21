"""3-second mobile Telegram formatter for Manual M1/M3/M5 Scalp Sniper V2 alerts."""

from __future__ import annotations

from typing import Optional

from binhphap.sniper.models import APlusWaveResult, SniperScorecard, SniperSignal

_SETUP_LABELS = {
    "SWING_RETEST": "Kiểm định lại swing",
    "BTC_RELATIVE_BREAK": "Phá biên so với BTC",
    "EQUAL_LEVEL_FAKEOUT": "Quét đỉnh đáy ngang",
    "VWAP_BAND_REVERSION": "Hồi về VWAP từ biên 2σ",
    "SFP_LIQUIDITY_SWEEP": "Quét Râu & Rút Chân (SFP)",
    "VWAP_EMA9_PULLBACK": "Hồi VWAP / EMA9 Thuận Sóng",
    "MICRO_FLUSH_RECLAIM": "Rũ Thanh Lý & Chiếm Lại (M1)",
    "FUNDING_COUNTDOWN_REBOUND": "Hồi Sau Chốt Funding 8H (07h/15h/23h)",
    "VOLATILITY_SQUEEZE_BREAKOUT": "Phá biên vùng nén",
    "SESSION_ORB_BREAKOUT": "Phá Biên Mở Phiên Âu/Mỹ (ORB M5)",
    "BTC_LEADER_ALT_LAGGARD": "BTC Bứt Phá → Đánh Đuổi Altcoin Trễ Nhịp",
    "CVD_ABSORPTION_REVERSAL": "Cá Mập Hấp Thụ Dòng Tiền Thật (CVD M1)",
    "VWAP_STRUCTURE_BREAKOUT": "Phá Cấu Trúc VWAP + EMA21 (Đầu Sóng 24/7)",
    "MICRO_FLAG": "Phá cờ thuận xu hướng",
    "COMPRESSION_FAKEOUT": "Quét giả biên nén",
    "BREAK_AND_RETEST_FLIP": "Phá Cản & Test Lại Đổi Vai S/R (24/7)",
    "FVG_VWAP_MITIGATION": "Lấp Khoảng Trống FVG Hội Tụ VWAP (ICT)",
    "VALUE_AREA_FAILED_AUCTION": "Phá Giả Biên Volume Profile VAH/VAL → POC",
    "OI_TRAPPED_SQUEEZE_CASCADE": "Bẫy Đòn Bẩy ΔOI & Ép Cắt Lỗ Dây Chuyền",
    "WHALE_WALL_BOUNCE": "Nảy Tường Sổ Lệnh L2 Thật + Cá Mập Bảo Vệ",
    "STAT_BTC_ZSCORE_SNAPBACK": "Đàn Hồi Thống Kê Lệch ±2.4σ So Với BTC",
    "DUAL_RSI_CVD_DIVERGENCE": "Phân Kỳ Kép Giá + RSI(14) + CVD Khớp Thật",
    "NEWS_REACTION_BREAKOUT": "Phản Ứng Tin Tức + Phá Biên M1",
}


def _fmt_px(value: float) -> str:
    """Format price without scientific notation (e.g. PEPE 0.00000912 stays readable for manual MEXC entry)."""
    v = float(value or 0.0)
    av = abs(v)
    if av == 0.0:
        return "0"
    if av < 0.001:
        return f"{v:.8f}".rstrip("0").rstrip(".")
    if av < 1.0:
        return f"{v:.6f}".rstrip("0").rstrip(".")
    return f"{v:g}"


def format_sniper_telegram_message(signal: SniperSignal) -> str:
    """Format an actionable 2-second manual fast-scalp alert (strictly separated from Auto-Bot)."""
    side_tag = "🟢 LONG" if signal.side.upper() == "LONG" else "🔴 SHORT"
    setup_label = _SETUP_LABELS.get(signal.setup_name, signal.setup_name)
    if signal.setup_name == "VOLATILITY_SQUEEZE_BREAKOUT" and signal.timeframe == "5m":
        setup_label = "Nén Lò Xo Bung Sóng (Squeeze M5)"
    sl_sign = "-" if signal.side.upper() == "LONG" else "+"
    tp_sign = "+" if signal.side.upper() == "LONG" else "-"

    tp1_pct = int(getattr(signal, "tp1_close_pct", 70) or 70)
    tp2_pct = max(0, 100 - tp1_pct)
    full_exit = tp1_pct == 100
    tp1_action = "chốt 100%, đóng hết vị thế" if full_exit else f"chốt {tp1_pct}% → Kéo SL hòa vốn"
    tp2_action = "chỉ tham khảo, không giữ lệnh" if full_exit else f"chốt {tp2_pct}%"
    roe1 = float(getattr(signal, "expected_tp1_roe_pct", 0.0) or round(signal.tp1_distance_pct * signal.suggested_leverage, 1))
    roe2 = float(getattr(signal, "expected_tp2_roe_pct", 0.0) or round(signal.tp2_distance_pct * signal.suggested_leverage, 1))
    sl_roe = float(getattr(signal, "expected_sl_roe_pct", 0.0) or round(signal.sl_distance_pct * signal.suggested_leverage, 1))
    schools_cnt = int(getattr(signal, "confluent_schools_count", 1) or 1)
    confluent_list = list(getattr(signal, "confluent_setups", []) or [])
    regime_lbl = str(getattr(signal, "regime_label", "NEUTRAL") or "NEUTRAL").upper()
    if signal.grade == "S" or (signal.confluence_score >= 90.0 and schools_cnt >= 2):
        grade_tag = f" · 💎 SIÊU KÈO S-TIER ({signal.confluence_score:.0f}/100 · {schools_cnt} TRƯỜNG PHÁI CÙNG HÔ)"
    elif signal.confluence_score >= 80.0:
        grade_tag = f" · 🏆 HẠNG A+ ({signal.confluence_score:.0f}/100 · CHUẨN MẠNH)"
    elif signal.confluence_score >= 70.0:
        grade_tag = f" · ⚡ HẠNG A ({signal.confluence_score:.0f}/100 · NHẸ VỐN)"
    elif signal.confluence_score > 0:
        grade_tag = f" · HẠNG {signal.grade} ({signal.confluence_score:.0f}/100)"
    else:
        grade_tag = ""

    lines = [
        f"⚡ [MANUAL SCALP SNIPER · KHÔNG AUTO-BOT]{grade_tag}",
        f"{side_tag} {signal.symbol} | Khung {signal.timeframe.upper()} | Bẩy {signal.suggested_leverage:.0f}x {signal.margin_mode.title()}",
        f"Bài đánh: {setup_label} (Điểm cấu trúc {signal.confidence_score * 100:.0f}/100, không phải xác suất thắng)",
    ]
    if schools_cnt >= 2 and len(confluent_list) >= 2:
        human_fusion = " + ".join(_SETUP_LABELS.get(nm, nm) for nm in confluent_list[:3])
        lines.append(f"💎 Cộng hưởng {schools_cnt} họ trường phái: {human_fusion}")
    lines.extend([
        "",
        f"🎯 Vùng Limit: {_fmt_px(signal.entry_low)} – {_fmt_px(signal.entry_high)}",
        f"🚫 Không đuổi quá: {_fmt_px(signal.max_chase_price)} | ⏳ Hết hạn: {signal.ttl_seconds}s",
        f"🛡 Hard SL: {_fmt_px(signal.stop_loss)} ({sl_sign}{signal.sl_distance_pct:.2f}% · ~-{sl_roe:.0f}% ROE)",
        f"💰 TP1 ({tp1_action}): {_fmt_px(signal.tp1)} ({tp_sign}{signal.tp1_distance_pct:.2f}% · ~+{roe1:.1f}% ROE · {signal.rr_tp1:.2f}R)",
        f"🚀 TP2 ({tp2_action}): {_fmt_px(signal.tp2)} ({tp_sign}{signal.tp2_distance_pct:.2f}%)",
        f"⏱ Time-Exit: Quá {signal.time_exit_minutes} phút đi ngang -> đóng thoát vốn",
        "",
        f"⚖️ Quản trị vốn (Phí theo cấu hình · {signal.margin_mode.title()} · Equity sau SL phải còn trên maintenance):",
        f"  • Rủi ro {signal.risk_pct:.2f}% vốn -> Size ~${signal.suggested_notional_usd:,.0f} (Margin ~${signal.suggested_margin_usd:,.0f})",
    ])
    if signal.cost_bps is not None:
        lines.append(f"  • Chi phí hai chiều ước tính {signal.cost_bps:.2f} bps")
    if signal.mexc_ref_price is not None:
        lines.append(f"  • Giá tham chiếu MEXC: {_fmt_px(signal.mexc_ref_price)}")

    cvd_usd = float(getattr(signal, "cvd_60s_usd", 0.0) or 0.0)
    cvd_buy = float(getattr(signal, "cvd_buy_ratio_60s", 0.5) or 0.5)
    cvd_part = (
        f" · CVD 60s {'+' if cvd_usd >= 0 else '-'}${abs(cvd_usd) / 1000.0:.0f}K (Mua {cvd_buy * 100:.0f}%)"
        if abs(cvd_usd) >= 1000.0
        else ""
    )
    oi_d = getattr(signal, "oi_delta_5m_pct", None)
    oi_part = f" · ΔOI 5m {oi_d:+.2f}%" if oi_d is not None else ""
    pdh_v = getattr(signal, "pdh_price", None)
    pdl_v = getattr(signal, "pdl_price", None)
    lvl_part = f" · PDH {_fmt_px(pdh_v)}/PDL {_fmt_px(pdl_v)}" if (pdh_v and pdl_v) else ""
    regime_part = f" · 🧭 {regime_lbl}" if regime_lbl and regime_lbl != "NEUTRAL" else ""
    lines.append(
        f"📡 Bối cảnh: BTC z={signal.btc_15m_zscore:+.2f} ({signal.btc_shock_state}) · OBI {signal.obi:+.2f}{cvd_part}{oi_part}{lvl_part}{regime_part} · {signal.session_label}"
    )
    if signal.news_status_vi and signal.news_status_vi != "Chưa bật lá chắn tin":
        lines.append(f"📰 Tin tức: {signal.news_status_vi}")
    if signal.ai_verdict:
        note = f" — {signal.ai_note_vi}" if signal.ai_note_vi else ""
        lines.append(f"🤖 AI Phản biện: {signal.ai_verdict}{note}")
    if signal.passed_gates:
        lines.append(f"✅ Đã qua {len(signal.passed_gates)} cửa kiểm định: " + " · ".join(signal.passed_gates[:4]))
    if signal.reasons:
        lines.append("📌 Lý do:")
        for r in signal.reasons[:3]:
            lines.append(f"  - {r}")
    return "\n".join(lines)


def format_sniper_abstention_digest(
    wave: APlusWaveResult,
    scorecard: Optional[SniperScorecard] = None,
) -> str:
    """Format a concise Vietnamese transparency digest when AI chooses NOT to trade."""
    lines = [
        "🛡 [BÁO CÁO KỶ LUẬT SNIPER A+ ONLY]",
        wave.abstention_summary_vi,
    ]
    if scorecard is not None and scorecard.evaluated_count > 0:
        lines.append(
            f"📊 Thành tích thực tế ({scorecard.evaluated_count} kèo đã chấm): "
            f"WinRate tổng {scorecard.overall_win_rate_pct:.1f}% · "
            f"WinRate Hạng A+ {scorecard.a_plus_win_rate_pct:.1f}% · "
            f"Kỳ vọng {scorecard.overall_avg_r:+.2f}R"
        )
        if scorecard.suspended_setups:
            lines.append(
                f"⛔ Bài đánh đang tự khóa (dưới chuẩn thắng): {', '.join(scorecard.suspended_setups)}"
            )
    return "\n".join(lines)
