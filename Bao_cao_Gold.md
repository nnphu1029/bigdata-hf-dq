# MedHarmoniQ – Báo cáo tích hợp và kiểm thử

MedHarmoniQ kết hợp trình nạp bốn bước và giao diện của nhóm với quy trình theo lô. Mỗi lô có cơ sở dữ liệu OMOP riêng. Dashboard đọc đúng cơ sở dữ liệu đó. Phần Duyệt & Gold dùng cùng thao tác có khóa, lịch sử và kiểm tra phiên bản dữ liệu. Quản lý lô hiển thị biên nhận từ registry chung. Benchmark chỉ đọc kết quả đã lưu.

## Kết quả kiểm thử

- 106 kiểm thử đơn vị đạt. Các bài kiểm thử tích hợp PostgreSQL về quyết định đồng thời, dữ liệu cũ, sửa có chứng từ, thu hồi, hoàn tác, sai nguồn, ghi theo khối và phát hành đều đạt.
- Hai lượt Streamlit AppTest dùng mẫu VN và EU SI, mỗi lô 1.000 dòng gốc, seed 42, tiêm lỗi mặc định và sử dụng khuôn cột demo. Từ 1.010 dòng Bronze, mỗi lô có 334 hồ sơ. Sau khi xử lý đề xuất và 45 sửa thủ công đầu tiên, 140 phép đo IQR khớp bản gốc được ẩn khỏi hàng sửa. Còn 20 phép đo khác bản gốc được sửa tiếp.
- Sau kiểm định và xác minh mô phỏng, mỗi lô phát hành 317/334 hồ sơ ở ngưỡng 91%. Hệ thống chặn ở 100%, yêu cầu xác nhận mới khi đổi ngưỡng. Kết quả phụ thuộc dữ liệu và quyết định của người duyệt.
- Thử hai lô đồng thời trong một phiên. Lô A sinh 300 dòng và chỉ tiêm thiếu kết quả 3%. Lô B tải CSV 600 dòng có tên giống tệp giả lập. Chuyển qua lại giữ riêng người duyệt, ngưỡng, số liệu Dashboard và dữ liệu đối chiếu. Tệp tải lên vẫn được coi là nguồn ngoài.
- Kiểm tra 5 cấu trúc nguồn, chế độ heuristic và hybrid với LLM tắt. Không gửi dữ liệu đến API bên ngoài.

## Phạm vi và giới hạn

Dashboard hợp nhất không chứa lệnh xóa database, sửa trực tiếp luật hoặc khởi chạy DQ riêng. Kiểm định lại và phát hành chỉ thao tác ở Duyệt & Gold. Các chế độ cũ vẫn có thể chọn qua biến môi trường. Dữ liệu một nguồn tạo ở chế độ 0 không tự chuyển thành lô trong sổ đăng ký chung.

Đã kiểm tra trên PostgreSQL tạm và Streamlit AppTest. Chưa kiểm thử trực tiếp Docker Desktop Windows, trình duyệt của từng máy hoặc API thương mại. Không chạy lại toàn bộ E1–E8. Không sử dụng kết quả dựa vào khuôn cột và dữ liệu trước tiêm làm điểm Agent độc lập.

Chạy `.\Start-MedHarmoniQ.ps1` theo [hướng dẫn khởi động](HUONG_DAN_GOLD.md). Các tệp tests/run_registry_v8.py và tests/run_isolation_v8.py chỉ dành cho máy chủ PostgreSQL thử nghiệm riêng có quyền tạo và xóa database tạm.
