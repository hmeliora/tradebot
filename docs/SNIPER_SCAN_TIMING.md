# Kiểm thử tốc độ Sniper ngày 21/12/2026

## Quy tắc vận hành

- Tính từ thời điểm đóng nến UTC, gồm thời gian đợi cấp worker. M1 có 5 giây, M3 có 8 giây, M5 có 12 giây. Tác vụ coin dùng hạn cuối của các khung vừa đóng. Mỗi ứng viên còn phải qua hạn riêng khi duyệt, xếp hạng Algorithm và phát Telegram. Xem trước thủ công có giới hạn đợi riêng 12 giây và không phát phiếu.
- Mỗi coin có khóa riêng. Số tác vụ đồng thời theo số CPU, tối thiểu 4, tối đa 16. Danh sách theo dõi tối đa 40 cặp. Đồng bộ nến đóng H1 qua WebSocket cùng M1, M3, M5. Dùng lại bối cảnh BTC cùng mốc đóng nến.
- Hai nguồn độ sâu công khai qua CCXT Pro. Ưu tiên dữ liệu trong RAM có dấu thời gian sàn không quá 1 giây. Khi cần thì dùng REST và vẫn kiểm tra độ mới tối đa 3 giây. Làm ấm nến, thông số hợp đồng và funding trước vòng quét. Chỉ báo vẫn tính trên nến đã đóng để giữ khả năng phát lại.
- Tách gộp ứng viên theo khung. M1 hết hạn không tham gia tranh hướng với khung còn hạn. Cấu hình mặc định gửi từng phiếu ACTIVE trên 70 điểm. Không khóa các phiếu khác nhau cùng coin. Khóa trùng dựa trên cặp, setup, khung, chiều và mốc đóng nến. Hạn giờ dùng SQLite, tính cả yêu cầu đang gửi và yêu cầu chưa rõ kết quả. Lỗi chắc chắn giải phóng lượt. Đặt 0 để bỏ trần theo giờ.
- Dashboard phân biệt P95 quét và P95 gửi thành công. API cross-paper có scan_performance.recent gồm tối đa 40 lần quét gần nhất với mốc xếp hàng, bắt đầu, đủ dữ liệu, phát hiện và kết thúc tính bằng mili giây từ lúc đóng nến. Với quét tự động, kết thúc scan không đợi Telegram. Số lần trễ theo khung bao gồm lượt quét trễ, không đồng nghĩa số tín hiệu có thể giao dịch bị mất.

## Cập nhật sau khi bỏ giới hạn Telegram

- Giới hạn giờ và giãn cách theo coin đều bằng 0. Kiểm thử mô phỏng 10 ứng viên cùng coin với điểm 69,9 đến 95 gửi 8 phiếu trên 70. Quét lại cùng mốc không phát sinh tin trùng. Cặp chưa khai báo phí riêng dùng mức taker giả định 3,2 bps mỗi chiều từ SNIPER_DEFAULT_TAKER_BPS. Tính phí trên giá trị khớp của từng lần vào và thoát. Mức giả định dựa trên ảnh ZECUSDT, có thể khác các cặp khác.
- Kịch bản mới dùng 100 mức mỗi phía. Khi đã có cache, 40 coin hoàn thành, P95 2,257 giây. Khi một API chậm 6 giây, P95 2,182 giây, tối đa 6,107 giây. Mỗi lượt ghi 80 snapshot M5. Không dùng các số này làm bằng chứng đo tốc độ gửi M1, M3 hoặc Telegram thật.

## Phép đo ngoại tuyến ban đầu với một mức giá mỗi phía

Chạy `PYTHONPATH=src .venv/bin/python scripts/benchmark_sniper.py`. Dữ liệu nến giả lập Squeeze, 40 cặp cùng đóng M1/M3/M5, cơ sở dữ liệu tạm, cấp sẵn nến, metadata và funding, mô phỏng hai sổ lệnh cập nhật 100 ms. Bộ phát hiện và ghi Research chạy thực. Mỗi kịch bản một lượt 40 cặp. Không gửi Telegram.

| Kịch bản | P95 xử lý | Chậm nhất | Quá hạn M1 / M3 / M5 | Snapshot |
|---|---:|---:|---:|---:|
| RAM sẵn sàng | 1.669 ms | 1.669 ms | 0 / 0 / 0 | 40 |
| Một yêu cầu MEXC chậm 6 giây | 1.669 ms | 6.077 ms | 1 / 0 / 0 | 40 |

Số trên là thời gian xử lý đến khi quét xong. Chưa đo mạng thật, thời gian khởi động nguội, xác nhận Telegram, giới hạn kết nối của sàn hay tải kéo dài. Cần đo lại trên dịch vụ Paper đang kết nối trước khi kết luận đạt P95 thực tế. Nếu yêu cầu đã rời máy trước khi hết hạn nhưng chưa nhận xác nhận, trạng thái UNKNOWN giữ khóa để tránh gửi trùng. Không thể thu hồi yêu cầu đã được Telegram nhận.

## Mã và kiểm thử

- [Điều phối và deadline](../src/binhphap/sniper/runtime.py)
- [Cache và nguồn giá](../src/binhphap/sniper/fast_feed.py)
- [Kiểm thử tốc độ](../tests/test_sniper_speed.py)
- [Kịch bản tải 40 coin](../scripts/benchmark_sniper.py)
