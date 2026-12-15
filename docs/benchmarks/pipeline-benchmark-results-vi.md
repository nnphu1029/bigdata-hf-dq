# Kết quả Bronze → Gold, 100K — 15/12/2026

Thiết kế và lệnh chạy lại: [pipeline-benchmark-vi.md](pipeline-benchmark-vi.md).

## Nhánh bị chặn và nhánh phát hành

| Workload | Chạy bởi | Tỷ lệ đủ điều kiện | Ngưỡng | Kết quả |
|---|---|---:|---:|---|
| Exploratory, `20261215_002054_bf6b55` | Người dùng | 63,8297% | 80% | GOLD_BLOCKED |
| Positive có nhãn, `20261215_004233_53140b`, trước sửa | Codex theo ủy quyền | 71,264% | 80% | Gate chưa đạt |
| Positive có nhãn, cùng lần chạy, sau sửa và DQ lại | Codex theo ủy quyền | 95,044% | 80% | GOLD_PUBLISHED |

Workload positive được định nghĩa trước khi chạy: 50K bệnh nhân, hai sự kiện mỗi
bệnh nhân, phân bố đo ổn định giữa reference/current; 10K bản ghi bị đảo cận đo,
2,5K bản ghi sai số ngày cấp thuốc. Không thay ngưỡng, tắt detector hoặc xóa findings.
Duyệt được ghi là `delegated_synthetic_oracle`, không phải người duyệt lâm sàng.

Lượt positive đầu tiên `20261215_004001_ba6109` dừng trước ETL vì bộ kiểm tra đơn vị
coi bpm và /min là khác nhau. Đã sửa kiểm tra theo bảng đơn vị được quản lý, có
kiểm thử cả alias tương đương và creatinine có hệ số khác. Lượt lỗi được giữ riêng,
không ghi đè, không đưa vào số liệu của lượt hoàn tất.

## Hiệu năng của lượt hoàn tất

| Bước | Kết quả |
|---|---:|
| Nạp Bronze | 1,004 giây; 99.577 dòng/giây |
| Profile mẫu | 0,145 giây |
| Đề xuất mapping | 1,155 giây |
| Bronze → CDM | 9,740 giây |
| DQ ban đầu đầy đủ | 26,277 giây |
| Riêng 33 luật SQL | 8,707 giây |
| Chuẩn bị đặc trưng + IQR/PSI/IF | 12,534 giây |
| Sinh đề xuất sửa | 11,637 giây |
| Áp dụng 22.500 thay đổi | 172,220 giây |
| DQ sau sửa | 20,617 giây |
| Commit phát hành Gold | 1,598 giây |
| Máy xử lý từ Bronze đến đề xuất | 50,204 giây |
| Máy xử lý từ Bronze đến commit Gold | 244,667 giây (~4 phút 05 giây) |
| Thời gian thực từ Bronze đến commit Gold | 296,018 giây (~4 phút 56 giây) |

Machine timings loại trừ sinh dữ liệu, đợi launcher/duyệt và các phép dựng oracle,
kiểm chứng bổ sung. Wall time gồm các khoảng trước commit. Sau commit còn có phép
đối chiếu toàn bộ nội dung Gold kéo dài 41,281 giây; không cộng vào thời gian tới
commit Gold. Chi phí áp dụng sửa là phần lớn nhất trong lượt này (~70% active time),
cần báo cáo riêng thay vì dùng thời gian sinh đề xuất đại diện cho sửa dữ liệu.

Bốn ngưỡng hiệu năng 100K của SRS đều đạt theo quan sát: Bronze ≥5K/giây, SQL <30s,
bất thường <60s, nạp tới đề xuất <300s. SRS chưa đặt ngưỡng thời gian riêng tới Gold.
Chỉ có một lần chạy hoàn tất, chưa tính median hoặc p95.

## Độ đúng, Gate và Gold

- Trước sửa: 24.978 findings, 4 nhóm. Toàn bộ 22.500 thao tác khớp oracle độc lập
  trước khi gọi executor production.
- Sửa 12.500 bản ghi mục tiêu; toàn dòng sau sửa khớp kỳ vọng sạch ở 100% mục tiêu.
  Không phát hiện bản ghi ngoài mục tiêu bị hỏng, mất hoặc sinh thêm.
- Gate từ chối dùng DQ cũ ngay sau sửa; lần DQ mới hoàn tất rồi mới xét phát hành.
- Sau sửa: 2.478 ứng viên Isolation Forest còn lại; giữ nguyên cho người duyệt,
  không gọi các ứng viên này là lỗi lâm sàng đã được xác nhận hoặc tự xóa chúng.
- 47.522/50.000 bệnh nhân đủ điều kiện, đạt 95,044%.

| Bảng Gold | Số dòng |
|---|---:|
| PERSON | 47.522 |
| CONDITION_OCCURRENCE | 95.044 |
| MEASUREMENT | 760.352 |
| DRUG_EXPOSURE | 95.044 |
| Tổng | 997.962 |

Đối chiếu multiset toàn dòng của từng bảng Gold với CDM thuộc tập bệnh nhân Gold:
chênh lệch 0 ở cả bốn bảng. Số PERSON Gold cũng khớp số bệnh nhân đủ điều kiện Gate.

**FR-GLD-03 chưa đạt phần phát hành lặp**: hàm hiện trả ValueError khi phát hành lại,
trong khi SRS yêu cầu trả bản đã có. Báo cáo giữ FAIL, dù lần phát hành đầu đã thành
công. Chưa thử lỗi giữa transaction để chứng minh atomicity, chưa thử rollback,
concurrency, nhiều bệnh viện hoặc UI. Không tuyên bố toàn bộ SRS đã được nghiệm thu.

Độ chính xác sửa 100% chỉ của hai loại lỗi tổng hợp đã tiêm. Precision/recall phát
hiện tổng thể chưa có oracle phủ mọi loại, nên vẫn NOT_TESTED; không suy ra từ số
findings hoặc từ tỷ lệ đủ điều kiện Gold.

## Tài nguyên và API

Worker peak RSS lấy mẫu ở giai đoạn xử lý: 1.461,66 MiB (~1,43 GiB). PostgreSQL có
giới hạn 1 GiB, worker 5 GiB; mỗi container quota 2 CPU. Docker có 20 CPU logic và
7,61 GiB RAM: **khác cấu hình tham chiếu 4 vCPU/16 GB RAM của SRS**. Các nhãn PASS
là so ngưỡng trên môi trường đo, không phải chứng nhận trên máy tham chiếu.

Docker sampling ghi peak đồng thời hai container ~1,73 GiB, gồm cả setup, oracle,
sửa và kiểm chứng. Peak RSS worker có thể lớn hơn peak container quan sát được do
chu kỳ lấy mẫu khác nhau và Docker loại inactive file cache; không cộng hai kiểu
số đo thành một tổng. PostgreSQL có lúc chạm giới hạn bộ nhớ container.

Liquid d1.3-ultra xử lý cả 24 cột: 16.189 input tokens; không có cột chuyển System-2.
Correction Agent dùng Gemini: 1.319 input / 304 output tokens, không có advice lỗi.
DQ lại chỉ còn nhóm thống kê nên không gọi LLM bổ sung. Usage ghi riêng theo backend.

## Bằng chứng và chạy lại

- [Analysis bundle](../../outputs/runs/pipeline_benchmark/evidence/gold_positive_20261215_004233_53140b/analysis_bundle.txt).
- [Report JSON](../../outputs/runs/pipeline_benchmark/evidence/gold_positive_20261215_004233_53140b/n100000/report.json).
- [Thời gian và RAM từng bước](../../outputs/runs/pipeline_benchmark/evidence/gold_positive_20261215_004233_53140b/n100000/stage_metrics.csv).
- [Chất lượng sửa](../../outputs/runs/pipeline_benchmark/evidence/gold_positive_20261215_004233_53140b/n100000/correction_quality.json).
- [Ca exploratory bị chặn](../../outputs/runs/pipeline_benchmark/evidence/exploratory_20261215_002054_bf6b55/analysis_bundle.txt).

```powershell
powershell -ExecutionPolicy Bypass -File .\src\benchmark\pipeline\run_docker.ps1 -Scales 100000 -Scenario gold_positive -SyntheticReview -Reviewer benchmark-operator
```

Đã qua 10 kiểm thử của threshold/fixture/delegated review. Không đổi logic production
Gold, detector hoặc executor để làm ca này đạt. Database/container/volume tạm đã
được dọn; báo cáo và bản sao bằng chứng vẫn được giữ trên host.
