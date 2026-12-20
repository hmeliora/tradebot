# Sniper v8.8 — báo cáo kiểm thử cục bộ ngày 20/12/2026

**251 bài đạt, 0 lỗi kiểm thử.** Phạm vi gồm kiểm thử tự động, dữ liệu giả lập và phát lại ngoại tuyến. Chưa nghiệm thu kết nối trực tiếp, độ trễ thực tế hoặc hiệu quả giao dịch. Xem thêm [mốc v8.0](SNIPER_V8_0_ACCEPTANCE.md).

## Sáu luồng đã tích hợp

| Luồng | Điểm kiểm tra chính | Mã nguồn |
|---|---|---|
| Dữ liệu thị trường | WebSocket gộp, xác nhận đăng ký, kết nối lại, nến đóng, CVD, kiểm tra thông số hợp đồng | [Stream](../src/binhphap/intel/realtime_stream.py), [CCXT](../src/binhphap/exchanges/ccxt_adapter.py) |
| Ra quyết định | Điều phối song song theo cặp, xét bối cảnh, xung đột và chi phí | [Runtime](../src/binhphap/sniper/runtime.py), [Policy](../src/binhphap/sniper/policy.py), [Detector](../src/binhphap/sniper/detector.py) |
| Ví mô phỏng | Trạng thái khớp, giới hạn rủi ro, chốt từng phần, sổ nạp bù | [Portfolio](../src/binhphap/sniper/portfolio.py) |
| Giao diện | Kim đồng hồ, bốn thành phần điểm, ba ví, chi tiết từng coin, phí từng cặp | [Giao diện](../web/index.html), [Logic hiển thị](../web/app.js) |
| Đánh giá | Phát lại quyết định, chia mẫu theo thời gian, đối chiếu AI và phiên bản | [Evaluation](../src/binhphap/sniper/evaluation.py) |
| Rà soát tích hợp | Xem trước và cooldown, gửi lỗi hoặc chưa rõ, khóa khẩn cấp, thiếu funding | [Kiểm thử tích hợp](../tests/test_sniper_v88.py), [API](../src/binhphap/api/server.py) |

## Một tín hiệu đi qua hệ thống như thế nào

1. Khi M1 đóng, hệ thống xét các nến đã hoàn tất. M3 và M5 được tổng hợp từ M1. M1 có thể ra quyết định riêng. M15, H1 và bối cảnh BTC hỗ trợ đánh giá. Tối đa sáu tác vụ xử lý coin song song, mỗi coin có thời hạn 14 giây.
2. Bộ phát hiện xét 19 setup chính. Ba setup ngược xu hướng được theo dõi riêng ở chế độ Shadow. Sáu chiều bối cảnh gồm hướng, cấu trúc, biến động, độ nén, thanh khoản và động lượng. Khi khung lớn bất đồng, các trường hợp cần theo dõi được chuyển sang Shadow. Tin tức có ba mức CLEAR, WARN và HARD_BLOCK. Dữ liệu tin quá 15 phút không đủ điều kiện.
3. So sánh hai sổ lệnh Binance và MEXC, kiểm tra chênh giá, spread, độ sâu, quy cách hợp đồng và phí. TP/SL dựa trên cấu trúc và ATR. Bộ lọc loại dừng lỗ quá gần hoặc quá xa, kiểm tra R gộp sau chi phí và tìm kích thước theo độ sâu. Trong mục **Phí MEXC Web/App và rủi ro**, nhập phí taker một chiều theo dạng `SOL/USDT = <số bps>`. Một bps bằng 0,01%. Cấu hình `SNIPER_WEB_FEES_BPS` đang trống. Cặp chưa có phí xác minh bị chặn.
4. Lưu ảnh chụp đầu vào và thời điểm dữ liệu sẵn có. Xem trước không tiêu hao lượt gửi. Telegram gom trong 80 ms, áp dụng ngưỡng cấu hình và cooldown từng cặp. Chỉ ghi Telegram Paper khi xác nhận gửi thành công. Lỗi chắc chắn giải phóng khóa, kết quả chưa rõ giữ khóa để tránh gửi trùng. AI phản hồi sau dựa trên cùng ảnh chụp. Algorithm Paper gom 800 ms để xếp hạng độc lập.
5. Mỗi ví Algorithm, Telegram và Research khởi tạo riêng 1.000 USDT. Không cộng ba ví thành một tài khoản. Trần đòn bẩy bằng mức thấp hơn giữa 50× và giới hạn hợp đồng. Ngân sách mỗi lệnh 10–20 USDT, trần cùng chiều trong cụm 40 và tổng 60. Khi không còn vị thế và vốn còn tối đa 500, giao dịch SQLite nguyên tử ghi khoản nạp về 1.000. Lãi ròng bằng vốn hiện tại trừ toàn bộ vốn đã cấp.
6. Theo dõi giá sau khi duyệt hoặc gửi. Tín hiệu được gửi chưa đồng nghĩa đã khớp. Khoảng trống dữ liệu trên 8 giây trước khớp bị đánh dấu. Sau khớp, theo dõi SL, thời hạn, TP từng phần và hòa vốn có đệm phí. Dữ liệu funding thiếu được ghi nhận và loại khỏi đánh giá hợp lệ.
7. Gom cụm theo thời gian và chiều để giảm đếm trùng. Các trạng thái gồm LEARNING, ACTIVE, CAUTION, SHADOW, SUSPENDED và RECOVERY. Khóa kỹ thuật cần được gỡ thủ công. Điểm Setup, Context, Execution và Historical Edge chưa được hiệu chỉnh thành xác suất thắng.

## Bằng chứng và giới hạn

- Chạy `.venv/bin/python -m pytest -q --tb=short` đạt 251/251 trong 9,93 giây. Chạy riêng `tests/test_countertrend.py` đạt 25/25, đã nằm trong tổng trên. Có một cảnh báo urllib3 v2 do Python 3.9 dùng LibreSSL 2.8.3. Cần kiểm tra lại TLS trong môi trường triển khai.
- `node --check web/app.js` và `git diff --check` đạt. Dashboard đã được thử với DOM mô phỏng. Phần nhập phí có kiểm thử API và kiểm tra cú pháp. Chưa kiểm tra trực quan toàn trang trên trình duyệt thật.
- Một ca Squeeze M5 bằng nến tổng hợp đi qua bộ phát hiện thật và phát lại được. Một số bài hồi quy gọi thẳng luồng cũ để giữ kiểm tra v8.0. Luồng mới có bài kiểm thử riêng. Báo cáo cũ và sổ mới tách biệt.
- API có xác thực hỗ trợ `GET /api/sniper/v8/replay?snapshot_id=...` và `GET /api/sniper/v8/evaluation?cutoff=...` với mốc Unix. Phát lại kiểm tra quyết định và sizing theo dữ liệu đã lưu. Không tái tạo đầy đủ hàng đợi khớp, phí thanh lý, lịch sử funding hay phản hồi mô hình bên ngoài. Giá mô phỏng được lấy mẫu, có thể bỏ qua biến động giữa hai lần đọc.
- Cơ sở dữ liệu cục bộ tại lúc kiểm tra chỉ có một kết quả v7 và chưa có sổ v8.8. Trạng thái đánh giá là **INSUFFICIENT_DATA**. Cần ít nhất 30 cụm mới, 30 kết quả v7, bản phát lại đầy đủ và kiểm tra tính toàn vẹn đạt. Khi đủ điều kiện, báo cáo vẫn chỉ mang tính mô tả. Advisory dùng cùng kết quả giao dịch với nhóm Code Only ghép cặp, chưa đo tác động của việc người dùng làm theo AI.
- P95 mục tiêu cho M1, M3, M5 lần lượt là 5, 10, 15 giây. Cách đo hiện tại lấy thời gian từ sự kiện đến xác nhận gửi trong tối đa 1.000 bản ghi Telegram Paper gần nhất. Cần đo riêng các lần gửi lỗi và bị bỏ qua trước khi kết luận về độ tin cậy.
- Chưa khởi động dịch vụ thật, gửi Telegram thử vào kênh chính, đặt lệnh thật hay thay đổi phí trong môi trường đang dùng. Đợt tiếp theo cần phí đã xác minh, chạy Paper với dữ liệu trực tiếp và đối chiếu độ trễ cùng sổ khớp trước khi đánh giá ngoài mẫu.
