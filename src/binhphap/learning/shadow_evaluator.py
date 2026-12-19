"""Counter-Factual Shadow Evaluator for shadow_blocked telemetry records (V3.3 Đợt 2B).

Resolves selection bias by evaluating blocked trades against real post-signal OHLCV/ticker data
using conservative Triple-Barrier (SL before TP on same bar, vertical time-exit, full fees + slippage).
Python 3.9+ compatible.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Dict, List, Optional, Sequence, Tuple

from pydantic import BaseModel

from binhphap.core.domain import Candle
from binhphap.learning.features import compute_trade_utility, is_arbitrage_strategy
from binhphap.learning.models import TradeTelemetryRecord, utc_now


class ShadowBatchReport(BaseModel):
    """Aggregate audit summary of counter-factual shadow evaluation."""

    evaluated_count: int = 0
    saved_losses_count: int = 0
    missed_wins_count: int = 0
    pending_count: int = 0
    net_saved_pnl_usd: float = 0.0
    filter_precision_pct: float = 0.0  # % of blocked trades that would actually have lost


def _resolve_direction(record: TradeTelemetryRecord) -> str:
    """Infer LONG / SHORT / DELTA_NEUTRAL from strategy_kind or exit/feature hints."""
    if is_arbitrage_strategy(record.strategy_kind):
        return "DELTA_NEUTRAL"
    side_hint = str(record.exit_reason or "").upper()
    if "SHORT" in side_hint:
        return "SHORT"
    if "LONG" in side_hint:
        return "LONG"
    bias = record.features.get("btc_1h_trend_bias")
    if bias is not None and bias < 0.0:
        return "SHORT"
    return "LONG"


def evaluate_shadow_record_with_candles(
    record: TradeTelemetryRecord,
    candles: Sequence[Candle],
    side: Optional[str] = None,
    stop_loss: Optional[float] = None,
    take_profit: Optional[float] = None,
    horizon_bars: int = 12,
    roundtrip_fee_pct: float = 0.10,
    slippage_pct: float = 0.05,
) -> Optional[TradeTelemetryRecord]:
    """Evaluate one shadow_blocked record causally against future OHLCV bars (SL checked before TP).

    Returns a closed counter-factual TradeTelemetryRecord (source='shadow', status='closed'),
    or None if insufficient future bars have elapsed yet.
    """
    if record.status != "shadow_blocked" or record.entry_price <= 0.0:
        return None

    opened = record.opened_at
    if opened.tzinfo is None:
        opened = opened.replace(tzinfo=timezone.utc)

    future_bars = [
        c
        for c in candles
        if (c.timestamp if c.timestamp.tzinfo is not None else c.timestamp.replace(tzinfo=timezone.utc)) > opened
    ]
    if not future_bars:
        return None

    direction = (side or _resolve_direction(record)).upper()
    entry = float(record.entry_price)
    notional = max(1.0, float(record.notional_usd or 500.0))

    # Derive fallback barriers from entry features if explicit SL/TP not supplied
    stop_dist_pct = record.features.get("stop_distance_pct") or 1.0
    rr = record.features.get("rr_ratio") or 2.0
    if stop_loss is None:
        stop_loss = (
            entry * (1.0 - stop_dist_pct / 100.0)
            if direction == "LONG"
            else entry * (1.0 + stop_dist_pct / 100.0)
        )
    if take_profit is None:
        tp_dist_pct = stop_dist_pct * rr
        take_profit = (
            entry * (1.0 + tp_dist_pct / 100.0)
            if direction == "LONG"
            else entry * (1.0 - tp_dist_pct / 100.0)
        )

    exit_price: Optional[float] = None
    exit_ts: Optional[datetime] = None
    trigger_tag = "vertical_timeout"
    bars_scanned = 0

    for bar in future_bars[: max(1, horizon_bars)]:
        bars_scanned += 1
        hi = float(bar.high)
        lo = float(bar.low)
        bar_ts = bar.timestamp if bar.timestamp.tzinfo is not None else bar.timestamp.replace(tzinfo=timezone.utc)

        if direction == "LONG":
            # Conservative Triple-Barrier: SL evaluated before TP on same bar
            if lo <= stop_loss:
                exit_price = stop_loss
                exit_ts = bar_ts
                trigger_tag = "stop_loss"
                break
            if hi >= take_profit:
                exit_price = take_profit
                exit_ts = bar_ts
                trigger_tag = "take_profit"
                break
        elif direction == "SHORT":
            if hi >= stop_loss:
                exit_price = stop_loss
                exit_ts = bar_ts
                trigger_tag = "stop_loss"
                break
            if lo <= take_profit:
                exit_price = take_profit
                exit_ts = bar_ts
                trigger_tag = "take_profit"
                break

    if exit_price is None:
        if bars_scanned < horizon_bars:
            # Horizon has not elapsed yet -> stay pending
            return None
        last_bar = future_bars[horizon_bars - 1]
        exit_price = float(last_bar.close)
        exit_ts = (
            last_bar.timestamp
            if last_bar.timestamp.tzinfo is not None
            else last_bar.timestamp.replace(tzinfo=timezone.utc)
        )

    if direction == "LONG":
        gross_ret_pct = ((exit_price - entry) / entry) * 100.0
    elif direction == "SHORT":
        gross_ret_pct = ((entry - exit_price) / entry) * 100.0
    else:
        gross_ret_pct = 0.0

    total_friction_pct = max(0.0, roundtrip_fee_pct) + max(0.0, slippage_pct)
    net_ret_pct = gross_ret_pct - total_friction_pct
    net_pnl = notional * (net_ret_pct / 100.0)
    qty = notional / entry
    risk_b, r_mult, utility = compute_trade_utility(
        strategy_kind=record.strategy_kind,
        net_pnl_usd=net_pnl,
        notional_usd=notional,
        entry_price=entry,
        stop_loss=stop_loss if direction in ("LONG", "SHORT") else None,
        quantity=qty,
    )

    closed_at = exit_ts or utc_now()
    hold_mins = max(1.0, (closed_at - opened).total_seconds() / 60.0)
    outcome_tag = "missed_win" if net_pnl > 0.0 else "saved_loss"

    return record.model_copy(
        update={
            "source": "shadow",
            "status": "closed",
            "closed_at": closed_at,
            "net_pnl_usd": round(net_pnl, 4),
            "return_pct": round(net_ret_pct, 4),
            "hold_minutes": round(hold_mins, 2),
            "label_win": 1 if net_pnl > 0.0 else 0,
            "risk_budget_usd": risk_b,
            "r_multiple": r_mult,
            "utility_score": utility,
            "exit_reason": f"counterfactual_{outcome_tag}_{trigger_tag}",
        }
    )


def evaluate_shadow_batch_with_tickers(
    records: Sequence[TradeTelemetryRecord],
    current_prices_by_symbol: Dict[str, float],
    min_age_minutes: float = 60.0,
    roundtrip_fee_pct: float = 0.10,
    slippage_pct: float = 0.05,
    now: Optional[datetime] = None,
) -> Tuple[List[TradeTelemetryRecord], ShadowBatchReport]:
    """Batch-evaluate aged shadow_blocked records against live spot/futures ticker prices."""
    ref_now = now or datetime.now(timezone.utc)
    if ref_now.tzinfo is None:
        ref_now = ref_now.replace(tzinfo=timezone.utc)

    resolved: List[TradeTelemetryRecord] = []
    saved_losses = 0
    missed_wins = 0
    pending = 0
    net_saved_usd = 0.0

    for rec in records:
        if rec.status != "shadow_blocked":
            continue
        opened = rec.opened_at if rec.opened_at.tzinfo is not None else rec.opened_at.replace(tzinfo=timezone.utc)
        age_mins = (ref_now - opened).total_seconds() / 60.0
        cur_px = current_prices_by_symbol.get(rec.symbol)

        if age_mins < min_age_minutes or cur_px is None or cur_px <= 0.0 or rec.entry_price <= 0.0:
            pending += 1
            continue

        # Synthesize a single horizon bar from the live current price
        bar = Candle(
            timestamp=ref_now,
            open=cur_px,
            high=cur_px,
            low=cur_px,
            close=cur_px,
            volume=1.0,
        )
        closed_rec = evaluate_shadow_record_with_candles(
            record=rec,
            candles=[bar],
            horizon_bars=1,
            roundtrip_fee_pct=roundtrip_fee_pct,
            slippage_pct=slippage_pct,
        )
        if closed_rec is None:
            pending += 1
            continue

        resolved.append(closed_rec)
        pnl = float(closed_rec.net_pnl_usd or 0.0)
        if pnl <= 0.0:
            saved_losses += 1
            net_saved_usd += abs(pnl)
        else:
            missed_wins += 1
            net_saved_usd -= pnl

    evaluated = len(resolved)
    precision = (saved_losses / float(evaluated) * 100.0) if evaluated > 0 else 0.0
    report = ShadowBatchReport(
        evaluated_count=evaluated,
        saved_losses_count=saved_losses,
        missed_wins_count=missed_wins,
        pending_count=pending,
        net_saved_pnl_usd=round(net_saved_usd, 4),
        filter_precision_pct=round(precision, 2),
    )
    return resolved, report
