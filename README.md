# Trade Pro Max — Multi-Agent Crypto Futures Arbitrage & Multi-Regime Desk

Hệ thống Algo Trading & Signal Copilot cho **Crypto Futures / Spot** (5 sàn: **MEXC, Bybit, Binance, OKX, Hyperliquid**) thiết kế theo chuẩn **Production-First**, hỗ trợ **4 chế độ trên 1 codebase**:

`Backtest` → `Paper` (giả lập khớp theo sổ lệnh L2 thật, \$0 rủi ro) → `Signal / Semi-Auto` (bắn phiếu lệnh Telegram kèm giá & khối lượng tính sẵn để tự bấm tay hưởng `0%` phí MEXC Web/App) → `Live` (khóa mặc định, chỉ mở khi opt-in rõ ràng).

---

## Sniper · Phân tích và cảnh báo

Bật Sniper để quét M1, M3 và M5. Phiếu hiển thị vùng entry, TP, SL, thời hạn và lý do chọn tín hiệu. Ngưỡng mặc định là 70 điểm, có thể đổi trong phần cài đặt. Phí và khối lượng tham chiếu dùng để đánh giá thanh khoản và R:R.

Sniper chỉ lưu phân tích và gửi cảnh báo. Không mở lệnh, theo dõi vị thế hay tính số dư ví. Kết quả mô phỏng đã đóng từ bản cũ vẫn có thể xem trên phiếu lịch sử. Các vị thế mô phỏng còn mở ở thời điểm cập nhật sẽ ngừng được theo dõi.

Xem thống kê tại `/api/sniper/analysis` hoặc gửi `/score` trên Telegram. Các chế độ Paper và Live của những mô-đun khác hoạt động độc lập.

## Tính năng cốt lõi Giai đoạn 1

### 1. Tab 1 — Smart Arbitrage V2 (3 Cấp Độ + 5 Lớp Phòng Thủ Thực Chiến)
- **Cấp 1 (Unified Margin — An toàn nhất):** Same-Exchange Spot + Short Futures trên Bybit UTA / OKX.
- **Cấp 2 (Tối ưu phí hợp pháp):** Spot MEXC (`0%` Maker) + Short Futures Binance/Bybit/OKX (`0.02%` Maker) → tổng phí khứ hồi `0.04%`. Kèo Funding quá cao trên MEXC Futures tự gắn cờ **Semi-Auto Alert** để bấm tay trên MEXC Web/App hưởng `0%` phí.
- **Cấp 3 (Ăn kép):** Cross-Exchange Altcoin Futures Spread + Funding differential.
- **5 Lớp Phòng Thủ Bắt Buộc:**
  1. **L1 — L2 Orderbook VWAP & Volume 24h Filter:** Không dùng `Last Price`, tính giá khớp thực từ sổ lệnh L2 theo đúng size vốn (`$200/$500/$1,000+`) + lọc thanh khoản.
  2. **L2 — Normalized Funding Interval:** Chuẩn hóa chu kỳ `1h / 2h / 4h / 8h` về lợi suất 24h, APR, countdown và điểm ổn định Funding lịch sử.
  3. **L3 — Legging Guard & Auto Emergency Close:** State Machine Maker-Taker cho lệnh 2 chân + tự động đóng đồng thời cả 2 chân nếu bất kỳ chân Futures nào tiến vào ngưỡng cách giá thanh lý `≤ 20%`.
  4. **L4 — Max Spread Anomaly Guard:** Spread `> 5%` tự động chặn auto-entry và phát **RED ALERT**.
  5. **L5 — Break-Even Payback & Net Edge:** Tính tổng phí + trượt giá 2 chiều (vào + ra) và số chu kỳ Funding cần giữ để hoàn vốn.

### 2. Tab 2 — Multi-Regime Directional, Maker Scalp & Mean Reversion + Backtest Đối Chứng
- **Market Regime Detector:** Tự phân loại `TRENDING` / `RANGING` / `HIGH_VOLATILITY` bằng `ADX + ATR% + EMA`.
- **3 Chiến lược đối chứng trực diện trên cùng dữ liệu (chống Look-ahead Bias, trừ đủ phí & trượt giá):**
  1. `H1 + M15` Trend / Breakout (EMA + Donchian + Supertrend + Volume + ATR Trailing Stop)
  2. `M5` Trend-Aligned Maker Scalp (lọc xu hướng `H1` + lệnh Limit/Maker + bộ lọc `ATR / Fee ≥ 5x`)
  3. `M15` Mean Reversion / Range (chỉ kích hoạt khi `ADX` thấp / Sideways, Hard Stop Loss theo ATR)
- Biểu đồ **TradingView Lightweight Charts** trên nền **trắng tinh (`#FFFFFF`)** so sánh đồng thời 3 đường cong vốn (Equity Curves).

### 3. Risk Manager tách riêng, Telegram Copilot & Optional Fail-Safe AI Advisor
- **Risk Manager:** Auto sizing `1%` rủi ro/lệnh, Hard Stop Loss bắt buộc, Daily Max Loss Limit (`3%` tự khóa bot), giới hạn đòn bẩy (`≤ 3x` cho Arb), nút **KILL SWITCH** toàn cục.
- **Telegram Bot:** Gửi **Actionable Trade Ticket** + lệnh điều khiển từ xa `/status`, `/top`, `/pnl`, `/pause`, `/resume`, `/closeall` (bảo vệ bằng `TELEGRAM_ALLOWED_USER_IDS`).
- **AI Advisor (Tùy chọn, Fail-safe):** Hỗ trợ Gemini / OpenAI-compatible / Ollama local để tóm tắt bối cảnh kèo 3 dòng ngay trong Telegram và nhận xét tổng kết Backtest — lỗi/timeout không bao giờ làm chậm hay treo hệ thống.

---

## Khởi chạy nhanh

### Trên Windows (PowerShell hoặc nhấp đúp `.bat`)
- **Cách 1 (1 cú nhấp đúp):** Nhấp đúp file `scripts\run_windows.bat` (tự tạo `.venv`, cài thư viện lần đầu, tạo `.env` và tự mở trình duyệt tại `http://127.0.0.1:8000`).
- **Cách 2 (PowerShell):**
  ```powershell
  powershell -ExecutionPolicy Bypass -File .\scripts\run_windows.ps1
  ```
*(Yêu cầu cài sẵn Python 3.10–3.12 trên Windows và tích chọn **Add Python to PATH**).*

### Trên macOS / Linux
```bash
cp .env.example .env
./scripts/run_dev.sh
```

### Trên Linux VPS 24/7 (Docker)
```bash
cp .env.example .env
# Đổi APP_ENV=prod và đặt DASHBOARD_API_TOKEN >= 24 ký tự
docker compose up -d --build
```

Mở trình duyệt tại: **http://127.0.0.1:8000**

## Chạy bộ kiểm thử (Unit + Integration)

```bash
.venv/bin/pytest -v tests
```

## Tài liệu kỹ thuật
Xem chi tiết luồng dữ liệu, 5 lớp phòng thủ và mô hình bảo mật tại [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md).
