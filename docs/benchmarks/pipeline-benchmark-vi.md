# Benchmark Bronze → Gold theo SRS

Script Windows/Docker: `src/benchmark/pipeline/run_docker.ps1`.
Yêu cầu Docker Desktop đang chạy và có image `hf-dq-vm:local`, `postgres:16`.
Đọc nhà cung cấp/key từ `.env`; nếu chưa có image ứng dụng:
`docker build -t hf-dq-vm:local .`.

## Chạy lại ca phát hành Gold có nhãn

Từ thư mục repo, trong PowerShell:

```powershell
powershell -ExecutionPolicy Bypass -File .\src\benchmark\pipeline\run_docker.ps1 -Scales 100000 -Scenario gold_positive -SyntheticReview -Reviewer benchmark-operator
```

Lệnh trên là lựa chọn chủ động cho **ca tổng hợp có nhãn** và duyệt kiểm thử theo
oracle. Script xác minh toàn bộ ánh xạ rồi chỉ duyệt các thao tác old/new khớp
ground truth trước khi gọi executor production. Thao tác thiếu, thừa hoặc sai làm
lần chạy dừng. Cờ này không dùng được cho ca `exploratory`, không thay tính năng
duyệt của ứng dụng, và không chứng minh đã kiểm thử người dùng thật trên UI.
Người thực hiện và chế độ duyệt được lưu trong state/approval/ledger.

Ngưỡng Gold của chế độ này cố định **80%**. Bộ luật và các tham số IQR/PSI/IF giữ
nguyên cấu hình production. Nếu Gate không đạt, script ghi `GOLD_BLOCKED` và kết
thúc với lỗi; không hạ ngưỡng hoặc bỏ findings để ép phát hành.

Muốn tự duyệt từng bước, bỏ `-SyntheticReview`. Script hỏi duyệt mapping, các group
ID muốn áp dụng và xác nhận PUBLISH. Không có thao tác sửa nào chỉ vì một đề xuất
được sinh ra. `-Offline` chạy không API và được ghi rõ trong kết quả.

## Hai workload độc lập

`exploratory` là workload ngẫu nhiên trước đây, gồm thiếu dữ liệu, đơn vị chưa ánh
xạ và ứng viên bất thường. Lần 100K `20261215_002054_bf6b55` đạt 63,83% bệnh nhân
đủ điều kiện và bị chặn ở ngưỡng 80%; giữ kết quả này làm bằng chứng ca bị chặn.

`gold_positive` là kiểm thử nhánh thành công, không đại diện phân bố bệnh viện:

- Mỗi bệnh nhân có một sự kiện reference và một sự kiện current. Giá trị đo có
  phân bố hữu hạn và giống nhau giữa hai kỳ, tránh tạo drift ngoài mục tiêu kiểm thử.
- 20% bệnh nhân có cặp cận LVEF bị đảo ở sự kiện current; thêm 5% bệnh nhân khác có
  số ngày dùng thuốc 21 trong khi khoảng ngày tương ứng 7 ngày.
- Với 100K dòng nguồn: 50K bệnh nhân, 10K dòng lỗi cận, 2,5K dòng lỗi thời lượng,
  tổng 22,5K thao tác kỳ vọng. Đây là lịch tiêm cố định trước khi chạy detector.
- `fixture_manifest.json` lưu lịch tiêm, seed, số lỗi và giá trị sạch. ID CDM mục
  tiêu được liên kết qua mã bệnh nhân và ngày sự kiện, độc lập với đề xuất agent.
- Hash toàn dòng kỳ vọng được tạo trước sửa: các ô tiêm lỗi dùng giá trị sạch đã
  định trước; những ô khác lấy từ CDM trước sửa. Sau DQ kiểm tra lại, đối chiếu mọi
  dòng để đo khớp bản ghi mục tiêu và phát hiện hồi quy ngoài mục tiêu.

Các chỉ số độ đúng sửa của ca này chỉ áp dụng cho hai loại lỗi đã tiêm. Không dùng
chúng thay cho precision/recall phát hiện trên toàn danh mục luật hoặc độ chính xác
lâm sàng. Những yêu cầu chưa có bằng chứng vẫn là NOT_TESTED/PARTIAL.

## Luồng và cách tính thời gian

Sinh CSV (chuẩn bị) → nạp Bronze → profile mẫu → đề xuất mapping → dry-run → duyệt
→ ETL CDM → DQ đủ 33 luật và IQR/PSI/IF → sinh/lưu đề xuất → duyệt theo ground truth
→ áp dụng có ledger → xác nhận DQ cũ bị Gate chặn → DQ mới → xét Gate → phát hành
bốn bảng Gold → đối chiếu đầy đủ nội dung Gold → thử phát hành lặp.

- N là **dòng Bronze**, khác N tổng dòng CDM trong benchmark Correction Agent.
- `machine_to_proposals_s`: tổng thời gian các bước xử lý từ COPY đến lưu đề xuất.
- `machine_bronze_to_gold_s`: thêm áp dụng sửa, DQ/đề xuất mới, Gate và commit Gold.
- Các số machine loại trừ sinh dữ liệu, chờ người dùng/launcher và các phép chuẩn
  bị oracle/kiểm chứng có tiền tố `oracle_`/`verify_`.
- `wall_bronze_to_proposals_s`, `wall_bronze_to_gold_s`: thời gian thực từ bắt đầu
  COPY, gồm chờ duyệt, startup các phase, oracle và kiểm chứng trước phát hành.
- `stage_metrics.csv` tách từng bước, có CPU worker, RSS đầu/đỉnh lấy mẫu 0,1 giây.
  Container PostgreSQL/worker được lấy mẫu khoảng 4–6 giây; có thể bỏ lỡ peak ngắn.
- Khi worker bị kill, báo cáo không dùng các stage trước đó làm peak RSS toàn
  lượt. Peak container được ghi riêng; `dq_progress_initial.json` và bản recheck
  giữ thời gian SQL/model đã xong và xác định phần RUNNING bị gián đoạn.
- Token harmonization và Correction Agent được ghi riêng; chỉ cộng usage nhà cung
  cấp thực trả về. Usage thiếu được đánh dấu, không suy ra hóa đơn từ số quan sát.

## Đối chiếu SRS

| Tiêu chí 100K | Ngưỡng |
|---|---|
| Thông lượng Bronze | ≥ 5.000 dòng/giây |
| 33 luật SQL | < 30 giây |
| Bất thường, gồm chuẩn bị đặc trưng | < 60 giây |
| Nạp đến đề xuất | < 300 giây |

Đối với bất thường, ghi cả thời gian model và tổng chuẩn bị + model; dùng tổng để
đối chiếu theo cách hiểu thận trọng. SRS chỉ yêu cầu đo/báo cáo ở 1M và 10M, không
đặt thêm ngưỡng. Nạp tới Gold cũng chỉ đo/báo cáo vì SRS chưa đặt giới hạn riêng.

Máy tham chiếu SRS là 4 vCPU/16 GB RAM. Launcher cấp quota 2 CPU/container và
chọn giới hạn RAM theo Docker thực tế, tối đa khoảng 15 GiB cho hai container.
Nếu khác cấu hình tham chiếu, số PASS/FAIL là đối chiếu quan sát được; không tuyên
bố nghiệm thu trên máy tham chiếu. Có đủ RAM trên máy vật lý chưa chắc Docker đã
được cấp đủ RAM: đọc `environment.json`.

Hàm Gold hiện từ chối phát hành lặp thay vì trả bản đã có như FR-GLD-03. Script
thử hành vi thật, ghi FAIL khi xảy ra; không bỏ phép kiểm tra này để làm báo cáo đẹp.
Mã thoát 0 của launcher chỉ cho biết các phase chạy hoàn tất; xem bảng functional
checks để biết từng yêu cầu đạt hay chưa, không dùng mã thoát thay kết luận nghiệm thu.

## Kết quả

Mỗi lần chạy mới lưu riêng trong `outputs/runs/pipeline_benchmark/<UTC_run_id>/`.
File dễ gửi để phân tích: **`analysis_bundle.txt`**. Trong từng thư mục N có:

- `state.json`, `report.json`, `analysis.txt`: trạng thái, cấu hình, quyết định và kết quả.
- `performance_checks.csv`, `functional_checks.csv`: đối chiếu từng yêu cầu.
- `stage_metrics.csv`, các log phase và `dq_artifacts/`: số liệu và đầu ra DQ.
- `mapping.json`, preview, `review_groups.json`, `review_ops/`, `approval.json`.
- `fixture_manifest.json`, `correction_quality.json`, Gate trước/sau sửa khi có oracle.
- Các file usage API, kết quả áp dụng và số lượng/chênh lệch nội dung Gold.

Database, container và volume benchmark được dọn khi kết thúc; file báo cáo và
CSV tổng hợp được giữ trên host. Lần chạy trước không bị ghi đè. Kết quả chưa được
chọn làm bằng chứng trong repo mặc định bị `.gitignore` bỏ qua.
