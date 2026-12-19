"""Trade Pro Max V3.2 6-Agent Council (Arbitrage + Directional MACRO/BTC + Portfolio Top-K Ranking).

Deterministic multi-perspective voting derived strictly from real engine data.
V3.1/V3.2 Invariant: calibrated agent_weights in [0.5, 1.8] adjust soft confidence_pct ONLY;
any Hard VETO vote immediately forces verdict = "VETOED".
"""

from __future__ import annotations

from typing import Dict, List, Optional, Tuple

from binhphap.core.domain import (
    AgentVote,
    ArbitrageOpportunity,
    BTCMacroContext,
    Candle,
    CouncilDecision,
    DirectionalSignal,
    MarketVenueSnapshot,
    OrderBookSnapshot,
    PaperPosition,
    PortfolioHeatSnapshot,
)
from binhphap.core.enums import (
    DefenseSeverity,
    ExecutionMode,
    MarketRegime,
    OrderType,
    PositionSide,
    StrategyKind,
)
from binhphap.exchanges.orderflow import compute_orderbook_imbalance
from binhphap.risk.manager import RiskManager
from binhphap.strategies.arbitrage_v2 import SmartArbitrageV2Engine

MIN_AGENT_WEIGHT = 0.5
MAX_AGENT_WEIGHT = 1.8


def _compute_weighted_confidence(
    votes: List[AgentVote],
    agent_weights: Optional[Dict[str, float]] = None,
) -> float:
    if not votes:
        return 0.0
    total_w = 0.0
    weighted_sum = 0.0
    for v in votes:
        raw_w = 1.0 if agent_weights is None else float(agent_weights.get(v.agent_name, 1.0))
        w = max(MIN_AGENT_WEIGHT, min(MAX_AGENT_WEIGHT, raw_w))
        weighted_sum += v.score * w
        total_w += w
    return round((weighted_sum / max(1e-9, total_w)) * 100.0, 1)


def compute_btc_macro_context(
    btc_candles_15m: List[Candle],
    btc_candles_1h: List[Candle],
) -> BTCMacroContext:
    """Compute volatility-normalized BTC 15m shock Z-score and 1h trend bias."""
    if not btc_candles_15m:
        return BTCMacroContext()

    last_15m = btc_candles_15m[-1]
    prev_close = btc_candles_15m[-2].close if len(btc_candles_15m) >= 2 else last_15m.open
    btc_15m_ret = ((last_15m.close - prev_close) / max(1e-9, prev_close)) * 100.0

    # 14-bar ATR % on 15m candles
    lookback = btc_candles_15m[-15:]
    trs: List[float] = []
    for idx in range(1, len(lookback)):
        c = lookback[idx]
        p = lookback[idx - 1].close
        tr = max(c.high - c.low, abs(c.high - p), abs(c.low - p))
        trs.append((tr / max(1e-9, p)) * 100.0)
    atr_15m_pct = (sum(trs) / len(trs)) if trs else max(0.25, ((last_15m.high - last_15m.low) / max(1e-9, last_15m.close)) * 100.0)
    zscore = btc_15m_ret / max(atr_15m_pct, 0.15)

    btc_1h_ret = 0.0
    trend_bias = "neutral"
    if len(btc_candles_1h) >= 2:
        c1h = btc_candles_1h[-1]
        p1h = btc_candles_1h[-2].close
        btc_1h_ret = ((c1h.close - p1h) / max(1e-9, p1h)) * 100.0
    if len(btc_candles_1h) >= 55:
        closes = [c.close for c in btc_candles_1h[-60:]]
        ema21 = _simple_ema(closes, 21)
        ema55 = _simple_ema(closes, 55)
        if ema21 > ema55 * 1.001:
            trend_bias = "bullish"
        elif ema21 < ema55 * 0.999:
            trend_bias = "bearish"
    elif btc_1h_ret > 0.35:
        trend_bias = "bullish"
    elif btc_1h_ret < -0.35:
        trend_bias = "bearish"

    shock_state = "calm"
    if zscore <= -2.0:
        shock_state = "dump_shock"
    elif zscore >= 2.0:
        shock_state = "pump_shock"

    return BTCMacroContext(
        btc_price=round(last_15m.close, 2),
        btc_15m_return_pct=round(btc_15m_ret, 3),
        btc_atr_15m_pct=round(atr_15m_pct, 3),
        btc_15m_zscore=round(zscore, 3),
        btc_1h_return_pct=round(btc_1h_ret, 3),
        btc_1h_trend_bias=trend_bias,
        shock_state=shock_state,
    )


def _simple_ema(values: List[float], period: int) -> float:
    if not values:
        return 0.0
    k = 2.0 / (period + 1.0)
    ema = values[0]
    for v in values[1:]:
        ema = v * k + ema * (1.0 - k)
    return ema


def compute_portfolio_heat(
    open_positions: List[PaperPosition],
    max_total_exposure_usd: float,
) -> PortfolioHeatSnapshot:
    """Measure net directional exposure and concurrent same-side counts across open positions."""
    long_exp = 0.0
    short_exp = 0.0
    arb_exp = 0.0
    long_cnt = 0
    short_cnt = 0
    arb_cnt = 0

    for pos in open_positions:
        if pos.side == PositionSide.LONG:
            long_exp += pos.notional_usd
            long_cnt += 1
        elif pos.side == PositionSide.SHORT:
            short_exp += pos.notional_usd
            short_cnt += 1
        else:
            arb_exp += pos.notional_usd
            arb_cnt += 1

    net_dir = long_exp - short_exp
    cap = max(1.0, float(max_total_exposure_usd))
    return PortfolioHeatSnapshot(
        open_positions_count=len(open_positions),
        long_exposure_usd=round(long_exp, 2),
        short_exposure_usd=round(short_exp, 2),
        arb_exposure_usd=round(arb_exp, 2),
        net_directional_usd=round(net_dir, 2),
        net_heat_ratio=round(abs(net_dir) / cap, 4),
        same_side_long_count=long_cnt,
        same_side_short_count=short_cnt,
        same_side_arb_count=arb_cnt,
    )


def evaluate_opportunity_council(
    opp: ArbitrageOpportunity,
    venues: List[MarketVenueSnapshot],
    risk_manager: RiskManager,
    open_positions: List[PaperPosition],
    mode: ExecutionMode,
    agent_weights: Optional[Dict[str, float]] = None,
    btc_context: Optional[BTCMacroContext] = None,
) -> CouncilDecision:
    """Evaluate a live ArbitrageOpportunity across 6 specialized real-logic agents (zero mock drama)."""
    checks_by_prefix = {c.layer: c for c in opp.defense_checks}

    # Compute Orderbook Imbalance from live L2 orderbook of short futures leg
    obi = 0.0
    for v in venues:
        if v.exchange == opp.short_leg.exchange and v.market_type == opp.short_leg.market_type:
            obi = compute_orderbook_imbalance(v.orderbook)
            break

    votes: List[AgentVote] = []

    # 1. SCAN Agent (Edge & Yield Scout)
    edge_score = min(1.0, max(0.1, (opp.net_apr_pct / 60.0) + max(0.0, opp.net_spread_pct) * 0.4))
    scan_ok = opp.net_apr_pct >= 18.0 or opp.net_spread_pct >= 0.25
    votes.append(
        AgentVote(
            agent_code="S",
            agent_name="SCAN",
            role="Edge & Spread Scout",
            vote="YES" if scan_ok else "CAUTION",
            score=round(edge_score, 2),
            reason=f"{opp.symbol} Net APR {opp.net_apr_pct:.1f}% | Net Spread {opp.net_spread_pct:+.2f}%",
        )
    )

    # 2. FUND Agent (Normalized Funding & 2-Sigma Spike Quant)
    has_2sigma = any(c.layer == "L2_FUNDING_2SIGMA" for c in opp.defense_checks)
    fund_check = next((c for c in opp.defense_checks if c.layer.startswith("L2_")), None)
    fund_vote = "CAUTION" if (has_2sigma or (fund_check and not fund_check.passed)) else "YES"
    votes.append(
        AgentVote(
            agent_code="F",
            agent_name="FUND",
            role="Funding & 2σ Quant",
            vote=fund_vote,
            score=round(min(1.0, max(0.15, opp.stability_score)), 2),
            reason=(
                "2σ Spike detected — watch reversion"
                if has_2sigma
                else f"Stability {opp.stability_score:.2f} | Payback {opp.payback_cycles:.1f} cyc"
            ),
        )
    )

    # 3. BOOK Agent (L2 VWAP Depth, Volume & OBI)
    l1_failed = [c for c in opp.defense_checks if c.layer.startswith("L1_") and not c.passed]
    max_slip = max(opp.long_leg.slippage_bps, opp.short_leg.slippage_bps)
    book_score = max(0.1, min(1.0, 1.0 - (max_slip / 50.0)))
    votes.append(
        AgentVote(
            agent_code="B",
            agent_name="BOOK",
            role="L2 VWAP & Orderflow",
            vote="VETO" if l1_failed else "YES",
            score=round(0.2 if l1_failed else book_score, 2),
            reason=(
                l1_failed[0].message
                if l1_failed
                else f"Slip {max_slip:.1f}bps · Vol ${opp.min_24h_volume_usd / 1e6:.1f}M · OBI {obi:+.2f}"
            ),
        )
    )

    # 4. SKEPTIC Agent (Adversarial Veto: Anomaly >5%, StoplossGuard, Payback Trap)
    l4 = checks_by_prefix.get("L4_SPREAD_ANOMALY")
    l5 = next((c for c in opp.defense_checks if c.layer.startswith("L5_")), None)
    cooldown = risk_manager.get_symbol_cooldown_until(opp.symbol)
    if l4 is not None and not l4.passed:
        skeptic_vote = "VETO"
        skeptic_score = 0.05
        skeptic_reason = f"RED ALERT: Spread {opp.spread_pct:.2f}% > 5% anomaly cap"
    elif cooldown is not None:
        skeptic_vote = "VETO"
        skeptic_score = 0.1
        skeptic_reason = f"StoplossGuard cooldown active on {opp.symbol}"
    elif l5 is not None and not l5.passed:
        skeptic_vote = "VETO"
        skeptic_score = 0.25
        skeptic_reason = f"Fee payback too slow ({opp.payback_cycles:.1f} cycles)"
    elif opp.semi_auto_recommended:
        skeptic_vote = "CAUTION"
        skeptic_score = 0.65
        skeptic_reason = "MEXC Futures API fee 0.06%/0.08% -> manual Web 0% recommended"
    elif btc_context is not None and btc_context.btc_15m_zscore >= 2.5:
        skeptic_vote = "CAUTION"
        skeptic_score = 0.55
        skeptic_reason = f"BTC pump shock (z={btc_context.btc_15m_zscore:+.2f}) — watch Short Futures squeeze risk"
    elif btc_context is not None and btc_context.deribit_dvol is not None and btc_context.deribit_dvol >= 80.0:
        skeptic_vote = "CAUTION"
        skeptic_score = 0.58
        skeptic_reason = f"High Deribit DVOL ({btc_context.deribit_dvol:.1f}) — elevate margin safety buffer"
    else:
        skeptic_vote = "YES"
        skeptic_score = 0.92
        skeptic_reason = "No anomaly, friction paid back inside cap"

    votes.append(
        AgentVote(
            agent_code="K",
            agent_name="SKEPTIC",
            role="Adversarial Veto Guard",
            vote=skeptic_vote,
            score=skeptic_score,
            reason=skeptic_reason,
        )
    )

    # 5. SIZER Agent (Risk Manager Approval & Capital Headroom)
    ticket = SmartArbitrageV2Engine.opportunity_to_ticket(opp, mode)
    # Check sizing/limits independent of defense block so SIZER reports pure capital health
    st = risk_manager.state
    max_exp = risk_manager.config.position_sizing.max_total_exposure_usd
    headroom_pct = max(0.0, (max_exp - st.total_exposure_usd) / max(1.0, max_exp))
    if st.kill_switch_active or st.daily_limit_breached:
        sizer_vote = "VETO"
        sizer_reason = "Kill Switch or Daily Max Loss lock active"
        sizer_score = 0.05
    elif len(open_positions) >= risk_manager.config.drawdown_and_limits.max_concurrent_positions:
        sizer_vote = "VETO"
        sizer_reason = "Max concurrent positions reached"
        sizer_score = 0.15
    elif st.total_exposure_usd + ticket.notional_usd > max_exp:
        sizer_vote = "VETO"
        sizer_reason = "Exceeds total exposure cap"
        sizer_score = 0.2
    else:
        sizer_vote = "YES"
        sizer_reason = f"Size ${ticket.notional_usd:,.0f} · {ticket.leverage:.1f}x · Headroom {headroom_pct * 100:.0f}%"
        sizer_score = round(min(1.0, 0.55 + 0.45 * headroom_pct), 2)

    votes.append(
        AgentVote(
            agent_code="Z",
            agent_name="SIZER",
            role="Capital & Leverage Risk",
            vote=sizer_vote,
            score=sizer_score,
            reason=sizer_reason,
        )
    )

    # 6. EXECUTOR Agent (Legging Plan & Dispatch Mode)
    l3 = checks_by_prefix.get("L3_LEGGING_PLAN")
    if opp.overall_severity in (DefenseSeverity.RED_ALERT, DefenseSeverity.BLOCKED):
        exec_vote = "VETO"
        exec_score = 0.1
        exec_reason = "Auto execution blocked by defense layers"
    elif opp.semi_auto_recommended:
        exec_vote = "CAUTION"
        exec_score = 0.72
        exec_reason = "Telegram Semi-Auto Ticket ready (0% fee on MEXC Web)"
    else:
        exec_vote = "YES"
        exec_score = 0.9
        exec_reason = (l3.message[:72] + "...") if (l3 and len(l3.message) > 75) else (l3.message if l3 else f"Ready ({mode.value.upper()})")

    votes.append(
        AgentVote(
            agent_code="E",
            agent_name="EXECUTOR",
            role="Legging & Ticket Router",
            vote=exec_vote,
            score=exec_score,
            reason=exec_reason,
        )
    )

    yes_count = sum(1 for v in votes if v.vote == "YES")
    veto_count = sum(1 for v in votes if v.vote == "VETO")
    confidence_pct = _compute_weighted_confidence(votes, agent_weights)

    if veto_count > 0:
        verdict = "VETOED"
    elif yes_count == len(votes):
        verdict = "APPROVED"
    else:
        verdict = "CAUTION"

    return CouncilDecision(
        symbol=opp.symbol,
        opportunity_id=opp.opportunity_id,
        verdict=verdict,
        yes_votes=yes_count,
        veto_votes=veto_count,
        confidence_pct=confidence_pct,
        orderbook_imbalance=obi,
        votes=votes,
    )


def evaluate_directional_council(
    signal: DirectionalSignal,
    risk_manager: RiskManager,
    open_positions: List[PaperPosition],
    mode: ExecutionMode,
    btc_context: Optional[BTCMacroContext] = None,
    alt_1h_return_pct: Optional[float] = None,
    orderbook: Optional[OrderBookSnapshot] = None,
    agent_weights: Optional[Dict[str, float]] = None,
) -> CouncilDecision:
    """V3.2 6-Agent Council for Directional / Scalp / Mean Reversion using MACRO (BTC Z-score + RS)."""
    votes: List[AgentVote] = []
    obi = compute_orderbook_imbalance(orderbook) if orderbook is not None else 0.0
    heat = compute_portfolio_heat(
        open_positions,
        risk_manager.config.position_sizing.max_total_exposure_usd,
    )

    # 1. SCAN Agent (Signal Quality, R:R & Trend Strength)
    risk_dist = abs(signal.entry_price - signal.stop_loss)
    reward_dist = abs(signal.take_profit - signal.entry_price)
    rr_ratio = reward_dist / max(1e-9, risk_dist)
    scan_score = min(1.0, max(0.15, 0.55 * signal.confidence_score + 0.45 * min(1.0, rr_ratio / 2.5)))
    scan_vote = "YES" if (rr_ratio >= 1.4 and signal.confidence_score >= 0.55) else "CAUTION"
    votes.append(
        AgentVote(
            agent_code="S",
            agent_name="SCAN",
            role="Directional Setup Scout",
            vote=scan_vote,
            score=round(scan_score, 2),
            reason=f"{signal.strategy_kind.value} [{signal.timeframe}] R:R {rr_ratio:.2f} · ADX {signal.adx:.1f}",
        )
    )

    # 2. MACRO Agent (V3.2 BTC Shock Z-Score + Relative Strength vs BTC + Regime Alignment)
    btc_ctx = btc_context or BTCMacroContext()
    is_reversion = signal.strategy_kind == StrategyKind.MEAN_REVERSION
    is_btc = signal.symbol.upper().startswith("BTC/")
    rs_vs_btc = (
        round(alt_1h_return_pct - btc_ctx.btc_1h_return_pct, 3)
        if (alt_1h_return_pct is not None and not is_btc)
        else 0.0
    )

    macro_vote = "YES"
    macro_score = 0.80
    macro_reason = f"BTC z={btc_ctx.btc_15m_zscore:+.2f} ({btc_ctx.btc_1h_trend_bias}) · RS {rs_vs_btc:+.2f}%"

    if not is_btc:
        if not is_reversion:
            # Block counter-shock Trend/Scalp entries; do NOT blindly ban Mean Reversion post-flush
            if signal.side == PositionSide.LONG and btc_ctx.btc_15m_zscore <= -2.5:
                macro_vote = "VETO"
                macro_score = 0.10
                macro_reason = f"BTC dump shock (z={btc_ctx.btc_15m_zscore:+.2f}) blocks counter-shock LONG"
            elif signal.side == PositionSide.SHORT and btc_ctx.btc_15m_zscore >= 2.5:
                macro_vote = "VETO"
                macro_score = 0.10
                macro_reason = f"BTC pump shock (z={btc_ctx.btc_15m_zscore:+.2f}) blocks counter-shock SHORT"
            elif (signal.side == PositionSide.LONG and btc_ctx.btc_15m_zscore <= -2.0) or (
                signal.side == PositionSide.SHORT and btc_ctx.btc_15m_zscore >= 2.0
            ):
                macro_vote = "CAUTION"
                macro_score = 0.45
                macro_reason = f"BTC shock warning (z={btc_ctx.btc_15m_zscore:+.2f}) against {signal.side.value}"
            else:
                # Reward relative strength alignment: LONG strong alts, SHORT weak alts
                if (signal.side == PositionSide.LONG and rs_vs_btc >= 0.4) or (
                    signal.side == PositionSide.SHORT and rs_vs_btc <= -0.4
                ):
                    macro_score = 0.92
                    macro_reason = f"Aligned RS {rs_vs_btc:+.2f}% vs BTC (z={btc_ctx.btc_15m_zscore:+.2f})"
                elif (signal.side == PositionSide.LONG and rs_vs_btc <= -1.2) or (
                    signal.side == PositionSide.SHORT and rs_vs_btc >= 1.2
                ):
                    macro_vote = "CAUTION"
                    macro_score = 0.52
                    macro_reason = f"Weak RS {rs_vs_btc:+.2f}% vs BTC for {signal.side.value}"
        else:
            # Mean Reversion: warn only during active extreme BTC shock bar; allow post-flush calm entries
            if abs(btc_ctx.btc_15m_zscore) >= 2.5:
                macro_vote = "CAUTION"
                macro_score = 0.50
                macro_reason = f"Active BTC extreme bar (z={btc_ctx.btc_15m_zscore:+.2f}) — wait stabilization"
            elif signal.regime == MarketRegime.RANGING:
                macro_score = 0.88
                macro_reason = f"Clean ranging regime · BTC calm (z={btc_ctx.btc_15m_zscore:+.2f})"

    # V3.3 Deribit DVOL + Coinbase Spot Premium macro refinement (fail-open when None)
    if macro_vote != "VETO":
        if is_reversion and btc_ctx.deribit_dvol is not None and btc_ctx.deribit_dvol >= 75.0:
            macro_vote = "CAUTION"
            macro_score = min(macro_score, 0.50)
            macro_reason = f"Elevated Deribit DVOL {btc_ctx.deribit_dvol:.1f} cautions Mean Reversion"
        elif btc_ctx.coinbase_premium_bps is not None:
            cb_bps = btc_ctx.coinbase_premium_bps
            if signal.side == PositionSide.LONG and cb_bps >= 10.0:
                macro_score = min(1.0, macro_score + 0.06)
                macro_reason += f" · CB+{cb_bps:.0f}bps"
            elif signal.side == PositionSide.LONG and cb_bps <= -12.0:
                macro_vote = "CAUTION"
                macro_score = min(macro_score, 0.55)
                macro_reason += f" · CB discount {cb_bps:.0f}bps"
            elif signal.side == PositionSide.SHORT and cb_bps >= 12.0:
                macro_vote = "CAUTION"
                macro_score = min(macro_score, 0.55)
                macro_reason += f" · US spot premium +{cb_bps:.0f}bps"

    votes.append(
        AgentVote(
            agent_code="M",
            agent_name="MACRO",
            role="BTC Shock & Relative Strength",
            vote=macro_vote,
            score=round(macro_score, 2),
            reason=macro_reason,
        )
    )

    # 3. BOOK Agent (Orderflow Imbalance & Execution Friction)
    is_maker = signal.order_type == OrderType.LIMIT_MAKER
    atr_pct = (signal.atr / max(1e-9, signal.entry_price)) * 100.0
    obi_aligned = (obi >= -0.15) if signal.side == PositionSide.LONG else (obi <= 0.15)
    book_score = 0.86 if (is_maker and obi_aligned) else (0.76 if obi_aligned else 0.55)
    book_vote = "YES" if (atr_pct >= 0.20 and obi_aligned) else "CAUTION"
    votes.append(
        AgentVote(
            agent_code="B",
            agent_name="BOOK",
            role="Orderflow & Fee Efficiency",
            vote=book_vote,
            score=round(book_score, 2),
            reason=f"{'Maker' if is_maker else 'Taker'} · ATR {atr_pct:.2f}% · OBI {obi:+.2f}",
        )
    )

    # 4. SKEPTIC Agent (Hard SL integrity, StoplossGuard cooldown, Portfolio Same-Side Heat)
    cooldown = risk_manager.get_symbol_cooldown_until(signal.symbol)
    valid_sl = (
        (signal.stop_loss < signal.entry_price)
        if signal.side == PositionSide.LONG
        else (signal.stop_loss > signal.entry_price)
    )
    same_side_cnt = heat.same_side_long_count if signal.side == PositionSide.LONG else heat.same_side_short_count
    if not valid_sl:
        skeptic_vote = "VETO"
        skeptic_score = 0.05
        skeptic_reason = "Invalid Hard Stop Loss side relative to entry"
    elif cooldown is not None:
        skeptic_vote = "VETO"
        skeptic_score = 0.10
        skeptic_reason = f"StoplossGuard cooldown active on {signal.symbol}"
    elif same_side_cnt >= 2 and heat.net_heat_ratio >= 0.50:
        skeptic_vote = "CAUTION"
        skeptic_score = 0.48
        skeptic_reason = f"High same-side heat ({same_side_cnt} {signal.side.value}, ratio {heat.net_heat_ratio:.0%})"
    else:
        skeptic_vote = "YES"
        skeptic_score = 0.90
        skeptic_reason = f"Hard SL verified · Same-side heat {same_side_cnt} ({heat.net_heat_ratio:.0%})"

    votes.append(
        AgentVote(
            agent_code="K",
            agent_name="SKEPTIC",
            role="Adversarial & Heat Guard",
            vote=skeptic_vote,
            score=round(skeptic_score, 2),
            reason=skeptic_reason,
        )
    )

    # 5. SIZER Agent (Risk Manager Limits & Auto-Sizing Headroom)
    st = risk_manager.state
    max_exp = risk_manager.config.position_sizing.max_total_exposure_usd
    notional = risk_manager.calculate_directional_notional(
        entry_price=signal.entry_price,
        stop_loss=signal.stop_loss,
        strategy_kind=signal.strategy_kind,
        current_exposure_usd=st.total_exposure_usd,
    )
    headroom_pct = max(0.0, (max_exp - st.total_exposure_usd) / max(1.0, max_exp))
    if st.kill_switch_active or st.daily_limit_breached:
        sizer_vote = "VETO"
        sizer_score = 0.05
        sizer_reason = "Kill Switch or Daily Max Loss lock active"
    elif len(open_positions) >= risk_manager.config.drawdown_and_limits.max_concurrent_positions:
        sizer_vote = "VETO"
        sizer_score = 0.15
        sizer_reason = "Max concurrent positions reached"
    elif notional < 25.0:
        sizer_vote = "VETO"
        sizer_score = 0.15
        sizer_reason = "Insufficient exposure headroom for safe 1% sizing"
    else:
        sizer_vote = "YES"
        sizer_score = round(min(1.0, 0.55 + 0.45 * headroom_pct), 2)
        sizer_reason = f"1% Risk Size ${notional:,.0f} · Headroom {headroom_pct * 100:.0f}%"

    votes.append(
        AgentVote(
            agent_code="Z",
            agent_name="SIZER",
            role="Capital & Leverage Risk",
            vote=sizer_vote,
            score=sizer_score,
            reason=sizer_reason,
        )
    )

    # 6. EXECUTOR Agent (Dispatch Readiness)
    exec_vote = "YES" if not st.paused else "VETO"
    exec_score = 0.88 if not st.paused else 0.10
    exec_reason = (
        "Engine PAUSED"
        if st.paused
        else f"Ready ({mode.value.upper()} · {signal.order_type.value})"
    )
    votes.append(
        AgentVote(
            agent_code="E",
            agent_name="EXECUTOR",
            role="Order & Ticket Router",
            vote=exec_vote,
            score=exec_score,
            reason=exec_reason,
        )
    )

    yes_count = sum(1 for v in votes if v.vote == "YES")
    veto_count = sum(1 for v in votes if v.vote == "VETO")
    confidence_pct = _compute_weighted_confidence(votes, agent_weights)

    if veto_count > 0:
        verdict = "VETOED"
    elif yes_count == len(votes):
        verdict = "APPROVED"
    else:
        verdict = "CAUTION"

    return CouncilDecision(
        symbol=signal.symbol,
        opportunity_id=signal.signal_id,
        verdict=verdict,
        yes_votes=yes_count,
        veto_votes=veto_count,
        confidence_pct=confidence_pct,
        orderbook_imbalance=obi,
        votes=votes,
    )


def rank_directional_candidates_top_k(
    candidates: List[Tuple[DirectionalSignal, CouncilDecision, float]],
    portfolio_heat: PortfolioHeatSnapshot,
    top_k: int = 3,
) -> List[Dict[str, object]]:
    """V3.2 Portfolio Net Directional Heat + Top-K Ranking (<1ms).

    Filters out VETOED signals, penalizes crowding into the already-hot directional side,
    and rewards risk-balancing counter-exposure.
    """
    scored: List[Tuple[float, DirectionalSignal, CouncilDecision, float, float]] = []
    for sig, council, bandit_score in candidates:
        if council.verdict == "VETOED":
            continue
        # Balance factor: reward balancing existing net directional heat; penalize same-side stacking
        balance_factor = 1.0
        if portfolio_heat.net_directional_usd > 0.0:
            balance_factor = 1.15 if sig.side == PositionSide.SHORT else max(0.65, 1.0 - 0.15 * portfolio_heat.same_side_long_count)
        elif portfolio_heat.net_directional_usd < 0.0:
            balance_factor = 1.15 if sig.side == PositionSide.LONG else max(0.65, 1.0 - 0.15 * portfolio_heat.same_side_short_count)

        rank_score = round(max(0.05, bandit_score) * (council.confidence_pct / 100.0) * balance_factor, 4)
        scored.append((rank_score, sig, council, bandit_score, round(balance_factor, 3)))

    scored.sort(key=lambda item: item[0], reverse=True)
    return [
        {
            "rank": idx + 1,
            "rank_score": rank_score,
            "balance_factor": balance_factor,
            "bandit_score": round(bandit_score, 3),
            "signal": sig.model_dump(mode="json"),
            "council": council.model_dump(mode="json"),
        }
        for idx, (rank_score, sig, council, bandit_score, balance_factor) in enumerate(scored[: max(1, top_k)])
    ]
