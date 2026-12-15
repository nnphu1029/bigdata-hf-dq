# Kết quả chạy và log

| Thư mục | Nội dung |
|---|---|
| `runs/harmonization_benchmark/` | CSV đánh giá độ chính xác ánh xạ |
| `runs/scalability_benchmark/` | Kết quả quy mô harmonization và chuyển đổi CDM |
| `runs/correction_benchmark/` | Các lần benchmark chính của Correction Agent |
| `runs/pipeline_benchmark/` | Đo Bronze → Gold và đối chiếu SRS, mỗi lần chạy có analysis_bundle.txt |
| `smoke/correction/` | Lần kiểm tra nhỏ, không dùng làm benchmark chính |
| `archive/legacy_pipeline/` | Log pipeline 100K/1M được lưu trữ từ thư mục logs cũ |

Điểm bắt đầu để đọc kết quả: [mục lục benchmark](../docs/benchmarks/README.md).

Các đường dẫn trong `runs/` đang được script và UI sử dụng; khi thay đổi phải cập
nhật cả nơi ghi, nơi đọc và liên kết tài liệu. Bước dọn hiện tại giữ nguyên chúng.

Smoke test mặc định được Git bỏ qua. Các kết quả chính được chọn được giữ theo
quy tắc `.gitignore`; file đã tồn tại trên máy không có nghĩa là đã được Git theo dõi.
Lần chạy harmonization 10M và lần correction chính đã có ngoại lệ để Git theo dõi.

Mọi file của lần smoke test cũ đã được chuyển nguyên vẹn. Manifest/log lịch sử có
thể ghi đường dẫn lúc chạy; các nội dung này được giữ để bảo toàn bằng chứng.
