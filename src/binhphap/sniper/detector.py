"""Zero-interference M1/M3/M5 Manual Scalp Sniper V2 ("A+ ONLY — No Edge, No Trade").

Takes ONE M1 candle feed per symbol and resamples locally into M3, M5, M15 (zero extra API calls).
Implements 19 setups including a news-confirmed breakout, with a 6-Gate A+ Confluence Grader:
1. SFP_LIQUIDITY_SWEEP (M3/M5)
2. VWAP_EMA9_PULLBACK (M5 aligned with M15)
3. MICRO_FLUSH_RECLAIM (M1 panic flush reclaim)
4. FUNDING_COUNTDOWN_REBOUND (T-3m..T+12m around 00:00/08:00/16:00 UTC extreme funding)
17. NEWS_REACTION_BREAKOUT (fresh event + M1 range break + volume/orderflow confirmation)

Defenses built in:
- Strict Margin Safety (Cross account equity remains above maintenance at hard SL)
- Trend Day Disconnect Guard (blocks counter-trend reversals on one-way trend days)
- Spot-Perp Basis & Real-Time Liquidation Burst Confluence
- News & Macro Calendar Blackout Shield integration
- Self-Evaluating Hit-Rate Tracker auto-suspension
- Optional AI Devil's Advocate final veto (may ONLY confirm, caution, or REJECT)

100% backward-compatible with Contract #015. Python 3.9+ compatible.
"""

from __future__ import annotations

import logging
import math
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Set, Tuple

import numpy as np
import pandas as pd

from binhphap.config.models import StrategiesConfig
from binhphap.strategies.price_action import PriceAction
from binhphap.core.domain import BTCMacroContext, Candle
from binhphap.exchanges.historical_store import closed_candles
from binhphap.intel.feeds import AICaller
from binhphap.intel.models import NewsItem, NewsShieldDecision
from binhphap.intel.shield import NewsMacroShield, run_ai_devils_advocate
from binhphap.sniper.models import (
    APlusWaveResult,
    SniperSignal,
    SNIPER_SL_PRICE_MOVE,
    SNIPER_SL_ROE_PCT,
    SNIPER_STRATEGY_VERSION,
    SNIPER_TP_PRICE_MOVE,
    SNIPER_TP_ROE_PCT,
)
from binhphap.sniper.tracker import SniperHitRateTracker
from binhphap.sniper.trend import context as trend_state
from binhphap.sniper.entry_guard import executable_reward
from binhphap.sniper.countertrend import CounterWatch


def _candles_to_df(candles: List[Candle]) -> pd.DataFrame:
    if not candles:
        return pd.DataFrame(columns=["timestamp", "open", "high", "low", "close", "volume"])
    rows = [
        {
            "timestamp": c.timestamp if c.timestamp.tzinfo is not None else c.timestamp.replace(tzinfo=timezone.utc),
            "open": float(c.open),
            "high": float(c.high),
            "low": float(c.low),
            "close": float(c.close),
            "volume": float(c.volume),
        }
        for c in candles
    ]
    df = pd.DataFrame(rows).sort_values("timestamp").drop_duplicates("timestamp").reset_index(drop=True)
    return df


def _resample_ohlcv(df_m1: pd.DataFrame, minutes: int, closed_only: bool = False) -> Tuple[pd.DataFrame, bool]:
    """Resample M1 DataFrame to higher TF.

    When `closed_only=True`, drops any trailing incomplete bucket (preventing mid-candle
    repainting) and returns `just_closed=True` ONLY when the newest M1 bar completed
    that trailing bucket (preventing stale duplicate alerts on subsequent minutes).
    """
    if df_m1.empty:
        return df_m1.copy(), False
    indexed = df_m1.set_index("timestamp")
    rule = f"{minutes}min"
    agg = (
        indexed.resample(rule, label="left", closed="left")
        .agg({"open": "first", "high": "max", "low": "min", "close": "last", "volume": "sum"})
    )
    counts = indexed["close"].resample(rule, label="left", closed="left").count()
    agg = agg.dropna(subset=["open", "high", "low", "close"])
    counts = counts.reindex(agg.index).fillna(0)

    if not closed_only or agg.empty:
        return agg.reset_index(), True

    last_bucket_complete = int(counts.iloc[-1]) == minutes
    # Also discard leading/inner partial buckets caused by a short feed or gaps.
    agg = agg.loc[counts == minutes]
    return agg.reset_index(), last_bucket_complete


def _align_cross_asset(alt: pd.DataFrame, btc: pd.DataFrame):
    if alt.empty or btc.empty or alt.timestamp.iloc[-1] != btc.timestamp.iloc[-1]:
        return alt.iloc[:0], btc.iloc[:0]
    common = pd.DatetimeIndex(alt.timestamp).intersection(pd.DatetimeIndex(btc.timestamp)).sort_values()
    if len(common) > 1:
        gaps = np.flatnonzero(np.diff(common.asi8) != 60_000_000_000)
        if len(gaps):
            common = common[gaps[-1] + 1:]
    return (alt.set_index("timestamp").loc[common].reset_index(),
            btc.set_index("timestamp").loc[common].reset_index())


def _ema(series: pd.Series, period: int) -> pd.Series:
    return series.ewm(span=period, adjust=False).mean()


def _atr(df: pd.DataFrame, period: int = 14) -> pd.Series:
    prev_close = df["close"].shift(1)
    tr = pd.concat(
        [
            df["high"] - df["low"],
            (df["high"] - prev_close).abs(),
            (df["low"] - prev_close).abs(),
        ],
        axis=1,
    ).max(axis=1)
    return tr.ewm(alpha=1.0 / max(1, period), adjust=False).mean()


def _rolling_vwap(df: pd.DataFrame, window: int = 48) -> pd.Series:
    typical = (df["high"] + df["low"] + df["close"]) / 3.0
    pv = typical * df["volume"]
    vol_sum = df["volume"].rolling(window, min_periods=1).sum().replace(0.0, np.nan)
    return (pv.rolling(window, min_periods=1).sum() / vol_sum).fillna(typical)


def _adx(df: pd.DataFrame, period: int = 14) -> pd.Series:
    """Wilder ADX(14) for filtering low-trend chop/sideway markets."""
    high = df["high"].astype(float)
    low = df["low"].astype(float)
    close = df["close"].astype(float)
    up_move = high.diff()
    down_move = -low.diff()
    plus_dm = pd.Series(np.where((up_move > down_move) & (up_move > 0.0), up_move, 0.0), index=df.index)
    minus_dm = pd.Series(np.where((down_move > up_move) & (down_move > 0.0), down_move, 0.0), index=df.index)
    tr = pd.concat(
        [(high - low), (high - close.shift(1)).abs(), (low - close.shift(1)).abs()],
        axis=1,
    ).max(axis=1)
    atr_s = tr.ewm(alpha=1.0 / period, adjust=False, min_periods=period).mean().replace(0.0, np.nan)
    plus_di = 100.0 * plus_dm.ewm(alpha=1.0 / period, adjust=False, min_periods=period).mean() / atr_s
    minus_di = 100.0 * minus_dm.ewm(alpha=1.0 / period, adjust=False, min_periods=period).mean() / atr_s
    dx = (100.0 * (plus_di - minus_di).abs() / (plus_di + minus_di).replace(0.0, np.nan)).fillna(0.0)
    return dx.ewm(alpha=1.0 / period, adjust=False, min_periods=period).mean().fillna(0.0)


def _rsi(close: pd.Series, period: int = 14) -> pd.Series:
    """Wilder RSI(14) for dual price+RSI+CVD exhaustion divergence."""
    delta = close.astype(float).diff()
    gain = delta.clip(lower=0.0)
    loss = (-delta).clip(lower=0.0)
    avg_g = gain.ewm(alpha=1.0 / period, adjust=False, min_periods=period).mean()
    avg_l = loss.ewm(alpha=1.0 / period, adjust=False, min_periods=period).mean().replace(0.0, np.nan)
    rs = avg_g / avg_l
    rsi = 100.0 - (100.0 / (1.0 + rs))
    return rsi.fillna(50.0)


# V4.0 Quant Predator: 4 Strictly Orthogonal Strategy Schools (prevents double-counting same-family signals)
SETUP_SCHOOL_MAP: Dict[str, str] = {
    "SWING_RETEST": "STRUCTURE",
    "BTC_RELATIVE_BREAK": "STRUCTURE",
    "EQUAL_LEVEL_FAKEOUT": "LIQUIDITY",
    "VWAP_BAND_REVERSION": "LIQUIDITY",
    "MICRO_FLAG": "STRUCTURE",
    "COMPRESSION_FAKEOUT": "LIQUIDITY",
    # School 1: Structure & Expansion
    "VWAP_STRUCTURE_BREAKOUT": "STRUCTURE",
    "BREAK_AND_RETEST_FLIP": "STRUCTURE",
    "FVG_VWAP_MITIGATION": "STRUCTURE",
    "VOLATILITY_SQUEEZE_BREAKOUT": "STRUCTURE",
    "SESSION_ORB_BREAKOUT": "STRUCTURE",
    "VWAP_EMA9_PULLBACK": "STRUCTURE",
    # School 2: Liquidity & Range Boundaries
    "SFP_LIQUIDITY_SWEEP": "LIQUIDITY",
    "MICRO_FLUSH_RECLAIM": "LIQUIDITY",
    "VALUE_AREA_FAILED_AUCTION": "LIQUIDITY",
    "WHALE_WALL_BOUNCE": "LIQUIDITY",
    # School 3: Derivatives & Real Orderflow
    "CVD_ABSORPTION_REVERSAL": "ORDERFLOW",
    "OI_TRAPPED_SQUEEZE_CASCADE": "ORDERFLOW",
    "FUNDING_COUNTDOWN_REBOUND": "ORDERFLOW",
    "DUAL_RSI_CVD_DIVERGENCE": "ORDERFLOW",
    # School 4: Cross-Asset Statistical Relative Value
    "BTC_LEADER_ALT_LAGGARD": "CROSS_ASSET",
    "STAT_BTC_ZSCORE_SNAPBACK": "CROSS_ASSET",
    "NEWS_REACTION_BREAKOUT": "EVENT",
}


def get_setup_school(setup_name: str) -> str:
    return SETUP_SCHOOL_MAP.get(str(setup_name or "").upper().strip(), "STRUCTURE")


def _classify_m15_regime(df_m15: pd.DataFrame) -> str:
    """V4.0 Tier 2 Adaptive Regime Classifier using M15 ADX(14) + EMA9/EMA21 alignment.

    Returns 'TRENDING_BULL' | 'TRENDING_BEAR' | 'RANGING' | 'NEUTRAL'.
    """
    if len(df_m15) < 16:
        return "NEUTRAL"
    adx15 = float(_adx(df_m15, 14).iloc[-1])
    e9 = float(_ema(df_m15["close"], 9).iloc[-1])
    e21 = float(_ema(df_m15["close"], 21).iloc[-1])
    if adx15 >= 26.0:
        if e9 > e21 * 1.0008:
            return "TRENDING_BULL"
        if e9 < e21 * 0.9992:
            return "TRENDING_BEAR"
    if adx15 <= 18.0:
        return "RANGING"
    return "NEUTRAL"


def fuse_multi_school_signals(
    signals: List[SniperSignal],
    min_a_plus_score: float = 80.0,
) -> List[SniperSignal]:
    """V4.0 Tier 1 Multi-School S-Tier Fusion (4 Orthogonal Schools + Conflict Penalty).

    - Groups non-rejected signals by symbol & side.
    - If a symbol triggers BOTH LONG and SHORT setups simultaneously -> applies -10pt conflict penalty & blocks S-Tier.
    - If >= 2 DISTINCT orthogonal schools agree on the same (symbol, side) with zero opposing conflict:
      awards +9pt (2 schools) or +14pt (3+ schools), merges confluent_setups, and promotes to S-TIER when >= 90pt!
    """
    if not signals:
        return []

    by_symbol: Dict[str, List[SniperSignal]] = {}
    for sig in signals:
        by_symbol.setdefault(sig.symbol, []).append(sig)

    fused: List[SniperSignal] = []
    for _sym, group in by_symbol.items():
        valid = [s for s in group if s.grade != "REJECTED"]
        rejected = [s for s in group if s.grade == "REJECTED"]
        sides_present: Set[str] = {s.side.upper() for s in valid}
        has_conflict = len(sides_present) > 1

        by_side: Dict[str, List[SniperSignal]] = {}
        for s in valid:
            by_side.setdefault(s.side.upper(), []).append(s)

        for side_key, side_sigs in by_side.items():
            side_sigs.sort(key=lambda s: (s.confluence_score, s.confidence_score, executable_reward(s)), reverse=True)
            primary = side_sigs[0]
            unique_setups: List[str] = []
            seen_s: Set[str] = set()
            for s in side_sigs:
                for nm in (s.confluent_setups or [s.setup_name]):
                    if nm and nm not in seen_s:
                        seen_s.add(nm)
                        unique_setups.append(nm)
            distinct_schools: Set[str] = {get_setup_school(nm) for nm in unique_setups}
            n_schools = max(1, len(distinct_schools))

            passed = list(primary.passed_gates)
            failed = list(primary.failed_gates)
            score = float(primary.confluence_score)

            if has_conflict:
                score = round(max(0.0, score - 10.0), 1)
                failed.append("⚠️ Xung đột hướng giữa các bài đánh trên cùng cặp (-10đ · Khóa S-Tier)")
                grade = "A+" if score >= min_a_plus_score else ("A" if score >= 68.0 else "B")
                fused.append(
                    primary.model_copy(
                        update={
                            "grade": grade,
                            "confluence_score": score,
                            "passed_gates": passed,
                            "failed_gates": failed,
                            "confluent_setups": unique_setups,
                            "confluent_schools_count": 1,
                        }
                    )
                )
            elif n_schools >= 2:
                # Avoid double-adding fusion bonus if signal was already fused upstream
                already_fused = primary.confluent_schools_count >= 2
                bonus = 0.0 if already_fused else (14.0 if n_schools >= 3 else 9.0)
                score = round(min(100.0, score + bonus), 1)
                if bonus > 0.0:
                    schools_txt = " + ".join(sorted(distinct_schools))
                    passed.insert(
                        0,
                        f"💎 CỘNG HƯỞNG {n_schools} TRƯỜNG PHÁI ĐỘC LẬP (+{bonus:.0f}đ · {schools_txt}): {', '.join(unique_setups[:4])}",
                    )
                grade = "S" if score >= 90.0 else ("A+" if score >= min_a_plus_score else ("A" if score >= 68.0 else "B"))
                fused.append(
                    primary.model_copy(
                        update={
                            "grade": grade,
                            "confluence_score": score,
                            "passed_gates": passed,
                            "failed_gates": failed,
                            "confluent_setups": unique_setups,
                            "confluent_schools_count": n_schools,
                        }
                    )
                )
            else:
                fused.append(
                    primary.model_copy(
                        update={
                            "confluent_setups": unique_setups or [primary.setup_name],
                            "confluent_schools_count": max(1, primary.confluent_schools_count),
                        }
                    )
                )

        # Keep rejected items untouched only if caller passes them explicitly
        fused.extend(rejected)

    fused.sort(
        key=lambda s: (1 if s.grade == "S" else 0, s.confluent_schools_count, s.confluence_score, s.confidence_score, executable_reward(s)),
        reverse=True,
    )
    return fused


def _session_label(ts: datetime) -> str:
    t = ts if ts.tzinfo is not None else ts.replace(tzinfo=timezone.utc)
    hour = t.hour
    if 13 <= hour <= 17:
        return "LONDON_NY_OVERLAP"
    if 8 <= hour < 13:
        return "LONDON_OPEN"
    if 0 <= hour < 7:
        return "ASIA_RANGE"
    return "US_LATE"


def _detect_trend_day_direction(df_m15: pd.DataFrame) -> Optional[str]:
    """Detect one-way M15 Trend Day impulse to block suicidal counter-trend reversal fades.

    Returns 'BULL_TREND_DAY', 'BEAR_TREND_DAY', or None.
    """
    if len(df_m15) < 6:
        return None

    window = df_m15.iloc[-5:]
    atr_m15 = _atr(df_m15, 6)
    cur_atr = max(1e-9, float(atr_m15.iloc[-1]))

    opens = window["open"].to_numpy(dtype=float)
    closes = window["close"].to_numpy(dtype=float)
    highs = window["high"].to_numpy(dtype=float)
    lows = window["low"].to_numpy(dtype=float)

    green_bars = int(np.sum(closes > opens))
    red_bars = int(np.sum(closes < opens))
    net_move = float(closes[-1] - opens[0])
    total_range = float(np.sum(np.maximum(1e-9, highs - lows)))
    efficiency = abs(net_move) / max(1e-9, total_range)

    if green_bars >= 4 and net_move >= 2.0 * cur_atr and efficiency >= 0.72:
        return "BULL_TREND_DAY"
    if red_bars >= 4 and (-net_move) >= 2.0 * cur_atr and efficiency >= 0.72:
        return "BEAR_TREND_DAY"
    return None


def _minutes_from_8h_settlement(ts: datetime) -> float:
    """Signed minutes relative to nearest 8h funding settlement (00:00, 08:00, 16:00 UTC).

    Negative means BEFORE settlement (e.g. -2.0 = T-2m); positive means AFTER (e.g. +5.0 = T+5m).
    """
    t = ts.astimezone(timezone.utc) if ts.tzinfo is not None else ts.replace(tzinfo=timezone.utc)
    mins_in_day = t.hour * 60.0 + t.minute + t.second / 60.0
    settlements = (0.0, 480.0, 960.0, 1440.0)
    diffs = [mins_in_day - s for s in settlements]
    return min(diffs, key=lambda d: abs(d))


def _compute_safe_leverage_and_sizing(
    entry_mid: float,
    stop_loss: float,
    account_equity_usd: float,
    risk_pct: float = 0.35,
    margin_mode: str = "ISOLATED",
) -> Optional[Tuple[float, float, float, float]]:
    """Return (sl_dist_pct, suggested_leverage, notional_usd, margin_usd) or None if SL invalid.

    In CROSS mode, fixes leverage at 50x and sizes notional from the account risk budget.
    In ISOLATED mode, retains the prior liquidation-distance guard.
    """
    if entry_mid <= 0.0 or stop_loss <= 0.0:
        return None
    sl_frac = abs(entry_mid - stop_loss) / entry_mid
    # Reject ultra-tight noise SL (<0.12%). Preserve the legacy Isolated ceiling;
    # Cross Sniper permits its fixed 6% stop and rejects wider accidental values.
    max_sl_frac = SNIPER_SL_PRICE_MOVE if str(margin_mode).upper() == "CROSS" else 0.0450
    if sl_frac < 0.0012 or sl_frac > max_sl_frac + 1e-9:
        return None

    if str(margin_mode).upper() == "CROSS":
        safe_lev = 50.0
    else:
        raw_lev = math.floor(0.08 / sl_frac)
        safe_lev = float(max(3, min(20, raw_lev)))
        # Conservative isolated liq distance (~0.85 / lev) >= 5 * stop distance.
        while safe_lev > 3.0 and (0.85 / safe_lev) < (5.0 * sl_frac):
            safe_lev -= 1.0

    risk_usd = max(0.05, account_equity_usd * (risk_pct / 100.0))
    notional = min(risk_usd / sl_frac, account_equity_usd * 5.0)
    margin = notional / safe_lev
    return round(sl_frac * 100.0, 3), safe_lev, round(notional, 2), round(margin, 2)


def grade_sniper_signal(
    signal: SniperSignal,
    btc_context: Optional[BTCMacroContext] = None,
    news_decision: Optional[NewsShieldDecision] = None,
    hit_rate_tracker: Optional[SniperHitRateTracker] = None,
    trend_day_dir: Optional[str] = None,
    spot_perp_basis_bps: Optional[float] = None,
    funding_rate_8h: Optional[float] = None,
    liquidation_burst_usd: float = 0.0,
    cvd_snapshot: Optional[Dict[str, float]] = None,
    oi_delta_5m_pct: Optional[float] = None,
    pdh_price: Optional[float] = None,
    pdl_price: Optional[float] = None,
    regime_label: Optional[str] = None,
    min_a_plus_score: float = 80.0,
    defer_rr: bool = False,
    orderflow_history: Optional[Dict[str, float]] = None,
    candle_check: Optional[dict] = None,
) -> SniperSignal:
    """Apply the 6-Gate Autonomous 'A+ ONLY' Confluence Grader (0..100).

    Hard Veto Gates (any failure -> grade='REJECTED', score=0):
    - Self-Learning Hit-Rate Tracker setup suspension
    - Trend Day Disconnect (counter-trend reversal into a one-way M15 impulse)
    - Math safety violation (minimum executable reward or margin mode cushion failure)
    News is advisory only and never blocks a signal or subtracts confluence points.
    """
    side = signal.side.upper()
    passed: List[str] = []
    failed: List[str] = []
    hard_veto = False

    # --- Pillar 1: Setup Structure & Base Confidence (0..28) ---
    base_norm = max(0.0, min(1.0, (signal.confidence_score - 0.60) / 0.30))
    score = 17.0 + base_norm * 11.0
    passed.append(f"Cấu trúc {signal.setup_name} ({signal.confidence_score * 100:.0f}/100 điểm)")

    # --- Pillar 2: Orderflow OBI & Real-Time Liquidation Burst (0..20) ---
    aligned_obi = signal.obi if side == "LONG" else -signal.obi
    if aligned_obi >= 0.20:
        score += 13.0
        passed.append(f"Sổ lệnh OBI ủng hộ mạnh ({signal.obi:+.2f})")
    elif aligned_obi >= 0.05:
        score += 9.0
        passed.append(f"Sổ lệnh OBI đồng thuận ({signal.obi:+.2f})")
    elif aligned_obi >= -0.10:
        score += 4.0
    else:
        score -= 6.0
        failed.append(f"Sổ lệnh OBI ngược hướng ({signal.obi:+.2f})")

    if liquidation_burst_usd >= 2_000_000.0:
        score += 7.0
        passed.append(f"Cụm thanh lý thật ${liquidation_burst_usd / 1e6:.1f}M xác nhận")
    elif liquidation_burst_usd >= 500_000.0:
        score += 5.0
        passed.append(f"Thanh lý thật ${liquidation_burst_usd / 1e6:.2f}M ủng hộ")
    else:
        score += 2.0

    # Real aggTrade CVD orderflow confirmation (anti-spoofing boost / divergence check)
    cvd_60s = float((cvd_snapshot or {}).get("cvd_60s_usd", signal.cvd_60s_usd) or 0.0)
    cvd_buy = float((cvd_snapshot or {}).get("buy_ratio_60s", signal.cvd_buy_ratio_60s) or 0.5)
    cvd_cnt = int((cvd_snapshot or {}).get("trade_count_60s", signal.cvd_trade_count) or 0)
    if cvd_cnt >= 3:
        cvd_aligned = (side == "LONG" and (cvd_60s >= 20_000.0 or cvd_buy >= 0.58)) or (
            side == "SHORT" and (cvd_60s <= -20_000.0 or cvd_buy <= 0.42)
        )
        cvd_opposed = (side == "LONG" and cvd_60s <= -35_000.0 and cvd_buy <= 0.38) or (
            side == "SHORT" and cvd_60s >= 35_000.0 and cvd_buy >= 0.62
        )
        if cvd_aligned:
            score += 4.0
            passed.append(f"Dòng tiền khớp thật CVD ủng hộ ({cvd_60s / 1000.0:+.0f}K · Mua {cvd_buy * 100:.0f}%)")
        elif cvd_opposed:
            score -= 5.0
            failed.append(f"Dòng tiền khớp thật CVD ngược chiều ({cvd_60s / 1000.0:+.0f}K · Mua {cvd_buy * 100:.0f}%)")

    if candle_check:
        cvd_debit = 5 if cvd_cnt >= 3 and cvd_opposed and not cvd_aligned else 0
        extra = max(0, candle_check["penalty"] - cvd_debit)
        candle_check = dict(candle_check, debited=cvd_debit+extra, extra=extra)
        signal = signal.model_copy(update={"candle_check":candle_check})
        if extra:
            score -= extra
            failed.append(f"{candle_check['label']} · −{extra}đ")

    # Persisted whale sweeps add capped multi-window confirmation; totals cannot create a setup alone.
    hist = orderflow_history if orderflow_history is not None else signal.orderflow_history
    if hist:
        whale_threshold = max(10_000.0, float(hist.get("whale_threshold_usd", 15_000.0) or 15_000.0))
        buy_15 = max(0.0, float(hist.get("whale_buy_15m_usd", 0.0) or 0.0))
        sell_15 = max(0.0, float(hist.get("whale_sell_15m_usd", 0.0) or 0.0))
        total_15 = buy_15 + sell_15
        net_15 = buy_15 - sell_15
        cnt_15 = int(hist.get("whale_count_15m", 0) or 0)
        aligned_net_15 = net_15 if side == "LONG" else -net_15
        ratio_15 = aligned_net_15 / total_15 if total_15 > 0.0 else 0.0
        if total_15 >= max(50_000.0, whale_threshold * 2.0) and cnt_15 >= 1:
            if ratio_15 >= 0.55:
                score += 4.0
                passed.append(f"Sweep cá mập 15p cùng hướng mạnh (ròng ${aligned_net_15 / 1000.0:+.0f}K)")
            elif ratio_15 >= 0.35:
                score += 3.0
                passed.append(f"Sweep cá mập 15p cùng hướng (ròng ${aligned_net_15 / 1000.0:+.0f}K)")
            elif ratio_15 <= -0.55:
                score -= 4.0
                failed.append(f"Sweep cá mập 15p ngược hướng mạnh (ròng ${aligned_net_15 / 1000.0:+.0f}K)")
            elif ratio_15 <= -0.35:
                score -= 3.0
                failed.append(f"Sweep cá mập 15p ngược hướng (ròng ${aligned_net_15 / 1000.0:+.0f}K)")

        buy_60 = max(0.0, float(hist.get("whale_buy_60m_usd", 0.0) or 0.0))
        sell_60 = max(0.0, float(hist.get("whale_sell_60m_usd", 0.0) or 0.0))
        total_60 = buy_60 + sell_60
        net_60 = buy_60 - sell_60
        cnt_60 = int(hist.get("whale_count_60m", 0) or 0)
        aligned_net_60 = net_60 if side == "LONG" else -net_60
        ratio_60 = aligned_net_60 / total_60 if total_60 > 0.0 else 0.0
        if total_60 >= max(100_000.0, whale_threshold * 5.0) and cnt_60 >= 3:
            if ratio_60 >= 0.35:
                score += 1.0
                passed.append(f"Bối cảnh sweep 60p đồng pha ({aligned_net_60 / 1000.0:+.0f}K ròng)")
            elif ratio_60 <= -0.35:
                score -= 1.0
                failed.append(f"Bối cảnh sweep 60p ngược pha ({aligned_net_60 / 1000.0:+.0f}K ròng)")

        # Liquidation direction depends on setup type: capitulation supports reversals,
        # while liquidation of the opposing side supports continuation/breakout setups.
        long_liq_15 = max(0.0, float(hist.get("long_liq_15m_usd", 0.0) or 0.0))
        short_liq_15 = max(0.0, float(hist.get("short_liq_15m_usd", 0.0) or 0.0))
        reversal_flow_setups = {
            "COMPRESSION_FAKEOUT", "SFP_LIQUIDITY_SWEEP", "MICRO_FLUSH_RECLAIM",
            "CVD_ABSORPTION_REVERSAL", "FUNDING_COUNTDOWN_REBOUND", "VALUE_AREA_FAILED_AUCTION",
            "OI_TRAPPED_SQUEEZE_CASCADE", "WHALE_WALL_BOUNCE", "STAT_BTC_ZSCORE_SNAPBACK",
            "DUAL_RSI_CVD_DIVERGENCE",
        }
        if signal.setup_name in reversal_flow_setups:
            aligned_liq, opposed_liq = (long_liq_15, short_liq_15) if side == "LONG" else (short_liq_15, long_liq_15)
        else:
            aligned_liq, opposed_liq = (short_liq_15, long_liq_15) if side == "LONG" else (long_liq_15, short_liq_15)
        liq_edge = aligned_liq - opposed_liq
        if aligned_liq + opposed_liq >= 250_000.0 and abs(liq_edge) >= 150_000.0:
            if liq_edge > 0.0:
                score += 2.0
                passed.append(f"Thanh lý tích lũy 15p ủng hộ setup (${aligned_liq / 1000.0:.0f}K)")
            else:
                score -= 2.0
                failed.append(f"Thanh lý tích lũy 15p ngược setup (${opposed_liq / 1000.0:.0f}K)")

    # Orthogonal Futures Filter #1: Open Interest Delta 5m (new money vs short covering/long closing)
    eff_oi = oi_delta_5m_pct if oi_delta_5m_pct is not None else signal.oi_delta_5m_pct
    if eff_oi is not None:
        is_breakout = signal.setup_name in (
            "VOLATILITY_SQUEEZE_BREAKOUT",
            "SESSION_ORB_BREAKOUT",
            "BTC_LEADER_ALT_LAGGARD",
            "VWAP_EMA9_PULLBACK",
            "VWAP_STRUCTURE_BREAKOUT",
            "MICRO_FLAG",
            "BREAK_AND_RETEST_FLIP",
            "FVG_VWAP_MITIGATION",
            "NEWS_REACTION_BREAKOUT",
        )
        if is_breakout:
            if eff_oi >= 0.40:
                score += 4.0
                passed.append(f"Tiền mới bơm vào mạnh (ΔOI 5m {eff_oi:+.2f}%)")
            elif eff_oi <= -0.60:
                score -= 4.0
                failed.append(f"Cảnh báo sóng hụt hơi / đóng vị thế (ΔOI 5m {eff_oi:+.2f}%)")
        else:
            if eff_oi <= -0.35:
                score += 4.0
                passed.append(f"Phe cũ đã cắt lỗ/cháy xong (ΔOI 5m {eff_oi:+.2f}%)")

    # Orthogonal Futures Filter #2: Previous Day High/Low (PDH/PDL) liquidity location & sweep
    eff_pdh = pdh_price if pdh_price is not None else signal.pdh_price
    eff_pdl = pdl_price if pdl_price is not None else signal.pdl_price
    entry_mid = (signal.entry_low + signal.entry_high) / 2.0
    is_rev_setup = signal.setup_name in (
        "COMPRESSION_FAKEOUT",
        "SFP_LIQUIDITY_SWEEP",
        "MICRO_FLUSH_RECLAIM",
        "CVD_ABSORPTION_REVERSAL",
        "FUNDING_COUNTDOWN_REBOUND",
        "VALUE_AREA_FAILED_AUCTION",
        "OI_TRAPPED_SQUEEZE_CASCADE",
        "WHALE_WALL_BOUNCE",
        "STAT_BTC_ZSCORE_SNAPBACK",
        "DUAL_RSI_CVD_DIVERGENCE",
    )
    if entry_mid > 0.0:
        if eff_pdh is not None and eff_pdh > 0.0:
            dist_to_pdh_pct = ((eff_pdh - entry_mid) / entry_mid) * 100.0
            if side == "LONG" and 0.0 < dist_to_pdh_pct <= 0.25:
                score -= 6.0
                failed.append(f"Cảnh báo LONG sát tường đỉnh ngày qua PDH {eff_pdh:g} (còn {dist_to_pdh_pct:.2f}%)")
            elif side == "SHORT" and is_rev_setup and abs(dist_to_pdh_pct) <= 0.35:
                score += 5.0
                passed.append(f"Quét vùng thanh khoản đỉnh ngày qua PDH {eff_pdh:g}")
        if eff_pdl is not None and eff_pdl > 0.0:
            dist_to_pdl_pct = ((entry_mid - eff_pdl) / entry_mid) * 100.0
            if side == "SHORT" and 0.0 < dist_to_pdl_pct <= 0.25:
                score -= 6.0
                failed.append(f"Cảnh báo SHORT sát đáy ngày qua PDL {eff_pdl:g} (còn {dist_to_pdl_pct:.2f}%)")
            elif side == "LONG" and is_rev_setup and abs(dist_to_pdl_pct) <= 0.35:
                score += 5.0
                passed.append(f"Quét vùng thanh khoản đáy ngày qua PDL {eff_pdl:g}")

    # --- Pillar 3: BTC Macro Alignment & Trend-Day Guard (0..16) ---
    is_reversal = signal.setup_name in (
        "SFP_LIQUIDITY_SWEEP",
        "MICRO_FLUSH_RECLAIM",
        "VALUE_AREA_FAILED_AUCTION",
    )
    if is_reversal and (
        (trend_day_dir == "BULL_TREND_DAY" and side == "SHORT")
        or (trend_day_dir == "BEAR_TREND_DAY" and side == "LONG")
    ):
        hard_veto = True
        failed.append(f"Chặn bắt đảo chiều ngược Trend Day ({trend_day_dir})")
    else:
        if btc_context is not None:
            if (side == "LONG" and btc_context.shock_state == "dump_shock") or (
                side == "SHORT" and btc_context.shock_state == "pump_shock"
            ):
                score -= 10.0
                failed.append(f"BTC đang sốc ngược ({btc_context.shock_state})")
            elif (side == "LONG" and btc_context.btc_1h_trend_bias == "bullish") or (
                side == "SHORT" and btc_context.btc_1h_trend_bias == "bearish"
            ):
                score += 16.0
                passed.append(f"Thuận sóng BTC 1H ({btc_context.btc_1h_trend_bias})")
            else:
                score += 12.0
                passed.append("BTC ổn định (không sốc)")
        elif (side == "LONG" and signal.btc_shock_state == "dump_shock") or (
            side == "SHORT" and signal.btc_shock_state == "pump_shock"
        ):
            score -= 10.0
            failed.append(f"BTC đang sốc ngược ({signal.btc_shock_state})")
        else:
            score += 12.0
            passed.append("BTC ổn định (không sốc)")

    # --- Pillar 3b: V4.0 Tier 2 Adaptive Regime Router (M15 ADX; Squeeze & ORB explicitly exempted!) ---
    eff_regime = str(regime_label or getattr(signal, "regime_label", "NEUTRAL") or "NEUTRAL").upper()
    if eff_regime in ("TRENDING_BULL", "TRENDING_BEAR"):
        trend_is_bull = eff_regime == "TRENDING_BULL"
        counter_trend = (trend_is_bull and side == "SHORT") or ((not trend_is_bull) and side == "LONG")
        range_reversion_setups = (
            "COMPRESSION_FAKEOUT",
            "VALUE_AREA_FAILED_AUCTION",
            "SFP_LIQUIDITY_SWEEP",
            "STAT_BTC_ZSCORE_SNAPBACK",
        )
        trend_aligned_setups = (
            "VWAP_STRUCTURE_BREAKOUT",
            "MICRO_FLAG",
            "BREAK_AND_RETEST_FLIP",
            "FVG_VWAP_MITIGATION",
            "VWAP_EMA9_PULLBACK",
            "BTC_LEADER_ALT_LAGGARD",
            "VOLATILITY_SQUEEZE_BREAKOUT",
            "SESSION_ORB_BREAKOUT",
        )
        if counter_trend and signal.setup_name in range_reversion_setups:
            hard_veto = True
            failed.append(f"🧭 Regime Router CHẶN bắt đảo chiều biên ngược trend M15 ({eff_regime})")
        elif (not counter_trend) and (
            signal.setup_name in trend_aligned_setups or signal.setup_name == "SFP_LIQUIDITY_SWEEP"
        ):
            score += 4.0
            passed.append(f"🧭 Hợp mùa Trend M15 ({eff_regime} · +4đ)")
    elif eff_regime == "RANGING":
        # Exempt Squeeze & Session ORB because they fire specifically on RANGING -> TRENDING transition!
        late_trend_setups = (
            "VWAP_EMA9_PULLBACK",
            "VWAP_STRUCTURE_BREAKOUT",
            "MICRO_FLAG",
            "BREAK_AND_RETEST_FLIP",
        )
        range_edge_setups = (
            "COMPRESSION_FAKEOUT",
            "VALUE_AREA_FAILED_AUCTION",
            "SFP_LIQUIDITY_SWEEP",
            "WHALE_WALL_BOUNCE",
            "CVD_ABSORPTION_REVERSAL",
            "DUAL_RSI_CVD_DIVERGENCE",
        )
        if signal.setup_name in late_trend_setups:
            score -= 12.0
            failed.append("🧭 Regime Router phạt bài đuổi trend trong mùa đi ngang M15 ADX thấp (-12đ)")
        elif signal.setup_name in range_edge_setups:
            score += 4.0
            passed.append("🧭 Hợp mùa Đi Ngang biên đẹp (RANGING · +4đ)")

    # --- Pillar 4: Spot-Perp Basis & Funding Microstructure Edge (0..14) ---
    basis_pts = 8.0  # neutral baseline when basis feed unavailable
    if spot_perp_basis_bps is not None:
        if side == "SHORT" and spot_perp_basis_bps >= 10.0:
            basis_pts = 14.0
            passed.append(f"Basis giãn dương +{spot_perp_basis_bps:.1f}bps (bẫy FOMO Perp)")
        elif side == "LONG" and spot_perp_basis_bps <= -8.0:
            basis_pts = 14.0
            passed.append(f"Basis chiết khấu {spot_perp_basis_bps:.1f}bps (ép xả quá đà)")
        elif (side == "LONG" and spot_perp_basis_bps >= 25.0) or (
            side == "SHORT" and spot_perp_basis_bps <= -25.0
        ):
            basis_pts = 0.0
            failed.append(f"Basis lệch cực đoan ngược kèo ({spot_perp_basis_bps:+.1f}bps)")
        else:
            basis_pts = 10.0
            passed.append(f"Basis lành mạnh ({spot_perp_basis_bps:+.1f}bps)")

    if funding_rate_8h is not None:
        if (side == "SHORT" and funding_rate_8h >= 0.0004) or (
            side == "LONG" and funding_rate_8h <= -0.0004
        ):
            basis_pts = min(14.0, basis_pts + 3.0)
            passed.append(f"Funding cực đoan ủng hộ ({funding_rate_8h * 100:+.3f}%/8h)")
    score += basis_pts

    # --- Pillar 5: Strict Math & Margin Safety (0..12) ---
    if signal.margin_mode.upper() == "CROSS":
        stop_loss_usd = signal.suggested_notional_usd * signal.sl_distance_pct / 100.0
        maintenance_at_sl_usd = signal.suggested_notional_usd * 0.005
        equity_after_sl_usd = signal.account_equity_usd - stop_loss_usd
        liq_safe = (
            signal.suggested_leverage == 50.0
            and signal.account_equity_usd > 0.0
            and signal.sl_distance_pct > 0.0
            and signal.suggested_notional_usd > 0.0
            and equity_after_sl_usd > maintenance_at_sl_usd
        )
    else:
        liq_safe = (
            signal.suggested_leverage > 0.0
            and signal.sl_distance_pct > 0.0
            and (0.85 / signal.suggested_leverage) >= 5.0 * (signal.sl_distance_pct / 100.0)
        )
    full_tp1_exit = signal.tp1_close_pct == 100
    rr_valid = (defer_rr or signal.rr_tp1 >= 0.32) if full_tp1_exit else (
        signal.rr_tp2 >= (0.45 if signal.fast_scalp_profile else 1.5)
    )
    if not rr_valid or not liq_safe:
        hard_veto = True
        failed.append(f"Không đạt chuẩn toán an toàn (R:R 1:{executable_reward(signal):.2f}, MarginSafe={liq_safe})")
    else:
        if full_tp1_exit:
            # Reference-only TP2 must never inflate executable reward scoring.
            rr_pts = 5.0
        elif signal.fast_scalp_profile:
            rr_pts = 8.0 if signal.rr_tp2 >= 0.50 else 5.0
            rr_pts += 4.0 if signal.rr_tp1 >= 0.19 else 2.0
        else:
            rr_pts = 8.0 if signal.rr_tp2 >= 1.75 else 5.0
            rr_pts += 4.0 if signal.rr_tp1 >= 1.0 else 2.0
        score += rr_pts
        if full_tp1_exit:
            passed.append(f"Chốt 100% TP1 {signal.rr_tp1:.2f}R · Cross margin còn trên maintenance tại SL")
        else:
            passed.append(f"Chốt nhanh TP1 1:{signal.rr_tp1:.2f} / TP2 1:{signal.rr_tp2:.2f} · Thanh lý xa >=5x SL")

    # --- Pillar 6: Autonomous News Shield & Self-Learning Setup Health (0..10) ---
    news_status_vi = signal.news_status_vi
    if news_decision is not None:
        news_status_vi = news_decision.summary_line_vi
        score += 6.0
        if news_decision.risk_level == "CAUTION" or not news_decision.allow_trade:
            passed.append(f"Tin đang diễn ra — có cảnh báo, entry vẫn mở: {news_decision.summary_line_vi}")
        else:
            passed.append("Lá chắn Tin tức & Vĩ mô SẠCH")
    else:
        score += 4.0

    if hit_rate_tracker is not None:
        healthy, health_msg = hit_rate_tracker.is_setup_healthy(signal.setup_name, signal.strategy_version)
        if not healthy:
            hard_veto = True
            failed.append(health_msg)
        else:
            score += 4.0
            passed.append(f"Lịch sử bài đánh: {health_msg}")
            bonus_fn = getattr(hit_rate_tracker, "get_setup_score_bonus", None)
            if callable(bonus_fn):
                hot_bonus, hot_msg = bonus_fn(signal.setup_name, signal.strategy_version)
                if hot_bonus > 0.0:
                    score += float(hot_bonus)
                    passed.append(hot_msg)
    else:
        score += 3.0

    # Preserve existing multi-school fusion boost if re-graded downstream
    eff_schools = max(1, int(getattr(signal, "confluent_schools_count", 1) or 1))
    eff_setups = list(getattr(signal, "confluent_setups", []) or [signal.setup_name])
    if eff_schools >= 2 and not hard_veto:
        fuse_bonus = 14.0 if eff_schools >= 3 else 9.0
        score += fuse_bonus
        passed.insert(0, f"💎 Cộng hưởng {eff_schools} trường phái độc lập (+{fuse_bonus:.0f}đ)")

    final_score = 0.0 if hard_veto else round(max(0.0, min(100.0, score)), 1)
    if hard_veto:
        grade = "REJECTED"
    elif final_score >= 90.0 and eff_schools >= 2:
        grade = "S"
    elif final_score >= min_a_plus_score:
        grade = "A+"
    elif final_score >= 68.0:
        grade = "A"
    else:
        grade = "B"

    return signal.model_copy(
        update={
            "grade": grade,
            "confluence_score": final_score,
            "passed_gates": passed,
            "failed_gates": failed,
            "news_status_vi": news_status_vi,
            "spot_perp_basis_bps": spot_perp_basis_bps,
            "funding_rate_8h": funding_rate_8h,
            "liquidation_burst_usd": liquidation_burst_usd,
            "cvd_60s_usd": round(cvd_60s, 2),
            "cvd_buy_ratio_60s": round(cvd_buy, 4),
            "cvd_trade_count": cvd_cnt,
            "oi_delta_5m_pct": round(eff_oi, 3) if eff_oi is not None else None,
            "pdh_price": round(eff_pdh, 8) if eff_pdh is not None else None,
            "pdl_price": round(eff_pdl, 8) if eff_pdl is not None else None,
            "regime_label": eff_regime,
            "confluent_setups": eff_setups,
            "confluent_schools_count": eff_schools,
        }
    )


def _build_signal(
    symbol: str,
    timeframe: str,
    setup_name: str,
    side: str,
    entry_low: float,
    entry_high: float,
    max_chase_price: float,
    stop_loss: float,
    tp1: float,
    tp2: float,
    ttl_seconds: int,
    time_exit_minutes: int,
    confidence_score: float,
    ts: datetime,
    btc_context: Optional[BTCMacroContext],
    obi: float,
    mexc_ref_price: Optional[float],
    account_equity_usd: float,
    reasons: List[str],
    risk_pct: float = 0.35,
    fast_scalp_profile: bool = True,
) -> Optional[SniperSignal]:
    entry_mid = (entry_low + entry_high) / 2.0
    sign = 1.0 if side.upper() == "LONG" else -1.0

    # Use the prior strategy's margin mode for legacy/structure signals.
    margin_mode = "CROSS" if fast_scalp_profile else "ISOLATED"
    eff_sl = stop_loss
    if fast_scalp_profile and entry_mid > 0.0:
        eff_sl = entry_mid * (1.0 - sign * SNIPER_SL_PRICE_MOVE)

    sizing = _compute_safe_leverage_and_sizing(
        entry_mid=entry_mid,
        stop_loss=eff_sl,
        account_equity_usd=account_equity_usd,
        risk_pct=risk_pct,
        margin_mode=margin_mode,
    )
    if sizing is None:
        return None

    sl_dist_pct, safe_lev, notional_usd, margin_usd = sizing
    sl_dist_abs = abs(entry_mid - eff_sl)
    if sl_dist_abs <= 1e-12:
        return None

    tp1_close_pct = 50
    eff_tp1 = tp1
    eff_tp2 = tp2
    eff_time_exit = time_exit_minutes
    eff_ttl = ttl_seconds
    tf_lower = str(timeframe or "5m").lower().strip()
    tf_minutes = {"1m": 1, "3m": 3, "5m": 5, "15m": 15, "30m": 30, "1h": 60}.get(tf_lower, 5)
    if fast_scalp_profile:
        tp1_close_pct = 100
        eff_tp1 = entry_mid * (1.0 + sign * SNIPER_TP_PRICE_MOVE)
        # A target behind TP1 has no further-upside meaning; display TP1 instead.
        eff_tp2 = max(tp2, eff_tp1) if sign > 0 else min(tp2, eff_tp1)
        if tf_minutes <= 1:
            eff_time_exit = max(14, min(max(time_exit_minutes, 14), 16))
        elif tf_minutes <= 3:
            eff_time_exit = max(20, min(max(time_exit_minutes, 20), 24))
        else:
            eff_time_exit = max(25, min(max(time_exit_minutes, 25), 32))
        eff_ttl = min(ttl_seconds, 90)

    tp1_dist_pct = round((abs(eff_tp1 - entry_mid) / entry_mid) * 100.0, 3)
    tp2_dist_pct = round((abs(eff_tp2 - entry_mid) / entry_mid) * 100.0, 3)
    rr1 = round(abs(eff_tp1 - entry_mid) / sl_dist_abs, 2)
    rr2 = round(abs(eff_tp2 - entry_mid) / sl_dist_abs, 2)

    if fast_scalp_profile:
        if rr1 < 0.32:
            return None

    btc_z = btc_context.btc_15m_zscore if btc_context is not None else 0.0
    btc_shock = btc_context.shock_state if btc_context is not None else "calm"

    # Zero-Lookahead Bias: exchange OHLCV timestamp is candle OPEN time; signal is born when the bar CLOSES!
    ts_utc = ts if ts.tzinfo is not None else ts.replace(tzinfo=timezone.utc)
    signal_close_ts = ts_utc + timedelta(minutes=tf_minutes)

    return SniperSignal(
        strategy_version=SNIPER_STRATEGY_VERSION if fast_scalp_profile else "sniper-structure-causal-v2",
        symbol=symbol,
        timeframe=timeframe,
        setup_name=setup_name,
        side=side,
        margin_mode=margin_mode,
        entry_low=round(min(entry_low, entry_high), 8),
        entry_high=round(max(entry_low, entry_high), 8),
        max_chase_price=round(max_chase_price, 8),
        stop_loss=round(eff_sl, 8),
        invalidation_price=stop_loss,
        tp1=round(eff_tp1, 8),
        tp2=round(eff_tp2, 8),
        ttl_seconds=eff_ttl,
        time_exit_minutes=eff_time_exit,
        suggested_leverage=safe_lev,
        risk_pct=risk_pct,
        account_equity_usd=round(max(0.0, account_equity_usd), 2),
        confidence_score=round(max(0.0, min(1.0, confidence_score)), 4),
        created_at=signal_close_ts,
        sl_distance_pct=sl_dist_pct,
        tp1_distance_pct=tp1_dist_pct,
        tp2_distance_pct=tp2_dist_pct,
        rr_tp1=rr1,
        rr_tp2=rr2,
        suggested_notional_usd=notional_usd,
        suggested_margin_usd=margin_usd,
        mexc_ref_price=round(mexc_ref_price, 8) if mexc_ref_price is not None else None,
        btc_15m_zscore=round(btc_z, 3),
        btc_shock_state=btc_shock,
        obi=round(obi, 4),
        session_label=_session_label(ts),
        reasons=list(reasons) + ([
            f"Cross 50×: TP1 +{SNIPER_TP_ROE_PCT:.0f}% ROE (giá ±{SNIPER_TP_PRICE_MOVE * 100:.0f}%) chốt 100% · "
            f"Hard SL −{SNIPER_SL_ROE_PCT:.0f}% ROE (giá ∓{SNIPER_SL_PRICE_MOVE * 100:.0f}%) · TP2 chỉ tham khảo"
        ] if fast_scalp_profile else []),
        tp1_close_pct=tp1_close_pct,
        tp2_reference_only=fast_scalp_profile,
        expected_tp1_roe_pct=round(tp1_dist_pct * safe_lev, 1),
        expected_tp2_roe_pct=round(tp2_dist_pct * safe_lev, 1),
        expected_sl_roe_pct=round(sl_dist_pct * safe_lev, 1),
        fast_scalp_profile=fast_scalp_profile,
    )


def _detect_sfp_sweep(
    symbol: str,
    df_tf: pd.DataFrame,
    timeframe: str,
    btc_context: Optional[BTCMacroContext],
    obi: float,
    mexc_ref_price: Optional[float],
    account_equity_usd: float,
    trend_day_dir: Optional[str] = None,
    fast_scalp_profile: bool = True,
) -> Optional[SniperSignal]:
    """Setup 1: M3/M5 Liquidity Sweep + SFP reclaim inside prior swing level."""
    if len(df_tf) < 22:
        return None

    atr_s = _atr(df_tf, 14)
    vwap_s = _rolling_vwap(df_tf, 30)
    vol_ma = df_tf["volume"].rolling(20, min_periods=10).mean()

    bar = df_tf.iloc[-1]
    prior = df_tf.iloc[-21:-1]
    swing_low = float(prior["low"].min())
    swing_high = float(prior["high"].max())

    bar_open = float(bar["open"])
    bar_high = float(bar["high"])
    bar_low = float(bar["low"])
    bar_close = float(bar["close"])
    bar_vol = float(bar["volume"])
    cur_atr = max(1e-9, float(atr_s.iloc[-1]))
    cur_vwap = float(vwap_s.iloc[-1])
    avg_vol = max(1e-9, float(vol_ma.iloc[-2]) if len(vol_ma) >= 2 else bar_vol)
    vol_ratio = bar_vol / avg_vol
    ts = bar["timestamp"].to_pydatetime()

    if vol_ratio < 1.75:
        return None
    # Dead-chop volatility filter: ignore ultra-flat markets where spread eats the scalp
    if bar_close <= 0.0 or (cur_atr / bar_close) < 0.0010:
        return None

    body = abs(bar_close - bar_open)
    lower_wick = min(bar_open, bar_close) - bar_low
    upper_wick = bar_high - max(bar_open, bar_close)

    # LONG SFP: swept below swing_low, closed back above swing_low with strong lower wick
    if bar_low < swing_low * 0.9995 and bar_close > swing_low and lower_wick >= max(body * 0.7, cur_atr * 0.35):
        if trend_day_dir == "BEAR_TREND_DAY":
            return None
        sweep_depth_pct = ((swing_low - bar_low) / swing_low) * 100.0
        if 0.06 <= sweep_depth_pct <= 0.75:
            # Avoid catching long against extreme BTC dump unless OBI strongly confirms absorption
            if btc_context is not None and btc_context.shock_state == "dump_shock" and obi < 0.25:
                return None
            sl = bar_low - 0.85 * cur_atr
            sl_dist = abs(bar_close - sl)
            entry_low = bar_close - 0.15 * cur_atr
            entry_high = bar_close + 0.05 * cur_atr
            max_chase = bar_close + 0.18 * cur_atr
            tp1 = max(cur_vwap, bar_close + 1.25 * sl_dist)
            tp2 = max(bar_close + 2.20 * sl_dist, swing_high)
            conf = 0.66 + min(0.14, (vol_ratio - 1.75) * 0.05) + (0.08 if obi > 0.15 else 0.0)
            return _build_signal(
                fast_scalp_profile=fast_scalp_profile,
                symbol=symbol,
                timeframe=timeframe,
                setup_name="SFP_LIQUIDITY_SWEEP",
                side="LONG",
                entry_low=entry_low,
                entry_high=entry_high,
                max_chase_price=max_chase,
                stop_loss=sl,
                tp1=tp1,
                tp2=tp2,
                ttl_seconds=120,
                time_exit_minutes=12,
                confidence_score=conf,
                ts=ts,
                btc_context=btc_context,
                obi=obi,
                mexc_ref_price=mexc_ref_price,
                account_equity_usd=account_equity_usd,
                reasons=[
                    f"Quet thanh ly duoi day {swing_low:g} (-{sweep_depth_pct:.2f}%) roi dong rut chan",
                    f"Volume dot bien {vol_ratio:.1f}x MA20 | OBI {obi:+.2f}",
                ],
            )

    # SHORT SFP: swept above swing_high, closed back below swing_high with strong upper wick
    if bar_high > swing_high * 1.0005 and bar_close < swing_high and upper_wick >= max(body * 0.7, cur_atr * 0.35):
        if trend_day_dir == "BULL_TREND_DAY":
            return None
        sweep_depth_pct = ((bar_high - swing_high) / swing_high) * 100.0
        if 0.06 <= sweep_depth_pct <= 0.75:
            if btc_context is not None and btc_context.shock_state == "pump_shock" and obi > -0.25:
                return None
            sl = bar_high + 0.85 * cur_atr
            sl_dist = abs(sl - bar_close)
            entry_low = bar_close - 0.05 * cur_atr
            entry_high = bar_close + 0.15 * cur_atr
            max_chase = bar_close - 0.18 * cur_atr
            tp1 = min(cur_vwap, bar_close - 1.25 * sl_dist)
            tp2 = min(bar_close - 2.20 * sl_dist, swing_low)
            conf = 0.66 + min(0.14, (vol_ratio - 1.75) * 0.05) + (0.08 if obi < -0.15 else 0.0)
            return _build_signal(
                fast_scalp_profile=fast_scalp_profile,
                symbol=symbol,
                timeframe=timeframe,
                setup_name="SFP_LIQUIDITY_SWEEP",
                side="SHORT",
                entry_low=entry_low,
                entry_high=entry_high,
                max_chase_price=max_chase,
                stop_loss=sl,
                tp1=tp1,
                tp2=tp2,
                ttl_seconds=120,
                time_exit_minutes=12,
                confidence_score=conf,
                ts=ts,
                btc_context=btc_context,
                obi=obi,
                mexc_ref_price=mexc_ref_price,
                account_equity_usd=account_equity_usd,
                reasons=[
                    f"Quet thanh ly tren dinh {swing_high:g} (+{sweep_depth_pct:.2f}%) roi dong rut dau",
                    f"Volume dot bien {vol_ratio:.1f}x MA20 | OBI {obi:+.2f}",
                ],
            )

    return None


def _detect_vwap_ema9_pullback(
    symbol: str,
    df_m5: pd.DataFrame,
    df_m15: pd.DataFrame,
    btc_context: Optional[BTCMacroContext],
    obi: float,
    mexc_ref_price: Optional[float],
    account_equity_usd: float,
    fast_scalp_profile: bool = True,
) -> Optional[SniperSignal]:
    """Setup 2: M15 Trend-Aligned M5 Pullback to Session VWAP / EMA9."""
    if len(df_m5) < 22 or len(df_m15) < 6:
        return None

    ema9_m15 = _ema(df_m15["close"], 5)
    ema21_m15 = _ema(df_m15["close"], 12)
    htf_bull = float(ema9_m15.iloc[-1]) > float(ema21_m15.iloc[-1]) * 1.0004
    htf_bear = float(ema9_m15.iloc[-1]) < float(ema21_m15.iloc[-1]) * 0.9996
    if not htf_bull and not htf_bear:
        return None

    ema9 = _ema(df_m5["close"], 9)
    ema21 = _ema(df_m5["close"], 21)
    vwap = _rolling_vwap(df_m5, 36)
    atr_s = _atr(df_m5, 14)

    bar = df_m5.iloc[-1]
    prev = df_m5.iloc[-2]
    bar_open = float(bar["open"])
    bar_high = float(bar["high"])
    bar_low = float(bar["low"])
    bar_close = float(bar["close"])
    cur_ema9 = float(ema9.iloc[-1])
    cur_ema21 = float(ema21.iloc[-1])
    cur_vwap = float(vwap.iloc[-1])
    cur_atr = max(1e-9, float(atr_s.iloc[-1]))
    ts = bar["timestamp"].to_pydatetime()

    # LONG pullback: M15 bullish, M5 EMA9 > EMA21, dipped to VWAP/EMA9 and bounced green
    if htf_bull and cur_ema9 > cur_ema21:
        if btc_context is not None and (
            btc_context.shock_state == "dump_shock" or btc_context.btc_1h_trend_bias == "bearish"
        ):
            return None
        zone_ref = max(cur_ema9, cur_vwap)
        touched_zone = bar_low <= zone_ref * 1.0012 and bar_low >= cur_ema21 * 0.997
        bounced = bar_close > bar_open and bar_close > cur_ema9 and bar_close >= float(prev["close"]) * 0.999
        if touched_zone and bounced and obi >= -0.15:
            recent_low = float(df_m5.iloc[-3:]["low"].min())
            sl = recent_low - 0.45 * cur_atr
            sl_dist = abs(bar_close - sl)
            entry_low = min(bar_close, cur_ema9)
            entry_high = bar_close + 0.05 * cur_atr
            max_chase = bar_close + 0.20 * cur_atr
            tp1 = bar_close + 1.30 * sl_dist
            tp2 = bar_close + 2.25 * sl_dist
            conf = 0.68 + (0.08 if obi > 0.15 else 0.0) + (0.06 if (btc_context and btc_context.btc_1h_trend_bias == "bullish") else 0.0)
            return _build_signal(
                fast_scalp_profile=fast_scalp_profile,
                symbol=symbol,
                timeframe="5m",
                setup_name="VWAP_EMA9_PULLBACK",
                side="LONG",
                entry_low=entry_low,
                entry_high=entry_high,
                max_chase_price=max_chase,
                stop_loss=sl,
                tp1=tp1,
                tp2=tp2,
                ttl_seconds=150,
                time_exit_minutes=15,
                confidence_score=conf,
                ts=ts,
                btc_context=btc_context,
                obi=obi,
                mexc_ref_price=mexc_ref_price,
                account_equity_usd=account_equity_usd,
                reasons=[
                    f"M15 xu huong Tang + M5 keo hoi cham EMA9/VWAP ({zone_ref:g}) bat xanh",
                    f"OBI {obi:+.2f} | ATR M5 {(cur_atr / bar_close * 100):.2f}%",
                ],
            )

    # SHORT pullback: M15 bearish, M5 EMA9 < EMA21, bounced to VWAP/EMA9 and rejected red
    if htf_bear and cur_ema9 < cur_ema21:
        if btc_context is not None and (
            btc_context.shock_state == "pump_shock" or btc_context.btc_1h_trend_bias == "bullish"
        ):
            return None
        zone_ref = min(cur_ema9, cur_vwap)
        touched_zone = bar_high >= zone_ref * 0.9988 and bar_high <= cur_ema21 * 1.003
        rejected = bar_close < bar_open and bar_close < cur_ema9 and bar_close <= float(prev["close"]) * 1.001
        if touched_zone and rejected and obi <= 0.15:
            recent_high = float(df_m5.iloc[-3:]["high"].max())
            sl = recent_high + 0.45 * cur_atr
            sl_dist = abs(sl - bar_close)
            entry_low = bar_close - 0.05 * cur_atr
            entry_high = max(bar_close, cur_ema9)
            max_chase = bar_close - 0.20 * cur_atr
            tp1 = bar_close - 1.30 * sl_dist
            tp2 = bar_close - 2.25 * sl_dist
            conf = 0.68 + (0.08 if obi < -0.15 else 0.0) + (0.06 if (btc_context and btc_context.btc_1h_trend_bias == "bearish") else 0.0)
            return _build_signal(
                fast_scalp_profile=fast_scalp_profile,
                symbol=symbol,
                timeframe="5m",
                setup_name="VWAP_EMA9_PULLBACK",
                side="SHORT",
                entry_low=entry_low,
                entry_high=entry_high,
                max_chase_price=max_chase,
                stop_loss=sl,
                tp1=tp1,
                tp2=tp2,
                ttl_seconds=150,
                time_exit_minutes=15,
                confidence_score=conf,
                ts=ts,
                btc_context=btc_context,
                obi=obi,
                mexc_ref_price=mexc_ref_price,
                account_equity_usd=account_equity_usd,
                reasons=[
                    f"M15 xu huong Giam + M5 hoi cham EMA9/VWAP ({zone_ref:g}) tu choi do",
                    f"OBI {obi:+.2f} | ATR M5 {(cur_atr / bar_close * 100):.2f}%",
                ],
            )

    return None


def _detect_micro_flush_reclaim(
    symbol: str,
    df_m1: pd.DataFrame,
    btc_context: Optional[BTCMacroContext],
    obi: float,
    mexc_ref_price: Optional[float],
    account_equity_usd: float,
    trend_day_dir: Optional[str] = None,
    fast_scalp_profile: bool = True,
) -> Optional[SniperSignal]:
    """Setup 3: M1 panic flush bar immediately reclaimed >= 50% with supportive OBI."""
    if len(df_m1) < 25:
        return None

    atr_s = _atr(df_m1, 14)
    ema9 = _ema(df_m1["close"], 9)
    vol_ma = df_m1["volume"].rolling(20, min_periods=10).mean()

    flush_bar = df_m1.iloc[-2]
    reclaim_bar = df_m1.iloc[-1]

    flush_open = float(flush_bar["open"])
    flush_high = float(flush_bar["high"])
    flush_low = float(flush_bar["low"])
    flush_close = float(flush_bar["close"])
    flush_vol = float(flush_bar["volume"])
    flush_range = flush_high - flush_low

    rec_open = float(reclaim_bar["open"])
    rec_high = float(reclaim_bar["high"])
    rec_low = float(reclaim_bar["low"])
    rec_close = float(reclaim_bar["close"])

    prev_atr = max(1e-9, float(atr_s.iloc[-3]))
    avg_vol = max(1e-9, float(vol_ma.iloc[-3]))
    vol_mult = flush_vol / avg_vol
    ts = reclaim_bar["timestamp"].to_pydatetime()

    if flush_range < 2.1 * prev_atr or vol_mult < 2.2:
        return None
    # Dead-chop volatility filter on M1 (ATR >= 0.06%)
    if rec_close <= 0.0 or (prev_atr / rec_close) < 0.0006:
        return None

    # Downward flush reclaimed upward (>= 50% of flush bar body) + positive OBI support
    flush_body = flush_open - flush_close
    if flush_body > prev_atr * 0.9 and rec_close > rec_open and obi >= 0.15:
        if trend_day_dir == "BEAR_TREND_DAY":
            return None
        reclaim_mid = flush_close + 0.50 * flush_body
        if rec_close >= reclaim_mid:
            sl = min(flush_low, rec_low) - 0.35 * prev_atr
            sl_dist = abs(rec_close - sl)
            entry_low = rec_close - 0.15 * prev_atr
            entry_high = rec_close + 0.05 * prev_atr
            max_chase = rec_close + 0.15 * prev_atr
            tp1 = max(float(ema9.iloc[-1]), rec_close + 1.15 * sl_dist)
            tp2 = rec_close + 2.00 * sl_dist
            conf = 0.65 + min(0.15, (vol_mult - 2.2) * 0.04) + min(0.10, max(0.0, obi) * 0.2)
            return _build_signal(
                fast_scalp_profile=fast_scalp_profile,
                symbol=symbol,
                timeframe="1m",
                setup_name="MICRO_FLUSH_RECLAIM",
                side="LONG",
                entry_low=entry_low,
                entry_high=entry_high,
                max_chase_price=max_chase,
                stop_loss=sl,
                tp1=tp1,
                tp2=tp2,
                ttl_seconds=90,
                time_exit_minutes=8,
                confidence_score=conf,
                ts=ts,
                btc_context=btc_context,
                obi=obi,
                mexc_ref_price=mexc_ref_price,
                account_equity_usd=account_equity_usd,
                reasons=[
                    f"Nen xa M1 ({vol_mult:.1f}x Vol) bi chiem lai >=50% than nen ngay lap tuc",
                    f"So lenh Bid do manh OBI {obi:+.2f}",
                ],
            )

    # Upward spike flush reclaimed downward + negative OBI resistance
    spike_body = flush_close - flush_open
    if spike_body > prev_atr * 0.9 and rec_close < rec_open and obi <= -0.15:
        if trend_day_dir == "BULL_TREND_DAY":
            return None
        reclaim_mid = flush_close - 0.50 * spike_body
        if rec_close <= reclaim_mid:
            sl = max(flush_high, rec_high) + 0.35 * prev_atr
            sl_dist = abs(sl - rec_close)
            entry_low = rec_close - 0.05 * prev_atr
            entry_high = rec_close + 0.15 * prev_atr
            max_chase = rec_close - 0.15 * prev_atr
            tp1 = min(float(ema9.iloc[-1]), rec_close - 1.15 * sl_dist)
            tp2 = rec_close - 2.00 * sl_dist
            conf = 0.65 + min(0.15, (vol_mult - 2.2) * 0.04) + min(0.10, max(0.0, -obi) * 0.2)
            return _build_signal(
                fast_scalp_profile=fast_scalp_profile,
                symbol=symbol,
                timeframe="1m",
                setup_name="MICRO_FLUSH_RECLAIM",
                side="SHORT",
                entry_low=entry_low,
                entry_high=entry_high,
                max_chase_price=max_chase,
                stop_loss=sl,
                tp1=tp1,
                tp2=tp2,
                ttl_seconds=90,
                time_exit_minutes=8,
                confidence_score=conf,
                ts=ts,
                btc_context=btc_context,
                obi=obi,
                mexc_ref_price=mexc_ref_price,
                account_equity_usd=account_equity_usd,
                reasons=[
                    f"Nen bom gia M1 ({vol_mult:.1f}x Vol) bi dap nguoc >=50% than nen ngay lap tuc",
                    f"So lenh Ask de manh OBI {obi:+.2f}",
                ],
            )

    return None


def _detect_funding_countdown_rebound(
    symbol: str,
    df_m3: pd.DataFrame,
    btc_context: Optional[BTCMacroContext],
    obi: float,
    mexc_ref_price: Optional[float],
    account_equity_usd: float,
    funding_rate_8h: Optional[float],
    next_funding_time: Optional[datetime] = None,
    funding_interval_hours: Optional[int] = None,
    fast_scalp_profile: bool = True,
) -> Optional[SniperSignal]:
    """Funding rebound inside [T-3m, T+12m], using the venue's actual settlement schedule."""
    if funding_rate_8h is None or abs(funding_rate_8h) < 0.00035 or len(df_m3) < 20:
        return None
    if next_funding_time is None or not funding_interval_hours or funding_interval_hours <= 0:
        return None

    bar = df_m3.iloc[-1]
    prev = df_m3.iloc[-2]
    ts = bar["timestamp"].to_pydatetime()
    next_settlement = next_funding_time
    if next_settlement.tzinfo is None:
        next_settlement = next_settlement.replace(tzinfo=timezone.utc)
    decision_time = ts + timedelta(minutes=3)
    previous_settlement = next_settlement - timedelta(hours=funding_interval_hours)
    mins_rel = min(
        ((decision_time - t).total_seconds() / 60.0 for t in (previous_settlement, next_settlement)),
        key=abs,
    )
    if not (-3.0 <= mins_rel <= 12.0):
        return None

    atr_s = _atr(df_m3, 14)
    vwap_s = _rolling_vwap(df_m3, 24)
    cur_atr = max(1e-9, float(atr_s.iloc[-1]))
    cur_vwap = float(vwap_s.iloc[-1])

    bar_open = float(bar["open"])
    bar_high = float(bar["high"])
    bar_low = float(bar["low"])
    bar_close = float(bar["close"])

    # High positive funding -> pre-settlement long dump depressed perp below VWAP -> rebound LONG
    if funding_rate_8h >= 0.00035:
        depressed_below_vwap = (cur_vwap - bar_low) >= 0.70 * cur_atr
        rebound_green = bar_close > bar_open and bar_close > float(prev["low"]) and bar_close < cur_vwap
        if depressed_below_vwap and rebound_green and obi >= 0.05:
            sl = min(bar_low, float(prev["low"])) - 0.35 * cur_atr
            sl_dist = abs(bar_close - sl)
            entry_low = bar_close - 0.10 * cur_atr
            entry_high = bar_close + 0.05 * cur_atr
            max_chase = bar_close + 0.15 * cur_atr
            tp1 = max(cur_vwap, bar_close + 1.25 * sl_dist)
            tp2 = max(cur_vwap + 0.5 * cur_atr, bar_close + 2.10 * sl_dist)
            conf = 0.72 + min(0.12, abs(funding_rate_8h) * 120.0) + (0.06 if obi > 0.15 else 0.0)
            return _build_signal(
                fast_scalp_profile=fast_scalp_profile,
                symbol=symbol,
                timeframe="3m",
                setup_name="FUNDING_COUNTDOWN_REBOUND",
                side="LONG",
                entry_low=entry_low,
                entry_high=entry_high,
                max_chase_price=max_chase,
                stop_loss=sl,
                tp1=tp1,
                tp2=tp2,
                ttl_seconds=120,
                time_exit_minutes=12,
                confidence_score=conf,
                ts=ts,
                btc_context=btc_context,
                obi=obi,
                mexc_ref_price=mexc_ref_price,
                account_equity_usd=account_equity_usd,
                reasons=[
                    f"Chot Funding cuc duong ({funding_rate_8h * 100:+.3f}%/8h, T{mins_rel:+.0f}m) -> xa xong bat hoi ve VWAP",
                    f"OBI {obi:+.2f} | Gia bi ep duoi VWAP {cur_vwap:g}",
                ],
            )

    # Deep negative funding -> pre-settlement short squeeze pushed perp above VWAP -> fade SHORT
    if funding_rate_8h <= -0.00035:
        stretched_above_vwap = (bar_high - cur_vwap) >= 0.70 * cur_atr
        reject_red = bar_close < bar_open and bar_close < float(prev["high"]) and bar_close > cur_vwap
        if stretched_above_vwap and reject_red and obi <= -0.05:
            sl = max(bar_high, float(prev["high"])) + 0.35 * cur_atr
            sl_dist = abs(sl - bar_close)
            entry_low = bar_close - 0.05 * cur_atr
            entry_high = bar_close + 0.10 * cur_atr
            max_chase = bar_close - 0.15 * cur_atr
            tp1 = min(cur_vwap, bar_close - 1.25 * sl_dist)
            tp2 = min(cur_vwap - 0.5 * cur_atr, bar_close - 2.10 * sl_dist)
            conf = 0.72 + min(0.12, abs(funding_rate_8h) * 120.0) + (0.06 if obi < -0.15 else 0.0)
            return _build_signal(
                fast_scalp_profile=fast_scalp_profile,
                symbol=symbol,
                timeframe="3m",
                setup_name="FUNDING_COUNTDOWN_REBOUND",
                side="SHORT",
                entry_low=entry_low,
                entry_high=entry_high,
                max_chase_price=max_chase,
                stop_loss=sl,
                tp1=tp1,
                tp2=tp2,
                ttl_seconds=120,
                time_exit_minutes=12,
                confidence_score=conf,
                ts=ts,
                btc_context=btc_context,
                obi=obi,
                mexc_ref_price=mexc_ref_price,
                account_equity_usd=account_equity_usd,
                reasons=[
                    f"Chot Funding cuc am ({funding_rate_8h * 100:+.3f}%/8h, T{mins_rel:+.0f}m) -> squeeze xong hoi ve VWAP",
                    f"OBI {obi:+.2f} | Gia bi keo tren VWAP {cur_vwap:g}",
                ],
            )

    return None


def _detect_volatility_squeeze_breakout(
    symbol: str,
    df_m5: pd.DataFrame,
    btc_context: Optional[BTCMacroContext],
    obi: float,
    mexc_ref_price: Optional[float],
    account_equity_usd: float,
    fast_scalp_profile: bool = True,
) -> Optional[SniperSignal]:
    """Setup 5: M5 Volatility Squeeze Breakout (Bollinger Bands coiled inside Keltner Channel -> Volume Expansion)."""
    if len(df_m5) < 22:
        return None

    close_s = df_m5["close"]
    bb_mid = close_s.rolling(20, min_periods=15).mean()
    bb_std = close_s.rolling(20, min_periods=15).std(ddof=0)
    bb_upper = bb_mid + 2.0 * bb_std
    bb_lower = bb_mid - 2.0 * bb_std

    atr_s = _atr(df_m5, 14)
    kc_mid = _ema(close_s, 20)
    kc_upper = kc_mid + 1.5 * atr_s
    kc_lower = kc_mid - 1.5 * atr_s

    # Require >= 3 of the prior 5 closed M5 bars tightly compressed (BB inside KC)
    prior_sq = (bb_upper.iloc[-6:-1] < kc_upper.iloc[-6:-1]) & (bb_lower.iloc[-6:-1] > kc_lower.iloc[-6:-1])
    if int(prior_sq.sum()) < 3:
        return None

    vol_ma = df_m5["volume"].rolling(20, min_periods=10).mean()
    bar = df_m5.iloc[-1]
    prior5 = df_m5.iloc[-6:-1]

    bar_open = float(bar["open"])
    bar_high = float(bar["high"])
    bar_low = float(bar["low"])
    bar_close = float(bar["close"])
    bar_vol = float(bar["volume"])
    cur_atr = max(1e-9, float(atr_s.iloc[-1]))
    avg_vol = max(1e-9, float(vol_ma.iloc[-2]))
    vol_ratio = bar_vol / avg_vol
    ts = bar["timestamp"].to_pydatetime()

    if bar_close <= 0.0 or (cur_atr / bar_close) < 0.0010 or vol_ratio < 1.80:
        return None

    bar_range = max(1e-9, bar_high - bar_low)
    body_ratio = abs(bar_close - bar_open) / bar_range
    if body_ratio < 0.55:
        return None

    prev_bb_upper = float(bb_upper.iloc[-2])
    prev_bb_lower = float(bb_lower.iloc[-2])
    cur_bb_mid = float(bb_mid.iloc[-1])
    prior_high = float(prior5["high"].max())
    prior_low = float(prior5["low"].min())
    sq_bars = int(prior_sq.sum())

    # LONG Squeeze Expansion
    if bar_close > bar_open and bar_close > prev_bb_upper and bar_close > prior_high and obi >= 0.05:
        if btc_context is not None and (
            btc_context.shock_state == "dump_shock" or btc_context.btc_1h_trend_bias == "bearish"
        ):
            return None
        sl = min(bar_low, cur_bb_mid) - 0.30 * cur_atr
        sl_dist = abs(bar_close - sl)
        entry_low = bar_close - 0.15 * cur_atr
        entry_high = bar_close + 0.05 * cur_atr
        max_chase = bar_close + 0.18 * cur_atr
        tp1 = bar_close + 1.35 * sl_dist
        tp2 = bar_close + 2.40 * sl_dist
        conf = (
            0.72
            + min(0.10, (vol_ratio - 1.80) * 0.04)
            + (0.07 if obi >= 0.18 else 0.0)
            + (0.05 if (btc_context and btc_context.btc_1h_trend_bias == "bullish") else 0.0)
        )
        return _build_signal(
            fast_scalp_profile=fast_scalp_profile,
            symbol=symbol,
            timeframe="5m",
            setup_name="VOLATILITY_SQUEEZE_BREAKOUT",
            side="LONG",
            entry_low=entry_low,
            entry_high=entry_high,
            max_chase_price=max_chase,
            stop_loss=sl,
            tp1=tp1,
            tp2=tp2,
            ttl_seconds=150,
            time_exit_minutes=18,
            confidence_score=conf,
            ts=ts,
            btc_context=btc_context,
            obi=obi,
            mexc_ref_price=mexc_ref_price,
            account_equity_usd=account_equity_usd,
            reasons=[
                f"Nen lo xo BB lot trong Keltner ({sq_bars}/5 nen M5) -> bung pha tran {prior_high:g}",
                f"Volume no {vol_ratio:.1f}x MA20 | Than nen dac {body_ratio * 100:.0f}% | OBI {obi:+.2f}",
            ],
        )

    # SHORT Squeeze Expansion
    if bar_close < bar_open and bar_close < prev_bb_lower and bar_close < prior_low and obi <= -0.05:
        if btc_context is not None and (
            btc_context.shock_state == "pump_shock" or btc_context.btc_1h_trend_bias == "bullish"
        ):
            return None
        sl = max(bar_high, cur_bb_mid) + 0.30 * cur_atr
        sl_dist = abs(sl - bar_close)
        entry_low = bar_close - 0.05 * cur_atr
        entry_high = bar_close + 0.15 * cur_atr
        max_chase = bar_close - 0.18 * cur_atr
        tp1 = bar_close - 1.35 * sl_dist
        tp2 = bar_close - 2.40 * sl_dist
        conf = (
            0.72
            + min(0.10, (vol_ratio - 1.80) * 0.04)
            + (0.07 if obi <= -0.18 else 0.0)
            + (0.05 if (btc_context and btc_context.btc_1h_trend_bias == "bearish") else 0.0)
        )
        return _build_signal(
            fast_scalp_profile=fast_scalp_profile,
            symbol=symbol,
            timeframe="5m",
            setup_name="VOLATILITY_SQUEEZE_BREAKOUT",
            side="SHORT",
            entry_low=entry_low,
            entry_high=entry_high,
            max_chase_price=max_chase,
            stop_loss=sl,
            tp1=tp1,
            tp2=tp2,
            ttl_seconds=150,
            time_exit_minutes=18,
            confidence_score=conf,
            ts=ts,
            btc_context=btc_context,
            obi=obi,
            mexc_ref_price=mexc_ref_price,
            account_equity_usd=account_equity_usd,
            reasons=[
                f"Nen lo xo BB lot trong Keltner ({sq_bars}/5 nen M5) -> pha thung day {prior_low:g}",
                f"Volume no {vol_ratio:.1f}x MA20 | Than nen dac {body_ratio * 100:.0f}% | OBI {obi:+.2f}",
            ],
        )

    return None


def _detect_session_orb_breakout(
    symbol: str,
    df_m5: pd.DataFrame,
    btc_context: Optional[BTCMacroContext],
    obi: float,
    mexc_ref_price: Optional[float],
    account_equity_usd: float,
    fast_scalp_profile: bool = True,
) -> Optional[SniperSignal]:
    """Setup 6: M5 Opening Range Breakout (London Open 08:00 UTC / 15:00 VN & NY Open 13:30 UTC / 20:30 VN)."""
    if len(df_m5) < 18:
        return None

    bar = df_m5.iloc[-1]
    prev = df_m5.iloc[-2]
    ts = bar["timestamp"].to_pydatetime()
    t_utc = ts.astimezone(timezone.utc) if ts.tzinfo is not None else ts.replace(tzinfo=timezone.utc)
    mins_day = t_utc.hour * 60 + t_utc.minute

    # Determine active ORB session window (15-min opening range -> breakout window next 75 min)
    if 8 * 60 + 15 <= mins_day <= 9 * 60 + 30:
        session_name = "LONDON_ORB (15h VN)"
        or_start_min, or_end_min = 8 * 60, 8 * 60 + 15
    elif 13 * 60 + 45 <= mins_day <= 15 * 60:
        session_name = "NY_ORB (20h30 VN)"
        or_start_min, or_end_min = 13 * 60 + 30, 13 * 60 + 45
    else:
        return None

    # Extract same-day 15-minute Opening Range bars (3 M5 bars)
    same_day = df_m5[df_m5["timestamp"].dt.tz_convert("UTC").dt.date == t_utc.date()]
    bar_mins = same_day["timestamp"].dt.tz_convert("UTC").dt.hour * 60 + same_day["timestamp"].dt.tz_convert("UTC").dt.minute
    or_bars = same_day[(bar_mins >= or_start_min) & (bar_mins < or_end_min)]
    if len(or_bars) < 2:
        return None

    orb_high = float(or_bars["high"].max())
    orb_low = float(or_bars["low"].min())
    orb_mid = (orb_high + orb_low) / 2.0
    if orb_mid <= 0.0:
        return None
    orb_range_pct = (orb_high - orb_low) / orb_mid
    if orb_range_pct < 0.0015 or orb_range_pct > 0.0180:
        return None

    atr_s = _atr(df_m5, 14)
    vwap_s = _rolling_vwap(df_m5, 36)
    vol_ma = df_m5["volume"].rolling(20, min_periods=10).mean()

    bar_open = float(bar["open"])
    bar_high = float(bar["high"])
    bar_low = float(bar["low"])
    bar_close = float(bar["close"])
    bar_vol = float(bar["volume"])
    prev_close = float(prev["close"])
    cur_atr = max(1e-9, float(atr_s.iloc[-1]))
    cur_vwap = float(vwap_s.iloc[-1])
    avg_vol = max(1e-9, float(vol_ma.iloc[-2]))
    vol_ratio = bar_vol / avg_vol

    if bar_close <= 0.0 or (cur_atr / bar_close) < 0.0010 or vol_ratio < 1.50:
        return None

    body_ratio = abs(bar_close - bar_open) / max(1e-9, bar_high - bar_low)
    if body_ratio < 0.50:
        return None

    # Fresh ORB LONG Breakout
    if prev_close <= orb_high and bar_close > orb_high * 1.0003 and bar_close > cur_vwap and obi >= 0.05:
        if btc_context is not None and (
            btc_context.shock_state == "dump_shock" or btc_context.btc_1h_trend_bias == "bearish"
        ):
            return None
        sl = min(bar_low, orb_high) - 0.40 * cur_atr
        sl_dist = abs(bar_close - sl)
        entry_low = max(orb_high, bar_close - 0.15 * cur_atr)
        entry_high = bar_close + 0.05 * cur_atr
        max_chase = bar_close + 0.18 * cur_atr
        tp1 = bar_close + 1.35 * sl_dist
        tp2 = bar_close + 2.35 * sl_dist
        conf = (
            0.73
            + min(0.09, (vol_ratio - 1.50) * 0.04)
            + (0.06 if obi >= 0.18 else 0.0)
            + (0.05 if (btc_context and btc_context.btc_1h_trend_bias == "bullish") else 0.0)
        )
        return _build_signal(
            fast_scalp_profile=fast_scalp_profile,
            symbol=symbol,
            timeframe="5m",
            setup_name="SESSION_ORB_BREAKOUT",
            side="LONG",
            entry_low=entry_low,
            entry_high=entry_high,
            max_chase_price=max_chase,
            stop_loss=sl,
            tp1=tp1,
            tp2=tp2,
            ttl_seconds=150,
            time_exit_minutes=18,
            confidence_score=conf,
            ts=ts,
            btc_context=btc_context,
            obi=obi,
            mexc_ref_price=mexc_ref_price,
            account_equity_usd=account_equity_usd,
            reasons=[
                f"Pha bien mo phien {session_name} tren {orb_high:g} (bien 15p: {orb_range_pct * 100:.2f}%)",
                f"Dong tren VWAP {cur_vwap:g} | Volume {vol_ratio:.1f}x MA20 | OBI {obi:+.2f}",
            ],
        )

    # Fresh ORB SHORT Breakout
    if prev_close >= orb_low and bar_close < orb_low * 0.9997 and bar_close < cur_vwap and obi <= -0.05:
        if btc_context is not None and (
            btc_context.shock_state == "pump_shock" or btc_context.btc_1h_trend_bias == "bullish"
        ):
            return None
        sl = max(bar_high, orb_low) + 0.40 * cur_atr
        sl_dist = abs(sl - bar_close)
        entry_low = bar_close - 0.05 * cur_atr
        entry_high = min(orb_low, bar_close + 0.15 * cur_atr)
        max_chase = bar_close - 0.18 * cur_atr
        tp1 = bar_close - 1.35 * sl_dist
        tp2 = bar_close - 2.35 * sl_dist
        conf = (
            0.73
            + min(0.09, (vol_ratio - 1.50) * 0.04)
            + (0.06 if obi <= -0.18 else 0.0)
            + (0.05 if (btc_context and btc_context.btc_1h_trend_bias == "bearish") else 0.0)
        )
        return _build_signal(
            fast_scalp_profile=fast_scalp_profile,
            symbol=symbol,
            timeframe="5m",
            setup_name="SESSION_ORB_BREAKOUT",
            side="SHORT",
            entry_low=entry_low,
            entry_high=entry_high,
            max_chase_price=max_chase,
            stop_loss=sl,
            tp1=tp1,
            tp2=tp2,
            ttl_seconds=150,
            time_exit_minutes=18,
            confidence_score=conf,
            ts=ts,
            btc_context=btc_context,
            obi=obi,
            mexc_ref_price=mexc_ref_price,
            account_equity_usd=account_equity_usd,
            reasons=[
                f"Pha bien mo phien {session_name} duoi {orb_low:g} (bien 15p: {orb_range_pct * 100:.2f}%)",
                f"Dong duoi VWAP {cur_vwap:g} | Volume {vol_ratio:.1f}x MA20 | OBI {obi:+.2f}",
            ],
        )

    return None


def _detect_btc_leader_alt_laggard(
    symbol: str,
    df_alt_m1: pd.DataFrame,
    df_btc_m1: Optional[pd.DataFrame],
    btc_context: Optional[BTCMacroContext],
    obi: float,
    cvd_snapshot: Optional[Dict[str, float]],
    mexc_ref_price: Optional[float],
    account_equity_usd: float,
    fast_scalp_profile: bool = True,
) -> Optional[SniperSignal]:
    """Setup #7 (Fast-Scalp 2-10m): BTC closes a clean high-volume M1 impulse while high-beta Alt lags behind."""
    if symbol.upper().startswith("BTC/") or df_btc_m1 is None:
        return None
    df_alt_m1, df_btc_m1 = _align_cross_asset(df_alt_m1, df_btc_m1)
    if len(df_alt_m1) < 20 or len(df_btc_m1) < 20:
        return None

    btc_last = df_btc_m1.iloc[-1]
    btc_prev = df_btc_m1.iloc[-2]
    btc_open2 = float(btc_prev["open"])
    btc_close = float(btc_last["close"])
    btc_high = max(float(btc_prev["high"]), float(btc_last["high"]))
    btc_low = min(float(btc_prev["low"]), float(btc_last["low"]))
    if btc_open2 <= 0.0 or btc_high <= btc_low:
        return None

    btc_ret = (btc_close - btc_open2) / btc_open2
    btc_body_ratio = abs(btc_close - btc_open2) / max(1e-12, btc_high - btc_low)
    btc_vol_ma = float(df_btc_m1["volume"].iloc[-17:-2].mean())
    btc_vol_cur = float(btc_last["volume"])
    if btc_vol_ma <= 0.0:
        return None
    btc_vol_ratio = btc_vol_cur / btc_vol_ma

    # Require genuine BTC breakout impulse (avoid micro noise / fakeout wicks)
    if abs(btc_ret) < 0.0022 or btc_body_ratio < 0.52 or btc_vol_ratio < 1.45:
        return None

    alt_last = df_alt_m1.iloc[-1]
    alt_prev = df_alt_m1.iloc[-2]
    alt_open2 = float(alt_prev["open"])
    alt_close = float(alt_last["close"])
    if alt_open2 <= 0.0 or alt_close <= 0.0:
        return None
    alt_ret = (alt_close - alt_open2) / alt_open2

    side = "LONG" if btc_ret > 0.0 else "SHORT"
    aligned_alt_ret = alt_ret if side == "LONG" else -alt_ret
    btc_abs = abs(btc_ret)

    # Altcoin must lag behind BTC (still has catch-up room) and not be fighting violently opposite
    if aligned_alt_ret > (0.45 * btc_abs) or aligned_alt_ret < (-0.30 * btc_abs):
        return None

    cvd_usd = float((cvd_snapshot or {}).get("cvd_60s_usd", 0.0) or 0.0)
    cvd_buy = float((cvd_snapshot or {}).get("buy_ratio_60s", 0.5) or 0.5)
    # Require non-hostile orderflow
    if side == "LONG" and obi < -0.20:
        return None
    if side == "SHORT" and obi > 0.20:
        return None

    atr_val = float(_atr(df_alt_m1, period=14).iloc[-1])
    if atr_val <= 0.0 or (atr_val / alt_close) < 0.0007:
        return None

    recent_low = float(df_alt_m1["low"].iloc[-4:].min())
    recent_high = float(df_alt_m1["high"].iloc[-4:].max())
    ts = alt_last["timestamp"].to_pydatetime()

    if side == "LONG":
        raw_sl = min(recent_low, alt_close - 1.35 * atr_val)
        sl_dist = max(alt_close * 0.0024, min(alt_close * 0.0055, alt_close - raw_sl))
        sl = alt_close - sl_dist
        entry_low = alt_close - 0.12 * sl_dist
        entry_high = alt_close + 0.06 * sl_dist
        max_chase = alt_close + 0.22 * sl_dist
        tp1 = alt_close + 1.0 * sl_dist
        tp2 = alt_close + 1.8 * sl_dist
    else:
        raw_sl = max(recent_high, alt_close + 1.35 * atr_val)
        sl_dist = max(alt_close * 0.0024, min(alt_close * 0.0055, raw_sl - alt_close))
        sl = alt_close + sl_dist
        entry_low = alt_close - 0.06 * sl_dist
        entry_high = alt_close + 0.12 * sl_dist
        max_chase = alt_close - 0.22 * sl_dist
        tp1 = alt_close - 1.0 * sl_dist
        tp2 = alt_close - 1.8 * sl_dist

    conf = 0.75 + min(0.10, (btc_vol_ratio - 1.45) * 0.05) + min(0.06, (btc_abs - 0.0022) * 18.0)
    if (side == "LONG" and (cvd_usd > 15_000 or cvd_buy >= 0.56)) or (
        side == "SHORT" and (cvd_usd < -15_000 or cvd_buy <= 0.44)
    ):
        conf += 0.05

    return _build_signal(
        symbol=symbol,
        timeframe="1m",
        setup_name="BTC_LEADER_ALT_LAGGARD",
        side=side,
        entry_low=entry_low,
        entry_high=entry_high,
        max_chase_price=max_chase,
        stop_loss=sl,
        tp1=tp1,
        tp2=tp2,
        ttl_seconds=75,
        time_exit_minutes=10,
        confidence_score=min(0.92, conf),
        ts=ts,
        btc_context=btc_context,
        obi=obi,
        mexc_ref_price=mexc_ref_price,
        account_equity_usd=account_equity_usd,
        fast_scalp_profile=fast_scalp_profile,
        reasons=[
            f"BTC bứt phá {btc_ret * 100:+.2f}% (Vol {btc_vol_ratio:.1f}x) trong khi {symbol} mới chạy {alt_ret * 100:+.2f}% (trễ nhịp)",
            f"Đánh đuổi thuận sóng BTC",
        ],
    )


def _detect_cvd_absorption_reversal(
    symbol: str,
    df_m1: pd.DataFrame,
    btc_context: Optional[BTCMacroContext],
    obi: float,
    cvd_snapshot: Optional[Dict[str, float]],
    mexc_ref_price: Optional[float],
    account_equity_usd: float,
    trend_day_dir: Optional[str] = None,
    fast_scalp_profile: bool = True,
) -> Optional[SniperSignal]:
    """Setup #8 (Fast-Scalp 3-12m): Price sweeps local low/high with wick while real aggTrade CVD absorbs aggressively."""
    if not cvd_snapshot or len(df_m1) < 20:
        return None
    trade_cnt = int(cvd_snapshot.get("trade_count_60s", 0) or 0)
    if trade_cnt < 5:
        return None

    cvd_60s = float(cvd_snapshot.get("cvd_60s_usd", 0.0) or 0.0)
    buy_ratio = float(cvd_snapshot.get("buy_ratio_60s", 0.5) or 0.5)

    last = df_m1.iloc[-1]
    prev_window = df_m1.iloc[-13:-1]
    o = float(last["open"])
    h = float(last["high"])
    l = float(last["low"])
    c = float(last["close"])
    bar_range = h - l
    if c <= 0.0 or bar_range <= 1e-12:
        return None

    atr_val = float(_atr(df_m1, period=14).iloc[-1])
    if atr_val <= 0.0 or (atr_val / c) < 0.0007:
        return None

    swing_low = float(prev_window["low"].min())
    swing_high = float(prev_window["high"].max())
    lower_wick_ratio = (min(o, c) - l) / bar_range
    upper_wick_ratio = (h - max(o, c)) / bar_range
    ts = last["timestamp"].to_pydatetime()

    # Bullish CVD Absorption: sweeps below 12m low + lower wick >= 35% + closes back above swing low + positive CVD
    if (
        trend_day_dir != "BEAR_TREND_DAY"
        and l < swing_low
        and c >= swing_low
        and lower_wick_ratio >= 0.35
        and (cvd_60s >= 25_000.0 or buy_ratio >= 0.58)
    ):
        sl_dist = max(c * 0.0024, min(c * 0.0055, (c - l) + 0.15 * atr_val))
        sl = c - sl_dist
        return _build_signal(
            symbol=symbol,
            timeframe="1m",
            setup_name="CVD_ABSORPTION_REVERSAL",
            side="LONG",
            entry_low=c - 0.15 * sl_dist,
            entry_high=c + 0.05 * sl_dist,
            max_chase_price=c + 0.22 * sl_dist,
            stop_loss=sl,
            tp1=c + 1.0 * sl_dist,
            tp2=c + 1.8 * sl_dist,
            ttl_seconds=75,
            time_exit_minutes=12,
            confidence_score=min(0.92, 0.78 + min(0.10, max(0.0, buy_ratio - 0.55) * 0.5)),
            ts=ts,
            btc_context=btc_context,
            obi=obi,
            mexc_ref_price=mexc_ref_price,
            account_equity_usd=account_equity_usd,
            fast_scalp_profile=fast_scalp_profile,
            reasons=[
                f"Quét đáy {swing_low:g} rút râu {lower_wick_ratio * 100:.0f}% nhưng CVD khớp thật DƯƠNG +${cvd_60s / 1000.0:.0f}K (Mua {buy_ratio * 100:.0f}%)",
                "Cá mập hấp thụ sạch lực xả (chống bẫy kê tường ảo)",
            ],
        )

    # Bearish CVD Absorption: sweeps above 12m high + upper wick >= 35% + closes back below swing high + negative CVD
    if (
        trend_day_dir != "BULL_TREND_DAY"
        and h > swing_high
        and c <= swing_high
        and upper_wick_ratio >= 0.35
        and (cvd_60s <= -25_000.0 or buy_ratio <= 0.42)
    ):
        sl_dist = max(c * 0.0024, min(c * 0.0055, (h - c) + 0.15 * atr_val))
        sl = c + sl_dist
        return _build_signal(
            symbol=symbol,
            timeframe="1m",
            setup_name="CVD_ABSORPTION_REVERSAL",
            side="SHORT",
            entry_low=c - 0.05 * sl_dist,
            entry_high=c + 0.15 * sl_dist,
            max_chase_price=c - 0.22 * sl_dist,
            stop_loss=sl,
            tp1=c - 1.0 * sl_dist,
            tp2=c - 1.8 * sl_dist,
            ttl_seconds=75,
            time_exit_minutes=12,
            confidence_score=min(0.92, 0.78 + min(0.10, max(0.0, 0.45 - buy_ratio) * 0.5)),
            ts=ts,
            btc_context=btc_context,
            obi=obi,
            mexc_ref_price=mexc_ref_price,
            account_equity_usd=account_equity_usd,
            fast_scalp_profile=fast_scalp_profile,
            reasons=[
                f"Quét đỉnh {swing_high:g} rút râu {upper_wick_ratio * 100:.0f}% nhưng CVD khớp thật ÂM -${abs(cvd_60s) / 1000.0:.0f}K (Bán {(1.0 - buy_ratio) * 100:.0f}%)",
                "Cá mập xả hấp thụ sạch lực kéo FOMO",
            ],
        )

    return None


def _detect_vwap_structure_breakout(
    symbol: str,
    df_tf: pd.DataFrame,
    timeframe: str,
    btc_context: Optional[BTCMacroContext],
    obi: float,
    cvd_snapshot: Optional[Dict[str, float]],
    mexc_ref_price: Optional[float],
    account_equity_usd: float,
    fast_scalp_profile: bool = True,
) -> Optional[SniperSignal]:
    """Setup #9 (24/7 Trend Impulse Breakout/Breakdown): Solid M3/M5 candle breaks VWAP + EMA9/21 + 10-bar structure."""
    if len(df_tf) < 24:
        return None

    ema9 = _ema(df_tf["close"], 9)
    ema21 = _ema(df_tf["close"], 21)
    vwap = _rolling_vwap(df_tf, 36)
    atr_s = _atr(df_tf, 14)
    adx_s = _adx(df_tf, 14)
    vol_ma = df_tf["volume"].rolling(20, min_periods=10).mean()

    bar = df_tf.iloc[-1]
    prev = df_tf.iloc[-2]
    prior10 = df_tf.iloc[-11:-1]

    bar_open = float(bar["open"])
    bar_high = float(bar["high"])
    bar_low = float(bar["low"])
    bar_close = float(bar["close"])
    bar_vol = float(bar["volume"])
    bar_range = bar_high - bar_low
    if bar_open <= 0.0 or bar_close <= 0.0 or bar_range <= 1e-12:
        return None

    cur_ema9 = float(ema9.iloc[-1])
    cur_ema21 = float(ema21.iloc[-1])
    cur_vwap = float(vwap.iloc[-1])
    cur_atr = max(1e-9, float(atr_s.iloc[-1]))
    cur_adx = float(adx_s.iloc[-1])
    avg_vol = max(1e-9, float(vol_ma.iloc[-2]) if len(vol_ma) >= 2 else bar_vol)
    vol_ratio = bar_vol / avg_vol

    body = abs(bar_close - bar_open)
    body_ratio = body / bar_range
    move_pct = body / bar_open

    if cur_adx < 20.0 or (cur_atr / bar_close) < 0.0010:
        return None
    if body_ratio < 0.55 or vol_ratio < 1.60:
        return None
    if move_pct < 0.0022 or move_pct > 0.0085:
        return None

    prior_low = float(prior10["low"].min())
    prior_high = float(prior10["high"].max())
    prev_close = float(prev["close"])
    ts = bar["timestamp"].to_pydatetime()

    cvd_usd = float((cvd_snapshot or {}).get("cvd_60s_usd", 0.0) or 0.0)
    cvd_cnt = int((cvd_snapshot or {}).get("trade_count_60s", 0) or 0)

    # SHORT Breakdown: fresh solid red candle breaking below VWAP + EMA9 + EMA21 + 10-bar support
    if (
        bar_close < bar_open
        and bar_close < min(cur_vwap, cur_ema9, cur_ema21)
        and bar_close < prior_low
        and (bar_open >= min(cur_vwap, cur_ema21) * 0.9985 or prev_close >= prior_low * 0.9995)
    ):
        if btc_context is not None and (
            btc_context.shock_state == "pump_shock" or btc_context.btc_15m_zscore > 1.25
        ):
            return None
        if obi > 0.20 or (cvd_cnt >= 5 and cvd_usd > 35_000.0):
            return None

        sl = max(bar_high, cur_ema21) + 0.35 * cur_atr
        sl_dist = abs(sl - bar_close)
        conf = 0.72 + min(0.10, (vol_ratio - 1.60) * 0.05) + min(0.06, (cur_adx - 20.0) * 0.003)
        if obi <= -0.15 or (cvd_cnt >= 5 and cvd_usd <= -20_000.0):
            conf += 0.05
        return _build_signal(
            symbol=symbol,
            timeframe=timeframe,
            setup_name="VWAP_STRUCTURE_BREAKOUT",
            side="SHORT",
            entry_low=bar_close - 0.05 * cur_atr,
            entry_high=bar_close + 0.16 * cur_atr,
            max_chase_price=bar_close - 0.22 * cur_atr,
            stop_loss=sl,
            tp1=bar_close - 0.90 * sl_dist,
            tp2=bar_close - 1.55 * sl_dist,
            ttl_seconds=90,
            time_exit_minutes=12,
            confidence_score=min(0.92, conf),
            ts=ts,
            btc_context=btc_context,
            obi=obi,
            mexc_ref_price=mexc_ref_price,
            account_equity_usd=account_equity_usd,
            fast_scalp_profile=fast_scalp_profile,
            reasons=[
                f"Nến {timeframe.upper()} thân đặc {body_ratio * 100:.0f}% phá gãy VWAP ({cur_vwap:g}) + EMA21 + đáy 10 nến ({prior_low:g})",
                f"ADX {cur_adx:.0f} · Volume {vol_ratio:.1f}x MA20",
            ],
        )

    # LONG Breakout: fresh solid green candle breaking above VWAP + EMA9 + EMA21 + 10-bar resistance
    if (
        bar_close > bar_open
        and bar_close > max(cur_vwap, cur_ema9, cur_ema21)
        and bar_close > prior_high
        and (bar_open <= max(cur_vwap, cur_ema21) * 1.0015 or prev_close <= prior_high * 1.0005)
    ):
        if btc_context is not None and (
            btc_context.shock_state == "dump_shock" or btc_context.btc_15m_zscore < -1.25
        ):
            return None
        if obi < -0.20 or (cvd_cnt >= 5 and cvd_usd < -35_000.0):
            return None

        sl = min(bar_low, cur_ema21) - 0.35 * cur_atr
        sl_dist = abs(bar_close - sl)
        conf = 0.72 + min(0.10, (vol_ratio - 1.60) * 0.05) + min(0.06, (cur_adx - 20.0) * 0.003)
        if obi >= 0.15 or (cvd_cnt >= 5 and cvd_usd >= 20_000.0):
            conf += 0.05
        return _build_signal(
            symbol=symbol,
            timeframe=timeframe,
            setup_name="VWAP_STRUCTURE_BREAKOUT",
            side="LONG",
            entry_low=bar_close - 0.16 * cur_atr,
            entry_high=bar_close + 0.05 * cur_atr,
            max_chase_price=bar_close + 0.22 * cur_atr,
            stop_loss=sl,
            tp1=bar_close + 0.90 * sl_dist,
            tp2=bar_close + 1.55 * sl_dist,
            ttl_seconds=90,
            time_exit_minutes=12,
            confidence_score=min(0.92, conf),
            ts=ts,
            btc_context=btc_context,
            obi=obi,
            mexc_ref_price=mexc_ref_price,
            account_equity_usd=account_equity_usd,
            fast_scalp_profile=fast_scalp_profile,
            reasons=[
                f"Nến {timeframe.upper()} thân đặc {body_ratio * 100:.0f}% phá vượt VWAP ({cur_vwap:g}) + EMA21 + đỉnh 10 nến ({prior_high:g})",
                f"ADX {cur_adx:.0f} · Volume {vol_ratio:.1f}x MA20",
            ],
        )

    return None


def _compute_rolling_volume_profile(
    df_m1: pd.DataFrame,
    lookback: int = 120,
    bins: int = 24,
) -> Optional[Tuple[float, float, float]]:
    """Compute local 2h Rolling Volume Profile (VAL, POC, VAH) at 70% value area with zero REST calls."""
    if len(df_m1) < 45:
        return None
    window = df_m1.iloc[-min(len(df_m1), lookback) :]
    p_low = float(window["low"].min())
    p_high = float(window["high"].max())
    if p_low <= 0.0 or p_high <= p_low:
        return None

    typical = ((window["high"] + window["low"] + window["close"]) / 3.0).to_numpy(dtype=float)
    vols = np.maximum(0.0, window["volume"].to_numpy(dtype=float))
    total_vol = float(vols.sum())
    if total_vol <= 1e-9:
        return None

    edges = np.linspace(p_low, p_high, bins + 1)
    idx = np.clip(np.searchsorted(edges, typical, side="right") - 1, 0, bins - 1)
    hist = np.bincount(idx, weights=vols, minlength=bins)
    poc_idx = int(np.argmax(hist))
    poc_price = float((edges[poc_idx] + edges[poc_idx + 1]) / 2.0)

    # Standard Market Profile expansion from POC until >= 70% total volume captured
    target = 0.70 * total_vol
    acc = float(hist[poc_idx])
    lo_i = poc_idx
    hi_i = poc_idx
    while acc < target and (lo_i > 0 or hi_i < bins - 1):
        left_v = float(hist[lo_i - 1]) if lo_i > 0 else -1.0
        right_v = float(hist[hi_i + 1]) if hi_i < bins - 1 else -1.0
        if right_v >= left_v and hi_i < bins - 1:
            hi_i += 1
            acc += float(hist[hi_i])
        elif lo_i > 0:
            lo_i -= 1
            acc += float(hist[lo_i])
        else:
            break

    val_price = float(edges[lo_i])
    vah_price = float(edges[hi_i + 1])
    if vah_price <= val_price or poc_price <= 0.0:
        return None
    return (val_price, poc_price, vah_price)


def _detect_break_and_retest_flip(
    symbol: str,
    df_tf: pd.DataFrame,
    timeframe: str,
    btc_context: Optional[BTCMacroContext],
    obi: float,
    cvd_snapshot: Optional[Dict[str, float]],
    mexc_ref_price: Optional[float],
    account_equity_usd: float,
    fast_scalp_profile: bool = True,
) -> Optional[SniperSignal]:
    """Setup #10 (24/7): Clean S/R structure break with volume -> low-volume pullback retest -> flip bounce."""
    if len(df_tf) < 28:
        return None

    atr_s = _atr(df_tf, 14)
    vol_ma = df_tf["volume"].rolling(20, min_periods=10).mean()
    cur_atr = max(1e-9, float(atr_s.iloc[-1]))

    bar = df_tf.iloc[-1]
    bar_open = float(bar["open"])
    bar_high = float(bar["high"])
    bar_low = float(bar["low"])
    bar_close = float(bar["close"])
    bar_range = bar_high - bar_low
    if bar_open <= 0.0 or bar_close <= 0.0 or bar_range <= 1e-12 or (cur_atr / bar_close) < 0.0010:
        return None

    ts = bar["timestamp"].to_pydatetime()
    cvd_usd = float((cvd_snapshot or {}).get("cvd_60s_usd", 0.0) or 0.0)
    cvd_cnt = int((cvd_snapshot or {}).get("trade_count_60s", 0) or 0)

    # Scan for a breakout bar 2..8 bars ago that broke a prior 12-bar swing level with Vol >= 1.5x
    n = len(df_tf)
    best_long: Optional[Tuple[int, float, float]] = None
    best_short: Optional[Tuple[int, float, float]] = None
    for offset in range(2, 9):
        brk_pos = n - 1 - offset
        if brk_pos < 14:
            continue
        prior_win = df_tf.iloc[brk_pos - 12 : brk_pos]
        res_lvl = float(prior_win["high"].max())
        sup_lvl = float(prior_win["low"].min())
        b = df_tf.iloc[brk_pos]
        b_open = float(b["open"])
        b_close = float(b["close"])
        b_high = float(b["high"])
        b_low = float(b["low"])
        b_rng = max(1e-12, b_high - b_low)
        b_body_ratio = abs(b_close - b_open) / b_rng
        b_avg_vol = max(1e-9, float(vol_ma.iloc[brk_pos - 1]))
        b_vol_ratio = float(b["volume"]) / b_avg_vol
        if b_vol_ratio < 1.50 or b_body_ratio < 0.45:
            continue

        between = df_tf.iloc[brk_pos + 1 : n - 1]
        # Bullish Break -> Resistance becomes Support
        if b_close > res_lvl and b_open <= res_lvl * 1.002 and best_long is None:
            if len(between) == 0 or float(between["close"].min()) >= res_lvl - 0.50 * cur_atr:
                best_long = (offset, res_lvl, b_vol_ratio)
        # Bearish Break -> Support becomes Resistance
        if b_close < sup_lvl and b_open >= sup_lvl * 0.998 and best_short is None:
            if len(between) == 0 or float(between["close"].max()) <= sup_lvl + 0.50 * cur_atr:
                best_short = (offset, sup_lvl, b_vol_ratio)

    # LONG Retest Flip
    if best_long is not None:
        offset, level, brk_vol_r = best_long
        lower_wick_ratio = (min(bar_open, bar_close) - bar_low) / bar_range
        touched = (bar_low <= level + 0.45 * cur_atr) and (bar_low >= level - 0.55 * cur_atr)
        bounced = bar_close > level and (bar_close > bar_open or lower_wick_ratio >= 0.35)
        if touched and bounced and obi >= -0.10:
            if not (
                (btc_context is not None and (btc_context.shock_state == "dump_shock" or btc_context.btc_15m_zscore < -1.25))
                or (cvd_cnt >= 5 and cvd_usd <= -35_000.0)
            ):
                sl = min(bar_low, level) - 0.35 * cur_atr
                sl_dist = abs(bar_close - sl)
                conf = 0.74 + min(0.08, (brk_vol_r - 1.50) * 0.04) + (0.05 if obi >= 0.12 else 0.0)
                if cvd_cnt >= 5 and cvd_usd >= 15_000.0:
                    conf += 0.05
                return _build_signal(
                    symbol=symbol,
                    timeframe=timeframe,
                    setup_name="BREAK_AND_RETEST_FLIP",
                    side="LONG",
                    entry_low=min(bar_close, level + 0.08 * cur_atr),
                    entry_high=bar_close + 0.06 * cur_atr,
                    max_chase_price=bar_close + 0.22 * cur_atr,
                    stop_loss=sl,
                    tp1=bar_close + 0.90 * sl_dist,
                    tp2=bar_close + 1.55 * sl_dist,
                    ttl_seconds=120,
                    time_exit_minutes=14,
                    confidence_score=min(0.92, conf),
                    ts=ts,
                    btc_context=btc_context,
                    obi=obi,
                    mexc_ref_price=mexc_ref_price,
                    account_equity_usd=account_equity_usd,
                    fast_scalp_profile=fast_scalp_profile,
                    reasons=[
                        f"Phá cản {level:g} (Vol {brk_vol_r:.1f}x cách {offset} nến) → hồi test đổi vai S/R bật xanh",
                        f"Rút chân {lower_wick_ratio * 100:.0f}% trên mốc flip · OBI {obi:+.2f}",
                    ],
                )

    # SHORT Retest Flip
    if best_short is not None:
        offset, level, brk_vol_r = best_short
        upper_wick_ratio = (bar_high - max(bar_open, bar_close)) / bar_range
        touched = (bar_high >= level - 0.45 * cur_atr) and (bar_high <= level + 0.55 * cur_atr)
        rejected = bar_close < level and (bar_close < bar_open or upper_wick_ratio >= 0.35)
        if touched and rejected and obi <= 0.10:
            if not (
                (btc_context is not None and (btc_context.shock_state == "pump_shock" or btc_context.btc_15m_zscore > 1.25))
                or (cvd_cnt >= 5 and cvd_usd >= 35_000.0)
            ):
                sl = max(bar_high, level) + 0.35 * cur_atr
                sl_dist = abs(sl - bar_close)
                conf = 0.74 + min(0.08, (brk_vol_r - 1.50) * 0.04) + (0.05 if obi <= -0.12 else 0.0)
                if cvd_cnt >= 5 and cvd_usd <= -15_000.0:
                    conf += 0.05
                return _build_signal(
                    symbol=symbol,
                    timeframe=timeframe,
                    setup_name="BREAK_AND_RETEST_FLIP",
                    side="SHORT",
                    entry_low=bar_close - 0.06 * cur_atr,
                    entry_high=max(bar_close, level - 0.08 * cur_atr),
                    max_chase_price=bar_close - 0.22 * cur_atr,
                    stop_loss=sl,
                    tp1=bar_close - 0.90 * sl_dist,
                    tp2=bar_close - 1.55 * sl_dist,
                    ttl_seconds=120,
                    time_exit_minutes=14,
                    confidence_score=min(0.92, conf),
                    ts=ts,
                    btc_context=btc_context,
                    obi=obi,
                    mexc_ref_price=mexc_ref_price,
                    account_equity_usd=account_equity_usd,
                    fast_scalp_profile=fast_scalp_profile,
                    reasons=[
                        f"Phá gãy hỗ trợ {level:g} (Vol {brk_vol_r:.1f}x cách {offset} nến) → hồi test đổi vai S/R bị đạp đỏ",
                        f"Râu trên {upper_wick_ratio * 100:.0f}% dưới mốc flip · OBI {obi:+.2f}",
                    ],
                )

    return None


def _detect_fvg_vwap_mitigation(
    symbol: str,
    df_tf: pd.DataFrame,
    df_m15: pd.DataFrame,
    timeframe: str,
    btc_context: Optional[BTCMacroContext],
    obi: float,
    cvd_snapshot: Optional[Dict[str, float]],
    mexc_ref_price: Optional[float],
    account_equity_usd: float,
    fast_scalp_profile: bool = True,
) -> Optional[SniperSignal]:
    """Setup #11 (24/7 ICT): 3-candle Fair Value Gap aligned with VWAP + M15 bias -> retest mitigation bounce."""
    if len(df_tf) < 26:
        return None

    vwap_s = _rolling_vwap(df_tf, 36)
    atr_s = _atr(df_tf, 14)
    cur_vwap = float(vwap_s.iloc[-1])
    cur_atr = max(1e-9, float(atr_s.iloc[-1]))

    bar = df_tf.iloc[-1]
    bar_open = float(bar["open"])
    bar_high = float(bar["high"])
    bar_low = float(bar["low"])
    bar_close = float(bar["close"])
    bar_range = bar_high - bar_low
    if bar_open <= 0.0 or bar_close <= 0.0 or bar_range <= 1e-12 or (cur_atr / bar_close) < 0.0010:
        return None

    m15_bull_ok = True
    m15_bear_ok = True
    if len(df_m15) >= 21:
        m15_e9 = float(_ema(df_m15["close"], 9).iloc[-1])
        m15_e21 = float(_ema(df_m15["close"], 21).iloc[-1])
        m15_bull_ok = m15_e9 >= m15_e21 * 0.9985
        m15_bear_ok = m15_e9 <= m15_e21 * 1.0015

    ts = bar["timestamp"].to_pydatetime()
    cvd_usd = float((cvd_snapshot or {}).get("cvd_60s_usd", 0.0) or 0.0)
    cvd_cnt = int((cvd_snapshot or {}).get("trade_count_60s", 0) or 0)

    n = len(df_tf)
    # Search most recent unmitigated 3-candle FVG from 2..12 bars back
    for offset in range(2, 13):
        c3_pos = n - 1 - offset
        if c3_pos < 2:
            continue
        c1_high = float(df_tf.iloc[c3_pos - 2]["high"])
        c1_low = float(df_tf.iloc[c3_pos - 2]["low"])
        c3_low = float(df_tf.iloc[c3_pos]["low"])
        c3_high = float(df_tf.iloc[c3_pos]["high"])
        between = df_tf.iloc[c3_pos + 1 : n - 1]

        # Bullish FVG: Low[c3] > High[c1]
        bull_gap = c3_low - c1_high
        if (
            bull_gap >= 0.35 * cur_atr
            and m15_bull_ok
            and bar_close >= cur_vwap * 0.9985
            and (len(between) == 0 or float(between["low"].min()) >= c1_high - 0.15 * cur_atr)
        ):
            fvg_bot, fvg_top = c1_high, c3_low
            fvg_mid = (fvg_bot + fvg_top) / 2.0
            touched = bar_low <= fvg_top and bar_low >= fvg_bot - 0.25 * cur_atr
            bounced = bar_close > bar_open and bar_close >= fvg_mid and bar_close > fvg_bot
            if touched and bounced and obi >= -0.10:
                if not (
                    (btc_context is not None and (btc_context.shock_state == "dump_shock" or btc_context.btc_15m_zscore < -1.25))
                    or (cvd_cnt >= 5 and cvd_usd <= -35_000.0)
                ):
                    sl = min(bar_low, fvg_bot) - 0.30 * cur_atr
                    sl_dist = abs(bar_close - sl)
                    conf = 0.74 + min(0.08, (bull_gap / cur_atr - 0.35) * 0.08) + (0.05 if obi >= 0.12 else 0.0)
                    if cvd_cnt >= 5 and cvd_usd >= 15_000.0:
                        conf += 0.05
                    return _build_signal(
                        symbol=symbol,
                        timeframe=timeframe,
                        setup_name="FVG_VWAP_MITIGATION",
                        side="LONG",
                        entry_low=max(fvg_mid, bar_close - 0.12 * cur_atr),
                        entry_high=bar_close + 0.05 * cur_atr,
                        max_chase_price=bar_close + 0.20 * cur_atr,
                        stop_loss=sl,
                        tp1=bar_close + 0.90 * sl_dist,
                        tp2=bar_close + 1.55 * sl_dist,
                        ttl_seconds=120,
                        time_exit_minutes=14,
                        confidence_score=min(0.92, conf),
                        ts=ts,
                        btc_context=btc_context,
                        obi=obi,
                        mexc_ref_price=mexc_ref_price,
                        account_equity_usd=account_equity_usd,
                        fast_scalp_profile=fast_scalp_profile,
                        reasons=[
                            f"Hồi lấp Bullish FVG [{fvg_bot:g}–{fvg_top:g}] ({bull_gap / cur_atr:.1f}x ATR) hội tụ trên VWAP {cur_vwap:g}",
                            f"Nến {timeframe.upper()} bật xanh qua 50% FVG · OBI {obi:+.2f}",
                        ],
                    )

        # Bearish FVG: High[c3] < Low[c1]
        bear_gap = c1_low - c3_high
        if (
            bear_gap >= 0.35 * cur_atr
            and m15_bear_ok
            and bar_close <= cur_vwap * 1.0015
            and (len(between) == 0 or float(between["high"].max()) <= c1_low + 0.15 * cur_atr)
        ):
            fvg_bot, fvg_top = c3_high, c1_low
            fvg_mid = (fvg_bot + fvg_top) / 2.0
            touched = bar_high >= fvg_bot and bar_high <= fvg_top + 0.25 * cur_atr
            rejected = bar_close < bar_open and bar_close <= fvg_mid and bar_close < fvg_top
            if touched and rejected and obi <= 0.10:
                if not (
                    (btc_context is not None and (btc_context.shock_state == "pump_shock" or btc_context.btc_15m_zscore > 1.25))
                    or (cvd_cnt >= 5 and cvd_usd >= 35_000.0)
                ):
                    sl = max(bar_high, fvg_top) + 0.30 * cur_atr
                    sl_dist = abs(sl - bar_close)
                    conf = 0.74 + min(0.08, (bear_gap / cur_atr - 0.35) * 0.08) + (0.05 if obi <= -0.12 else 0.0)
                    if cvd_cnt >= 5 and cvd_usd <= -15_000.0:
                        conf += 0.05
                    return _build_signal(
                        symbol=symbol,
                        timeframe=timeframe,
                        setup_name="FVG_VWAP_MITIGATION",
                        side="SHORT",
                        entry_low=bar_close - 0.05 * cur_atr,
                        entry_high=min(fvg_mid, bar_close + 0.12 * cur_atr),
                        max_chase_price=bar_close - 0.20 * cur_atr,
                        stop_loss=sl,
                        tp1=bar_close - 0.90 * sl_dist,
                        tp2=bar_close - 1.55 * sl_dist,
                        ttl_seconds=120,
                        time_exit_minutes=14,
                        confidence_score=min(0.92, conf),
                        ts=ts,
                        btc_context=btc_context,
                        obi=obi,
                        mexc_ref_price=mexc_ref_price,
                        account_equity_usd=account_equity_usd,
                        fast_scalp_profile=fast_scalp_profile,
                        reasons=[
                            f"Hồi lấp Bearish FVG [{fvg_bot:g}–{fvg_top:g}] ({bear_gap / cur_atr:.1f}x ATR) hội tụ dưới VWAP {cur_vwap:g}",
                            f"Nến {timeframe.upper()} bật đỏ dưới 50% FVG · OBI {obi:+.2f}",
                        ],
                    )

    return None


def _detect_value_area_failed_auction(
    symbol: str,
    df_m1: pd.DataFrame,
    df_m5: pd.DataFrame,
    btc_context: Optional[BTCMacroContext],
    obi: float,
    cvd_snapshot: Optional[Dict[str, float]],
    mexc_ref_price: Optional[float],
    account_equity_usd: float,
    trend_day_dir: Optional[str] = None,
    fast_scalp_profile: bool = True,
) -> Optional[SniperSignal]:
    """Setup #12 (Auction Market Theory): Failed breakout outside 2h Rolling Value Area (VAH/VAL) -> revert to POC."""
    if len(df_m5) < 16 or len(df_m1) < 55:
        return None
    vp = _compute_rolling_volume_profile(df_m1.iloc[:-10], lookback=120, bins=24)
    if vp is None:
        return None
    val_price, poc_price, vah_price = vp
    if (vah_price - val_price) / poc_price < 0.0045:
        return None

    atr_s = _atr(df_m5, 14)
    cur_atr = max(1e-9, float(atr_s.iloc[-1]))
    bar = df_m5.iloc[-1]
    prev = df_m5.iloc[-2]

    bar_open = float(bar["open"])
    bar_high = float(bar["high"])
    bar_low = float(bar["low"])
    bar_close = float(bar["close"])
    bar_range = bar_high - bar_low
    if bar_open <= 0.0 or bar_close <= 0.0 or bar_range <= 1e-12 or (cur_atr / bar_close) < 0.0010:
        return None

    ts = bar["timestamp"].to_pydatetime()
    cvd_usd = float((cvd_snapshot or {}).get("cvd_60s_usd", 0.0) or 0.0)
    cvd_cnt = int((cvd_snapshot or {}).get("trade_count_60s", 0) or 0)

    # SHORT Failed Auction above VAH -> snap back inside Value Area targeting POC
    poke_high = max(bar_high, float(prev["high"]))
    upper_wick = (bar_high - max(bar_open, bar_close)) / bar_range
    if (
        trend_day_dir != "BULL_TREND_DAY"
        and poke_high > vah_price
        and poc_price < bar_close < vah_price
        and (bar_close - poc_price) >= 0.60 * cur_atr
        and (bar_close < bar_open or upper_wick >= 0.30)
        and (obi <= 0.08 or (cvd_cnt >= 5 and cvd_usd <= -10_000.0))
    ):
        if not (btc_context is not None and btc_context.shock_state == "pump_shock"):
            sl = poke_high + 0.35 * cur_atr
            sl_dist = abs(sl - bar_close)
            tp1_target = min(poc_price, bar_close - 0.90 * sl_dist)
            conf = 0.74 + (0.06 if obi <= -0.12 else 0.0) + (0.05 if (cvd_cnt >= 5 and cvd_usd <= -15_000.0) else 0.0)
            return _build_signal(
                symbol=symbol,
                timeframe="5m",
                setup_name="VALUE_AREA_FAILED_AUCTION",
                side="SHORT",
                entry_low=bar_close - 0.05 * cur_atr,
                entry_high=min(vah_price, bar_close + 0.14 * cur_atr),
                max_chase_price=bar_close - 0.20 * cur_atr,
                stop_loss=sl,
                tp1=tp1_target,
                tp2=bar_close - 1.55 * sl_dist,
                ttl_seconds=120,
                time_exit_minutes=15,
                confidence_score=min(0.92, conf),
                ts=ts,
                btc_context=btc_context,
                obi=obi,
                mexc_ref_price=mexc_ref_price,
                account_equity_usd=account_equity_usd,
                fast_scalp_profile=fast_scalp_profile,
                reasons=[
                    f"Phá giả vượt VAH ({vah_price:g}) rồi đóng tụt ngược vào trong vùng giá trị (Failed Auction)",
                    f"Nhắm nam châm POC {poc_price:g} · VAL {val_price:g} · OBI {obi:+.2f}",
                ],
            )

    # LONG Failed Auction below VAL -> snap back inside Value Area targeting POC
    poke_low = min(bar_low, float(prev["low"]))
    lower_wick = (min(bar_open, bar_close) - bar_low) / bar_range
    if (
        trend_day_dir != "BEAR_TREND_DAY"
        and poke_low < val_price
        and val_price < bar_close < poc_price
        and (poc_price - bar_close) >= 0.60 * cur_atr
        and (bar_close > bar_open or lower_wick >= 0.30)
        and (obi >= -0.08 or (cvd_cnt >= 5 and cvd_usd >= 10_000.0))
    ):
        if not (btc_context is not None and btc_context.shock_state == "dump_shock"):
            sl = poke_low - 0.35 * cur_atr
            sl_dist = abs(bar_close - sl)
            tp1_target = max(poc_price, bar_close + 0.90 * sl_dist)
            conf = 0.74 + (0.06 if obi >= 0.12 else 0.0) + (0.05 if (cvd_cnt >= 5 and cvd_usd >= 15_000.0) else 0.0)
            return _build_signal(
                symbol=symbol,
                timeframe="5m",
                setup_name="VALUE_AREA_FAILED_AUCTION",
                side="LONG",
                entry_low=max(val_price, bar_close - 0.14 * cur_atr),
                entry_high=bar_close + 0.05 * cur_atr,
                max_chase_price=bar_close + 0.20 * cur_atr,
                stop_loss=sl,
                tp1=tp1_target,
                tp2=bar_close + 1.55 * sl_dist,
                ttl_seconds=120,
                time_exit_minutes=15,
                confidence_score=min(0.92, conf),
                ts=ts,
                btc_context=btc_context,
                obi=obi,
                mexc_ref_price=mexc_ref_price,
                account_equity_usd=account_equity_usd,
                fast_scalp_profile=fast_scalp_profile,
                reasons=[
                    f"Phá giả thủng VAL ({val_price:g}) rồi đóng bật ngược vào trong vùng giá trị (Failed Auction)",
                    f"Nhắm nam châm POC {poc_price:g} · VAH {vah_price:g} · OBI {obi:+.2f}",
                ],
            )

    return None


def _detect_oi_trapped_squeeze_cascade(
    symbol: str,
    df_tf: pd.DataFrame,
    timeframe: str,
    btc_context: Optional[BTCMacroContext],
    obi: float,
    cvd_snapshot: Optional[Dict[str, float]],
    oi_delta_5m_pct: Optional[float],
    liquidation_burst_usd: float,
    mexc_ref_price: Optional[float],
    account_equity_usd: float,
    trend_day_dir: Optional[str] = None,
    fast_scalp_profile: bool = True,
) -> Optional[SniperSignal]:
    """Setup #13 (Derivatives Microstructure): Trapped OI / Short-Covering Squeeze with real CVD + ΔOI 5m."""
    if oi_delta_5m_pct is None or abs(oi_delta_5m_pct) < 0.50 or len(df_tf) < 20:
        return None

    atr_s = _atr(df_tf, 14)
    vol_ma = df_tf["volume"].rolling(16, min_periods=8).mean()
    cur_atr = max(1e-9, float(atr_s.iloc[-1]))

    bar = df_tf.iloc[-1]
    prior10 = df_tf.iloc[-11:-1]
    bar_open = float(bar["open"])
    bar_high = float(bar["high"])
    bar_low = float(bar["low"])
    bar_close = float(bar["close"])
    bar_range = bar_high - bar_low
    avg_vol = max(1e-9, float(vol_ma.iloc[-2]))
    vol_ratio = float(bar["volume"]) / avg_vol
    if bar_open <= 0.0 or bar_close <= 0.0 or bar_range <= 1e-12 or vol_ratio < 1.35:
        return None
    if (cur_atr / bar_close) < 0.0010:
        return None

    prior_low = float(prior10["low"].min())
    prior_high = float(prior10["high"].max())
    ts = bar["timestamp"].to_pydatetime()

    cvd_usd = float((cvd_snapshot or {}).get("cvd_60s_usd", 0.0) or 0.0)
    buy_ratio = float((cvd_snapshot or {}).get("buy_ratio_60s", 0.5) or 0.5)
    cvd_cnt = int((cvd_snapshot or {}).get("trade_count_60s", 0) or 0)

    # LONG: Sweep below 10-bar low -> green reclaim + (OI flush <= -0.50% OR trapped shorts OI >= +0.55% vs positive CVD)
    if (
        trend_day_dir != "BEAR_TREND_DAY"
        and bar_low < prior_low
        and bar_close > bar_open
        and bar_close >= prior_low * 0.9995
    ):
        oi_flush_ok = oi_delta_5m_pct <= -0.50 and (
            (cvd_cnt >= 3 and (cvd_usd >= 15_000.0 or buy_ratio >= 0.55)) or obi >= 0.12
        )
        trapped_short_ok = oi_delta_5m_pct >= 0.55 and cvd_cnt >= 3 and (cvd_usd >= 25_000.0 or buy_ratio >= 0.57)
        if (oi_flush_ok or trapped_short_ok) and not (btc_context is not None and btc_context.shock_state == "dump_shock"):
            sl = bar_low - 0.35 * cur_atr
            sl_dist = abs(bar_close - sl)
            tag = "Short Covering / Quét đòn bẩy" if oi_flush_ok else "Bẫy nhốt Short FOMO đáy"
            conf = 0.76 + min(0.08, abs(oi_delta_5m_pct) * 0.04) + (0.05 if liquidation_burst_usd >= 100_000.0 else 0.0)
            return _build_signal(
                symbol=symbol,
                timeframe=timeframe,
                setup_name="OI_TRAPPED_SQUEEZE_CASCADE",
                side="LONG",
                entry_low=bar_close - 0.14 * cur_atr,
                entry_high=bar_close + 0.05 * cur_atr,
                max_chase_price=bar_close + 0.22 * cur_atr,
                stop_loss=sl,
                tp1=bar_close + 0.90 * sl_dist,
                tp2=bar_close + 1.55 * sl_dist,
                ttl_seconds=90,
                time_exit_minutes=12,
                confidence_score=min(0.93, conf),
                ts=ts,
                btc_context=btc_context,
                obi=obi,
                mexc_ref_price=mexc_ref_price,
                account_equity_usd=account_equity_usd,
                fast_scalp_profile=fast_scalp_profile,
                reasons=[
                    f"{tag}: Quét đáy {prior_low:g} đóng xanh · ΔOI 5m {oi_delta_5m_pct:+.2f}% · CVD +${cvd_usd / 1000.0:.0f}K (Mua {buy_ratio * 100:.0f}%)",
                    f"Vol {vol_ratio:.1f}x MA",
                ],
            )

    # SHORT: Sweep above 10-bar high -> red reclaim + (OI flush <= -0.50% OR trapped longs OI >= +0.55% vs negative CVD)
    if (
        trend_day_dir != "BULL_TREND_DAY"
        and bar_high > prior_high
        and bar_close < bar_open
        and bar_close <= prior_high * 1.0005
    ):
        oi_flush_ok = oi_delta_5m_pct <= -0.50 and (
            (cvd_cnt >= 3 and (cvd_usd <= -15_000.0 or buy_ratio <= 0.45)) or obi <= -0.12
        )
        trapped_long_ok = oi_delta_5m_pct >= 0.55 and cvd_cnt >= 3 and (cvd_usd <= -25_000.0 or buy_ratio <= 0.43)
        if (oi_flush_ok or trapped_long_ok) and not (btc_context is not None and btc_context.shock_state == "pump_shock"):
            sl = bar_high + 0.35 * cur_atr
            sl_dist = abs(sl - bar_close)
            tag = "Long Flush / Quét đòn bẩy" if oi_flush_ok else "Bẫy nhốt Long FOMO đỉnh"
            conf = 0.76 + min(0.08, abs(oi_delta_5m_pct) * 0.04) + (0.05 if liquidation_burst_usd >= 100_000.0 else 0.0)
            return _build_signal(
                symbol=symbol,
                timeframe=timeframe,
                setup_name="OI_TRAPPED_SQUEEZE_CASCADE",
                side="SHORT",
                entry_low=bar_close - 0.05 * cur_atr,
                entry_high=bar_close + 0.14 * cur_atr,
                max_chase_price=bar_close - 0.22 * cur_atr,
                stop_loss=sl,
                tp1=bar_close - 0.90 * sl_dist,
                tp2=bar_close - 1.55 * sl_dist,
                ttl_seconds=90,
                time_exit_minutes=12,
                confidence_score=min(0.93, conf),
                ts=ts,
                btc_context=btc_context,
                obi=obi,
                mexc_ref_price=mexc_ref_price,
                account_equity_usd=account_equity_usd,
                fast_scalp_profile=fast_scalp_profile,
                reasons=[
                    f"{tag}: Quét đỉnh {prior_high:g} đóng đỏ · ΔOI 5m {oi_delta_5m_pct:+.2f}% · CVD -${abs(cvd_usd) / 1000.0:.0f}K (Bán {(1.0 - buy_ratio) * 100:.0f}%)",
                    f"Vol {vol_ratio:.1f}x MA",
                ],
            )

    return None


def _detect_whale_wall_bounce(
    symbol: str,
    df_tf: pd.DataFrame,
    timeframe: str,
    btc_context: Optional[BTCMacroContext],
    obi: float,
    cvd_snapshot: Optional[Dict[str, float]],
    orderbook_walls: Optional[Dict[str, Any]],
    mexc_ref_price: Optional[float],
    account_equity_usd: float,
    trend_day_dir: Optional[str] = None,
    fast_scalp_profile: bool = True,
) -> Optional[SniperSignal]:
    """Setup #14 (Anti-Spoof L2 Liquidity Wall): Price tests >=3.5x thick Bid/Ask wall DEFENDED by real CVD/Whales."""
    if not orderbook_walls or len(df_tf) < 16:
        return None
    atr_s = _atr(df_tf, 14)
    cur_atr = max(1e-9, float(atr_s.iloc[-1]))
    bar = df_tf.iloc[-1]
    bar_open = float(bar["open"])
    bar_high = float(bar["high"])
    bar_low = float(bar["low"])
    bar_close = float(bar["close"])
    bar_range = bar_high - bar_low
    if bar_open <= 0.0 or bar_close <= 0.0 or bar_range <= 1e-12 or (cur_atr / bar_close) < 0.0008:
        return None

    cvd_60s = float((cvd_snapshot or {}).get("cvd_60s_usd", 0.0) or 0.0)
    buy_ratio = float((cvd_snapshot or {}).get("buy_ratio_60s", 0.5) or 0.5)
    cvd_cnt = int((cvd_snapshot or {}).get("trade_count_60s", 0) or 0)
    whale_net = float(orderbook_walls.get("whale_net_60s_usd", 0.0) or 0.0)
    ts = bar["timestamp"].to_pydatetime()

    # Anti-spoof rule: wall must be >= 3.5x average top-12 level AND >= $50K AND defended by real aggressive flow
    bid_px = float(orderbook_walls.get("bid_wall_price", 0.0) or 0.0)
    bid_usd = float(orderbook_walls.get("bid_wall_usd", 0.0) or 0.0)
    bid_avg = max(1.0, float(orderbook_walls.get("bid_avg_usd", 0.0) or 0.0))
    lower_wick = (min(bar_open, bar_close) - bar_low) / bar_range
    if (
        trend_day_dir != "BEAR_TREND_DAY"
        and bid_px > 0.0
        and bid_usd >= 50_000.0
        and (bid_usd / bid_avg) >= 3.5
        and bar_close >= bid_px
        and abs(bar_low - bid_px) / bar_close <= 0.0022
        and (bar_close > bar_open or lower_wick >= 0.30)
        and (
            (cvd_cnt >= 3 and (cvd_60s >= 20_000.0 or buy_ratio >= 0.58))
            or whale_net >= 15_000.0
        )
        and not (btc_context is not None and btc_context.shock_state == "dump_shock")
    ):
        sl = min(bar_low, bid_px) - 0.35 * cur_atr
        sl_dist = abs(bar_close - sl)
        wall_mult = bid_usd / bid_avg
        conf = 0.76 + min(0.09, (wall_mult - 3.5) * 0.025) + (0.05 if whale_net >= 25_000.0 else 0.0)
        return _build_signal(
            symbol=symbol,
            timeframe=timeframe,
            setup_name="WHALE_WALL_BOUNCE",
            side="LONG",
            entry_low=max(bid_px, bar_close - 0.14 * cur_atr),
            entry_high=bar_close + 0.05 * cur_atr,
            max_chase_price=bar_close + 0.20 * cur_atr,
            stop_loss=sl,
            tp1=bar_close + 0.90 * sl_dist,
            tp2=bar_close + 1.55 * sl_dist,
            ttl_seconds=90,
            time_exit_minutes=12,
            confidence_score=min(0.93, conf),
            ts=ts,
            btc_context=btc_context,
            obi=obi,
            mexc_ref_price=mexc_ref_price,
            account_equity_usd=account_equity_usd,
            fast_scalp_profile=fast_scalp_profile,
            reasons=[
                f"Giá chạm tường Bid L2 thật tại {bid_px:g} (${bid_usd / 1000.0:.0f}K · dày {wall_mult:.1f}x TB) bật xanh",
                f"Chống tường ảo: CVD +${cvd_60s / 1000.0:.0f}K · Cá mập ròng +${whale_net / 1000.0:.0f}K đang bảo vệ tường",
            ],
        )

    ask_px = float(orderbook_walls.get("ask_wall_price", 0.0) or 0.0)
    ask_usd = float(orderbook_walls.get("ask_wall_usd", 0.0) or 0.0)
    ask_avg = max(1.0, float(orderbook_walls.get("ask_avg_usd", 0.0) or 0.0))
    upper_wick = (bar_high - max(bar_open, bar_close)) / bar_range
    if (
        trend_day_dir != "BULL_TREND_DAY"
        and ask_px > 0.0
        and ask_usd >= 50_000.0
        and (ask_usd / ask_avg) >= 3.5
        and bar_close <= ask_px
        and abs(bar_high - ask_px) / bar_close <= 0.0022
        and (bar_close < bar_open or upper_wick >= 0.30)
        and (
            (cvd_cnt >= 3 and (cvd_60s <= -20_000.0 or buy_ratio <= 0.42))
            or whale_net <= -15_000.0
        )
        and not (btc_context is not None and btc_context.shock_state == "pump_shock")
    ):
        sl = max(bar_high, ask_px) + 0.35 * cur_atr
        sl_dist = abs(sl - bar_close)
        wall_mult = ask_usd / ask_avg
        conf = 0.76 + min(0.09, (wall_mult - 3.5) * 0.025) + (0.05 if whale_net <= -25_000.0 else 0.0)
        return _build_signal(
            symbol=symbol,
            timeframe=timeframe,
            setup_name="WHALE_WALL_BOUNCE",
            side="SHORT",
            entry_low=bar_close - 0.05 * cur_atr,
            entry_high=min(ask_px, bar_close + 0.14 * cur_atr),
            max_chase_price=bar_close - 0.20 * cur_atr,
            stop_loss=sl,
            tp1=bar_close - 0.90 * sl_dist,
            tp2=bar_close - 1.55 * sl_dist,
            ttl_seconds=90,
            time_exit_minutes=12,
            confidence_score=min(0.93, conf),
            ts=ts,
            btc_context=btc_context,
            obi=obi,
            mexc_ref_price=mexc_ref_price,
            account_equity_usd=account_equity_usd,
            fast_scalp_profile=fast_scalp_profile,
            reasons=[
                f"Giá đụng tường Ask L2 thật tại {ask_px:g} (${ask_usd / 1000.0:.0f}K · dày {wall_mult:.1f}x TB) bị đạp đỏ",
                f"Chống tường ảo: CVD -${abs(cvd_60s) / 1000.0:.0f}K · Cá mập ròng -${abs(whale_net) / 1000.0:.0f}K xả đè tường",
            ],
        )

    return None


def _detect_stat_btc_zscore_snapback(
    symbol: str,
    df_m1: pd.DataFrame,
    df_btc_m1: Optional[pd.DataFrame],
    df_tf: pd.DataFrame,
    timeframe: str,
    btc_context: Optional[BTCMacroContext],
    obi: float,
    cvd_snapshot: Optional[Dict[str, float]],
    news_decision: Optional[NewsShieldDecision],
    mexc_ref_price: Optional[float],
    account_equity_usd: float,
    trend_day_dir: Optional[str] = None,
    fast_scalp_profile: bool = True,
) -> Optional[SniperSignal]:
    """Setup #15 (Cross-Asset Stat-Arb Snapback — Anti-Falling-Knife): Altcoin stretched >=2.4σ vs calm BTC + confirmed reversal wick + CVD."""
    if symbol.upper().startswith("BTC/") or df_btc_m1 is None or len(df_m1) < 60 or len(df_btc_m1) < 60 or len(df_tf) < 16:
        return None
    df_m1, df_btc_m1 = _align_cross_asset(df_m1, df_btc_m1)
    if len(df_m1) < 60:
        return None

    # Compute 5-minute relative return series (Alt - BTC) over last 60 M1 bars
    n_align = min(len(df_m1), len(df_btc_m1), 65)
    alt_c = df_m1["close"].iloc[-n_align:].astype(float).reset_index(drop=True)
    btc_c = df_btc_m1["close"].iloc[-n_align:].astype(float).reset_index(drop=True)
    alt_r5 = alt_c.pct_change(5).dropna()
    btc_r5 = btc_c.pct_change(5).dropna()
    if len(alt_r5) < 35 or len(btc_r5) < 35:
        return None

    rel = (alt_r5 - btc_r5).to_numpy(dtype=float)
    hist = rel[:-3]
    std = float(np.std(hist))
    if std <= 1e-5:
        return None
    mean = float(np.mean(hist))
    # Peak relative dislocation over the last 3 minutes (before/at current bounce)
    recent_z = (rel[-3:] - mean) / std
    min_z = float(np.min(recent_z))
    max_z = float(np.max(recent_z))
    btc_move_5m = abs(float(btc_r5.iloc[-1]))
    if btc_move_5m > 0.0065:
        return None  # BTC itself is shocked — not an isolated altcoin dislocation

    atr_s = _atr(df_tf, 14)
    cur_atr = max(1e-9, float(atr_s.iloc[-1]))
    bar = df_tf.iloc[-1]
    bar_open = float(bar["open"])
    bar_high = float(bar["high"])
    bar_low = float(bar["low"])
    bar_close = float(bar["close"])
    bar_range = bar_high - bar_low
    if bar_open <= 0.0 or bar_close <= 0.0 or bar_range <= 1e-12 or (cur_atr / bar_close) < 0.0010:
        return None

    cvd_60s = float((cvd_snapshot or {}).get("cvd_60s_usd", 0.0) or 0.0)
    buy_ratio = float((cvd_snapshot or {}).get("buy_ratio_60s", 0.5) or 0.5)
    cvd_cnt = int((cvd_snapshot or {}).get("trade_count_60s", 0) or 0)
    ts = bar["timestamp"].to_pydatetime()

    # Anti-Falling-Knife LONG: stretched <= -2.4σ vs calm BTC + CLOSED green reversal candle with lower wick >= 35% + CVD/OBI turning positive
    lower_wick = (min(bar_open, bar_close) - bar_low) / bar_range
    if (
        trend_day_dir != "BEAR_TREND_DAY"
        and min_z <= -2.40
        and bar_close > bar_open
        and lower_wick >= 0.35
        and (obi >= 0.10 or (cvd_cnt >= 3 and (cvd_60s >= 15_000.0 or buy_ratio >= 0.56)))
        and not (btc_context is not None and btc_context.shock_state == "dump_shock")
    ):
        sl = bar_low - 0.35 * cur_atr
        sl_dist = abs(bar_close - sl)
        conf = 0.74 + min(0.12, (abs(min_z) - 2.40) * 0.06) + (0.04 if obi >= 0.15 else 0.0)
        return _build_signal(
            symbol=symbol,
            timeframe=timeframe,
            setup_name="STAT_BTC_ZSCORE_SNAPBACK",
            side="LONG",
            entry_low=bar_close - 0.14 * cur_atr,
            entry_high=bar_close + 0.05 * cur_atr,
            max_chase_price=bar_close + 0.20 * cur_atr,
            stop_loss=sl,
            tp1=bar_close + 0.90 * sl_dist,
            tp2=bar_close + 1.55 * sl_dist,
            ttl_seconds=90,
            time_exit_minutes=12,
            confidence_score=min(0.92, conf),
            ts=ts,
            btc_context=btc_context,
            obi=obi,
            mexc_ref_price=mexc_ref_price,
            account_equity_usd=account_equity_usd,
            fast_scalp_profile=fast_scalp_profile,
            reasons=[
                f"Đàn hồi thống kê: {symbol} bị bán lệch {min_z:.2f}σ so với BTC đi êm ({btc_move_5m * 100:.2f}%)",
                f"Chống dao rơi: Nến {timeframe.upper()} rút chân {lower_wick * 100:.0f}% đóng xanh + dòng tiền đảo dương",
            ],
        )

    # Anti-Squeeze SHORT: pumped >= +2.4σ vs calm BTC + CLOSED red reversal candle with upper wick >= 35% + CVD/OBI turning negative
    upper_wick = (bar_high - max(bar_open, bar_close)) / bar_range
    if (
        trend_day_dir != "BULL_TREND_DAY"
        and max_z >= 2.40
        and bar_close < bar_open
        and upper_wick >= 0.35
        and (obi <= -0.10 or (cvd_cnt >= 3 and (cvd_60s <= -15_000.0 or buy_ratio <= 0.44)))
        and not (btc_context is not None and btc_context.shock_state == "pump_shock")
    ):
        sl = bar_high + 0.35 * cur_atr
        sl_dist = abs(sl - bar_close)
        conf = 0.74 + min(0.12, (max_z - 2.40) * 0.06) + (0.04 if obi <= -0.15 else 0.0)
        return _build_signal(
            symbol=symbol,
            timeframe=timeframe,
            setup_name="STAT_BTC_ZSCORE_SNAPBACK",
            side="SHORT",
            entry_low=bar_close - 0.05 * cur_atr,
            entry_high=bar_close + 0.14 * cur_atr,
            max_chase_price=bar_close - 0.20 * cur_atr,
            stop_loss=sl,
            tp1=bar_close - 0.90 * sl_dist,
            tp2=bar_close - 1.55 * sl_dist,
            ttl_seconds=90,
            time_exit_minutes=12,
            confidence_score=min(0.92, conf),
            ts=ts,
            btc_context=btc_context,
            obi=obi,
            mexc_ref_price=mexc_ref_price,
            account_equity_usd=account_equity_usd,
            fast_scalp_profile=fast_scalp_profile,
            reasons=[
                f"Đàn hồi thống kê: {symbol} bị kéo lệch +{max_z:.2f}σ so với BTC đi êm ({btc_move_5m * 100:.2f}%)",
                f"Chống bẫy pump: Nến {timeframe.upper()} râu trên {upper_wick * 100:.0f}% đóng đỏ + dòng tiền đảo âm",
            ],
        )

    return None


def _detect_dual_rsi_cvd_divergence(
    symbol: str,
    df_tf: pd.DataFrame,
    timeframe: str,
    btc_context: Optional[BTCMacroContext],
    obi: float,
    cvd_snapshot: Optional[Dict[str, float]],
    mexc_ref_price: Optional[float],
    account_equity_usd: float,
    trend_day_dir: Optional[str] = None,
    fast_scalp_profile: bool = True,
) -> Optional[SniperSignal]:
    """Setup #16 (Dual Exhaustion Divergence): Price Lower-Low + RSI(14) Higher-Low + Real CVD Positive Absorption (and inverse)."""
    if len(df_tf) < 26:
        return None
    rsi_s = _rsi(df_tf["close"], 14)
    atr_s = _atr(df_tf, 14)
    cur_atr = max(1e-9, float(atr_s.iloc[-1]))

    bar = df_tf.iloc[-1]
    bar_open = float(bar["open"])
    bar_high = float(bar["high"])
    bar_low = float(bar["low"])
    bar_close = float(bar["close"])
    bar_range = bar_high - bar_low
    if bar_open <= 0.0 or bar_close <= 0.0 or bar_range <= 1e-12 or (cur_atr / bar_close) < 0.0010:
        return None

    cvd_60s = float((cvd_snapshot or {}).get("cvd_60s_usd", 0.0) or 0.0)
    buy_ratio = float((cvd_snapshot or {}).get("buy_ratio_60s", 0.5) or 0.5)
    cvd_cnt = int((cvd_snapshot or {}).get("trade_count_60s", 0) or 0)
    if cvd_cnt < 3:
        return None  # Strictly require real aggTrade CVD to avoid lagging retail-only RSI divergence

    cur_rsi = float(rsi_s.iloc[-1])
    prior_win = df_tf.iloc[-13:-2]
    prior_rsi = rsi_s.iloc[-13:-2]
    ts = bar["timestamp"].to_pydatetime()

    # Bullish Dual Divergence: new low vs prior 11 bars, prior RSI oversold <= 36, current RSI >= prior_low_rsi + 3.0, CVD positive
    low_pos = int(np.argmin(prior_win["low"].to_numpy(dtype=float)))
    prev_low = float(prior_win["low"].iloc[low_pos])
    prev_low_rsi = float(prior_rsi.iloc[low_pos])
    lower_wick = (min(bar_open, bar_close) - bar_low) / bar_range
    if (
        trend_day_dir != "BEAR_TREND_DAY"
        and bar_low <= prev_low * 1.0005
        and prev_low_rsi <= 36.0
        and cur_rsi >= prev_low_rsi + 3.0
        and (bar_close > bar_open or lower_wick >= 0.30)
        and (cvd_60s >= 15_000.0 or buy_ratio >= 0.57)
        and not (btc_context is not None and btc_context.shock_state == "dump_shock")
    ):
        sl = min(bar_low, prev_low) - 0.35 * cur_atr
        sl_dist = abs(bar_close - sl)
        conf = 0.76 + min(0.08, (cur_rsi - prev_low_rsi - 3.0) * 0.01) + (0.05 if cvd_60s >= 30_000.0 else 0.0)
        return _build_signal(
            symbol=symbol,
            timeframe=timeframe,
            setup_name="DUAL_RSI_CVD_DIVERGENCE",
            side="LONG",
            entry_low=bar_close - 0.14 * cur_atr,
            entry_high=bar_close + 0.05 * cur_atr,
            max_chase_price=bar_close + 0.20 * cur_atr,
            stop_loss=sl,
            tp1=bar_close + 0.90 * sl_dist,
            tp2=bar_close + 1.55 * sl_dist,
            ttl_seconds=105,
            time_exit_minutes=12,
            confidence_score=min(0.92, conf),
            ts=ts,
            btc_context=btc_context,
            obi=obi,
            mexc_ref_price=mexc_ref_price,
            account_equity_usd=account_equity_usd,
            fast_scalp_profile=fast_scalp_profile,
            reasons=[
                f"Phân kỳ kép ĐÁY: Giá tạo đáy mới ({bar_low:g} ≤ {prev_low:g}) nhưng RSI tăng ({prev_low_rsi:.0f}→{cur_rsi:.0f})",
                f"Xác nhận lớp 2 bằng dòng tiền khớp thật: CVD +${cvd_60s / 1000.0:.0f}K (Mua {buy_ratio * 100:.0f}%)",
            ],
        )

    # Bearish Dual Divergence: new high vs prior 11 bars, prior RSI overbought >= 64, current RSI <= prior_high_rsi - 3.0, CVD negative
    high_pos = int(np.argmax(prior_win["high"].to_numpy(dtype=float)))
    prev_high = float(prior_win["high"].iloc[high_pos])
    prev_high_rsi = float(prior_rsi.iloc[high_pos])
    upper_wick = (bar_high - max(bar_open, bar_close)) / bar_range
    if (
        trend_day_dir != "BULL_TREND_DAY"
        and bar_high >= prev_high * 0.9995
        and prev_high_rsi >= 64.0
        and cur_rsi <= prev_high_rsi - 3.0
        and (bar_close < bar_open or upper_wick >= 0.30)
        and (cvd_60s <= -15_000.0 or buy_ratio <= 0.43)
        and not (btc_context is not None and btc_context.shock_state == "pump_shock")
    ):
        sl = max(bar_high, prev_high) + 0.35 * cur_atr
        sl_dist = abs(sl - bar_close)
        conf = 0.76 + min(0.08, (prev_high_rsi - cur_rsi - 3.0) * 0.01) + (0.05 if cvd_60s <= -30_000.0 else 0.0)
        return _build_signal(
            symbol=symbol,
            timeframe=timeframe,
            setup_name="DUAL_RSI_CVD_DIVERGENCE",
            side="SHORT",
            entry_low=bar_close - 0.05 * cur_atr,
            entry_high=bar_close + 0.14 * cur_atr,
            max_chase_price=bar_close - 0.20 * cur_atr,
            stop_loss=sl,
            tp1=bar_close - 0.90 * sl_dist,
            tp2=bar_close - 1.55 * sl_dist,
            ttl_seconds=105,
            time_exit_minutes=12,
            confidence_score=min(0.92, conf),
            ts=ts,
            btc_context=btc_context,
            obi=obi,
            mexc_ref_price=mexc_ref_price,
            account_equity_usd=account_equity_usd,
            fast_scalp_profile=fast_scalp_profile,
            reasons=[
                f"Phân kỳ kép ĐỈNH: Giá tạo đỉnh mới ({bar_high:g} ≥ {prev_high:g}) nhưng RSI giảm ({prev_high_rsi:.0f}→{cur_rsi:.0f})",
                f"Xác nhận lớp 2 bằng dòng tiền khớp thật: CVD -${abs(cvd_60s) / 1000.0:.0f}K (Bán {(1.0 - buy_ratio) * 100:.0f}%)",
            ],
        )

    return None


def _detect_news_reaction_breakout(
    symbol: str,
    df_m1: pd.DataFrame,
    news_decision: Optional[NewsShieldDecision],
    obi: float,
    cvd_snapshot: Optional[Dict[str, float]],
    mexc_ref_price: Optional[float],
    account_equity_usd: float,
    now: datetime,
    btc_context: Optional[BTCMacroContext] = None,
    fast_scalp_profile: bool = True,
) -> Optional[SniperSignal]:
    """Setup #17: trade fresh, directional news only after a confirmed M1 impulse."""
    if news_decision is None or len(df_m1) < 26:
        return None

    now_utc = now if now.tzinfo is not None else now.replace(tzinfo=timezone.utc)
    bar = df_m1.iloc[-1]
    bar_ts = bar["timestamp"].to_pydatetime()
    bar_ts = bar_ts if bar_ts.tzinfo is not None else bar_ts.replace(tzinfo=timezone.utc)
    bar_close_ts = bar_ts + timedelta(minutes=1)
    if bar_close_ts > now_utc:
        return None

    symbol = symbol.upper().strip()
    event_side: Optional[str] = None
    event_reason = ""
    event_age_min: Optional[float] = None
    candidates: List[Tuple[float, float, Optional[str], NewsItem]] = []
    for item in news_decision.active_breaking_alerts:
        published = item.published_at
        published = published if published.tzinfo is not None else published.replace(tzinfo=timezone.utc)
        age_min = (now_utc - published).total_seconds() / 60.0
        category = str(item.category or "").upper()
        if not 0.0 <= age_min <= 10.0 or item.severity_score < 7.0:
            continue
        title_lower = item.title.lower()
        if category in ("DELIST", "LISTING") and any(
            phrase in title_lower for phrase in ("onchain earn", "staking", "simple earn", "yield", "savings")
        ):
            continue
        mentioned = {str(s).upper().strip() for s in item.symbols_mentioned}
        global_news = category in ("HACK_EXPLOIT", "MACRO_SHOCK") and (
            not mentioned or "BTC/USDT" in mentioned or "USDT/USDT" in mentioned or "USDC/USDT" in mentioned
        )
        if symbol not in mentioned and not global_news:
            continue

        if category in ("HACK_EXPLOIT", "DELIST"):
            side = "SHORT"
        elif category == "LISTING":
            side = "LONG"
        elif str(item.sentiment or "").upper() == "BULLISH":
            side = "LONG"
        elif str(item.sentiment or "").upper() == "BEARISH":
            side = "SHORT"
        elif category == "MACRO_SHOCK":
            # Macro headlines often have no reliable direction; let the confirmed M1 break choose it.
            side = None
        else:
            continue
        candidates.append((float(item.severity_score), age_min, side, item))

    if candidates:
        top_severity = max(row[0] for row in candidates)
        top = [row for row in candidates if top_severity - row[0] < 0.5]
        top_sides = {row[2] for row in top if row[2] is not None}
        if len(top_sides) != 1:
            return None
        _, event_age_min, selected_side, selected = min(top, key=lambda row: row[1])
        event_side = next(iter(top_sides)) if top_sides else selected_side
        event_reason = f"{selected.category}: {selected.title[:100]}"
        # Use only a full M1 candle that opened after the headline.
        selected_at = selected.published_at
        selected_at = selected_at if selected_at.tzinfo is not None else selected_at.replace(tzinfo=timezone.utc)
        if bar_ts < selected_at:
            return None
    elif (
        news_decision.macro_blackout_active
        and news_decision.next_macro_event_title
        and news_decision.minutes_to_next_macro_event is not None
        and -5.0 <= news_decision.minutes_to_next_macro_event < 0.0
    ):
        macro_at = now_utc + timedelta(minutes=news_decision.minutes_to_next_macro_event)
        if bar_ts < macro_at:
            return None
        event_reason = f"MACRO đã công bố: {news_decision.next_macro_event_title[:100]}"
    else:
        return None

    prior = df_m1.iloc[-6:-1]
    volume_baseline = float(df_m1["volume"].iloc[-21:-1].median())
    if len(prior) != 5 or not math.isfinite(volume_baseline) or volume_baseline <= 0.0:
        return None
    bar_open = float(bar["open"])
    bar_high = float(bar["high"])
    bar_low = float(bar["low"])
    bar_close = float(bar["close"])
    bar_volume = float(bar["volume"])
    candle_range = bar_high - bar_low
    atr = float(_atr(df_m1, 14).iloc[-1])
    if (
        not all(math.isfinite(v) for v in (bar_open, bar_high, bar_low, bar_close, bar_volume, atr))
        or bar_close <= 0.0
        or candle_range <= 0.0
        or atr <= 0.0
    ):
        return None
    volume_ratio = bar_volume / volume_baseline
    close_location = (bar_close - bar_low) / candle_range
    body_ratio = abs(bar_close - bar_open) / candle_range
    if volume_ratio < 1.8 or candle_range < atr * 0.75 or body_ratio < 0.60:
        return None

    prior_high = float(prior["high"].max())
    prior_low = float(prior["low"].min())
    long_break = bar_close > prior_high and bar_close > bar_open and close_location >= 0.75
    short_break = bar_close < prior_low and bar_close < bar_open and close_location <= 0.25
    if event_side is None:
        if long_break:
            event_side = "LONG"
        elif short_break:
            event_side = "SHORT"
        else:
            return None
    elif (event_side == "LONG" and not long_break) or (event_side == "SHORT" and not short_break):
        return None

    signed_obi = float(obi) if event_side == "LONG" else -float(obi)
    cvd_usd = float((cvd_snapshot or {}).get("cvd_60s_usd", 0.0) or 0.0)
    cvd_count = int((cvd_snapshot or {}).get("trade_count_60s", 0) or 0)
    cvd_aligned = cvd_usd > 0.0 if event_side == "LONG" else cvd_usd < 0.0
    flow_confirmed = signed_obi >= 0.08 or (cvd_count >= 5 and cvd_aligned)
    if not flow_confirmed:
        return None

    if event_age_min is None:
        event_age_text = "sau xác nhận nến M1"
    else:
        event_age_text = f"tin mới {event_age_min:.1f} phút"
    if event_side == "LONG":
        entry_low, entry_high = bar_close - 0.15 * atr, bar_close + 0.05 * atr
        max_chase = bar_close + 0.20 * atr
        invalidation = prior_low
        tp1, tp2 = bar_close + atr, bar_close + 1.8 * atr
    else:
        entry_low, entry_high = bar_close - 0.05 * atr, bar_close + 0.15 * atr
        max_chase = bar_close - 0.20 * atr
        invalidation = prior_high
        tp1, tp2 = bar_close - atr, bar_close - 1.8 * atr

    confidence = min(
        0.94,
        0.80 + min(0.08, (volume_ratio - 1.8) * 0.025) + (0.04 if signed_obi >= 0.15 else 0.0),
    )
    return _build_signal(
        symbol=symbol,
        timeframe="1m",
        setup_name="NEWS_REACTION_BREAKOUT",
        side=event_side,
        entry_low=entry_low,
        entry_high=entry_high,
        max_chase_price=max_chase,
        stop_loss=invalidation,
        tp1=tp1,
        tp2=tp2,
        ttl_seconds=60,
        time_exit_minutes=14,
        confidence_score=confidence,
        ts=bar_ts,
        btc_context=btc_context,
        obi=obi,
        mexc_ref_price=mexc_ref_price,
        account_equity_usd=account_equity_usd,
        reasons=[
            f"{event_reason} · {event_age_text}",
            f"Nến M1 phá biên 5 nến, volume {volume_ratio:.1f}× MA20, thân {body_ratio:.0%}",
            f"Xác nhận dòng lệnh OBI {obi:+.2f}, CVD60 ${cvd_usd:,.0f}",
        ],
        fast_scalp_profile=fast_scalp_profile,
    )


def detect_sniper_setups(
    symbol: str,
    candles_m1: List[Candle],
    btc_context: Optional[BTCMacroContext] = None,
    obi: float = 0.0,
    mexc_ref_price: Optional[float] = None,
    account_equity_usd: float = 10000.0,
    spot_perp_basis_bps: Optional[float] = None,
    funding_rate_8h: Optional[float] = None,
    liquidation_burst_usd: float = 0.0,
    news_decision: Optional[NewsShieldDecision] = None,
    hit_rate_tracker: Optional[SniperHitRateTracker] = None,
    strict_a_plus_only: bool = False,
    min_a_plus_score: float = 80.0,
    btc_candles_m1: Optional[List[Candle]] = None,
    cvd_snapshot: Optional[Dict[str, float]] = None,
    oi_delta_5m_pct: Optional[float] = None,
    pdh_price: Optional[float] = None,
    pdl_price: Optional[float] = None,
    orderbook_walls: Optional[Dict[str, Any]] = None,
    fast_scalp_profile: bool = True,
    next_funding_time: Optional[datetime] = None,
    funding_interval_hours: Optional[int] = None,
    liquidation_by_side: Optional[Dict[str, float]] = None,
    candles_h1: Optional[List[Candle]] = None,
    strategies: Optional[StrategiesConfig] = None,
    phase_context: Optional[Dict[str, str]] = None,
    counter_watch: Optional[CounterWatch] = None,
    taker_fee: float = 0.0005,
    decision_time: Optional[datetime] = None,
    trend_context: Optional[Dict[str, Any]] = None,
    rejected_signals: Optional[List[SniperSignal]] = None,
    split_frames: bool = False,
    independent: bool = False,
    tp1_only: bool = False,
    defer_rr: bool = False,
    news_by_side: Optional[Dict[str, NewsShieldDecision]] = None,
    orderflow_history: Optional[Dict[str, float]] = None,
    timing_v1: bool = False,
    timing_version: int = 0,
    candle_review_v1: bool = False,
    venue_checks: Optional[dict] = None,
    swing_v2: bool = False,
) -> List[SniperSignal]:
    """Detect M1/M3/M5 setups including news reaction, then grade and fuse S-TIER signals.

    100% backward-compatible with Contract #015 when optional V2/V4 parameters are omitted.
    """
    as_of = decision_time or datetime.now(timezone.utc)
    minute_bars = closed_candles(candles_m1, "1m", as_of)
    df_m1 = _candles_to_df(minute_bars)
    if len(df_m1) < 30:
        return []

    df_m3, m3_just_closed = _resample_ohlcv(df_m1, 3, closed_only=True)
    df_m5, m5_just_closed = _resample_ohlcv(df_m1, 5, closed_only=True)
    df_m15, _ = _resample_ohlcv(df_m1, 15, closed_only=True)
    df_btc_m1 = _candles_to_df(closed_candles(btc_candles_m1, "1m", as_of)) if btc_candles_m1 else None
    trend_day_dir = _detect_trend_day_direction(df_m15)
    cutoff = df_m1.iloc[-1]["timestamp"].to_pydatetime() + timedelta(minutes=1)
    if trend_context and trend_context.get("closed_at") != cutoff.timestamp():
        return []
    if not trend_context and len(minute_bars)>=300 and candles_h1 and len(candles_h1)>=57:
        try:
            trend_context = trend_state(minute_bars,candles_h1,0)
        except ValueError:
            return []
    # Standalone historical fixtures without H1 retain the original M15-only classifier.
    if trend_context:
        regime_label = {"UP":"TRENDING_BULL", "DOWN":"TRENDING_BEAR", "RANGE":"RANGING"}[
            trend_context["alignment"]["M15"]]
    else:
        regime_label = _classify_m15_regime(df_m15)

    raw_found: List[SniperSignal] = []

    if m3_just_closed:
        sig_sfp_m3 = _detect_sfp_sweep(
            symbol, df_m3, "3m", btc_context, obi, mexc_ref_price, account_equity_usd, trend_day_dir=trend_day_dir, fast_scalp_profile=fast_scalp_profile,
        )
        if sig_sfp_m3 is not None:
            raw_found.append(sig_sfp_m3)

        sig_fund = _detect_funding_countdown_rebound(
            symbol, df_m3, btc_context, obi, mexc_ref_price, account_equity_usd,
            funding_rate_8h=funding_rate_8h, next_funding_time=next_funding_time,
            funding_interval_hours=funding_interval_hours, fast_scalp_profile=fast_scalp_profile,
        )
        if sig_fund is not None:
            raw_found.append(sig_fund)

        sig_brk_m3 = _detect_vwap_structure_breakout(
            symbol, df_m3, "3m", btc_context, obi, cvd_snapshot, mexc_ref_price, account_equity_usd, fast_scalp_profile=fast_scalp_profile
        )
        if sig_brk_m3 is not None:
            raw_found.append(sig_brk_m3)

        sig_flip_m3 = _detect_break_and_retest_flip(
            symbol, df_m3, "3m", btc_context, obi, cvd_snapshot, mexc_ref_price, account_equity_usd, fast_scalp_profile=fast_scalp_profile
        )
        if sig_flip_m3 is not None:
            raw_found.append(sig_flip_m3)

        sig_fvg_m3 = _detect_fvg_vwap_mitigation(
            symbol, df_m3, df_m15, "3m", btc_context, obi, cvd_snapshot, mexc_ref_price, account_equity_usd, fast_scalp_profile=fast_scalp_profile
        )
        if sig_fvg_m3 is not None:
            raw_found.append(sig_fvg_m3)

        sig_oi_m3 = _detect_oi_trapped_squeeze_cascade(
            symbol, df_m3, "3m", btc_context, obi, cvd_snapshot, oi_delta_5m_pct, liquidation_burst_usd, mexc_ref_price, account_equity_usd, trend_day_dir=trend_day_dir, fast_scalp_profile=fast_scalp_profile
        )
        if sig_oi_m3 is not None:
            raw_found.append(sig_oi_m3)

        sig_wall_m3 = _detect_whale_wall_bounce(
            symbol, df_m3, "3m", btc_context, obi, cvd_snapshot, orderbook_walls, mexc_ref_price, account_equity_usd, trend_day_dir=trend_day_dir, fast_scalp_profile=fast_scalp_profile
        )
        if sig_wall_m3 is not None:
            raw_found.append(sig_wall_m3)

        sig_z_m3 = _detect_stat_btc_zscore_snapback(
            symbol, df_m1, df_btc_m1, df_m3, "3m", btc_context, obi, cvd_snapshot, news_decision, mexc_ref_price, account_equity_usd, trend_day_dir=trend_day_dir, fast_scalp_profile=fast_scalp_profile
        )
        if sig_z_m3 is not None:
            raw_found.append(sig_z_m3)

        sig_div_m3 = _detect_dual_rsi_cvd_divergence(
            symbol, df_m3, "3m", btc_context, obi, cvd_snapshot, mexc_ref_price, account_equity_usd, trend_day_dir=trend_day_dir, fast_scalp_profile=fast_scalp_profile
        )
        if sig_div_m3 is not None:
            raw_found.append(sig_div_m3)

    if m5_just_closed:
        sig_sfp_m5 = _detect_sfp_sweep(
            symbol, df_m5, "5m", btc_context, obi, mexc_ref_price, account_equity_usd, trend_day_dir=trend_day_dir, fast_scalp_profile=fast_scalp_profile,
        )
        if sig_sfp_m5 is not None:
            raw_found.append(sig_sfp_m5)

        sig_pb = _detect_vwap_ema9_pullback(
            symbol, df_m5, df_m15, btc_context, obi, mexc_ref_price, account_equity_usd, fast_scalp_profile=fast_scalp_profile,
        )
        if sig_pb is not None:
            raw_found.append(sig_pb)

        sig_sq = _detect_volatility_squeeze_breakout(
            symbol, df_m5, btc_context, obi, mexc_ref_price, account_equity_usd, fast_scalp_profile=fast_scalp_profile,
        )
        if sig_sq is not None:
            raw_found.append(sig_sq)

        sig_orb = _detect_session_orb_breakout(
            symbol, df_m5, btc_context, obi, mexc_ref_price, account_equity_usd, fast_scalp_profile=fast_scalp_profile,
        )
        if sig_orb is not None:
            raw_found.append(sig_orb)

        sig_brk_m5 = _detect_vwap_structure_breakout(
            symbol, df_m5, "5m", btc_context, obi, cvd_snapshot, mexc_ref_price, account_equity_usd, fast_scalp_profile=fast_scalp_profile
        )
        if sig_brk_m5 is not None:
            raw_found.append(sig_brk_m5)

        sig_flip_m5 = _detect_break_and_retest_flip(
            symbol, df_m5, "5m", btc_context, obi, cvd_snapshot, mexc_ref_price, account_equity_usd, fast_scalp_profile=fast_scalp_profile
        )
        if sig_flip_m5 is not None:
            raw_found.append(sig_flip_m5)

        sig_fvg_m5 = _detect_fvg_vwap_mitigation(
            symbol, df_m5, df_m15, "5m", btc_context, obi, cvd_snapshot, mexc_ref_price, account_equity_usd, fast_scalp_profile=fast_scalp_profile
        )
        if sig_fvg_m5 is not None:
            raw_found.append(sig_fvg_m5)

        sig_va_m5 = _detect_value_area_failed_auction(
            symbol, df_m1, df_m5, btc_context, obi, cvd_snapshot, mexc_ref_price, account_equity_usd, trend_day_dir=trend_day_dir, fast_scalp_profile=fast_scalp_profile
        )
        if sig_va_m5 is not None:
            raw_found.append(sig_va_m5)

        sig_oi_m5 = _detect_oi_trapped_squeeze_cascade(
            symbol, df_m5, "5m", btc_context, obi, cvd_snapshot, oi_delta_5m_pct, liquidation_burst_usd, mexc_ref_price, account_equity_usd, trend_day_dir=trend_day_dir, fast_scalp_profile=fast_scalp_profile
        )
        if sig_oi_m5 is not None:
            raw_found.append(sig_oi_m5)

        sig_z_m5 = _detect_stat_btc_zscore_snapback(
            symbol, df_m1, df_btc_m1, df_m5, "5m", btc_context, obi, cvd_snapshot, news_decision, mexc_ref_price, account_equity_usd, trend_day_dir=trend_day_dir, fast_scalp_profile=fast_scalp_profile
        )
        if sig_z_m5 is not None:
            raw_found.append(sig_z_m5)

        sig_div_m5 = _detect_dual_rsi_cvd_divergence(
            symbol, df_m5, "5m", btc_context, obi, cvd_snapshot, mexc_ref_price, account_equity_usd, trend_day_dir=trend_day_dir, fast_scalp_profile=fast_scalp_profile
        )
        if sig_div_m5 is not None:
            raw_found.append(sig_div_m5)

    sig_flush = _detect_micro_flush_reclaim(
        symbol, df_m1, btc_context, obi, mexc_ref_price, account_equity_usd, trend_day_dir=trend_day_dir, fast_scalp_profile=fast_scalp_profile,
    )
    if sig_flush is not None:
        raw_found.append(sig_flush)

    # Setup #14 on M1 as well for instant wall defense detection
    sig_wall_m1 = _detect_whale_wall_bounce(
        symbol, df_m1, "1m", btc_context, obi, cvd_snapshot, orderbook_walls, mexc_ref_price, account_equity_usd, trend_day_dir=trend_day_dir, fast_scalp_profile=fast_scalp_profile
    )
    if sig_wall_m1 is not None:
        raw_found.append(sig_wall_m1)

    # Setup #7: BTC Leader -> Altcoin Laggard catch-up momentum (2-10m fast scalp)
    sig_lag = _detect_btc_leader_alt_laggard(
        symbol,
        df_m1,
        df_btc_m1,
        btc_context,
        obi,
        cvd_snapshot,
        mexc_ref_price,
        account_equity_usd,
        fast_scalp_profile=fast_scalp_profile,
    )
    if sig_lag is not None:
        raw_found.append(sig_lag)

    # Setup #8: Real aggTrade CVD Absorption Reversal (anti-spoofing fast scalp)
    sig_cvd = _detect_cvd_absorption_reversal(
        symbol,
        df_m1,
        btc_context,
        obi,
        cvd_snapshot,
        mexc_ref_price,
        account_equity_usd,
        trend_day_dir=trend_day_dir,
        fast_scalp_profile=fast_scalp_profile,
    )
    if sig_cvd is not None:
        raw_found.append(sig_cvd)

    sig_news = _detect_news_reaction_breakout(
        symbol=symbol,
        df_m1=df_m1,
        news_decision=news_decision,
        obi=obi,
        cvd_snapshot=cvd_snapshot,
        mexc_ref_price=mexc_ref_price,
        account_equity_usd=account_equity_usd,
        now=as_of,
        btc_context=btc_context,
        fast_scalp_profile=fast_scalp_profile,
    )
    if sig_news is not None:
        raw_found.append(sig_news)

    # Higher frames provide context only. Every trigger belongs to a freshly closed small bar.
    # The TP1 simulator checks actual VWAP, padded stop and costs in policy.size.
    defer_rr = defer_rr and tp1_only and independent and not fast_scalp_profile
    if not defer_rr and not fast_scalp_profile:
        raw_found = [s for s in raw_found if s.rr_tp1 >= .88]
    if strategies is not None:
        if trend_context:
            phase = trend_context["frames"]["M5"]["state"]
            macro_state = trend_context["frames"]["H1"]["state"]
        else:
            phase = macro_state = "unavailable"
        if phase_context is not None:
            phase_context.update(h1=macro_state, m15=regime_label, m5=phase)
        # Route the high-frame disagreements to Research later, preserving the candidates.
        adx_value = trend_context["frames"]["M5"]["adx"] if trend_context else 0.0
        is_range = phase in ("ranging", "volatility_compression")
        config = strategies.mean_reversion if is_range else strategies.directional_trend
        frames = (("1m", df_m1, True), ("3m", df_m3, m3_just_closed), ("5m", df_m5, m5_just_closed))
        if counter_watch is not None and phase_context is not None:
            try:
                counter_watch.scan([(int(tf[:-1]), frame, closed) for tf, frame, closed in frames],
                                   phase_context, taker_fee)
            except Exception:
                logging.getLogger(__name__).exception("Counter watch failed for %s", symbol)
        for tf, frame, just_closed in frames:
            if not just_closed or not config.enabled or len(frame) < 23:
                continue
            if phase in ("transition", "high_volatility", "unavailable") or macro_state == "high_volatility":
                continue
            action = PriceAction.prepare(frame, _atr(frame).to_numpy(dtype=float))
            candidate = action.evaluate(len(frame)-1, phase, adx_value,
                                        config.model_copy(update={"ltf_timeframe": tf, "htf_timeframe": "5m"}),
                                        "mexc", symbol, taker_fee, defer_rr=defer_rr)
            if candidate is None:
                continue
            side = candidate.side.value.upper()
            sign = 1 if side == "LONG" else -1
            if any(sig.setup_name == candidate.setup_name and sig.timeframe == tf and sig.side == side for sig in raw_found):
                continue
            px = candidate.entry_price
            pad = min(candidate.atr * 0.1, px * 0.0005, abs(px - candidate.stop_loss) * 0.2)
            signal = _build_signal(
                symbol=symbol, timeframe=tf, setup_name=candidate.setup_name, side=side,
                entry_low=px-pad, entry_high=px+pad, max_chase_price=px+sign*2*pad,
                stop_loss=candidate.stop_loss, tp1=candidate.take_profit, tp2=candidate.take_profit,
                ttl_seconds=90, time_exit_minutes=20, confidence_score=candidate.confidence_score,
                ts=frame.iloc[-1]["timestamp"].to_pydatetime(), btc_context=btc_context, obi=obi,
                mexc_ref_price=mexc_ref_price, account_equity_usd=account_equity_usd,
                reasons=[candidate.reason, f"H1 {macro_state} · M15 {regime_label} · M5 {phase}"],
                fast_scalp_profile=fast_scalp_profile,
            )
            if signal is not None and (fast_scalp_profile or defer_rr or signal.rr_tp1 >= .88):
                raw_found.append(signal)

    if swing_v2 and trend_context:
        from .setups import candidates
        for params in candidates(minute_bars,btc_candles_m1,int(cutoff.timestamp()),trend_context["alignment"]):
            signal = _build_signal(symbol=symbol,ttl_seconds=90,time_exit_minutes=20,
                confidence_score=.70,btc_context=btc_context,obi=obi,mexc_ref_price=mexc_ref_price,
                account_equity_usd=account_equity_usd,fast_scalp_profile=fast_scalp_profile,**params)
            if signal is not None and (fast_scalp_profile or defer_rr or signal.rr_tp1 >= .88):
                raw_found.append(signal)

    raw_found = [sig for sig in raw_found if sig.timeframe in ("1m", "3m", "5m")]
    graded: List[SniperSignal] = []
    for sig in raw_found:
        if orderflow_history:
            sig = sig.model_copy(update={"orderflow_history": dict(orderflow_history)})
        if tp1_only:
            sig = sig.model_copy(update={"tp1_close_pct":100,"tp2_reference_only":True})
        check = None
        if candle_review_v1:
            from .candle_review import assess
            check = assess(minute_bars, sig.created_at.timestamp(), sig.timeframe, sig.side, cvd_snapshot or {})
            if check and venue_checks and sig.timeframe in venue_checks:
                from .structure import enrich
                check = enrich(check, *venue_checks[sig.timeframe], sig.side)
        g_sig = grade_sniper_signal(
            sig, candle_check=check,
            btc_context=btc_context,
            news_decision=(news_by_side or {}).get(sig.side,news_decision),
            hit_rate_tracker=hit_rate_tracker,
            trend_day_dir=trend_day_dir,
            spot_perp_basis_bps=spot_perp_basis_bps,
            funding_rate_8h=funding_rate_8h,
            liquidation_burst_usd=(liquidation_by_side or {}).get(sig.side, liquidation_burst_usd),
            cvd_snapshot=cvd_snapshot,
            oi_delta_5m_pct=oi_delta_5m_pct,
            pdh_price=pdh_price,
            pdl_price=pdl_price,
            regime_label=regime_label,
            defer_rr=defer_rr,
            orderflow_history=orderflow_history,
            min_a_plus_score=min_a_plus_score,
        )
        # Remove signals rejected by score, setup health, regime or other deterministic grading gates.
        if g_sig.grade == "REJECTED":
            if rejected_signals is not None:
                rejected_signals.append(g_sig)
            continue
        if timing_v1 or timing_version:
            from .timing import market_timing
            g_sig = market_timing(g_sig, minute_bars, version=timing_version or 1)
        graded.append(g_sig)

    # V4.0 Tier 1: Fuse multiple orthogonal schools into S-TIER (or penalize direction conflict)
    if independent:
        # Keep every entry/stop plan until after venue checks. Only legacy callers
        # collapse a frame to one representative before risk and execution checks.
        fused = graded
    elif split_frames:
        fused = [sig for tf in ("1m","3m","5m") for sig in fuse_multi_school_signals(
            [s for s in graded if s.timeframe==tf], min_a_plus_score=min_a_plus_score)]
    else:
        fused = fuse_multi_school_signals(graded, min_a_plus_score=min_a_plus_score)
    if strict_a_plus_only:
        fused = [s for s in fused if s.grade in ("S", "A+")]
    return fused


def select_top_sniper_wave(
    signals: List[SniperSignal],
    max_signals: int = 2,
) -> List[SniperSignal]:
    """Select at most Top-N unique-symbol signals per scan wave (Contract #015 preserved)."""
    if not signals or max_signals <= 0:
        return []

    best_by_symbol: Dict[str, SniperSignal] = {}
    for sig in signals:
        prev = best_by_symbol.get(sig.symbol)
        if prev is None or (sig.confidence_score, executable_reward(sig)) > (prev.confidence_score, executable_reward(prev)):
            best_by_symbol[sig.symbol] = sig

    ranked = sorted(
        best_by_symbol.values(),
        key=lambda s: (s.confidence_score, executable_reward(s)),
        reverse=True,
    )
    return ranked[:max_signals]


CONFLICT_GAP = 3.0


def blocked_directions(signals):
    """One winner per symbol, or observe both when scores are within three points."""
    scores = {}
    for sig in signals:
        if sig.grade == "REJECTED" or sig.ai_verdict == "REJECT":
            continue
        sides = scores.setdefault(sig.symbol.upper(), {})
        sides[sig.side] = max(sides.get(sig.side, 0), sig.confluence_score)
    blocked = set()
    for symbol, sides in scores.items():
        if len(sides) > 1:
            best = max(sides.values())
            tied = best - min(sides.values()) <= CONFLICT_GAP
            blocked.update((symbol, side) for side, score in sides.items() if tied or score < best)
    return blocked


def select_a_plus_sniper_wave(
    signals: List[SniperSignal],
    max_signals: int = 2,
    min_confluence_score: float = 80.0,
    btc_context: Optional[BTCMacroContext] = None,
    news_shield: Optional[NewsMacroShield] = None,
    hit_rate_tracker: Optional[SniperHitRateTracker] = None,
    now: Optional[datetime] = None,
) -> APlusWaveResult:
    """Strict 'A+ ONLY — No Edge, No Trade' wave selector (synchronous version).

    - Rejects any signal below `min_confluence_score` or failing setup-health gates; news is advisory.
    - Deduplicates by symbol and caps at `max_signals`.
    - Tracking starts only after the publication entry guard accepts a ticket.
    """
    approved_pool: List[SniperSignal] = []
    rejected_pool: List[SniperSignal] = []

    graded_all: List[SniperSignal] = []
    for sig in signals:
        if sig.grade == "REJECTED" or sig.ai_verdict == "REJECT":
            rejected_pool.append(sig)
            continue
        news_dec = (
            news_shield.evaluate_trade_safety(sig.symbol, sig.side, now=now)
            if news_shield is not None
            else None
        )
        if sig.confluence_score <= 0.0 or news_dec is not None or hit_rate_tracker is not None or btc_context is not None:
            checked = grade_sniper_signal(
                sig,
                btc_context=btc_context,
                news_decision=news_dec,
                hit_rate_tracker=hit_rate_tracker,
                spot_perp_basis_bps=sig.spot_perp_basis_bps,
                funding_rate_8h=sig.funding_rate_8h,
                liquidation_burst_usd=sig.liquidation_burst_usd,
                regime_label=sig.regime_label,
                min_a_plus_score=min_confluence_score,
            )
        else:
            checked = sig
        graded_all.append(checked)

    # V4.0 Tier 1: Apply Multi-School Fusion before selecting wave
    fused_all = fuse_multi_school_signals(graded_all, min_a_plus_score=min_confluence_score)

    blocked = blocked_directions(fused_all)
    for checked in fused_all:
        if (checked.symbol.upper(), checked.side) in blocked:
            rejected_pool.append(checked.model_copy(update={
                "grade": "REJECTED",
                "failed_gates": ["DIRECTION_CONFLICT", *checked.failed_gates],
            }))
        elif checked.grade in ("S", "A+") and checked.confluence_score >= min_confluence_score:
            approved_pool.append(checked)
        else:
            rejected_pool.append(checked)

    # Deduplicate approved pool per symbol, prioritizing S-TIER & highest confluence score
    best_by_symbol: Dict[str, SniperSignal] = {}
    for sig in approved_pool:
        prev = best_by_symbol.get(sig.symbol)
        if prev is None or (1 if sig.grade == "S" else 0, sig.confluence_score, executable_reward(sig)) > (
            1 if prev.grade == "S" else 0,
            prev.confluence_score,
            executable_reward(prev),
        ):
            if prev is not None:
                rejected_pool.append(prev)
            best_by_symbol[sig.symbol] = sig
        else:
            rejected_pool.append(sig)

    ranked = sorted(
        best_by_symbol.values(),
        key=lambda s: (1 if s.grade == "S" else 0, s.confluent_schools_count, s.confluence_score, s.confidence_score, executable_reward(s)),
        reverse=True,
    )
    approved = ranked[: max(0, max_signals)]
    if len(ranked) > len(approved):
        rejected_pool.extend(ranked[len(approved) :])

    s_cnt = sum(1 for s in approved if s.grade == "S")
    if approved:
        tier_txt = f" (gồm {s_cnt} 💎 S-TIER)" if s_cnt else ""
        summary = (
            f"🏆 CHỐT {len(approved)} KÈO HẠNG A+/S{tier_txt} (>= {min_confluence_score:.0f}đ) · "
            f"Đã tự loại {len(rejected_pool)} kèo nhiễu/yếu."
        )
    else:
        summary = (
            f"🛑 KHÔNG ĐỦ CHẮC -> ĐỨNG NGOÀI: Đã tự lọc & từ chối {len(rejected_pool)} "
            f"kèo chưa đạt chuẩn A+ (>= {min_confluence_score:.0f} điểm)."
        )

    return APlusWaveResult(
        approved_signals=approved,
        rejected_signals=rejected_pool,
        total_scanned_candidates=len(signals),
        abstention_summary_vi=summary,
    )


async def evaluate_a_plus_sniper_wave(
    signals: List[SniperSignal],
    max_signals: int = 2,
    min_confluence_score: float = 80.0,
    btc_context: Optional[BTCMacroContext] = None,
    news_shield: Optional[NewsMacroShield] = None,
    hit_rate_tracker: Optional[SniperHitRateTracker] = None,
    ai_caller: Optional[AICaller] = None,
    now: Optional[datetime] = None,
) -> APlusWaveResult:
    """Full Autonomous A+ Only Wave including optional AI Devil's Advocate final veto."""
    base_res = select_a_plus_sniper_wave(
        signals=signals,
        max_signals=max_signals + 2,  # evaluate top buffer before AI veto
        min_confluence_score=min_confluence_score,
        btc_context=btc_context,
        news_shield=news_shield,
        hit_rate_tracker=hit_rate_tracker,
        now=now,
    )
    if not base_res.approved_signals or ai_caller is None:
        return base_res.model_copy(
            update={"approved_signals": base_res.approved_signals[: max(0, max_signals)]}
        )

    final_approved: List[SniperSignal] = []
    final_rejected: List[SniperSignal] = list(base_res.rejected_signals)

    for sig in base_res.approved_signals:
        da = await run_ai_devils_advocate(
            symbol=sig.symbol,
            side=sig.side,
            setup_name=sig.setup_name,
            timeframe=sig.timeframe,
            confluence_score=sig.confluence_score,
            sl_distance_pct=sig.sl_distance_pct,
            rr_tp2=executable_reward(sig),
            btc_zscore=sig.btc_15m_zscore,
            obi=sig.obi,
            news_summary_vi=sig.news_status_vi,
            reasons=sig.reasons,
            ai_caller=ai_caller,
        )
        adjusted_score = round(max(0.0, sig.confluence_score + da.confidence_adjustment), 1)
        updated_failed = list(sig.failed_gates)
        updated_passed = list(sig.passed_gates)

        if da.verdict == "REJECT":
            updated_failed.append(f"AI Phản biện CHẶN: {da.fatal_flaw_vi or 'Phát hiện rủi ro ẩn'}")
            final_rejected.append(
                sig.model_copy(
                    update={
                        "grade": "REJECTED",
                        "confluence_score": adjusted_score,
                        "ai_verdict": da.verdict,
                        "ai_note_vi": da.fatal_flaw_vi,
                        "failed_gates": updated_failed,
                    }
                )
            )
            continue

        if da.used_ai:
            if da.verdict == "APPROVE":
                updated_passed.append(f"AI Phản biện DUYỆT: {da.fatal_flaw_vi or 'Không thấy lỗ hổng'}")
            else:
                updated_failed.append(f"AI Phản biện THẬN TRỌNG: {da.fatal_flaw_vi}")

        if adjusted_score < min_confluence_score:
            final_rejected.append(
                sig.model_copy(
                    update={
                        "grade": "A",
                        "confluence_score": adjusted_score,
                        "ai_verdict": da.verdict if da.used_ai else None,
                        "ai_note_vi": da.fatal_flaw_vi or None,
                        "passed_gates": updated_passed,
                        "failed_gates": updated_failed,
                    }
                )
            )
            continue

        final_approved.append(
            sig.model_copy(
                update={
                    "confluence_score": adjusted_score,
                    "ai_verdict": da.verdict if da.used_ai else None,
                    "ai_note_vi": da.fatal_flaw_vi or None,
                    "passed_gates": updated_passed,
                    "failed_gates": updated_failed,
                }
            )
        )

    final_approved.sort(key=lambda s: (s.confluence_score, executable_reward(s)), reverse=True)
    kept = final_approved[: max(0, max_signals)]
    if len(final_approved) > len(kept):
        final_rejected.extend(final_approved[len(kept) :])

    if kept:
        summary = (
            f"🏆 CHỐT {len(kept)} KÈO HẠNG A+ (đã qua AI Phản biện) · "
            f"Đã loại {len(final_rejected)} kèo yếu."
        )
    else:
        summary = (
            f"🛑 KHÔNG ĐỦ CHẮC -> ĐỨNG NGOÀI: Đã tự lọc & từ chối {len(final_rejected)} "
            f"kèo (không có kèo nào đạt chuẩn A+ sau AI Phản biện)."
        )

    return APlusWaveResult(
        approved_signals=kept,
        rejected_signals=final_rejected,
        total_scanned_candidates=base_res.total_scanned_candidates,
        abstention_summary_vi=summary,
    )
