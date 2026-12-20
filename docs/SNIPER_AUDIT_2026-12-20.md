# Rà soát Sniper ngày 20/12/2026

Phạm vi gồm mã trong workspace, kể cả phần chưa commit. Đã chạy kiểm thử cục bộ và hai tình huống giả lập. Không thử giao dịch trên sàn hoặc gửi Telegram. Không có kết luận về lợi nhuận thực tế.

## Kết luận

Khung quyết định đúng M1/M3/M5. H1 và M15 làm bối cảnh. Tuy nhiên quy tắc lọc chưa đồng nhất giữa các nhóm, danh sách cảnh báo không đồng nhất với danh sách được duyệt, và ba cách chấm kết quả có giả định khớp lệnh khác nhau. Cần xử lý các mục P1 trước khi dựa vào báo cáo để đánh giá hiệu quả.

## Đường đi của một vòng quét

1. [Vòng nền](../src/binhphap/api/server.py#L1997) chờ mốc phút cộng 2 giây. Có khóa tránh quét chồng. Nếu tắt Sniper nhưng bật Cross và ví trống, vẫn có vòng paper_only. Vòng này không phát bản tin chi tiết từng mã. Khi cả hai tắt, không có vòng nền cho nhánh ngược xu hướng.
2. [Chọn dữ liệu](../src/binhphap/api/server.py#L1361) ưu tiên MEXC, tiếp đến Bybit rồi sàn đang hoạt động. Tối đa 40 mã, 4 lượt đồng thời. Tải tối đa 600 nến M1 mỗi mã, dùng lại BTC, lấy H1 riêng tối đa 120 nến có bộ nhớ đệm. Vòng thông thường chấm các phiếu trước rồi mới dò phiếu mới.
3. [Chuẩn hóa](../src/binhphap/sniper/detector.py#L3339) lọc nến đóng, gộp M3/M5/M15 theo mốc thời gian và loại nhóm thiếu nến. M3, M5 chỉ kích hoạt ngay khi nhóm vừa đóng. H1 bị loại nếu cây cuối không kết thúc đúng đầu giờ theo nến M1. H1 thiếu dữ liệu không khóa toàn bộ Sniper.
4. [H1 và M5](../src/binhphap/strategies/regime.py#L24) dùng EMA21/55, độ dốc 5 nến, độ tách, ADX, ATR%. Mặc định ADX từ 23 mới xét trend, từ 30 là mạnh. ADX ≤18 và độ tách dưới 0,35% mới xét range. Range với ATR ≤0,45% là nén. ATR ≥2,5% là biến động cao. [M15](../src/binhphap/sniper/detector.py#L197) dùng ADX từ 26 và EMA9/21, thêm bộ lọc Trend Day riêng. Đây là các ngưỡng cấu hình và quy tắc code, chưa được hiệu chỉnh bằng dữ liệu ngoài mẫu.
5. [Dò mẫu gốc](../src/binhphap/sniper/detector.py#L3359), sau đó [lọc hướng và thêm mẫu theo pha](../src/binhphap/sniper/detector.py#L3554). H1 và M15 cùng tăng hoặc cùng giảm thì loại hướng ngược trong nhóm gốc. Khi bất đồng, không có khóa chung cho nhóm gốc. Nhóm theo pha loại tín hiệu ngược với bất kỳ khung lớn nào đã xác định hướng.
6. [Chấm điểm](../src/binhphap/sniper/detector.py#L413) dùng chất lượng mẫu, OBI, thanh lý, CVD, OI, đỉnh đáy hôm trước, BTC, chế độ M15, basis, funding, kiểm tra ký quỹ và lịch sử mẫu. [Gộp](../src/binhphap/sniper/detector.py#L217) theo mã và chiều. Hai trường phái cộng 9, từ ba cộng 14, xung đột trừ 10 và khóa hạng S. Điểm không phải xác suất thắng.
7. [Chọn sóng](../src/binhphap/sniper/detector.py#L3655) chấm lại, chọn A+/S từ 80, ưu tiên một mã một chiều, thêm bộ đệm 2 ứng viên trước AI. AI chỉ chạy khi có nhà cung cấp. AI REJECT bị loại. [Server](../src/binhphap/api/server.py#L1680) lấy tối đa 12 ứng viên được duyệt cho nhánh Cross. Nhánh thủ công còn xét lại danh sách bị loại từ 70 điểm.
8. [Kiểm tra entry](../src/binhphap/api/server.py#L392) xét khóa rủi ro, nến mới, mốc vô hiệu, giá đã tới TP, sổ lệnh và tham số hợp đồng. [Entry guard](../src/binhphap/sniper/entry_guard.py#L19) yêu cầu còn hơn 5 giây, sổ lệnh đúng hợp đồng có timestamp xác minh trong 3 giây, đủ độ sâu, giá chạm và VWAP nằm trong vùng, spread ≤6 bps, chi phí dự kiến ≤30% khoảng TP1.
9. [Lưu và gửi](../src/binhphap/api/server.py#L1823) chỉ sau khi qua entry. SQLite lọc trùng trong 5 phút theo mã, setup, chiều, phiên bản và sàn. Có gửi bù phiếu chưa gửi, kiểm tra lại entry. Không có nghĩa mọi phiếu đã lưu đều được nhận hoặc khớp.
10. [Giao diện](../src/binhphap/api/server.py#L3045) trả tối đa 24 dòng quét gần đây, 200 phiếu chi tiết và scorecard. Tối đa 40 mã có thể được quét. Thiếu dòng trên giao diện sau tải lại không đủ kết luận mã chưa được quét.

## Các mẫu thực sự chạy

| Nhóm | Mẫu |
|---|---|
| M1 gốc | Micro Flush, Whale Wall, BTC Leader, CVD Absorption, News Reaction |
| M3 gốc | SFP, Funding Countdown, VWAP Structure, Break & Retest, FVG, OI Trapped, Whale Wall, BTC Z-score, Dual RSI/CVD |
| M5 gốc | SFP, VWAP EMA9, Squeeze, Session ORB, VWAP Structure, Break & Retest, FVG, Value Area, OI Trapped, BTC Z-score, Dual RSI/CVD |
| M1/M3/M5 theo pha M5 | Micro-Flag khi mạnh, Break & Retest khi đang hình thành, SFP khi ngang, Squeeze Breakout và Compression Fakeout khi nén |
| Theo dõi riêng | Kiệt lực sau quét biên, phân kỳ RSI và gãy cấu trúc, hồi EMA9 thất bại |

17 mã gốc và 2 mã mới tạo thành 19 mã chính. Ba mẫu dùng lại tên cũ không cộng thành ba mã mới. Ba mẫu theo dõi riêng không tham gia xếp hạng, Cross hoặc Telegram. Donchian và Supertrend thuộc nhánh Directional khác.

## Phát hiện và cách tái hiện

### P1 — Có thể làm sai quyết định hoặc thống kê

1. **Thiếu ký quỹ Short nhưng vẫn READY.** [Dòng 82](../src/binhphap/sniper/entry_guard.py#L82) nhân giá trị vị thế với 1 trừ khoảng SL cho cả hai hướng. Dùng fixture tests/test_entry_guard.py, Short 1.000 USD, giữa vùng 100, SL 106, TP 98, mốc vô hiệu 101, giới hạn đuổi 99,9, vốn 65, MMR 0,5%, phí 0. Kết quả thực nghiệm READY, vốn còn 5, yêu cầu 4,70. Theo cùng mô hình lấy giá giữa vùng, giá trị tại SL là 1.060, yêu cầu 5,30. Cần tính theo số lượng và giá SL đúng hướng, kiểm tra lại sau VWAP và dùng đúng bậc MMR. Cross Paper có phép tính riêng nên đây không phải bằng chứng ví đó đã mở lệnh thiếu vốn.
2. **Hai hướng cùng mã có thể trở lại danh sách gửi.** Dùng select_a_plus_sniper_wave với hai tín hiệu cho cùng mã, khác ID, Long 98 và Short 96, không chấm lại. Sau phạt còn 88 và 86, cả hai A+. Một vào approved, một vào rejected. [Vòng gom thủ công](../src/binhphap/api/server.py#L1792) nhận lại phiếu thứ hai do khóa khác chiều. Chưa chứng minh hai tin cùng được gửi, vì còn kiểm tra entry. Cần tách lý do loại do xung đột khỏi loại do thiếu điểm, áp dụng lựa chọn cuối cho cả gửi bù.
3. **Dữ liệu giả lập có đường đi vào kết quả chính.** [Dòng 1391](../src/binhphap/api/server.py#L1391) chỉ bỏ nến tổng hợp trong một số kết hợp cờ. Khi môi trường cho phép giả lập và prefer_live=false, vòng quét thường vẫn gọi tracker và ghi kết quả vào sổ chính. Kiểm tra sổ lệnh thật ở cuối không bảo vệ bước chấm phiếu trước đó. Cần tách nguồn dữ liệu trước mọi thao tác ghi, kể cả BTC tham chiếu.
4. **Thời điểm ghi nhận có thể đi trước lúc công bố.** [Tracker](../src/binhphap/sniper/tracker.py#L252) tính từ thời điểm nến tín hiệu đóng và dùng giữa vùng entry. AI, lấy sổ lệnh, chờ gửi và gửi bù có thể diễn ra sau đó. Ví dụ tín hiệu 10:00, gửi 10:00:40, giá chạm giữa vùng lúc 10:00:10. Nến M1 không chứng minh người nhận có thể khớp sau 10:00:40. Cần tách thời gian tạo, duyệt, gửi, khớp và báo cáo riêng hiệu quả detector với hiệu quả phiếu đã gửi.
5. **Lọc pha chỉ áp dụng một phần.** [Dòng 3573](../src/binhphap/sniper/detector.py#L3573) chỉ bỏ vòng xét mẫu bổ sung khi M5 chuyển pha hoặc biến động cao hay H1 biến động cao. Danh sách gốc đã được tạo trước đó. Nếu quy tắc là đứng ngoài toàn bộ, cần đặt bộ lọc chung trước chấm điểm, có ngoại lệ rõ ràng. H1/M15 bất đồng cũng cần quy định riêng cho nhóm gốc.

### P2 — Sai khác giữa cấu hình, mô phỏng và giao diện

- [Telegram](../src/binhphap/api/server.py#L1777) dùng 70 cố định. Có record_sent nhưng không hỏi guard có được gửi trước hai đường gửi. Cấu hình giới hạn theo giờ, theo mã và điểm tối thiểu không được áp dụng đầy đủ. Lọc trùng 5 phút không tương đương cooldown theo mã. Cần một hàm duyệt chung hoặc bỏ cấu hình nếu chủ đích là gửi mọi phiếu ≥70.
- [Tin tức](../src/binhphap/intel/shield.py#L370) chủ động trả allow_trade=True và hệ số 1. [Bộ lọc coin nóng](../src/binhphap/sniper/hot_universe.py#L143) lại trông chờ allow_trade=False để bỏ coin bị hack. Test BADCOIN xác nhận mâu thuẫn. Nên tách trạng thái cấm đưa vào danh sách khỏi cảnh báo khi chấm điểm.
- [Mẫu theo pha](../src/binhphap/strategies/price_action.py#L96) xét lợi nhuận/rủi ro theo mục tiêu cấu trúc. [Hồ sơ nhanh](../src/binhphap/sniper/detector.py#L803) thay mức thoát bằng TP 2%, SL 6%, chốt 100% TP1. Điều kiện lợi nhuận sau phí của mẫu đầu không còn là tỷ lệ của phiếu cuối. Mốc vô hiệu cấu trúc vẫn dùng trước entry.
- [Cross Paper](../src/binhphap/sniper/cross_paper.py#L128) giữ một vị thế 1.000 USDT, 50×, có thể tự nạp 100 USDT mô phỏng. Có phí, funding, độ sâu và thanh lý. Không có thời hạn thoát như tracker. Cần tách PnL khỏi tiền nạp và tránh dùng win rate tracker thay kết quả ví.
- [CounterWatch](../src/binhphap/sniper/countertrend.py#L113) ưu tiên M5 rồi M3 rồi M1, mô phỏng tại giá đóng, chi phí mỗi chiều bằng phí taker cộng 5 bps. Thoát sau 8 nến, SL trước khi cùng chạm, khóa 8 nến sau SL, GAP loại khỏi thống kê. Nếu bỏ vòng, chỉ xét cơ hội mới ở nến cuối. Không có kiểm tra sổ lệnh thực. Tên trạng thái và kết quả mô phỏng không phản ánh việc đã khớp lệnh.
- [Vòng quét](../src/binhphap/api/server.py#L1673) dùng gather với return_exceptions=False. Một exception chưa được bắt có thể ngắt bước gom và công bố toàn vòng dù một số mã đã cập nhật giao diện. Nên cô lập từng mã và ghi số mã lỗi.
- Cùng phiên bản v7 dùng cho cả kết quả cũ và quy tắc lọc mới. Việc so sánh trước và sau cần tách phiên bản hoặc ít nhất mốc triển khai. Nhãn 16 mẫu ở một số thông báo đã cũ.

## Kiểm thử và giới hạn

Chạy .venv/bin/python -m pytest -q --tb=short. Kết quả 192 đạt, 9 lỗi, 1 cảnh báo trong 9,22 giây. Cùng 9 tên lỗi với lần chạy HEAD trước đó. 25 ca kiểm thử Counter-Trend nằm trong số đạt. node --check web/app.js và git diff --check đều qua.

| Số lỗi | Nhóm | Diễn giải |
|---|---|---|
| 4 | TP1 Long/Short | Test mong 0,32667R. Với giá 100, TP 102, SL 94 và chi phí 0,02% thì (2−0,02)/6 = 0,33R. Công thức test dùng mẫu số khác. |
| 1 | Khôi phục phiên bản | Test chờ TP ở đỉnh 101,1 trong khi TP mới là 102. Không đủ căn cứ kết luận SQLite mất phiếu. |
| 1 | Khóa mẫu legacy | Test gắn nhãn legacy nhưng giữ SL 94 và TP 102. Nến 96–104 chạm TP và không chạm SL. Không tạo được chuỗi thua như kỳ vọng. |
| 2 | Tin tức và coin nóng | Chính sách advisory xung đột kỳ vọng giảm size hoặc chặn coin. |
| 1 | Telegram | Test chờ 68/80đ, thực tế 68/100đ. 80 là ngưỡng A+, thang điểm là 100. |

Không sửa test hay quy tắc khi rà soát. Ca replay một đêm hiện dùng ngưỡng 10 ATR riêng trong test, không chứng minh cấu hình 3 ATR mặc định có giao dịch. Chưa thử sàn, giao nhận Telegram, chạy liên tục qua nhiều ngày hoặc backtest ngoài mẫu toàn bộ Sniper.
