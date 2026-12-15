# Benchmark: thiết kế và kết quả

[Tổng hợp thực nghiệm theo RQ1–RQ3 và kết quả Docker trên Google Cloud](MEDHARMONIQ_RQ_EVIDENCE_VI.md).

## Correction Agent

- [Thiết kế và cách chạy](CORRECTION_BENCHMARK_VI.md).
- [Báo cáo 100K / 1M / 10M](CORRECTION_BENCHMARK_RESULTS_VI.md).
- [Summary từng ca](../../outputs/runs/correction_benchmark/20261214_234315_f8c243/results/summary.csv).
- [Median/min/max](../../outputs/runs/correction_benchmark/20261214_234315_f8c243/results/aggregate.csv).

N là **tổng dòng CDM**, chia bốn bảng. Ma trận chính có 18 ca, mật độ lỗi 5%:
17 OK và 1 DEGRADED do Gemini HTTP 429. Đây là benchmark sinh đề xuất trên fixture,
không bao gồm phát hiện DQ hoặc thực thi sửa. Smoke test 2.000 dòng đã được tách
sang `outputs/smoke/correction/`, không dùng làm số liệu benchmark chính.

## Harmonization Agent

- [Thiết kế, kịch bản và hướng dẫn đánh giá](../HARMONIZATION_AGENT_DESIGN_VI.md).
- [Độ chính xác heuristic/hybrid/LLM](../../outputs/runs/harmonization_benchmark/summary_20261209_021622.csv).
- [Độ chính xác Liquid d1.2](../../outputs/runs/harmonization_benchmark/summary_20261209_021711.csv).
- [Độ chính xác Liquid d1.3-ultra](../../outputs/runs/harmonization_benchmark/summary_20261209_021823.csv).
- [Quy mô 10K / 100K / 1M](../../outputs/runs/scalability_benchmark/scalability_20261209_022017.csv).
- [Quy mô 10M](../../outputs/runs/scalability_benchmark/scalability_20261214_232536.csv).

Benchmark scalability harmonization dùng N **dòng Bronze** và ghi riêng số dòng
CDM sau chuyển đổi. Không so sánh trực tiếp hai agent chỉ theo nhãn N.

## Luồng Bronze → Gold

- [Script, workload và tiêu chí SRS](PIPELINE_BENCHMARK_VI.md).
- [Kết quả 100K: nhánh chặn và nhánh phát hành](PIPELINE_BENCHMARK_RESULTS_VI.md).
- [Lượt 1M bị OOM; 10M chưa chạy](PIPELINE_BENCHMARK_OOM_VI.md).
- Workload exploratory giữ ca Gate bị chặn; workload gold_positive có nhãn sạch
  để kiểm thử duyệt → sửa → DQ lại → phát hành, giữ ngưỡng 80%.

## Log pipeline cũ

[Kho lưu trữ pipeline 100K/1M](../../outputs/archive/legacy_pipeline/README.md)
giữ nguyên log lịch sử. Các log này không thay thế báo cáo benchmark mới.

## Quy ước hiện tại

- Mã benchmark ở `src/benchmark/`; tài liệu benchmark ở `docs/benchmarks/`.
- Kết quả chính ở `outputs/runs/`; kiểm tra thử nhỏ ở `outputs/smoke/`.
- Tên lần chạy dùng UTC; xem manifest để biết cấu hình và thời điểm.
- Các thư mục harmonization/scalability cũ được giữ nguyên vì UI đang đọc chúng.
- Benchmark tải thưa có hai mức mật độ lỗi tại 1 triệu dòng nguồn. Runner Linux lưu riêng cấu hình Docker, kết quả từng ca và checkpoint tải dày.
