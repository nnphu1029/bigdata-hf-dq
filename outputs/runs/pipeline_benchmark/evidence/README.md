# Bằng chứng benchmark Bronze → Gold được chọn

- `exploratory_20261215_002054_bf6b55/`: lượt 100K do người dùng chạy, Gate chặn ở
  63,8297%, ngưỡng 80%, không có thao tác sửa đủ căn cứ.
- `gold_positive_20261215_004233_53140b/`: lượt 100K có nhãn sạch, thực hiện duyệt
  tổng hợp theo ủy quyền, sửa, DQ lại và phát hành ở ngưỡng 80%.
- `gold_positive_1m_oom_20261215_005627_9e081f/`: lượt 1M bị worker OOM ở bước
  chuẩn bị đặc trưng, giới hạn 5 GiB; 10M chưa bắt đầu. Báo cáo gốc có peak RSS
  chưa đầy đủ; xem [phân tích OOM](../../../../docs/benchmarks/PIPELINE_BENCHMARK_OOM_VI.md).

Đây là bản sao có đối chiếu hash của báo cáo, manifest, mapping, usage, các bảng
số liệu và log phase. Không kèm CSV nguồn lớn, Parquet hoặc JSON toàn bộ thao tác;
các file đầy đủ vẫn nằm trong thư mục lần chạy gốc trên máy đã chạy. Database và
container tạm đã được dọn. Không coi hai workload khác nhau là phép so sánh tốc độ
cùng phân bố đầu vào.

Thiết kế và cách tái lập: [PIPELINE_BENCHMARK_VI.md](../../../../docs/benchmarks/PIPELINE_BENCHMARK_VI.md).
