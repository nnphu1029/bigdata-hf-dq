# Hình trình bày MedHarmoniQ

Các ảnh JPEG trong thư mục này là sơ đồ tóm tắt, không phải ảnh chụp ứng dụng hay kết quả benchmark.

| File | Nội dung và phạm vi |
|---|---|
| `system-architecture.jpg` | Bốn trang Streamlit, hai agent, DQ và Gold Gate; phù hợp source hiện tại |
| `data-flow.jpg` | Bronze → CDM → DQ/duyệt → Gold, artifact theo run; cần kiểm định lại sau sửa |
| `data-quality.jpg` | SQL, chuẩn hóa đơn vị, IQR/PSI/IF; kết quả thống kê cần người duyệt diễn giải |
| `harmonization-agent.jpg` | Luồng suy luận giản lược; compiler cũng được dùng bên trong dry-run, không phải chỉ sau người duyệt. Xem PDF chi tiết để đọc điều kiện chuyển System-2 về đơn vị/ngày |
| `correction-agent.jpg` | Executor sau phê duyệt, guard, ledger, hoàn tác và DQ lại |
| `cloud-deployment.jpg` | App:8080, host:8501, PostgreSQL nội bộ, hai volume. Tailscale Funnel là phương án bổ sung của quản trị viên; Compose/Ansible không tự cài hoặc bật Funnel. Không suy ra dịch vụ đã được công bố Internet từ hình này |

Đã bỏ ảnh luồng nghiệp vụ có ô “API: nạp dữ liệu/truy vấn/xuất kết quả” vì repo chưa cung cấp dịch vụ HTTP API đó. Giữ các API mô hình ngôn ngữ tùy chọn như source đang hỗ trợ.

Ba PDF mới đã chuyển về nhóm hình tương ứng, dưới tên `figure-vi.pdf`: [hiệu chỉnh](../correction-mechanism/figure-vi.pdf), [hài hòa](../harmonization-mechanism/figure-vi.pdf), [kiến trúc chức năng](../system-architecture-v2/figure-vi.pdf). Nội dung trích xuất khớp các giới hạn mẫu, bốn bảng CDM, 33 luật SQL, 19 mục trong `FIXERS`, duyệt và sổ cái. Các số minh họa không phải số liệu thực nghiệm. File PDF được giữ nguyên nội dung.
