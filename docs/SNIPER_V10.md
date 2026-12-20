# Sniper V10 · Đồng thuận và kiểm chứng

## Chọn kèo

Mỗi lần đóng nến M1, Sniper xét thêm M3 và M5 nếu vừa đóng cùng thời điểm. Cả ba cùng đóng mỗi 15 phút. H1 và M15 tiếp tục cung cấp bối cảnh. Chỉ bài có kế hoạch khả thi theo sổ lệnh, còn hạn, đạt R:R ròng tối thiểu 0,20 tại TP1, qua bộ lọc TP1 và đủ điều kiện hoạt động mới có quyền cộng điểm hoặc chặn hướng khác.

Bộ lọc TP1 dùng tối đa 20 khoảng M1 đã đóng, không chồng lấn, dài bằng thời gian giữ tối đa. Mỗi khoảng so giá đóng ngay trước khoảng với đỉnh cho LONG hoặc đáy cho SHORT. Cần ít nhất 5 khoảng và tối thiểu một lần đủ biên độ theo tỷ lệ. Một tường lệnh đối ứng trên Binance tồn tại ít nhất 15 giây, lớn ít nhất 1,8 lần trung bình và nằm giữa Entry và TP1 sau quy đổi theo giá giữa hai sàn cũng chặn kèo. Có thể xem lý do TP1_DATA, TP1_RANGE hoặc TP1_WALL trong nhật ký. Ví Research vẫn theo dõi kế hoạch bị chặn nếu đủ điều kiện mô phỏng. Số lần đủ biên độ không cho biết TP1 hay SL chạm trước.

Ngưỡng 0,20R cho phép rủi ro tối đa gấp 5 lần lãi dự kiến tại TP1 sau phí và dự phòng tác động giá. Kiểm tra lại khi khớp mô phỏng. Không giãn SL hoặc tăng ngân sách. Bản lưu không có trường `min_net_rr` vẫn dùng 1R khi phát lại.

## Ghép bài

Chọn bài dẫn đầu theo điểm gốc, độ tin cậy rồi R:R ròng. Kiểm tra từng cặp trong nhóm. Cả hai giá khớp ước tính phải nằm trong phần giao của hai vùng Entry. Khoảng cách từ giá khớp tới SL và tới TP1 mỗi loại chênh tối đa 1,5 lần. Thời gian giữ tối đa chênh không quá 2 lần. Không lấy trung bình giá, không thay đổi TP/SL của bài dẫn đầu.

Chỉ bài dẫn đầu nhận thưởng 9 điểm với hai trường phái hoặc 14 điểm từ ba trường phái. Các bài khác giữ kế hoạch riêng. Nếu trong cùng khung có hai hướng, các bài khung đó bị trừ 10 điểm và không tham gia cộng hưởng. Mức thưởng được nhân với 1 trừ mức trùng Jaccard cao nhất giữa các bài khác trường phái cùng hướng. Dùng tối đa 3.000 lượt xác nhận trước đó trên cùng coin, gom theo 5 phút, yêu cầu mỗi bài có ít nhất 30 khoảng. Khi chưa đủ mẫu chưa giảm thưởng. Sau điều chỉnh, chênh lệch hai hướng không quá 3 điểm sẽ chặn cả hai.

Telegram yêu cầu điểm cuối lớn hơn ngưỡng cấu hình, mặc định 70. Ví Algorithm xét từ 80 khi bật. TP1 đóng toàn bộ. TP2 chỉ để tham khảo. Bản lưu V10 giữ các đầu vào lịch sử về tương quan và trạng thái loại trừ để phát lại, không tự tái tạo toàn bộ lịch sử học.

## Đọc báo cáo

Mở **Kiểm chứng V10 · Tổ hợp, phát lại và AI** rồi chọn **Đánh giá**. Ngày bắt đầu giới hạn cả giai đoạn tích lũy lẫn kiểm tra. Để trống để dùng toàn bộ lịch sử.

Dùng ví Research V10, gồm cả kế hoạch đủ điều kiện kỹ thuật dưới ngưỡng gửi. Chỉ so bài dẫn đầu tổ hợp với trường hợp bài đó là ứng viên duy nhất, cùng hướng, pha, khung chính và tuần. Không coi bài phụ là bài đơn. Mỗi coin, cụm tín hiệu và nhóm đối chiếu chỉ giữ một quan sát. Loại dữ liệu thiếu giá sau khớp, thiếu funding hoặc sai thứ tự thời gian. Lãi lỗ tính theo R đã quyết toán sau chi phí mô phỏng.

Mỗi tuần UTC chỉ tính mẫu kiểm tra nếu có ít nhất 30 quan sát của tổ hợp đã đóng trước đầu tuần. Cần ít nhất 3 tuần kiểm tra và 30 mẫu ngoài giai đoạn tích lũy mới hiển thị trạng thái thống kê mô tả. Báo cáo không tự đổi trọng số. Hai nhóm có thể khác về coin, điểm gốc và thanh khoản. Chưa thể suy ra tác động nhân quả hoặc lợi nhuận thực tế.

## V10.1 · Vận hành

- Mỗi mã đang theo dõi có tác vụ giá riêng; lỗi hoặc chậm ở một mã không giữ các mã khác lại. Funding được làm mới ở tác vụ nền riêng.
- Trước khi gửi Telegram, hệ thống lấy lại sổ lệnh Binance và MEXC, tính lại basis, spread, Entry, TP, SL và R:R ròng. Kèo không còn hợp lệ bị từ chối trước gửi. Khi Telegram trả 429, chỉ thử lại nếu còn trong hạn Entry và sau đó kiểm tra lại giá.
- Timeout hoặc kết quả gửi không xác định được giữ trạng thái `UNKNOWN` cùng khóa dự phòng, tránh gửi trùng. Đây không phải xác nhận Telegram đã nhận tin.
- Đầu vào phát lại được nén và khử trùng theo hash trong bảng snapshot riêng. Bộ mô phỏng chỉ khớp trên mức giá đủ điều kiện theo hướng và giá mục tiêu; dữ liệu đến sau hạn Entry được đánh dấu mơ hồ, không dùng như kết quả chắc chắn.
- Log HTTPX/HTTP Core không ghi URL Telegram. Lỗi lệnh vẫn giữ thông tin đọc được nhưng che bot token.

Kiểm tra bản hiện tại: 325 bài test đạt; `node --check web/app.js`, `compileall` và `git diff --check` đạt. API cục bộ trả V10.1, ngưỡng Telegram 70, `min_net_rr=0.20` và `hourly_limit=0`. Đây là kiểm tra logic và vận hành mô phỏng, không phải bằng chứng tỷ lệ thắng hoặc lợi nhuận giao dịch thật.
