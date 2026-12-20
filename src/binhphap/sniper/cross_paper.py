"""Single-position USDT linear simulator. No exchange order or wallet interfaces."""
from datetime import datetime, timedelta, timezone
import math

from binhphap.core.enums import MarketType
from binhphap.sniper.models import (
    SNIPER_FIXED_LEVERAGE,
    SNIPER_SL_PRICE_MOVE,
    SNIPER_STRATEGY_VERSION,
    SNIPER_TP_PRICE_MOVE,
)

NOTIONAL = 1000.0
LEVERAGE = SNIPER_FIXED_LEVERAGE
MARGIN = NOTIONAL / LEVERAGE
MAINTENANCE = 0.005  # Simulation assumption, not a venue-specific risk tier.


class CrossPaper:
    def __init__(self, repo):
        self.repo = repo
        stored = repo.cross_latest()
        loaded_existing_state = stored is not None
        if stored is None:
            stored = {
                "version": 0, "balance": 100.0, "position": None, "last": None,
                "closed": 0, "wins": 0, "peak": 100.0, "max_drawdown_pct": 0.0, "setups": {},
            }
        self.state = stored
        setups = self.state.get("setups") or {}
        self.state["setups"] = setups
        self.state.setdefault("refills", 0)
        self.state.setdefault("total_deposited_usd", 100.0 + 100.0 * self.state["refills"])
        self.state.setdefault("total_net_pnl_usd", round(sum(float(row.get("net", 0.0)) for row in setups.values()), 8))
        self.state.setdefault("total_gross_pnl_usd", 0.0)
        self.state.setdefault("total_fees_usd", 0.0)
        self.state.setdefault("total_liquidations", sum(int(row.get("liquidations", 0)) for row in setups.values()))
        self.state.setdefault("total_insurance_shortfall_usd", 0.0)
        self.state.setdefault("total_funding_usd", 0.0)
        self.state.setdefault("funding_payments", 0)
        self.state.setdefault("losses", max(0, self.state.get("closed", 0) - self.state.get("wins", 0)))
        needs_migration = "detailed_totals_since" not in self.state
        self.state.setdefault("detailed_totals_since", datetime.now(timezone.utc).isoformat())
        if loaded_existing_state and needs_migration:
            active = self.state.get("position")
            if active:
                open_fee = NOTIONAL * float(active.get("fee", 0.0))
                self.state["total_net_pnl_usd"] -= open_fee
                self.state["total_fees_usd"] += open_fee
                active_setup = dict(setups.get(active.get("setup", ""), {}))
                active_setup["net"] = float(active_setup.get("net", 0.0)) - open_fee
                active_setup["fees"] = float(active_setup.get("fees", 0.0)) + open_fee
                setups[active.get("setup", "")] = active_setup
            self.state["version"] += 1
            if not self.repo.cross_append("migration:cross-paper-totals:v1", self.state):
                latest = self.repo.cross_latest()
                if latest is not None:
                    self.state = latest
        self.quote = None
        self.reason = "Đang chờ dữ liệu" if self.state["position"] else "Chờ tín hiệu A+"

    def snapshot(self):
        return {**self.state, "quote": self.quote, "reason": self.reason,
                "notional": NOTIONAL, "leverage": LEVERAGE,
                "maintenance": (self.state["position"].get("maintenance_margin_rate")
                                if self.state.get("position") else None)}

    def _commit(self, event, **updates):
        state = {**self.state, **updates, "version": self.state["version"] + 1}
        if not self.repo.cross_append(event, state):
            self.state = self.repo.cross_latest()
            self.quote = None
            self.reason = "Đã đồng bộ lại ví"
            return False
        self.state = state
        self.quote = None
        return True

    @staticmethod
    def _maintenance_requirement(position, price):
        risk = position.get("risk_parameters") or {}
        base_rate = float(risk.get("maintenance_margin_rate", MAINTENANCE))
        increment_rate = float(risk.get("risk_increment_mmr", 0.0))
        base_volume = float(risk.get("risk_base_volume", 0.0))
        increment_volume = float(risk.get("risk_increment_volume", 0.0))
        contract_size = float(risk.get("contract_size", 1.0))
        risk_types = risk.get("risk_limit_type") or ["BY_VOLUME"]
        risk_text = str(risk_types).upper()
        by_value = "BY_VALUE" in risk_text
        notional = price * position["qty"]
        metric = notional if by_value else position["qty"] / contract_size
        first_limit = base_volume if base_volume > 0 else increment_volume
        tier = 0
        if metric > first_limit and increment_volume > 0:
            tier = int(math.ceil((metric - first_limit) / increment_volume))
        rate = base_rate + tier * increment_rate
        deduction = 0.0
        if tier:
            unit_value = 1.0 if by_value else contract_size * price
            deduction += first_limit * unit_value * (rate - base_rate)
            for prior_tier in range(1, tier):
                prior_rate = base_rate + prior_tier * increment_rate
                deduction += increment_volume * unit_value * (rate - prior_rate)
        return max(0.0, notional * rate - deduction), rate

    @classmethod
    def minimum_balance_for_stop(cls, price, fee, side, risk_parameters=None):
        """Balance needed before entry to survive the configured stop and close fees."""
        if (side not in ("LONG", "SHORT") or not math.isfinite(price) or price <= 0
                or not math.isfinite(fee) or not 0 <= fee < 1):
            return math.inf
        direction = 1 if side == "LONG" else -1
        stop_price = price * (1 - direction * SNIPER_SL_PRICE_MOVE)
        position = {
            "qty": NOTIONAL / price,
            "risk_parameters": risk_parameters or {
                "maintenance_margin_rate": MAINTENANCE, "risk_increment_mmr": 0.0,
                "risk_base_volume": 0.0, "risk_increment_volume": 0.0,
                "contract_size": 1.0, "risk_limit_type": ["BY_VALUE"],
            },
        }
        maintenance, _ = cls._maintenance_requirement(position, stop_price)
        stop_loss = NOTIONAL * SNIPER_SL_PRICE_MOVE
        exit_notional = stop_price * position["qty"]
        fees_through_stop = NOTIONAL * fee + exit_notional * fee
        return max(MARGIN + NOTIONAL * fee, stop_loss + fees_through_stop + maintenance + 0.01)

    def enter(self, signal, price, fee, now, risk_parameters=None, funding_snapshot=None):
        if self.state["position"] or signal.side not in ("LONG", "SHORT"):
            return False
        if not (math.isfinite(price) and price > 0 and 0 <= fee < 1):
            return False
        direction = 1 if signal.side == "LONG" else -1
        risk_parameters = risk_parameters or {
            "maintenance_margin_rate": MAINTENANCE, "risk_increment_mmr": 0.0,
            "risk_base_volume": 0.0, "risk_increment_volume": 0.0,
            "contract_size": 1.0, "risk_limit_type": ["BY_VALUE"],
            "source": "unit_test_fallback",
        }
        minimum_balance = self.minimum_balance_for_stop(price, fee, signal.side, risk_parameters)
        refill = 100.0 if self.state["balance"] < minimum_balance else 0.0
        balance = self.state["balance"] + refill - NOTIONAL * fee
        required_after_open = max(MARGIN, minimum_balance - NOTIONAL * fee)
        if balance + 1e-9 < required_after_open:
            self.reason = "Không đủ equity Cross sau nạp lại để chịu Hard SL và maintenance margin"
            return False
        position = dict(signal_id=signal.signal_id, exchange=signal.exchange, symbol=signal.symbol,
                        strategy_version=getattr(signal, "strategy_version", SNIPER_STRATEGY_VERSION),
                        setup=signal.setup_name, side=signal.side, entry=price, qty=NOTIONAL / price,
                        tp=price * (1 + direction * SNIPER_TP_PRICE_MOVE),
                        sl=price * (1 - direction * SNIPER_SL_PRICE_MOVE),
                        fee=fee, opened=now.isoformat(), risk_parameters=risk_parameters,
                        funding_rate=float(getattr(funding_snapshot, "funding_rate", 0.0) or 0.0),
                        funding_interval_hours=int(getattr(funding_snapshot, "interval_hours", 8) or 8),
                        next_funding_time=(getattr(funding_snapshot, "next_funding_time", None).isoformat()
                                           if getattr(funding_snapshot, "next_funding_time", None) else None),
                        funding_net_usd=0.0)
        _, active_mmr = self._maintenance_requirement(position, price)
        position["maintenance_margin_rate"] = active_mmr
        setups = dict(self.state["setups"])
        stats = dict(setups.get(signal.setup_name, {}))
        stats["net"] = float(stats.get("net", 0.0)) - NOTIONAL * fee
        stats["fees"] = float(stats.get("fees", 0.0)) + NOTIONAL * fee
        setups[signal.setup_name] = stats
        updates = {
            "position": position,
            "balance": balance,
            "setups": setups,
            "total_net_pnl_usd": self.state["total_net_pnl_usd"] - NOTIONAL * fee,
            "total_fees_usd": self.state["total_fees_usd"] + NOTIONAL * fee,
        }
        if refill:
            updates.update(
                refills=self.state["refills"] + 1,
                total_deposited_usd=self.state["total_deposited_usd"] + refill,
                last_refill_usd=refill,
                last_refill_at=now.isoformat(),
                peak=max(balance, 100.0),
            )
        if self._commit("open:" + signal.signal_id, **updates):
            if refill:
                self.reason = "Đã tự nạp thêm 100 USDT giả lập · mở vị thế"
                return True
            self.reason = "Đã mở vị thế giả lập"
            return True
        return False

    def apply_due_funding(self, now, mark_price, mark_timestamp, funding_snapshot=None):
        p = self.state.get("position")
        if not p:
            return 0
        if not p.get("next_funding_time") and funding_snapshot is not None:
            next_time = getattr(funding_snapshot, "next_funding_time", None)
            if next_time is not None:
                initialized = {**p, "funding_rate": float(getattr(funding_snapshot, "funding_rate", 0.0) or 0.0),
                               "funding_interval_hours": int(getattr(funding_snapshot, "interval_hours", 8) or 8),
                               "next_funding_time": next_time.isoformat(),
                               "funding_net_usd": float(p.get("funding_net_usd", 0.0))}
                self._commit(f"funding-init:{p['signal_id']}:{next_time.isoformat()}", position=initialized)
                p = self.state.get("position")
        if not p or not p.get("next_funding_time"):
            return 0
        if mark_price is None or mark_timestamp is None or not math.isfinite(mark_price) or mark_price <= 0:
            return 0
        mark_stamp = mark_timestamp.replace(tzinfo=timezone.utc) if mark_timestamp.tzinfo is None else mark_timestamp
        if not 0 <= (now - mark_stamp).total_seconds() <= 3:
            return 0
        interval_hours = max(1, min(24, int(p.get("funding_interval_hours") or 8)))
        next_settle = datetime.fromisoformat(p["next_funding_time"])
        if next_settle.tzinfo is None:
            next_settle = next_settle.replace(tzinfo=timezone.utc)
        applied = 0
        while next_settle <= now and applied < 8:
            rate = float(p.get("funding_rate") or 0.0)
            direction = 1 if p["side"] == "LONG" else -1
            theoretical_cashflow = -direction * mark_price * p["qty"] * rate
            old_balance = self.state["balance"]
            new_equity = old_balance + theoretical_cashflow
            new_balance = max(0.0, new_equity)
            cashflow = new_balance - old_balance
            shortfall = max(0.0, -new_equity)
            setups = dict(self.state["setups"])
            stats = dict(setups.get(p["setup"], {}))
            stats["net"] = float(stats.get("net", 0.0)) + cashflow
            stats["funding"] = float(stats.get("funding", 0.0)) + cashflow
            stats["insurance_shortfall_usd"] = float(stats.get("insurance_shortfall_usd", 0.0)) + shortfall
            setups[p["setup"]] = stats
            updated_position = {**p, "funding_net_usd": float(p.get("funding_net_usd", 0.0)) + cashflow,
                                "next_funding_time": (next_settle + timedelta(hours=interval_hours)).isoformat()}
            event = f"funding:{p['signal_id']}:{next_settle.isoformat()}"
            if not self._commit(event, position=updated_position, balance=new_balance, setups=setups,
                                total_net_pnl_usd=self.state["total_net_pnl_usd"] + cashflow,
                                total_funding_usd=self.state["total_funding_usd"] + cashflow,
                                funding_payments=self.state["funding_payments"] + 1,
                                total_insurance_shortfall_usd=self.state["total_insurance_shortfall_usd"] + shortfall):
                return applied
            p = self.state["position"]
            next_settle = datetime.fromisoformat(p["next_funding_time"])
            if next_settle.tzinfo is None:
                next_settle = next_settle.replace(tzinfo=timezone.utc)
            applied += 1
        if applied >= 8 and next_settle <= now:
            self.reason = "Có nhiều kỳ funding bị lỡ; cần đối soát lịch sử funding"
            return applied
        if funding_snapshot is not None:
            latest_next = getattr(funding_snapshot, "next_funding_time", None)
            if latest_next:
                latest_next = latest_next.replace(tzinfo=timezone.utc) if latest_next.tzinfo is None else latest_next
            if latest_next and latest_next > next_settle:
                rate = float(getattr(funding_snapshot, "funding_rate", p.get("funding_rate", 0.0)) or 0.0)
                interval = int(getattr(funding_snapshot, "interval_hours", interval_hours) or interval_hours)
                refreshed = {**p, "funding_rate": rate, "funding_interval_hours": interval,
                             "next_funding_time": latest_next.isoformat()}
                self._commit(f"funding-refresh:{p['signal_id']}:{latest_next.isoformat()}", position=refreshed)
        return applied

    def update(self, book, now, mark_price=None, mark_timestamp=None):
        p = self.state["position"]
        if not p:
            return
        self.reason = "Chờ sổ lệnh mới, chưa định giá được"
        if (not book or not book.timestamp_verified or book.market_type != MarketType.FUTURES
                or book.exchange != p["exchange"] or book.symbol != p["symbol"]
                or not book.bids or not book.asks or not 0 < book.best_bid < book.best_ask):
            return
        stamp = book.timestamp
        if stamp.tzinfo is None:
            stamp = stamp.replace(tzinfo=timezone.utc)
        if not 0 <= (now - stamp).total_seconds() <= 3 or stamp <= datetime.fromisoformat(p["opened"]):
            return
        if self.quote and stamp <= datetime.fromisoformat(self.quote["timestamp"]):
            return
        mark_fresh = False
        if mark_price is not None and mark_timestamp is not None:
            mark_stamp = mark_timestamp
            if mark_stamp.tzinfo is None:
                mark_stamp = mark_stamp.replace(tzinfo=timezone.utc)
            mark_fresh = math.isfinite(mark_price) and mark_price > 0 and 0 <= (now - mark_stamp).total_seconds() <= 3
        direction = 1 if p["side"] == "LONG" else -1
        levels = book.bids if direction == 1 else book.asks
        remaining, proceeds = p["qty"], 0.0
        previous = levels[0].price
        for level in levels:
            if (not math.isfinite(level.price) or not math.isfinite(level.amount)
                    or level.price <= 0 or level.amount <= 0 or direction * (level.price - previous) > 0):
                return
            previous = level.price
            take = min(remaining, level.amount)
            proceeds += take * level.price
            remaining -= take
            if remaining <= p["qty"] * 1e-12:
                break
        if remaining > p["qty"] * 1e-12:
            pending_outcome = p.get("exit_reason")
            if pending_outcome:
                self.reason = f"Đã kích hoạt {pending_outcome}, chờ đủ độ sâu để đóng"
                return
            best_price = levels[0].price
            worst_price = levels[-1].price
            trigger_gross = direction * ((worst_price - p["entry"]) * p["qty"])
            trigger_exit_fee = worst_price * p["qty"] * p["fee"]
            trigger_equity = self.state["balance"] + trigger_gross - trigger_exit_fee
            trigger_maintenance, _ = self._maintenance_requirement(p, worst_price)
            if trigger_equity <= trigger_maintenance:
                pending_outcome = "LIQ"
                trigger_price = worst_price
            elif direction * (best_price - p["tp"]) >= 0:
                pending_outcome = "TP"
                trigger_price = best_price
            elif direction * (worst_price - p["sl"]) <= 0:
                pending_outcome = "SL"
                trigger_price = worst_price
            else:
                self.reason = "Thiếu thanh khoản để định giá đủ vị thế"
                return
            updated_position = {**p, "exit_reason": pending_outcome,
                                "exit_trigger_price": trigger_price,
                                "exit_triggered_at": stamp.isoformat()}
            if self._commit(f"trigger:{p['signal_id']}:{stamp.isoformat()}", position=updated_position):
                self.reason = f"Đã kích hoạt {pending_outcome}, chờ đủ độ sâu để đóng"
            return
        price = proceeds / p["qty"]
        gross = direction * (proceeds - NOTIONAL)
        exit_fee = proceeds * p["fee"]
        equity = self.state["balance"] + gross - exit_fee
        liquidation_triggered = False
        if mark_fresh:
            mark_gross = direction * ((mark_price - p["entry"]) * p["qty"])
            mark_equity = self.state["balance"] + mark_gross
            maintenance, _ = self._maintenance_requirement(p, mark_price)
            liquidation_triggered = mark_equity <= maintenance
        if not math.isfinite(equity):
            return
        tp_gross_target = direction * (p["tp"] - p["entry"]) * p["qty"]
        sl_gross_target = direction * (p["sl"] - p["entry"]) * p["qty"]
        self.quote = dict(timestamp=stamp.isoformat(), price=price, equity=equity,
                          roe=gross / MARGIN * 100, net=gross - exit_fee - NOTIONAL * p["fee"],
                          mark_price=mark_price if mark_fresh else None,
                          mark_fresh=mark_fresh)
        self.reason = "Theo dõi VWAP thoát"
        if p.get("exit_reason"):
            outcome = p["exit_reason"]
        elif liquidation_triggered:
            outcome = "LIQ"
        elif tp_gross_target > 0 and gross >= tp_gross_target - 1e-9:
            outcome = "TP"
        elif sl_gross_target < 0 and gross <= sl_gross_target + 1e-9:
            outcome = "SL"
        else:
            return
        balance = max(0., equity)
        close_net_change = balance - self.state["balance"]
        net = close_net_change - NOTIONAL * p["fee"] + float(p.get("funding_net_usd", 0.0))
        fees = NOTIONAL * p["fee"] + exit_fee
        insurance_shortfall = max(0.0, -equity)
        last = {**p, "exit": price, "outcome": outcome, "closed_at": stamp.isoformat(),
                "gross": gross, "net": net, "fees": fees,
                "insurance_shortfall_usd": insurance_shortfall}
        peak = max(balance, self.state["peak"])
        setups = dict(self.state["setups"])
        stats = dict(setups.get(p["setup"], {}))
        stats.update(
            count=int(stats.get("count", 0)) + 1,
            wins=int(stats.get("wins", 0)) + int(net > 0),
            losses=int(stats.get("losses", 0)) + int(net <= 0),
            liquidations=int(stats.get("liquidations", 0)) + int(outcome == "LIQ"),
            insurance_shortfall_usd=float(stats.get("insurance_shortfall_usd", 0.0)) + insurance_shortfall,
            net=float(stats.get("net", 0.0)) + close_net_change,
            gross=float(stats.get("gross", 0.0)) + gross,
            fees=float(stats.get("fees", 0.0)) + exit_fee,
        )
        setups[p["setup"]] = stats
        if self._commit("close:" + p["signal_id"], position=None, last=last, balance=balance,
                        closed=self.state["closed"] + 1, wins=self.state["wins"] + int(net > 0),
                        losses=self.state["losses"] + int(net <= 0),
                        total_liquidations=self.state["total_liquidations"] + int(outcome == "LIQ"),
                        total_insurance_shortfall_usd=self.state["total_insurance_shortfall_usd"] + insurance_shortfall,
                        total_net_pnl_usd=self.state["total_net_pnl_usd"] + close_net_change,
                        total_gross_pnl_usd=self.state["total_gross_pnl_usd"] + gross,
                        total_fees_usd=self.state["total_fees_usd"] + exit_fee,
                        setups=setups, peak=peak,
                        max_drawdown_pct=max(self.state["max_drawdown_pct"], (peak - balance) / peak * 100)):
            refill_threshold = self.minimum_balance_for_stop(
                p["entry"], p["fee"], p["side"], p.get("risk_parameters")
            )
            self.reason = outcome + (" · Sẽ tự nạp 100 USDT khi có tín hiệu hợp lệ" if balance < refill_threshold else " · Chờ tín hiệu mới")
