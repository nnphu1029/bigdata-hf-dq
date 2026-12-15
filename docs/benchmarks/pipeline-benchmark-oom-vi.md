# Lượt 1M không hoàn tất do OOM — 15/12/2026

Lần chạy do người dùng thực hiện: `20261215_005627_9e081f`, yêu cầu lần lượt 1M và
10M dòng Bronze, workload `gold_positive`, ngưỡng Gold 80%, duyệt theo oracle.

## Kết quả thực tế

**1M dừng ở chuẩn bị dữ liệu đo lường/đặc trưng; 10M chưa bắt đầu.**
Worker kết thúc với `exit=137`, Docker xác nhận `OOMKilled=true`, peak container
quan sát được 5.368.709.120 bytes = **5 GiB**, bằng giới hạn được cấp.

| Bước đã có số đo | Kết quả |
|---|---:|
| Sinh 1M dòng nguồn | 24,085 giây |
| Nạp Bronze | 7,567 giây; 132.153 dòng/giây |
| Profile mẫu 1.000 dòng | 0,170 giây |
| Đề xuất mapping | 1,247 giây |
| Bronze → CDM | 88,488 giây |
| Dựng oracle kiểm chứng | 96,886 giây, không cộng vào machine pipeline time |

CDM sau ETL gồm 500K PERSON, 1M CONDITION, **8M MEASUREMENT**, 1M DRUG:
tổng 10,5M dòng. Log `propose.log` xác nhận 33/33 luật đã hoàn tất, 225K findings,
rồi bắt đầu `[3/5] Chuẩn hóa đơn vị và tạo đặc trưng người-năm`. Không có số đo
thời gian riêng SQL bền vững trong phiên bản script ở thời điểm chạy, nên vẫn
NOT_MEASURED; không suy thời gian chính xác từ tổng phase hoặc thời điểm polling.

Lỗi xảy ra sau mapping/ETL và sau SQL, ở phase hiện tải dữ liệu vào Pandas.
Đây là giới hạn bộ nhớ quan sát được, không phải lỗi API hoặc Gold Gate từ chối.
Chưa có đề xuất sửa, áp dụng, DQ lại hoặc phát hành Gold cho lượt này.

## Cấu hình và ý nghĩa nghiệm thu

Docker được cấp 7,61 GiB; worker giới hạn 5 GiB, PostgreSQL 1 GiB. SRS tham chiếu
4 vCPU/16 GB RAM, còn Docker hiển thị 20 CPU logic với quota 2 CPU/container.
Không thể kết luận lần chạy này thất bại trên máy tham chiếu 16 GB; chỉ kết luận
không hoàn tất 1M với giới hạn worker 5 GiB. SRS ở 1M/10M yêu cầu đo và báo cáo,
không áp các giới hạn thời gian của 100K cho lượt này.

Không có kết quả 10M: launcher dừng sau lỗi 1M và đã dọn môi trường tạm. Không
ghi 10M là một lần OOM đã quan sát, cũng không suy ra thời gian Bronze → Gold.

## Lỗi báo cáo và thay đổi script

File gốc còn ghi `worker_processing_peak_rss_mib=275.637`. Đây là peak RSS trong
các bước kịp ghi ra file trước khi worker bị kill; **không phải peak toàn lượt**.
Số đo container 5 GiB từ Docker và RSS tiến trình không phải cùng một loại số đo.
Bản log gốc được giữ nguyên để bảo toàn bằng chứng, kèm giải thích này.

Script đã được cập nhật cho các lần sau:

- Khi CRASHED/FAILED: peak RSS toàn processing là null, độ đầy đủ false; peak của
  các stage đã có số đo được đặt tên riêng `worker_recorded_stages_peak_rss_mib`.
- `worker_container_peak_sampled_mib` được lấy từ log Docker đúng quy mô và đúng
  worker, không lấy peak PostgreSQL hoặc lẫn quy mô khác.
- Ghi checkpoint trước/sau SQL, chuẩn bị đặc trưng và các model. SIGKILL để lại
  trạng thái RUNNING của phần bị gián đoạn, còn thời gian phần đã hoàn tất được giữ.
- Reporter phục hồi thời gian SQL từ checkpoint nếu DQ chưa hoàn tất; không tạo
  thời gian tổng hoặc đánh dấu PASS cho các phần chưa hoàn tất.
- Ghi trạng thái schema/profile và duyệt mapping sớm để không mất bằng chứng khi
  phase sau bị OOM. Các thay đổi này chỉ sửa benchmark, không giảm dữ liệu hoặc
  thay thuật toán DQ để vượt giới hạn bộ nhớ.

Hai unit test mô phỏng exit 137 và kiểm tra tách số đo RAM đã qua. Chưa chạy lại
1M/10M sau thay đổi báo cáo; chưa thực hiện tối ưu streaming của pipeline.

## Hướng xử lý để chạy tiếp

Nếu máy vật lý đủ tài nguyên, cấp thêm RAM cho Docker rồi đo lại **1M riêng**;
launcher tự tính lại giới hạn worker. Tăng RAM không bảo đảm lượt lớn sẽ hoàn tất.
Để xử lý 10M ổn định trên ngân sách RAM giới hạn, cần chuyển chuẩn hóa/aggregate
sang SQL hoặc xử lý theo batch, đồng thời đo lại các bước SQL findings, model,
sinh đề xuất và executor. Đây là thay đổi xử lý dữ liệu, không chỉ đổi tham số script.

## Bằng chứng

- [Analysis bundle gốc](../../outputs/runs/pipeline_benchmark/evidence/gold_positive_1m_oom_20261215_005627_9e081f/analysis_bundle.txt).
- [Log phase bị kill](../../outputs/runs/pipeline_benchmark/evidence/gold_positive_1m_oom_20261215_005627_9e081f/n1000000/propose.log).
- [Tài nguyên container](../../outputs/runs/pipeline_benchmark/evidence/gold_positive_1m_oom_20261215_005627_9e081f/resource_summary.json).
- [Kết quả 100K đã phát hành](pipeline-benchmark-results-vi.md).
