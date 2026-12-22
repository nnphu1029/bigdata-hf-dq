# MedHarmoniQ V7 – Báo cáo kiểm thử

## Sửa thủ công

Đối chiếu theo lô, dòng nguồn, ngày, chỉ số, đơn vị và trị số trước khi phân trang. Phép đo đã khớp bản gốc giả lập biến mất khỏi danh sách sửa. Cảnh báo thống kê vẫn cần xác minh nếu muốn gỡ. Mục chưa đủ căn cứ được thông báo riêng. Với dữ liệu tải lên, tiếp tục kiểm tra chứng từ độc lập.

## Ngưỡng Gold

Một ô nhập số nguyên 1–100%, mặc định 90%. Mỗi lô giữ giá trị riêng trong phiên. Khi đổi ngưỡng, người dùng phải xác nhận phát hành lại. Backend kiểm tra ngưỡng được gửi, phiên bản dữ liệu, số lượng đủ điều kiện và đề xuất còn chờ. Biên nhận và báo cáo JSON lưu ngưỡng đã dùng. Không đổi cách tính số hồ sơ đủ điều kiện.

## Kiểm thử bằng PostgreSQL tạm và Streamlit AppTest

- 106 kiểm thử đơn vị đạt, gồm kiểm tra phân trang khi 500 mục đầu đã khớp. Các kiểm thử tích hợp về sửa, lịch sử, thu hồi, tranh chấp khi duyệt và kiểm tra dữ liệu cũ đều đạt.
- Lưu và tra cứu bản gốc với 5 cấu trúc giả lập. Hai kịch bản giao diện VN và EU SI dùng khuôn cột của bộ sinh, 1.000 dòng gốc, seed 42 và có tiêm lỗi.
- Sau 20 lần bổ sung kết quả, 15 sửa đơn vị và 10 sửa ngoài khoảng, mỗi lô còn 160 mục IQR trong hàng chờ sửa. Đã đối chiếu và bỏ qua 140 mục khớp, kiểm tra và sửa 20 mục thực sự lệch. Đã kiểm định lại rồi mô phỏng duyệt thống kê.
- Cả hai kịch bản đạt 317/334 hồ sơ. Ở 100% hệ thống chặn phát hành. Chuyển về 91% yêu cầu xác nhận mới, biên nhận ghi 91%. Đây là kết quả của kịch bản thử, không phải cam kết cho mọi lô.
- Không chạy Docker Desktop Windows hay chạy lại toàn bộ E1–E8. Các ca dùng khuôn cột và bản gốc chỉ kiểm tra luồng demo, không dùng làm điểm đánh giá Agent độc lập.

Xem HUONG_DAN_GOLD.md để nâng cấp và demo. Kiểm thử tích hợp chỉ chạy trên máy chủ PostgreSQL thử nghiệm riêng.
