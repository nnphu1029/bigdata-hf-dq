# Ba bệnh viện và một bộ Gold

Chế độ này dành cho demo dữ liệu giả lập. Dùng một PostgreSQL 16 riêng cho demo. Tài khoản chạy worker cần quyền tạo database trên máy chủ đó. Database trỏ bởi `POSTGRES_DB` lưu hàng đợi và Gold chung.

## Chạy trên Windows

Sau khi cài phụ thuộc và khởi động PostgreSQL theo [README](../README.md), mở hai terminal worker. Chạy cùng lệnh sau ở mỗi terminal để có thể xử lý hai lô đồng thời.

```powershell
.\.venv\Scripts\python.exe -m hf_omop_demo.registry_batches
```

Ở terminal khác, bật chế độ quản trị lô và chạy Streamlit.

```powershell
$env:HF_REGISTRY_MODE = '1'
.\.venv\Scripts\python.exe -m streamlit run src/apps/review_app.py --server.port 8501
```

Để demo một cổng chỉ gửi và xem trạng thái của bệnh viện A, mở thêm terminal.

```powershell
$env:HF_REGISTRY_MODE = '1'
$env:HF_SUBMISSION_HOSPITAL = 'A'
.\.venv\Scripts\python.exe -m streamlit run src/apps/review_app.py --server.port 8502
```

Tương tự, dùng `B` và `C` ở hai cổng khác. Chế độ theo bệnh viện cố định phạm vi hiển thị tại từng tiến trình. Triển khai trên mạng cần lớp xác thực và định tuyến riêng cho các cổng này.

## Nạp, kiểm tra và phát hành

1. Bệnh viện gửi CSV/JSONL hoặc chọn **Sinh dữ liệu giả lập** và nhận mã lô. File nguồn lưu trong `registry.batch`. Worker lấy từng lô bằng khóa PostgreSQL và tạo database xử lý riêng cho lô đó. Tắt **Tiêm lỗi giả lập** nếu muốn số dòng Bronze bằng đúng số dòng đã chọn.
2. Quản trị viên cập nhật trạng thái, chọn lô, kiểm tra hoặc chỉnh ánh xạ, chạy thử rồi xác nhận. Worker chạy DQ. Một lô chờ duyệt vẫn để worker xử lý các lô khác.
3. Quản trị viên duyệt đề xuất. Sau khi sửa hoặc hoàn tác, đưa lô vào hàng đợi DQ lần nữa. Khi đạt ngưỡng, chọn **Phát hành vào Gold chung**.
4. `registry_gold.release` lưu lịch sử theo lô. Bốn bảng `registry_gold.omop_*` lưu dữ liệu đã phát hành, có mã bệnh viện, mã lô và ID dòng nguồn. ID người bệnh và ID sự kiện ở Gold là ID chung do PostgreSQL cấp. Phát hành lại cùng một lô trả về kết quả đã có.

Gold cộng dồn các lô đã phát hành. Danh tính trong bản demo được giữ theo lô. Đối chiếu cùng một người qua nhiều lần gửi hoặc nhiều bệnh viện cần một quy trình định danh riêng. Bản thử nghiệm giữ lại database xử lý và file gốc từng lô để xem lịch sử.

Trang quản trị cho phép lọc theo bệnh viện, xem số dòng Bronze từng lô và mở mẫu tối đa 25 dòng của lô đang chọn. Để chỉ xem trạng thái và số dòng trong terminal, dùng `--list`. Có thể thêm `--hospital` để lọc từng nguồn.

```powershell
.\.venv\Scripts\python.exe -m hf_omop_demo.registry_batches --list --hospital A
.\.venv\Scripts\python.exe -m hf_omop_demo.registry_batches --list --hospital B
```

Để kiểm tra tích hợp, dùng một máy chủ PostgreSQL thử nghiệm riêng với database trung tâm trống rồi chạy `python tests/registry_batches_e2e.py`.
