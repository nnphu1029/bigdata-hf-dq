# Benchmark hiệu năng sinh đề xuất của Correction Agent

Script: `src/benchmark/correction/eval_correction.py`. Trình chạy Windows/Docker:
`src/benchmark/correction/run_docker.ps1`.

## Phạm vi và đơn vị dữ liệu

Đo Correction Agent khi đã có findings, không đo phát hiện lỗi DQ, harmonization,
áp dụng sửa, rollback hoặc phát hành Gold. Bộ benchmark này không tự duyệt hay sửa
dữ liệu. Mỗi ca dùng database tên ngẫu nhiên mới và tiến trình Python mới; database
được xóa sau ca. Trình chạy Docker dùng PostgreSQL riêng, không kết nối DB ứng dụng.

`N` là **tổng số dòng trong bốn bảng CDM**: PERSON, CONDITION_OCCURRENCE,
MEASUREMENT, DRUG_EXPOSURE, chia gần đều. Với N=10M, mỗi bảng có 2,5M dòng.
Đây là đầu vào trực tiếp của Correction Agent. Benchmark harmonization dùng N dòng
Bronze, có thể sinh nhiều dòng CDM hơn; không đối chiếu throughput hai agent chỉ
bằng nhãn N. Số dòng từng bảng được lưu trong JSON ground truth và result.

## Ma trận mặc định

| Trục | Giá trị |
|---|---|
| Tổng dòng CDM | 100.000 / 1.000.000 / 10.000.000 |
| Seed | 42 / 43 / 44 |
| Chế độ | `rule_only`, `rule_llm` |
| Mật độ lỗi | 1/20 dòng (5%), ghi cả tỷ lệ thực tế |
| Số lần chạy | 18 ca, chưa gồm smoke test |
| Đề xuất thao tác từ LLM | Tắt: `CORRECTION_ALLOW_LLM_EDITS=0` |

Hai chế độ dùng cùng lịch tiêm lỗi theo seed, cùng bảng và findings. Thứ tự chế độ
đảo theo seed để giảm thiên lệch do luôn chạy một chế độ trước. Không khẳng định
đây là phép đo cold cache: OS cache không được xóa. Dữ liệu được ANALYZE trước đo.
Mỗi seed đổi vị trí lỗi; dữ liệu nền là fixture đơn giản, không phải phân bố bệnh viện thật.

Correction Agent chỉ dùng Gemini/LLM để bổ sung giải thích trong cấu hình này;
Liquid AI là backend harmonization, không tham gia benchmark Correction Agent.

## Bộ ca và ground truth

Phiên bản `correction-v1-9variants-8rules` gồm:

| Bảng | Luật / biến thể | Kỳ vọng |
|---|---|---|
| PERSON | `PERSON_BIRTH_COMPONENTS_INVALID` | Bỏ tháng không hợp lệ và ngày phụ thuộc |
| PERSON | `PERSON_BIRTH_YEAR_RANGE` | Để người duyệt, không đoán năm sinh |
| CONDITION | `CONCEPT_ID_NEGATIVE` | Remediation về concept 0, không phục hồi mã thật |
| CONDITION | `CONDITION_DATE_ORDER` | Hoán đổi cặp ngày đã được gán nhãn đảo |
| MEASUREMENT | `MEASUREMENT_RANGE_ORDER` | Hoán đổi cả hai cận đã được gán nhãn đảo |
| MEASUREMENT | `MEASUREMENT_RESULT_MISSING`, nguồn số | Phục hồi từ giá trị nguồn |
| MEASUREMENT | `MEASUREMENT_RESULT_MISSING`, nguồn ERR | Không đoán kết quả |
| DRUG | `DRUG_NEGATIVE_REFILLS` | Remediation về NULL, không phục hồi số thật |
| DRUG | `DRUG_NEGATIVE_QUANTITY` | Để người duyệt |

Có 8 nhóm luật, 9 biến thể, trong đó 6 luật có fixer. Chưa bao phủ tất cả 19 fixer,
chưa đo nhóm trùng lặp, tương tác nhiều lỗi trên cùng ô hay độ chính xác lâm sàng.
Fixture cố ý không có lỗi chồng nhau để giữ workload ổn định khi tăng N.

Findings được dựng theo lịch tiêm lỗi, theo hợp đồng `analytics.issue_detail` và
`analytics.issue_group`, không chạy bộ luật DQ. Thời gian chuẩn bị fixture không
tính vào thời gian agent. Agent nhận ID, rule và bằng chứng, không nhận expected ops.
Ground truth là chính sách remediation được xác định trước, không đọc kết quả
agent để suy ra đáp án. Giá trị kỳ vọng được khai báo riêng trong `fixtures.py`.

## Các phép đo

`proposal_generation` gọi đúng `build_proposals()` của ứng dụng: đọc findings,
đọc giá trị CDM hiện tại, tạo và kiểm tra thao tác, bổ sung giải thích, tạo preview.
`proposal_persistence` gọi cùng `persist_proposals()` mà luồng ứng dụng sử dụng;
bao gồm serialize, DDL khởi tạo idempotent, INSERT và commit. Không cộng hai bước
vào thời gian DQ hay thời gian thực thi sửa.

- Tốc độ: wall time, CPU time worker, findings/giây, thao tác/giây, thời gian lưu.
- RAM: RSS worker đầu/đỉnh mỗi stage, lấy mẫu 0,1 giây. `worker_lifetime_peak_rss_mb`
  là high-water mark toàn tiến trình, bao gồm fixture và chấm điểm; không dùng thay
  cho RAM riêng giai đoạn agent. RAM tính theo MiB dù tên cột dùng `_mb`.
- Container: `container_resources.jsonl` lưu CPU, RAM, Block I/O của worker và
  PostgreSQL. `resource_summary.json` lưu peak từng container và tổng tại cùng
  thời điểm lấy mẫu. Đây là số đo toàn lần chạy, bao gồm setup; lấy mẫu khoảng
  5–7 giây có thể bỏ lỡ peak ngắn. Docker CLI loại inactive file cache trên Linux;
  không gọi số này là tổng RSS các process PostgreSQL.
- DB: dung lượng trước/sau lưu đề xuất; block read/hit, temp bytes và I/O timing
  từ `pg_stat_database`. Các bộ đếm này bao gồm setup và có độ trễ cập nhật.
- API: mỗi request/attempt có HTTP status, latency và usage do nhà cung cấp trả về.
  Ghi token input/output/total riêng vì total có thể chứa thinking tokens. Không
  ước lượng token bằng độ dài chuỗi. Usage thiếu được giữ là null; tổng token là
  tổng phần usage quan sát được, đọc cùng `token_usage_complete`.
- Lỗi: retry, request lỗi, advice thất bại và fallback. Khi advice thất bại, kết quả
  là `DEGRADED`, không được gộp như ca LLM thành công.

Precision thao tác = số thao tác đúng / tổng thao tác. Một thao tác chỉ đúng khi
đúng bảng, ID, cột, loại update, old và new; thao tác trùng chỉ được tính đúng một lần.
Recall = số thao tác đúng / số thao tác kỳ vọng. Hoán đổi thiếu một cột bị mất recall.
Thao tác lên dòng sạch, dòng không tồn tại, hoặc ca thiếu căn cứ bị tính sai.
Ghi thêm tỷ lệ abstain trên ca manual, số thao tác không hợp lệ và mẫu mismatch.

Điều kiện `quality_passed`: precision/recall đều 100%, không sửa dòng sạch hoặc ca
manual, số đề xuất lưu bằng số đề xuất sinh ra. Đây là nghiệm thu fixture đã biết,
**không phải** chứng minh agent đạt 100% trên dữ liệu bệnh viện thực. Chưa chấm
chất lượng nội dung giải thích; `proposal_samples.json` để reviewer đọc và chấm.
Lỗi còn lại sau sửa, guard và rollback thuộc benchmark executor riêng.

## Chạy

Yêu cầu Docker Desktop đang chạy; có image `hf-dq-vm:local`, `postgres:16` và `.env`.
`rule_llm` yêu cầu cấu hình Gemini/LLM, không âm thầm chạy offline khi thiếu key.

```powershell
# Kiểm tra nhỏ với hai chế độ
& ./src/benchmark/correction/run_docker.ps1 -Scales @(2000) -Seeds @(42)

# Ma trận chính: 3 kích cỡ × 3 seed × 2 chế độ
& ./src/benchmark/correction/run_docker.ps1

# Chỉ chạy offline
& ./src/benchmark/correction/run_docker.ps1 -Modes @('rule_only')
```

Nếu chưa có image: `docker build -t hf-dq-vm:local .`. Trình chạy bind-mount mã nguồn
hiện tại nên không cần build lại mỗi lần sửa script. Worker được cấp tối đa 4GiB,
PostgreSQL 3GiB; lưu cấu hình trong `environment.json`. Cần quyền tạo database
trong môi trường benchmark. Script không ghi key, prompt hoặc response thô vào log.

CLI Python tương ứng, chạy trong Linux có đủ thư viện và kết nối PostgreSQL:

```bash
python src/benchmark/correction/eval_correction.py \
  --scales 100000 1000000 10000000 --seeds 42 43 44 \
  --modes rule_only rule_llm --error-period 20
```

## Kết quả và tái lập

Trong `outputs/runs/correction_benchmark/<session>/`:

- `environment.json`, `container_resources.jsonl`, `resource_summary.json`, `docker.log`.
- `results/run_manifest.json`: cấu hình, phiên bản fixture, hash mã nguồn.
- `results/summary.csv`: một dòng mỗi ca; `details.json`: toàn bộ số liệu và trạng thái.
- `results/aggregate.csv`: median/min/max mỗi kích cỡ và chế độ, kèm số ca hoàn tất.
- Thư mục từng ca: stage metrics, ground truth manifest, quality metrics, API calls,
  advice metrics, proposal samples và worker log.

Không dùng p95 của thời gian toàn lần chạy với chỉ 3 seed. Không bỏ các ca FAILED,
TIMEOUT hoặc CRASHED khỏi báo cáo: aggregate chỉ tính ca OK nhưng giữ số ca thử và
hoàn tất, summary vẫn giữ tất cả ca. Timeout mặc định 2 giờ/ca. Kết quả được ghi
sau mỗi ca để giữ tiến độ khi ca sau thất bại. Trình chạy Docker dọn container và
volume tạm trong finally; giữ toàn bộ file báo cáo trên host.
