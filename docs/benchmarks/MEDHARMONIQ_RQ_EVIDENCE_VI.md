# Thực nghiệm MedHarmoniQ theo ba câu hỏi nghiên cứu

Bản đối chiếu sau khi đồng bộ dự án tới commit `5b6cbdc`. Các tải dùng dữ liệu tổng hợp. Giữ đơn vị quy mô, cấu hình tác tử và cách tính thời gian của từng phép đo khi tổng hợp kết quả vào báo cáo.

## RQ1 · Chuyển có chọn lọc cột bất định sang mô hình ngôn ngữ

Dùng đối chứng bốn cấu hình trên cùng sáu lược đồ. Cấu hình lai đạt 97,83% Top-1, 85,42% đúng nhãn đơn vị và chuyển trung bình 16,46% cột sang System-2. Độ trễ trung bình là 3,77 giây. Mỗi cặp cấu hình và ca lược đồ có một quan sát. Phép thử chấm nhãn ánh xạ trước khi nạp Silver.

[Kết quả theo từng lược đồ](../../outputs/runs/harmonization_benchmark/summary_20261209_021823.csv) · [Mã đánh giá ánh xạ](../../src/benchmark/harmonization/eval_harmonizer.py).

Đối chiếu giá trị trên VM Google Cloud dùng hai lược đồ, mỗi lược đồ có 300 phép đo creatinin. Cả 300 giá trị `1 mg/dL` và 300 giá trị `88,4 umol/L` cho cùng giá trị chuẩn `88,4 umol/L` với sai số tuyệt đối tối đa cho phép `1e-6`. Cả 600 dòng giữ giá trị và đơn vị nguồn. Phép thử chạy chế độ quy tắc qua Bronze, Silver và bước tạo dữ liệu phân tích. [Kết quả quy đổi](../../outputs/runs/presentation_benchmark/gcp_docker_20261215/results/conversion/conversion.json).

## RQ2 · Xác minh, áp dụng và hoàn tác có người duyệt

- Thí điểm ba nhóm lỗi trên ba bộ dữ liệu, mỗi bộ có 1.000 người. Mỗi lượt phát hiện đủ 150 lỗi đã gán nhãn, sửa 125 ca có căn cứ, giữ 25 ca thiếu dữ liệu nguồn và khôi phục trạng thái ban đầu khi hoàn tác. [Kết quả từng lượt](../../outputs/runs/presentation_benchmark/quality_20261214.json).
- Benchmark Correction Agent gồm 18 ca ở 100 nghìn, 1 triệu và 10 triệu **dòng CDM**. Precision và Recall của **thao tác đề xuất** đạt 100% trên fixture chấm. Một ca Gemini bị giới hạn API và trả đề xuất theo quy tắc. Phép đo bắt đầu từ findings được chuẩn bị trước. [Kết quả Correction Agent](CORRECTION_BENCHMARK_RESULTS_VI.md).
- Lượt Bronze–Gold tải dày ở 100 nghìn dòng kiểm chứng đề xuất, áp dụng và kiểm định lại theo oracle. 22.500 thao tác khớp kỳ vọng. Tỷ lệ hồ sơ đủ điều kiện tăng từ 71,264% lên 95,044% với ngưỡng phát hành 80%. [Kết quả Bronze–Gold tải dày](PIPELINE_BENCHMARK_RESULTS_VI.md).
- Chạy lại thí điểm trên VM Google Cloud cho cùng kết quả ở cả ba lượt. Mỗi nhóm lỗi có 50 TP, 0 FP và 0 FN mỗi lượt. Tất cả các lượt sửa đúng 125 ca và khôi phục dữ liệu khi hoàn tác. [Kết quả chạy cloud](../../outputs/runs/presentation_benchmark/gcp_docker_20261215/results/quality/quality.json).

Oracle mô phỏng quyết định. Phép đo với người dùng dùng hai bộ ca tương đương, mỗi bộ gồm lỗi có thể sửa, lỗi thiếu căn cứ và tín hiệu hợp lệ cần giữ nguyên. Mỗi người duyệt xử lý cả hai bộ, một bộ với dữ liệu gốc và một bộ với bằng chứng kèm đề xuất của MedHarmoniQ. Đảo thứ tự điều kiện giữa những người tham gia. Chấm quyết định theo nhãn độc lập, ghi thời gian thao tác và tỷ lệ nhóm cần xác minh thêm. Các ca áp dụng và hoàn tác đối chiếu ảnh dữ liệu trước và sau với nhật ký. Phép đo này đang ở bước thiết kế, chờ người tham gia.

## RQ3 · Hiệu năng hai tác tử, Bronze–Gold và mật độ lỗi

| Bằng chứng | Phạm vi và kết quả |
| --- | --- |
| Tải thưa, 3 lượt mỗi mốc | 100 nghìn, 1 triệu và 10 triệu dòng Bronze đều hoàn tất Gold. Trung vị toàn tuyến lần lượt 3,332, 23,579 và 268,437 giây. Dữ liệu tạo 23 dòng Silver trên 100 dòng nguồn. Hai tác tử dùng cấu hình cục bộ. |
| Mật độ lỗi trên tải thưa | Giữ 1 triệu dòng Bronze, tăng số phép đo đảo cận từ 500 lên 5.000. Trung vị thời gian áp dụng tăng từ 1,080 lên 44,525 giây. |
| Tải dày, 100 nghìn dòng nguồn | Một lượt có nhãn hoàn tất với thời gian xử lý Bronze đến commit Gold 244,667 giây. Cách tính loại trừ sinh dữ liệu, thời gian chờ và các phép kiểm oracle. |
| Tải dày, 1 triệu dòng nguồn | Lượt gốc đạt 10,5 triệu dòng CDM rồi worker bị OOM ở bước chuẩn bị đặc trưng với giới hạn 5 GiB. |
| Tải dày, 10 triệu dòng nguồn | Đã đo tới Silver và tạo 100.333.021 dòng CDM. Thời gian chuyển đổi SQL 899,465 giây. Lượt tải dày đến Gold còn thiếu. |

Số đo thời gian tạo ánh xạ, tạo/lưu đề xuất và áp dụng bản sửa nằm ở các cột riêng trong dữ liệu gốc. Kết quả tải thưa dùng ngưỡng Gold 90%. Các lượt tải dày nêu trên dùng ngưỡng 80%. Tỷ lệ đủ điều kiện ở cổng tính theo người, còn số dòng Gold cộng các bảng CDM.

[Dữ liệu từng lượt tải thưa](../../outputs/runs/presentation_benchmark/repeated_20261215/) · [Tải dày 100 nghìn](PIPELINE_BENCHMARK_RESULTS_VI.md) · [Tải dày 1 triệu](PIPELINE_BENCHMARK_OOM_VI.md) · [Bronze–Silver 10 triệu](../../outputs/runs/scalability_benchmark/scalability_20261214_232536.csv).

### Kiểm chứng cục bộ sau merge

Một lượt Docker cục bộ hoàn tất Gold ở cả ba mốc tải thưa. Thời gian toàn tuyến lần lượt là 3,257, 24,314 và 330,271 giây. Tại 1 triệu dòng với tải lỗi cao, thời gian áp dụng tăng từ 0,930 lên 46,842 giây. Lượt tải dày 1 triệu tạo 10,5 triệu bản ghi CDM. Worker 6 GiB bị Docker dừng do OOM khi chuẩn bị đặc trưng, sau khi hoàn tất 33 luật SQL trong 101,749 giây. [Kết quả tải thưa cục bộ](../../outputs/runs/presentation_benchmark/post_merge_local_docker/) · [Checkpoint tải dày](../../outputs/runs/presentation_benchmark/post_merge_local_docker/dense-1m/dq_progress_initial.json) · [Trạng thái OOM](../../outputs/runs/presentation_benchmark/post_merge_local_docker/dense-1m/container-state.json).

Sau khi khởi tạo PostgreSQL thử nghiệm riêng, bộ `pytest` có 78 ca đạt và 2 ca bỏ qua. Kiểm thử nhiều bệnh viện đi qua các lô độc lập, một lô lỗi, chạy lại DQ, và hai đợt phát hành vào Gold chung.

## Chạy trên một máy Linux có Docker

Dùng Docker Engine của VM và build image từ Dockerfile của phiên bản đang đo. Runner ghi tên máy Docker, CPU, RAM, hash image, commit và giới hạn từng container trong `environment.txt`. Container worker và PostgreSQL nằm trong một mạng Docker riêng. Chế độ offline và phê duyệt theo oracle được dùng trong các lượt bổ sung.

Lượt ngày 15/12/2026 dùng VM Google Compute Engine có 4 vCPU, khoảng 15,6 GiB RAM và PostgreSQL 16.16. Worker được cấp tối đa 10 GiB, PostgreSQL 2 GiB, mỗi container có quota 2 CPU. Image ứng dụng build từ Dockerfile của commit `5b6cbdc` cùng các chương trình benchmark bổ sung. Các phép đo cloud hiện dùng một lượt cho mỗi cấu hình tải thưa. Bộ số liệu lặp ba lượt trong bảng trên được giữ làm đối chiếu. [Phần cứng VM](../../outputs/runs/presentation_benchmark/gcp_docker_20261215/vm-hardware.txt) · [Cấu hình chạy](../../outputs/runs/presentation_benchmark/gcp_docker_20261215/results/environment.txt).

| Dòng nguồn Bronze | Tạo ánh xạ (ms) | Tạo và lưu đề xuất (ms) | Toàn tuyến (giây) | Dòng Silver | Dòng Gold |
| ---: | ---: | ---: | ---: | ---: | ---: |
| 100.000 | 2,686 | 41,896 | 6,307 | 23.000 | 21.919 |
| 1.000.000 | 2,508 | 71,076 | 43,595 | 230.000 | 221.237 |
| 10.000.000 | 2,423 | 416,030 | 484,196 | 2.300.000 | 2.202.733 |

Cả ba lượt đều phát hành Gold. Tại 10 triệu dòng, ghi Silver chiếm 175,902 giây và áp dụng bản sửa chiếm 91,265 giây. Hai lần kiểm định lần lượt mất 73,661 và 68,794 giây. Toàn tuyến bao gồm sinh dữ liệu, COPY và kiểm đếm bản ghi Gold. Thao tác trên giao diện và thời gian chờ người duyệt nằm ngoài phép đo. [JSON 100 nghìn](../../outputs/runs/presentation_benchmark/gcp_docker_20261215/results/sparse-100k/e2e.json) · [JSON 1 triệu](../../outputs/runs/presentation_benchmark/gcp_docker_20261215/results/sparse-1m/e2e.json) · [JSON 10 triệu](../../outputs/runs/presentation_benchmark/gcp_docker_20261215/results/sparse-10m/e2e.json).

Giữ 1 triệu dòng nguồn và tăng từ 500 lên 5.000 phép đo bị đảo cận làm thời gian áp dụng tăng từ 2,350 lên 83,308 giây. Thời gian tạo và lưu đề xuất tăng từ 71,076 lên 339,018 ms. Thời gian kiểm định lại lần lượt là 8,602 và 8,086 giây. Cả hai lượt phát hành 221.237 dòng Gold. [JSON tải lỗi cao](../../outputs/runs/presentation_benchmark/gcp_docker_20261215/results/sparse-1m-high/e2e.json).

Lượt tải dày 1 triệu dòng tạo 10,5 triệu bản ghi CDM. Chuyển Bronze → CDM mất 200,111 giây. Cả 33 luật SQL hoàn tất trong 204,196 giây và trả 225.000 phát hiện. Docker xác nhận worker 10 GiB bị OOM ở bước chuẩn bị đặc trưng với mã thoát 137. Lượt này dừng trước bước tạo đề xuất và phát hành Gold. Bằng chứng tải dày ở 10 triệu dòng được giữ ở phạm vi Bronze–Silver. [Thời gian từng bước](../../outputs/runs/presentation_benchmark/gcp_docker_20261215/dense-results/dense-1m/stage_metrics.csv) · [Checkpoint DQ](../../outputs/runs/presentation_benchmark/gcp_docker_20261215/dense-results/dense-1m/dq_progress_initial.json) · [Trạng thái container](../../outputs/runs/presentation_benchmark/gcp_docker_20261215/dense-results/dense-1m/container-state.json).

```bash
docker build -t hf-dq-vm:local .
BENCHMARK_EXECUTION_HOST=gcp_compute_engine bash src/benchmark/run_vm_benchmarks.sh \
  outputs/runs/presentation_benchmark/vm_docker \
  conversion quality sparse-100k sparse-1m sparse-1m-high sparse-10m
```

Chạy `dense-1m` và `dense-10m` trong các thư mục đầu ra riêng để giữ bằng chứng từng tải. Kiểm tra dung lượng đĩa trước tải dày 10 triệu dòng vì riêng Silver có thể đạt khoảng 100 triệu bản ghi theo phép đo đã lưu.
