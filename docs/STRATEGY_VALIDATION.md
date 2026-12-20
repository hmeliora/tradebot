# Sniper: TP1 0,5%, SL 1,5%, chốt toàn bộ

Cấu hình áp dụng cho tín hiệu Sniper/scalp mới:

- TP1 cách giá giữa vùng entry 0,5%; stop loss cách entry 1,5%.
- Chốt 100% vị thế tại TP1. TP2 là mục tiêu cấu trúc tham khảo, không phải phần vị thế còn giữ và không được cộng vào kết quả chấm lệnh.
- Ví dụ LONG entry 100: TP1 100,5 / SL 98,5. SHORT entry 100: TP1 99,5 / SL 101,5.
- Đây là phần trăm biến động giá, chưa nhân đòn bẩy. Sizing vẫn dùng rủi ro tài khoản 0,35% cho mỗi tín hiệu.
- Sniper là phiếu lệnh thủ công. Mức giá trên phiếu dựa trên tâm vùng entry; nếu khớp ở giá khác, khoảng cách phần trăm thực tế sẽ khác.
- Lệnh chưa chạm TP/SL vẫn có quy tắc thoát theo thời gian của từng khung.

## Chấm kết quả và lưu lịch sử

- Tín hiệu mới mang phiên bản `sniper-tp05-sl15-entry-v3`; các bản ghi không có phiên bản giữ nhãn `legacy`.
- TTL chờ entry được lưu riêng với thời gian giữ lệnh và được khôi phục sau khi khởi động lại.
- Chỉ dùng nến M1 đã đóng. Không chấm thắng từ entry sau TTL. Với nến kéo dài qua thời điểm hết TTL, chỉ công nhận khớp nếu có thể xác nhận tại giá mở nến; không đoán thứ tự tick bên trong nến.
- Thiếu dữ liệu đầu kỳ hoặc có khoảng trống trong chuỗi nến của tín hiệu mới thì chờ dữ liệu lịch sử đầy đủ. Không lấy giá sàn khác để chấm tín hiệu đã ghi rõ sàn.
- Khi cùng nến chạm cả SL và TP, ưu tiên SL. Chạm TP1 thì kết thúc ngay, kể cả sau đó giá lên TP2 hoặc quay lại SL.
- Tracker vẫn là mô hình theo OHLCV, chưa phải xác nhận khớp từ tài khoản giao dịch. Phí khứ hồi mặc định khi chấm là 0,02%; chưa mô phỏng đầy đủ hàng đợi, độ trễ, gap, trượt giá và funding.
- Báo cáo giữ lịch sử toàn bộ và thêm phân tách theo phiên bản. Việc cộng điểm/trừ điểm sức khỏe cho tín hiệu mới chỉ dùng kết quả cùng phiên bản.

## Tính đúng của dữ liệu

- Luồng Sniper yêu cầu 600 nến M1; M15 chỉ được ghép từ đủ nến M1 đã đóng, đủ lịch sử cho bộ phân loại thị trường.
- Luồng directional yêu cầu lịch sử H1 bằng chu kỳ EMA macro lớn nhất cộng thêm 100 nến. Các chiến lược chờ đủ lịch sử EMA macro trước khi đánh giá.
- Backtest ghép nến theo thời điểm đóng: chỉ dùng H1 đã đóng tại thời điểm ra quyết định M5/M15. Equity và drawdown tính cả lãi/lỗ chưa chốt tại giá đóng nến.
- Funding rebound cần `next_funding_time` và chu kỳ thực của hợp đồng, không mặc định settlement 8 giờ. Thiếu lịch thì bỏ qua bài này.

## Điều kiện đánh giá phương pháp

Tỷ lệ lời/lỗ tại TP1 và SL là 1:3; mức thắng hòa vốn trước chi phí là 75% trong mô hình chỉ có TP và SL. Lệnh thoát theo thời gian và chi phí sẽ thay đổi ngưỡng thực tế. Điểm A+/S là điểm quy tắc, không phải xác suất thắng.

Bộ test xác minh hành vi phần mềm, không chứng minh lợi nhuận. Cần tiếp tục thu thập tín hiệu với cấu hình mới, xác thực giá khớp và chi phí thực tế, rồi đánh giá ngoài mẫu theo từng trạng thái thị trường. Thành tích cấu hình cũ không được dùng để khẳng định cấu hình mới có lợi thế.

## Cửa xác nhận entry trước khi phát phiếu

Mỗi lần phát và gửi bù đều phải qua kiểm tra mới sau khâu AI. Dữ liệu lỗi, timeout hoặc không đủ điều kiện thì chờ, không chuyển sang sàn khác để xác nhận entry.

- Còn hơn 5 giây TTL; sổ lệnh đúng sàn/hợp đồng và không cũ quá 3 giây.
- Giá ask khi LONG / bid khi SHORT và VWAP cho size đề xuất phải trong vùng entry, không vượt max chase.
- Giá chưa phá mức vô hiệu hóa cấu trúc gốc; nến đã đóng kể từ khi tạo setup chưa xuyên mức này hoặc chạy qua TP1.
- Đủ thanh khoản hai phía. Spread tối đa 6 bps; tổng phí taker hai chiều, spread, tác động độ sâu và dự phòng độ trễ 2 bps không vượt 30% khoảng lời còn lại tới TP1. Đây là ngưỡng kỹ thuật bảo thủ, chưa phải tham số đã chứng minh tối ưu.
- Dùng biểu phí futures đã cấu hình/đồng bộ; không giả định khuyến mãi 0% trên web. Nếu phí API cao, bộ lọc có thể không cho qua kèo dù tài khoản giao dịch tay có phí thấp hơn.
- Kiểm tra lại khóa risk và lá chắn tin tức. Tín hiệu không qua cửa entry không được đưa vào tracker thành tích mới.
- Phiếu đã lưu không đổi entry/TTL do quét trùng. BTC và alt phải khớp timestamp cuối và chuỗi nến liên tục.
- TP2 tham khảo không đóng góp vào xếp hạng hoặc lợi nhuận mục tiêu trình cho AI. Điểm 70–79 vẫn là hạng A theo thiết lập hiện có, không được gọi là A+.

Xác nhận entry chỉ có giá trị tại thời điểm kiểm tra và không phải xác nhận đã khớp lệnh. Telegram, thao tác tay và biến động nội nến vẫn có độ trễ. Chưa xác nhận triển khai lên tiến trình đang chạy hoặc kiểm thử kết nối sàn thực ở lượt cập nhật này.
