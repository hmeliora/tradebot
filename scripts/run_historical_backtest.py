#!/usr/bin/env python3
"""1-Year Live Historical Backtest Runner (100% Real Exchange OHLCV + Atomic CSV Cache — Zero Mock).

Downloads real historical 15m and 5m candles across up to 365 days from live exchange public APIs
with polite rate-limit pacing, caches them in `data/history/`, derives exact 1h candles via local
OHLCV resampling, and runs the O(N) causal BacktestEngine across all 3 directional strategies.
"""

from __future__ import annotations

import argparse
import asyncio
import sys
import time
from pathlib import Path
from typing import List

ROOT_DIR = Path(__file__).resolve().parents[1]
SRC_DIR = ROOT_DIR / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from binhphap.config.settings import AppConfig, EnvSettings
from binhphap.exchanges.historical_store import resample_candles
from binhphap.exchanges.market_hub import MarketDataHub
from binhphap.execution.backtest_engine import BacktestEngine


async def run_live_backtests(
    exchange: str,
    symbols: List[str],
    capital_usd: float,
    days: int,
    m5_days: int,
    pace_delay: float,
) -> int:
    env = EnvSettings(ALLOW_SYNTHETIC_FALLBACK=False)
    config = AppConfig.load(root_dir=ROOT_DIR, env=env)
    hub = MarketDataHub(config, allow_synthetic_fallback=False)
    engine = BacktestEngine(config)

    print("=== TRADE PRO MAX — 1-YEAR LIVE HISTORICAL BACKTEST (ZERO MOCK) ===")
    print(
        f"Exchange: {exchange.upper()} | Capital: ${capital_usd:,.0f} | "
        f"Window: {days}d (M15/H1) / {m5_days}d (M5) | Pace: {pace_delay:.2f}s/page | "
        f"Symbols: {', '.join(symbols)}\n"
    )

    any_ok = False
    try:
        for sym in symbols:
            t_fetch = time.perf_counter()
            if m5_days >= days:
                c5m = await hub.fetch_ohlcv_history_days(
                    exchange, sym, "5m", days=days, pace_delay_seconds=pace_delay
                )
                c15m = resample_candles(c5m, "15m") if c5m else []
                c1h = resample_candles(c5m, "1h") if c5m else []
            else:
                c15m = await hub.fetch_ohlcv_history_days(
                    exchange, sym, "15m", days=days, pace_delay_seconds=pace_delay
                )
                c1h = resample_candles(c15m, "1h") if c15m else []
                c5m = await hub.fetch_ohlcv_history_days(
                    exchange, sym, "5m", days=m5_days, pace_delay_seconds=pace_delay
                )
            fetch_sec = time.perf_counter() - t_fetch

            if len(c1h) < 80 or len(c15m) < 80 or len(c5m) < 80:
                print(
                    f"[OFFLINE] {sym}: Khong tai duoc nen lich su that tu {exchange.upper()} "
                    f"(1h={len(c1h)}, 15m={len(c15m)}, 5m={len(c5m)})."
                )
                continue

            any_ok = True
            t0 = c15m[0].timestamp.strftime("%Y-%m-%d %H:%M")
            t1 = c15m[-1].timestamp.strftime("%Y-%m-%d %H:%M")
            t_bt = time.perf_counter()
            report = engine.run_comparison(
                exchange=exchange,
                symbol=sym,
                candles_1h=c1h,
                candles_15m=c15m,
                candles_5m=c5m,
                initial_capital_usd=capital_usd,
                is_synthetic=False,
            )
            bt_sec = time.perf_counter() - t_bt

            print(
                f"--- {sym} | Real Window: {t0} -> {t1} UTC "
                f"(H1={len(c1h):,}, M15={len(c15m):,}, M5={len(c5m):,} | fetch={fetch_sec:.1f}s, O(N) calc={bt_sec:.2f}s) ---"
            )
            print(
                f"{'Strategy':<22} {'TF':<4} {'Trades':>6} {'Win%':>6} {'PF':>6} "
                f"{'Net PnL':>10} {'Return%':>8} {'Fees+Slip':>10} {'MaxDD%':>7} {'FeeDrag':>8}"
            )
            for res in report.results:
                m = res.metrics
                print(
                    f"{res.strategy_kind.value:<22} {res.timeframe:<4} {m.total_trades:>6d} "
                    f"{m.win_rate_pct:>5.1f}% {m.profit_factor:>6.2f} "
                    f"{m.net_pnl_usd:>+10.2f} {m.net_return_pct:>+7.2f}% "
                    f"{(m.total_fees_usd + m.total_slippage_usd):>10.2f} "
                    f"{m.max_drawdown_pct:>6.2f}% {m.fee_drag_pct:>7.1f}%"
                )
            print(f"Verdict: {report.verdict}\n")
    finally:
        await hub.close()

    return 0 if any_ok else 2


def main() -> int:
    if sys.platform == "win32":
        asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())
    if hasattr(sys.stdout, "reconfigure"):
        try:
            sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass
    parser = argparse.ArgumentParser(description="Run 100% live 1-year historical backtest (zero mock).")
    parser.add_argument("--exchange", default="mexc", help="Exchange ID (mexc, bybit, binance, okx)")
    parser.add_argument(
        "--symbols",
        default="BTC/USDT,SOL/USDT",
        help="Comma-separated symbols to backtest",
    )
    parser.add_argument("--capital", type=float, default=10000.0, help="Initial capital USD")
    parser.add_argument("--days", type=int, default=365, help="Days of real history for M15/H1 (up to 365)")
    parser.add_argument(
        "--m5-days",
        type=int,
        default=90,
        help="Days of real history for M5 Maker Scalp (set equal to --days for full 1-year M5)",
    )
    parser.add_argument("--pace", type=float, default=0.12, help="Polite delay seconds between exchange API pages")
    args = parser.parse_args()

    symbols = [s.strip().upper() for s in args.symbols.split(",") if s.strip()]
    return asyncio.run(
        run_live_backtests(
            exchange=args.exchange.lower(),
            symbols=symbols,
            capital_usd=args.capital,
            days=max(3, min(365, args.days)),
            m5_days=max(3, min(365, args.m5_days)),
            pace_delay=max(0.0, args.pace),
        )
    )


if __name__ == "__main__":
    raise SystemExit(main())
