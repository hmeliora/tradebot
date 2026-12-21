"""FastAPI backend, WebSocket live telemetry, background Radar loop, and off-loop Backtest worker."""

from __future__ import annotations

import asyncio
from collections import deque
import csv
import hashlib
import hmac
import io
import json
import logging
import time
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from typing import AsyncGenerator, Awaitable, Callable, Deque, Dict, List, Optional, Set, Tuple

import httpx

from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, Response
from fastapi.staticfiles import StaticFiles

from binhphap import __version__
from binhphap.ai.advisor import AIAdvisor
from binhphap.api.schemas import (
    AutoReplayRequest,
    BacktestCompareRequest,
    DispatchDirectionalRequest,
    DispatchSignalRequest,
    HealthResponse,
    KillSwitchRequest,
    ManualPaperOrderRequest,
    OpenArbitrageRequest,
    PartialCloseRequest,
    PauseRequest,
    RefillWalletRequest,
    SetLearningModeRequest,
    SetModeRequest,
    SettingsUpdateRequest,
    ToggleSniperRequest,
    UpdateTPSLRequest,
)
from binhphap.config.settings import AppConfig, atomic_update_env_file, mask_secret, parse_api_key_list
from binhphap.core.agent_council import (
    compute_btc_macro_context,
    compute_portfolio_heat,
    evaluate_directional_council,
    evaluate_opportunity_council,
    rank_directional_candidates_top_k,
)
from binhphap.core.domain import (
    ArbitrageOpportunity,
    AuditLogEntry,
    BacktestComparisonReport,
    BTCMacroContext,
    Candle,
    DirectionalSignal,
    MarketVenueSnapshot,
    PaperPosition,
)
from binhphap.core.enums import DefenseSeverity, MarketType, ExecutionMode, OrderSide, PositionSide, PositionStatus, StrategyKind
from binhphap.core.events import EventBus
from binhphap.core.logging import configure_logging
from binhphap.defenses.orderbook_vwap import estimate_vwap_execution
from binhphap.exchanges.fast_klines import FastPublicKlineClient
from binhphap.exchanges.fee_sync import FeeSyncService
from binhphap.exchanges.historical_store import closed_candles, resample_candles
from binhphap.sniper.countertrend import CounterWatch
from binhphap.exchanges.macro_feeds import FreeMacroFeedsClient
from binhphap.exchanges.market_hub import MarketDataHub
from binhphap.exchanges.orderflow import (
    L2WallTracker,
    cluster_l2_liquidity_zones,
    compute_orderbook_imbalance,
)
from binhphap.execution.backtest_engine import BacktestEngine
from binhphap.execution.live_engine import CCXTLiveOrderClient, LiveExecutionEngine, is_live_position
from binhphap.execution.paper_engine import PaperTradingEngine
from binhphap.execution.router import ExecutionRouter
from binhphap.intel import (
    NewsMacroShield,
    RealtimeMarketStream,
    RealtimeTickerPoint,
    format_critical_news_telegram_alert,
)
from binhphap.learning import ADWINDetector, CouncilCalibrator, HierarchicalBandit, LearningGate
from binhphap.notifications.cooldown import AlertCooldownGuard
from binhphap.notifications.telegram_bot import TelegramController
from binhphap.risk.manager import RiskManager
from binhphap.sniper import DynamicHotMoneyTracker, SniperHitRateTracker
from binhphap.sniper.models import SNIPER_TP_PRICE_MOVE, SniperSignal
from binhphap.sniper.cross_paper import CrossPaper, NOTIONAL
from binhphap.sniper.entry_guard import check_entry, executable_reward
from binhphap.storage.sqlite_repo import SQLiteRepository
from binhphap.strategies.arbitrage_v2 import SmartArbitrageV2Engine
from binhphap.strategies.base import candles_to_dataframe
from binhphap.strategies.directional_trend import DirectionalTrendStrategy
from binhphap.strategies.maker_scalp import MakerScalpStrategy
from binhphap.strategies.mean_reversion import MeanReversionStrategy
from binhphap.strategies.regime import detect_market_regime

logger = logging.getLogger("binhphap.api")


def _compute_chart_indicators_and_levels(
    candles: List[Candle],
    candles_htf: List[Candle],
) -> Dict[str, object]:
    """Compute exact real indicators (Session VWAP, EMA9, EMA21, BB 20/2.0, RSI14) + PDH/PDL from real OHLCV."""
    import math

    vwap_pts: List[Dict[str, object]] = []
    ema9_pts: List[Dict[str, object]] = []
    ema21_pts: List[Dict[str, object]] = []
    bb_up_pts: List[Dict[str, object]] = []
    bb_lo_pts: List[Dict[str, object]] = []

    closes: List[float] = []
    ema9_val: Optional[float] = None
    ema21_val: Optional[float] = None
    k9 = 2.0 / 10.0
    k21 = 2.0 / 22.0

    cur_day = None
    cum_pv = 0.0
    cum_vol = 0.0

    for idx, c in enumerate(candles):
        ts_sec = int(c.timestamp.timestamp())
        close = float(c.close)
        closes.append(close)

        # Session VWAP resetting at UTC 00:00 (matches TradingView / exchange standard)
        day_key = c.timestamp.astimezone(timezone.utc).date() if c.timestamp.tzinfo else c.timestamp.date()
        if day_key != cur_day:
            cur_day = day_key
            cum_pv = 0.0
            cum_vol = 0.0
        typical = (float(c.high) + float(c.low) + close) / 3.0
        vol = max(0.0, float(c.volume))
        cum_pv += typical * vol
        cum_vol += vol
        vwap_val = (cum_pv / cum_vol) if cum_vol > 0.0 else typical
        vwap_pts.append({"time": ts_sec, "value": round(vwap_val, 8)})

        # EMA 9 & EMA 21
        ema9_val = close if ema9_val is None else (close * k9 + ema9_val * (1.0 - k9))
        ema21_val = close if ema21_val is None else (close * k21 + ema21_val * (1.0 - k21))
        if idx >= 8:
            ema9_pts.append({"time": ts_sec, "value": round(ema9_val, 8)})
        if idx >= 20:
            ema21_pts.append({"time": ts_sec, "value": round(ema21_val, 8)})

        # Bollinger Bands (20, 2.0 std)
        if idx >= 19:
            win = closes[idx - 19 : idx + 1]
            mean20 = sum(win) / 20.0
            var20 = sum((x - mean20) ** 2 for x in win) / 20.0
            std20 = math.sqrt(max(0.0, var20))
            bb_up_pts.append({"time": ts_sec, "value": round(mean20 + 2.0 * std20, 8)})
            bb_lo_pts.append({"time": ts_sec, "value": round(mean20 - 2.0 * std20, 8)})

    # Wilder RSI 14 on latest closes
    rsi14: Optional[float] = None
    if len(closes) >= 15:
        gains: List[float] = []
        losses: List[float] = []
        for i in range(1, len(closes)):
            diff = closes[i] - closes[i - 1]
            gains.append(max(0.0, diff))
            losses.append(max(0.0, -diff))
        avg_g = sum(gains[:14]) / 14.0
        avg_l = sum(losses[:14]) / 14.0
        for i in range(14, len(gains)):
            avg_g = (avg_g * 13.0 + gains[i]) / 14.0
            avg_l = (avg_l * 13.0 + losses[i]) / 14.0
        if avg_l <= 1e-12:
            rsi14 = 100.0
        else:
            rs = avg_g / avg_l
            rsi14 = round(100.0 - (100.0 / (1.0 + rs)), 1)

    # Previous UTC Day High / Low (PDH / PDL) from 1H HTF candles (0 extra API calls)
    pdh: Optional[float] = None
    pdl: Optional[float] = None
    if candles_htf:
        last_dt = candles_htf[-1].timestamp
        cur_utc_date = (last_dt.astimezone(timezone.utc) if last_dt.tzinfo else last_dt).date()
        prev_utc_date = cur_utc_date - timedelta(days=1)
        prev_bars = [
            b
            for b in candles_htf
            if (b.timestamp.astimezone(timezone.utc) if b.timestamp.tzinfo else b.timestamp).date() == prev_utc_date
        ]
        ref_bars = prev_bars if len(prev_bars) >= 6 else candles_htf[-24:]
        if ref_bars:
            pdh = round(max(float(b.high) for b in ref_bars), 8)
            pdl = round(min(float(b.low) for b in ref_bars), 8)

    return {
        "vwap": vwap_pts,
        "ema9": ema9_pts,
        "ema21": ema21_pts,
        "bb_upper": bb_up_pts,
        "bb_lower": bb_lo_pts,
        "latest": {
            "vwap": vwap_pts[-1]["value"] if vwap_pts else None,
            "ema9": ema9_pts[-1]["value"] if ema9_pts else None,
            "ema21": ema21_pts[-1]["value"] if ema21_pts else None,
            "bb_upper": bb_up_pts[-1]["value"] if bb_up_pts else None,
            "bb_lower": bb_lo_pts[-1]["value"] if bb_lo_pts else None,
            "rsi14": rsi14,
            "pdh": pdh,
            "pdl": pdl,
        },
    }


class TradingPlatform:
    """Central runtime container binding Storage, Market Hub, Strategies, Risk, Paper, AI, and Telegram."""

    def __init__(self, config: AppConfig, enable_background_tasks: bool = True) -> None:
        self.config = config
        self.directional_htf_bars = max(
            config.strategies.directional_trend.htf_ema_macro,
            config.strategies.maker_scalp.htf_ema_macro,
            config.strategies.mean_reversion.htf_ema_macro,
        ) + 100
        self.enable_background_tasks = enable_background_tasks
        self.events = EventBus()
        self.repo = SQLiteRepository(config.resolved_db_path)
        self.repo.initialize()
        from binhphap.sniper.runtime import SniperRuntime
        self.sniper_v8 = SniperRuntime(self)
        self.cross = CrossPaper(self.repo)
        self.cross_enabled = self.repo.load_learning_state("cross_paper_enabled") == "true"
        self._cross_task = None

        self.risk = RiskManager(config.risk, self.repo)
        self.hub = MarketDataHub(config)
        self.fee_sync = FeeSyncService(config, self.hub._adapters, self.repo)
        self.arb_engine = SmartArbitrageV2Engine(config)
        self.backtester = BacktestEngine(config)
        self.paper = PaperTradingEngine(config, self.repo, self.risk)
        self.live_engine = LiveExecutionEngine(
            config=config,
            repo=self.repo,
            risk_manager=self.risk,
            order_client=CCXTLiveOrderClient(self.hub._adapters),
        )
        self.ai = AIAdvisor(config.env)
        self.telegram = TelegramController(config.env, self.repo)
        self.alert_cooldown = AlertCooldownGuard(default_cooldown_seconds=1800)

        # V3.1/V3.3 Self-Learning Core (crash-safe hydration from SQLite learning_state incl. ADWIN)
        bandit = HierarchicalBandit()
        calibrator = CouncilCalibrator()
        adwin_arb = ADWINDetector()
        adwin_dir = ADWINDetector()
        try:
            saved_bandit = self.repo.load_learning_state("bandit_v1")
            if saved_bandit:
                bandit = HierarchicalBandit.from_json(saved_bandit)
        except Exception as exc:
            logger.warning("Failed to hydrate bandit_v1 state; starting fresh: %s", exc)
        try:
            saved_cal = self.repo.load_learning_state("council_calibration_v1")
            if saved_cal:
                calibrator = CouncilCalibrator.from_json(saved_cal)
        except Exception as exc:
            logger.warning("Failed to hydrate council_calibration_v1 state; starting fresh: %s", exc)
        try:
            saved_aa = self.repo.load_learning_state("adwin_arb_v1")
            if saved_aa:
                adwin_arb = ADWINDetector.from_json(saved_aa)
            saved_ad = self.repo.load_learning_state("adwin_dir_v1")
            if saved_ad:
                adwin_dir = ADWINDetector.from_json(saved_ad)
        except Exception as exc:
            logger.warning("Failed to hydrate ADWIN state; starting fresh: %s", exc)

        self.learning_gate = LearningGate(
            mode="observe",
            bandit=bandit,
            calibrator=calibrator,
            adwin_arb=adwin_arb,
            adwin_dir=adwin_dir,
            persist_callback=self.repo.save_learning_state,
        )

        self.router = ExecutionRouter(
            config=config,
            repo=self.repo,
            risk_manager=self.risk,
            paper_engine=self.paper,
            telegram=self.telegram,
            ai_advisor=self.ai,
            live_engine=self.live_engine,
            learning_gate=self.learning_gate,
        )
        self.paper.set_on_position_closed(self.router.finalize_position_telemetry)

        self.latest_opportunities: List[ArbitrageOpportunity] = []
        self.latest_snapshots: Dict[str, List[MarketVenueSnapshot]] = {}
        self.latest_btc_context: BTCMacroContext = BTCMacroContext()
        self.macro_feeds = FreeMacroFeedsClient(timeout_seconds=3.0, cache_ttl_seconds=300.0)

        # Manual M1/M3/M5 Scalp Sniper V2 -> Telegram (separate from Auto-Bot)
        self.sniper_enabled: bool = config.env.sniper_alerts_enabled
        self.sniper_cooldown = AlertCooldownGuard(
            default_cooldown_seconds=config.env.sniper_symbol_cooldown_seconds,
            max_per_hour=config.env.sniper_max_alerts_per_hour or None,
        )
        self.sniper_tracker = SniperHitRateTracker()
        # Load persisted >=70pt Sniper signal journal (5-day rolling) + IMMORTAL permanent win-rate ledger
        sniper_days = max(1, int(config.env.sniper_journal_retention_days))
        self.repo.prune_expired_sniper_signals(retention_days=sniper_days)
        if hasattr(self.repo, "deduplicate_sniper_records"):
            self.repo.deduplicate_sniper_records()
        self.latest_sniper_signals: List[Dict[str, object]] = self.repo.list_sniper_signals(
            min_score=70.0, limit=300, max_age_days=sniper_days
        )
        # Backfill any existing sniper_signals into immortal ledger once, then hydrate tracker permanently
        for sig_row in self.latest_sniper_signals:
            self.repo.save_permanent_outcome(sig_row)
        permanent_ledger = self.repo.list_permanent_outcomes(limit=5000)
        self.sniper_tracker.restore_from_journal(permanent_ledger or self.latest_sniper_signals)
        self.recent_sniper_scan_log: List[Dict[str, object]] = []
        self.last_sniper_abstention_vi: str = "Chờ dữ liệu Binance và kiểm tra giá MEXC."
        self.last_sniper_scan: Optional[datetime] = None

        # #024 Autonomous News/Macro/Polymarket Shield & #025 Sub-Second Public WebSocket Stream
        self.intel_shield = NewsMacroShield()
        # V4.0 Tier 4: Dynamic Hot-Money Universe (28 core + up to 10 liquid MEXC+Binance/Bybit hot coins)
        self.hot_money = DynamicHotMoneyTracker(
            enabled=config.env.sniper_dynamic_hot_coins_enabled,
            max_hot_coins=config.env.sniper_hot_coins_max,
            min_volume_24h_usd=config.env.sniper_hot_coins_min_vol_usd,
        )
        self.realtime_stream = RealtimeMarketStream(
            tracked_symbols=self.hot_money.get_active_universe(config.env.sniper_symbol_list),
            tick_callback_interval_seconds=1.0,
            on_tick_batch=self._on_realtime_tick_batch,
        )
        self._live_prices: Dict[str, float] = {}
        self.env_file_path = config.root_dir / ".env"
        self._sniper_scan_lock: Optional[asyncio.Lock] = None
        self._backtest_sem: Optional[asyncio.Semaphore] = None
        self._ai_pulse_lock: Optional[asyncio.Lock] = None
        self.latest_ai_pulse: Optional[Dict[str, object]] = None
        self._last_ai_pulse_manual_ts: float = 0.0
        self._oi_history: Dict[str, Deque[Tuple[float, float]]] = {}
        self._counter_watches: Dict[tuple, CounterWatch] = {}
        self._sniper_h1: Dict[tuple, List[Candle]] = {}
        self._oi_delta_cache: Dict[str, float] = {}
        self._pdh_pdl_cache: Dict[str, Tuple[float, float]] = {}
        self._orderflow_l2_cache: Dict[str, Tuple[float, Dict[str, object]]] = {}
        self._l2_wall_tracker = L2WallTracker()
        self.fast_klines = FastPublicKlineClient(timeout_seconds=3.2)
        self._orderflow_archive_session = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")

        self.radar_using_synthetic: bool = False
        self.last_radar_scan: Optional[datetime] = None
        self._last_mtm_time: Optional[datetime] = None
        self._last_l2_record_time: Optional[datetime] = None
        self._radar_task: Optional[asyncio.Task[None]] = None
        self._signal_task: Optional[asyncio.Task[None]] = None
        self._fee_sync_task: Optional[asyncio.Task[None]] = None
        self._macro_feeds_task: Optional[asyncio.Task[None]] = None
        self._intel_shield_task: Optional[asyncio.Task[None]] = None
        self._sniper_task: Optional[asyncio.Task[None]] = None
        self._live_survival_task: Optional[asyncio.Task[None]] = None
        self._db_curation_task: Optional[asyncio.Task[None]] = None
        self._ai_pulse_task: Optional[asyncio.Task[None]] = None
        self._oi_levels_task: Optional[asyncio.Task[None]] = None
        self._hot_money_task: Optional[asyncio.Task[None]] = None
        self._pending_reconcile_task: Optional[asyncio.Task[None]] = None
        self._orderflow_archive_task: Optional[asyncio.Task[None]] = None
        self._pending_reconcile_lock: Optional[asyncio.Lock] = None
        self._last_pending_reconcile_mono: float = 0.0
        self._last_db_curation: Optional[Dict[str, object]] = None
        self._ws_clients: Set[WebSocket] = set()
        self._register_telegram_commands()

    @staticmethod
    def _adaptive_orderflow_thresholds(symbol: str) -> Tuple[float, float]:
        """Return (cvd_60s_usd_thresh, whale_net_60s_usd_thresh) scaled to symbol liquidity tier."""
        sym = symbol.upper().strip()
        if sym in ("BTC/USDT", "ETH/USDT"):
            return 150_000.0, 120_000.0
        if sym in ("SOL/USDT", "XRP/USDT", "BNB/USDT", "DOGE/USDT", "SUI/USDT", "PEPE/USDT", "AVAX/USDT"):
            return 45_000.0, 40_000.0
        return 20_000.0, 20_000.0

    async def _validate_sniper_entry(self, signal: SniperSignal, *, paper=False) -> Dict[str, object]:
        """Read only, no order submission; never falls back to another venue."""
        blocked = {"allowed": False, "status": "BLOCKED", "checked_at": datetime.now(timezone.utc).isoformat()}
        if self.risk.state.kill_switch_active or self.risk.state.paused or self.risk.state.daily_limit_breached:
            return {**blocked, "reason": "Risk manager đang khóa giao dịch"}
        # News stays advisory here too; this validator only checks live price, liquidity and account risk.
        adapter = self.hub._adapters.get(signal.exchange)
        cfg = self.config.exchanges.exchanges.get(signal.exchange)
        if adapter is None or cfg is None:
            return {**blocked, "reason": "Không có kết nối/biểu phí đúng sàn"}
        try:
            # Recheck the path since setup creation, not just the current quote.
            bars = await asyncio.wait_for(
                self.hub.fetch_ohlcv(signal.exchange, signal.symbol, "1m", limit=80, prefer_live=True), timeout=2.0
            )
            candles, synthetic = bars
            now = datetime.now(timezone.utc)
            created = signal.created_at if signal.created_at.tzinfo else signal.created_at.replace(tzinfo=timezone.utc)
            if synthetic or not candles or (now - candles[-1].timestamp).total_seconds() > 120:
                return {**blocked, "reason": "Thiếu nến mới để xác nhận cấu trúc entry"}
            stop = signal.invalidation_price or signal.stop_loss
            for bar in candles:
                if bar.timestamp < created:
                    continue
                broken = (bar.low <= stop or bar.high >= signal.tp1) if signal.side == "LONG" else (bar.high >= stop or bar.low <= signal.tp1)
                if broken:
                    return {**blocked, "reason": "Setup đã phá cấu trúc hoặc đã chạy tới TP1 trước khi gửi"}
            book = await asyncio.wait_for(
                adapter.fetch_orderbook(signal.symbol, MarketType.FUTURES, depth=100), timeout=2.0
            )
            env = getattr(self.config, "env", None)
            override = getattr(env, "sniper_mexc_manual_fee_bps", None)
            fee = override / 10000 if signal.exchange == "mexc" and override is not None else cfg.futures_taker_fee
            risk_reader = getattr(adapter, "fetch_contract_risk_parameters", None)
            risk_parameters = await asyncio.wait_for(risk_reader(signal.symbol), timeout=2.0) if risk_reader else None
            if not risk_parameters:
                return {**blocked, "reason": "Không xác minh được MMR và bậc rủi ro hợp đồng cho Cross 50×"}
            maintenance_margin_rate = float(risk_parameters.get("maintenance_margin_rate") or 0.0)
            if not 0.0 <= maintenance_margin_rate < 1.0:
                return {**blocked, "reason": "MMR hợp đồng không hợp lệ cho kiểm tra Cross margin"}
            if paper:
                # Retain the original setup's structural invalidation and sizing safety checks.
                # Only the simulated execution uses the larger depth and different target.
                mid = (signal.entry_low + signal.entry_high) / 2
                estimated_balance = self.cross.state["balance"]
                minimum_balance = self.cross.minimum_balance_for_stop(
                    mid, fee, signal.side, risk_parameters
                )
                if estimated_balance < minimum_balance:
                    estimated_balance += 100.0
                candidate = signal.model_copy(update={
                    "suggested_notional_usd": NOTIONAL,
                    "tp1": mid * (1.0 + SNIPER_TP_PRICE_MOVE if signal.side == "LONG" else 1.0 - SNIPER_TP_PRICE_MOVE),
                    "account_equity_usd": estimated_balance,
                })
                return {**check_entry(candidate, book, fee, maintenance_margin_rate=maintenance_margin_rate), "fee": fee}
            return check_entry(
                signal, book, fee,
                maintenance_margin_rate=maintenance_margin_rate,
            )
        except Exception as exc:
            logger.debug("Entry check unavailable for %s: %s", signal.symbol, type(exc).__name__)
            return {**blocked, "reason": "Không xác minh được sổ lệnh mới; chờ lần quét sau"}

    async def _fetch_fresh_l2_summary(
        self,
        symbol: str,
        exchange: str = "mexc",
        ttl_seconds: float = 2.5,
        depth: int = 100,
        timeout: float = 2.2,
    ) -> Dict[str, object]:
        """Fetch contractSize-normalized deep Futures L2 (depth=100) clustered into ±0.65% liquidity zones + Anti-Spoof persistence."""
        sym = symbol.upper().strip()
        ex = (exchange or "mexc").lower().strip()
        cache_key = f"{ex}:{sym}"
        now_mono = time.monotonic()
        cached = self._orderflow_l2_cache.get(cache_key)
        if cached is not None and (now_mono - cached[0]) <= ttl_seconds:
            return cached[1]

        book = None
        l2_fresh = False
        adapters = getattr(self.hub, "_adapters", {}) or {}
        try_order: List[str] = []
        for cand in (ex, "binance", "bybit", "mexc"):
            if cand and cand not in try_order and cand in adapters:
                try_order.append(cand)
        for cand_ex in try_order:
            adapter = adapters.get(cand_ex)
            if adapter is None:
                continue
            try:
                fetched = await asyncio.wait_for(
                    adapter.fetch_orderbook(sym, MarketType.FUTURES, depth=depth),
                    timeout=timeout,
                )
                if fetched is not None and fetched.bids and fetched.asks:
                    book = fetched
                    l2_fresh = True
                    break
            except Exception:
                continue

        if book is None:
            for snap in self.latest_snapshots.get(sym, []):
                if snap.market_type.value == "futures" and snap.orderbook and snap.orderbook.bids and snap.orderbook.asks:
                    book = snap.orderbook
                    break

        if book is not None and book.bids and book.asks:
            clustered = cluster_l2_liquidity_zones(book, max_dist_pct=0.0065)
            l2_data: Dict[str, object] = self._l2_wall_tracker.update(
                book.exchange, sym, clustered, now_mono=now_mono
            )
            l2_data["l2_fresh"] = l2_fresh
            if len(self._orderflow_l2_cache) > 96:
                self._orderflow_l2_cache.clear()
            self._orderflow_l2_cache[cache_key] = (now_mono, l2_data)
            return l2_data

        return {
            "exchange": ex,
            "l2_fresh": False,
            "mid_price": self._resolve_latest_price(sym) or 0.0,
            "spread_bps": 0.0,
            "obi": 0.0,
            "obi_near": 0.0,
            "bid_depth_usd": 0.0,
            "ask_depth_usd": 0.0,
            "bid_avg_usd": 0.0,
            "ask_avg_usd": 0.0,
            "coverage_pct": 0.0,
            "zone_step_bps": 0.0,
            "bid_wall": None,
            "ask_wall": None,
            "bid_walls": [],
            "ask_walls": [],
            "top_bids": [],
            "top_asks": [],
            "bid_spoof_pulled": False,
            "ask_spoof_pulled": False,
            "spoof_alert_vi": "",
        }

    async def get_live_orderflow(
        self,
        symbol: str,
        exchange: str = "mexc",
    ) -> Dict[str, object]:
        """Aggregate live Orderflow (CVD, 350ms Institutional Whale Sweeps, Liquidations, and Clustered ±0.65% L2 Walls)."""
        sym = symbol.upper().strip()
        ex = (exchange or "mexc").lower().strip()
        of = self.realtime_stream.get_orderflow_snapshot(sym, limit_symbol=12, limit_global=18)
        l2_data = await self._fetch_fresh_l2_summary(sym, exchange=ex, ttl_seconds=2.5, depth=100, timeout=2.5)

        cvd_60s = float(of.get("cvd_60s_usd", 0.0) or 0.0)
        buy_r = float(of.get("buy_ratio_60s", 0.5) or 0.5)
        w_net = float(of.get("whale_net_60s_usd", 0.0) or 0.0)
        obi_val = float(l2_data.get("obi", 0.0) or 0.0)
        cvd_thresh, whale_thresh = self._adaptive_orderflow_thresholds(sym)

        # Synthesize concise 1-line Vietnamese real-time orderflow verdict (scaled to BTC/ETH vs Altcoin liquidity)
        score_flow = 0
        if cvd_60s >= cvd_thresh or (buy_r >= 0.57 and abs(cvd_60s) >= cvd_thresh * 0.25):
            score_flow += 1
        elif cvd_60s <= -cvd_thresh or (buy_r <= 0.43 and abs(cvd_60s) >= cvd_thresh * 0.25):
            score_flow -= 1
        if w_net >= whale_thresh:
            score_flow += 1
        elif w_net <= -whale_thresh:
            score_flow -= 1
        if obi_val >= 0.15:
            score_flow += 1
        elif obi_val <= -0.15:
            score_flow -= 1

        if score_flow >= 2:
            bias = "BULL"
            verdict_vi = "🟢 Phe MUA chủ động mạnh · Cá mập & tường Bid đang đỡ giá"
        elif score_flow == 1:
            bias = "BULL"
            verdict_vi = "🟢 Dòng tiền nghiêng nhẹ về phe MUA"
        elif score_flow <= -2:
            bias = "BEAR"
            verdict_vi = "🔴 Phe BÁN xả chủ động mạnh · Tường Ask đang đè giá"
        elif score_flow == -1:
            bias = "BEAR"
            verdict_vi = "🔴 Dòng tiền nghiêng nhẹ về phe BÁN"
        else:
            bias = "NEUTRAL"
            verdict_vi = "⚪ Dòng tiền cân bằng · Đang giằng co Bid/Ask"

        pdh_pdl = self._pdh_pdl_cache.get(sym)
        return {
            **of,
            "l2_exchange": str(l2_data.get("exchange") or ex),
            "l2_fresh": bool(l2_data.get("l2_fresh", False)),
            "cvd_threshold_usd": cvd_thresh,
            "whale_net_threshold_usd": whale_thresh,
            "orderbook": l2_data,
            "oi_delta_5m_pct": self._oi_delta_cache.get(sym),
            "pdh": pdh_pdl[0] if pdh_pdl else None,
            "pdl": pdh_pdl[1] if pdh_pdl else None,
            "bias": bias,
            "verdict_vi": verdict_vi,
            "updated_at": datetime.now(timezone.utc).isoformat(),
        }

    def _resolve_latest_price(self, symbol: str) -> Optional[float]:
        """Resolve freshest live mark price from 1s WS stream first, then cached L2 snapshots."""
        target = symbol.upper()
        ws_px = self.realtime_stream.get_live_price(target, max_age_seconds=15.0)
        if ws_px is not None and ws_px > 0.0:
            return float(ws_px)
        cached_px = self._live_prices.get(target)
        if cached_px is not None and cached_px > 0.0:
            return float(cached_px)
        for v in self.latest_snapshots.get(target, []):
            if v.ticker.last_price > 0.0:
                return float(v.ticker.last_price)
        if target == "BTC/USDT" and self.latest_btc_context.btc_price > 0.0:
            return float(self.latest_btc_context.btc_price)
        return None

    async def _on_realtime_tick_batch(self, batch: Dict[str, RealtimeTickerPoint]) -> None:
        """Sub-second (1s) WebSocket callback: refresh live marks, check Paper Limit/TP/SL, push to Web UI."""
        if not batch:
            return
        prices: Dict[str, float] = {}
        for sym, pt in batch.items():
            px = pt.last_price if pt.last_price > 0.0 else (pt.mark_price or 0.0)
            if px > 0.0:
                self._live_prices[sym] = px
                prices[sym] = px
        if not prices:
            return

        # Zero-churn 1s Limit/TP/SL matching: only touch SQLite when open positions or pending orders exist!
        if self.risk.state.open_positions_count > 0 or self.paper.has_open_pending_orders():
            try:
                self.paper.mark_to_market_prices(prices)
            except Exception as exc:
                logger.debug("1s WS paper mark_to_market_prices skipped: %s", exc)

        if self._ws_clients:
            st = self.realtime_stream.status()
            await self.broadcast_ws(
                {
                    "type": "tick_batch",
                    "timestamp": datetime.now(timezone.utc).isoformat(),
                    "prices": prices,
                    "global_60s_liq_usd": st.global_60s_liq_usd,
                    "ticker_exchange": st.ticker_exchange,
                    "connected": st.connected_ticker,
                    "risk": self.risk.state.model_dump(mode="json"),
                }
            )

    def _register_telegram_commands(self) -> None:
        self.telegram.register_command("start", self._cmd_start)
        self.telegram.register_command("help", self._cmd_start)
        self.telegram.register_command("scan", self._cmd_scan)
        self.telegram.register_command("pulse", self._cmd_pulse)
        self.telegram.register_command("ai", self._cmd_pulse)
        self.telegram.register_command("watch", self._cmd_watch)
        self.telegram.register_arg_command("why", self._cmd_why)
        self.telegram.register_command("news", self._cmd_news)
        self.telegram.register_command("score", self._cmd_score)
        self.telegram.register_command("report", self._cmd_legacy_report)
        self.telegram.register_command("cleandb", self._cmd_cleandb)
        self.telegram.register_command("status", self._cmd_status)
        self.telegram.register_command("top", self._cmd_top)
        self.telegram.register_command("pnl", self._cmd_pnl)
        self.telegram.register_command("pause", self._cmd_pause)
        self.telegram.register_command("resume", self._cmd_resume)
        self.telegram.register_command("closeall", self._cmd_closeall)
        self.telegram.register_arg_command("sniper", self._cmd_sniper)

        # Native Telegram `/` popup menu (auto-synced via setMyCommands)
        self.telegram.set_menu_commands(
            [
                {"command": "scan", "description": "⚡ Quét 19 setup M1/M3/M5 trên toàn bộ cặp theo dõi"},
                {"command": "pulse", "description": "🤖 AI nhận định nhanh toàn thị trường & 3 kèo sáng"},
                {"command": "watch", "description": "👀 Xem kèo đang QUAN SÁT & lý do chưa vào"},
                {"command": "why", "description": "🧠 Giải trình AI cho 1 cặp (vd: /why SOL)"},
                {"command": "news", "description": "📰 Check Bão Tin & Lịch Mỹ (CPI/FOMC/Hack)"},
                {"command": "report", "description": "📊 Báo cáo lưu trữ v8.0 theo chiến lược"},
                {"command": "score", "description": "🏆 Xem Win-Rate thật & tổng R tích lũy"},
                {"command": "sniper", "description": "🎯 Bật/Tắt/Xem Sniper (/sniper on|off)"},
                {"command": "status", "description": "📡 Tổng quan Bot, WebSocket, Cháy 60s & AI"},
                {"command": "top", "description": "💎 Top 5 kèo Funding / Chênh lệch 5 sàn"},
                {"command": "pnl", "description": "💰 Thống kê lãi/lỗ & phí"},
                {"command": "cleandb", "description": "🧹 Dọn rác DB ngay (giữ mẫu hay để học)"},
                {"command": "pause", "description": "⏸ Tạm dừng Auto-Bot (Sniper vẫn chạy)"},
                {"command": "resume", "description": "▶ Chạy tiếp Auto-Bot"},
                {"command": "closeall", "description": "🚨 CẮT KHẨN CẤP toàn bộ lệnh đang mở"},
            ]
        )

    async def _cmd_start(self) -> str:
        sniper_state = "ĐANG BẬT" if self.sniper_enabled else "ĐANG TẮT"
        ai_tag = self.config.env.ai_provider.upper() if self.ai.is_available else "TẮT"
        return (
            "✅ TRADE PRO MAX AI — MENU LỆNH PRODUCTION\n"
            f"• Chế độ: {self.router.mode.value.upper()} | Sniper A+: {sniper_state} | AI: {ai_tag}\n\n"
            "📌 Lệnh hay dùng (bấm / để chọn nhanh):\n"
            "• /scan — Quét 19 setup M1/M3/M5 trên toàn bộ cặp theo dõi\n"
            "• /pulse — AI nhận định nhanh toàn cảnh thị trường\n"
            "• /watch — Xem kèo đang QUAN SÁT & lý do đứng ngoài\n"
            "• /why SOL — Giải trình chi tiết AI về 1 cặp coin\n"
            "• /news — Check lịch CPI/FOMC & tin Hack/Delist\n"
            "• /score — Bảng điểm Win-Rate thật từng bài\n"
            "• /sniper on | off — Bật / Tắt tự báo kèo Sniper\n"
            "• /status · /top · /pnl · /cleandb\n"
            "• /pause · /resume · /closeall (cắt khẩn cấp)"
        )

    async def start(self) -> None:
        self.repo.add_audit_log(
            AuditLogEntry(
                level="INFO",
                component="platform",
                event_type="STARTUP",
                message=f"Trade Pro Max v{__version__} started in {self.router.mode.value.upper()} mode.",
            )
        )
        await self.live_engine.reconcile_startup_positions(self.hub.active_exchanges)
        if self.enable_background_tasks:
            self._radar_task = asyncio.create_task(self._radar_loop(), name="radar-loop")
            self._signal_task = asyncio.create_task(self._directional_signal_loop(), name="directional-signal-loop")
            self._fee_sync_task = asyncio.create_task(self._fee_sync_loop(), name="fee-sync-loop")
            self._macro_feeds_task = asyncio.create_task(self._macro_feeds_loop(), name="macro-feeds-loop")
            self._intel_shield_task = asyncio.create_task(self._intel_shield_loop(), name="intel-shield-loop")
            self._cross_task = asyncio.create_task(self.sniper_v8.monitor(), name="cross-paper")
            self._sniper_task = asyncio.create_task(self.sniper_v8.loop(), name="manual-sniper-loop")
            self._live_survival_task = asyncio.create_task(self._live_survival_loop(), name="live-survival-loop")
            self._db_curation_task = asyncio.create_task(self._db_curation_loop(), name="db-curation-loop")
            self._ai_pulse_task = asyncio.create_task(self._ai_market_pulse_loop(), name="ai-market-pulse-loop")
            self._oi_levels_task = asyncio.create_task(self._oi_and_levels_loop(), name="oi-levels-loop")
            self._hot_money_task = asyncio.create_task(self._hot_money_loop(), name="hot-money-universe-loop")
            self._pending_reconcile_task = asyncio.create_task(
                self._pending_reconcile_loop(), name="pending-sniper-reconcile-loop"
            )
            self._orderflow_archive_task = asyncio.create_task(
                self._orderflow_archive_loop(), name="orderflow-archive-loop"
            )
            await self.realtime_stream.start()
            self.telegram.start_polling()

    async def stop(self) -> None:
        await self.realtime_stream.stop()
        for task in (
            self._radar_task,
            self._signal_task,
            self._fee_sync_task,
            self._macro_feeds_task,
            self._intel_shield_task,
            self._cross_task,
            self._sniper_task,
            self._live_survival_task,
            self._db_curation_task,
            self._ai_pulse_task,
            self._oi_levels_task,
            self._hot_money_task,
            self._pending_reconcile_task,
            self._orderflow_archive_task,
        ):
            if task is not None:
                task.cancel()
                try:
                    await task
                except asyncio.CancelledError:
                    pass
        self._radar_task = None
        self._signal_task = None
        self._fee_sync_task = None
        self._macro_feeds_task = None
        self._intel_shield_task = None
        self._sniper_task = None
        self._live_survival_task = None
        self._db_curation_task = None
        self._ai_pulse_task = None
        self._oi_levels_task = None
        self._hot_money_task = None
        self._pending_reconcile_task = None
        self._orderflow_archive_task = None
        await self.sniper_v8.stop()
        await self.telegram.stop_polling()
        await self.fast_klines.close()
        await self.hub.close()
        self.repo.close()

    async def _orderflow_archive_loop(self) -> None:
        """Archive stable whale sweeps and liquidations while live feeds are running."""
        next_prune = 0.0
        while True:
            try:
                snapshot = self.realtime_stream.get_orderflow_snapshot(
                    "BTC/USDT", limit_symbol=1, limit_global=150
                )
                rows: List[Dict[str, object]] = []
                for whale in snapshot.get("global_whales", []):
                    if not isinstance(whale, dict):
                        continue
                    payload = dict(whale)
                    payload.pop("age_seconds", None)
                    sweep_id = str(payload.get("sweep_id") or "")
                    symbol = str(payload.get("symbol") or "").upper().strip()
                    if not sweep_id or not symbol:
                        continue
                    rows.append(
                        {
                            "event_id": f"SWEEP:{self._orderflow_archive_session}:{sweep_id}",
                            "captured_at": str(payload.get("timestamp") or datetime.now(timezone.utc).isoformat()),
                            "event_type": "WHALE_SWEEP",
                            "exchange": str(payload.get("exchange") or "binance"),
                            "symbol": symbol,
                            "side": str(payload.get("side") or "").upper(),
                            "price": float(payload.get("price") or 0.0),
                            "notional_usd": float(payload.get("notional_usd") or 0.0),
                            "payload": payload,
                        }
                    )
                for liquidation in snapshot.get("recent_liquidations", []):
                    if not isinstance(liquidation, dict):
                        continue
                    payload = dict(liquidation)
                    payload.pop("age_seconds", None)
                    symbol = str(payload.get("symbol") or "").upper().strip()
                    timestamp = str(payload.get("timestamp") or "")
                    side = str(payload.get("liquidated_side") or "").upper()
                    price = float(payload.get("price") or 0.0)
                    notional = float(payload.get("notional_usd") or 0.0)
                    if not symbol or not timestamp or not side:
                        continue
                    exchange = str(payload.get("exchange") or "")
                    event_id = f"LIQ:{exchange}:{symbol}:{timestamp}:{side}:{price:.12g}:{notional:.2f}"
                    rows.append(
                        {
                            "event_id": event_id,
                            "captured_at": timestamp,
                            "event_type": "LIQUIDATION",
                            "exchange": exchange,
                            "symbol": symbol,
                            "side": side,
                            "price": price,
                            "notional_usd": notional,
                            "payload": payload,
                        }
                    )
                if rows:
                    self.repo.save_orderflow_events(rows)
                now_mono = time.monotonic()
                if now_mono >= next_prune:
                    self.repo.prune_orderflow_events(retention_days=1, max_rows=100000)
                    next_prune = now_mono + 3600.0
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.debug("Orderflow archive cycle skipped: %s", type(exc).__name__)
            await asyncio.sleep(1.0)

    async def reconcile_pending_sniper_outcomes(
        self,
        max_signals: int = 80,
        only_expired: bool = False,
    ) -> Dict[str, int]:
        """Auto-grade PENDING Sniper signals from before restart/downtime using exact historical M1 windows [created -> deadline]."""
        if self._pending_reconcile_lock is None:
            self._pending_reconcile_lock = asyncio.Lock()
        async with self._pending_reconcile_lock:
            now_utc = datetime.now(timezone.utc)
            pending = self.sniper_tracker.get_pending_outcomes(
                only_expired=only_expired, now=now_utc
            )[: max(1, int(max_signals))]
            if not pending:
                self._last_pending_reconcile_mono = time.monotonic()
                return {
                    "checked": 0,
                    "resolved": 0,
                    "remaining_pending": len(self.sniper_tracker.get_pending_outcomes()),
                }

            primary_ex = "binance" if "binance" in self.hub.active_exchanges else (
                "bybit" if "bybit" in self.hub.active_exchanges else "mexc"
            )
            sem = asyncio.Semaphore(4)
            resolved_total = 0

            async def _grade_one(rec: Any) -> int:
                async with sem:
                    created = (
                        rec.created_at.astimezone(timezone.utc)
                        if rec.created_at.tzinfo
                        else rec.created_at.replace(tzinfo=timezone.utc)
                    )
                    deadline = created + timedelta(minutes=max(3, int(rec.time_exit_minutes or 12)))
                    end_dt = min(now_utc, deadline + timedelta(minutes=2))
                    if end_dt <= created + timedelta(seconds=55):
                        return 0
                    bars, source_exchange = await self.fast_klines.fetch_klines_window(
                        symbol=rec.symbol,
                        start_dt=created,
                        end_dt=end_dt,
                        timeframe="1m",
                        preferred_exchange=rec.exchange or primary_ex,
                    )
                    if not bars:
                        return 0
                    if rec.exchange and source_exchange != rec.exchange:
                        return 0
                    newly = self.sniper_tracker.evaluate_with_candles(rec.symbol, bars, exchange=source_exchange)
                    cnt = 0
                    for res_out in newly:
                        if float(res_out.confluence_score or 0.0) >= 70.0 and str(res_out.grade or "").upper() != "REJECTED":
                            self.repo.save_permanent_outcome(res_out.model_dump(mode="json"))
                        self.repo.update_sniper_signal_outcome(
                            signal_id=res_out.signal_id,
                            outcome_status=res_out.status,
                            realized_r=res_out.realized_r,
                            resolved_at=res_out.resolved_at.isoformat() if res_out.resolved_at else None,
                        )
                        cnt += 1
                    return cnt

            counts = await asyncio.gather(*(_grade_one(rec) for rec in pending), return_exceptions=True)
            for c in counts:
                if isinstance(c, int):
                    resolved_total += c

            self._last_pending_reconcile_mono = time.monotonic()
            if resolved_total > 0:
                sniper_days = max(1, int(self.config.env.sniper_journal_retention_days))
                self.latest_sniper_signals = self.repo.list_sniper_signals(
                    min_score=70.0, limit=300, max_age_days=sniper_days
                )
                self.repo.add_audit_log(
                    AuditLogEntry(
                        level="INFO",
                        component="sniper",
                        event_type="SNIPER_PENDING_RECONCILED",
                        message=(
                            f"Tự động chấm bù {resolved_total}/{len(pending)} kèo Sniper cũ "
                            f"theo nến M1 lịch sử thật và ghi nhận vào Sổ Win-Rate vĩnh viễn."
                        ),
                    )
                )
                await self.broadcast_ws(
                    {
                        "type": "sniper_update",
                        "timestamp": datetime.now(timezone.utc).isoformat(),
                        "reconciled_count": resolved_total,
                    }
                )

            return {
                "checked": len(pending),
                "resolved": resolved_total,
                "remaining_pending": len(self.sniper_tracker.get_pending_outcomes()),
            }

    async def _pending_reconcile_loop(self) -> None:
        """Startup catch-up + 5-min safety net: ensures NO pre-restart or rotated-coin PENDING signal stays ungraded."""
        await asyncio.sleep(2.5)
        first_run = True
        while True:
            try:
                await self.reconcile_pending_sniper_outcomes(
                    max_signals=100 if first_run else 40,
                    only_expired=not first_run,
                )
                first_run = False
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.debug("Pending sniper outcome reconcile skipped: %s", exc)
            await asyncio.sleep(300.0)

    async def _hot_money_loop(self) -> None:
        """V4.0 Tier 4: Refresh top 4..6 liquid hot-money Futures pairs every 15 minutes (0 trash coins)."""
        await asyncio.sleep(10.0)
        while True:
            try:
                if self.hot_money.enabled:
                    await self.hot_money.refresh_from_hub(
                        hub=self.hub,
                        base_symbols=self.config.env.sniper_symbol_list,
                        news_shield=self.intel_shield,
                    )
                    active_syms = self.hot_money.get_active_universe(self.config.env.sniper_symbol_list)
                    self.realtime_stream.set_tracked_symbols(active_syms)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.debug("Hot-money universe refresh skipped: %s", exc)
            await asyncio.sleep(900.0)

    async def _db_curation_loop(self) -> None:
        """Periodic (every 5 days) smart DB curation: prune 5-day bloat while NEVER deleting permanent Win-Rate ledger."""
        interval_days = max(1, int(self.config.env.sniper_journal_retention_days or 5))
        interval_sec = float(interval_days * 86400)
        if not self.repo.load_learning_state("last_db_curation_iso_v1"):
            self.repo.save_learning_state(
                "last_db_curation_iso_v1",
                datetime.now(timezone.utc).isoformat(),
                datetime.now(timezone.utc).isoformat(),
            )
        while True:
            try:
                await asyncio.sleep(3600)
                now_utc = datetime.now(timezone.utc)
                last_iso = self.repo.load_learning_state("last_db_curation_iso_v1")
                if last_iso:
                    try:
                        last_dt = datetime.fromisoformat(last_iso.replace("Z", "+00:00"))
                        if last_dt.tzinfo is None:
                            last_dt = last_dt.replace(tzinfo=timezone.utc)
                        if (now_utc - last_dt).total_seconds() < interval_sec:
                            continue
                    except Exception:
                        pass

                sniper_days = max(1, int(self.config.env.sniper_journal_retention_days))
                report = self.repo.curate_and_prune_database(
                    l2_retention_days=min(7, max(1, self.config.env.l2_recorder_retention_days)),
                    sniper_retention_days=sniper_days,
                )
                self.repo.save_learning_state("last_db_curation_iso_v1", now_utc.isoformat(), now_utc.isoformat())
                self.latest_sniper_signals = self.repo.list_sniper_signals(
                    min_score=70.0, limit=300, max_age_days=sniper_days
                )
                self._last_db_curation = report
                if int(report.get("total_deleted", 0)) > 0:
                    self.repo.add_audit_log(
                        AuditLogEntry(
                            level="INFO",
                            component="db_curator",
                            event_type="SMART_DB_CURATION",
                            message=(
                                f"Dọn DB định kỳ {interval_days} ngày: xóa {report['total_deleted']} dòng rác, "
                                f"giữ nguyên vĩnh viễn Sổ Win-Rate & {report['kept_telemetry_total']} mẫu AI "
                                f"({report['size_before_kb']}KB → {report['size_after_kb']}KB)."
                            ),
                        )
                    )
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.debug("Periodic DB curation retry: %s", exc)
                await asyncio.sleep(600)

    async def refresh_radar(
        self,
        notional_usd: Optional[float] = None,
        prefer_live: bool = True,
    ) -> List[ArbitrageOpportunity]:
        size = notional_usd or self.config.env.radar_default_notional_usd
        open_pos_symbols = [p.symbol for p in self.paper.list_positions(open_only=True)]
        snapshots, is_synth = await self.hub.fetch_arbitrage_market_snapshot(
            prefer_live=prefer_live,
            open_position_symbols=open_pos_symbols,
        )
        opps = self.arb_engine.scan(snapshots, notional_usd=size)
        now = datetime.now(timezone.utc)
        self.latest_snapshots = snapshots
        self.latest_opportunities = opps
        self.radar_using_synthetic = is_synth
        self.last_radar_scan = now

        # Pro-rata funding accrual relative to standard 8h interval when enabled
        funding_fraction = 0.0
        if self.config.strategies.paper_fill_model.funding_accrual_enabled and self._last_mtm_time is not None:
            elapsed_hours = max(0.0, (now - self._last_mtm_time).total_seconds() / 3600.0)
            funding_fraction = min(1.0, elapsed_hours / 8.0)
        self._last_mtm_time = now

        # Mark-to-market open paper positions & enforce Layer 3 Auto Emergency Close + V3.3 Smart Exit
        self.paper.mark_to_market(snapshots, accrue_funding_fraction=funding_fraction)
        if self.risk.state.hwm_red_locked and self.router.mode.value == "live":
            self.router.set_mode(ExecutionMode.PAPER)

        # V3.3 Batch 2B: Live L2 Microstructure Recorder (5-minute cadence, live data only, 0 extra API calls)
        if not is_synth and not self.hub.live_feed_offline:
            self._record_live_l2_snapshots(snapshots, now)

        # Anti-spam automated Telegram alerts for RED_ALERT anomalies and MEXC Semi-Auto 0%-fee plays
        if self.config.env.signal_auto_broadcast and not is_synth:
            await self._broadcast_radar_alerts(opps)

        await self.broadcast_ws(
            {
                "type": "radar_update",
                "timestamp": self.last_radar_scan.isoformat(),
                "is_synthetic": is_synth,
                "live_feed_offline": self.hub.live_feed_offline,
                "opportunities_count": len(opps),
                "risk": self.risk.state.model_dump(mode="json"),
            }
        )
        return opps

    def _record_live_l2_snapshots(
        self,
        snapshots: Dict[str, List[MarketVenueSnapshot]],
        now: datetime,
    ) -> int:
        """Persist compact live L2 microstructure summaries every 5 minutes with 14-day retention pruning."""
        if self._last_l2_record_time is not None and (now - self._last_l2_record_time).total_seconds() < 300.0:
            return 0

        captured_iso = now.isoformat()
        ts_bucket = int(now.timestamp())
        rows: List[Dict[str, object]] = []
        for sym, venues in snapshots.items():
            for v in venues:
                if v.is_synthetic or not v.orderbook.bids or not v.orderbook.asks:
                    continue
                best_bid = v.orderbook.bids[0].price
                best_ask = v.orderbook.asks[0].price
                vwap_est = estimate_vwap_execution(v.orderbook, OrderSide.BUY, 500.0)
                obi = compute_orderbook_imbalance(v.orderbook)
                rows.append(
                    {
                        "snapshot_id": f"{v.exchange}:{v.market_type.value}:{sym}:{ts_bucket}",
                        "captured_at": captured_iso,
                        "exchange": v.exchange,
                        "symbol": sym,
                        "market_type": v.market_type.value,
                        "best_bid": best_bid,
                        "best_ask": best_ask,
                        "vwap_500": vwap_est.vwap_price if vwap_est.vwap_price > 0.0 else best_ask,
                        "obi": obi,
                        "funding_rate": v.funding.funding_rate if v.funding is not None else None,
                        "volume_24h_usd": v.ticker.volume_24h_usd,
                    }
                )

        if not rows:
            return 0
        saved = self.repo.save_l2_snapshots(rows)
        self.repo.prune_l2_snapshots(self.config.env.l2_recorder_retention_days)
        self.repo.prune_operational_tables(max_audit_rows=2000, max_ticket_rows=1000)
        self._last_l2_record_time = now
        return saved

    async def close_position_any(self, position_id: str, reason: str) -> Optional[PaperPosition]:
        """Close either a LIVE position (via exchange reduceOnly Market) or a PAPER position."""
        pos = self.repo.get_position(position_id)
        if pos is None or pos.status != PositionStatus.OPEN:
            return None
        if is_live_position(pos):
            closed = await self.live_engine.close_live_position(pos, reason=reason)
            self.router.finalize_position_telemetry(closed, reason)
            return closed
        return self.paper.close_position(position_id, reason=reason)

    async def close_all_positions_any(self, reason: str) -> List[PaperPosition]:
        """Emergency-close every open LIVE position on exchanges and every remaining PAPER position."""
        live_closed = await self.live_engine.close_all_live_positions(reason=reason)
        for pos in live_closed:
            self.router.finalize_position_telemetry(pos, reason)
        paper_closed = self.paper.close_all_positions(reason=reason)
        return live_closed + paper_closed

    async def _live_survival_loop(self) -> None:
        """Periodic Live Survival loop: Dead-Man's Switch heartbeat + Reconciliation & ADL 1-Leg Auto-Flatten."""
        last_reconcile_mono = 0.0
        while True:
            try:
                if not self.config.env.live_trading_enabled:
                    await asyncio.sleep(30.0)
                    continue

                reconcile_interval = max(15, self.config.env.live_reconcile_interval_seconds)
                heartbeat_interval = max(10, min(30, reconcile_interval))
                timeout_ms = max(30000, self.config.env.live_dead_man_timeout_ms)

                # 1. Refresh Exchange-Side Dead-Man's Switch
                await self.live_engine.refresh_dead_man_switch(
                    self.hub.active_exchanges,
                    timeout_ms=timeout_ms,
                )

                # 2. Run Periodic Reconciliation + ADL 1-Leg Arbitrage Auto-Flatten
                now_mono = asyncio.get_running_loop().time()
                if (now_mono - last_reconcile_mono) >= float(reconcile_interval):
                    report = await self.live_engine.reconcile_positions(
                        self.hub.active_exchanges,
                        auto_flatten_adl_one_leg=True,
                    )
                    last_reconcile_mono = now_mono
                    adl_flattened = list(report.get("adl_flattened") or [])
                    mismatches = list(report.get("mismatches") or [])
                    if adl_flattened:
                        await self.telegram.send_message(
                            f"[CRITICAL ADL 1-LEG AUTO-FLATTEN] Emergency closed {len(adl_flattened)} arb position(s): "
                            f"{', '.join(str(x) for x in adl_flattened)}",
                            category="risk",
                        )
                    elif mismatches and self.alert_cooldown.should_send("live:reconcile_mismatch", cooldown_seconds=180):
                        await self.telegram.send_message(
                            f"[CRITICAL RECONCILE MISMATCH] {'; '.join(str(m) for m in mismatches[:5])}",
                            category="risk",
                        )

                await asyncio.sleep(float(heartbeat_interval))
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.warning("Live survival loop retry: %s", exc)
                await asyncio.sleep(15.0)

    async def _broadcast_radar_alerts(self, opps: List[ArbitrageOpportunity]) -> None:
        for opp in opps[:12]:
            is_red = opp.overall_severity == DefenseSeverity.RED_ALERT
            is_semi = opp.semi_auto_recommended and opp.overall_severity == DefenseSeverity.PASS
            if not (is_red or is_semi):
                continue
            alert_key = f"arb:{opp.symbol}:{opp.tier.value}:{opp.overall_severity.value}"
            if self.alert_cooldown.should_send(alert_key, cooldown_seconds=1800):
                await self.router.dispatch_arbitrage_ticket(
                    opp=opp,
                    execute_paper=False,
                    broadcast_telegram=True,
                )

    async def _directional_signal_loop(self) -> None:
        """Periodic closed-bar scanner for Mũi 2 (Trend H1+M15, Scalp M5, Range M15) with anti-spam cooldown."""
        while True:
            try:
                await asyncio.sleep(300)  # Check every 5 minutes aligned with M5/M15 bar closes
                if not self.config.env.signal_auto_broadcast or self.risk.state.kill_switch_active:
                    continue
                primary_ex = "bybit" if "bybit" in self.hub.active_exchanges else (self.hub.active_exchanges[0] if self.hub.active_exchanges else "bybit")
                ex_cfg = self.config.exchanges.exchanges.get(primary_ex)
                maker_fee = ex_cfg.futures_maker_fee if ex_cfg else 0.0002
                taker_fee = ex_cfg.futures_taker_fee if ex_cfg else 0.0005
                regime_cfg = self.config.strategies.regime_detector

                for symbol in self.hub.get_active_directional_symbols()[:8]:
                    c1h, s1 = await self.hub.fetch_ohlcv(primary_ex, symbol, "1h", limit=self.directional_htf_bars, prefer_live=True)
                    c15m, s2 = await self.hub.fetch_ohlcv(primary_ex, symbol, "15m", limit=200, prefer_live=True)
                    c5m, s3 = await self.hub.fetch_ohlcv(primary_ex, symbol, "5m", limit=220, prefer_live=True)
                    if s1 or s2 or s3:
                        continue  # Do not broadcast auto Telegram alerts from offline synthetic data
                    df1h, df15m, df5m = candles_to_dataframe(c1h), candles_to_dataframe(c15m), candles_to_dataframe(c5m)
                    candidates = [
                        DirectionalTrendStrategy(self.config.strategies.directional_trend, regime_cfg).evaluate_latest(
                            df15m, df1h, primary_ex, symbol, maker_fee, taker_fee
                        ),
                        MakerScalpStrategy(self.config.strategies.maker_scalp, regime_cfg).evaluate_latest(
                            df5m, df1h, primary_ex, symbol, maker_fee, taker_fee
                        ),
                        MeanReversionStrategy(self.config.strategies.mean_reversion, regime_cfg).evaluate_latest(
                            df15m, df1h, primary_ex, symbol, maker_fee, taker_fee
                        ),
                    ]
                    sig = max((s for s in candidates if s is not None),
                              key=lambda candidate: candidate.confidence_score, default=None)
                    if sig is not None:
                        key = f"dir:{symbol}:{sig.side.value}"
                        if self.alert_cooldown.should_send(key, cooldown_seconds=1800):
                            await self.router.dispatch_directional_signal(
                                signal=sig,
                                execute_paper=False,
                                broadcast_telegram=True,
                            )
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.debug("Directional auto-signal loop retry: %s", exc)
                await asyncio.sleep(30)

    def find_opportunity(self, opportunity_id: str) -> Optional[ArbitrageOpportunity]:
        for opp in self.latest_opportunities:
            if opp.opportunity_id == opportunity_id:
                return opp
        return None

    async def _radar_loop(self) -> None:
        interval = max(5, self.config.env.radar_scan_interval_seconds)
        # Immediate first scan in background so Uvicorn binds port instantly
        try:
            await self.refresh_radar(prefer_live=True)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.exception("Initial radar scan failed: %s", exc)

        while True:
            try:
                await asyncio.sleep(interval)
                await self.refresh_radar(prefer_live=True)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.exception("Background radar scan failed: %s", exc)
                await asyncio.sleep(5)

    async def _fee_sync_loop(self) -> None:
        """Sync trading fees once shortly after startup and then every 6 hours."""
        while True:
            try:
                await asyncio.sleep(4)
                await self.fee_sync.sync_all()
                await asyncio.sleep(6 * 3600)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.debug("Periodic fee sync retry: %s", exc)
                await asyncio.sleep(600)

    async def _macro_feeds_loop(self) -> None:
        """V3.3 Out-of-band Free Macro Feeds + live BTC Z-Score context (keeps BTC z, DVOL & CB bps live on all tabs)."""
        while True:
            try:
                await asyncio.sleep(2)
                # Refresh real BTC 15m/1h context so BTC Z-score & Coinbase Premium are live on ALL tabs (01-06)
                btc_ex = (
                    "mexc"
                    if "mexc" in self.hub.active_exchanges
                    else ("bybit" if "bybit" in self.hub.active_exchanges else (self.hub.active_exchanges[0] if self.hub.active_exchanges else "bybit"))
                )
                try:
                    btc_15m, s1 = await self.hub.fetch_ohlcv(btc_ex, "BTC/USDT", "15m", limit=90, prefer_live=True)
                    btc_1h, s2 = await self.hub.fetch_ohlcv(btc_ex, "BTC/USDT", "1h", limit=90, prefer_live=True)
                    if btc_15m and btc_1h and not s1 and not s2:
                        self.latest_btc_context = compute_btc_macro_context(btc_15m, btc_1h)
                except Exception as exc:
                    logger.debug("Background BTC context refresh skipped: %s", exc)

                ref_btc = self.latest_btc_context.btc_price or (self._resolve_latest_price("BTC/USDT") or 0.0)
                snap = await self.macro_feeds.refresh(reference_btc_usdt_price=ref_btc)
                self.latest_btc_context.deribit_dvol = snap.deribit_dvol
                self.latest_btc_context.coinbase_premium_bps = snap.coinbase_premium_bps
                await asyncio.sleep(90)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.debug("Macro feeds loop retry: %s", exc)
                await asyncio.sleep(60)

    async def _intel_shield_loop(self) -> None:
        """#024 Autonomous News/Macro/Polymarket Shield loop (600s cadence, fail-open, zero-spam persistent dedup)."""
        sent_keys: List[str] = []
        raw_saved = self.repo.load_learning_state("intel_sent_alert_ids_v1")
        had_saved_history = bool(raw_saved)
        if raw_saved:
            try:
                loaded = json.loads(raw_saved)
                if isinstance(loaded, list):
                    sent_keys = [str(x) for x in loaded[-400:]]
            except Exception:
                sent_keys = []
        sent_set: Set[str] = set(sent_keys)
        first_cycle = True

        while True:
            try:
                await asyncio.sleep(8 if first_cycle else 600)
                ai_caller = self.ai._call_provider if self.ai.is_available else None
                _, new_critical = await self.intel_shield.refresh(ai_caller=ai_caller)
                now_utc = datetime.now(timezone.utc)
                sent_this_cycle = 0
                dirty = False

                for item in new_critical:
                    norm_title = " ".join(str(item.title or "").lower().split())[:72]
                    title_key = f"{item.category}:{norm_title}"
                    if item.item_id in sent_set or title_key in sent_set:
                        continue

                    # Always record as seen so restarts NEVER replay old announcements
                    sent_set.add(item.item_id)
                    sent_set.add(title_key)
                    sent_keys.extend([item.item_id, title_key])
                    dirty = True

                    # On very first boot (empty history) silently warm up cache instead of flooding Telegram
                    if first_cycle and not had_saved_history:
                        continue

                    # Only broadcast genuinely fresh breaking news (<= 2 hours old) and cap burst to <= 2/cycle
                    pub = item.published_at
                    pub_utc = pub.astimezone(timezone.utc) if pub.tzinfo is not None else pub.replace(tzinfo=timezone.utc)
                    age_sec = (now_utc - pub_utc).total_seconds()
                    if age_sec > 7200.0 or age_sec < -600.0:
                        continue
                    if sent_this_cycle >= 2:
                        continue

                    msg = format_critical_news_telegram_alert(item)
                    if self.alert_cooldown.should_send(f"intel:{item.item_id}", cooldown_seconds=86400):
                        await self.telegram.send_message(msg, category="intel_critical")
                        sent_this_cycle += 1

                if dirty:
                    self.repo.save_learning_state(
                        "intel_sent_alert_ids_v1",
                        json.dumps(sent_keys[-400:], ensure_ascii=False),
                        now_utc.isoformat(),
                    )
                first_cycle = False
                had_saved_history = True
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.debug("Intel shield loop retry: %s", exc)
                await asyncio.sleep(120)

    async def run_manual_sniper_scan_once(
        self,
        prefer_live: bool = True,
        dispatch_telegram: bool = True,
        paper_only: bool = False,
    ) -> List[Dict[str, object]]:
        """Read-only M1/M3/M5 Manual Scalp Sniper (separate from Auto-Bot; A+ gated)."""
        if not prefer_live:
            return []
        symbols = self.hot_money.get_active_universe(self.config.env.sniper_symbol_list)[:40]
        return await self.sniper_v8.scan(symbols,dispatch_telegram,paper_only)

    # v8.0 baseline retained exclusively for regression tests.
    async def _run_manual_sniper_scan_impl(
        self,
        prefer_live: bool = True,
        dispatch_telegram: bool = True,
        paper_only: bool = False,
    ) -> List[Dict[str, object]]:
        if not prefer_live:
            return []
        from binhphap.sniper.detector import blocked_directions
        try:
            from binhphap.sniper import (  # type: ignore[import-not-found]
                detect_sniper_setups,
                evaluate_a_plus_sniper_wave,
                format_sniper_telegram_message,
            )
        except ImportError:
            return []

        primary_ex = (
            "mexc"
            if "mexc" in self.hub.active_exchanges
            else ("bybit" if "bybit" in self.hub.active_exchanges else (self.hub.active_exchanges[0] if self.hub.active_exchanges else "bybit"))
        )
        symbols = self.hot_money.get_active_universe(self.config.env.sniper_symbol_list)[:40]
        total_syms = len(symbols)
        sem = asyncio.Semaphore(4)

        # Fetch BTC/USDT M1 once per scan wave for Setup #7 (BTC Leader -> Alt Laggard), reusing it for BTC/USDT itself
        btc_candles_m1: List[Candle] = []
        btc_is_synth = False
        try:
            btc_candles_m1, btc_is_synth = await self.hub.fetch_ohlcv(
                primary_ex, "BTC/USDT", "1m", limit=600, prefer_live=prefer_live
            )
        except Exception:
            btc_candles_m1 = []

        if btc_is_synth:
            return []
        resolved_outcomes_count = 0
        unavailable = set()

        async def _scan_one(sym_idx: int, sym: str):
            nonlocal resolved_outcomes_count
            async with sem:
                if sym.upper() == "BTC/USDT" and btc_candles_m1:
                    candles_m1, is_synth = btc_candles_m1, btc_is_synth
                else:
                    candles_m1, is_synth = await self.hub.fetch_ohlcv(
                        primary_ex, sym, "1m", limit=600, prefer_live=prefer_live
                    )
                if not candles_m1 or is_synth:
                    unavailable.add(sym.upper())
                    return []

                # Auto-grade previous Sniper signals against real subsequent M1 bars & persist PERMANENTLY to SQLite
                newly_resolved = [] if paper_only else self.sniper_tracker.evaluate_with_candles(sym, candles_m1, exchange=primary_ex)
                for res_out in newly_resolved:
                    if float(res_out.confluence_score or 0.0) >= 70.0 and str(res_out.grade or "").upper() != "REJECTED":
                        self.repo.save_permanent_outcome(res_out.model_dump(mode="json"))
                    if self.repo.update_sniper_signal_outcome(
                        signal_id=res_out.signal_id,
                        outcome_status=res_out.status,
                        realized_r=res_out.realized_r,
                        resolved_at=res_out.resolved_at.isoformat() if res_out.resolved_at else None,
                    ):
                        resolved_outcomes_count += 1

                # Extract cached MEXC reference price, OBI, spot-perp basis, funding & live WS liquidations (0 extra REST calls)
                mexc_ref: Optional[float] = None
                spot_px: Optional[float] = None
                perp_px: Optional[float] = None
                funding_8h: Optional[float] = None
                next_funding_time: Optional[datetime] = None
                funding_interval_hours: Optional[int] = None
                obi = 0.0
                for v in self.latest_snapshots.get(sym, []):
                    if v.is_synthetic:
                        continue
                    if v.exchange == "mexc" and v.ticker.last_price > 0.0:
                        mexc_ref = v.ticker.last_price
                    if v.market_type.value == "spot" and v.ticker.last_price > 0.0 and spot_px is None:
                        spot_px = v.ticker.last_price
                    if v.market_type.value == "futures" and v.ticker.last_price > 0.0:
                        if perp_px is None:
                            perp_px = v.ticker.last_price
                        if v.funding is not None and v.exchange == primary_ex:
                            funding_interval_hours = v.funding.interval_hours
                            next_funding_time = v.funding.next_funding_time
                            funding_8h = v.funding.funding_rate * 8.0 / funding_interval_hours
                    if v.exchange == primary_ex and v.market_type.value == "futures":
                        obi = compute_orderbook_imbalance(v.orderbook)

                live_t = self.realtime_stream.get_live_ticker(sym, max_age_seconds=15.0)
                if live_t is not None:
                    if live_t.funding_rate_8h is not None and funding_8h is None:
                        funding_8h = live_t.funding_rate_8h
                    if perp_px is None and live_t.last_price > 0.0:
                        perp_px = live_t.last_price

                basis_bps: Optional[float] = None
                if spot_px and perp_px and spot_px > 0.0:
                    basis_bps = round(((perp_px - spot_px) / spot_px) * 10000.0, 2)

                liquidation_by_side = {
                    side: self.realtime_stream.get_aligned_liquidation_burst_for_sniper(sym, side, window_seconds=60)
                    for side in ("LONG", "SHORT")
                }
                liq_burst = max(liquidation_by_side.values())
                cvd_snap = self.realtime_stream.get_cvd_snapshot(sym)
                of_snap = self.realtime_stream.get_orderflow_snapshot(sym, limit_symbol=4, limit_global=4)
                orderflow_history = self.repo.get_orderflow_window_context(sym)
                orderflow_history["whale_threshold_usd"] = float(of_snap.get("whale_threshold_usd") or 15_000.0)
                # Fresh contractSize-normalized deep L2 clustered walls (depth=100, ±0.65%) + Anti-Spoof pull guard for #14 WHALE_WALL_BOUNCE!
                l2_live = await self._fetch_fresh_l2_summary(
                    sym, exchange=primary_ex, ttl_seconds=8.0, depth=100, timeout=1.8
                )
                ob_walls: Optional[Dict[str, float]] = None
                bw = l2_live.get("bid_wall")
                aw = l2_live.get("ask_wall")
                if isinstance(bw, dict) and isinstance(aw, dict):
                    if abs(float(l2_live.get("obi") or 0.0)) > 0.0:
                        obi = float(l2_live["obi"])
                    bid_pulled = bool(l2_live.get("bid_spoof_pulled", False))
                    ask_pulled = bool(l2_live.get("ask_spoof_pulled", False))
                    ob_walls = {
                        "bid_wall_price": float(bw.get("price") or 0.0),
                        "bid_wall_usd": 0.0 if bid_pulled else float(bw.get("usd") or 0.0),
                        "bid_avg_usd": float(l2_live.get("bid_avg_usd") or 0.0),
                        "ask_wall_price": float(aw.get("price") or 0.0),
                        "ask_wall_usd": 0.0 if ask_pulled else float(aw.get("usd") or 0.0),
                        "ask_avg_usd": float(l2_live.get("ask_avg_usd") or 0.0),
                        "bid_wall_age_sec": float(bw.get("age_sec") or 0.0),
                        "ask_wall_age_sec": float(aw.get("age_sec") or 0.0),
                        "whale_net_60s_usd": float(of_snap.get("whale_net_60s_usd", 0.0) or 0.0),
                    }
                news_dec = self.intel_shield.evaluate_trade_safety(sym, "LONG")
                oi_d5 = self._oi_delta_cache.get(sym.upper())
                pdh_pdl = self._pdh_pdl_cache.get(sym.upper())
                pdh_v = pdh_pdl[0] if pdh_pdl else None
                pdl_v = pdh_pdl[1] if pdh_pdl else None
                phase_context: Dict[str, str] = {}
                hour = datetime.now(timezone.utc).replace(minute=0, second=0, microsecond=0)
                cache_key = (primary_ex, sym, prefer_live, is_synth)
                hourly = self._sniper_h1.get(cache_key, [])
                if not hourly or hourly[-1].timestamp.timestamp() + 3600 != hour.timestamp():
                    hourly = []
                    try:
                        bars, synthetic = await self.hub.fetch_ohlcv(
                            primary_ex, sym, "1h", limit=120, prefer_live=prefer_live
                        )
                        if synthetic == is_synth:
                            hourly = closed_candles(bars, "1h", hour)
                            if hourly:
                                self._sniper_h1[cache_key] = hourly
                    except Exception as exc:
                        logger.debug("Sniper H1 unavailable for %s: %s", sym, exc)
                venue = self.config.exchanges.exchanges.get(primary_ex)
                watch_key = "counter:v8.0:" + json.dumps(cache_key)
                watch = self._counter_watches.get(cache_key)
                if watch is None:
                    try:
                        watch = CounterWatch(self.repo.load_learning_state(watch_key))
                        self._counter_watches[cache_key] = watch
                    except Exception:
                        logger.exception("Cannot restore counter watch for %s", sym)
                previous_bar = watch.last if watch else None
                found = detect_sniper_setups(
                    counter_watch=watch,
                    candles_h1=hourly, strategies=self.config.strategies, phase_context=phase_context,
                    taker_fee=venue.futures_taker_fee if venue else 0.0005,
                    symbol=sym,
                    candles_m1=candles_m1,
                    btc_context=self.latest_btc_context,
                    obi=obi,
                    mexc_ref_price=mexc_ref,
                    account_equity_usd=self.risk.state.equity_usd,
                    news_decision=news_dec,
                    orderflow_history=orderflow_history,
                    spot_perp_basis_bps=basis_bps,
                    funding_rate_8h=funding_8h,
                    liquidation_by_side=liquidation_by_side,
                    hit_rate_tracker=self.sniper_tracker,
                    btc_candles_m1=btc_candles_m1 if btc_candles_m1 else None,
                    cvd_snapshot=cvd_snap,
                    oi_delta_5m_pct=oi_d5,
                    pdh_price=pdh_v,
                    pdl_price=pdl_v,
                    orderbook_walls=ob_walls,
                    fast_scalp_profile=True,
                    next_funding_time=next_funding_time,
                    funding_interval_hours=funding_interval_hours,
                )
                if watch and watch.last != previous_bar and (watch.active or watch.result):
                    try:
                        self.repo.save_learning_state(watch_key, watch.dump(), datetime.now(timezone.utc).isoformat())
                    except Exception:
                        logger.exception("Cannot persist counter watch for %s", sym)
                found = [sig.model_copy(update={"exchange": primary_ex}) for sig in found]

                if paper_only:
                    return found

                # Stream live per-symbol multi-timeframe explainable decision telemetry (in-RAM only, 0 DB bloat)
                best_sig = found[0] if found else None
                best_score = float(getattr(best_sig, "confluence_score", 0.0)) if best_sig is not None else 0.0
                best_setup = str(getattr(best_sig, "setup_name", "")) if best_sig is not None else ""
                best_tf = str(getattr(best_sig, "timeframe", "5m")).lower() if best_sig is not None else "5m"
                best_side = str(getattr(best_sig, "side", "")).upper() if best_sig is not None else ""
                best_entry = (
                    round((float(best_sig.entry_low) + float(best_sig.entry_high)) / 2.0, 8)
                    if best_sig is not None
                    else 0.0
                )
                best_sl = float(getattr(best_sig, "stop_loss", 0.0)) if best_sig is not None else 0.0
                best_tp = float(getattr(best_sig, "tp1", 0.0)) if best_sig is not None else 0.0
                last_px = candles_m1[-1].close

                # Keep news context visible while explaining every coin's entry / watch / skip decision.
                recent_ranges = [
                    (c.high - c.low) / max(1e-9, c.close)
                    for c in candles_m1[-15:]
                    if c.close > 0.0
                ]
                avg_m1_range_pct = (sum(recent_ranges) / len(recent_ranges) * 100.0) if recent_ranges else 0.0

                why_reasons: List[str] = []
                missing_reasons: List[str] = []
                if best_sig is not None:
                    why_reasons.extend(list(best_sig.passed_gates or []))
                    why_reasons.extend(list(best_sig.reasons or []))
                    missing_reasons.extend(list(best_sig.failed_gates or []))
                    if best_score >= 90.0 and getattr(best_sig, "grade", "") == "S":
                        decision_action = "CHỜ XÁC NHẬN ENTRY"
                    elif best_score >= 80.0:
                        decision_action = "CHỜ XÁC NHẬN ENTRY"
                    elif best_score >= 70.0:
                        decision_action = "CHỜ XÁC NHẬN ENTRY"
                        missing_reasons.append("Đạt ngưỡng A 70đ · Chờ kiểm tra giá vào và sổ lệnh")
                    elif best_score >= 62.0:
                        decision_action = "QUAN SÁT"
                        missing_reasons.append(
                            f"Điểm hội tụ mới đạt {best_score:.0f}/100đ — chờ thêm xác nhận OBI / thanh lý / sóng BTC"
                        )
                    else:
                        decision_action = "KHÔNG ĐẶT"
                        missing_reasons.append(f"Điểm hội tụ dưới ngưỡng 70 ({best_score:.0f}/100đ)")
                else:
                    decision_action = "KHÔNG ĐẶT"
                    if avg_m1_range_pct < 0.06:
                        missing_reasons.append(
                            f"Thị trường quá phẳng (biên độ M1 chỉ {avg_m1_range_pct:.2f}% < 0.06%) -> Dễ bị phí/spread ăn mòn"
                        )
                    elif self.latest_btc_context.shock_state in ("dump_shock", "pump_shock"):
                        missing_reasons.append(
                            f"BTC đang giật sốc ({self.latest_btc_context.shock_state}) -> Khóa chống bắt dao rơi"
                        )
                    else:
                        cvd_u = float(cvd_snap.get("cvd_60s_usd", 0.0) or 0.0)
                        missing_reasons.append(
                            f"Đã soi 16 trường phái Quant + News Reaction M1 (Cấu trúc · Thanh khoản · Dòng tiền · Liên sàn): chưa có điểm vào (OBI {obi:+.2f} · CVD {cvd_u / 1000.0:+.0f}K)"
                        )
                    if abs(obi) >= 0.25 or liq_burst >= 500_000.0 or abs(float(cvd_snap.get("cvd_60s_usd", 0.0) or 0.0)) >= 40_000.0:
                        decision_action = "QUAN SÁT"
                        why_reasons.append(
                            f"Dòng tiền đang dồn mạnh (OBI {obi:+.2f}, CVD {float(cvd_snap.get('cvd_60s_usd', 0.0) or 0.0) / 1000.0:+.0f}K, Cháy 60s ${liq_burst:,.0f}) — rình nến đóng"
                        )

                def _window_bias(lookback_m1: int) -> str:
                    if len(candles_m1) < 2:
                        return "NGANG"
                    ref_idx = max(0, len(candles_m1) - 1 - lookback_m1)
                    ref_px = candles_m1[ref_idx].open
                    if ref_px <= 0.0:
                        return "NGANG"
                    chg_pct = ((last_px - ref_px) / ref_px) * 100.0
                    if chg_pct >= 0.12:
                        return "TĂNG"
                    if chg_pct <= -0.12:
                        return "GIẢM"
                    return "NGANG"

                tf_bias = {
                    "15m": _window_bias(45),
                    "5m": _window_bias(15),
                    "3m": _window_bias(9),
                    "1m": _window_bias(3),
                }
                short_reason = (
                    why_reasons[0]
                    if decision_action == "CHỜ XÁC NHẬN ENTRY" and why_reasons
                    else (missing_reasons[0] if missing_reasons else "Chưa đạt chuẩn A+")
                )
                scan_item: Dict[str, object] = {
                    "type": "sniper_scan_progress",
                    "timestamp": datetime.now(timezone.utc).isoformat(),
                    "index": sym_idx,
                    "total": total_syms,
                    "symbol": sym,
                    "exchange": primary_ex,
                    "price": last_px,
                    "obi": round(obi, 2),
                    "cvd_60s_usd": round(float(cvd_snap.get("cvd_60s_usd", 0.0) or 0.0), 0),
                    "cvd_buy_ratio_60s": round(float(cvd_snap.get("buy_ratio_60s", 0.5) or 0.5), 3),
                    "oi_delta_5m_pct": round(oi_d5, 2) if oi_d5 is not None else None,
                    "pdh_price": pdh_v,
                    "pdl_price": pdl_v,
                    "liq_60s_usd": round(liq_burst, 0),
                    "tfs_checked": ["1h", "15m", "5m", "3m", "1m"],
                    "phase_context": phase_context,
                    "counter_watch": (watch.active or watch.result) if watch else None,
                    "counter_stats": {k: dict(v) for k, v in watch.stats.items()} if watch else {},
                    "entry_timeframes": ["1m", "3m", "5m"],
                    "tf_bias": tf_bias,
                    "candidates_found": len(found),
                    "best_score": round(best_score, 1),
                    "best_setup": best_setup,
                    "best_tf": best_tf,
                    "best_side": best_side,
                    "best_entry": best_entry,
                    "best_sl": best_sl,
                    "best_tp": best_tp,
                    "decision_action": decision_action,
                    "why_reasons": why_reasons[:6],
                    "missing_reasons": missing_reasons[:5],
                    "news_summary_vi": news_dec.summary_line_vi,
                    "ai_verdict": None,
                    "ai_note_vi": None,
                    "short_reason_vi": short_reason,
                    "status_vi": (
                        f"[{decision_action}] {sym} [M15:{tf_bias['15m']}·M5:{tf_bias['5m']}·M3:{tf_bias['3m']}·M1:{tf_bias['1m']}] · ${last_px:g} · {short_reason}"
                    ),
                }
                self.recent_sniper_scan_log = [scan_item] + [
                    x for x in self.recent_sniper_scan_log if x.get("symbol") != sym
                ][:49]
                await self.broadcast_ws(scan_item)
                return found

        async def _safe_scan(idx, sym):
            try:
                return await _scan_one(idx, sym)
            except Exception:
                unavailable.add(sym.upper())
                logger.exception("Sniper scan failed for %s", sym)
                return []

        nested_found = await asyncio.gather(
            *(_safe_scan(idx, sym) for idx, sym in enumerate(symbols, start=1))
        )
        raw_signals = [sig for chunk in nested_found for sig in chunk]

        ai_caller = self.ai._call_provider if self.ai.is_available else None
        wave = await evaluate_a_plus_sniper_wave(
            raw_signals,
            max_signals=12,
            min_confluence_score=80.0,
            btc_context=self.latest_btc_context,
            news_shield=self.intel_shield,
            hit_rate_tracker=self.sniper_tracker,
            ai_caller=ai_caller,
        )
        # Apply the same veto to Cross, manual overflow and unsent journal retries.
        candidates = wave.approved_signals + wave.rejected_signals
        blocked = blocked_directions(candidates)
        blocked.update((s.symbol.upper(), s.side) for s in candidates
                       if "DIRECTION_CONFLICT" in s.failed_gates)
        wave.approved_signals = [s for s in wave.approved_signals
                                 if (s.symbol.upper(), s.side) not in blocked]
        if self.cross_enabled and prefer_live and not btc_is_synth and not self.cross.state["position"]:
            try:
                await self._cross_enter(wave.approved_signals)
            except Exception:
                logger.exception("Cross paper entry failed")
                self.cross.reason = "Lỗi xác nhận entry giả lập"
        if paper_only:
            return []
        # Reconcile final post-AI-debate verdicts back into recent_sniper_scan_log for full explainability
        approved_by_sym = {s.symbol: s for s in wave.approved_signals}
        rejected_by_sym = {s.symbol: s for s in wave.rejected_signals}
        for row in self.recent_sniper_scan_log:
            rsym = str(row.get("symbol") or "")
            if rsym in approved_by_sym:
                sig_ok = approved_by_sym[rsym]
                row["decision_action"] = "CHỜ XÁC NHẬN ENTRY"
                row["best_score"] = round(sig_ok.confluence_score, 1)
                row["why_reasons"] = list(sig_ok.passed_gates[:6])
                row["missing_reasons"] = list(sig_ok.failed_gates[:4])
                row["ai_verdict"] = sig_ok.ai_verdict
                row["ai_note_vi"] = sig_ok.ai_note_vi
                row["news_summary_vi"] = sig_ok.news_status_vi
                row["short_reason_vi"] = f"Đạt chuẩn A+ ({sig_ok.confluence_score:.0f}đ) · {sig_ok.ai_note_vi or (sig_ok.passed_gates[0] if sig_ok.passed_gates else 'Hội tụ 6 cửa')}"
            elif rsym in rejected_by_sym:
                sig_rej = rejected_by_sym[rsym]
                rej_score = float(sig_rej.confluence_score or 0.0)
                row["decision_action"] = (
                    "CHỜ XÁC NHẬN ENTRY"
                    if sig_rej.grade == "A" and sig_rej.ai_verdict != "REJECT" and rej_score >= 70.0
                    else ("QUAN SÁT" if (sig_rej.grade == "A" and sig_rej.ai_verdict != "REJECT") else "KHÔNG ĐẶT")
                )
                if (rsym.upper(), sig_rej.side) in blocked:
                    row["decision_action"] = "QUAN SÁT"
                row["best_score"] = round(sig_rej.confluence_score, 1)
                row["why_reasons"] = list(sig_rej.passed_gates[:5])
                row["missing_reasons"] = list(sig_rej.failed_gates[:5]) or [
                    f"Đạt ngưỡng A {rej_score:.0f}/100đ · chờ kiểm tra entry" if rej_score >= 70.0
                    else f"Điểm {rej_score:.0f}/100đ chưa đủ ngưỡng 70"
                ]
                row["ai_verdict"] = sig_rej.ai_verdict
                row["ai_note_vi"] = sig_rej.ai_note_vi
                row["news_summary_vi"] = sig_rej.news_status_vi
                row["short_reason_vi"] = (
                    f"AI Chặn: {sig_rej.ai_note_vi}"
                    if sig_rej.ai_verdict == "REJECT"
                    else row["missing_reasons"][0]
                )
        self.last_sniper_scan = datetime.now(timezone.utc)
        self.last_sniper_abstention_vi = wave.abstention_summary_vi
        serialized: List[Dict[str, object]] = []
        sniper_chat = self.config.env.resolved_sniper_chat_id
        approved_ids: Set[str] = {s.signal_id for s in wave.approved_signals}

        def _serialize_sniper(sig_obj: object, is_a_plus: bool, sent_tg: bool) -> Dict[str, object]:
            preview = format_sniper_telegram_message(sig_obj)
            d = sig_obj.model_dump(mode="json") if hasattr(sig_obj, "model_dump") else dict(sig_obj)
            now_utc = datetime.now(timezone.utc)
            raw_created = str(d.get("created_at") or "").strip()
            d["candle_time"] = raw_created or now_utc.isoformat()
            # Guard against BIOS/Windows clock skew vs exchange candle timestamp so 5-day retention NEVER deletes live signals!
            use_now = True
            if raw_created:
                try:
                    c_dt = datetime.fromisoformat(raw_created.replace("Z", "+00:00"))
                    if c_dt.tzinfo is None:
                        c_dt = c_dt.replace(tzinfo=timezone.utc)
                    if abs((now_utc - c_dt).total_seconds()) <= 900.0:
                        use_now = False
                        d["created_at"] = c_dt.isoformat()
                except Exception:
                    use_now = True
            if use_now:
                d["created_at"] = now_utc.isoformat()
            e_lo = float(d.get("entry_low") or 0.0)
            e_hi = float(d.get("entry_high") or 0.0)
            d["entry_price"] = round((e_lo + e_hi) / 2.0, 8) if (e_lo > 0 and e_hi > 0) else (e_lo or e_hi)
            d["is_a_plus"] = is_a_plus
            d["telegram_sent"] = sent_tg
            d["telegram_preview"] = preview
            tr_out = self.sniper_tracker.get_outcome(str(d.get("signal_id") or ""))
            d["outcome_status"] = tr_out.status if tr_out is not None else str(d.get("outcome_status") or "PENDING")
            if tr_out is not None and tr_out.realized_r is not None:
                d["realized_r"] = tr_out.realized_r
            return d

        # 100% 1-to-1 Parity: EVERY actionable non-rejected >= 70pt signal is persisted AND sent to Telegram
        # (NO 6/hour choke cap, NO 2-per-wave limit, NO burning cooldown before delivery succeeds).
        # Duplicate spam is prevented strictly by canonical 5m `(symbol, setup_name, side)` card + persistent `telegram_sent`.
        # Trial the manual Sniper at 70 points regardless of a stale higher .env value.
        # A+/CrossPaper qualification remains >=80 in the wave and simulator gates.
        min_tg_score = 70.0
        unified_candidates: List[tuple] = []
        seen_wave_ids: Set[str] = set()
        seen_wave_keys: Set[tuple] = set()

        for sig in wave.approved_signals:
            sc_val = float(getattr(sig, "confluence_score", 0.0) or 0.0)
            if sc_val < 70.0:
                continue
            wkey = (sig.symbol.upper(), str(sig.setup_name), str(sig.side).upper())
            if sig.signal_id in seen_wave_ids or wkey in seen_wave_keys:
                continue
            seen_wave_ids.add(sig.signal_id)
            seen_wave_keys.add(wkey)
            unified_candidates.append((sig, True))

        overflow_and_grade_a = sorted(
            wave.rejected_signals,
            key=lambda s: (
                1 if str(getattr(s, "grade", "")).upper() == "S" else 0,
                float(getattr(s, "confluence_score", 0.0) or 0.0),
                executable_reward(s),
            ),
            reverse=True,
        )
        for sig in overflow_and_grade_a:
            if (sig.symbol.upper(), sig.side) in blocked:
                continue
            if sig.signal_id in approved_ids or sig.signal_id in seen_wave_ids:
                continue
            sc_val = float(getattr(sig, "confluence_score", 0.0) or 0.0)
            grade_up = str(getattr(sig, "grade", "") or "").upper()
            ai_v_up = str(getattr(sig, "ai_verdict", "") or "").upper()
            if sc_val < 70.0 or grade_up == "REJECTED" or ai_v_up == "REJECT":
                continue
            wkey = (sig.symbol.upper(), str(sig.setup_name), str(sig.side).upper())
            if wkey in seen_wave_keys:
                continue
            seen_wave_ids.add(sig.signal_id)
            seen_wave_keys.add(wkey)
            is_ap = grade_up in ("S", "A+") and sc_val >= 80.0
            unified_candidates.append((sig, is_ap))

        for sig, _ in unified_candidates:
            blocked.add((sig.symbol.upper(), "SHORT" if sig.side == "LONG" else "LONG"))
        self.repo.block_conflicting_retries(blocked)
        persisted_70_new = 0
        sent_in_wave = 0
        attempted_ids_in_wave: Set[str] = set()
        for sig, is_ap in unified_candidates:
            sc_val = float(getattr(sig, "confluence_score", 0.0) or 0.0)
            # Recheck after AI and pacing, immediately before publishing a manual ticket.
            if sent_in_wave > 0:
                await asyncio.sleep(0.35)
            entry_check = await self._validate_sniper_entry(sig)
            sig = sig.model_copy(update={"cost_bps": entry_check.get("cost_bps")})
            sig_dict = _serialize_sniper(sig, is_a_plus=is_ap, sent_tg=False)
            sig_dict["entry_check"] = entry_check
            if not entry_check["allowed"]:
                sig_dict["is_a_plus"] = False
                for row in self.recent_sniper_scan_log:
                    if row.get("symbol") == sig.symbol:
                        row["decision_action"] = "CHỜ ENTRY"
                        row["short_reason_vi"] = entry_check["reason"]
                        await self.broadcast_ws(dict(row))
                continue
            canon_id = self.repo.save_sniper_signal(sig_dict, dedup_window_minutes=5)
            self.sniper_tracker.drop_duplicate(sig.signal_id, canon_id)
            if canon_id and canon_id != sig.signal_id:
                # Retry the immutable original ticket in the catch-up path below.
                continue
            self.sniper_tracker.record_signal(sig)
            persisted_70_new += 1

            effective_id = str(canon_id or sig.signal_id)
            already_sent = self.repo.is_sniper_signal_telegram_sent(effective_id)
            sent_tg = already_sent
            if dispatch_telegram and self.sniper_enabled and sc_val >= min_tg_score and not already_sent:
                attempted_ids_in_wave.add(effective_id)
                delivered = await self.telegram.send_message(
                    format_sniper_telegram_message(sig),
                    category="manual_sniper",
                    chat_id_override=sniper_chat,
                )
                if delivered:
                    sent_tg = True
                    sent_in_wave += 1
                    self.repo.mark_sniper_signal_telegram_sent(effective_id)
                    self.sniper_cooldown.record_sent(f"sniper:{sig.symbol}:{sig.setup_name}:{sig.side}")
            sig_dict["signal_id"] = effective_id
            sig_dict["telegram_sent"] = sent_tg
            for row in self.recent_sniper_scan_log:
                if row.get("symbol") == sig.symbol:
                    row["decision_action"] = "💎 S-TIER" if sig.grade == "S" else ("CHỐT A+" if is_ap else "ĐỦ CHUẨN A")
                    row["short_reason_vi"] = entry_check.get("reason", "Đã xác nhận entry")
                    await self.broadcast_ws(dict(row))
            serialized.append(sig_dict)

        if unified_candidates and not serialized:
            self.last_sniper_abstention_vi = "Không có tín hiệu mới qua kiểm tra entry và lọc trùng."

        # Fresh-unsent catch-up sweep (<= 180s old): if an earlier scan or transient Telegram hiccup
        # left a fresh >=70pt card unsent, deliver it on the next cycle without immediately hammering failed calls!
        if dispatch_telegram and self.sniper_enabled:
            now_catchup = datetime.now(timezone.utc)
            recent_cards = self.repo.list_sniper_signals(min_score=min_tg_score, limit=25, max_age_days=1)
            for card in recent_cards:
                symbol, side = str(card.get("symbol", "")).upper(), card.get("side")
                if card.get("retry_blocked") or symbol in unavailable or (symbol, side) in blocked:
                    continue
                if card.get("telegram_sent") is True:
                    continue
                if str(card.get("grade") or "").upper() == "REJECTED":
                    continue
                if str(card.get("ai_verdict") or "").upper() == "REJECT":
                    continue
                cid = str(card.get("signal_id") or "").strip()
                if not cid or cid in attempted_ids_in_wave:
                    continue
                raw_ts = str(card.get("created_at") or "").strip()
                try:
                    c_dt = datetime.fromisoformat(raw_ts.replace("Z", "+00:00"))
                    if c_dt.tzinfo is None:
                        c_dt = c_dt.replace(tzinfo=timezone.utc)
                    age_sec = (now_catchup - c_dt).total_seconds()
                except Exception:
                    continue
                if age_sec < -60.0 or age_sec > 180.0:
                    continue
                try:
                    retry_signal = SniperSignal.model_validate(card)
                except Exception:
                    continue
                if sent_in_wave > 0:
                    await asyncio.sleep(0.35)
                entry_check = await self._validate_sniper_entry(retry_signal)
                if not entry_check["allowed"]:
                    continue
                preview_txt = format_sniper_telegram_message(retry_signal)
                delivered = await self.telegram.send_message(
                    preview_txt,
                    category="manual_sniper",
                    chat_id_override=sniper_chat,
                )
                if delivered:
                    sent_in_wave += 1
                    opposite = (symbol, "SHORT" if side == "LONG" else "LONG")
                    blocked.add(opposite)
                    self.repo.mark_sniper_signal_telegram_sent(cid)
                    self.repo.block_conflicting_retries({opposite})
                    self.sniper_cooldown.record_sent(
                        f"sniper:{card.get('symbol')}:{card.get('setup_name')}:{card.get('side')}"
                    )

        sniper_days = max(1, int(self.config.env.sniper_journal_retention_days))
        if persisted_70_new > 0 or resolved_outcomes_count > 0 or sent_in_wave > 0:
            self.repo.prune_expired_sniper_signals(retention_days=sniper_days)
            self.latest_sniper_signals = self.repo.list_sniper_signals(
                min_score=70.0, limit=300, max_age_days=sniper_days
            )

        await self.broadcast_ws(
            {
                "type": "sniper_update",
                "timestamp": self.last_sniper_scan.isoformat(),
                "scanned_count": len(serialized),
                "saved_70_count": len(self.latest_sniper_signals),
                "abstention_summary_vi": self.last_sniper_abstention_vi,
                "latest_signal": serialized[0] if serialized else None,
            }
        )
        return serialized

    async def _cross_enter(self, signals):
        self.cross.reason = "Chờ tín hiệu A+"
        for signal in sorted(signals, key=lambda x: x.confluence_score, reverse=True):
            if signal.grade not in ("A+", "S") or signal.confluence_score < 80:
                continue
            if signal.exchange.lower() != "mexc":
                self.cross.reason = "Cross 50× hiện chỉ dùng hợp đồng MEXC"
                continue
            adapter = self.hub._adapters.get("mexc")
            risk_reader = getattr(adapter, "fetch_contract_risk_parameters", None)
            risk_parameters = await asyncio.wait_for(risk_reader(signal.symbol), timeout=2.0) if risk_reader else None
            if not risk_parameters:
                self.cross.reason = "Không có MMR/bậc rủi ro mới từ hợp đồng MEXC"
                continue
            funding_snapshot = await asyncio.wait_for(adapter.fetch_funding(signal.symbol), timeout=2.0)
            if not funding_snapshot or not funding_snapshot.next_funding_time:
                self.cross.reason = "Thiếu rate/lịch funding MEXC mới; bỏ qua entry giả lập"
                continue
            # Read the entry book last because the metadata calls above may take several seconds.
            result = await self._validate_sniper_entry(signal, paper=True)
            if not self.cross_enabled or self.cross.state["position"]:
                return
            if not result["allowed"]:
                self.cross.reason = result["reason"]
                continue
            self.cross.enter(signal, result["entry_vwap"], result["fee"], datetime.now(timezone.utc),
                             risk_parameters=risk_parameters, funding_snapshot=funding_snapshot)
            return

    async def _cross_loop(self):
        while True:
            try:
                position = self.cross.state["position"]
                if position:
                    adapter = self.hub._adapters[position["exchange"]]
                    book, ticker = await asyncio.wait_for(asyncio.gather(
                        adapter.fetch_orderbook(position["symbol"], MarketType.FUTURES, depth=100),
                        adapter.fetch_ticker(position["symbol"], MarketType.FUTURES),
                    ), timeout=2.5)
                    now = datetime.now(timezone.utc)
                    funding = None
                    next_funding = position.get("next_funding_time")
                    next_funding_dt = datetime.fromisoformat(next_funding) if next_funding else None
                    if next_funding_dt is not None and next_funding_dt.tzinfo is None:
                        next_funding_dt = next_funding_dt.replace(tzinfo=timezone.utc)
                    if next_funding_dt is None or next_funding_dt <= now:
                        funding = await asyncio.wait_for(adapter.fetch_funding(position["symbol"]), timeout=2.0)
                    self.cross.apply_due_funding(now, getattr(ticker, "mark_price", None),
                                                 getattr(ticker, "mark_timestamp", None), funding)
                    self.cross.update(book, now, mark_price=getattr(ticker, "mark_price", None),
                                      mark_timestamp=getattr(ticker, "mark_timestamp", None))
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                self.cross.reason = "Gián đoạn theo dõi giá thoát"
                logger.warning("Cross paper monitor: %s", type(exc).__name__)
            await asyncio.sleep(2)

    async def _manual_sniper_loop(self) -> None:
        """Minute-boundary (+2s) scanner for the manual M1/M3/M5 Sniper -> Telegram."""
        while True:
            try:
                now_ts = datetime.now(timezone.utc).timestamp()
                wait_sec = (60.0 - (now_ts % 60.0)) + 2.0
                await asyncio.sleep(max(2.0, min(62.0, wait_sec)))
                if not self.sniper_enabled:
                    if self.cross_enabled and not self.cross.state["position"]:
                        await self.run_manual_sniper_scan_once(prefer_live=True, dispatch_telegram=False, paper_only=True)
                    continue
                await self.run_manual_sniper_scan_once(prefer_live=True, dispatch_telegram=True)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.debug("Manual sniper loop retry: %s", exc)
                await asyncio.sleep(15.0)

    def _build_ai_pulse_snapshot(self) -> Dict[str, object]:
        """Assemble a compact, 100%-real in-RAM market snapshot for the 10-minute AI Tactical Pulse."""
        btc_dec = self.intel_shield.evaluate_trade_safety("BTC/USDT", "LONG")
        ranked_scans = sorted(
            self.recent_sniper_scan_log[:24],
            key=lambda x: (
                float(x.get("best_score", 0.0) or 0.0),
                abs(float(x.get("obi", 0.0) or 0.0)),
            ),
            reverse=True,
        )
        top_arb = [
            {
                "symbol": opp.symbol,
                "net_apr_pct": round(opp.net_apr_pct, 2),
                "tier": opp.tier.value,
            }
            for opp in self.latest_opportunities[:3]
        ]
        return {
            "btc_price": round(self.latest_btc_context.btc_price, 2),
            "btc_z_score": round(self.latest_btc_context.btc_15m_zscore, 3),
            "dvol": self.latest_btc_context.deribit_dvol,
            "cb_premium_bps": self.latest_btc_context.coinbase_premium_bps,
            "liq_60s_usd": round(self.realtime_stream.status().global_60s_liq_usd, 0),
            "news_allow_trade": btc_dec.allow_trade,
            "news_reason_vi": btc_dec.summary_line_vi,
            "scanned_count": len(self.recent_sniper_scan_log),
            "configured_symbol_count": len(self.hot_money.get_active_universe(self.config.env.sniper_symbol_list)),
            "top_candidates": ranked_scans[:6],
            "top_arb": top_arb,
        }

    async def run_ai_market_pulse_once(self) -> Dict[str, object]:
        """Run 1 proactive AI tactical market pulse (advisory only, in-RAM only, 0 DB bloat)."""
        if self._ai_pulse_lock is None:
            self._ai_pulse_lock = asyncio.Lock()
        async with self._ai_pulse_lock:
            snap = self._build_ai_pulse_snapshot()
            result = await self.ai.run_tactical_market_pulse(snap)
            now = datetime.now(timezone.utc)
            raw_interval = int(self.config.env.ai_market_pulse_interval_seconds)
            interval = max(120, raw_interval) if raw_interval > 0 else 0
            payload: Dict[str, object] = {
                **result,
                "checked_at": now.isoformat(),
                "next_check_at": (now + timedelta(seconds=interval)).isoformat() if interval > 0 else None,
                "interval_seconds": interval,
                "ai_available": self.ai.is_available,
            }
            self.latest_ai_pulse = payload
            await self.broadcast_ws({"type": "ai_pulse_update", "pulse": payload})
            return payload

    async def _ai_market_pulse_loop(self) -> None:
        """Proactive AI tactical market briefing every 10 minutes (configurable via AI_MARKET_PULSE_INTERVAL_SECONDS)."""
        try:
            await asyncio.sleep(25.0)
        except asyncio.CancelledError:
            raise
        while True:
            try:
                raw_interval = int(self.config.env.ai_market_pulse_interval_seconds)
                if raw_interval <= 0:
                    await asyncio.sleep(60.0)
                    continue
                await self.run_ai_market_pulse_once()
                await asyncio.sleep(max(120, raw_interval))
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.debug("AI market pulse loop retry: %s", exc)
                await asyncio.sleep(120.0)

    def _record_open_interest_sample(self, symbol: str, oi_val: float, now_ts: float) -> Optional[float]:
        """Store rolling 20-minute OI sample in RAM and compute 5-minute % delta."""
        if oi_val <= 0.0:
            return None
        sym = symbol.upper()
        dq = self._oi_history.get(sym)
        if dq is None:
            dq = deque(maxlen=32)
            self._oi_history[sym] = dq
        dq.append((now_ts, oi_val))
        cutoff = now_ts - 1260.0
        while dq and dq[0][0] < cutoff:
            dq.popleft()
        # Pick oldest sample within [4m..10m] window, else earliest available sample >= 60s old
        target_ts = now_ts - 300.0
        ref_val: Optional[float] = None
        best_diff = 1e9
        for t, v in dq:
            age = now_ts - t
            if age < 60.0:
                continue
            diff = abs(t - target_ts)
            if diff < best_diff:
                best_diff = diff
                ref_val = v
        if ref_val is None or ref_val <= 0.0:
            return None
        delta_pct = round(((oi_val - ref_val) / ref_val) * 100.0, 3)
        self._oi_delta_cache[sym] = delta_pct
        return delta_pct

    async def _oi_and_levels_loop(self) -> None:
        """Lightweight free background fetcher for Binance Public Open Interest (90s) -> ΔOI 5m (0 DB bloat)."""
        try:
            await asyncio.sleep(10.0)
        except asyncio.CancelledError:
            raise
        sem = asyncio.Semaphore(4)
        while True:
            try:
                syms = self.hot_money.get_active_universe(self.config.env.sniper_symbol_list)[:40]
                now_ts = datetime.now(timezone.utc).timestamp()
                async with httpx.AsyncClient(timeout=httpx.Timeout(3.5)) as client:
                    async def _fetch_one(sym: str) -> None:
                        raw_sym = sym.replace("/", "").upper()
                        async with sem:
                            try:
                                resp = await client.get(
                                    "https://fapi.binance.com/fapi/v1/openInterest",
                                    params={"symbol": raw_sym},
                                )
                                if resp.status_code == 200:
                                    val = float(resp.json().get("openInterest") or 0.0)
                                    if val > 0.0:
                                        self._record_open_interest_sample(sym, val, now_ts)
                            except Exception:
                                return

                    await asyncio.gather(*(_fetch_one(s) for s in syms), return_exceptions=True)
                await asyncio.sleep(90.0)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.debug("OI background loop retry: %s", exc)
                await asyncio.sleep(90.0)

    async def broadcast_ws(self, message: Dict[str, object]) -> None:
        if not self._ws_clients:
            return
        dead: List[WebSocket] = []
        for ws in list(self._ws_clients):
            try:
                await ws.send_json(message)
            except Exception:
                dead.append(ws)
        for ws in dead:
            self._ws_clients.discard(ws)

    # --- Telegram Remote Commands ---
    async def _cmd_status(self) -> str:
        st = self.risk.state
        rt = self.realtime_stream.status()
        news = self.intel_shield.evaluate_trade_safety("BTC/USDT", "LONG")
        data_label = (
            "LIVE OFFLINE"
            if self.hub.live_feed_offline
            else ("SIMULATED" if self.radar_using_synthetic else "LIVE")
        )
        ai_txt = (
            f"{self.config.env.ai_provider.upper()} ({len(self.ai.get_key_pool_status())} keys)"
            if self.ai.is_available
            else "TẮT"
        )
        return (
            f"📡 TRADE PRO MAX STATUS\n"
            f"Mode: {self.router.mode.value.upper()} | Paused: {st.paused} | KillSwitch: {st.kill_switch_active}\n"
            f"Sniper ≥{self.config.env.sniper_telegram_min_score:g}đ: {'ON' if self.sniper_enabled else 'OFF'} (đã gửi {self.sniper_cooldown.sent_last_hour()} tin/1h) | AI: {ai_txt}\n"
            f"Equity: ${st.equity_usd:,.2f} | Daily PnL: ${st.daily_pnl_usd:+,.2f} ({st.daily_loss_pct:.2f}% loss) | HWM: {st.drawdown_tier.upper()}\n"
            f"Open Positions: {st.open_positions_count} | Exposure: ${st.total_exposure_usd:,.2f}\n"
            f"WS Live: {'OK' if rt.connected_ticker else 'RECONNECT'} ({rt.ticker_exchange}) | Cháy 60s: ${rt.global_60s_liq_usd:,.0f}\n"
            f"Tin tức: {news.summary_line_vi}\n"
            f"Radar Opps: {len(self.latest_opportunities)} | Data: {data_label}"
        )

    async def _cmd_scan(self) -> str:
        signals = await self.run_manual_sniper_scan_once(prefer_live=True, dispatch_telegram=False)
        if signals:
            lines = [f"🏆 PHÁT HIỆN {len(signals)} KÈO SNIPER:"]
            for s in signals[:4]:
                prev = str(s.get("telegram_preview") or "")
                if prev:
                    lines.append(prev)

            if len(signals) > 4:
                extra_syms = ", ".join(f"{s.get('symbol')} ({int(round(float(s.get('confluence_score') or 0)))}đ)" for s in signals[4:])
                lines.append(f"➕ Còn {len(signals) - 4} kèo khác trong bảng điều khiển: {extra_syms}")
            return "\n\n".join(lines)
        watch_rows = [r for r in self.recent_sniper_scan_log if r.get("decision_action") == "QUAN SÁT"][:4]
        lines = [
            f"🔍 Đã quét xong {len(self.recent_sniper_scan_log)} cặp (19 setup M1/M3/M5):",
            self.last_sniper_abstention_vi,
        ]
        if watch_rows:
            lines.append("\n👀 Top cặp đang QUAN SÁT gần đạt A+:")
            for r in watch_rows:
                lines.append(f"• {r['symbol']} (${float(r.get('price', 0)):g}) — {r.get('short_reason_vi', '')}")
        lines.append("\nGõ /why BTC hoặc /watch để xem chi tiết lý do!")
        return "\n".join(lines)

    async def _cmd_watch(self) -> str:
        if not self.recent_sniper_scan_log:
            await self.run_manual_sniper_scan_once(prefer_live=True, dispatch_telegram=False)
        rows = self.recent_sniper_scan_log
        if not rows:
            count = len(self.hot_money.get_active_universe(self.config.env.sniper_symbol_list))
            return f"Chưa có dữ liệu quét. Gõ /scan để AI soi ngay {count} cặp!"
        watch = [r for r in rows if r.get("decision_action") in ("CHỐT A+", "QUAN SÁT")]
        target = watch[:6] if watch else rows[:6]
        lines = ["👀 SỔ GIẢI TRÌNH QUAN SÁT (VÌ SAO CHƯA VÀO):"]
        for r in target:
            act = r.get("decision_action", "KHÔNG ĐẶT")
            sc = float(r.get("best_score") or 0.0)
            sc_txt = f" ({sc:.0f}đ)" if sc > 0 else ""
            tfb = r.get("tf_bias") or {}
            lines.append(
                f"• {r['symbol']} [{act}{sc_txt}] ${float(r.get('price', 0)):g} "
                f"[M15:{tfb.get('15m', '-')}/M5:{tfb.get('5m', '-')}/M1:{tfb.get('1m', '-')}]\n"
                f"  ↳ {r.get('short_reason_vi', 'Chưa đủ chuẩn A+')}"
            )
        lines.append("\nGõ /why <COIN> (vd: /why SOL) để xem đầy đủ 6 cửa ải!")
        return "\n".join(lines)

    async def _cmd_pulse(self) -> str:
        if not self.recent_sniper_scan_log:
            await self.run_manual_sniper_scan_once(prefer_live=True, dispatch_telegram=False)
        pulse = await self.run_ai_market_pulse_once()
        src_lbl = (
            f"AI {str(pulse.get('provider') or self.config.env.ai_provider).upper()}"
            if pulse.get("source") == "ai_llm"
            else "QUANT LOCAL"
        )
        lines = [
            f"🤖 AI CHECK THỊ TRƯỜNG ({src_lbl})",
            f"• Thế trận: {pulse.get('stance', 'ĐỨNG NGOÀI')}",
            f"• Nhận định: {pulse.get('summary_vi', '')}",
        ]
        watch = pulse.get("watch_symbols") or []
        if isinstance(watch, list) and watch:
            lines.append("\n🎯 Top cặp đáng canh:")
            for w in watch[:3]:
                if isinstance(w, dict):
                    lines.append(
                        f"• {w.get('symbol', '')} [{w.get('bias', 'THEO DÕI')}] — {w.get('trigger_vi', '')}"
                    )
        if pulse.get("risk_note_vi"):
            lines.append(f"\n🛡️ Lưu ý: {pulse['risk_note_vi']}")
        return "\n".join(lines)

    async def _cmd_why(self, args: List[str]) -> str:
        if not self.recent_sniper_scan_log:
            await self.run_manual_sniper_scan_once(prefer_live=True, dispatch_telegram=False)
        query = (args[0].upper().strip() if args else "BTC").replace("/USDT", "")
        target_sym = f"{query}/USDT"
        matched = next(
            (r for r in self.recent_sniper_scan_log if str(r.get("symbol", "")).upper() == target_sym),
            None,
        )
        if matched is None:
            avail = ", ".join(str(r.get("symbol", "")).replace("/USDT", "") for r in self.recent_sniper_scan_log[:12])
            return f"Chưa thấy {target_sym} trong danh sách vừa quét.\nThử: /why BTC (đang canh: {avail})"
        tfb = matched.get("tf_bias") or {}
        lines = [
            f"🧠 GIẢI TRÌNH AI — {target_sym}",
            f"• Kết luận: {matched.get('decision_action', 'KHÔNG ĐẶT')} (Điểm {float(matched.get('best_score') or 0):.0f}/100đ)",
            f"• Giá: ${float(matched.get('price', 0)):g} | OBI: {float(matched.get('obi') or 0):+.2f} | Cháy 60s: ${float(matched.get('liq_60s_usd') or 0):,.0f}",
            f"• Sóng: M15 {tfb.get('15m', '-')} · M5 {tfb.get('5m', '-')} · M3 {tfb.get('3m', '-')} · M1 {tfb.get('1m', '-')}",
            f"• Tin tức: {matched.get('news_summary_vi', 'Sạch')}",
        ]
        whys = matched.get("why_reasons") or []
        miss = matched.get("missing_reasons") or []
        if whys:
            lines.append("✅ Điểm đã đạt:")
            for w in list(whys)[:4]:
                lines.append(f"  - {w}")
        if miss:
            lines.append("❌ Lý do chưa/không đặt lệnh:")
            for m in list(miss)[:4]:
                lines.append(f"  - {m}")
        if matched.get("ai_verdict"):
            lines.append(f"🤖 AI Bull vs Bear ({matched['ai_verdict']}): {matched.get('ai_note_vi') or ''}")
        if not args:
            lines.append("\n💡 Mẹo: gõ /why SOL hoặc /why ETH để soi cặp khác.")
        return "\n".join(lines)

    async def _cmd_news(self) -> str:
        ai_caller = self.ai._call_provider if self.ai.is_available else None
        snap, _ = await self.intel_shield.refresh(ai_caller=ai_caller)
        dec = self.intel_shield.evaluate_trade_safety("BTC/USDT", "LONG")
        lines = [
            "📰 LÁ CHẮN TIN TỨC & LỊCH MỸ (PRODUCTION)",
            f"• Trạng thái: {dec.summary_line_vi}",
            f"• Nguồn sống: {', '.join(snap.sources_ok) or 'Đang kết nối'}",
        ]
        if snap.critical_alerts:
            lines.append("\n🚨 Tin nóng mức cao gần nhất:")
            for n in snap.critical_alerts[:3]:
                lines.append(f"• [{n.category} {n.severity_score:.0f}/10] {n.ai_summary_vi or n.title[:90]}")
        else:
            lines.append("• Không có tin Hack / Delist / Bão vĩ mô nguy hiểm.")
        if snap.macro_events:
            lines.append("\n📅 Lịch tin đỏ USD sắp tới:")
            for ev in snap.macro_events[:3]:
                vn_t = (ev.event_time_utc + timedelta(hours=7)).strftime("%d/%m %H:%M VN")
                lines.append(f"• {vn_t}: {ev.title}")
        return "\n".join(lines)

    async def _cmd_score(self) -> str:
        lines = ["📊 SNIPER SCORECARD · v10.1 · Mô phỏng"]
        for w in self.sniper_v8.dashboard()["wallets"]:
            n = sum(row["n"] for row in w["coins"])
            wins = sum(row["wins"] for row in w["coins"])
            lines.append(f"{w['wallet']} · {wins}/{n} thắng · Vốn {w['equity']:.2f} · Ròng {w['net']:+.2f} USDT")
        return "\n".join(lines)

    async def _cmd_legacy_report(self) -> str:
        rep = self.repo.build_permanent_winrate_report(days=None)
        ov = rep.get("overall") or {}
        tiers = rep.get("active_by_tier") or rep.get("by_tier") or {}
        ap = tiers.get("A_PLUS") or {}
        st = tiers.get("S_TIER") or {}
        a70 = tiers.get("A_70_79") or {}
        active_version = next(
            (
                row for row in (rep.get("by_version") or [])
                if row.get("strategy_version") == rep.get("active_strategy_version")
            ),
            {},
        )
        ev_n = int(ov.get("evaluated") or 0)
        unfilled_n = int(ov.get("unfilled") or 0)
        uf_txt = f" · Không khớp: {unfilled_n}" if unfilled_n > 0 else ""
        lines = [
            "📊 BÁO CÁO WIN-RATE VĨNH VIỄN (LƯU TRỮ v8.0)",
            f"• Tổng kèo theo dõi: {ov.get('total_tracked', 0)} (Đã chấm: {ev_n} · Đang chạy: {ov.get('pending', 0)}{uf_txt})",
            f"• Bản v8.0: {active_version.get('evaluated', 0)} kèo đã chấm · {float(active_version.get('avg_r') or 0):+.2f}R/kèo",
            f"• Win-Rate (mọi lệnh đã khớp): {float(ov.get('win_rate_pct') or 0):.1f}% ({ov.get('wins', 0)}W / {ov.get('losses', 0)}L) · Chạm TP: {float(ov.get('tp_hit_rate_pct') or 0):.1f}%",
            f"• Tổng R: {float(ov.get('total_r') or 0):+.2f}R | PF: {float(ov.get('profit_factor') or 0):.2f}",
            f"• S-Tier: {float(st.get('win_rate_pct') or 0):.0f}% ({st.get('evaluated', 0)}) | A+: {float(ap.get('win_rate_pct') or 0):.0f}% ({ap.get('evaluated', 0)})",
            f"• A (70–79đ): {float(a70.get('win_rate_pct') or 0):.0f}% ({a70.get('evaluated', 0)} kèo)",
        ]
        by_setup = [x for x in (rep.get("by_setup") or []) if int(x.get("evaluated") or 0) > 0]
        for row in by_setup[:10]:
            evo = row.get("evolution_status", "COLLECTING")
            icon = "👑" if evo == "HOT" else ("⛔" if evo == "SUSPENDED" else "✅")
            lines.append(
                f"  {icon} {row['setup_name']}: {float(row['win_rate_pct']):.0f}% "
                f"({row['evaluated']} kèo · {float(row['total_r']):+.2f}R)"
            )
        if ev_n == 0:
            lines.append("• Đang chờ đóng đủ nến thật để chấm điểm các kèo đầu tiên (dữ liệu lưu vĩnh viễn SQLite).")
        return "\n".join(lines)

    async def _cmd_cleandb(self) -> str:
        sniper_days = max(1, int(self.config.env.sniper_journal_retention_days))
        rep = self.repo.curate_and_prune_database(
            l2_retention_days=min(7, max(1, self.config.env.l2_recorder_retention_days)),
            sniper_retention_days=sniper_days,
        )
        self.latest_sniper_signals = self.repo.list_sniper_signals(
            min_score=70.0, limit=300, max_age_days=sniper_days
        )
        self._last_db_curation = rep
        return (
            "🧹 ĐÃ DỌN RÁC DATABASE (GIỮ LẠI MẪU HAY CHO AI HỌC)\n"
            f"• Đã xóa: {rep['total_deleted']} dòng rác\n"
            f"• Đang giữ: {rep['kept_telemetry_total']} mẫu học tinh túy (Live: {rep['kept_telemetry_live']})\n"
            f"• Dung lượng: {rep['size_before_kb']} KB → {rep['size_after_kb']} KB"
        )

    async def _cmd_top(self) -> str:
        if not self.latest_opportunities:
            await self.refresh_radar(prefer_live=True)
        top = self.latest_opportunities[:5]
        if not top:
            return "No arbitrage opportunities detected currently."
        lines = ["TOP 5 ARBITRAGE RADAR (TRADE PRO MAX):"]
        for idx, o in enumerate(top, 1):
            hint = " [SEMI-AUTO MEXC 0%]" if o.semi_auto_recommended else ""
            lines.append(
                f"{idx}. {o.symbol} [{o.overall_severity.value.upper()}]{hint}\n"
                f"   Long {o.long_leg.exchange} ({o.long_leg.market_type.value}) / "
                f"Short {o.short_leg.exchange} ({o.short_leg.market_type.value})\n"
                f"   Net APR: {o.net_apr_pct:.1f}% | Spread: {o.spread_pct:.2f}% | Payback: {o.payback_cycles:.1f} cyc"
            )
        return "\n".join(lines)

    async def _cmd_pnl(self) -> str:
        positions = self.paper.list_positions(open_only=False)
        realized = sum(p.realized_pnl_usd for p in positions)
        unrealized = sum(p.unrealized_pnl_usd for p in positions if p.status.value == "open")
        funding = sum(p.funding_accrued_usd for p in positions)
        fees = sum(p.total_fees_usd for p in positions)
        return (
            f"PAPER PNL SUMMARY\n"
            f"Equity: ${self.risk.state.equity_usd:,.2f}\n"
            f"Realized PnL: ${realized:+,.2f}\n"
            f"Unrealized PnL: ${unrealized:+,.2f}\n"
            f"Funding Accrued: ${funding:+,.2f}\n"
            f"Total Fees Paid: ${fees:,.2f}"
        )

    async def _cmd_pause(self) -> str:
        self.risk.set_paused(True, "Paused via Telegram /pause")
        return "Engine PAUSED. No new positions will open."

    async def _cmd_resume(self) -> str:
        if self.risk.state.kill_switch_active:
            return "Cannot resume: Kill Switch is ACTIVE. Reset on Dashboard after inspecting positions."
        self.risk.set_paused(False, "Resumed via Telegram /resume")
        return "Engine RESUMED."

    async def _cmd_closeall(self) -> str:
        self.risk.activate_kill_switch("Emergency /closeall via Telegram")
        closed = await self.close_all_positions_any("Emergency /closeall via Telegram")
        return f"KILL SWITCH ACTIVATED. Emergency closed {len(closed)} position(s)."

    async def _cmd_sniper(self, args: List[str]) -> str:
        """Independent /sniper [on|off|status] control — NEVER pauses or alters Auto-Bot."""
        sub = args[0].lower().strip() if args else "status"
        if sub == "on":
            self.sniper_enabled = True
            return (
                "MANUAL SCALP SNIPER: ON (100% doc lap voi Auto-Bot).\n"
                f"Cap quet: {len(self.config.env.sniper_symbol_list)} | Điểm ≥ {self.config.env.sniper_telegram_min_score:g} · Giãn cách {self.config.env.sniper_symbol_cooldown_seconds}s"
            )
        if sub == "off":
            self.sniper_enabled = False
            return "MANUAL SCALP SNIPER: OFF. Auto-Bot khong bi anh huong."
        return (
            f"🎯 SNIPER M1–M5 STATUS: {'ĐANG BẬT' if self.sniper_enabled else 'ĐANG TẮT'}\n"
            f"• Tin đã gửi 1h qua: {self.sniper_cooldown.sent_last_hour()} tin\n"
            f"• Auto-Bot Paused: {self.risk.state.paused} (cách ly 100%).\n"
            "• Gõ /sniper on hoặc /sniper off để bật/tắt."
        )


def create_app(
    config: Optional[AppConfig] = None,
    enable_background_tasks: bool = True,
) -> FastAPI:
    app_config = config or AppConfig.load()
    configure_logging(app_config.env.log_level, app_config.env.app_env)
    platform = TradingPlatform(app_config, enable_background_tasks=enable_background_tasks)

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncGenerator[None, None]:
        try:
            await platform.start()
            yield
        finally:
            await platform.stop()

    app = FastAPI(
        title="Trade Pro Max — Crypto Futures Smart Arbitrage & Multi-Regime Desk",
        version=__version__,
        lifespan=lifespan,
    )
    app.state.platform = platform
    auth_failures: Dict[str, Deque[float]] = {}
    auth_lockouts: Dict[str, float] = {}

    @app.middleware("http")
    async def add_security_and_cache_headers(
        request: Request,
        call_next: Callable[[Request], Awaitable[Response]],
    ) -> Response:
        # CSRF / Cross-Origin write guard: block state-changing API calls originating from foreign websites
        if request.url.path.startswith("/api/") and request.method.upper() in ("POST", "PUT", "DELETE", "PATCH"):
            origin = (request.headers.get("origin") or "").strip()
            if origin:
                from urllib.parse import urlparse

                parsed = urlparse(origin)
                req_host = (request.headers.get("host") or "").split(":", 1)[0].strip().lower()
                orig_host = (parsed.hostname or "").strip().lower()
                allowed_hosts = {"127.0.0.1", "localhost", "::1"}
                if req_host:
                    allowed_hosts.add(req_host)
                if parsed.scheme not in ("http", "https") or orig_host not in allowed_hosts:
                    return Response(
                        content=json.dumps({"detail": "Cross-origin write request blocked by CSRF guard."}),
                        status_code=403,
                        media_type="application/json",
                    )

        response = await call_next(request)
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault("Referrer-Policy", "no-referrer")
        response.headers.setdefault("Content-Security-Policy", "frame-ancestors 'none'")
        response.headers.setdefault("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
        if request.url.path.startswith("/api/"):
            response.headers["Cache-Control"] = "no-store"
        return response

    def _is_direct_loopback(request: Request) -> bool:
        """True ONLY when request arrives directly from local machine (127.0.0.1/::1), never via proxy/LAN."""
        if (request.headers.get("x-forwarded-for") or "").strip():
            return False
        client_ip = (request.client.host if request.client else "") or ""
        if client_ip not in ("127.0.0.1", "::1", "::ffff:127.0.0.1"):
            return False
        req_host = (request.headers.get("host") or "").split(":", 1)[0].strip().lower()
        return req_host in ("", "127.0.0.1", "localhost", "::1")

    def _expected_loopback_session_sig() -> str:
        expected = platform.config.env.dashboard_api_token.encode("utf-8")
        return hmac.new(expected, b"tpm-loopback-session-v1", hashlib.sha256).hexdigest()

    def verify_api_token(
        request: Request,
        x_api_token: Optional[str] = Header(default=None, alias="X-API-Token"),
    ) -> None:
        client_ip = (request.client.host if request.client else "local") or "local"
        now_m = time.monotonic()
        locked_until = auth_lockouts.get(client_ip, 0.0)
        if locked_until > now_m:
            retry_s = max(1, int(locked_until - now_m))
            raise HTTPException(
                status_code=429,
                detail=f"Too many invalid X-API-Token attempts. Locked for {retry_s}s.",
            )

        expected = platform.config.env.dashboard_api_token
        # 1. Explicit X-API-Token header (required for remote clients, scripts, and CLI)
        if x_api_token and hmac.compare_digest(x_api_token, expected):
            auth_failures.pop(client_ip, None)
            auth_lockouts.pop(client_ip, None)
            return

        # 2. Zero-friction signed HttpOnly+SameSite=Strict session cookie for direct local browser (127.0.0.1 only)
        # Also gracefully recovers if an older browser tab still had stale default token in localStorage.
        sess_cookie = (request.cookies.get("tpm_local_session") or "").strip()
        if sess_cookie and _is_direct_loopback(request):
            if hmac.compare_digest(sess_cookie, _expected_loopback_session_sig()):
                auth_failures.pop(client_ip, None)
                auth_lockouts.pop(client_ip, None)
                return

        dq = auth_failures.setdefault(client_ip, deque(maxlen=20))
        dq.append(now_m)
        while dq and (now_m - dq[0]) > 60.0:
            dq.popleft()
        if len(dq) >= 10:
            auth_lockouts[client_ip] = now_m + 60.0
            dq.clear()
            platform.repo.add_audit_log(
                AuditLogEntry(
                    level="WARNING",
                    component="security",
                    event_type="API_AUTH_LOCKOUT",
                    message=f"Locked client {client_ip} for 60s after 10 invalid X-API-Token attempts.",
                )
            )
            raise HTTPException(
                status_code=429,
                detail="Too many invalid X-API-Token attempts. Locked for 60s.",
            )
        raise HTTPException(status_code=401, detail="Invalid or missing X-API-Token header.")

    def assert_synthetic_allowed(prefer_live: bool) -> None:
        if prefer_live:
            return
        if (
            not platform.hub.allow_synthetic_fallback
            or platform.config.env.app_env.lower() == "prod"
            or platform.router.mode == ExecutionMode.LIVE
            or platform.config.env.live_trading_enabled
        ):
            raise HTTPException(
                status_code=403,
                detail="PRODUCTION DATA INTEGRITY GUARD: Synthetic data (prefer_live=false) is permanently disabled when ALLOW_SYNTHETIC_FALLBACK=false.",
            )

    @app.get("/api/health", response_model=HealthResponse)
    async def get_health() -> HealthResponse:
        fee_matrix = {
            name: {
                "spot_maker_pct": round(cfg.spot_maker_fee * 100.0, 4),
                "spot_taker_pct": round(cfg.spot_taker_fee * 100.0, 4),
                "futures_maker_pct": round(cfg.futures_maker_fee * 100.0, 4),
                "futures_taker_pct": round(cfg.futures_taker_fee * 100.0, 4),
                "unified_margin": 1.0 if cfg.unified_margin else 0.0,
            }
            for name, cfg in platform.config.exchanges.exchanges.items()
        }
        return HealthResponse(
            status="ok",
            version=__version__,
            app_env=platform.config.env.app_env,
            execution_mode=platform.router.mode.value,
            live_trading_enabled=platform.config.env.live_trading_enabled,
            active_exchanges=platform.hub.active_exchanges,
            telegram_configured=platform.telegram.is_configured,
            ai_available=platform.ai.is_available,
            ai_provider=platform.config.env.ai_provider if platform.ai.is_available else "disabled",
            radar_using_synthetic=platform.radar_using_synthetic,
            live_feed_offline=platform.hub.live_feed_offline,
            allow_synthetic_fallback=platform.hub.allow_synthetic_fallback,
            last_radar_scan=platform.last_radar_scan.isoformat() if platform.last_radar_scan else None,
            fee_matrix=fee_matrix,
            fee_sync_status=platform.fee_sync.status_map,
        )

    @app.get("/api/risk")
    async def get_risk() -> Dict[str, object]:
        return {
            "state": platform.risk.state.model_dump(mode="json"),
            "limits": platform.config.risk.model_dump(mode="json"),
        }

    @app.get("/api/system/readiness")
    async def get_system_readiness() -> Dict[str, object]:
        env = platform.config.env
        ex_keys = {
            "mexc": bool(env.mexc_api_key.strip() and env.mexc_api_secret.strip()),
            "bybit": bool(env.bybit_api_key.strip() and env.bybit_api_secret.strip()),
            "binance": bool(env.binance_api_key.strip() and env.binance_api_secret.strip()),
            "okx": bool(env.okx_api_key.strip() and env.okx_api_secret.strip() and env.okx_passphrase.strip()),
        }
        any_key = any(ex_keys.values())
        strong_token = (
            env.dashboard_api_token.strip() != "change-me-local-dev-token"
            and len(env.dashboard_api_token.strip()) >= 24
        )
        missing_live: List[str] = []
        if not any_key:
            missing_live.append("Exchange API Key/Secret (Withdraw OFF)")
        if not env.live_trading_enabled:
            missing_live.append("LIVE_TRADING_ENABLED=true in .env")
        if not strong_token:
            missing_live.append("Strong DASHBOARD_API_TOKEN (>= 24 chars)")
        if platform.hub.allow_synthetic_fallback:
            missing_live.append("ALLOW_SYNTHETIC_FALLBACK=false in .env")
        if platform.risk.state.hwm_red_locked:
            missing_live.append("HWM RED Drawdown Lock active (>12% DD) — audit & POST /api/risk/reset-hwm")

        live_ready = bool(
            any_key
            and env.live_trading_enabled
            and strong_token
            and not platform.hub.allow_synthetic_fallback
            and not platform.risk.state.hwm_red_locked
        )
        return {
            "ready_for_paper": True,
            "ready_for_telegram_signal": platform.telegram.is_configured,
            "ready_for_live": live_ready,
            "live_survival_ready": bool(not platform.hub.allow_synthetic_fallback and not platform.risk.state.hwm_red_locked),
            "allow_synthetic_fallback": platform.hub.allow_synthetic_fallback,
            "live_feed_offline": platform.hub.live_feed_offline,
            "hwm_red_locked": platform.risk.state.hwm_red_locked,
            "drawdown_tier": platform.risk.state.drawdown_tier,
            "dead_man_switch_status": platform.live_engine.dead_man_status,
            "last_reconcile_status": platform.live_engine.last_reconcile_report,
            "l2_recorded_snapshots": platform.repo.count_l2_snapshots(),
            "exchange_keys_configured": ex_keys,
            "telegram_configured": platform.telegram.is_configured,
            "telegram_allowlist_count": len(env.allowed_telegram_ids),
            "ai_available": platform.ai.is_available,
            "ai_provider": env.ai_provider if platform.ai.is_available else "disabled",
            "strong_dashboard_token": strong_token,
            "missing_for_live": missing_live,
            "missing_for_telegram": []
            if platform.telegram.is_configured
            else ["TELEGRAM_ENABLED=true", "TELEGRAM_BOT_TOKEN", "TELEGRAM_CHAT_ID"],
        }

    @app.get("/api/radar")
    async def get_radar(
        notional_usd: float = Query(default=500.0, gt=50.0, le=50000.0),
        prefer_live: bool = Query(default=True),
        refresh: bool = Query(default=False),
    ) -> Dict[str, object]:
        assert_synthetic_allowed(prefer_live)
        if refresh or not platform.latest_opportunities:
            await platform.refresh_radar(notional_usd=notional_usd, prefer_live=prefer_live)
        return {
            "is_synthetic": platform.radar_using_synthetic,
            "live_feed_offline": platform.hub.live_feed_offline,
            "allow_synthetic_fallback": platform.hub.allow_synthetic_fallback,
            "notional_usd": notional_usd,
            "scanned_at": platform.last_radar_scan.isoformat() if platform.last_radar_scan else None,
            "opportunities": [o.model_dump(mode="json") for o in platform.latest_opportunities],
        }

    @app.get("/api/council")
    async def get_agent_council(
        opportunity_id: Optional[str] = Query(default=None),
    ) -> Dict[str, object]:
        if not platform.latest_opportunities:
            await platform.refresh_radar(prefer_live=True)
        target = (
            platform.find_opportunity(opportunity_id)
            if opportunity_id
            else (platform.latest_opportunities[0] if platform.latest_opportunities else None)
        )
        open_pos = platform.paper.list_positions(open_only=True)
        agent_weights = platform.learning_gate.get_agent_weights()
        portfolio_heat = compute_portfolio_heat(
            open_pos,
            platform.config.risk.position_sizing.max_total_exposure_usd,
        )
        decision = (
            evaluate_opportunity_council(
                opp=target,
                venues=platform.latest_snapshots.get(target.symbol, []),
                risk_manager=platform.risk,
                open_positions=open_pos,
                mode=platform.router.mode,
                agent_weights=agent_weights,
                btc_context=platform.latest_btc_context,
            ).model_dump(mode="json")
            if target is not None
            else None
        )
        # Compact Setup Heatmap matrix: top symbols x tiers
        heatmap_rows: Dict[str, Dict[str, object]] = {}
        for o in platform.latest_opportunities:
            row = heatmap_rows.setdefault(
                o.symbol,
                {
                    "symbol": o.symbol,
                    "tier1": None,
                    "tier2": None,
                    "tier3": None,
                    "best_id": o.opportunity_id,
                    "best_severity": o.overall_severity.value,
                    "best_apr": o.net_apr_pct,
                },
            )
            tkey = (
                "tier1"
                if o.tier.value == "tier1_same_exchange_uta"
                else ("tier2" if o.tier.value == "tier2_hybrid_mexc_spot" else "tier3")
            )
            prev = row[tkey]
            if prev is None or o.net_apr_pct > prev["net_apr"]:
                row[tkey] = {
                    "opportunity_id": o.opportunity_id,
                    "net_apr": o.net_apr_pct,
                    "spread_pct": o.spread_pct,
                    "severity": o.overall_severity.value,
                    "semi_auto": o.semi_auto_recommended,
                }
            if o.net_apr_pct > row["best_apr"]:
                row["best_apr"] = o.net_apr_pct
                row["best_id"] = o.opportunity_id
                row["best_severity"] = o.overall_severity.value

        veto_count_total = sum(
            1 for o in platform.latest_opportunities if o.overall_severity in (DefenseSeverity.RED_ALERT, DefenseSeverity.BLOCKED)
        )

        # Build live L2 Orderbook Depth payload for both legs of selected setup (for Pro Terminal visualizer)
        orderbook_depth: Optional[Dict[str, object]] = None
        if target is not None:
            venues = platform.latest_snapshots.get(target.symbol, [])

            def _extract_book(exchange: str, mtype_val: str, vwap_px: float, slip_bps: float) -> Dict[str, object]:
                matched_v = next(
                    (v for v in venues if v.exchange == exchange and v.market_type.value == mtype_val),
                    None,
                )
                bids = []
                asks = []
                if matched_v is not None:
                    for lvl in matched_v.orderbook.bids[:7]:
                        bids.append({"price": lvl.price, "amount": lvl.amount, "usd": round(lvl.price * lvl.amount, 2)})
                    for lvl in matched_v.orderbook.asks[:7]:
                        asks.append({"price": lvl.price, "amount": lvl.amount, "usd": round(lvl.price * lvl.amount, 2)})
                return {
                    "exchange": exchange,
                    "market_type": mtype_val,
                    "symbol": target.symbol,
                    "vwap_price": vwap_px,
                    "slippage_bps": slip_bps,
                    "bids": bids,
                    "asks": asks,
                }

            orderbook_depth = {
                "long_leg": _extract_book(
                    target.long_leg.exchange,
                    target.long_leg.market_type.value,
                    target.long_leg.vwap_price,
                    target.long_leg.slippage_bps,
                ),
                "short_leg": _extract_book(
                    target.short_leg.exchange,
                    target.short_leg.market_type.value,
                    target.short_leg.vwap_price,
                    target.short_leg.slippage_bps,
                ),
            }

        # Top Ticker Strip (unique symbols ordered by attractiveness/alerts)
        ticker_strip: List[Dict[str, object]] = []
        seen_strip: Set[str] = set()
        for o in platform.latest_opportunities:
            if o.symbol in seen_strip:
                continue
            seen_strip.add(o.symbol)
            ticker_strip.append(
                {
                    "symbol": o.symbol,
                    "opportunity_id": o.opportunity_id,
                    "price": o.short_leg.vwap_price,
                    "net_apr": o.net_apr_pct,
                    "spread_pct": o.spread_pct,
                    "severity": o.overall_severity.value,
                    "semi_auto": o.semi_auto_recommended,
                    "tier": o.tier.value,
                }
            )
            if len(ticker_strip) >= 10:
                break

        return {
            "decision": decision,
            "agent_weights": agent_weights,
            "btc_context": platform.latest_btc_context.model_dump(mode="json"),
            "portfolio_heat": portfolio_heat.model_dump(mode="json"),
            "total_scanned": len(platform.latest_opportunities),
            "skeptic_vetoes": veto_count_total,
            "heatmap": list(heatmap_rows.values())[:10],
            "orderbook_depth": orderbook_depth,
            "ticker_strip": ticker_strip,
            "tape": [e.model_dump(mode="json") for e in platform.repo.list_audit_logs(limit=14)],
        }

    @app.get("/api/learning/summary")
    async def get_learning_summary() -> Dict[str, object]:
        summary = platform.learning_gate.get_summary()
        open_pos = platform.paper.list_positions(open_only=True)
        heat = compute_portfolio_heat(
            open_pos,
            platform.config.risk.position_sizing.max_total_exposure_usd,
        )
        recent_tel = platform.repo.list_telemetry(limit=8)
        return {
            **summary.model_dump(mode="json"),
            "btc_context": platform.latest_btc_context.model_dump(mode="json"),
            "portfolio_heat": heat.model_dump(mode="json"),
            "stored_telemetry_count": len(platform.repo.list_telemetry(limit=500)),
            "recent_telemetry": [
                {
                    "telemetry_id": t.telemetry_id,
                    "symbol": t.symbol,
                    "strategy_kind": t.strategy_kind.value,
                    "source": t.source,
                    "status": t.status,
                    "net_pnl_usd": t.net_pnl_usd,
                    "utility_score": t.utility_score,
                    "mae_pct": t.mae_pct,
                    "mfe_pct": t.mfe_pct,
                    "concurrent_same_side_count": t.concurrent_same_side_count,
                    "opened_at": t.opened_at.isoformat(),
                }
                for t in recent_tel
            ],
        }

    @app.post("/api/learning/mode", dependencies=[Depends(verify_api_token)])
    async def set_learning_mode(req: SetLearningModeRequest) -> Dict[str, object]:
        platform.learning_gate.set_mode(req.mode)
        platform.repo.add_audit_log(
            AuditLogEntry(
                level="INFO",
                component="learning_gate",
                event_type="LEARNING_MODE_CHANGED",
                message=f"LearningGate mode switched to {req.mode.upper()}",
            )
        )
        return {"mode": platform.learning_gate.mode}

    @app.get("/api/universe")
    async def get_dynamic_universe(
        refresh: bool = Query(default=False),
        prefer_live: bool = Query(default=True),
    ) -> Dict[str, object]:
        assert_synthetic_allowed(prefer_live)
        if refresh:
            open_syms = [p.symbol for p in platform.paper.list_positions(open_only=True)]
            snap = await platform.hub.refresh_dynamic_universe(
                open_position_symbols=open_syms,
                prefer_live=prefer_live,
                force=True,
            )
        else:
            snap = platform.hub.universe_snapshot
        return snap.model_dump(mode="json")

    @app.post("/api/paper/open-arb", dependencies=[Depends(verify_api_token)])
    async def open_paper_arb(req: OpenArbitrageRequest) -> Dict[str, object]:
        opp = platform.find_opportunity(req.opportunity_id)
        if opp is None:
            raise HTTPException(status_code=404, detail="Opportunity expired or not found. Rescan Radar.")
        venues = platform.latest_snapshots.get(opp.symbol, [])
        council = evaluate_opportunity_council(
            opp=opp,
            venues=venues,
            risk_manager=platform.risk,
            open_positions=platform.paper.list_positions(open_only=True),
            mode=platform.router.mode,
            agent_weights=platform.learning_gate.get_agent_weights(),
            btc_context=platform.latest_btc_context,
        )
        pos, ticket, status_msg = await platform.router.dispatch_arbitrage_ticket(
            opp=opp,
            execute_paper=True,
            broadcast_telegram=req.broadcast_telegram,
            notional_usd=req.notional_usd,
            venues=venues,
            council=council,
            btc_context=platform.latest_btc_context,
        )
        return {
            "status": status_msg,
            "position": pos.model_dump(mode="json") if pos else None,
            "ticket": ticket.model_dump(mode="json"),
            "telegram_preview": platform.telegram.format_trade_ticket(ticket),
            "risk": platform.risk.state.model_dump(mode="json"),
        }

    @app.post("/api/signals/dispatch-arb", dependencies=[Depends(verify_api_token)])
    async def dispatch_arb_signal(req: DispatchSignalRequest) -> Dict[str, object]:
        opp = platform.find_opportunity(req.opportunity_id)
        if opp is None:
            raise HTTPException(status_code=404, detail="Opportunity expired or not found. Rescan Radar.")
        venues = platform.latest_snapshots.get(opp.symbol, [])
        council = evaluate_opportunity_council(
            opp=opp,
            venues=venues,
            risk_manager=platform.risk,
            open_positions=platform.paper.list_positions(open_only=True),
            mode=platform.router.mode,
            agent_weights=platform.learning_gate.get_agent_weights(),
            btc_context=platform.latest_btc_context,
        )
        _, ticket, status_msg = await platform.router.dispatch_arbitrage_ticket(
            opp=opp,
            execute_paper=False,
            broadcast_telegram=True,
            notional_usd=req.notional_usd,
            venues=venues,
            council=council,
            btc_context=platform.latest_btc_context,
        )
        return {
            "status": status_msg,
            "ticket": ticket.model_dump(mode="json"),
            "telegram_preview": platform.telegram.format_trade_ticket(ticket),
        }

    @app.get("/api/paper/positions")
    async def list_paper_positions(open_only: bool = Query(default=False)) -> Dict[str, object]:
        positions = platform.paper.list_positions(open_only=open_only)
        all_positions = platform.paper.list_positions(open_only=False)
        return {
            "positions": [p.model_dump(mode="json") for p in positions],
            "summary": {
                "open_count": sum(1 for p in all_positions if p.status.value == "open"),
                "closed_count": sum(1 for p in all_positions if p.status.value != "open"),
                "realized_pnl_usd": round(sum(p.realized_pnl_usd for p in all_positions), 4),
                "unrealized_pnl_usd": round(
                    sum(p.unrealized_pnl_usd for p in all_positions if p.status.value == "open"), 4
                ),
                "funding_accrued_usd": round(sum(p.funding_accrued_usd for p in all_positions), 4),
                "total_fees_usd": round(sum(p.total_fees_usd for p in all_positions), 4),
            },
        }

    @app.post("/api/paper/close/{position_id}", dependencies=[Depends(verify_api_token)])
    async def close_paper_position(position_id: str) -> Dict[str, object]:
        closed = await platform.close_position_any(position_id, reason="Manual close from Dashboard")
        if closed is None:
            raise HTTPException(status_code=404, detail="Open position not found.")
        return {
            "position": closed.model_dump(mode="json"),
            "risk": platform.risk.state.model_dump(mode="json"),
        }

    @app.post("/api/paper/close-all", dependencies=[Depends(verify_api_token)])
    async def close_all_paper_positions() -> Dict[str, object]:
        closed = await platform.close_all_positions_any("Close all from Dashboard")
        return {
            "closed_count": len(closed),
            "risk": platform.risk.state.model_dump(mode="json"),
        }

    @app.post("/api/risk/kill-switch", dependencies=[Depends(verify_api_token)])
    async def activate_kill_switch(req: KillSwitchRequest) -> Dict[str, object]:
        state = platform.risk.activate_kill_switch(req.reason)
        closed = await platform.close_all_positions_any(f"KILL SWITCH: {req.reason}")
        await platform.telegram.send_message(
            f"[KILL SWITCH ACTIVATED] {req.reason} | Closed {len(closed)} position(s).",
            category="risk",
        )
        await platform.broadcast_ws({"type": "kill_switch", "risk": state.model_dump(mode="json")})
        return {"closed_count": len(closed), "risk": state.model_dump(mode="json")}

    @app.post("/api/risk/reset", dependencies=[Depends(verify_api_token)])
    async def reset_kill_switch() -> Dict[str, object]:
        state = platform.risk.reset_kill_switch("Manual reset from Dashboard")
        return {"risk": state.model_dump(mode="json")}

    @app.post("/api/risk/reset-hwm", dependencies=[Depends(verify_api_token)])
    async def reset_hwm_circuit_breaker(req: KillSwitchRequest) -> Dict[str, object]:
        state = platform.risk.reset_hwm_lock(req.reason or "Audited HWM RED reset via API")
        return {"risk": state.model_dump(mode="json")}

    @app.get("/api/macro")
    async def get_macro_feeds(refresh: bool = Query(default=False)) -> Dict[str, object]:
        if refresh:
            snap = await platform.macro_feeds.refresh(
                reference_btc_usdt_price=platform.latest_btc_context.btc_price,
                force=True,
            )
            platform.latest_btc_context.deribit_dvol = snap.deribit_dvol
            platform.latest_btc_context.coinbase_premium_bps = snap.coinbase_premium_bps
        else:
            snap = platform.macro_feeds.snapshot
        return {
            "macro_feeds": snap.model_dump(mode="json"),
            "btc_context": platform.latest_btc_context.model_dump(mode="json"),
        }

    @app.get("/api/sniper/cross-paper")
    async def cross_status():
        return {**platform.sniper_v8.dashboard(), "enabled": platform.cross_enabled}

    @app.get("/api/sniper/v8/evaluation", dependencies=[Depends(verify_api_token)])
    async def sniper_evaluation(cutoff: float = Query(ge=0,le=4102444800)):
        from binhphap.sniper.evaluation import audit
        def run_audit():
            import sqlite3
            from contextlib import closing
            with closing(sqlite3.connect(platform.config.resolved_db_path)) as read_db:
                read_db.execute("PRAGMA query_only=ON")
                return audit(read_db,cutoff)
        return await asyncio.to_thread(run_audit)

    @app.get("/api/sniper/v8/replay", dependencies=[Depends(verify_api_token)])
    async def replay_sniper_snapshot(snapshot_id: str):
        from binhphap.sniper.evaluation import reproduce
        snapshot = platform.sniper_v8.store.load_snapshot(snapshot_id)
        if not snapshot:
            raise HTTPException(status_code=404,detail="INSUFFICIENT_DATA")
        result = await asyncio.to_thread(reproduce,snapshot)
        return {"decision":result,"matches":result==snapshot["decision"]}

    @app.get("/api/sniper/signal")
    async def sniper_signal(signal_id: str):
        cards = platform.sniper_v8.cards(signal_id)
        if not cards:
            raise HTTPException(status_code=404, detail="Signal not found")
        return cards[0]

    @app.get("/api/sniper/latest")
    async def get_sniper_latest() -> Dict[str, object]:
        try:
            import binhphap.sniper  # type: ignore[import-not-found] # noqa: F401
            mod_available = True
        except ImportError:
            mod_available = False
        sniper_days = max(1, int(platform.config.env.sniper_journal_retention_days))
        dashboard = await cross_status()
        coins = next(w["coins"] for w in dashboard["wallets"] if w["wallet"]=="Algorithm")
        total = sum(c["n"] for c in coins)
        wins = sum(c["wins"] for c in coins)
        return {
            "enabled": platform.sniper_enabled,
            "cross_paper": dashboard,
            "sniper_module_available": mod_available,
            "isolated_from_autobot": True,
            "retention_days": sniper_days,
            "symbols": platform.hot_money.get_active_universe(platform.config.env.sniper_symbol_list),
            "hot_universe": platform.hot_money.status_dict(),
            "alerts_sent_last_hour": platform.sniper_cooldown.sent_last_hour(),
            "max_alerts_per_hour": platform.config.env.sniper_max_alerts_per_hour,
            "last_scan": platform.last_sniper_scan.isoformat() if platform.last_sniper_scan else None,
            "abstention_summary_vi": platform.last_sniper_abstention_vi,
            "scorecard": {"version":"10.1","wallet":"Algorithm","evaluated_count":total,
                          "overall_win_rate_pct":100*wins/total if total else None},
            "recent_scan_log": platform.recent_sniper_scan_log[:24],
            "signals": platform.sniper_v8.cards(),
        }

    @app.get("/api/sniper/hot-universe")
    async def get_sniper_hot_universe() -> Dict[str, object]:
        return platform.hot_money.status_dict()

    @app.post("/api/sniper/hot-universe/toggle", dependencies=[Depends(verify_api_token)])
    async def toggle_sniper_hot_universe(enabled: bool = Query(...)) -> Dict[str, object]:
        platform.hot_money.enabled = bool(enabled)
        active_syms = platform.hot_money.get_active_universe(platform.config.env.sniper_symbol_list)
        platform.realtime_stream.set_tracked_symbols(active_syms)
        return platform.hot_money.status_dict()

    @app.get("/api/sniper/scorecard")
    async def get_sniper_scorecard() -> Dict[str, object]:
        return platform.sniper_tracker.get_scorecard().model_dump(mode="json")

    @app.get("/api/sniper/report")
    async def get_sniper_permanent_report(
        days: int = Query(default=0, ge=0, le=3650),
        reconcile: bool = Query(default=False),
    ) -> Dict[str, object]:
        """Permanent all-time / N-day per-strategy Win-Rate report (immune to 5-day DB cleanup)."""
        if (
            reconcile
            and getattr(platform.hub, "_adapters", None)
            and (time.monotonic() - platform._last_pending_reconcile_mono) >= 15.0
            and platform.sniper_tracker.get_pending_outcomes(only_expired=False)
        ):
            try:
                await asyncio.wait_for(
                    platform.reconcile_pending_sniper_outcomes(max_signals=40, only_expired=False),
                    timeout=8.0,
                )
            except Exception:
                pass
        return platform.repo.build_permanent_winrate_report(days=days if days > 0 else None)

    @app.post("/api/sniper/reconcile-pending", dependencies=[Depends(verify_api_token)])
    async def reconcile_sniper_pending_now() -> Dict[str, object]:
        """Manually trigger historical M1 TP/SL catch-up grading for all PENDING Sniper signals."""
        res = await platform.reconcile_pending_sniper_outcomes(max_signals=100, only_expired=False)
        return {"ok": True, **res}

    @app.post("/api/sniper/report/reset", dependencies=[Depends(verify_api_token)])
    async def reset_sniper_permanent_report(
        clear_signals: bool = Query(default=True),
    ) -> Dict[str, object]:
        """Explicitly wipe Sniper Win-Rate report ledger & signal journal to start fresh under new SL/TP settings."""
        deleted = platform.repo.reset_sniper_report(clear_signals_journal=bool(clear_signals))
        cleared_mem = platform.sniper_tracker.clear()
        if clear_signals:
            platform.latest_sniper_signals = []
        platform.repo.add_audit_log(
            AuditLogEntry(
                level="WARNING",
                component="sniper_report",
                event_type="REPORT_RESET",
                message=(
                    f"User reset Sniper Win-Rate report: deleted {deleted['deleted_ledger']} ledger row(s), "
                    f"{deleted['deleted_signals']} signal card(s), {cleared_mem} in-memory tracker item(s)."
                ),
            )
        )
        await platform.broadcast_ws(
            {
                "type": "sniper_update",
                "timestamp": datetime.now(timezone.utc).isoformat(),
                "scanned_count": 0,
                "saved_70_count": len(platform.latest_sniper_signals),
                "abstention_summary_vi": "Đã xoá báo cáo Win-Rate cũ — bắt đầu đo lại sạch từ 0.",
                "latest_signal": None,
            }
        )
        return {
            "ok": True,
            **deleted,
            "cleared_tracker": cleared_mem,
            "report": platform.repo.build_permanent_winrate_report(days=None),
        }

    @app.get("/api/export/sniper-report.csv")
    async def export_sniper_report_csv(
        days: int = Query(default=0, ge=0, le=3650),
    ) -> Response:
        def _safe_cell(val: object) -> str:
            text = "" if val is None else str(val)
            if text and text[0] in ("=", "+", "-", "@", "\t", "\r"):
                return f"'{text}"
            return text

        rows = platform.repo.list_permanent_outcomes(days=days if days > 0 else None, limit=20000)
        buf = io.StringIO()
        writer = csv.writer(buf)
        writer.writerow(
            [
                "signal_id",
                "created_at",
                "resolved_at",
                "symbol",
                "setup_name",
                "timeframe",
                "side",
                "grade",
                "confluence_score",
                "entry_mid",
                "stop_loss",
                "tp1",
                "tp2",
                "suggested_leverage",
                "status",
                "realized_r",
                "estimated_roe_pct",
            ]
        )
        for r in rows:
            writer.writerow(
                [
                    _safe_cell(r.get("signal_id")),
                    _safe_cell(r.get("created_at")),
                    _safe_cell(r.get("resolved_at")),
                    _safe_cell(r.get("symbol")),
                    _safe_cell(r.get("setup_name")),
                    _safe_cell(r.get("timeframe")),
                    _safe_cell(r.get("side")),
                    _safe_cell(r.get("grade")),
                    r.get("confluence_score"),
                    r.get("entry_mid"),
                    r.get("stop_loss"),
                    r.get("tp1"),
                    r.get("tp2"),
                    r.get("suggested_leverage"),
                    _safe_cell(r.get("status")),
                    r.get("realized_r") if r.get("realized_r") is not None else "",
                    r.get("estimated_roe_pct") if r.get("estimated_roe_pct") is not None else "",
                ]
            )
        return Response(
            content=buf.getvalue(),
            media_type="text/csv; charset=utf-8",
            headers={"Content-Disposition": 'attachment; filename="trade_pro_max_winrate_permanent.csv"'},
        )

    @app.get("/api/intel/status")
    async def get_intel_status(refresh: bool = Query(default=False)) -> Dict[str, object]:
        if refresh:
            ai_caller = platform.ai._call_provider if platform.ai.is_available else None
            snap, _ = await platform.intel_shield.refresh(ai_caller=ai_caller)
        else:
            snap = platform.intel_shield.snapshot()
        btc_dec = platform.intel_shield.evaluate_trade_safety("BTC/USDT", "LONG")
        return {
            "snapshot": snap.model_dump(mode="json"),
            "market_shield": btc_dec.model_dump(mode="json"),
        }

    @app.get("/api/realtime/status")
    async def get_realtime_status() -> Dict[str, object]:
        st = platform.realtime_stream.status()
        return st.model_dump(mode="json")

    @app.get("/api/ai/pulse")
    async def get_ai_market_pulse() -> Dict[str, object]:
        raw_interval = int(platform.config.env.ai_market_pulse_interval_seconds)
        interval = max(120, raw_interval) if raw_interval > 0 else 0
        pulse = platform.latest_ai_pulse
        if pulse is None:
            pulse = {
                **platform.ai._build_quant_local_pulse(platform._build_ai_pulse_snapshot()),
                "checked_at": None,
                "next_check_at": None,
                "interval_seconds": interval,
                "ai_available": platform.ai.is_available,
            }
        return {"pulse": pulse, "interval_seconds": interval, "ai_available": platform.ai.is_available}

    @app.post("/api/ai/pulse/run", dependencies=[Depends(verify_api_token)])
    async def trigger_ai_market_pulse_now() -> Dict[str, object]:
        now_ts = datetime.now(timezone.utc).timestamp()
        if (now_ts - platform._last_ai_pulse_manual_ts) < 15.0 and platform.latest_ai_pulse is not None:
            return {
                "pulse": platform.latest_ai_pulse,
                "throttled": True,
                "message": "Vui lòng chờ 15 giây giữa 2 lần gọi AI thủ công để bảo vệ quota.",
            }
        platform._last_ai_pulse_manual_ts = now_ts
        pulse = await platform.run_ai_market_pulse_once()
        return {"pulse": pulse, "throttled": False}

    @app.get("/api/system/db-stats")
    async def get_system_db_stats() -> Dict[str, object]:
        return {
            "stats": platform.repo.get_db_stats(),
            "last_curation": platform._last_db_curation,
        }

    @app.post("/api/system/curate-db", dependencies=[Depends(verify_api_token)])
    async def post_curate_db() -> Dict[str, object]:
        sniper_days = max(1, int(platform.config.env.sniper_journal_retention_days))
        report = platform.repo.curate_and_prune_database(
            l2_retention_days=min(7, max(1, platform.config.env.l2_recorder_retention_days)),
            sniper_retention_days=sniper_days,
        )
        platform.latest_sniper_signals = platform.repo.list_sniper_signals(
            min_score=70.0, limit=300, max_age_days=sniper_days
        )
        platform._last_db_curation = report
        platform.repo.add_audit_log(
            AuditLogEntry(
                level="INFO",
                component="db_curator",
                event_type="SMART_DB_CURATION_MANUAL",
                message=(
                    f"Dọn DB thông minh: xóa {report['total_deleted']} dòng rác, "
                    f"giữ {report['kept_telemetry_total']} mẫu AI hay "
                    f"({report['size_before_kb']}KB → {report['size_after_kb']}KB)."
                ),
            )
        )
        return {"ok": True, "report": report, "stats": platform.repo.get_db_stats()}

    @app.get("/api/settings/secrets-status", dependencies=[Depends(verify_api_token)])
    async def get_settings_secrets_status() -> Dict[str, object]:
        """Return safe masked configuration & AI key-pool badges (NEVER exposes raw secrets)."""
        env = platform.config.env
        return {
            "telegram": {
                "enabled": env.telegram_enabled,
                "bot_token_masked": mask_secret(env.telegram_bot_token),
                "chat_id": env.telegram_chat_id,
                "sniper_chat_id": env.telegram_sniper_chat_id,
                "allowed_user_ids": env.telegram_allowed_user_ids,
                "configured": platform.telegram.is_configured,
            },
            "sniper": {
                "enabled": platform.sniper_enabled,
                "symbols": env.sniper_symbols,
                "web_fees_bps": env.sniper_web_fees_bps,
                "default_taker_bps": env.sniper_default_taker_bps,
                "risk_usd": env.sniper_risk_usd,
                "telegram_min_score": env.sniper_telegram_min_score,
                "max_alerts_per_hour": env.sniper_max_alerts_per_hour,
                "symbol_cooldown_seconds": env.sniper_symbol_cooldown_seconds,
            },
            "exchanges": {
                "mexc": {
                    "api_key_masked": mask_secret(env.mexc_api_key),
                    "api_secret_masked": mask_secret(env.mexc_api_secret),
                    "configured": bool(env.mexc_api_key and env.mexc_api_secret),
                },
                "bybit": {
                    "api_key_masked": mask_secret(env.bybit_api_key),
                    "api_secret_masked": mask_secret(env.bybit_api_secret),
                    "configured": bool(env.bybit_api_key and env.bybit_api_secret),
                },
                "binance": {
                    "api_key_masked": mask_secret(env.binance_api_key),
                    "api_secret_masked": mask_secret(env.binance_api_secret),
                    "configured": bool(env.binance_api_key and env.binance_api_secret),
                },
                "okx": {
                    "api_key_masked": mask_secret(env.okx_api_key),
                    "api_secret_masked": mask_secret(env.okx_api_secret),
                    "passphrase_masked": mask_secret(env.okx_passphrase),
                    "configured": bool(env.okx_api_key and env.okx_api_secret and env.okx_passphrase),
                },
            },
            "ai": {
                "enabled": env.ai_enabled,
                "provider": env.ai_provider,
                "model": platform.ai.active_model,
                "base_url": env.ai_base_url,
                "available": platform.ai.is_available,
                "key_pool": platform.ai.get_key_pool_status(),
            },
        }

    @app.post("/api/settings/update", dependencies=[Depends(verify_api_token)])
    async def update_settings_and_hot_reload(req: SettingsUpdateRequest) -> Dict[str, object]:
        """Atomically persist settings to local .env (chmod 0600) and hot-reload runtime modules without restart."""
        env = platform.config.env
        env_updates: Dict[str, str] = {}
        changed_fields: List[str] = []
        exchange_keys_changed = False
        telegram_changed = False
        sniper_changed = False
        ai_changed = False

        clear_set = {f.strip().lower() for f in req.clear_fields}

        def _apply_str(attr: str, env_key: str, val: Optional[str], is_secret: bool = False) -> bool:
            if attr in clear_set:
                setattr(env, attr, "")
                env_updates[env_key] = ""
                changed_fields.append(env_key)
                return True
            if val is None:
                return False
            cleaned = val.strip()
            if is_secret and not cleaned:
                # Empty secret box means keep existing stored secret untouched
                return False
            setattr(env, attr, cleaned)
            env_updates[env_key] = cleaned
            changed_fields.append(env_key)
            return True

        # 1. Telegram & Sniper
        if req.telegram_enabled is not None:
            env.telegram_enabled = bool(req.telegram_enabled)
            env_updates["TELEGRAM_ENABLED"] = "true" if env.telegram_enabled else "false"
            changed_fields.append("TELEGRAM_ENABLED")
            telegram_changed = True
        telegram_changed |= _apply_str("telegram_bot_token", "TELEGRAM_BOT_TOKEN", req.telegram_bot_token, is_secret=True)
        telegram_changed |= _apply_str("telegram_chat_id", "TELEGRAM_CHAT_ID", req.telegram_chat_id)
        telegram_changed |= _apply_str("telegram_sniper_chat_id", "TELEGRAM_SNIPER_CHAT_ID", req.telegram_sniper_chat_id)
        telegram_changed |= _apply_str("telegram_allowed_user_ids", "TELEGRAM_ALLOWED_USER_IDS", req.telegram_allowed_user_ids)

        if req.sniper_alerts_enabled is not None:
            env.sniper_alerts_enabled = bool(req.sniper_alerts_enabled)
            platform.sniper_enabled = env.sniper_alerts_enabled
            env_updates["SNIPER_ALERTS_ENABLED"] = "true" if env.sniper_alerts_enabled else "false"
            changed_fields.append("SNIPER_ALERTS_ENABLED")
            sniper_changed = True
        sniper_changed |= _apply_str("sniper_symbols", "SNIPER_SYMBOLS", req.sniper_symbols)
        if req.sniper_max_alerts_per_hour is not None:
            env.sniper_max_alerts_per_hour = int(req.sniper_max_alerts_per_hour)
            env_updates["SNIPER_MAX_ALERTS_PER_HOUR"] = str(env.sniper_max_alerts_per_hour)
            changed_fields.append("SNIPER_MAX_ALERTS_PER_HOUR")
            sniper_changed = True
        if req.sniper_symbol_cooldown_seconds is not None:
            env.sniper_symbol_cooldown_seconds = int(req.sniper_symbol_cooldown_seconds)
            env_updates["SNIPER_SYMBOL_COOLDOWN_SECONDS"] = str(env.sniper_symbol_cooldown_seconds)
            changed_fields.append("SNIPER_SYMBOL_COOLDOWN_SECONDS")
            sniper_changed = True

        # 2. Exchange API Keys
        for attr, env_key, val in (
            ("mexc_api_key", "MEXC_API_KEY", req.mexc_api_key),
            ("mexc_api_secret", "MEXC_API_SECRET", req.mexc_api_secret),
            ("bybit_api_key", "BYBIT_API_KEY", req.bybit_api_key),
            ("bybit_api_secret", "BYBIT_API_SECRET", req.bybit_api_secret),
            ("binance_api_key", "BINANCE_API_KEY", req.binance_api_key),
            ("binance_api_secret", "BINANCE_API_SECRET", req.binance_api_secret),
            ("okx_api_key", "OKX_API_KEY", req.okx_api_key),
            ("okx_api_secret", "OKX_API_SECRET", req.okx_api_secret),
            ("okx_passphrase", "OKX_PASSPHRASE", req.okx_passphrase),
        ):
            exchange_keys_changed |= _apply_str(attr, env_key, val, is_secret=True)

        # 3. AI Advisor & Multi-Key Rotation Pool
        if req.ai_enabled is not None:
            env.ai_enabled = bool(req.ai_enabled)
            env_updates["AI_ENABLED"] = "true" if env.ai_enabled else "false"
            changed_fields.append("AI_ENABLED")
            ai_changed = True
        ai_changed |= _apply_str("ai_provider", "AI_PROVIDER", req.ai_provider)
        ai_changed |= _apply_str("ai_model", "AI_MODEL", req.ai_model)
        ai_changed |= _apply_str("ai_base_url", "AI_BASE_URL", req.ai_base_url)

        if "ai_api_keys" in clear_set or "ai_api_key" in clear_set:
            env.ai_api_key = ""
            env.ai_api_keys = ""
            env_updates["AI_API_KEY"] = ""
            env_updates["AI_API_KEYS"] = ""
            changed_fields.append("AI_API_KEYS")
            ai_changed = True
        elif req.ai_api_keys is not None and req.ai_api_keys.strip():
            keys_list = parse_api_key_list(req.ai_api_keys)
            joined = ",".join(keys_list)
            env.ai_api_key = keys_list[0] if keys_list else ""
            env.ai_api_keys = joined
            env_updates["AI_API_KEY"] = env.ai_api_key
            env_updates["AI_API_KEYS"] = joined
            changed_fields.append("AI_API_KEYS")
            ai_changed = True

        sniper_values = {field:getattr(req,field) for field in (
            "sniper_web_fees_bps","sniper_default_taker_bps","sniper_risk_usd","sniper_telegram_min_score") if getattr(req,field) is not None}
        for field,value in sniper_values.items():
            env_updates[field.upper()] = json.dumps(value,separators=(",",":"))
            changed_fields.append(field.upper())
        # Persist atomically to local .env (0600 permissions on POSIX)
        if env_updates:
            atomic_update_env_file(platform.env_file_path, env_updates)
            for field,value in sniper_values.items():
                setattr(env,field,value)

        # Hot-reload active runtime subsystems without restarting the server
        if sniper_changed:
            platform.sniper_cooldown = AlertCooldownGuard(
                default_cooldown_seconds=env.sniper_symbol_cooldown_seconds,
                max_per_hour=env.sniper_max_alerts_per_hour or None,
            )
            platform.realtime_stream.set_tracked_symbols(
                platform.hot_money.get_active_universe(env.sniper_symbol_list)
            )

        if ai_changed:
            platform.ai.reload_from_env()

        if telegram_changed and platform.enable_background_tasks:
            await platform.telegram.stop_polling()
            if platform.telegram.is_configured:
                platform.telegram.start_polling()

        if exchange_keys_changed:
            await platform.hub.reload_adapters()
            platform.live_engine = LiveExecutionEngine(
                config=platform.config,
                repo=platform.repo,
                risk_manager=platform.risk,
                order_client=CCXTLiveOrderClient(platform.hub._adapters),
            )
            platform.router._live = platform.live_engine

        # Security: audit log ONLY records field names, NEVER secret values
        platform.repo.add_audit_log(
            AuditLogEntry(
                level="INFO",
                component="settings",
                event_type="SETTINGS_UPDATED",
                message=f"Updated & hot-reloaded settings fields: {', '.join(sorted(set(changed_fields))) or 'none'}",
            )
        )
        return {
            "status": "ok",
            "updated_fields": sorted(set(changed_fields)),
            "settings": await get_settings_secrets_status(),
        }

    @app.post("/api/settings/telegram-connect", dependencies=[Depends(verify_api_token)])
    async def connect_telegram_production(payload: Dict[str, Optional[str]]) -> Dict[str, object]:
        """Production 1-click Telegram handshake: verify Bot Token via /getMe, auto-discover Chat ID via /getUpdates, save & send live ping."""
        env = platform.config.env
        raw_token = str(payload.get("bot_token") or "").strip() or env.telegram_bot_token.strip()
        explicit_chat = str(payload.get("chat_id") or "").strip()

        if not raw_token:
            raise HTTPException(status_code=400, detail="Chưa nhập Telegram Bot Token (lấy từ @BotFather).")

        probe = await TelegramController.verify_and_discover_chat(raw_token)
        if not probe.get("token_valid"):
            raise HTTPException(status_code=400, detail=str(probe.get("error") or "Telegram Bot Token không hợp lệ."))

        raw_token = str(probe.get("clean_token") or raw_token).strip()
        bot_username = str(probe.get("bot_username") or "")
        chat_id = explicit_chat or str(probe.get("discovered_chat_id") or "") or env.telegram_chat_id.strip()
        user_id = str(probe.get("discovered_user_id") or "") or chat_id

        if not chat_id:
            return {
                "ok": False,
                "need_start": True,
                "bot_username": bot_username,
                "chat_id": "",
                "delivered": False,
                "message": (
                    f"Đã xác thực @{bot_username}! Hãy mở Telegram vào @{bot_username} bấm Start (hoặc nhắn 'hi') "
                    "rồi bấm lại nút 'Kết Nối & Tự Lấy ID' để hệ thống tự nhận ID nick chính."
                ),
            }

        # Persist production Telegram settings atomically (0o600) and hot-reload polling immediately
        allowed_str = env.telegram_allowed_user_ids.strip() or (user_id if user_id.lstrip("-").isdigit() and not user_id.startswith("-") else "")
        env.telegram_enabled = True
        env.telegram_bot_token = raw_token
        env.telegram_chat_id = chat_id
        if allowed_str:
            env.telegram_allowed_user_ids = allowed_str
        env.sniper_alerts_enabled = True
        platform.sniper_enabled = True

        updates = {
            "TELEGRAM_ENABLED": "true",
            "TELEGRAM_BOT_TOKEN": raw_token,
            "TELEGRAM_CHAT_ID": chat_id,
            "SNIPER_ALERTS_ENABLED": "true",
        }
        if allowed_str:
            updates["TELEGRAM_ALLOWED_USER_IDS"] = allowed_str
        atomic_update_env_file(platform.env_file_path, updates)

        await platform.telegram.stop_polling()
        platform.telegram = TelegramController(env, platform.repo)
        platform._register_telegram_commands()
        await platform.telegram.sync_bot_commands_menu()
        if platform.enable_background_tasks:
            platform.telegram.start_polling()

        live_ping = (
            f"✅ [PRODUCTION CONNECTED] Trade Pro Max AI (@{bot_username})\n"
            f"• Đã bật 19 setup M1/M3/M5 (💎 S-Tier ≥90đ · 🏆 A+ ≥80đ · tin nghiêm trọng khóa phát phiếu)\n"
            f"• Chat ID: {chat_id} | Chế độ: {platform.router.mode.value.upper()}\n"
            "• Bấm nút Menu (/) để chọn nhanh 15 lệnh (/scan, /report, /pulse, /watch, /why BTC, /news, /status...)."
        )
        delivered = await platform.telegram.send_message(live_ping, category="production_connect", chat_id_override=chat_id)
        platform.repo.add_audit_log(
            AuditLogEntry(
                level="INFO",
                component="telegram",
                event_type="TELEGRAM_PRODUCTION_CONNECTED",
                message=f"Connected @{bot_username} -> chat_id={chat_id} (delivered={delivered}).",
            )
        )
        return {
            "ok": delivered,
            "need_start": False,
            "bot_username": bot_username,
            "chat_id": chat_id,
            "delivered": delivered,
            "message": (
                f"Đã kết nối thật @{bot_username} (ID {chat_id}) và gửi xác nhận về Telegram!"
                if delivered
                else f"Đã lưu @{bot_username} (ID {chat_id}) nhưng Telegram chặn gửi tin — hãy bấm Start trên @{bot_username} rồi thử lại."
            ),
            "settings": await get_settings_secrets_status(),
        }

    @app.post("/api/settings/test-sniper-telegram", dependencies=[Depends(verify_api_token)])
    async def test_sniper_telegram() -> Dict[str, object]:
        sniper_chat = platform.config.env.resolved_sniper_chat_id
        msg = (
            "⚡ [TEST KÊNH SNIPER V10.0]\n"
            "Kết nối chuông Telegram Sniper thành công!\n"
            f"Trạng thái: {'ĐANG BẬT' if platform.sniper_enabled else 'ĐANG TẮT'} · "
            "Chế độ: Kiểm tra phí, thanh khoản và rủi ro · "
            "Cách ly 100% Auto-Bot."
        )
        delivered = await platform.telegram.send_message(
            msg,
            category="sniper_test",
            chat_id_override=sniper_chat,
        )
        return {
            "delivered": delivered,
            "chat_id_configured": bool(sniper_chat),
            "preview": msg,
        }

    @app.post("/api/settings/test-ai", dependencies=[Depends(verify_api_token)])
    async def test_ai_connection() -> Dict[str, object]:
        return await platform.ai.test_connection()

    @app.post("/api/sniper/cross-paper", dependencies=[Depends(verify_api_token)])
    async def toggle_cross_paper(req: ToggleSniperRequest):
        platform.repo.save_learning_state("cross_paper_enabled", json.dumps(req.enabled),
                                          datetime.now(timezone.utc).isoformat())
        platform.cross_enabled = req.enabled
        return {"enabled": platform.cross_enabled}

    @app.post("/api/sniper/toggle", dependencies=[Depends(verify_api_token)])
    async def toggle_manual_sniper(req: ToggleSniperRequest) -> Dict[str, object]:
        platform.sniper_enabled = bool(req.enabled)
        platform.repo.add_audit_log(
            AuditLogEntry(
                level="INFO",
                component="manual_sniper",
                event_type="SNIPER_TOGGLED",
                message=f"Manual M1-M5 Sniper set to {'ON' if platform.sniper_enabled else 'OFF'} (Auto-Bot untouched).",
            )
        )
        return {
            "enabled": platform.sniper_enabled,
            "isolated_from_autobot": True,
        }

    @app.post("/api/sniper/scan", dependencies=[Depends(verify_api_token)])
    async def scan_manual_sniper_now(
        prefer_live: bool = Query(default=True),
        dispatch_telegram: bool = Query(default=False),
    ) -> Dict[str, object]:
        assert_synthetic_allowed(prefer_live)
        signals = await platform.run_manual_sniper_scan_once(
            prefer_live=prefer_live,
            dispatch_telegram=dispatch_telegram,
        )
        return {
            "enabled": platform.sniper_enabled,
            "isolated_from_autobot": True,
            "scanned_count": len(signals),
            "signals": platform.sniper_v8.cards() if dispatch_telegram else signals,
            "retention_days": max(1, int(platform.config.env.sniper_journal_retention_days)),
            "last_scan": platform.last_sniper_scan.isoformat() if platform.last_sniper_scan else None,
        }

    @app.post("/api/risk/pause", dependencies=[Depends(verify_api_token)])
    async def set_pause(req: PauseRequest) -> Dict[str, object]:
        if not req.paused and platform.risk.state.kill_switch_active:
            raise HTTPException(status_code=409, detail="Reset Kill Switch before resuming.")
        state = platform.risk.set_paused(req.paused, req.reason)
        return {"risk": state.model_dump(mode="json")}

    @app.post("/api/system/mode", dependencies=[Depends(verify_api_token)])
    async def set_execution_mode(req: SetModeRequest) -> Dict[str, object]:
        ok, msg = platform.router.set_mode(req.mode)
        if not ok:
            raise HTTPException(status_code=403, detail=msg)
        return {"mode": platform.router.mode.value, "message": msg}

    @app.get("/api/market/orderflow")
    async def get_market_orderflow(
        symbol: str = Query(default="BTC/USDT"),
        exchange: str = Query(default="mexc"),
    ) -> Dict[str, object]:
        return await platform.get_live_orderflow(symbol=symbol, exchange=exchange)

    @app.get("/api/market/orderflow/history")
    async def get_market_orderflow_history(
        symbol: Optional[str] = Query(default=None),
        limit: int = Query(default=100, ge=1, le=200),
    ) -> Dict[str, object]:
        since = (datetime.now(timezone.utc) - timedelta(days=1)).isoformat()
        normalized = symbol.upper().strip() if symbol else None
        events = platform.repo.list_orderflow_events(symbol=normalized, since=since, limit=limit)
        return {"events": events, "retention_hours": 24}

    @app.get("/api/market/candles")
    async def get_market_candles(
        exchange: str = Query(default="mexc"),
        symbol: str = Query(default="SOL/USDT"),
        timeframe: str = Query(default="15m"),
        limit: int = Query(default=220, ge=60, le=500),
        prefer_live: bool = Query(default=True),
    ) -> Dict[str, object]:
        assert_synthetic_allowed(prefer_live)
        valid_tf = timeframe if timeframe in ("1m", "3m", "5m", "15m", "30m", "1h", "4h") else "15m"
        candles: List[Candle] = []
        candles_htf: List[Candle] = []
        is_synth = False
        actual_exchange = exchange

        # Fast-path direct public REST klines with keep-alive pool, RAM cache (10s/300s), parallel 1h fetch & instant failover
        # (Bypasses CCXT's 3-8s load_markets() and background rate-limiter queues on Windows/macOS!)
        ex_key = exchange.lower().strip()
        ex_adapter = getattr(platform.hub, "_adapters", {}).get(ex_key)
        use_fast_direct = (
            prefer_live
            and ex_adapter is not None
            and ex_adapter.__class__.__name__ == "CCXTExchangeAdapter"
        )
        if use_fast_direct:
            if valid_tf == "1h":
                candles, actual_exchange = await platform.fast_klines.fetch_klines_fast(
                    exchange=ex_key, symbol=symbol, timeframe="1h", limit=limit
                )
                candles_htf = candles[-120:] if candles else []
            else:
                (candles, actual_exchange), (candles_htf, _) = await asyncio.gather(
                    platform.fast_klines.fetch_klines_fast(
                        exchange=ex_key, symbol=symbol, timeframe=valid_tf, limit=limit
                    ),
                    platform.fast_klines.fetch_klines_fast(
                        exchange=ex_key, symbol=symbol, timeframe="1h", limit=120
                    ),
                )

        if not candles:
            candles, is_synth = await platform.hub.fetch_ohlcv(
                exchange=exchange,
                symbol=symbol,
                timeframe=valid_tf,
                limit=limit,
                prefer_live=prefer_live,
            )
            # Fallback local OHLCV resample for exchanges that lack native 3m/30m endpoints (e.g. MEXC Futures 3m)
            if not candles and valid_tf == "3m":
                c1m, is_synth = await platform.hub.fetch_ohlcv(
                    exchange=exchange,
                    symbol=symbol,
                    timeframe="1m",
                    limit=min(600, limit * 3),
                    prefer_live=prefer_live,
                )
                candles = resample_candles(c1m, "3m")[-limit:] if c1m else []
            elif not candles and valid_tf == "30m":
                c15m, is_synth = await platform.hub.fetch_ohlcv(
                    exchange=exchange,
                    symbol=symbol,
                    timeframe="15m",
                    limit=min(500, limit * 2),
                    prefer_live=prefer_live,
                )
                candles = resample_candles(c15m, "30m")[-limit:] if c15m else []

        if not candles_htf:
            if valid_tf == "1h" and candles:
                candles_htf = candles[-120:]
            else:
                candles_htf, _ = await platform.hub.fetch_ohlcv(
                    exchange=exchange,
                    symbol=symbol,
                    timeframe="1h",
                    limit=120,
                    prefer_live=prefer_live,
                )
        regime = detect_market_regime(
            candles_to_dataframe(candles_htf),
            platform.config.strategies.regime_detector,
        )
        ohlc = [
            {
                "time": int(c.timestamp.timestamp()),
                "open": c.open,
                "high": c.high,
                "low": c.low,
                "close": c.close,
                "volume": c.volume,
            }
            for c in candles
        ]
        last_close = candles[-1].close if candles else 0.0
        first_open = candles[0].open if candles else 0.0
        change_pct = ((last_close - first_open) / first_open * 100.0) if first_open > 0 else 0.0

        # Compute single-source-of-truth chart indicators (VWAP, EMA9, EMA21, BB 20/2.0, RSI14) + PDH/PDL
        ind_payload = _compute_chart_indicators_and_levels(candles, candles_htf)
        latest_ind = ind_payload.get("latest") if isinstance(ind_payload, dict) else {}
        if isinstance(latest_ind, dict):
            pdh_v = latest_ind.get("pdh")
            pdl_v = latest_ind.get("pdl")
            if isinstance(pdh_v, (int, float)) and isinstance(pdl_v, (int, float)) and pdh_v > 0 and pdl_v > 0:
                platform._pdh_pdl_cache[symbol.upper()] = (float(pdh_v), float(pdl_v))
            latest_ind["adx14"] = round(float(regime.adx_value), 1)
            latest_ind["oi_delta_5m_pct"] = platform._oi_delta_cache.get(symbol.upper())

        return {
            "exchange": actual_exchange,
            "symbol": symbol,
            "timeframe": valid_tf,
            "is_synthetic": is_synth,
            "last_price": last_close,
            "change_pct": round(change_pct, 2),
            "regime": {
                "state": regime.regime.value,
                "adx": regime.adx_value,
                "atr_pct": regime.atr_pct,
                "trend_bias": regime.trend_bias,
                "trend_strength": regime.trend_strength,
                "trend_state": regime.trend_state,
            },
            "indicators": ind_payload,
            "candles": ohlc,
        }

    @app.get("/api/market/live-tick")
    async def get_market_live_tick(
        exchange: str = Query(default="mexc"),
        symbol: str = Query(default="SOL/USDT"),
    ) -> Dict[str, object]:
        """Sub-second real live price tick directly from selected exchange (or live WS), 0% mock."""
        sym = symbol.upper().strip()
        ex_id = exchange.lower().strip()
        price: Optional[float] = None
        source = "offline"

        adapter = platform.hub._adapters.get(ex_id)
        if adapter is not None:
            try:
                t = await asyncio.wait_for(
                    adapter.fetch_ticker(sym, MarketType.FUTURES),
                    timeout=2.0,
                )
                if t is not None and t.last_price > 0.0:
                    price = float(t.last_price)
                    source = f"live_{ex_id}"
            except Exception:
                price = None

        if price is None:
            ws_px = platform.realtime_stream.get_live_price(sym, max_age_seconds=20.0)
            if ws_px is not None and ws_px > 0.0:
                price = float(ws_px)
                source = f"live_ws_{platform.realtime_stream._ticker_exchange}"

        if price is None:
            for fb_ex in ("binance", "bybit", "mexc"):
                if fb_ex == ex_id:
                    continue
                fb_adapter = platform.hub._adapters.get(fb_ex)
                if fb_adapter is None:
                    continue
                try:
                    t_fb = await asyncio.wait_for(
                        fb_adapter.fetch_ticker(sym, MarketType.FUTURES),
                        timeout=2.0,
                    )
                    if t_fb is not None and t_fb.last_price > 0.0:
                        price = float(t_fb.last_price)
                        source = f"live_{fb_ex}"
                        break
                except Exception:
                    continue

        if price is not None and price > 0.0:
            platform._live_prices[sym] = price
            try:
                platform.paper.mark_to_market_prices({sym: price})
            except Exception:
                pass

        return {
            "exchange": ex_id,
            "symbol": sym,
            "price": price,
            "source": source,
            "is_synthetic": False,
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "global_60s_liq_usd": platform.realtime_stream.get_global_liquidation_burst(60),
        }

    @app.get("/api/signals/scan-directional")
    async def scan_directional_signals(
        exchange: str = Query(default="bybit"),
        symbol: str = Query(default="BTC/USDT"),
        prefer_live: bool = Query(default=True),
    ) -> Dict[str, object]:
        assert_synthetic_allowed(prefer_live)
        candles_1h, s1 = await platform.hub.fetch_ohlcv(exchange, symbol, "1h", limit=platform.directional_htf_bars, prefer_live=prefer_live)
        candles_15m, s2 = await platform.hub.fetch_ohlcv(exchange, symbol, "15m", limit=260, prefer_live=prefer_live)
        candles_5m, s3 = await platform.hub.fetch_ohlcv(exchange, symbol, "5m", limit=320, prefer_live=prefer_live)
        is_synth = s1 or s2 or s3

        df_1h = candles_to_dataframe(candles_1h)
        df_15m = candles_to_dataframe(candles_15m)
        df_5m = candles_to_dataframe(candles_5m)
        regime = detect_market_regime(df_1h, platform.config.strategies.regime_detector)

        ex_cfg = platform.config.exchanges.exchanges.get(exchange)
        maker_fee = ex_cfg.futures_maker_fee if ex_cfg else 0.0002
        taker_fee = ex_cfg.futures_taker_fee if ex_cfg else 0.0005

        regime_cfg = platform.config.strategies.regime_detector
        trend_sig = DirectionalTrendStrategy(platform.config.strategies.directional_trend, regime_cfg).evaluate_latest(
            df_15m, df_1h, exchange, symbol, maker_fee, taker_fee
        )
        scalp_sig = MakerScalpStrategy(platform.config.strategies.maker_scalp, regime_cfg).evaluate_latest(
            df_5m, df_1h, exchange, symbol, maker_fee, taker_fee
        )
        range_sig = MeanReversionStrategy(platform.config.strategies.mean_reversion, regime_cfg).evaluate_latest(
            df_15m, df_1h, exchange, symbol, maker_fee, taker_fee
        )
        signals: List[DirectionalSignal] = [s for s in (trend_sig, scalp_sig, range_sig) if s is not None]

        # V3.2 BTC Macro Leader Context + 6-Agent Directional Council + Portfolio Net Heat Top-K
        if symbol.upper() == "BTC/USDT":
            btc_15m, btc_1h = candles_15m, candles_1h
        else:
            btc_15m, _ = await platform.hub.fetch_ohlcv(exchange, "BTC/USDT", "15m", limit=90, prefer_live=prefer_live)
            btc_1h, _ = await platform.hub.fetch_ohlcv(exchange, "BTC/USDT", "1h", limit=90, prefer_live=prefer_live)
        btc_ctx = compute_btc_macro_context(btc_15m, btc_1h)
        macro_snap = platform.macro_feeds.snapshot
        btc_ctx.deribit_dvol = macro_snap.deribit_dvol
        if macro_snap.coinbase_btc_price and btc_ctx.btc_price > 0.0:
            from binhphap.exchanges.macro_feeds import compute_coinbase_premium_bps

            btc_ctx.coinbase_premium_bps = compute_coinbase_premium_bps(
                macro_snap.coinbase_btc_price, btc_ctx.btc_price
            )
        else:
            btc_ctx.coinbase_premium_bps = macro_snap.coinbase_premium_bps
        platform.latest_btc_context = btc_ctx

        alt_1h_ret: Optional[float] = None
        if len(candles_1h) >= 2 and candles_1h[-2].close > 0.0:
            alt_1h_ret = ((candles_1h[-1].close - candles_1h[-2].close) / candles_1h[-2].close) * 100.0

        open_pos = platform.paper.list_positions(open_only=True)
        portfolio_heat = compute_portfolio_heat(
            open_pos,
            platform.config.risk.position_sizing.max_total_exposure_usd,
        )
        agent_weights = platform.learning_gate.get_agent_weights()

        directional_councils: Dict[str, Dict[str, object]] = {}
        rank_inputs = []
        for sig in signals:
            c_dec = evaluate_directional_council(
                signal=sig,
                risk_manager=platform.risk,
                open_positions=open_pos,
                mode=platform.router.mode,
                btc_context=btc_ctx,
                alt_1h_return_pct=alt_1h_ret,
                agent_weights=agent_weights,
            )
            directional_councils[sig.strategy_kind.value] = c_dec.model_dump(mode="json")
            b_eval = platform.learning_gate.bandit.evaluate(sig.regime, sig.strategy_kind, sig.symbol)
            rank_inputs.append((sig, c_dec, b_eval.bandit_score))

        ranked_top_k = rank_directional_candidates_top_k(rank_inputs, portfolio_heat, top_k=1)

        return {
            "exchange": exchange,
            "symbol": symbol,
            "is_synthetic": is_synth,
            "regime": {
                "state": regime.regime.value,
                "adx": regime.adx_value,
                "atr_pct": regime.atr_pct,
                "trend_bias": regime.trend_bias,
                "trend_strength": regime.trend_strength,
                "trend_state": regime.trend_state,
            },
            "btc_context": btc_ctx.model_dump(mode="json"),
            "portfolio_heat": portfolio_heat.model_dump(mode="json"),
            "signals": [s.model_dump(mode="json") for s in signals],
            "directional_councils": directional_councils,
            "ranked_top_k": ranked_top_k,
        }

    @app.post("/api/signals/dispatch-directional", dependencies=[Depends(verify_api_token)])
    async def dispatch_directional(req: DispatchDirectionalRequest) -> Dict[str, object]:
        scan_data = await scan_directional_signals(
            exchange=req.exchange,
            symbol=req.symbol,
            prefer_live=req.prefer_live_data,
        )
        raw_signals = scan_data["signals"]
        matched: Optional[DirectionalSignal] = None
        for item in raw_signals:
            if item["strategy_kind"] == req.strategy_kind:
                matched = DirectionalSignal.model_validate(item)
                break
        if matched is None:
            raise HTTPException(
                status_code=404,
                detail=f"No active {req.strategy_kind} signal on {req.symbol} right now.",
            )
        # News remains advisory; the directional signal and normal execution risk gates apply.
        raw_dc = (scan_data.get("directional_councils") or {}).get(req.strategy_kind)
        from binhphap.core.domain import CouncilDecision as _CouncilDecision

        dir_council = _CouncilDecision.model_validate(raw_dc) if isinstance(raw_dc, dict) else None
        pos, ticket, status_msg = await platform.router.dispatch_directional_signal(
            signal=matched,
            execute_paper=req.execute_paper,
            broadcast_telegram=req.broadcast_telegram,
            council=dir_council,
            btc_context=platform.latest_btc_context,
        )
        return {
            "status": status_msg,
            "position": pos.model_dump(mode="json") if pos else None,
            "ticket": ticket.model_dump(mode="json"),
            "telegram_preview": platform.telegram.format_trade_ticket(ticket),
        }

    @app.post("/api/backtest/compare")
    async def run_backtest_comparison(req: BacktestCompareRequest) -> Dict[str, object]:
        assert_synthetic_allowed(req.prefer_live_data)
        if platform._backtest_sem is None:
            platform._backtest_sem = asyncio.Semaphore(2)
        async with platform._backtest_sem:
            candles_1h, s1 = await platform.hub.fetch_ohlcv(
                req.exchange, req.symbol, "1h", limit=240, prefer_live=req.prefer_live_data
            )
            candles_15m, s2 = await platform.hub.fetch_ohlcv(
                req.exchange, req.symbol, "15m", limit=500, prefer_live=req.prefer_live_data
            )
            candles_5m, s3 = await platform.hub.fetch_ohlcv(
                req.exchange, req.symbol, "5m", limit=700, prefer_live=req.prefer_live_data
            )
            is_synth = s1 or s2 or s3

            # Isolate CPU-bound pandas backtesting off the async event loop!
            report: BacktestComparisonReport = await asyncio.to_thread(
                platform.backtester.run_comparison,
                req.exchange,
                req.symbol,
                candles_1h,
                candles_15m,
                candles_5m,
                req.initial_capital_usd,
                is_synth,
            )
            if req.include_ai_review and platform.ai.is_available:
                report.ai_review = await platform.ai.review_backtest_comparison(report)

            return report.model_dump(mode="json")

    @app.post("/api/replay/auto-run")
    async def run_auto_historical_replay(req: AutoReplayRequest) -> Dict[str, object]:
        """Fetch 100% REAL historical OHLCV (1-Night up to 365d via local CSV cache, zero mock) and run O(N) V2 backtest."""
        valid_kind = {
            "maker_scalp_m5": "maker_scalp",
            "mean_reversion_m15": "mean_reversion",
        }.get(req.strategy_kind, req.strategy_kind)
        if valid_kind not in ("directional_trend", "maker_scalp", "mean_reversion"):
            valid_kind = "directional_trend"
        days = int(req.days)
        # Always load at least 14 days of history for H1 EMA200 warmup so 1-Night / 7D signals are 100% accurate
        fetch_days = max(days, 14)

        if platform._backtest_sem is None:
            platform._backtest_sem = asyncio.Semaphore(2)
        async with platform._backtest_sem:
            if valid_kind == "maker_scalp":
                candles_5m = await platform.hub.fetch_ohlcv_history_days(
                    req.exchange, req.symbol, "5m", days=fetch_days, pace_delay_seconds=0.10
                )
                candles_15m = resample_candles(candles_5m, "15m") if candles_5m else []
                candles_1h = resample_candles(candles_5m, "1h") if candles_5m else []
            else:
                candles_15m = await platform.hub.fetch_ohlcv_history_days(
                    req.exchange, req.symbol, "15m", days=fetch_days, pace_delay_seconds=0.10
                )
                candles_1h = resample_candles(candles_15m, "1h") if candles_15m else []
                candles_5m = await platform.hub.fetch_ohlcv_history_days(
                    req.exchange, req.symbol, "5m", days=min(fetch_days, 30), pace_delay_seconds=0.10
                )

            if len(candles_1h) < 70 or len(candles_15m) < 80 or (valid_kind == "maker_scalp" and len(candles_5m) < 80):
                raise HTTPException(
                    status_code=503,
                    detail=(
                        f"LIVE HISTORICAL FEED UNAVAILABLE on {req.exchange.upper()} for {req.symbol} ({days}d). "
                        "Mock/synthetic data is permanently disabled."
                    ),
                )

            fee_override = (0.0, 0.0) if req.zero_fee_web else None
            report: BacktestComparisonReport = await asyncio.to_thread(
                platform.backtester.run_comparison,
                req.exchange,
                req.symbol,
                candles_1h,
                candles_15m,
                candles_5m,
                req.initial_capital_usd,
                False,
                fee_override,
            )

        chosen = next((r for r in report.results if r.strategy_kind.value == valid_kind), report.results[0])
        base_candles = candles_5m if chosen.timeframe == "5m" else candles_15m
        total_bars = len(base_candles)
        window_start = base_candles[0].timestamp.strftime("%Y-%m-%d %H:%M UTC")
        window_end = base_candles[-1].timestamp.strftime("%Y-%m-%d %H:%M UTC")
        window_note = ""

        # For 1-Night (days==1): focus crisp 48h window around the latest active trades so the user
        # immediately sees exact Buy/Sell + Entry/TP/SL lines even if the very last 24h were sideways.
        if days == 1:
            bars_48h = 576 if chosen.timeframe == "5m" else 192
            display_candles = base_candles[-bars_48h:]
            min_ts_48h = int(display_candles[0].timestamp.timestamp())
            recent_trades = [t for t in chosen.trades if int(t.exit_time.timestamp()) >= min_ts_48h]
            if not recent_trades and chosen.trades:
                anchor = chosen.trades[-2] if len(chosen.trades) >= 2 else chosen.trades[-1]
                anchor_ts = int(anchor.entry_time.timestamp())
                anchor_idx = next(
                    (idx for idx, c in enumerate(base_candles) if int(c.timestamp.timestamp()) >= anchor_ts),
                    max(0, len(base_candles) - bars_48h),
                )
                lo_i = max(0, anchor_idx - 24)
                hi_i = min(len(base_candles), lo_i + bars_48h)
                display_candles = base_candles[lo_i:hi_i]
                window_note = f"Phiên gần nhất có lệnh ({anchor.entry_time.strftime('%Y-%m-%d')})"
            else:
                window_note = "Đêm gần nhất (48H)"
        else:
            max_disp = 1500
            display_candles = base_candles[-max_disp:]

        min_display_ts = int(display_candles[0].timestamp.timestamp())
        max_display_ts = int(display_candles[-1].timestamp.timestamp())
        ohlc = [
            {
                "time": int(c.timestamp.timestamp()),
                "open": c.open,
                "high": c.high,
                "low": c.low,
                "close": c.close,
                "volume": c.volume,
            }
            for c in display_candles
        ]
        replay_trades = [
            {
                **t.model_dump(mode="json"),
                "entry_ts": int(t.entry_time.timestamp()),
                "exit_ts": int(t.exit_time.timestamp()),
            }
            for t in chosen.trades
            if int(t.exit_time.timestamp()) >= min_display_ts and int(t.entry_time.timestamp()) <= max_display_ts
        ]
        return {
            "exchange": req.exchange,
            "symbol": req.symbol,
            "strategy_kind": chosen.strategy_kind.value,
            "timeframe": chosen.timeframe,
            "days": days,
            "zero_fee_web": req.zero_fee_web,
            "total_bars": total_bars,
            "display_bars": len(ohlc),
            "window_start": window_start,
            "window_end": window_end,
            "window_note": window_note,
            "initial_capital_usd": req.initial_capital_usd,
            "is_synthetic": False,
            "candles": ohlc,
            "trades": replay_trades,
            "metrics": chosen.metrics.model_dump(mode="json"),
            "all_results": [
                {
                    "strategy_kind": r.strategy_kind.value,
                    "timeframe": r.timeframe,
                    "metrics": r.metrics.model_dump(mode="json"),
                }
                for r in report.results
            ],
            "verdict": report.verdict,
        }

    @app.get("/api/tickets")
    async def list_tickets(limit: int = Query(default=25, ge=1, le=100)) -> Dict[str, object]:
        tickets = platform.repo.list_tickets(limit=limit)
        return {
            "tickets": [
                {
                    **t.model_dump(mode="json"),
                    "telegram_preview": platform.telegram.format_trade_ticket(t),
                }
                for t in tickets
            ]
        }

    @app.get("/api/audit")
    async def list_audit(limit: int = Query(default=60, ge=1, le=200)) -> Dict[str, object]:
        logs = platform.repo.list_audit_logs(limit=limit)
        return {"logs": [entry.model_dump(mode="json") for entry in logs]}

    @app.post("/api/telegram/test", dependencies=[Depends(verify_api_token)])
    async def test_telegram() -> Dict[str, object]:
        msg = (
            "[TRADE PRO MAX TEST] Ket noi Telegram Copilot thanh cong.\n"
            f"Mode: {platform.router.mode.value.upper()} | Equity: ${platform.risk.state.equity_usd:,.2f}"
        )
        sent = await platform.telegram.send_message(msg, category="test")
        return {
            "delivered": sent,
            "configured": platform.telegram.is_configured,
            "preview": msg,
        }

    @app.post("/api/system/reconcile", dependencies=[Depends(verify_api_token)])
    async def trigger_reconcile() -> Dict[str, object]:
        return await platform.live_engine.reconcile_positions(
            platform.hub.active_exchanges,
            auto_flatten_adl_one_leg=True,
        )

    @app.post("/api/system/dead-man-switch", dependencies=[Depends(verify_api_token)])
    async def trigger_dead_man_switch() -> Dict[str, object]:
        statuses = await platform.live_engine.refresh_dead_man_switch(
            platform.hub.active_exchanges,
            timeout_ms=platform.config.env.live_dead_man_timeout_ms,
        )
        return {"status": "ok", "dead_man_switch": statuses}

    # --- Local In-Web Paper Trading Desk (Quick Order Market/Limit, DCA, TP/SL, Partial Close, Refill) ---
    @app.get("/api/paper/orders")
    async def list_paper_pending_orders(open_only: bool = Query(default=True)) -> Dict[str, object]:
        orders = platform.paper.list_pending_orders(open_only=open_only)
        return {"orders": [o.model_dump(mode="json") for o in orders]}

    @app.post("/api/paper/manual-order", dependencies=[Depends(verify_api_token)])
    async def place_manual_paper_order(req: ManualPaperOrderRequest) -> Dict[str, object]:
        sym = req.symbol.upper()
        px = req.price or platform._resolve_latest_price(sym)
        if px is None or px <= 0.0:
            candles, _ = await platform.hub.fetch_ohlcv(req.exchange, sym, "15m", limit=90, prefer_live=True)
            if candles:
                px = candles[-1].close
        if px is None or px <= 0.0:
            raise HTTPException(status_code=400, detail=f"Khong lay duoc gia hien tai cho {sym}; hay nhap gia cu the.")

        side_enum = PositionSide.LONG if req.side.upper() == "LONG" else PositionSide.SHORT
        pos, lim, status_msg = platform.paper.place_manual_order(
            exchange=req.exchange,
            symbol=sym,
            side=side_enum,
            order_type=req.order_type,
            margin_usd=req.margin_usd,
            leverage=req.leverage,
            price=px,
            take_profit=req.take_profit,
            stop_loss=req.stop_loss,
            note=req.note,
        )
        if pos is None and lim is None:
            raise HTTPException(status_code=400, detail=status_msg)
        return {
            "status": status_msg,
            "position": pos.model_dump(mode="json") if pos else None,
            "order": lim.model_dump(mode="json") if lim else None,
            "risk": platform.risk.state.model_dump(mode="json"),
        }

    @app.delete("/api/paper/orders/{order_id}", dependencies=[Depends(verify_api_token)])
    async def cancel_paper_pending_order(order_id: str) -> Dict[str, object]:
        ok = platform.paper.cancel_pending_order(order_id)
        if not ok:
            raise HTTPException(status_code=404, detail="Pending limit order not found.")
        return {"canceled": True, "order_id": order_id}

    @app.put("/api/paper/positions/{position_id}/tpsl", dependencies=[Depends(verify_api_token)])
    async def update_paper_position_tpsl(position_id: str, req: UpdateTPSLRequest) -> Dict[str, object]:
        pos = platform.paper.update_position_tpsl(position_id, req.take_profit, req.stop_loss)
        if pos is None:
            raise HTTPException(status_code=404, detail="Open position not found.")
        return {"position": pos.model_dump(mode="json")}

    @app.post("/api/paper/positions/{position_id}/close-partial", dependencies=[Depends(verify_api_token)])
    async def close_paper_position_partial(position_id: str, req: PartialCloseRequest) -> Dict[str, object]:
        existing = platform.repo.get_position(position_id)
        if existing is None or existing.status != PositionStatus.OPEN:
            raise HTTPException(status_code=404, detail="Open position not found.")
        if is_live_position(existing):
            if req.percent < 0.99:
                raise HTTPException(status_code=400, detail="Live partial close not supported; close 100%.")
            closed = await platform.close_position_any(position_id, reason=req.reason)
            return {
                "position": closed.model_dump(mode="json") if closed else None,
                "risk": platform.risk.state.model_dump(mode="json"),
            }
        mark = req.mark_price or platform._resolve_latest_price(existing.symbol)
        updated = platform.paper.close_position_partial(
            position_id=position_id,
            percent=req.percent,
            mark_price=mark,
            reason=req.reason,
        )
        if updated is None:
            raise HTTPException(status_code=404, detail="Open position not found.")
        return {
            "position": updated.model_dump(mode="json"),
            "risk": platform.risk.state.model_dump(mode="json"),
        }

    @app.post("/api/paper/wallet/refill", dependencies=[Depends(verify_api_token)])
    async def refill_local_paper_wallet(req: RefillWalletRequest) -> Dict[str, object]:
        if platform.router.mode == ExecutionMode.LIVE or platform.config.env.live_trading_enabled:
            raise HTTPException(status_code=403, detail="Wallet refill is disabled when LIVE trading is armed.")
        st = platform.paper.refill_paper_wallet(target_equity_usd=req.target_equity_usd)
        return {"success": True, "risk": st.model_dump(mode="json")}

    @app.post("/api/system/sync-fees", dependencies=[Depends(verify_api_token)])
    async def trigger_fee_sync() -> Dict[str, object]:
        status = await platform.fee_sync.sync_all()
        return {"status": "ok", "fee_sync_status": status}

    @app.get("/api/export/positions.csv")
    async def export_positions_csv() -> Response:
        def _safe_csv_cell(val: object) -> str:
            text = str(val)
            # Prevent CSV formula injection in spreadsheet tools
            if text and text[0] in ("=", "+", "-", "@", "\t", "\r"):
                return f"'{text}"
            return text

        positions = platform.paper.list_positions(open_only=False)
        buf = io.StringIO()
        writer = csv.writer(buf)
        writer.writerow(
            [
                "position_id",
                "symbol",
                "strategy_kind",
                "side",
                "status",
                "notional_usd",
                "realized_pnl_usd",
                "unrealized_pnl_usd",
                "funding_accrued_usd",
                "total_fees_usd",
                "opened_at",
                "closed_at",
                "close_reason",
            ]
        )
        for p in positions:
            writer.writerow(
                [
                    _safe_csv_cell(p.position_id),
                    _safe_csv_cell(p.symbol),
                    _safe_csv_cell(p.strategy_kind.value),
                    _safe_csv_cell(p.side.value),
                    _safe_csv_cell(p.status.value),
                    p.notional_usd,
                    p.realized_pnl_usd,
                    p.unrealized_pnl_usd,
                    p.funding_accrued_usd,
                    p.total_fees_usd,
                    p.opened_at.isoformat(),
                    p.closed_at.isoformat() if p.closed_at else "",
                    _safe_csv_cell(p.close_reason),
                ]
            )
        return Response(
            content=buf.getvalue(),
            media_type="text/csv; charset=utf-8",
            headers={"Content-Disposition": 'attachment; filename="binhphap_positions.csv"'},
        )

    @app.websocket("/ws/live")
    async def ws_live(websocket: WebSocket) -> None:
        await websocket.accept()
        platform._ws_clients.add(websocket)
        try:
            await websocket.send_json(
                {
                    "type": "connected",
                    "mode": platform.router.mode.value,
                    "risk": platform.risk.state.model_dump(mode="json"),
                }
            )
            while True:
                # Keepalive listener
                await websocket.receive_text()
        except WebSocketDisconnect:
            platform._ws_clients.discard(websocket)
        except Exception:
            platform._ws_clients.discard(websocket)

    # Serve Pure-White Institutional Web Dashboard
    web_dir = app_config.web_dir
    if web_dir.exists():
        app.mount("/static", StaticFiles(directory=str(web_dir)), name="static")

        @app.get("/")
        async def serve_dashboard(request: Request) -> FileResponse:
            resp = FileResponse(str(web_dir / "index.html"))
            # Issue signed HttpOnly + SameSite=Strict session cookie ONLY for direct local machine browsers
            if _is_direct_loopback(request):
                resp.set_cookie(
                    key="tpm_local_session",
                    value=_expected_loopback_session_sig(),
                    httponly=True,
                    samesite="strict",
                    path="/",
                )
            return resp

    return app
