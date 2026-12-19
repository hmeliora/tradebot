# Binh Phap V2 — Technical Architecture Specification

## 1. System Overview & Design Principles
**Binh Phap V2** is a modular, production-first algorithmic trading & signal platform for **Crypto Futures & Spot** built on a unified multi-strategy core.

Core engineering tenets:
- **Deterministic Math for Money, Optional Fail-Safe AI for Context:** All pricing, L2 VWAP, fee math, position sizing, stop-loss placement, and emergency liquidation guards are 100% deterministic. The optional AI Advisor runs out-of-band on approved signals only and fails open (falls back to pure quantitative trade tickets on timeout/error).
- **Single Codebase, Four Execution Modes:** `backtest` -> `paper` -> `signal` (Telegram actionable trade tickets for manual execution, e.g., 0% MEXC Web/App) -> `live` (explicit opt-in).
- **Configuration-Driven:** Exchange fees, risk limits, watchlists, and strategy parameters live in `config/*.yaml` and `.env`, never hardcoded in business logic.
- **Process Isolation & Observability:** CPU-bound backtests execute off the async event loop (worker executor), SQLite runs in `WAL` mode behind an abstract `StorageRepository` (PostgreSQL/TimescaleDB upgrade ready), and every decision emits structured audit logs.

---

## 2. High-Level Architecture & Data Flow

```text
+-----------------------------------------------------------------------------+
|                         EXTERNAL MARKET VENUES                              |
|  MEXC (Spot/Fut) | Bybit (UTA/Fut) | Binance (Fut) | OKX (UTA/Fut) | DEX*   |
+------------------------------------+----------------------------------------+
                                     | CCXT Async (L2 Book, Funding, OHLCV)
                                     v
+-----------------------------------------------------------------------------+
|                        MARKET DATA HUB (exchanges/)                         |
|  Normalized Snapshots + Synthetic Fallback Mode (Offline / Rate-Limit Safe) |
+-------------------+------------------------------------+--------------------+
                    |                                    |
                    v                                    v
+---------------------------------------+  +----------------------------------+
|     5 REAL-WORLD DEFENSE LAYERS       |  |     MARKET REGIME DETECTOR       |
| 1. L2 Orderbook VWAP & 24h Vol Filter |  |  ADX + ATR% -> Trending/Ranging/ |
| 2. Normalized Funding (1h/2h/4h/8h)   |  |  High-Volatility Classification  |
| 3. Legging Guard & Auto Emergency     |  +-----------------+----------------+
| 4. Max Spread Anomaly Guard (>5% Red) |                    |
| 5. Break-Even Payback & Net Edge      |                    v
+-------------------+-------------------+  +----------------------------------+
                    |                      |   DIRECTIONAL / SCALP / RANGE    |
                    v                      |  - H1+M15 Trend / Breakout       |
+---------------------------------------+  |  - M5 Trend-Aligned Maker Scalp  |
|     SMART ARBITRAGE V2 ENGINE         |  |  - M15 Mean Reversion (Sideways) |
|  Tier 1: Same-Ex UTA | Tier 2: MEXC   |  +-----------------+----------------+
|  Spot 0% + Fut Short | Tier 3: Cross  |                    |
+-------------------+-------------------+--------------------+
                    |   Unified TradeSignal / TradeTicket    |
                    +-------------------+--------------------+
                                        v
+-----------------------------------------------------------------------------+
|                 ISOLATED RISK MANAGER & GLOBAL KILL SWITCH                  |
|  1% Risk Sizing | Hard SL Enforcement | Daily Max Loss | Leverage Caps      |
+------------------------------------+----------------------------------------+
                                     |
        +----------------------------+----------------------------+
        v                            v                            v
+------------------+      +---------------------+      +----------------------+
|  PAPER ENGINE    |      | TELEGRAM COPILOT    |      |  BACKTEST WORKER     |
| L2 VWAP Fills +  |      | Trade Tickets +     |      | Anti-Lookahead Bar   |
| Conservative Lim |      | Optional AI Brief + |      | Close M5 vs M15 vs   |
| Emergency Close  |      | /status /closeall   |      | Range Benchmarking   |
+--------+---------+      +---------------------+      +----------------------+
         |
         v
+-----------------------------------------------------------------------------+
|         SQLITE WAL REPOSITORY + FASTAPI SERVER + PURE-WHITE WEB UI          |
+-----------------------------------------------------------------------------+
```

---

## 3. Exchange Fee Truth & Strategy Routing
- **MEXC Spot API:** `0.00%` Maker / `0.05%` Taker.
- **MEXC Futures API:** `0.06%` Maker / `0.08%` Taker (overrides 0% Web promo). **No official Futures Testnet** -> handled via high-fidelity local `PaperTradingEngine`.
- **Bybit / Binance / OKX Futures API:** `0.02%` Maker / `0.05%–0.055%` Taker.
- **Legal Fee Optimization:**
  - **Tier 1 (Safest):** Same-exchange Spot + Short Futures on Unified Margin (Bybit UTA / OKX).
  - **Tier 2 (0% Spot Fee):** Buy Spot MEXC (`0%` Maker) + Short Futures Binance/Bybit (`0.02%` Maker) -> `0.04%` round-trip Maker fee. High-APR MEXC Futures opportunities trigger **Semi-Auto Telegram Alerts** with pre-calculated size/prices for 0%-fee manual entry on MEXC Web/App.
  - **Tier 3 (Dual Yield):** Cross-exchange Altcoin Futures Spread + Funding differential.

---

## 4. Five Mandatory Defense Layers (Binh Phap V2+)
1. **Layer 1 — L2 Orderbook VWAP & Volume Filter (`defenses/orderbook_vwap.py`):** Never uses `last_price`. Walks live L2 bids/asks for exact trade notional (`$200/$500/$1,000+`), computes effective VWAP & slippage in bps, and enforces minimum 24h volume (`$5M` default).
2. **Layer 2 — Normalized Funding Interval (`defenses/funding_normalizer.py`):** Converts heterogeneous funding cycles (`1h / 2h / 4h / 8h`) into standardized 24h yield and annualized APR, tracks countdown minutes, and computes a historical stability score to reject 1-period funding traps.
3. **Layer 3 — Legging Guard & Auto Emergency Close (`defenses/legging_guard.py`):** Enforces a deterministic multi-leg execution state machine (Maker thin-leg first -> instant hedge on liquid leg -> timeout rollback) and monitors liquidation distance (auto emergency close of BOTH legs if either leg comes within `20%` of liquidation price).
4. **Layer 4 — Max Spread Anomaly Guard (`defenses/anomaly_guard.py`):** Any spread exceeding `5.0%` (typical signature of suspended deposits/withdrawals or oracle desync) automatically blocks auto-execution and dispatches a RED anomaly alert.
5. **Layer 5 — Break-Even Payback & Net Edge (`defenses/payback_analyzer.py`):** Computes exact round-trip fees (entry + exit) + L2 slippage from exchange configs and verifies how many funding cycles are needed to break even (`<= 4` cycles default) before approving an arbitrage ticket.

---

## 5. Security, Reliability & Operational Guardrails
- **Secrets:** Never committed. API keys loaded strictly from environment variables (`.env`), exchange keys must disable Withdrawals and enforce IP whitelisting in production.
- **API Auth:** All mutating endpoints (`POST /api/risk/kill-switch`, `/api/paper/open`, `/api/paper/close`, `/api/system/mode`, `/api/telegram/test`) require `X-API-Token` header verification using constant-time comparison (`hmac.compare_digest`).
- **Telegram Auth:** Strict numeric allowlist (`TELEGRAM_ALLOWED_USER_IDS`) drops unauthorized commands silently and logs security audit events.
- **UI Theme Standard:** Institutional Pure-White (`#FFFFFF`) surface design with crisp borders, tabular numeric typography, XSS-safe DOM rendering, and TradingView Lightweight Charts.
