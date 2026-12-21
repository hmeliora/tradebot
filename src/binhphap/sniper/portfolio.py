"""Durable simulation. No exchange execution interface."""
from collections import defaultdict
from contextlib import contextmanager
from datetime import datetime, timezone
import json
import math
import sqlite3
import hashlib
import zlib
from statistics import mean

from .cross_paper import CrossPaper
from .exposure import same_exposure
from .policy import meets_rr

WALLETS = ("Algorithm",)
TIMES = ("detected_at", "approved_at", "entry_checked_at", "sent_at",
         "first_executable_at", "simulated_filled_at", "resolved_at")
PENDING = ("APPROVED", "SENT", "ENTRY_AVAILABLE")
TERMINAL = ("MISSED_ENTRY", "UNFILLED", "AMBIGUOUS", "INVALIDATED", "DATA_GAP", "REJECTED")


def utc():
    return datetime.now(timezone.utc).timestamp()


def encode(value):
    return json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(",", ":"))


def _excursion(p, price, sign):
    """Mark observed executable net R including fees, funding and previous legs."""
    qty = p["remaining"]
    value = (p["net"] + qty*(sign*(price-p["entry"])-p["fee"]*price))/p["risk_usd"]
    p["mfe_r"] = max(p.get("mfe_r", 0), value)
    p["mae_r"] = min(p.get("mae_r", 0), value)


def _take(levels, quantity, sign=1, target=None):
    """Consume eligible prices only. The remaining ladder belongs to this observation."""
    remaining, total = quantity, 0.
    while levels and remaining > quantity*1e-10:
        price, available = levels[0]
        if not math.isfinite(price) or not math.isfinite(available) or min(price, available)<=0:
            break
        if target is not None and sign*(price-target)<0:
            break
        used = min(remaining, available)
        total += used*price
        remaining -= used
        if used == available:
            levels.pop(0)
        else:
            levels[0] = (price, available-used)
    filled = quantity-remaining
    return filled, total/filled if filled else None


def _exit_legs(p, sign, stamp, price, levels):
    qty = left = p["remaining"]
    deadline = p["simulated_filled_at"]+p["duration"]
    ladder = list(levels) if levels is not None else [(price,qty)]
    targets = []
    tp1_left = max(0, p["partial_qty"]-(p["qty"]-qty))
    if tp1_left > 1e-10:
        targets.append(("TP1",tp1_left,p["tp1"]))
    if qty-tp1_left > 1e-10:
        targets.append(("TP2",qty-tp1_left,p["tp2"]))
    legs = []
    if stamp <= deadline:
        for reason,amount,target in targets:
            filled, executable = _take(ladder,amount,sign,target)
            if filled > 1e-10:
                legs.append((reason,filled,target,executable))
                left -= filled
            if filled < amount-1e-10:
                break
            if reason == "TP1" and left > 1e-10:
                p["partial"] = True
                p["stop"] = p["entry"]*(1+sign*p["fee"])/(1-sign*p["fee"])
    if stamp >= deadline and left > 1e-10:
        filled, executable = _take(ladder,left)
        if filled > 1e-10:
            limit = targets[0][2]
            settlement = executable
            if stamp > deadline and sign*(executable-limit)>=0:
                # A late quote cannot prove when the target traded.
                settlement = limit
                p["post_fill_gap"] = True
                p["ambiguous_deadline"] = True
            legs.append(("TIME_EXIT",filled,settlement,executable))
    return legs


def maintenance(p, qty, price):
    params = p.get("risk_parameters") or {"maintenance_margin_rate": p["mmr"]}
    return CrossPaper._maintenance_requirement({"qty": qty, "risk_parameters": params}, price)[0]


def learning(samples, technical=False):
    """One vote per cluster. New shadow observations can reverse performance suspensions."""
    clusters = defaultdict(list)
    for event, value in samples:
        clusters[event].append(value)
    values = [mean(group) for group in clusters.values()]
    n = len(values)
    recent = values[-30:]
    ev = mean(recent) if recent else None
    if technical:
        state = "SUSPENDED"
    elif n < 30:
        state = "LEARNING"
    elif ev < -.35:
        state = "SUSPENDED"
    elif ev < -.1:
        state = "SHADOW"
    elif ev <= 0:
        state = "CAUTION"
    elif n >= 40 and mean(values[-40:-10]) <= -.1:
        state = "RECOVERY"
    else:
        state = "ACTIVE"
    return dict(state=state, clusters=n, ev=ev)


class SignalStore:
    """Signal journal and alert deduplication, without wallet initialization."""
    def __init__(self, path):
        self.db = sqlite3.connect(str(path), isolation_level=None, check_same_thread=False, timeout=3)
        self.db.row_factory = sqlite3.Row
        self.db.executescript("""
        CREATE TABLE IF NOT EXISTS sniper_cards(id TEXT PRIMARY KEY,at REAL,payload TEXT);
        CREATE TABLE IF NOT EXISTS sniper_snapshots(
          id TEXT PRIMARY KEY, event_time REAL, available_at REAL, payload TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS sniper_snapshot_inputs(
          digest TEXT PRIMARY KEY, compressed BLOB NOT NULL);
        CREATE TABLE IF NOT EXISTS sniper_events(
          seq INTEGER PRIMARY KEY, id TEXT, wallet TEXT, at REAL, state TEXT, data TEXT);
        CREATE INDEX IF NOT EXISTS events_id ON sniper_events(id,wallet);
        CREATE TABLE IF NOT EXISTS sniper_hourly(id TEXT PRIMARY KEY,at REAL);
        CREATE TABLE IF NOT EXISTS sniper_delivery(symbol TEXT PRIMARY KEY,id TEXT,at REAL);
        CREATE TABLE IF NOT EXISTS sniper_ai(id TEXT PRIMARY KEY,requested REAL,completed REAL,verdict TEXT,model TEXT);
        """)
        self.has_archive = bool(self.db.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='paper_trades'").fetchone())

    @contextmanager
    def atomic(self):
        self.db.execute("BEGIN IMMEDIATE")
        try:
            yield
            self.db.commit()
        except BaseException:
            self.db.rollback()
            raise

    def snapshot(self, key, event, available, payload):
        if event > available:
            raise ValueError("future event")
        document = dict(payload)
        detector_inputs = document.pop("detector_inputs",None)
        if detector_inputs is not None:
            raw = encode(detector_inputs).encode("utf-8")
            digest = hashlib.sha256(raw).hexdigest()
            compressed = zlib.compress(raw,level=6)
            document["detector_inputs_ref"] = digest
        else:
            digest = compressed = None
        with self.atomic():
            cursor = self.db.execute("INSERT OR IGNORE INTO sniper_snapshots VALUES(?,?,?,?)",
                                     (key,event,available,encode(document)))
            if cursor.rowcount and digest:
                self.db.execute("INSERT OR IGNORE INTO sniper_snapshot_inputs VALUES(?,?)",(digest,compressed))
        return cursor.rowcount == 1

    def load_snapshot(self,key):
        row = self.db.execute("SELECT payload FROM sniper_snapshots WHERE id=?",(key,)).fetchone()
        if not row:
            return None
        return self.decode_snapshot(self.db,key,row[0])

    @staticmethod
    def decode_snapshot(db,key,payload):
        document = json.loads(payload)
        digest = document.pop("detector_inputs_ref",None)
        if digest:
            row = db.execute("SELECT compressed FROM sniper_snapshot_inputs WHERE digest=?",(digest,)).fetchone()
            if not row:
                raise ValueError("MISSING_COMPRESSED_SNAPSHOT_INPUT")
            document["detector_inputs"] = json.loads(zlib.decompress(row[0]))
        return document

    def release(self, symbol, key):
        with self.atomic():
            self.db.execute("DELETE FROM sniper_delivery WHERE symbol=? AND id=?",(symbol,key))
            self.db.execute("DELETE FROM sniper_hourly WHERE id=?",(key,))

    def reserve(self, symbol, key, now, cooldown, hourly=None):
        with self.atomic():
            if self.db.execute("SELECT 1 FROM sniper_hourly WHERE id=?", (key,)).fetchone():
                return False
            old = self.db.execute("SELECT * FROM sniper_delivery WHERE symbol=?", (symbol,)).fetchone()
            if old and (old["id"] == key or now-old["at"] < cooldown):
                return False
            self.db.execute("DELETE FROM sniper_hourly WHERE at<=?",(now-3600,))
            if hourly and self.db.execute("SELECT count(*) FROM sniper_hourly").fetchone()[0]>=hourly:
                return False
            self.db.execute("INSERT OR REPLACE INTO sniper_hourly VALUES(?,?)",(key,now))
            self.db.execute("INSERT OR REPLACE INTO sniper_delivery VALUES(?,?,?)", (symbol,key,now))
            return True


class Portfolio(SignalStore):
    """Legacy simulator, separate from the Sniper analysis runtime."""
    def __init__(self, path):
        super().__init__(path)
        self.db.executescript("""
        CREATE TABLE IF NOT EXISTS paper_wallets(name TEXT PRIMARY KEY,cash REAL,units REAL);
        CREATE TABLE IF NOT EXISTS paper_topups(
          wallet TEXT, trade TEXT, amount REAL, at REAL, PRIMARY KEY(wallet,trade));
        CREATE TABLE IF NOT EXISTS paper_trades(
          wallet TEXT,id TEXT,symbol TEXT,state TEXT,body TEXT,PRIMARY KEY(wallet,id));
        CREATE INDEX IF NOT EXISTS paper_state ON paper_trades(state,wallet);
        """)
        self.db.executemany("INSERT OR IGNORE INTO paper_wallets VALUES (?,1000,1000)", [(w,) for w in WALLETS])

    def _save(self, p, state, now, **info):
        p["state"] = state
        if state in TERMINAL or state == "CLOSED":
            p["resolved_at"] = now
        self.db.execute("INSERT OR REPLACE INTO paper_trades VALUES(?,?,?,?,?)",
                        (p["wallet"],p["id"],p["symbol"],state,encode(p)))
        self.db.execute("INSERT INTO sniper_events(id,wallet,at,state,data) VALUES(?,?,?,?,?)",
                        (p["id"],p["wallet"],now,state,encode(info)))
        return state

    def stage(self, wallet, plan, now, sent=None):
        if wallet not in WALLETS:
            raise ValueError("inactive wallet")
        with self.atomic():
            if self.get(wallet,plan["id"]):
                return False
            p = dict.fromkeys(TIMES)
            p.update(plan, wallet=wallet, sent_at=sent, ready_at=sent or now)
            self._save(p,"DETECTED",p["detected_at"])
            self._save(p,"APPROVED",p["approved_at"])
            if sent:
                self._save(p,"SENT",sent)
            return True

    def get(self, wallet, key):
        row = self.db.execute("SELECT body FROM paper_trades WHERE wallet=? AND id=?",(wallet,key)).fetchone()
        return json.loads(row[0]) if row else None

    def active(self, wallet=None):
        rows = self.db.execute("""SELECT body FROM paper_trades WHERE state IN
            ('APPROVED','SENT','ENTRY_AVAILABLE','SIMULATED_FILLED')""")
        return [p for p in map(lambda r: json.loads(r[0]), rows) if wallet is None or p["wallet"] == wallet]

    def observe(self, wallet, key, now, stamp, buy, sell, mark=None, ambiguous=False, funding=None, exit_levels=None):
        """Buy/sell are executable VWAPs for the outstanding quantity, not candle extremes."""
        with self.atomic():
            p = self.get(wallet,key)
            if not p or p["state"] in TERMINAL or p["state"] == "CLOSED":
                return
            waiting = p["state"] in PENDING
            # The caller passes only fresh marks. Invalid prices cannot prove liquidation.
            if mark is not None and (not math.isfinite(mark) or mark <= 0):
                mark = None
            if ambiguous and waiting:
                return self._save(p,"AMBIGUOUS",now)
            prev = p.get("last",p["ready_at"])
            # A missing interval can hide a stop or target before the next quote.
            # Never backfill an entry across it. Filled positions still require settlement.
            if waiting and now-prev > 8:
                return self._save(p,"DATA_GAP",now,previous_quote=prev)
            if not waiting and now-prev>8 and not p.get("post_fill_gap"):
                p["post_fill_gap"] = True
                self.db.execute("UPDATE paper_trades SET body=? WHERE wallet=? AND id=?",(encode(p),wallet,key))
                self.db.execute("INSERT INTO sniper_events(id,wallet,at,state,data) VALUES(?,?,?,?,?)",
                                (key,wallet,now,"POST_FILL_DATA_GAP",encode(dict(previous_quote=prev))))
            if not stamp or not 0 <= now-stamp <= 3 or not all(x and math.isfinite(x) and x>0 for x in (buy,sell)) or buy < sell:
                if waiting and now >= p["expires"]:
                    return self._save(p,"DATA_GAP",now)
                return "MARKET_DATA_UNAVAILABLE"
            if stamp <= prev:
                if waiting and now >= p["expires"]:
                    return self._save(p,"DATA_GAP",now)
                return
            p["last"] = stamp
            sign = 1 if p["side"]=="LONG" else -1
            entry, exit_px = (buy,sell) if sign==1 else (sell,buy)
            fee = p["fee"]
            if waiting:
                if now >= p["expires"]:
                    return self._save(p,"UNFILLED",now)
                if sign*(exit_px-p["stop"]) <= 0:
                    return self._save(p,"INVALIDATED",now)
                if sign*(exit_px-p["tp1"]) >= 0:
                    return self._save(p,"MISSED_ENTRY",now)
                if not p["low"] <= entry <= p["high"] or sign*(entry-p["chase"])>0:
                    return self._save(p,p["state"],now)
                p["first_executable_at"] = stamp
                self._save(p,"ENTRY_AVAILABLE",now)
                opened = [q for q in self.active(wallet) if q["state"]=="SIMULATED_FILLED"]
                risk = p["qty"]*(sign*(entry-p["stop"])+fee*(entry+p["stop"])+p["impact"])
                fraction = p["partial_qty"]/p["qty"]
                target = fraction*p["tp1"] + (1-fraction)*p["tp2"]
                reward = p["qty"]*(sign*(target-entry)-fee*(target+entry)-p["impact"])
                if (risk <= 0 or not 0 < fraction <= 1 or sign*(p["tp1"]-entry) <= 0
                        or not meets_rr(reward,risk,p.get("min_net_rr",1.0))):
                    return self._save(p,"REJECTED",now,reason="NET_RR_AT_FILL")
                p["net_rr_at_fill"] = reward/risk
                contract = p.get("risk_parameters") or {}
                if p["qty"]*entry < contract.get("min_notional",0):
                    return self._save(p,"REJECTED",now,reason="MIN_NOTIONAL")
                used = sum(q["risk_usd"] for q in opened)
                cluster = sum(q["risk_usd"] for q in opened if q["side"]==p["side"] and same_exposure(q,p))
                cash = self.db.execute("SELECT cash FROM paper_wallets WHERE name=?",(wallet,)).fetchone()[0]
                equity = cash + sum(q["unrealized"] for q in opened)
                contract_cap = (p.get("risk_parameters") or {}).get("max_leverage", 50)
                if not 1 <= p["leverage_setting"] <= min(50, contract_cap):
                    return self._save(p,"REJECTED",now,reason="INVALID_LEVERAGE")
                margin = entry*p["qty"]/p["leverage_setting"]
                maintenance_at_stop = maintenance(p, p["qty"], p["stop"])
                projected = equity-risk-used-sum(q["maintenance"] for q in opened)
                if (not 0 < risk <= p["budget"] <= 20 or used+risk>60 or cluster+risk>40
                        or not 10 <= p["budget"] <= 20
                        or projected <= maintenance_at_stop
                        or any(now-q["last"]>3 for q in opened)
                        or any(q["symbol"]==p["symbol"] for q in opened)
                        or equity <= sum(q["margin"] for q in opened)+margin+fee*entry*p["qty"]):
                    return self._save(p,"REJECTED",now,reason="RISK_OR_MARGIN")
                cost = entry*p["qty"]*fee
                p.update(entry=entry, risk_usd=risk, margin=margin, effective_leverage=entry*p["qty"]/equity,
                         mark_at=stamp if mark else None, maintenance=maintenance(p,p["qty"],mark or exit_px),
                         remaining=p["qty"], net=-cost, fees=cost, funding=0, unrealized=sign*((mark or exit_px)-entry)*p["qty"], simulated_filled_at=now)
                p.update(exit_legs=[])
                _excursion(p, exit_px, sign)
                self.db.execute("UPDATE paper_wallets SET cash=cash-? WHERE name=?",(cost,wallet))
                return self._save(p,"SIMULATED_FILLED",now,entry=entry)
            qty = p["remaining"]
            if funding and math.isfinite(funding[1]) and funding[0] > p.get("funded_at",p["simulated_filled_at"]) and funding[0]<=stamp and mark:
                flow = -sign*qty*mark*funding[1]
                p["funded_at"] = funding[0]
                p["funding"] += flow
                p["net"] += flow
                self.db.execute("UPDATE paper_wallets SET cash=cash+? WHERE name=?",(flow,wallet))
            elif funding and p.get("funded_at",p["simulated_filled_at"]) < funding[0] <= stamp:
                p["funding_gap"] = True
            _excursion(p, exit_px, sign)
            p["unrealized"] = sign*((mark or exit_px)-p["entry"])*qty
            p["mark_at"] = stamp if mark else None
            p["maintenance"] = maintenance(p,qty,mark or exit_px)
            opened = [q for q in self.active(wallet) if q["id"]!=key and q["state"]=="SIMULATED_FILLED"]
            cash,units = self.db.execute("SELECT cash,units FROM paper_wallets WHERE name=?",(wallet,)).fetchone()
            buffer = cash + p["unrealized"]-p["maintenance"]+sum(q["unrealized"]-q.get("maintenance",0) for q in opened)
            legs = []
            if mark and buffer<=0 and all(q.get("mark_at") and 0<=now-q["mark_at"]<=3 for q in opened):
                legs.append(("LIQ",qty,exit_px,exit_px))
            elif sign*(exit_px-p["stop"])<=0:
                legs.append(("SL",qty,exit_px,exit_px))
            else:
                legs = _exit_legs(p, sign, stamp, exit_px, exit_levels)
            previous_qty = qty
            if not legs:
                self.db.execute("UPDATE paper_trades SET body=? WHERE wallet=? AND id=?",(encode(p),wallet,key))
                return
            delta = 0.
            for reason,qty,price,executable in legs:
                cost = qty*fee*price
                delta += sign*qty*(price-p["entry"])-cost
                p["remaining"] = max(0.,p["remaining"]-qty)
                p["fees"] += cost
                p.setdefault("exit_legs",[]).append(dict(reason=reason,at=now,price=price,
                                                        qty=qty,fee=cost,vwap=executable))
            p["net"] += delta
            cash += delta
            self.db.execute("UPDATE paper_wallets SET cash=? WHERE name=?",(cash,wallet))
            if p["remaining"]>1e-10:
                p["unrealized"] *= p["remaining"]/previous_qty
                p["maintenance"] = maintenance(p,p["remaining"],mark or exit_px)
                p["margin"] *= p["remaining"]/previous_qty
                return self._save(p,"SIMULATED_FILLED",now,reason=reason,qty=qty,price=price)
            p.update(outcome=reason,realized_r=p["net"]/p["risk_usd"],exit=price)
            if cash<=500 and not opened:
                amount = 1000-cash
                self.db.execute("INSERT INTO paper_topups VALUES(?,?,?,?)",(wallet,key,amount,now))
                self.db.execute("UPDATE paper_wallets SET cash=1000,units=? WHERE name=?",
                                (units*1000/cash if cash>0 and units else None,wallet))
            return self._save(p,"CLOSED",now,reason=reason,price=price)

    def summary(self, wallet):
        cash,units = self.db.execute("SELECT cash,units FROM paper_wallets WHERE name=?",(wallet,)).fetchone()
        topups = [dict(r) for r in self.db.execute("SELECT * FROM paper_topups WHERE wallet=? ORDER BY at DESC",(wallet,))]
        injected = 1000+sum(r["amount"] for r in topups)
        active = self.active(wallet)
        equity = cash+sum(p.get("unrealized",0) for p in active)
        coins = [dict(r) for r in self.db.execute("""
            WITH settled AS (
                SELECT symbol, json_extract(body,'$.net') pnl,
                    coalesce(json_extract(body,'$.post_fill_gap'),0) gaps,
                    coalesce(json_extract(body,'$.funding_gap'),0) funding_gaps
                FROM paper_trades WHERE wallet=? AND state='CLOSED'
            )
            SELECT symbol, sum(NOT (gaps OR funding_gaps)) n,
                sum(CASE WHEN gaps OR funding_gaps THEN 0 ELSE pnl END) net,
                sum(pnl>0 AND NOT (gaps OR funding_gaps)) wins,
                sum(gaps) gaps, sum(funding_gaps) funding_gaps, sum(gaps OR funding_gaps) uncertain
            FROM settled GROUP BY symbol""",(wallet,))]
        invalid = self.db.execute("""SELECT count(*) FROM paper_trades
            WHERE wallet=? AND state IN ('DATA_GAP','AMBIGUOUS','INVALIDATED','REJECTED')""",(wallet,)).fetchone()[0]
        uncertain = sum(c["uncertain"] for c in coins)
        return dict(wallet=wallet,invalid=invalid,uncertain=uncertain,equity=equity,cash=cash,injected=injected,net=equity-injected,
                    nav=equity/units if units else None,positions=active,coins=coins,topups=topups)
