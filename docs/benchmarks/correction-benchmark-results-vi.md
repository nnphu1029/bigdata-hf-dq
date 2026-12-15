# Kết quả benchmark Correction Agent — 15/12/2026

Thiết kế và lệnh tái lập: [correction-benchmark-vi.md](correction-benchmark-vi.md).

Lần chạy chính: `outputs/runs/correction_benchmark/20261214_234315_f8c243/`.
Tên thư mục dùng UTC. Chạy 18 ca: ba quy mô × ba seed × hai chế độ, mật độ lỗi 5%.

N là **tổng dòng CDM**, chia đều bốn bảng, không phải số dòng Bronze của bộ
harmonization. Fixture có 8 luật/9 biến thể, gồm 6 fixer và các ca phải để người duyệt.
Findings đã được chuẩn bị trước; không bao gồm phát hiện DQ, áp dụng sửa hoặc Gold.

## Kết quả tốc độ, RAM và token

Các số dưới đây là median trên ca `OK`. RAM là peak RSS được lấy mẫu riêng giai
đoạn sinh đề xuất, theo MiB. Thời gian lưu vào DB được tách khỏi thời gian agent.

| Tổng dòng CDM | Chế độ | Ca OK / đã chạy | Agent (s) | Lưu DB (s) | RAM agent (MiB) | Token vào / ra |
|---:|---|---:|---:|---:|---:|---:|
| 100.000 | Rule only | 3/3 | 0,044 | 0,064 | 147,71 | 0 / 0 |
| 100.000 | Rule + Gemini | 2/3 | 19,267 | 0,072 | 150,37 | 2.181 / 717 |
| 1.000.000 | Rule only | 3/3 | 0,491 | 0,421 | 168,74 | 0 / 0 |
| 1.000.000 | Rule + Gemini | 3/3 | 25,938 | 0,435 | 175,32 | 2.233 / 607 |
| 10.000.000 | Rule only | 3/3 | 6,243 | 4,263 | 425,65 | 0 / 0 |
| 10.000.000 | Rule + Gemini | 3/3 | 21,120 | 4,124 | 428,18 | 2.284 / 711 |

Thời gian agent là wall time của hàm production `build_proposals()`, bao gồm đọc
findings, truy vấn giá trị hiện tại và tạo preview. RAM worker toàn vòng đời có thể
cao hơn do serialize và ghi đề xuất. PostgreSQL được đo riêng trong tài nguyên
container, không cộng vào cột RAM worker ở bảng này.

Mỗi ca 100K/1M/10M có tương ứng 5K/50K/500K findings, nhưng chỉ có 8 nhóm luật.
Token đầu vào tăng ít vì LLM nhận tối đa 5 mẫu mỗi nhóm, không nhận toàn bộ findings.
Thời gian LLM ở 1M cao hơn 10M trong lần đo này không chứng minh dữ liệu lớn làm API
nhanh hơn: latency mạng, backend và retry có biến động. Đọc median cùng min/max
trong aggregate.csv; không suy diễn quy luật latency LLM từ ba seed.

## Độ đúng và ca suy giảm

Cả 18 ca đều có precision thao tác = recall thao tác = 100% trên fixture;
không có thao tác sai, sửa dòng sạch hoặc sửa ca phải abstain. Số đề xuất lưu bằng
số đề xuất tạo. Các ca thiếu nguồn số được giữ nguyên cho người duyệt.

Ca `100K, seed=44, rule_llm` bị HTTP 429 ở nhóm `DRUG_NEGATIVE_REFILLS` sau cả ba
attempt. Agent fallback đúng về đề xuất tất định, nhưng thiếu phần giải thích LLM
của nhóm đó. Trạng thái được ghi `DEGRADED`, không đưa vào thống kê ca LLM thành công.
Thời gian ca này là 19,367 giây. Không xóa hoặc ghi đè bằng lần chạy lại.

Một số ca OK có retry rồi thành công. Usage của request bị từ chối không được nhà
cung cấp trả về nên `token_usage_complete=false`; tổng token là phần quan sát được,
không phải hóa đơn chắc chắn. Không ước lượng chi phí tiền từ các tổng này.

Đây là điểm của fixture remediation đã gán nhãn, không phải độ chính xác lâm sàng.
Chưa bao phủ tất cả fixer, xóa trùng hoặc lỗi chồng nhau. Chưa có đánh giá con người
về chất lượng giải thích. Bật Gemini trong cấu hình này không thay thao tác sửa của fixer.

## Tài nguyên và môi trường

- Docker Linux, Python trong image `hf-dq-vm:local`; hash image và hash mã nguồn được lưu.
- Docker được cấp khoảng 7,61 GiB RAM, 20 CPU logic; PostgreSQL giới hạn 3 GiB,
  worker 4 GiB. PostgreSQL 16.16.
- Peak container lấy mẫu toàn lần chạy: PostgreSQL khoảng 1,22 GiB, worker 0,55 GiB;
  tổng đồng thời cao nhất khoảng 1,77 GiB. Bao gồm chuẩn bị dữ liệu và lưu kết quả;
  không coi đây là RAM riêng của agent. Docker CLI loại inactive file cache.
- Lấy mẫu worker mỗi 0,1 giây; Docker khoảng 5–7 giây, có thể bỏ lỡ peak ngắn.
- Database và container tạm đã được dọn. Tất cả 18 ca ghi `db_dropped=true`.
- Mã thoát 1 của lần chạy chính là có chủ đích để báo ca DEGRADED, không phải mất
  kết quả benchmark. Cả 18 ca đều đã ghi result và quality metrics.

## Tệp bằng chứng

- [Summary từng ca](../../outputs/runs/correction_benchmark/20261214_234315_f8c243/results/summary.csv).
- [Median/min/max](../../outputs/runs/correction_benchmark/20261214_234315_f8c243/results/aggregate.csv).
- [Details đầy đủ](../../outputs/runs/correction_benchmark/20261214_234315_f8c243/results/details.json).
- [Manifest và hash mã](../../outputs/runs/correction_benchmark/20261214_234315_f8c243/results/run_manifest.json).
- [Tổng hợp tài nguyên container](../../outputs/runs/correction_benchmark/20261214_234315_f8c243/resource_summary.json).
- Mỗi thư mục ca có stage metrics, ground truth, chất lượng thao tác, usage từng
  request và mẫu đề xuất/giải thích để reviewer kiểm tra.

Kiểm chứng triển khai: smoke test 2.000 dòng chạy với PostgreSQL và Gemini thật;
32 kiểm thử Correction Agent/benchmark, 30 qua và 2 bỏ qua do cần DB demo có sẵn.
Hai kiểm thử bỏ qua không được tính là đã xác minh transaction/UI trên DB thực.
