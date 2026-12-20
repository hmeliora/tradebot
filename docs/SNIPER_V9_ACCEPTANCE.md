# Sniper v9.0 — nghiệm thu kỹ thuật cục bộ ngày 20/12/2026

**273/273 bài đạt trong 10,25 giây**, tăng 22 ca so với mốc 251. Counter-Trend đạt 25/25, đã tính trong tổng. Có một cảnh báo tương thích urllib3 v2 và LibreSSL 2.8.3. Kiểm tra cú pháp JavaScript và khoảng trắng Git đạt. Trong quá trình tích hợp có một lượt 5 lỗi do tham chiếu biến ngoài phạm vi ở hàm đọc thẻ. Đã gỡ đoạn gọi thừa và chạy lại toàn bộ.

## Cập nhật ngày 21/12/2026

Kèo mới mang dấu `TP1_FULL` đóng toàn bộ tại TP1 ở cả ba ví mô phỏng. R:R ròng dùng riêng TP1 sau phí và tác động giá. Các bản ghi cũ giữ nguyên quy tắc khi phát tín hiệu. Với ví dụ bên dưới, kèo mới chốt cả 8 đơn vị tại 102 khi có đủ thanh khoản, vẫn đánh dấu khoảng trống dữ liệu nếu thiếu báo giá.

Telegram và biểu đồ chỉ hiện TP2 tham khảo khi mục tiêu xa hơn TP1, M3/M5/M15/H1 đồng hướng, động lượng tăng tốc đúng chiều trong 3 phút, CVD 60 giây cùng chiều, không có bẫy hoặc cảnh báo tin tức. Xét tối đa 20 khoảng M1 đã đóng không chồng lấn, mỗi khoảng dài bằng thời gian giữ tối đa. Cần có ít nhất 5 khoảng và ít nhất một nửa có biên độ đúng chiều đủ tới TP2 tính theo tỷ lệ. Đây là bộ lọc hiển thị, chưa được hiệu chuẩn thành xác suất.

## Phép thử lịch sử với lệnh chia hai phần

Kịch bản LONG giả lập tại 100, SL 99, TP1 102, TP2 105, khối lượng 8, phí giả lập 0,05% mỗi chiều. Khớp giây 103, không có báo giá giây 104, giây 133 nhận giá 106. Phiên bản trước đưa +5,315R vào mẫu. Phiên bản mới ghi một sự kiện POST_FILL_DATA_GAP, tạm quyết toán 4 đơn vị tại 102 và 4 tại 105 theo giả định đã đặt lệnh giới hạn. Không suy đoán đường đi giá giữa hai lần quan sát. Thẻ hiển thị AMBIGUOUS. Không cộng giao dịch vào số thắng, EV, học theo cụm hoặc kiểm chứng cuốn chiếu. Ví vẫn phản ánh kết toán mô phỏng, vì vậy số dư có thể khác tổng lãi lỗ của các giao dịch đủ dữ liệu.

## Sáu luồng

1. [Ví Paper](../src/binhphap/sniper/portfolio.py) đánh dấu mất giá trên 8 giây sau khi khớp và tách phí, khối lượng, giá từng chặng. Hai chặng dùng tuần tự độ sâu sổ lệnh, tránh dùng lại cùng lượng thanh khoản. MFE và MAE là biên độ lãi lỗ ròng theo R trên các báo giá quan sát được. Thiếu lịch funding hoặc không đủ bằng chứng ghi phí tại kỳ đến hạn sẽ loại mẫu có cờ funding_gap.
2. [Xu hướng](../src/binhphap/sniper/trend.py) dùng nến đóng M1/M3/M5 với M15 và H1 bổ trợ. Bộ phát hiện và bộ kiểm duyệt dùng chung bối cảnh. Có EMA9/21, ATR, ADX14, cấu trúc đỉnh đáy, BOS/CHoCH qua giá đóng cửa so với 12 nến, xác nhận hướng qua hai nến. Chín pha gồm nén, mở rộng, đi ngang, tăng, giảm, hồi, chuyển pha, kiệt lực và biến động cực mạnh. Tuổi pha hiển thị tới 12+ nến M1.
3. [Nghiên cứu](../src/binhphap/sniper/research.py) thêm ba họ EMA9 Reclaim, Break Retest, Range Sweep, mỗi họ có LONG và SHORT. Chỉ ghi Research sau khi qua kiểm tra. Không tham gia hợp điểm hay tranh hướng với tín hiệu chính. [Bộ lọc](../src/binhphap/sniper/policy.py) chuyển tín hiệu có cảnh báo theo chiều sang quan sát, bao gồm bẫy phá biên, đuổi giá, kiệt lực, khối lượng bất thường, rút tường lệnh và sốc BTC. Đây là dấu hiệu theo quy tắc, không xác nhận hành vi thao túng.
4. [Rủi ro](../src/binhphap/sniper/exposure.py) giữ trần 40 USDT cùng chiều và 60 USDT toàn ví. Kiểm tra khi xếp hạng Algorithm và khi khớp Paper. Xét cùng cụm cũ, cách nhau tối đa 300 giây hoặc tương quan lợi suất M1 từ 0,8 với ít nhất 30 mốc trùng trong tối đa 60 quan sát. Cũng gom khi hai tương quan với BTC cùng dấu và trị tuyệt đối từ 0,75. Các ngưỡng này là giả định kỹ thuật cần hiệu chỉnh.
5. [Tự học](../src/binhphap/sniper/conditioning.py) chỉ lấy mẫu Research v9 đã đóng trước sự kiện. Chọn nhóm từ chi tiết đến tổng quát theo pha, khung, chiều, spread và phiên UTC 8 giờ. Cần 30 cụm trước khi dùng thống kê riêng. [Đánh giá](../src/binhphap/sniper/evaluation.py) đóng băng mẫu trước đầu tuần UTC, so sánh tổng R trước và sau bộ lọc trạng thái trên cùng nhóm đủ điều kiện. Dưới 3 tuần có mẫu hoặc dưới 30 cụm kiểm tra vẫn báo INSUFFICIENT_DATA. Đây là phép đánh giá riêng bộ lọc, chưa mô phỏng lại cả danh mục.
6. [Dashboard](../web/app.js) hiển thị giải thích, cảnh báo, kim điểm, 50 phiếu bị loại gần nhất và lịch sử đóng. Chỉ báo kết quả đối chứng khi ví Research thực sự có giao dịch đã đóng đủ dữ liệu. [Runtime](../src/binhphap/sniper/runtime.py) ưu tiên tín hiệu đủ điều kiện khi có nhiều ứng viên. Giữ đường dẫn API v8 để tương thích và hỗ trợ đọc thẻ 8.8. Replay dùng mã hiện tại, có thể không khớp quyết định của phiên bản cũ.

## Cách kiểm tra lại

- Chạy `.venv/bin/python -m pytest -q --tb=short`, `.venv/bin/python -m pytest -q tests/test_countertrend.py`, `node --check web/app.js` và `git diff --check`.
- [Kiểm thử tích hợp](../tests/test_sniper_v9.py) bao gồm khoảng trống 29 giây, cụm đi qua ranh giới phút, tương quan, phân nhóm, giao dịch chưa đóng ở đầu tuần, Replay và thiếu funding.
- [Kiểm thử xu hướng](../tests/test_sniper_trend.py), [ví](../tests/test_sniper_portfolio_extra.py) và [luồng gửi mô phỏng](../tests/test_sniper_v88.py) bao gồm cả trường hợp tín hiệu chính và Shadow cùng coin.

## Giới hạn nghiệm thu

Không có nguồn lịch sử sổ lệnh MEXC đủ độ phân giải để phục dựng thứ tự TP/SL trong khoảng mất giá. Không tự động biến các mẫu đó thành kết quả hợp lệ. Giá và funding là dữ liệu lấy mẫu, không đối soát với lệnh thực. Độ trễ P95, hiệu quả ngoài mẫu, mức cải thiện của AI và so sánh v7 với hệ thống mới chưa được xác nhận. Giao diện đã thử DOM mô phỏng, chưa duyệt trực quan trình duyệt thật. Chưa thay đổi phí tài khoản, chạy dịch vụ trực tiếp, gửi Telegram thật hoặc đặt lệnh thật. Cặp chưa khai báo phí MEXC Web/App tiếp tục bị chặn.
