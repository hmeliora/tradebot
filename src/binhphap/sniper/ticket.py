"""Vietnamese manual signals. A reference extension never changes the executable exit."""
from datetime import datetime, timedelta, timezone
from decimal import Decimal

from .fusion import excursions
from .formatter import _SETUP_LABELS

VN = timezone(timedelta(hours=7))
PHASES = {"TREND_UP":"Xu hướng tăng", "TREND_DOWN":"Xu hướng giảm", "RANGE":"Đi ngang",
          "PULLBACK":"Điều chỉnh (Pullback)", "COMPRESSION":"Nén giá", "EXPANSION":"Mở rộng biên độ",
          "TRANSITION":"Chuyển pha", "EXHAUSTION":"Kiệt lực", "EXTREME":"Biến động cực mạnh"}
DIRECTIONS = {"UP":"🟢 Tăng", "DOWN":"🔴 Giảm", "RANGE":"🟡 Đi ngang"}


def extension_possible(plan, ctx, bars, cvd):
    """Technical screen only. Compare with non-overlapping closed windows of the same duration."""
    sign = 1 if plan["side"] == "LONG" else -1
    direction = "UP" if sign == 1 else "DOWN"
    if (plan["tp2"] <= 0 or sign*(plan["tp2"]-plan["tp1"]) <= 0
            or ctx.get("traps") or ctx.get("momentum") != "ACCELERATING"
            or any(ctx["alignment"].get(tf)!=direction for tf in ("M3","M5","M15","H1"))
            or sign*cvd.get("cvd_60s_usd",0)<=0 or plan["news"]!="CLEAR"):
        return False
    minutes = plan["duration"]//60
    if minutes < 1 or len(bars) < 4 or sign * (bars[-1].close - bars[-4].close) <= 0:
        return False
    required = sign*(plan["tp2"]/plan["entry_estimate"]-1)
    hits, n = excursions(bars, minutes, sign, required)
    return n >= 5 and hits*2 >= n


def ticket(plan, at):
    info = plan["display"]
    long = plan["side"]=="LONG"
    direction = "UP" if long else "DOWN"
    align = info["alignment"]
    trend = all(align.get(tf)==direction for tf in ("H1","M15","M5"))
    label = _SETUP_LABELS.get(plan["setup"],plan["setup"])
    clock = lambda ts: datetime.fromtimestamp(ts,VN).strftime("%H:%M:%S")
    precision = max(2,-Decimal(str(plan["risk_parameters"]["tick_size"])).normalize().as_tuple().exponent)
    def px(k):
        return f"{plan[k]:.{max(precision,-Decimal(str(plan[k])).normalize().as_tuple().exponent)}f}"
    score = f"{plan['score']:.1f}".replace(".",",")
    sep = "━━━━━━━━━━━━━━━━━━"
    lines = [f"🎯 SNIPER PRO · {'🟢' if long else '🔴'} {plan['side']} {plan['symbol']}",
             f"⭐ {score}/100 · {info['grade']} · M{plan['timeframe'][:-1]}",
             f"{'📈' if long else '📉'} {'Thuận xu hướng' if trend else 'Theo tín hiệu ngắn hạn'} · {label}",
             sep, "📌 CÁC MỐC THAM KHẢO", "",
             f"{'🟢' if long else '🔴'} Entry  {px('low')} – {px('high')}",
             f"📍 Giá MEXC lúc quét  {px('current_price')}",
             f"⛔ {'Không mua trên' if long else 'Không bán dưới'}  {px('chase')}", "",
             f"🎯 TP1  {px('tp1')} — Chốt 100%"]
    if plan.get("parent_id"):
        label = {"LOSS":"Bồi khi lỗ","PROFIT":"Bồi khi lãi"}.get(plan.get("add_mode"),"Phiếu bồi")
        lines.insert(1,f"➕ {label} · Entry gốc {plan['parent_entry']:.8g} · Theo dõi riêng")
    if plan.get("opposite"):
        lines.insert(1,"↕ Có phiếu đối hướng · Hai kịch bản độc lập")
    if plan.get("entry_estimate"):
        lines.insert(6,"Giá tham chiếu "+("Ask ≤ " if long else "Bid ≥ ")+px("entry_estimate"))
    members = (plan.get("fusion") or {}).get("members", [])
    if len(members) > 1:
        lines[3:3] = [f"🔥 Đồng thuận {len({m['school'] for m in members})} trường phái"] + [
            f"✅ M{m['timeframe'][:-1]} · {_SETUP_LABELS.get(m['setup'],m['setup'])}" for m in members]
    stop_ctx = plan.get("stop_context") or {}
    if stop_ctx.get("level") is not None:
        flags = (" · Cụm thanh khoản" if stop_ctx["cluster"] else "")+(" · Đã quét" if stop_ctx["sweep"] else "")
        lines.append(f"Đỉnh/đáy MEXC {stop_ctx['level']:.8g} · Đệm SL {stop_ctx['clearance']:.2f} ATR"+flags)
        if stop_ctx["tight"]:
            lines.append("⚠ SL chưa vượt cấu trúc đủ 0,25 ATR")
    if plan["show_tp2"]:
        lines.append(f"🎯 TP2  {px('tp2')} — Chỉ tham khảo, có thể đạt nếu đà tiếp diễn")
    lines += [f"🛑 SL  {px('stop')}", sep, "📊 XU HƯỚNG ĐA KHUNG", ""]
    for tf in ("H1","M15","M5","M3","M1"):
        lines.append(f"{tf}  {DIRECTIONS.get(align.get(tf),'⚪ Chưa rõ')}")
    trends = plan.get("session_trends")
    if trends:
        arrows = {"UP":"↑","DOWN":"↓","RANGE":"↔"}
        lines.append("Bối cảnh 6h · "+" · ".join(
            tf+" "+arrows.get(trends[tf].get("6",{}).get("direction"),"—") for tf in ("M1","M3","M5")))
    btc = {"calm":"🟢 BTC  Chưa ghi nhận sốc giá", "dump_shock":"🔴 BTC  Giảm đột ngột",
           "pump_shock":"🔴 BTC  Tăng đột ngột"}.get(info["btc"],"⚪ BTC  Chưa rõ")
    lines += ["", "🧭 Pha thị trường  "+PHASES.get(info["phase"],"Chưa xác định"), btc,
              "🟢 Tin tức  Chưa có cảnh báo" if plan["news"]=="CLEAR" else (
                  "🟡 Tin tức  Dữ liệu gián đoạn hoặc quá 15 phút" if plan.get("news_fresh") is False else "🟡 Tin tức  Có cảnh báo"),
              sep, "🧠 LÝ DO PHÁT TÍN HIỆU", ""]
    corr = plan.get("correlation") or {}
    if corr.get("peers") or corr.get("btc"):
        lines.append("📐 Tương quan M1 · 60 phút · Phiếu cách nhau ≤ 5 phút")
        lines.extend(item["label"] for item in corr["peers"][:3])
        if corr.get("btc"):
            lines.append(corr["btc"]["label"])
    check = plan.get("target_check")
    if check:
        lines.append(f"📊 Đủ biên độ tới TP1 trong {check['hits']}/{check['windows']} khoảng trước đó")
    if trend:
        lines.append("✅ H1, M15 và M5 đồng thuận "+("tăng" if long else "giảm"))
    lines.append("✅ "+label)
    if (1 if long else -1)*info["cvd"]>0:
        lines.append("✅ CVD 60 giây nghiêng về bên "+("mua" if long else "bán"))
    lines += ["✅ Đủ độ sâu cho khối lượng tham chiếu", f"✅ Spread MEXC {info['spread']:.2f} bps",
              f"✅ TP1 ròng {plan['net_rr']:.2f}R · Phí {'giả định' if plan['fee_source']=='MEXC_TAKER_ESTIMATE' else 'theo cặp'} {plan['fee']:.3%}/chiều",
              sep, f"🕐 Phát lúc  {clock(at)} VN", f"⏳ Hết hạn Entry  {clock(plan['expires'])} VN",
              f"⏱ Giữ tối đa  {plan['duration']//60} phút từ khi đạt Entry"]
    check = plan.get("candle_check")
    if check:
        lines.append(f"🕯 {check['label']} · Trừ thêm {check['extra']}đ")
    timing = plan.get("market_timing")
    if timing:
        lines.append(f"📐 Thời hạn động · Biên độ M1 gần đây gấp {timing['speed']:.2f}× mức trước đó")
    return "\n".join(lines)
