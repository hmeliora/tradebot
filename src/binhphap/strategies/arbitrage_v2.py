"""Mũi 1: Smart Arbitrage V2 Engine covering Tier 1 (UTA), Tier 2 (MEXC 0% Spot Hybrid), and Tier 3 (Cross-Futures)."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Dict, List, Optional, Tuple

from binhphap.config.settings import AppConfig
from binhphap.core.domain import (
    ArbitrageLegSpec,
    ArbitrageOpportunity,
    DefenseCheckResult,
    MarketVenueSnapshot,
    TradeTicket,
)
from binhphap.core.enums import (
    ArbTier,
    DefenseSeverity,
    ExecutionMode,
    MarketType,
    OrderSide,
    OrderType,
    PositionSide,
    StrategyKind,
)
from binhphap.defenses.anomaly_guard import evaluate_spread_anomaly_defense
from binhphap.defenses.funding_normalizer import evaluate_funding_stability_defense, normalize_funding
from binhphap.defenses.legging_guard import build_maker_taker_execution_plan
from binhphap.defenses.orderbook_vwap import estimate_vwap_execution, evaluate_liquidity_defense
from binhphap.defenses.payback_analyzer import analyze_funding_payback, evaluate_payback_defense


def evaluate_borrow_rate_guard(
    short_leg_market_type: MarketType,
    funding_yield_daily_pct: float,
    borrow_rate_daily_pct: Optional[float] = None,
) -> DefenseCheckResult:
    """V3.3 Borrow-Rate Guard: forbid automated Spot-Short negative-funding carry without verified borrow rate."""
    if short_leg_market_type != MarketType.SPOT:
        return DefenseCheckResult(
            layer="L6_BORROW_RATE",
            passed=True,
            severity=DefenseSeverity.PASS,
            message="Short leg is Futures; no spot margin borrow rate required.",
        )
    if borrow_rate_daily_pct is None:
        return DefenseCheckResult(
            layer="L6_BORROW_RATE",
            passed=False,
            severity=DefenseSeverity.BLOCKED,
            message="Spot-Short negative funding blocked: live margin borrow rate unavailable.",
        )
    net_carry = funding_yield_daily_pct - borrow_rate_daily_pct
    if net_carry <= 0.02:
        return DefenseCheckResult(
            layer="L6_BORROW_RATE",
            passed=False,
            severity=DefenseSeverity.BLOCKED,
            message=(
                f"Spot-Short borrow cost ({borrow_rate_daily_pct:.4f}%/d) erodes "
                f"negative funding yield ({funding_yield_daily_pct:.4f}%/d)."
            ),
            metrics={"borrow_daily_pct": borrow_rate_daily_pct, "net_carry_daily_pct": net_carry},
        )
    return DefenseCheckResult(
        layer="L6_BORROW_RATE",
        passed=True,
        severity=DefenseSeverity.PASS,
        message=f"Verified borrow rate {borrow_rate_daily_pct:.4f}%/d leaves +{net_carry:.4f}%/d net carry.",
        metrics={"borrow_daily_pct": borrow_rate_daily_pct, "net_carry_daily_pct": net_carry},
    )


class SmartArbitrageV2Engine:
    """Scans multi-exchange Spot+Futures venues through all 5 Binh Phap V2 defense layers."""

    def __init__(self, config: AppConfig) -> None:
        self._config = config

    def scan(
        self,
        snapshots_by_symbol: Dict[str, List[MarketVenueSnapshot]],
        notional_usd: Optional[float] = None,
        now: Optional[datetime] = None,
    ) -> List[ArbitrageOpportunity]:
        size_usd = notional_usd or self._config.risk.account.default_notional_per_trade_usd
        ref_now = now or datetime.now(timezone.utc)
        opportunities: List[ArbitrageOpportunity] = []

        arb_cfg = self._config.strategies.arbitrage_v2
        if not arb_cfg.enabled:
            return []

        for symbol, venues in snapshots_by_symbol.items():
            spot_by_ex: Dict[str, MarketVenueSnapshot] = {
                v.exchange: v for v in venues if v.market_type == MarketType.SPOT
            }
            fut_by_ex: Dict[str, MarketVenueSnapshot] = {
                v.exchange: v for v in venues if v.market_type == MarketType.FUTURES and v.funding is not None
            }

            # Tier 1: Same-exchange Spot + Short Futures on Unified Margin (Bybit UTA / OKX)
            if arb_cfg.tiers.tier1_same_exchange_uta:
                for ex, fut_v in fut_by_ex.items():
                    ex_cfg = self._config.exchanges.exchanges.get(ex)
                    spot_v = spot_by_ex.get(ex)
                    if ex_cfg is None or not ex_cfg.unified_margin or spot_v is None:
                        continue
                    opp = self._evaluate_spot_futures_pair(
                        symbol=symbol,
                        tier=ArbTier.TIER1_SAME_EXCHANGE_UTA,
                        spot_venue=spot_v,
                        fut_venue=fut_v,
                        notional_usd=size_usd,
                        now=ref_now,
                    )
                    if opp is not None:
                        opportunities.append(opp)

            # Tier 2: Hybrid Spot MEXC (0% Maker) + Short Futures on Low-Fee Venue (Binance/Bybit/OKX)
            # Also flags ultra-high MEXC Futures funding as Semi-Auto Web/App Alert (0% manual fee)
            if arb_cfg.tiers.tier2_hybrid_mexc_spot and "mexc" in spot_by_ex:
                mexc_spot = spot_by_ex["mexc"]
                for fut_ex, fut_v in fut_by_ex.items():
                    if fut_ex == "mexc":
                        opp = self._evaluate_spot_futures_pair(
                            symbol=symbol,
                            tier=ArbTier.TIER2_HYBRID_MEXC_SPOT,
                            spot_venue=mexc_spot,
                            fut_venue=fut_v,
                            notional_usd=size_usd,
                            now=ref_now,
                            force_mexc_semi_auto_check=True,
                        )
                    else:
                        opp = self._evaluate_spot_futures_pair(
                            symbol=symbol,
                            tier=ArbTier.TIER2_HYBRID_MEXC_SPOT,
                            spot_venue=mexc_spot,
                            fut_venue=fut_v,
                            notional_usd=size_usd,
                            now=ref_now,
                        )
                    if opp is not None:
                        opportunities.append(opp)

            # Tier 3: Cross-Exchange Altcoin Futures Spread + Funding Differential
            if arb_cfg.tiers.tier3_cross_exchange_futures and len(fut_by_ex) >= 2:
                fut_list = list(fut_by_ex.values())
                for i in range(len(fut_list)):
                    for j in range(i + 1, len(fut_list)):
                        opp = self._evaluate_cross_futures_pair(
                            symbol=symbol,
                            venue_a=fut_list[i],
                            venue_b=fut_list[j],
                            notional_usd=size_usd,
                            now=ref_now,
                        )
                        if opp is not None:
                            opportunities.append(opp)

        opportunities.sort(
            key=lambda o: (
                0 if o.overall_severity == DefenseSeverity.PASS else (1 if o.overall_severity == DefenseSeverity.WARNING else (2 if o.overall_severity == DefenseSeverity.RED_ALERT else 3)),
                -(o.net_apr_pct + max(0.0, o.net_spread_pct) * 30.0),
            )
        )
        return opportunities

    def _get_fee(self, exchange: str, market_type: MarketType, maker: bool) -> float:
        ex_cfg = self._config.exchanges.exchanges[exchange]
        if market_type == MarketType.SPOT:
            return ex_cfg.spot_maker_fee if maker else ex_cfg.spot_taker_fee
        return ex_cfg.futures_maker_fee if maker else ex_cfg.futures_taker_fee

    def _evaluate_spot_futures_pair(
        self,
        symbol: str,
        tier: ArbTier,
        spot_venue: MarketVenueSnapshot,
        fut_venue: MarketVenueSnapshot,
        notional_usd: float,
        now: datetime,
        force_mexc_semi_auto_check: bool = False,
    ) -> Optional[ArbitrageOpportunity]:
        if fut_venue.funding is None:
            return None

        prefer_maker = self._config.strategies.arbitrage_v2.prefer_maker_entry
        def_cfg = self._config.risk.emergency_and_defenses

        # Layer 1: L2 Orderbook VWAP & Volume Filter
        long_est = estimate_vwap_execution(spot_venue.orderbook, OrderSide.BUY, notional_usd)
        short_est = estimate_vwap_execution(fut_venue.orderbook, OrderSide.SELL, notional_usd)
        if long_est.vwap_price <= 0.0 or short_est.vwap_price <= 0.0:
            return None

        checks: List[DefenseCheckResult] = [
            evaluate_liquidity_defense(long_est, spot_venue.ticker.volume_24h_usd, def_cfg, "LONG_SPOT"),
            evaluate_liquidity_defense(short_est, fut_venue.ticker.volume_24h_usd, def_cfg, "SHORT_FUT"),
        ]

        # Layer 2: Normalized Funding Interval & Stability
        norm = normalize_funding(fut_venue.funding, now=now)
        if norm.daily_yield_pct <= 0.0:
            return None
        checks.append(
            evaluate_funding_stability_defense(
                norm.stability_score,
                self._config.strategies.arbitrage_v2.min_funding_stability_score,
                spike_zscore=norm.spike_zscore,
            )
        )

        # Layer 4: Max Spread Anomaly Guard
        spread_pct = ((short_est.vwap_price - long_est.vwap_price) / long_est.vwap_price) * 100.0
        checks.append(evaluate_spread_anomaly_defense(spread_pct, def_cfg.max_spread_anomaly_pct))

        long_fee = self._get_fee(spot_venue.exchange, MarketType.SPOT, maker=prefer_maker)
        short_fee = self._get_fee(fut_venue.exchange, MarketType.FUTURES, maker=prefer_maker)

        # Layer 5: Break-Even Payback & Net Edge
        payback = analyze_funding_payback(
            long_fee_rate=long_fee,
            short_fee_rate=short_fee,
            long_slippage_bps=long_est.slippage_bps,
            short_slippage_bps=short_est.slippage_bps,
            funding_diff_daily_pct=norm.daily_yield_pct,
            periods_per_day=norm.periods_per_day,
            max_payback_cycles=def_cfg.max_payback_cycles,
            min_net_apr_pct=def_cfg.min_annualized_funding_apr_pct,
        )
        checks.append(
            evaluate_payback_defense(
                payback,
                def_cfg.max_payback_cycles,
                def_cfg.min_annualized_funding_apr_pct,
            )
        )

        semi_auto = False
        semi_reason = ""
        if (
            force_mexc_semi_auto_check
            and fut_venue.exchange == "mexc"
            and norm.apr_pct >= self._config.strategies.arbitrage_v2.semi_auto_mexc_futures_threshold_apr_pct
        ):
            semi_auto = True
            semi_reason = (
                f"MEXC Futures API charges 0.06%/0.08% fee; execute SHORT manually on MEXC Web/App "
                f"for 0% promo fee (Raw APR {norm.apr_pct:.1f}%, Spot MEXC 0% Maker)."
            )

        long_leg = ArbitrageLegSpec(
            exchange=spot_venue.exchange,
            symbol=symbol,
            market_type=MarketType.SPOT,
            side=OrderSide.BUY,
            order_type=OrderType.LIMIT_MAKER if prefer_maker else OrderType.MARKET,
            vwap_price=long_est.vwap_price,
            quantity=long_est.filled_base_qty,
            notional_usd=notional_usd,
            fee_rate=long_fee,
            slippage_bps=long_est.slippage_bps,
            leverage=1.0,
        )
        short_leg = ArbitrageLegSpec(
            exchange=fut_venue.exchange,
            symbol=symbol,
            market_type=MarketType.FUTURES,
            side=OrderSide.SELL,
            order_type=OrderType.LIMIT_MAKER if prefer_maker else OrderType.MARKET,
            vwap_price=short_est.vwap_price,
            quantity=short_est.filled_base_qty,
            notional_usd=notional_usd,
            fee_rate=short_fee,
            slippage_bps=short_est.slippage_bps,
            leverage=min(2.0, self._config.risk.leverage.arbitrage_max_leverage),
        )

        # Layer 3: Legging Plan attached cleanly as metadata check
        plan = build_maker_taker_execution_plan(long_leg, short_leg)
        checks.append(
            DefenseCheckResult(
                layer="L3_LEGGING_PLAN",
                passed=True,
                severity=DefenseSeverity.PASS,
                message=plan.rationale,
            )
        )

        severity, auto_ok = self._aggregate_severity(checks)
        if semi_auto:
            # Force manual/semi-auto recommendation for MEXC Futures high-APR promo capture
            auto_ok = False

        net_spread_pct = round(spread_pct - payback.total_friction_pct, 4)
        return ArbitrageOpportunity(
            symbol=symbol,
            tier=tier,
            strategy_kind=StrategyKind.ARBITRAGE_FUNDING,
            long_leg=long_leg,
            short_leg=short_leg,
            spread_pct=round(spread_pct, 4),
            net_spread_pct=net_spread_pct,
            funding_diff_daily_pct=round(norm.daily_yield_pct, 5),
            funding_apr_pct=norm.apr_pct,
            net_apr_pct=payback.net_apr_pct,
            payback_cycles=payback.payback_cycles,
            min_24h_volume_usd=min(spot_venue.ticker.volume_24h_usd, fut_venue.ticker.volume_24h_usd),
            stability_score=norm.stability_score,
            semi_auto_recommended=semi_auto,
            semi_auto_reason=semi_reason,
            defense_checks=checks,
            overall_severity=severity,
            auto_executable=auto_ok,
            is_synthetic=spot_venue.is_synthetic or fut_venue.is_synthetic,
        )

    def _evaluate_cross_futures_pair(
        self,
        symbol: str,
        venue_a: MarketVenueSnapshot,
        venue_b: MarketVenueSnapshot,
        notional_usd: float,
        now: datetime,
    ) -> Optional[ArbitrageOpportunity]:
        if venue_a.funding is None or venue_b.funding is None:
            return None

        # Choose orientation: Buy cheaper futures (Long), Sell pricier futures (Short)
        mid_a = venue_a.orderbook.mid_price
        mid_b = venue_b.orderbook.mid_price
        if mid_a <= 0.0 or mid_b <= 0.0:
            return None

        long_v, short_v = (venue_a, venue_b) if mid_a <= mid_b else (venue_b, venue_a)
        prefer_maker = self._config.strategies.arbitrage_v2.prefer_maker_entry
        def_cfg = self._config.risk.emergency_and_defenses

        long_est = estimate_vwap_execution(long_v.orderbook, OrderSide.BUY, notional_usd)
        short_est = estimate_vwap_execution(short_v.orderbook, OrderSide.SELL, notional_usd)
        if long_est.vwap_price <= 0.0 or short_est.vwap_price <= 0.0:
            return None

        spread_pct = ((short_est.vwap_price - long_est.vwap_price) / long_est.vwap_price) * 100.0
        norm_long = normalize_funding(long_v.funding, now=now)
        norm_short = normalize_funding(short_v.funding, now=now)
        # Net daily funding earned: Short receives positive funding, Long pays positive funding
        funding_diff_daily_pct = norm_short.daily_yield_pct - norm_long.daily_yield_pct
        funding_apr_pct = funding_diff_daily_pct * 365.0

        # Filter out completely unremarkable pairs to keep Radar focused
        if spread_pct < 0.12 and funding_apr_pct < 12.0:
            return None

        checks: List[DefenseCheckResult] = [
            evaluate_liquidity_defense(long_est, long_v.ticker.volume_24h_usd, def_cfg, "LONG_FUT"),
            evaluate_liquidity_defense(short_est, short_v.ticker.volume_24h_usd, def_cfg, "SHORT_FUT"),
            evaluate_funding_stability_defense(
                min(norm_long.stability_score, norm_short.stability_score),
                self._config.strategies.arbitrage_v2.min_funding_stability_score,
                spike_zscore=norm_short.spike_zscore if abs(norm_short.spike_zscore) >= abs(norm_long.spike_zscore) else norm_long.spike_zscore,
            ),
            evaluate_spread_anomaly_defense(spread_pct, def_cfg.max_spread_anomaly_pct),
        ]

        long_fee = self._get_fee(long_v.exchange, MarketType.FUTURES, maker=prefer_maker)
        short_fee = self._get_fee(short_v.exchange, MarketType.FUTURES, maker=prefer_maker)
        eff_periods = max(norm_long.periods_per_day, norm_short.periods_per_day)

        payback = analyze_funding_payback(
            long_fee_rate=long_fee,
            short_fee_rate=short_fee,
            long_slippage_bps=long_est.slippage_bps,
            short_slippage_bps=short_est.slippage_bps,
            funding_diff_daily_pct=max(0.0, funding_diff_daily_pct),
            periods_per_day=eff_periods,
            max_payback_cycles=def_cfg.max_payback_cycles,
            min_net_apr_pct=def_cfg.min_annualized_funding_apr_pct,
        )

        net_spread_pct = round(spread_pct - payback.total_friction_pct, 4)
        spread_viable = net_spread_pct >= def_cfg.min_cross_spread_net_edge_pct
        if spread_viable or payback.is_viable:
            checks.append(
                DefenseCheckResult(
                    layer="L5_DUAL_EDGE",
                    passed=True,
                    severity=DefenseSeverity.PASS,
                    message=(
                        f"Dual-edge OK: Net Spread {net_spread_pct:.3f}% + "
                        f"Net Funding APR {payback.net_apr_pct:.1f}%."
                    ),
                )
            )
        else:
            checks.append(
                DefenseCheckResult(
                    layer="L5_DUAL_EDGE",
                    passed=False,
                    severity=DefenseSeverity.BLOCKED,
                    message=(
                        f"Insufficient edge after {payback.total_friction_pct:.3f}% friction "
                        f"(Net Spread {net_spread_pct:.3f}%, Net APR {payback.net_apr_pct:.1f}%)."
                    ),
                )
            )

        lev = min(2.0, self._config.risk.leverage.arbitrage_max_leverage)
        long_leg = ArbitrageLegSpec(
            exchange=long_v.exchange,
            symbol=symbol,
            market_type=MarketType.FUTURES,
            side=OrderSide.BUY,
            order_type=OrderType.LIMIT_MAKER if prefer_maker else OrderType.MARKET,
            vwap_price=long_est.vwap_price,
            quantity=long_est.filled_base_qty,
            notional_usd=notional_usd,
            fee_rate=long_fee,
            slippage_bps=long_est.slippage_bps,
            leverage=lev,
        )
        short_leg = ArbitrageLegSpec(
            exchange=short_v.exchange,
            symbol=symbol,
            market_type=MarketType.FUTURES,
            side=OrderSide.SELL,
            order_type=OrderType.LIMIT_MAKER if prefer_maker else OrderType.MARKET,
            vwap_price=short_est.vwap_price,
            quantity=short_est.filled_base_qty,
            notional_usd=notional_usd,
            fee_rate=short_fee,
            slippage_bps=short_est.slippage_bps,
            leverage=lev,
        )

        plan = build_maker_taker_execution_plan(long_leg, short_leg)
        checks.append(
            DefenseCheckResult(
                layer="L3_LEGGING_PLAN",
                passed=True,
                severity=DefenseSeverity.PASS,
                message=plan.rationale,
            )
        )

        severity, auto_ok = self._aggregate_severity(checks)
        semi_auto = "mexc" in (long_v.exchange, short_v.exchange) and severity == DefenseSeverity.PASS
        if semi_auto:
            auto_ok = False
        semi_reason = (
            "MEXC Futures leg detected: consider manual execution on MEXC Web/App for 0% promo fee."
            if semi_auto
            else ""
        )

        return ArbitrageOpportunity(
            symbol=symbol,
            tier=ArbTier.TIER3_CROSS_FUTURES,
            strategy_kind=StrategyKind.ARBITRAGE_SPREAD,
            long_leg=long_leg,
            short_leg=short_leg,
            spread_pct=round(spread_pct, 4),
            net_spread_pct=net_spread_pct,
            funding_diff_daily_pct=round(funding_diff_daily_pct, 5),
            funding_apr_pct=round(funding_apr_pct, 2),
            net_apr_pct=payback.net_apr_pct,
            payback_cycles=payback.payback_cycles,
            min_24h_volume_usd=min(long_v.ticker.volume_24h_usd, short_v.ticker.volume_24h_usd),
            stability_score=min(norm_long.stability_score, norm_short.stability_score),
            semi_auto_recommended=semi_auto,
            semi_auto_reason=semi_reason,
            defense_checks=checks,
            overall_severity=severity,
            auto_executable=auto_ok,
            is_synthetic=long_v.is_synthetic or short_v.is_synthetic,
        )

    @staticmethod
    def _aggregate_severity(checks: List[DefenseCheckResult]) -> Tuple[DefenseSeverity, bool]:
        severities = [c.severity for c in checks]
        if DefenseSeverity.RED_ALERT in severities:
            return DefenseSeverity.RED_ALERT, False
        if DefenseSeverity.BLOCKED in severities:
            return DefenseSeverity.BLOCKED, False
        if DefenseSeverity.WARNING in severities:
            return DefenseSeverity.WARNING, True
        return DefenseSeverity.PASS, True

    @staticmethod
    def opportunity_to_ticket(opp: ArbitrageOpportunity, mode: ExecutionMode) -> TradeTicket:
        fee_pct = round(2.0 * (opp.long_leg.fee_rate + opp.short_leg.fee_rate) * 100.0, 4)
        tier_label = {
            ArbTier.TIER1_SAME_EXCHANGE_UTA: "Tier 1 Unified Margin",
            ArbTier.TIER2_HYBRID_MEXC_SPOT: "Tier 2 MEXC 0% Spot Hybrid",
            ArbTier.TIER3_CROSS_FUTURES: "Tier 3 Cross-Exchange Futures",
        }[opp.tier]
        return TradeTicket(
            strategy_kind=opp.strategy_kind,
            mode=mode,
            symbol=opp.symbol,
            title=f"{tier_label}: LONG {opp.long_leg.exchange.upper()} ({opp.long_leg.market_type.value}) / SHORT {opp.short_leg.exchange.upper()} ({opp.short_leg.market_type.value})",
            side=PositionSide.DELTA_NEUTRAL,
            primary_exchange=opp.long_leg.exchange,
            secondary_exchange=opp.short_leg.exchange,
            entry_price=opp.long_leg.vwap_price,
            secondary_entry_price=opp.short_leg.vwap_price,
            notional_usd=opp.long_leg.notional_usd,
            quantity=opp.long_leg.quantity,
            leverage=max(opp.long_leg.leverage, opp.short_leg.leverage),
            estimated_fee_pct=fee_pct,
            expected_edge_pct=round(max(opp.net_spread_pct, opp.funding_diff_daily_pct), 4),
            payback_cycles=opp.payback_cycles,
            semi_auto_manual_hint=opp.semi_auto_reason,
            defense_severity=opp.overall_severity,
            defense_summary=[f"[{c.severity.value.upper()}] {c.message}" for c in opp.defense_checks],
        )
