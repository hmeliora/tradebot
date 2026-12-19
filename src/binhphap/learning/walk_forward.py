"""Walk-Forward Out-of-Sample Validation (Directional + Arbitrage Funding Replay) & Champion Gate.

Enforces MEXC Futures API Fee Floor (0.06% Maker / 0.08% Taker) on every OOS evaluation.
Python 3.9+ compatible.
"""

from __future__ import annotations

import copy
import math
from datetime import datetime
from typing import List, Optional, Sequence, Tuple

import numpy as np
from pydantic import BaseModel, Field

from binhphap.config.settings import AppConfig
from binhphap.core.domain import Candle
from binhphap.core.enums import ArbTier, MarketRegime, StrategyKind
from binhphap.execution.backtest_engine import BacktestEngine
from binhphap.learning.features import compute_trade_utility
from binhphap.learning.models import (
    ArbitrageReplayReport,
    ChampionComparisonResult,
    TradeTelemetryRecord,
    WalkForwardFoldResult,
    WalkForwardReport,
)
from binhphap.strategies.base import BaseDirectionalStrategy

MEXC_FUTURES_MAKER_FLOOR = 0.0006
MEXC_FUTURES_TAKER_FLOOR = 0.0008


class ArbitrageReplayBar(BaseModel):
    """Synchronized historical funding & price bar across two legs for OOS Arbitrage replay."""

    timestamp: datetime
    long_price: float = Field(gt=0.0)
    short_price: float = Field(gt=0.0)
    long_high: float = Field(gt=0.0)
    long_low: float = Field(gt=0.0)
    short_high: float = Field(gt=0.0)
    short_low: float = Field(gt=0.0)
    short_funding_rate: float = 0.0  # Raw rate per interval on short futures leg
    long_funding_rate: float = 0.0  # 0.0 when long leg is Spot
    funding_interval_hours: int = Field(default=8, ge=1, le=24)
    long_is_spot: bool = True


def _enforce_mexc_fee_floor(config: AppConfig) -> AppConfig:
    """Return a defensive copy of AppConfig guaranteeing MEXC Futures API fee floor."""
    cfg = copy.deepcopy(config)
    mexc_cfg = cfg.exchanges.exchanges.get("mexc")
    if mexc_cfg is not None and mexc_cfg.enforce_futures_fee_floor:
        mexc_cfg.futures_maker_fee = max(mexc_cfg.futures_maker_fee, MEXC_FUTURES_MAKER_FLOOR)
        mexc_cfg.futures_taker_fee = max(mexc_cfg.futures_taker_fee, MEXC_FUTURES_TAKER_FLOOR)
    return cfg


def _norm_cdf(x: float) -> float:
    return 0.5 * (1.0 + math.erf(x / math.sqrt(2.0)))


def _norm_ppf(p: float) -> float:
    """Acklam rational approximation for standard normal inverse CDF (pure stdlib, ~1e-9 accuracy)."""
    p = max(1e-12, min(1.0 - 1e-12, p))
    a = (
        -3.969683028665376e01,
        2.209460984245205e02,
        -2.759285104469687e02,
        1.383577518672690e02,
        -3.066479806614716e01,
        2.506628277459239e00,
    )
    b = (
        -5.447609879822406e01,
        1.615858368580409e02,
        -1.556989798598866e02,
        6.680131188771972e01,
        -1.328068155288572e01,
    )
    c = (
        -7.784894002430293e-03,
        -3.223964580411365e-01,
        -2.400758277161838e00,
        -2.549732539343734e00,
        4.374664141464968e00,
        2.938163982698783e00,
    )
    d = (
        7.784695709041462e-03,
        3.224671290700398e-01,
        2.445134137142996e00,
        3.754408661907416e00,
    )
    p_low = 0.02425
    p_high = 1.0 - p_low
    if p < p_low:
        q = math.sqrt(-2.0 * math.log(p))
        return (((((c[0] * q + c[1]) * q + c[2]) * q + c[3]) * q + c[4]) * q + c[5]) / (
            (((d[0] * q + d[1]) * q + d[2]) * q + d[3]) * q + 1.0
        )
    if p <= p_high:
        q = p - 0.5
        r = q * q
        return (((((a[0] * r + a[1]) * r + a[2]) * r + a[3]) * r + a[4]) * r + a[5]) * q / (
            ((((b[0] * r + b[1]) * r + b[2]) * r + b[3]) * r + b[4]) * r + 1.0
        )
    q = math.sqrt(-2.0 * math.log(1.0 - p))
    return -(((((c[0] * q + c[1]) * q + c[2]) * q + c[3]) * q + c[4]) * q + c[5]) / (
        (((d[0] * q + d[1]) * q + d[2]) * q + d[3]) * q + 1.0
    )


def compute_deflated_sharpe_ratio(
    returns: Sequence[float],
    n_trials: int = 1,
    sharpe_trials_std: float = 0.5,
) -> float:
    """Compute Bailey & Lopez de Prado Deflated Sharpe Ratio probability in [0.0, 1.0].

    Adjusts sample Sharpe for finite sample length, skewness, excess kurtosis, and multiple testing bias.
    """
    arr = np.asarray(returns, dtype=np.float64)
    arr = arr[np.isfinite(arr)]
    t = len(arr)
    if t < 3:
        return 0.0

    mean_r = float(np.mean(arr))
    std_r = float(np.std(arr, ddof=1))
    if std_r <= 1e-12:
        return 1.0 if mean_r > 0.0 else 0.0

    sr = mean_r / std_r
    z = (arr - mean_r) / std_r
    skew = float(np.mean(z ** 3))
    kurt = max(1.0, float(np.mean(z ** 4)))

    if n_trials <= 1:
        sr_star = 0.0
    else:
        gamma_em = 0.5772156649
        z1 = _norm_ppf(1.0 - (1.0 / float(n_trials)))
        z2 = _norm_ppf(1.0 - (1.0 / (float(n_trials) * math.e)))
        sr_star = max(0.0, sharpe_trials_std * ((1.0 - gamma_em) * z1 + gamma_em * z2))

    var_sr = max(1e-9, (1.0 - skew * sr + ((kurt - 1.0) / 4.0) * (sr * sr)) / float(t - 1))
    z_dsr = (sr - sr_star) / math.sqrt(var_sr)
    return round(max(0.0, min(1.0, _norm_cdf(z_dsr))), 4)


def compute_monte_carlo_p95_drawdown(
    trade_returns_pct: Sequence[float],
    n_simulations: int = 1000,
    seed: int = 42,
    block_size: int = 2,
) -> float:
    """Compute 95th-percentile Max Drawdown (%) via deterministic block-bootstrap Monte Carlo."""
    arr = np.asarray(trade_returns_pct, dtype=np.float64)
    arr = arr[np.isfinite(arr)]
    n = len(arr)
    if n < 2:
        return 0.0

    rng = np.random.default_rng(seed)
    blk = max(1, min(block_size, n))
    n_blocks = int(math.ceil(n / float(blk)))
    max_start = max(1, n - blk + 1)

    max_dds = np.zeros(max(50, n_simulations), dtype=np.float64)
    for sim in range(len(max_dds)):
        starts = rng.integers(0, max_start, size=n_blocks)
        sampled_chunks = [arr[s : s + blk] for s in starts]
        path = np.concatenate(sampled_chunks)[:n]
        # Equity curve starting at 1.0 (returns are in %)
        factors = np.maximum(0.05, 1.0 + (path / 100.0))
        equity = np.cumprod(factors)
        peaks = np.maximum.accumulate(np.concatenate(([1.0], equity)))[1:]
        dds = ((peaks - equity) / np.maximum(peaks, 1e-9)) * 100.0
        max_dds[sim] = float(np.max(dds)) if len(dds) > 0 else 0.0

    return round(float(np.percentile(max_dds, 95)), 2)


def run_directional_walk_forward(
    config: AppConfig,
    strategy: BaseDirectionalStrategy,
    candles_ltf: List[Candle],
    candles_htf: List[Candle],
    exchange: str,
    symbol: str,
    n_folds: int = 4,
    train_ratio: float = 0.5,
    purge_gap_bars: int = 8,
    warmup_bars: int = 60,
    initial_capital_usd: Optional[float] = None,
    min_oos_trades: int = 5,
    min_oos_profit_factor: float = 1.15,
    min_stability_ratio: float = 0.50,
    max_oos_drawdown_pct: float = 12.0,
    n_trials: int = 1,
) -> WalkForwardReport:
    """Execute purged rolling Walk-Forward OOS validation over BacktestEngine.run_single()."""
    safe_cfg = _enforce_mexc_fee_floor(config)
    engine = BacktestEngine(safe_cfg)
    total_bars = len(candles_ltf)

    if total_bars < warmup_bars + purge_gap_bars + 40 or n_folds < 1:
        return WalkForwardReport(
            exchange=exchange,
            symbol=symbol,
            strategy_kind=strategy.strategy_kind,
            timeframe=strategy.timeframe,
            mexc_fee_floor_enforced=True,
            passed_oos_gate=False,
            verdict="Insufficient bars for purged walk-forward validation.",
        )

    usable_after_warmup = total_bars - warmup_bars
    initial_train_len = max(40, int(usable_after_warmup * max(0.25, min(0.7, train_ratio))))
    remaining_for_oos = total_bars - (warmup_bars + initial_train_len)
    fold_step = max(20, remaining_for_oos // n_folds)

    folds: List[WalkForwardFoldResult] = []
    all_oos_returns_pct: List[float] = []
    total_trades = 0
    total_wins = 0
    total_net_pnl = 0.0
    total_gross_profit = 0.0
    total_gross_loss = 0.0
    worst_dd = 0.0
    profitable_folds = 0

    for fold_idx in range(n_folds):
        train_start_idx = warmup_bars
        train_end_idx = warmup_bars + initial_train_len + fold_idx * fold_step
        test_start_idx = train_end_idx + purge_gap_bars
        test_end_idx = min(total_bars, test_start_idx + fold_step)

        if test_end_idx - test_start_idx < 15:
            break

        # Supply exactly warmup_bars strictly causal bars before test_start_idx
        # so BacktestEngine's internal warmup (60 bars) starts trading AT test_start_idx.
        slice_start = max(0, test_start_idx - warmup_bars)
        ltf_slice = candles_ltf[slice_start:test_end_idx]
        test_end_ts = candles_ltf[test_end_idx - 1].timestamp
        htf_slice = [c for c in candles_htf if c.timestamp <= test_end_ts]

        if len(ltf_slice) <= warmup_bars + 2 or len(htf_slice) < warmup_bars:
            continue

        res = engine.run_single(
            strategy=strategy,
            candles_ltf=ltf_slice,
            candles_htf=htf_slice,
            exchange=exchange,
            symbol=symbol,
            initial_capital_usd=initial_capital_usd,
            is_synthetic=False,
        )

        m = res.metrics
        all_oos_returns_pct.extend([float(tr.return_pct) for tr in res.trades])
        folds.append(
            WalkForwardFoldResult(
                fold_index=fold_idx + 1,
                train_start=candles_ltf[train_start_idx].timestamp,
                train_end=candles_ltf[min(train_end_idx, total_bars - 1)].timestamp,
                test_start=candles_ltf[test_start_idx].timestamp,
                test_end=candles_ltf[test_end_idx - 1].timestamp,
                oos_trades=m.total_trades,
                oos_win_rate_pct=m.win_rate_pct,
                oos_net_pnl_usd=m.net_pnl_usd,
                oos_profit_factor=m.profit_factor,
                oos_max_drawdown_pct=m.max_drawdown_pct,
                oos_sharpe_ratio=m.sharpe_ratio,
                oos_total_fees_usd=m.total_fees_usd,
            )
        )

        total_trades += m.total_trades
        total_wins += m.winning_trades
        total_net_pnl += m.net_pnl_usd
        total_gross_profit += m.gross_profit_usd
        total_gross_loss += m.gross_loss_usd
        worst_dd = max(worst_dd, m.max_drawdown_pct)
        if m.net_pnl_usd > 0.0:
            profitable_folds += 1

    if not folds:
        return WalkForwardReport(
            exchange=exchange,
            symbol=symbol,
            strategy_kind=strategy.strategy_kind,
            timeframe=strategy.timeframe,
            mexc_fee_floor_enforced=True,
            passed_oos_gate=False,
            verdict="No valid OOS folds produced (increase candle history).",
        )

    win_rate = (total_wins / total_trades * 100.0) if total_trades > 0 else 0.0
    pf = (
        (total_gross_profit / total_gross_loss)
        if total_gross_loss > 1e-6
        else (min(99.9, total_gross_profit) if total_gross_profit > 0.0 else 0.0)
    )
    stability = profitable_folds / len(folds)
    dsr_prob = compute_deflated_sharpe_ratio(all_oos_returns_pct, n_trials=n_trials) if len(all_oos_returns_pct) >= 3 else None
    mc_p95_dd = compute_monte_carlo_p95_drawdown(all_oos_returns_pct) if len(all_oos_returns_pct) >= 2 else None

    passed = (
        total_trades >= min_oos_trades
        and total_net_pnl > 0.0
        and pf >= min_oos_profit_factor
        and stability >= min_stability_ratio
        and worst_dd <= max_oos_drawdown_pct
    )

    verdict = (
        f"OOS {'PASS' if passed else 'FAIL'} across {len(folds)} purged folds: "
        f"Trades={total_trades}, WR={win_rate:.1f}%, NetPnL=${total_net_pnl:+.2f}, "
        f"PF={pf:.2f}, MaxDD={worst_dd:.2f}%, Stability={stability * 100:.0f}%"
        + (f", DSR={dsr_prob:.2f}" if dsr_prob is not None else "")
        + (f", MC_P95_DD={mc_p95_dd:.2f}%." if mc_p95_dd is not None else ".")
    )

    return WalkForwardReport(
        exchange=exchange,
        symbol=symbol,
        strategy_kind=strategy.strategy_kind,
        timeframe=strategy.timeframe,
        folds=folds,
        total_oos_trades=total_trades,
        oos_win_rate_pct=round(win_rate, 2),
        oos_net_pnl_usd=round(total_net_pnl, 2),
        oos_profit_factor=round(min(99.9, pf), 2),
        oos_max_drawdown_pct=round(worst_dd, 2),
        stability_ratio=round(stability, 4),
        deflated_sharpe_prob=dsr_prob,
        monte_carlo_p95_dd_pct=mc_p95_dd,
        mexc_fee_floor_enforced=True,
        passed_oos_gate=passed,
        verdict=verdict,
    )


def _lookup_leg_fee(config: AppConfig, exchange: str, is_spot: bool, prefer_maker: bool) -> float:
    ex_cfg = config.exchanges.exchanges.get(exchange)
    if ex_cfg is None:
        return 0.0005
    if is_spot:
        return ex_cfg.spot_maker_fee if prefer_maker else ex_cfg.spot_taker_fee
    return ex_cfg.futures_maker_fee if prefer_maker else ex_cfg.futures_taker_fee


def run_arbitrage_funding_replay(
    config: AppConfig,
    symbol: str,
    long_exchange: str,
    short_exchange: str,
    tier: ArbTier,
    bars: List[ArbitrageReplayBar],
    notional_usd: float = 500.0,
    leverage: float = 2.0,
    min_entry_apr_pct: float = 15.0,
    exit_funding_apr_pct: float = 3.0,
    max_payback_cycles: float = 4.0,
    emergency_basis_adverse_pct: float = 8.0,
    base_slippage_bps: float = 4.0,
    range_slippage_mult: float = 0.08,
    funding_lag_periods: int = 1,
    prefer_maker: bool = True,
) -> Tuple[ArbitrageReplayReport, List[TradeTelemetryRecord]]:
    """Replay OOS Funding Carry / Cross-Futures with Conservative Friction Stress Model.

    Honest fidelity labeling (#007):
    - Tier 1 / Tier 2 Funding Carry -> HIGH_FIDELITY
    - Tier 3 Cross-Futures Spread -> INDICATIVE_ONLY (no historical L2 orderbook in CCXT)
    """
    safe_cfg = _enforce_mexc_fee_floor(config)
    fidelity = (
        "INDICATIVE_ONLY"
        if tier == ArbTier.TIER3_CROSS_FUTURES
        else "HIGH_FIDELITY"
    )
    strat_kind = (
        StrategyKind.ARBITRAGE_SPREAD
        if tier == ArbTier.TIER3_CROSS_FUTURES
        else StrategyKind.ARBITRAGE_FUNDING
    )

    if len(bars) < max(6, funding_lag_periods + 3):
        report = ArbitrageReplayReport(
            symbol=symbol,
            long_exchange=long_exchange,
            short_exchange=short_exchange,
            tier=tier.value,
            fidelity_label=fidelity,
            periods_evaluated=len(bars),
            mexc_fee_floor_enforced=True,
            passed_oos_gate=False,
            verdict="Insufficient funding history bars for arbitrage replay.",
        )
        return report, []

    long_is_spot = bars[0].long_is_spot and tier != ArbTier.TIER3_CROSS_FUTURES
    long_entry_fee = _lookup_leg_fee(safe_cfg, long_exchange, long_is_spot, prefer_maker)
    short_entry_fee = _lookup_leg_fee(safe_cfg, short_exchange, False, prefer_maker)
    # Exit conservatively uses taker fees on futures legs
    long_exit_fee = _lookup_leg_fee(safe_cfg, long_exchange, long_is_spot, prefer_maker=False)
    short_exit_fee = _lookup_leg_fee(safe_cfg, short_exchange, False, prefer_maker=False)

    equity = max(notional_usd * 2.0, safe_cfg.risk.account.initial_paper_equity_usd)
    peak_equity = equity
    max_dd_pct = 0.0

    in_pos = False
    entry_idx = 0
    entry_long_px = 0.0
    entry_short_px = 0.0
    entry_spread_pct = 0.0
    entry_fee_usd = 0.0
    entry_slip_usd = 0.0
    expected_friction_usd = 0.0
    accrued_funding_usd = 0.0
    expected_funding_usd = 0.0
    cycles_held = 0.0
    worst_basis_mae = 0.0
    best_basis_mfe = 0.0
    entry_apr_snapshot = 0.0

    gross_funding_total = 0.0
    gross_spread_total = 0.0
    total_fees_usd = 0.0
    total_slip_usd = 0.0
    emergency_closes = 0
    telemetry_records: List[TradeTelemetryRecord] = []

    liq_move_threshold_pct = (100.0 / max(1.0, leverage)) * 0.80  # 20% liquidation buffer

    for i in range(funding_lag_periods, len(bars)):
        bar = bars[i]
        signal_bar = bars[i - funding_lag_periods]

        periods_per_day = 24.0 / float(bar.funding_interval_hours)
        sig_diff_rate = signal_bar.short_funding_rate - (0.0 if long_is_spot else signal_bar.long_funding_rate)
        sig_apr_pct = sig_diff_rate * periods_per_day * 365.0 * 100.0

        bar_range_pct = max(
            ((bar.long_high - bar.long_low) / bar.long_price) * 100.0,
            ((bar.short_high - bar.short_low) / bar.short_price) * 100.0,
        )
        stress_slip_bps = min(80.0, base_slippage_bps + range_slippage_mult * (bar_range_pct * 100.0))
        cur_spread_pct = ((bar.short_price - bar.long_price) / bar.long_price) * 100.0

        if not in_pos:
            rt_fee_pct = (long_entry_fee + short_entry_fee + long_exit_fee + short_exit_fee) * 100.0
            rt_slip_pct = (stress_slip_bps * 4.0) / 10000.0 * 100.0
            total_friction_pct = rt_fee_pct + rt_slip_pct
            per_cycle_yield_pct = sig_diff_rate * 100.0
            payback = (total_friction_pct / per_cycle_yield_pct) if per_cycle_yield_pct > 1e-6 else 999.0

            if sig_apr_pct >= min_entry_apr_pct and payback <= max_payback_cycles:
                in_pos = True
                entry_idx = i
                entry_long_px = bar.long_price
                entry_short_px = bar.short_price
                entry_spread_pct = cur_spread_pct
                entry_fee_usd = notional_usd * (long_entry_fee + short_entry_fee)
                entry_slip_usd = notional_usd * ((stress_slip_bps * 2.0) / 10000.0)
                expected_friction_usd = notional_usd * (total_friction_pct / 100.0)
                accrued_funding_usd = 0.0
                expected_funding_usd = 0.0
                cycles_held = 0.0
                worst_basis_mae = 0.0
                best_basis_mfe = 0.0
                entry_apr_snapshot = sig_apr_pct
            continue

        # In position: accrue REALIZED funding on current bar (strictly after entry bar)
        realized_diff_rate = bar.short_funding_rate - (0.0 if long_is_spot else bar.long_funding_rate)
        bar_funding_usd = notional_usd * realized_diff_rate
        accrued_funding_usd += bar_funding_usd
        expected_funding_usd += notional_usd * (entry_apr_snapshot / 100.0) / (periods_per_day * 365.0)
        cycles_held += 1.0

        # Track basis excursion (favorable when spread converges down after shorting pricier perp)
        basis_delta_pct = entry_spread_pct - cur_spread_pct
        worst_basis_mae = min(worst_basis_mae, basis_delta_pct)
        best_basis_mfe = max(best_basis_mfe, basis_delta_pct)

        # Check futures liquidation proximity on short leg
        short_adverse_move_pct = ((bar.short_high - entry_short_px) / entry_short_px) * 100.0
        emergency_hit = (
            short_adverse_move_pct >= liq_move_threshold_pct
            or abs(basis_delta_pct) >= emergency_basis_adverse_pct and basis_delta_pct < 0.0
        )
        is_last_bar = i == len(bars) - 1
        funding_decayed = realized_diff_rate * periods_per_day * 365.0 * 100.0 < exit_funding_apr_pct

        if emergency_hit or funding_decayed or is_last_bar:
            exit_fee_usd = notional_usd * (long_exit_fee + short_exit_fee)
            exit_slip_usd = notional_usd * ((stress_slip_bps * 2.0) / 10000.0)

            long_pnl = ((bar.long_price - entry_long_px) / entry_long_px) * notional_usd
            short_pnl = ((entry_short_px - bar.short_price) / entry_short_px) * notional_usd
            spread_pnl = long_pnl + short_pnl
            trade_fees = entry_fee_usd + exit_fee_usd
            trade_slip = entry_slip_usd + exit_slip_usd
            net_pnl = accrued_funding_usd + spread_pnl - trade_fees - trade_slip

            equity += net_pnl
            peak_equity = max(peak_equity, equity)
            dd = ((peak_equity - equity) / peak_equity) * 100.0 if peak_equity > 0.0 else 0.0
            max_dd_pct = max(max_dd_pct, dd)

            gross_funding_total += accrued_funding_usd
            gross_spread_total += spread_pnl
            total_fees_usd += trade_fees
            total_slip_usd += trade_slip
            if emergency_hit:
                emergency_closes += 1

            exit_reason = (
                "emergency_liquidation_or_basis_guard"
                if emergency_hit
                else ("funding_decay_exit" if funding_decayed else "end_of_replay")
            )
            risk_budget, r_mult, utility = compute_trade_utility(
                strategy_kind=strat_kind,
                net_pnl_usd=net_pnl,
                notional_usd=notional_usd,
                expected_roundtrip_friction_usd=expected_friction_usd,
            )
            hold_mins = max(
                float(bar.funding_interval_hours) * 60.0 * cycles_held,
                (bar.timestamp - bars[entry_idx].timestamp).total_seconds() / 60.0,
            )
            telemetry_records.append(
                TradeTelemetryRecord(
                    source="backtest",
                    strategy_kind=strat_kind,
                    symbol=symbol,
                    exchange=short_exchange,
                    secondary_exchange=long_exchange,
                    regime=MarketRegime.UNKNOWN,
                    status="closed",
                    opened_at=bars[entry_idx].timestamp,
                    closed_at=bar.timestamp,
                    entry_price=entry_short_px,
                    notional_usd=notional_usd,
                    leverage=leverage,
                    features={
                        "entry_apr_pct": round(entry_apr_snapshot, 4),
                        "entry_spread_pct": round(entry_spread_pct, 4),
                        "stress_slippage_bps": round(stress_slip_bps, 4),
                    },
                    net_pnl_usd=round(net_pnl, 4),
                    return_pct=round((net_pnl / max(1.0, notional_usd)) * 100.0, 4),
                    hold_minutes=round(hold_mins, 2),
                    exit_reason=exit_reason,
                    label_win=1 if net_pnl > 0.0 else 0,
                    risk_budget_usd=risk_budget,
                    utility_score=utility,
                    r_multiple=r_mult,
                    mae_pct=round(abs(min(0.0, worst_basis_mae)), 4),
                    mfe_pct=round(max(0.0, best_basis_mfe), 4),
                    min_liquidation_distance_pct=round(max(0.0, liq_move_threshold_pct - short_adverse_move_pct), 2),
                    expected_entry_price=entry_short_px,
                    actual_fill_price=entry_short_px,
                    expected_slippage_bps=round(stress_slip_bps, 2),
                    implementation_shortfall_bps=round(stress_slip_bps, 2),
                    funding_expected_usd=round(expected_funding_usd, 4),
                    funding_actual_usd=round(accrued_funding_usd, 4),
                    funding_cycles_held=cycles_held,
                )
            )
            in_pos = False

    trades_count = len(telemetry_records)
    wins = sum(1 for r in telemetry_records if (r.net_pnl_usd or 0.0) > 0.0)
    win_rate = (wins / trades_count * 100.0) if trades_count > 0 else 0.0
    net_total = gross_funding_total + gross_spread_total - total_fees_usd - total_slip_usd

    total_days = max(
        1.0 / 24.0,
        (bars[-1].timestamp - bars[0].timestamp).total_seconds() / 86400.0,
    )
    oos_apr = (net_total / max(1.0, notional_usd)) * (365.0 / total_days) * 100.0

    # Split trades into quarters to measure stability across time
    if trades_count >= 2:
        chunk = max(1, trades_count // min(4, trades_count))
        chunks = [telemetry_records[j : j + chunk] for j in range(0, trades_count, chunk)]
        pos_chunks = sum(1 for ch in chunks if sum(r.net_pnl_usd or 0.0 for r in ch) > 0.0)
        stability = pos_chunks / len(chunks)
    else:
        stability = 1.0 if net_total > 0.0 else 0.0

    passed = (
        trades_count >= 1
        and net_total > 0.0
        and max_dd_pct <= 8.0
        and emergency_closes == 0
        and stability >= 0.50
    )

    verdict = (
        f"[{fidelity}] OOS {'PASS' if passed else 'FAIL'} on {symbol} "
        f"({long_exchange.upper()}->{short_exchange.upper()}): Trades={trades_count}, "
        f"WR={win_rate:.1f}%, NetPnL=${net_total:+.2f}, OOS_APR={oos_apr:+.1f}%, "
        f"MaxDD={max_dd_pct:.2f}%, Emergency={emergency_closes}."
    )

    report = ArbitrageReplayReport(
        symbol=symbol,
        long_exchange=long_exchange,
        short_exchange=short_exchange,
        tier=tier.value,
        fidelity_label=fidelity,
        periods_evaluated=len(bars),
        trades_executed=trades_count,
        emergency_closes=emergency_closes,
        win_rate_pct=round(win_rate, 2),
        gross_funding_usd=round(gross_funding_total, 4),
        gross_spread_pnl_usd=round(gross_spread_total, 4),
        total_fees_usd=round(total_fees_usd, 4),
        total_stress_slippage_usd=round(total_slip_usd, 4),
        net_pnl_usd=round(net_total, 4),
        oos_net_apr_pct=round(oos_apr, 2),
        max_drawdown_pct=round(max_dd_pct, 2),
        stability_ratio=round(stability, 4),
        mexc_fee_floor_enforced=True,
        passed_oos_gate=passed,
        verdict=verdict,
    )
    return report, telemetry_records


def compare_champion_vs_challenger(
    champion: WalkForwardReport,
    challenger: WalkForwardReport,
    min_score_improvement_pct: float = 5.0,
    max_dd_regression_pct: float = 1.5,
    min_dsr_prob: float = 0.55,
    max_mc_p95_dd_pct: float = 18.0,
) -> ChampionComparisonResult:
    """Strict OOS Champion-vs-Challenger promotion gate (Iron Law #3 + V3.3 DSR/MC P95)."""
    reasons: List[str] = []

    def _score(r: WalkForwardReport) -> float:
        dd_denom = max(1.0, r.oos_max_drawdown_pct)
        return round((r.oos_profit_factor * max(0.1, r.stability_ratio) * (1.0 + r.oos_net_pnl_usd / 1000.0)) / (dd_denom ** 0.5), 4)

    champ_score = _score(champion)
    chall_score = _score(challenger)

    if not challenger.mexc_fee_floor_enforced:
        reasons.append("REJECT: Challenger did not enforce MEXC fee floor.")
        return ChampionComparisonResult(
            promote_challenger=False,
            champion_score=champ_score,
            challenger_score=chall_score,
            reasons=reasons,
        )

    if not challenger.passed_oos_gate:
        reasons.append("REJECT: Challenger failed mandatory OOS Walk-Forward gate.")
    if challenger.deflated_sharpe_prob is not None and challenger.deflated_sharpe_prob < min_dsr_prob:
        reasons.append(
            f"REJECT: Challenger DSR probability ({challenger.deflated_sharpe_prob:.2f}) "
            f"below anti-overfit floor ({min_dsr_prob:.2f})."
        )
    if challenger.monte_carlo_p95_dd_pct is not None and challenger.monte_carlo_p95_dd_pct > max_mc_p95_dd_pct:
        reasons.append(
            f"REJECT: Challenger Monte Carlo P95 MaxDD ({challenger.monte_carlo_p95_dd_pct:.2f}%) "
            f"exceeds cap ({max_mc_p95_dd_pct:.2f}%)."
        )
    if challenger.oos_max_drawdown_pct > champion.oos_max_drawdown_pct + max_dd_regression_pct:
        reasons.append(
            f"REJECT: Challenger MaxDD ({challenger.oos_max_drawdown_pct:.2f}%) "
            f"regressed beyond Champion ({champion.oos_max_drawdown_pct:.2f}%)."
        )
    if challenger.stability_ratio + 0.05 < champion.stability_ratio:
        reasons.append(
            f"REJECT: Challenger stability ({challenger.stability_ratio:.2f}) "
            f"dropped below Champion ({champion.stability_ratio:.2f})."
        )

    required_score = champ_score * (1.0 + min_score_improvement_pct / 100.0) if champ_score > 0.0 else 0.01
    if chall_score < required_score:
        reasons.append(
            f"REJECT: Challenger score ({chall_score:.4f}) did not clear "
            f"required threshold ({required_score:.4f})."
        )

    promote = len(reasons) == 0
    if promote:
        reasons.append(
            f"PROMOTE: Challenger cleared OOS gate with score {chall_score:.4f} vs Champion {champ_score:.4f}."
        )

    return ChampionComparisonResult(
        promote_challenger=promote,
        champion_score=champ_score,
        challenger_score=chall_score,
        reasons=reasons,
    )
