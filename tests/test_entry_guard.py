from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from binhphap.core.domain import OrderBookSnapshot, OrderBookLevel, Candle
from binhphap.core.enums import MarketType
from binhphap.sniper.models import SniperSignal
from binhphap.sniper.entry_guard import check_entry, executable_reward
from binhphap.sniper.detector import _align_cross_asset, _candles_to_df, select_top_sniper_wave
from binhphap.api.server import TradingPlatform


NOW = datetime.now(timezone.utc)


def sig(**updates):
    base = SniperSignal(symbol="SOL/USDT", exchange="mexc", timeframe="1m", setup_name="TEST",
        side="LONG", entry_low=99.95, entry_high=100.05, max_chase_price=100.1,
        stop_loss=98.5, invalidation_price=99.5, tp1=100.5, tp2=102,
        rr_tp1=1/3, rr_tp2=2, tp1_close_pct=100, suggested_notional_usd=500,
        created_at=NOW - timedelta(seconds=10), grade="A+", confluence_score=85)
    return base.model_copy(update=updates)


def book(**updates):
    base = OrderBookSnapshot(exchange="mexc", symbol="SOL/USDT", market_type=MarketType.FUTURES,
        bids=[OrderBookLevel(price=99.99, amount=100)],
        asks=[OrderBookLevel(price=100.01, amount=100)], timestamp=NOW)
    return base.model_copy(update=updates)


@pytest.mark.parametrize("side", ["LONG", "SHORT"])
def test_valid_entry_and_price_side(side):
    s = sig() if side == "LONG" else sig(side="SHORT", stop_loss=101.5, invalidation_price=100.5, tp1=99.5, max_chase_price=99.9)
    result = check_entry(s, book(), 0.0002, NOW)
    assert result["allowed"]
    assert result["entry_vwap"] == (100.01 if side == "LONG" else 99.99)


@pytest.mark.parametrize("changes", [
    {"created_at": NOW - timedelta(seconds=121)}, {"created_at": NOW + timedelta(seconds=1)},
    {"entry_high": 100.001}, {"max_chase_price": 100}, {"invalidation_price": 100.1},
    {"tp1": 99}, {"suggested_notional_usd": 1000000}, {"ai_verdict": "REJECT"},
])
def test_bad_signal_is_blocked(changes):
    assert not check_entry(sig(**changes), book(), 0.0002, NOW)["allowed"]


@pytest.mark.parametrize("changes", [
    {"exchange": "bybit"}, {"symbol": "BTC/USDT"}, {"market_type": MarketType.SPOT},
    {"timestamp": NOW - timedelta(seconds=4)}, {"timestamp": NOW + timedelta(seconds=1)},
    {"asks": []}, {"bids": [OrderBookLevel(price=101, amount=100)]},
])
def test_bad_feed_is_blocked(changes):
    assert not check_entry(sig(), book(**changes), 0.0002, NOW)["allowed"]


def test_cost_and_tp2_do_not_create_fake_edge():
    assert not check_entry(sig(), book(), 0.001, NOW)["allowed"]
    a, b = sig(signal_id="a"), sig(signal_id="b", tp2=1000, rr_tp2=999)
    assert executable_reward(a) == executable_reward(b)
    assert select_top_sniper_wave([a,b])[0].signal_id == "a"


def test_cross_asset_alignment_rejects_stale_and_gaps():
    bars = [Candle(timestamp=NOW + timedelta(minutes=i), open=100, high=101, low=99, close=100, volume=100) for i in range(65)]
    df = _candles_to_df(bars)
    a,b = _align_cross_asset(df, df.iloc[:-1])
    assert a.empty and b.empty
    a,b = _align_cross_asset(df, df.drop(index=60))
    assert len(a) == len(b) == 4
    assert list(a.timestamp) == list(b.timestamp)


@pytest.mark.asyncio
async def test_platform_entry_rechecks_market_and_fails_closed():
    # Use real validation method with isolated feeds, no application startup or network.
    platform = object.__new__(TradingPlatform)
    platform.risk = SimpleNamespace(state=SimpleNamespace(kill_switch_active=False, paused=False, daily_limit_breached=False))
    platform.intel_shield = SimpleNamespace(evaluate_trade_safety=lambda *a: SimpleNamespace(allow_trade=True))
    candle = Candle(timestamp=NOW - timedelta(minutes=1), open=100, high=100.1, low=99.9, close=100, volume=100)
    async def fresh_book(*args, **kwargs):
        return book(timestamp=datetime.now(timezone.utc))
    adapter = SimpleNamespace(
        fetch_orderbook=AsyncMock(side_effect=fresh_book),
        fetch_contract_risk_parameters=AsyncMock(return_value={
            "max_leverage": 50.0, "maintenance_margin_rate": 0.005,
        }),
    )
    platform.hub = SimpleNamespace(_adapters={"mexc": adapter}, fetch_ohlcv=AsyncMock(return_value=([candle],False)))
    platform.config = SimpleNamespace(exchanges=SimpleNamespace(exchanges={"mexc": SimpleNamespace(futures_taker_fee=0.0002)}))
    cross_sig = sig(
        stop_loss=97.0, tp1=101.0, margin_mode="CROSS",
        suggested_leverage=50.0, account_equity_usd=10000.0,
    )
    assert (await platform._validate_sniper_entry(cross_sig))["allowed"]
    adapter.fetch_orderbook.side_effect = TimeoutError()
    assert not (await platform._validate_sniper_entry(cross_sig))["allowed"]

    adapter.fetch_orderbook.side_effect = fresh_book
    broken = candle.model_copy(update={"timestamp": NOW - timedelta(seconds=5), "low": 99.4})
    platform.hub.fetch_ohlcv.return_value = ([broken], False)
    assert not (await platform._validate_sniper_entry(cross_sig))["allowed"]
    platform.risk.state.kill_switch_active = True
    assert not (await platform._validate_sniper_entry(cross_sig))["allowed"]


@pytest.mark.asyncio
async def test_retry_path_cannot_bypass_entry_gate(tmp_path, monkeypatch):
    from binhphap.config.settings import AppConfig, EnvSettings
    from binhphap.sniper.models import APlusWaveResult
    import binhphap.sniper as sniper
    platform = TradingPlatform(AppConfig.load(env=EnvSettings(
        _env_file=None, DATABASE_PATH=str(tmp_path / "entry.db"),
        TELEGRAM_ENABLED=False, AI_ENABLED=False, LIVE_TRADING_ENABLED=False,
    )), enable_background_tasks=False)
    try:
        platform.sniper_enabled = True
        signal = sig()
        platform.repo.save_sniper_signal(signal.model_dump(mode="json"))
        platform.hot_money.get_active_universe = lambda base: []
        platform.hub.fetch_ohlcv = AsyncMock(return_value=([], False))
        monkeypatch.setattr(sniper, "evaluate_a_plus_sniper_wave", AsyncMock(return_value=APlusWaveResult()))
        platform._validate_sniper_entry = AsyncMock(return_value={"allowed": False, "reason": "expired"})
        platform.telegram.send_message = AsyncMock(return_value=True)
        await platform._run_manual_sniper_scan_impl(prefer_live=True, dispatch_telegram=True)
        platform._validate_sniper_entry.assert_awaited_once()
        platform.telegram.send_message.assert_not_awaited()
    finally:
        platform.repo.close()

@pytest.mark.parametrize("minimum", [50, 75, 100])
def test_obsolete_leverage_floor_is_ignored(minimum):
    result = check_entry(sig(), book(), 0.0002, NOW, min_leverage=minimum)
    assert result["allowed"]


def test_unverified_timestamp_and_expensive_fees():
    assert not check_entry(sig(), book(timestamp_verified=False), 0.0002, NOW)["allowed"]
    assert not check_entry(sig(), book(), 0.0008, NOW)["allowed"]


def test_fill_candle_cannot_claim_earlier_tp_and_cost_is_deducted():
    from binhphap.sniper.models import SNIPER_STRATEGY_VERSION
    from binhphap.sniper.tracker import SniperHitRateTracker

    tracker = SniperHitRateTracker()
    start = NOW.replace(second=0, microsecond=0) - timedelta(minutes=4)
    signal = sig(created_at=start, strategy_version=SNIPER_STRATEGY_VERSION, cost_bps=10)
    tracker.record_signal(signal)
    first = Candle(timestamp=start, open=100.3, high=100.6, low=99.9, close=100.1, volume=100)
    assert not tracker.evaluate_with_candles(signal.symbol, [first], as_of=NOW)
    second = first.model_copy(update={"timestamp": start + timedelta(minutes=1), "open": 100.1})
    result, = tracker.evaluate_with_candles(signal.symbol, [first, second], as_of=NOW)
    assert result.status == "HIT_TP1"
    assert result.realized_r == round((0.5 - 0.1) / 1.5, 3)


@pytest.fixture
def cross_wallet(tmp_path):
    from binhphap.storage.sqlite_repo import SQLiteRepository
    from binhphap.sniper.cross_paper import CrossPaper
    repo = SQLiteRepository(tmp_path / "wallet.db")
    repo.initialize()
    try:
        yield CrossPaper(repo)
    finally:
        repo.close()


def exit_book(price, side="LONG", amount=100):
    return book(bids=[OrderBookLevel(price=price if side == "LONG" else price - .01, amount=amount)],
                asks=[OrderBookLevel(price=price if side == "SHORT" else price + .01, amount=amount)])


@pytest.mark.parametrize("side,price,outcome", [
    ("LONG", 102, "TP"), ("SHORT", 98, "TP"), ("LONG", 94, "SL"), ("SHORT", 106, "SL"),
    ("LONG", 90.5, "LIQ"), ("SHORT", 109.5, "LIQ"),
])
def test_cross_fill_recovery_cost_and_settlement(cross_wallet, side, price, outcome):
    from binhphap.sniper.cross_paper import CrossPaper
    signal = sig(side=side)
    assert cross_wallet.enter(signal, 100, .0008, NOW - timedelta(seconds=5))
    assert not cross_wallet.enter(sig(), 100, .0008, NOW)
    wallet = CrossPaper(cross_wallet.repo)
    assert wallet.state["balance"] == pytest.approx(99.2)
    assert wallet.state["position"]["qty"] == 10
    for invalid in (exit_book(price, side, amount=1), book(exchange="other"),
                    exit_book(price, side).model_copy(update={"timestamp": NOW - timedelta(seconds=4)})):
        wallet.update(invalid, NOW)
        assert wallet.state["position"]
    wallet.update(exit_book(price, side), NOW, mark_price=price, mark_timestamp=NOW)
    gross = (price - 100) * (10 if side == "LONG" else -10)
    assert wallet.state["last"]["outcome"] == outcome
    assert wallet.state["balance"] == pytest.approx(100 + gross - .0008 * (1000 + price * 10))
    assert not wallet.state["position"]
    assert not wallet.enter(signal, 100, .0008, NOW)
    assert CrossPaper(wallet.repo).state["closed"] == 1
    if outcome == "LIQ":
        assert wallet.enter(sig(), 100, .0008, NOW)
        assert wallet.state["refills"] == 1


def test_cross_exit_uses_exact_base_depth(cross_wallet):
    cross_wallet.enter(sig(), 100, .0008, NOW - timedelta(seconds=2))
    cross_wallet.update(book(bids=[OrderBookLevel(price=104, amount=5), OrderBookLevel(price=100, amount=5)],
                             asks=[OrderBookLevel(price=105, amount=30)]), NOW)
    assert cross_wallet.state["last"]["exit"] == 102


@pytest.mark.asyncio
async def test_cross_approved_only_and_real_depth(cross_wallet):
    platform = object.__new__(TradingPlatform)
    platform.cross_enabled = True
    platform.cross = cross_wallet
    platform.risk = SimpleNamespace(state=SimpleNamespace(kill_switch_active=False, paused=False, daily_limit_breached=False))
    platform.intel_shield = SimpleNamespace(evaluate_trade_safety=lambda *a: SimpleNamespace(allow_trade=True))
    now = datetime.now(timezone.utc)
    candle = Candle(timestamp=now - timedelta(minutes=1), open=100, high=100.1, low=99.9, close=100, volume=100)
    from binhphap.core.domain import FundingSnapshot
    adapter = SimpleNamespace(
        fetch_orderbook=AsyncMock(return_value=book(timestamp=now)),
        fetch_funding=AsyncMock(return_value=FundingSnapshot(
            exchange="mexc", symbol="SOL/USDT", funding_rate=.0001,
            interval_hours=8, next_funding_time=now + timedelta(hours=8),
        )),
        fetch_contract_risk_parameters=AsyncMock(return_value={
            "maintenance_margin_rate": .005, "risk_increment_mmr": .005,
            "risk_base_volume": 1_000_000, "risk_increment_volume": 1_000_000,
            "contract_size": 1, "risk_limit_type": ["BY_VALUE"],
            "max_leverage": 50.0, "source": "test",
        }),
    )
    platform.hub = SimpleNamespace(_adapters={"mexc": adapter}, fetch_ohlcv=AsyncMock(return_value=([candle], False)))
    platform.config = SimpleNamespace(exchanges=SimpleNamespace(exchanges={"mexc": SimpleNamespace(futures_taker_fee=.0008)}))
    signal = sig(created_at=now - timedelta(seconds=3))
    await platform._cross_enter([signal.model_copy(update={"grade": "A"})])
    assert not cross_wallet.state["position"]
    adapter.fetch_orderbook.return_value = book(timestamp=now, asks=[OrderBookLevel(price=100.01, amount=9.995)])
    await platform._cross_enter([signal])
    assert not cross_wallet.state["position"]
    adapter.fetch_orderbook.return_value = book(timestamp=now)
    await platform._cross_enter([signal])
    assert cross_wallet.state["position"]["entry"] == pytest.approx(100.01)
    assert cross_wallet.state["position"]["tp"] == pytest.approx(100.01 * 1.02)
    assert signal.tp1 == 100.5 and signal.suggested_notional_usd == 500


def test_cross_totals_reconcile_while_open_after_refill(cross_wallet):
    from binhphap.sniper.cross_paper import CrossPaper

    # The first stop lowers equity below the 6% stop buffer; refills preserve
    # that buffer and eventually leave the next entry needing another refill.
    for i in range(3):
        stamp = NOW + timedelta(minutes=i)
        signal = sig(signal_id=f"refill-loss-{i}", created_at=stamp - timedelta(minutes=1))
        assert cross_wallet.enter(signal, 100, .0008, stamp - timedelta(seconds=5))
        cross_wallet.update(exit_book(94).model_copy(update={"timestamp": stamp}), stamp)
        assert cross_wallet.state["last"]["outcome"] == "SL"

    assert cross_wallet.state["balance"] < 20.8
    before_net = cross_wallet.state["total_net_pnl_usd"]
    before_deposited = cross_wallet.state["total_deposited_usd"]
    signal = sig(signal_id="after-refill", created_at=NOW + timedelta(minutes=3) - timedelta(seconds=4))
    assert cross_wallet.enter(signal, 100, .0008, NOW + timedelta(minutes=3))
    assert cross_wallet.state["refills"] == 2
    assert cross_wallet.state["total_deposited_usd"] == before_deposited + 100
    assert cross_wallet.state["total_net_pnl_usd"] == pytest.approx(before_net - .8)
    assert cross_wallet.state["total_fees_usd"] == pytest.approx(3 * 1.552 + .8)
    assert cross_wallet.state["total_deposited_usd"] + cross_wallet.state["total_net_pnl_usd"] == pytest.approx(cross_wallet.state["balance"])

    restored = CrossPaper(cross_wallet.repo)
    assert restored.state["position"]["signal_id"] == "after-refill"
    assert restored.state["total_net_pnl_usd"] == pytest.approx(cross_wallet.state["total_net_pnl_usd"])


def test_cross_profit_totals_and_cash_reconcile(cross_wallet):
    signal = sig(signal_id="profit-total")
    assert cross_wallet.enter(signal, 100, .0008, NOW - timedelta(seconds=4))
    assert cross_wallet.state["total_net_pnl_usd"] == pytest.approx(-.8)
    cross_wallet.update(exit_book(102), NOW)
    assert cross_wallet.state["last"]["net"] == pytest.approx(18.384)
    assert cross_wallet.state["total_net_pnl_usd"] == pytest.approx(18.384)
    assert cross_wallet.state["total_fees_usd"] == pytest.approx(1.616)
    assert cross_wallet.state["total_deposited_usd"] + cross_wallet.state["total_net_pnl_usd"] == pytest.approx(cross_wallet.state["balance"])


def test_cross_gap_liquidation_caps_wallet_and_records_shortfall(cross_wallet):
    signal = sig(signal_id="gap-liquidation")
    assert cross_wallet.enter(signal, 100, .0008, NOW - timedelta(seconds=3))
    cross_wallet.update(exit_book(85), NOW, mark_price=85, mark_timestamp=NOW)
    assert cross_wallet.state["last"]["outcome"] == "LIQ"
    assert cross_wallet.state["balance"] == 0
    assert cross_wallet.state["total_deposited_usd"] + cross_wallet.state["total_net_pnl_usd"] == pytest.approx(0)
    assert cross_wallet.state["last"]["insurance_shortfall_usd"] > 0
    assert cross_wallet.state["total_insurance_shortfall_usd"] == cross_wallet.state["last"]["insurance_shortfall_usd"]


def test_cross_persists_exit_trigger_when_book_is_too_thin(cross_wallet):
    signal = sig(signal_id="thin-stop")
    assert cross_wallet.enter(signal, 100, .0008, NOW - timedelta(seconds=3))
    thin_stop = book(timestamp=NOW, bids=[OrderBookLevel(price=93.9, amount=1)],
                     asks=[OrderBookLevel(price=93.91, amount=1)])
    cross_wallet.update(thin_stop, NOW)
    assert cross_wallet.state["position"]["exit_reason"] == "SL"
    assert cross_wallet.state["position"]["qty"] == 10
    from binhphap.sniper.cross_paper import CrossPaper
    cross_wallet = CrossPaper(cross_wallet.repo)
    assert cross_wallet.state["position"]["exit_reason"] == "SL"
    next_stamp = NOW + timedelta(seconds=2)
    recovered = exit_book(98).model_copy(update={"timestamp": next_stamp})
    cross_wallet.update(recovered, next_stamp)
    assert cross_wallet.state["position"] is None
    assert cross_wallet.state["last"]["outcome"] == "SL"
    assert cross_wallet.state["last"]["exit"] == 98


@pytest.mark.asyncio
async def test_cross_uses_live_contract_mmr_and_fair_mark_for_liquidation(cross_wallet):
    risk = {
        "maintenance_margin_rate": .01, "risk_increment_mmr": .01,
        "risk_base_volume": 2_000, "risk_increment_volume": 2_000,
        "contract_size": 1, "risk_limit_type": ["BY_VALUE"],
        "source": "test",
    }
    assert cross_wallet.enter(sig(signal_id="dynamic-mmr"), 100, .0008, NOW - timedelta(seconds=2), risk)
    cross_wallet.update(exit_book(90.6), NOW, mark_price=90.6, mark_timestamp=NOW)
    assert cross_wallet.state["last"]["outcome"] == "LIQ"
    assert cross_wallet.state["position"] is None


def test_cross_dynamic_maintenance_rate_tier_and_deduction():
    from binhphap.sniper.cross_paper import CrossPaper
    position = {
        "qty": 30, "risk_parameters": {
            "maintenance_margin_rate": .01, "risk_increment_mmr": .01,
            "risk_base_volume": 10, "risk_increment_volume": 10,
            "contract_size": 1, "risk_limit_type": ["BY_VOLUME"],
        },
    }
    maintenance, rate = CrossPaper._maintenance_requirement(position, 100)
    assert rate == pytest.approx(.03)
    assert maintenance == pytest.approx(30 * 100 * .03 - (10 * 100 * .02 + 10 * 100 * .01))


@pytest.mark.asyncio
async def test_mexc_adapter_reads_fair_price_and_contract_risk_metadata():
    from binhphap.config.models import ExchangeFeeConfig
    from binhphap.exchanges.ccxt_adapter import CCXTExchangeAdapter

    stamp_ms = int(NOW.timestamp() * 1000)
    info = {
        "symbol": "SOL_USDT", "contractSize": .1,
        "maintenanceMarginRate": .005, "riskBaseVol": 10000,
        "riskIncrVol": 10000, "riskIncrMmr": .005,
        "riskLimitType": ["BY_VOLUME"],
    }
    market = {"contractSize": .1, "info": info}
    client = SimpleNamespace(
        markets={"SOL/USDT:USDT": market},
        load_markets=AsyncMock(),
        market=lambda symbol: market,
        fetch_ticker=AsyncMock(return_value={
            "last": 100, "bid": 99.9, "ask": 100.1,
            "timestamp": stamp_ms, "info": {"fairPrice": "100.05", "timestamp": stamp_ms},
        }),
    )
    fees = ExchangeFeeConfig(ccxt_id="mexc", spot_maker_fee=0, spot_taker_fee=0,
        futures_maker_fee=.0002, futures_taker_fee=.0008)
    adapter = CCXTExchangeAdapter("mexc", fees)
    adapter._clients[MarketType.FUTURES] = client
    risk = await adapter.fetch_contract_risk_parameters("SOL/USDT")
    ticker = await adapter.fetch_ticker("SOL/USDT", MarketType.FUTURES)
    assert risk["maintenance_margin_rate"] == pytest.approx(.005)
    assert risk["risk_increment_mmr"] == pytest.approx(.005)
    assert ticker.mark_price == pytest.approx(100.05)
    assert abs((ticker.mark_timestamp - NOW).total_seconds()) < .001


@pytest.mark.parametrize("side,expected_cashflow", [("LONG", -.1), ("SHORT", .1)])
def test_cross_applies_signed_due_funding_and_counts_it(cross_wallet, side, expected_cashflow):
    from binhphap.core.domain import FundingSnapshot
    from binhphap.sniper.cross_paper import CrossPaper

    due = NOW
    funding = FundingSnapshot(exchange="mexc", symbol="SOL/USDT", funding_rate=.0001,
                              interval_hours=8, next_funding_time=due)
    signal = sig(signal_id=f"funding-{side}", side=side)
    assert cross_wallet.enter(signal, 100, .0008, NOW - timedelta(minutes=1), funding_snapshot=funding)
    paid = cross_wallet.apply_due_funding(NOW, 100, NOW)
    assert paid == 1
    assert cross_wallet.state["total_funding_usd"] == pytest.approx(expected_cashflow)
    assert cross_wallet.state["funding_payments"] == 1
    assert cross_wallet.state["balance"] == pytest.approx(99.2 + expected_cashflow)
    assert cross_wallet.state["total_deposited_usd"] + cross_wallet.state["total_net_pnl_usd"] == pytest.approx(cross_wallet.state["balance"])
    assert CrossPaper(cross_wallet.repo).state["position"]["funding_net_usd"] == pytest.approx(expected_cashflow)


@pytest.mark.parametrize("fee,equity", [(0, 5), (.0005, 3.97)])
def test_v8_short_margin_at_stop(fee, equity):
    short = sig(side="SHORT", stop_loss=106, invalidation_price=106, tp1=98,
                max_chase_price=99.9, suggested_notional_usd=1000,
                suggested_leverage=50, margin_mode="CROSS", account_equity_usd=65)
    result = check_entry(short, book(), fee, NOW)
    assert not result["allowed"]
    assert result["estimated_maintenance_at_sl_usd"] == 5.30
    assert result["estimated_equity_after_sl_usd"] == equity
    assert result["estimated_fees_through_sl_usd"] == pytest.approx(fee * 2060)


def test_v8_lower_leverage_and_depth_impact():
    long = sig(stop_loss=94, tp1=102, suggested_notional_usd=1000,
               suggested_leverage=20, margin_mode="CROSS", account_equity_usd=64.8)
    clean = check_entry(long, book(), 0, NOW, min_leverage=50)
    assert clean["allowed"] and clean["estimated_maintenance_at_sl_usd"] == 4.7
    thin = book(asks=[OrderBookLevel(price=100.01, amount=1), OrderBookLevel(price=100.04, amount=100)])
    impacted = check_entry(long, thin, 0, NOW)
    assert impacted["estimated_slippage_usd"] > .1
    assert not impacted["cross_equity_cushion_ok"]


def test_v8_thin_tail_cannot_liquidate(cross_wallet):
    from binhphap.sniper.cross_paper import MAX_OPEN_POSITIONS
    assert MAX_OPEN_POSITIONS == 1
    assert cross_wallet.enter(sig(), 100, 0, NOW - timedelta(seconds=5))
    assert not cross_wallet.enter(sig(signal_id="another"), 100, 0, NOW)
    thin = book(bids=[OrderBookLevel(price=99.99, amount=1), OrderBookLevel(price=80, amount=1)])
    assert cross_wallet.update(thin, NOW, mark_price=100, mark_timestamp=NOW) == "MARKET_DATA_UNAVAILABLE"
    assert not cross_wallet.state["position"].get("exit_reason")
    assert cross_wallet.state["closed"] == 0


@pytest.fixture
def v8_platform(tmp_path):
    from binhphap.config.settings import AppConfig, EnvSettings
    platform = TradingPlatform(AppConfig.load(env=EnvSettings(
        _env_file=None, DATABASE_PATH=str(tmp_path / "v8.db"),
        TELEGRAM_ENABLED=False, AI_ENABLED=False, LIVE_TRADING_ENABLED=False,
    )), enable_background_tasks=False)
    platform.sniper_enabled = True
    platform.telegram.send_message = AsyncMock(return_value=True)
    platform.hot_money.get_active_universe = lambda base: []
    platform.hub.fetch_ohlcv = AsyncMock(return_value=([], False))
    platform._fetch_fresh_l2_summary = AsyncMock(return_value={})
    platform._validate_sniper_entry = AsyncMock(return_value={"allowed": True, "cost_bps": 0})
    try:
        yield platform
    finally:
        platform.repo.close()


@pytest.mark.asyncio
@pytest.mark.parametrize("score,allowed", [(96, []), (85, ["LONG"])])
async def test_v8_conflict_manual_and_retry(v8_platform, monkeypatch, score, allowed):
    import binhphap.sniper as sniper
    from binhphap.sniper.detector import select_a_plus_sniper_wave
    p = v8_platform
    long = sig(confluence_score=98)
    short = sig(side="SHORT", setup_name="OTHER", confluence_score=score)
    wave = select_a_plus_sniper_wave([long, short])
    assert [s.side for s in wave.approved_signals] == allowed
    assert all(s.grade == "REJECTED" for s in wave.rejected_signals)
    if not allowed:
        assert sorted(s.confluence_score for s in wave.rejected_signals) == [86, 88]
    p.repo.save_sniper_signal(short.model_dump(mode="json"))
    monkeypatch.setattr(sniper, "evaluate_a_plus_sniper_wave", AsyncMock(return_value=wave))
    result = await p._run_manual_sniper_scan_impl()
    assert [r["side"] for r in result] == allowed
    assert p.telegram.send_message.await_count == len(allowed)
    assert not p.repo.is_sniper_signal_telegram_sent(short.signal_id)
    assert next(c for c in p.repo.list_sniper_signals() if c["side"] == "SHORT")["retry_blocked"] == "DIRECTION_CONFLICT"
    monkeypatch.setattr(sniper, "evaluate_a_plus_sniper_wave", AsyncMock(return_value=type(wave)()))
    await p._run_manual_sniper_scan_impl()
    assert p.telegram.send_message.await_count == len(allowed)


@pytest.mark.asyncio
@pytest.mark.parametrize("live", [False, True])
async def test_v8_synthetic_isolation(v8_platform, live):
    p = v8_platform
    pending = sig()
    p.repo.save_sniper_signal(pending.model_dump(mode="json"))
    p.sniper_tracker.record_signal(pending)
    before = p.repo.list_permanent_outcomes()
    p.hot_money.get_active_universe = lambda base: [pending.symbol]
    bar = Candle(timestamp=NOW, open=100, high=110, low=90, close=100, volume=1)
    p.hub.fetch_ohlcv.side_effect = [([bar], False), ([bar], True)]
    assert await p._run_manual_sniper_scan_impl(prefer_live=live) == []
    assert p.repo.list_permanent_outcomes() == before
    assert p.sniper_tracker.get_outcome(pending.signal_id).status == "PENDING"
    assert not p._counter_watches
    p.telegram.send_message.assert_not_awaited()


@pytest.mark.asyncio
async def test_v8_scan_isolates_error(v8_platform, monkeypatch, caplog):
    import binhphap.sniper as sniper
    from binhphap.sniper.models import APlusWaveResult
    p = v8_platform
    p.hot_money.get_active_universe = lambda base: ["SOL/USDT", "BAD/USDT", "ETH/USDT"]

    async def fetch(exchange, symbol, timeframe, **kwargs):
        if symbol == "BAD/USDT":
            raise ValueError("bad feed")
        return [Candle(timestamp=NOW, open=100, high=101, low=99, close=100, volume=1)], False

    p.hub.fetch_ohlcv = fetch
    monkeypatch.setattr(sniper, "detect_sniper_setups", lambda **kw: [sig(symbol=kw["symbol"])])
    wave = AsyncMock(return_value=APlusWaveResult())
    monkeypatch.setattr(sniper, "evaluate_a_plus_sniper_wave", wave)
    await p._run_manual_sniper_scan_impl(paper_only=True)
    assert [s.symbol for s in wave.await_args.args[0]] == ["SOL/USDT", "ETH/USDT"]
    assert "BAD/USDT" in caplog.text


def test_v8_storage_keeps_old_tables_untouched(tmp_path):
    import sqlite3
    from binhphap.storage.sqlite_repo import SQLiteRepository
    path = tmp_path / "baseline.db"
    names = ("sniper_signals", "sniper_outcomes_ledger", "cross_paper_events")
    with sqlite3.connect(path) as db:
        for name in names:
            db.execute(f"CREATE TABLE {name}(baseline TEXT)")
            db.execute(f"INSERT INTO {name} VALUES ('v7')")
    repo = SQLiteRepository(path)
    repo.initialize()
    try:
        assert not repo.list_permanent_outcomes() and repo.cross_latest() is None
        for bps, source in [(None, "FEE_ASSUMED_FALLBACK"), (0, "COST_BPS_ESTIMATE")]:
            repo.save_sniper_signal(sig(cost_bps=bps).model_dump(mode="json"))
            assert repo.list_permanent_outcomes()[0]["cost_source"] == source
            repo.reset_sniper_report()
    finally:
        repo.close()
    with sqlite3.connect(path) as db:
        for name in names:
            assert db.execute(f"SELECT * FROM {name}").fetchall() == [("v7",)]
