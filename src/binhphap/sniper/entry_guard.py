"""Fail-closed, read-only pre-publication checks. Never submits exchange orders."""
from datetime import datetime, timezone
import math
from typing import Optional

from binhphap.core.domain import OrderBookSnapshot
from binhphap.core.enums import MarketType, OrderSide
from binhphap.defenses.orderbook_vwap import estimate_vwap_execution
from binhphap.sniper.models import SniperSignal


def executable_reward(signal: SniperSignal) -> float:
    return signal.rr_tp1 if signal.tp1_close_pct == 100 else (
        signal.tp1_close_pct / 100.0 * signal.rr_tp1
        + (1.0 - signal.tp1_close_pct / 100.0) * signal.rr_tp2
    )


def check_entry(signal: SniperSignal, book: Optional[OrderBookSnapshot],
                taker_fee: float, now: Optional[datetime] = None, *, min_leverage: int = 1,
                maintenance_margin_rate: float = 0.005) -> dict:
    now = now or datetime.now(timezone.utc)
    now = now.replace(tzinfo=timezone.utc) if now.tzinfo is None else now
    created = signal.created_at
    created = created.replace(tzinfo=timezone.utc) if created.tzinfo is None else created
    result = {"allowed": False, "checked_at": now.isoformat(), "status": "BLOCKED"}

    def reject(reason):
        return {**result, "reason": reason}

    remaining = signal.ttl_seconds - (now - created).total_seconds()
    if remaining <= 5 or remaining > signal.ttl_seconds:
        return reject("Tín hiệu hết hạn, gần hết hạn hoặc có thời gian không hợp lệ")
    if signal.grade == "REJECTED" or signal.ai_verdict == "REJECT":
        return reject("Tín hiệu đã bị bộ lọc từ chối")
    if not book or not signal.exchange or book.exchange != signal.exchange or book.symbol != signal.symbol or book.market_type != MarketType.FUTURES:
        return reject("Thiếu sổ lệnh đúng sàn và đúng hợp đồng")
    if not book.timestamp_verified:
        return reject("Thiếu thời gian sổ lệnh từ sàn")
    captured = book.timestamp
    captured = captured.replace(tzinfo=timezone.utc) if captured.tzinfo is None else captured
    if not 0 <= (now - captured).total_seconds() <= 3:
        return reject("Sổ lệnh quá 3 giây hoặc timestamp không hợp lệ")
    values = [signal.entry_low, signal.entry_high, signal.stop_loss, signal.tp1,
              signal.max_chase_price, signal.suggested_notional_usd, taker_fee]
    if (not all(math.isfinite(v) for v in values) or signal.suggested_notional_usd <= 0
            or taker_fee < 0 or not math.isfinite(maintenance_margin_rate)
            or not 0 <= maintenance_margin_rate < 1):
        return reject("Size, phí hoặc giá không hợp lệ")
    if not book.bids or not book.asks:
        return reject("Sổ lệnh rỗng")
    for levels in (book.bids, book.asks):
        if any(not math.isfinite(l.price) or not math.isfinite(l.amount) or l.amount <= 0 for l in levels):
            return reject("Sổ lệnh có mức giá/khối lượng không hợp lệ")
    if any(a.price < b.price for a, b in zip(book.bids, book.bids[1:])) or any(a.price > b.price for a, b in zip(book.asks, book.asks[1:])):
        return reject("Sổ lệnh không đúng thứ tự")
    if book.best_bid >= book.best_ask:
        return reject("Sổ lệnh bị giao chéo")
    long = signal.side == "LONG"
    if signal.side not in ("LONG", "SHORT"):
        return reject("Hướng lệnh không hợp lệ")
    sign = 1 if long else -1
    invalidation = signal.invalidation_price or signal.stop_loss
    if not math.isfinite(invalidation) or sign * ((book.best_bid if long else book.best_ask) - invalidation) <= 0:
        return reject("Giá đã phá mức vô hiệu hóa cấu trúc setup")
    midpoint = (signal.entry_low + signal.entry_high) / 2
    if signal.entry_low > signal.entry_high or sign * (midpoint - signal.stop_loss) <= 0 or sign * (signal.tp1 - midpoint) <= 0:
        return reject("Entry/TP/SL sai thứ tự")
    if midpoint <= 0:
        return reject("Giá entry không hợp lệ")
    required = 5 * abs(midpoint - signal.stop_loss) / midpoint
    leverage = signal.suggested_leverage
    result.update(min_leverage=1, suggested_leverage=leverage,
                  margin_mode=signal.margin_mode.upper())
    if not math.isfinite(leverage) or leverage < 1:
        return reject("Đòn bẩy không hợp lệ")
    entry = estimate_vwap_execution(book, OrderSide.BUY if long else OrderSide.SELL, signal.suggested_notional_usd)
    exit_est = estimate_vwap_execution(book, OrderSide.SELL if long else OrderSide.BUY, signal.suggested_notional_usd)
    if (not entry.sufficient_depth or not exit_est.sufficient_depth
            or min(entry.filled_notional_usd, exit_est.filled_notional_usd) + 1e-8 < signal.suggested_notional_usd):
        return reject("Không đủ độ sâu sổ lệnh cho size vào/ra")
    if signal.margin_mode.upper() == "CROSS":
        stop_frac = abs(midpoint - signal.stop_loss) / midpoint
        stop_loss_usd = signal.suggested_notional_usd * stop_frac
        exit_notional_at_sl = signal.suggested_notional_usd * (1.0 - sign * stop_frac)
        fees_through_sl_usd = signal.suggested_notional_usd * taker_fee + exit_notional_at_sl * taker_fee
        maintenance_at_sl_usd = exit_notional_at_sl * maintenance_margin_rate
        # Depth impact relative to each touch, using current depth as an exit proxy.
        slippage_usd = (entry.slippage_bps * signal.suggested_notional_usd
                        + exit_est.slippage_bps * exit_notional_at_sl) / 10000
        equity_after_sl_usd = signal.account_equity_usd - stop_loss_usd - fees_through_sl_usd - slippage_usd
        cross_safe = (
            leverage <= 50.0
            and math.isfinite(signal.account_equity_usd)
            and signal.account_equity_usd >= signal.suggested_notional_usd / leverage + signal.suggested_notional_usd * taker_fee
            and equity_after_sl_usd > maintenance_at_sl_usd
        )
        result.update(
            estimated_slippage_usd=round(slippage_usd, 4),
            cross_equity_cushion_ok=cross_safe,
            estimated_equity_after_sl_usd=round(equity_after_sl_usd, 2),
            estimated_maintenance_at_sl_usd=round(maintenance_at_sl_usd, 2),
            estimated_fees_through_sl_usd=round(fees_through_sl_usd, 2),
        )
        if not cross_safe:
            return reject("Cross vượt trần 50× hoặc không đủ equity ước tính để chịu Hard SL và maintenance margin")
    elif 0.85 / leverage < required:
        return reject(f"{leverage:g}× không đạt vùng đệm 5× SL ({required:.2%})")
    price = entry.vwap_price
    touch = book.best_ask if long else book.best_bid
    if not (signal.entry_low <= touch <= signal.entry_high and signal.entry_low <= price <= signal.entry_high):
        return reject("Giá bid/ask hoặc VWAP đã ngoài vùng entry; chờ lại")
    if sign * (price - signal.max_chase_price) > 0:
        return reject("Giá vượt mức cấm đuổi")
    if sign * (price - signal.stop_loss) <= 0 or sign * (signal.tp1 - price) <= 0:
        return reject("Giá đã vượt SL hoặc TP1")
    spread = (book.best_ask - book.best_bid) / book.mid_price * 10000
    reward = sign * (signal.tp1 - price) / price * 10000
    # Conservative round trip: taker fees, spread, observed depth impact, 2 bps latency buffer.
    cost = 2 * taker_fee * 10000 + spread + entry.slippage_bps + exit_est.slippage_bps + 2
    result.update({"entry_vwap": price, "spread_bps": round(spread, 2),
                   "cost_bps": round(cost, 2), "reward_bps": round(reward, 2),
                   "remaining_ttl_seconds": round(remaining, 1)})
    if spread > 6 or reward <= 0 or cost > reward * 0.30:
        return reject("Spread/chi phí dự kiến quá lớn so với TP1 (trần 30%)")
    return {**result, "allowed": True, "status": "READY", "reason": "Entry còn hạn, đúng vùng giá và đủ thanh khoản; cần tự xác nhận khớp"}
