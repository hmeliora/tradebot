# Nghiệm thu Sniper v8.0 • 20/12/2026

## 1. Phạm vi và thay đổi

Chỉ v8.0. Giữ 19 setup chính, 3 Counter-Trend Shadow và 3 Directional. Đường dẫn mã nguồn dưới đây tính từ `src/binhphap/`. Số dòng theo bản làm việc khi nghiệm thu. Bảng mô tả phần sửa lượt này, tách khỏi thay đổi có sẵn trong workspace.

| Mục | File và dòng | Thay đổi chính | Test trong tests/test_entry_guard.py |
|---|---|---|---|
| 1 | sniper/entry_guard.py 77–106 | Tính độ sâu trước MMR. Giá trị tại SL từ N × (1 − d) thành N × (1 − sign × d), sign Long +1 và Short −1. Trừ phí hai chiều và tác động độ sâu hai chiều khỏi equity. | 402–421 |
| 2 | .env.example 90–92 ở gốc, config/settings.py 159–160, api/server.py 448–451, sniper/entry_guard.py 72–106 | Bỏ cấu hình sàn tối thiểu 50×. Giữ tương thích tham số cũ nhưng bỏ qua. Cross từ bắt buộc bằng 50× thành 1–50× kèm kiểm tra đủ ký quỹ và phí mở. | 135–137, 413–421 |
| 3 | sniper/cross_paper.py 13, 130, 257–336 | Giới hạn 1 vị thế. Sổ thiếu trả MARKET_DATA_UNAVAILABLE. Bỏ phép suy LIQ từ giá cuối sổ. Chỉ Mark Price đủ mới xác nhận LIQ. Giữ trigger SL/TP ở giá tốt nhất khi chưa đủ lượng đóng. LIQ xác nhận trước lúc thoát được ưu tiên. | 182–205, 301–333, 424–432 |
| 4 | sniper/detector.py 3655–3673, 3694–3731, api/server.py 1706–1712, 1744–1745, 1829–1848, 1907–1952, storage/sqlite_repo.py 1070–1084 | Sau phạt xung đột, chênh ≤3 điểm khóa cả hai, lớn hơn chỉ xét bên mạnh. Khóa trước Cross và gửi tay. Ghi retry_blocked cho phiếu chưa gửi còn trong cửa sổ để tránh gửi lại sau vòng quét. | 456–477 |
| 5 | api/server.py 1334–1355, 1384–1402, 1424–1425, 1493–1503, 1911 | prefer_live=False trả danh sách rỗng trước mọi thao tác. BTC giả dừng vòng, M1 giả bỏ coin, bỏ snapshot giả, chỉ dùng H1 khớp nguồn. Test gửi bù cũ ở tests/test_intel_and_sniper_v2.py 2124, 2139, 2145 dùng prefer_live=True với dữ liệu, Telegram và entry đều được mock. | 481–494 |
| 6 | api/server.py 1683–1695 | Bọc từng tác vụ quét, log symbol và traceback, bỏ retry của coin lỗi trong vòng đó. | 498–515 |
| 7 | sniper/models.py 36–45, 125, storage/sqlite_repo.py 228–231 | cost_source tính từ cost_bps trên phiếu, kết quả và cột SQLite. NULL thành FEE_ASSUMED_FALLBACK, kể cả 0 bps tường minh vẫn thuộc COST_BPS_ESTIMATE. Giữ nguyên tracker.py 222, 269. | 518–538 |
| 8 | Xem bảng 9 ca bên dưới | 6 ca đạt và 3 xfail nghiêm ngặt theo mốc. | — |

### Mẫu đối soát MMR

Short 100 → 106, N = 1.000, equity = 65, MMR = 0,5%, sổ một mức mỗi bên có đủ lượng nên tác động độ sâu bằng 0.

| Phí mỗi chiều | Phí tổng | Equity sau SL | Ký quỹ duy trì | Quyết định |
|---|---:|---:|---:|---|
| 0 | 0 | 5,00 | 5,30 | BLOCKED |
| 0,05% | 1,03 | 3,97 | 5,30 | BLOCKED |

Long 100 → 94 có ký quỹ duy trì 4,70. Test 20× kiểm tra cả sổ đủ ở giá tốt nhất và trường hợp tác động độ sâu làm mất đệm vốn. Trượt giá thoát dùng độ sâu hiện tại làm ước lượng. Trần động từng hợp đồng và sizing động chưa triển khai.

## 2. Kiểm thử

- `.venv/bin/python -m pytest -q --tb=short -rx` chạy 211 ca trong 9,24 giây. 201 ca gốc gồm 198 đạt và 3 xfail. 10 ca mới đều đạt. Tổng 208 đạt, 3 xfail, 0 lỗi ngoài dự kiến. Một cảnh báo urllib3 do Python dùng LibreSSL 2.8.3.
- `.venv/bin/python -m pytest -q tests/test_countertrend.py` đạt 25/25, đã tính trong tổng trên.
- Chạy riêng 3 ca với `--runxfail` tái hiện đúng 3 lỗi bên dưới. Khi một ca xfail chạy thành công, strict=True sẽ báo XPASS làm bộ test thất bại để nhắc gỡ đánh dấu.
- `git diff --check` sạch.

## 3. Đối chiếu 9 lỗi gốc

| Ca | Vị trí trong tests/ | Kết quả và nguyên nhân |
|---|---|---|
| TP1 False LONG | test_causal_sniper_profile.py 55–69 | Đạt. (2 − 0,02) / 6 = 0,33R, kiểm tra cờ fallback |
| TP1 False SHORT | cùng vị trí | Đạt. Lãi gộp 2, phí khứ hồi 0,02 trên giá vào 100 |
| TP1 True LONG | cùng vị trí | Đạt. Đóng hết tại TP1 dù đi tiếp qua TP2 |
| TP1 True SHORT | cùng vị trí | Đạt. Không cộng TP2, kiểm tra fallback |
| Tự khóa legacy | test_causal_sniper_profile.py 143–151 | Đạt. Đổi low/high 96/104 thành 93/101, xác nhận từng HIT_SL trước kiểm tra cô lập phiên bản |
| Telegram /why | test_intel_and_sniper_v2.py 1096–1104 | Đạt. Fixture và kỳ vọng theo 68/100 như api/server.py 2321. 80 là ngưỡng A+ |
| Restart | test_causal_sniper_profile.py 112–133 | xfail v8.4. High 101,1 chưa chạm TP 102, không có kết quả để next() lấy |
| Polymarket | test_intel_and_sniper_v2.py 131–200 | xfail v8.3. Cảnh báo vẫn giữ size_cap_multiplier = 1 |
| Hot coin hack | test_v40_quant_predator.py 156–197 | xfail v8.3. BADCOIN vẫn được chọn khi cảnh báo chưa khóa giao dịch |

## 4. Cách ly và giới hạn nghiệm thu

- sniper/models.py 25 chuyển nhãn phiên bản sang v8.0. storage/sqlite_repo.py 136, 186–236, 494–501, 667–668, 808–817, 936–1469 dùng ba bảng riêng cross_paper_events_v8, sniper_signals_v8 và sniper_outcomes_ledger_v8. api/server.py 1503 tách khóa counter:v8.0. Lần khởi động v8 đầu tiên dùng lịch sử và ví mô phỏng mới. Không chuyển vị thế v7 đang mở sang v8.
- Kiểm thử SQLite tạm có ba bảng cũ chứa dữ liệu đánh dấu v7, kiểm tra sau khởi tạo, ghi và reset v8. Không chạy chuyển đổi trên cơ sở dữ liệu thật, không kiểm kê từng hàng của ví thật. Các bảng cũ vẫn dành cho đối chứng.
- Không chạy dịch vụ live, không gửi Telegram thật, không đặt lệnh. MAX_OPEN_POSITIONS = 1. Mức chênh 3 điểm là lựa chọn triển khai ban đầu, chưa được hiệu chuẩn trên dữ liệu ngoài mẫu.
