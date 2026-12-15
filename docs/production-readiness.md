# Checklist trước khi đưa vào registry chính thức

Bộ mã được tổ chức theo hướng có thể cấu hình và mở rộng cho môi trường thật, nhưng **không được coi là đã được chứng nhận lâm sàng hoặc sẵn sàng triển khai production chỉ bằng cách thay kết nối PostgreSQL**. Cần hoàn tất các bước sau.

## A. OMOP và ETL

- Module hiện được khóa theo OMOP CDM 5.4. Trước khi triển khai chính thức, cần xác nhận tiếp tục dùng 5.4 hay lên 5.5; trang OHDSI hiện công bố 5.5 là phiên bản hiện hành. Không được đổi nhãn phiên bản nếu chưa cập nhật DDL, schema specification, ETL và bộ regression tương ứng.
- Dùng DDL chính thức của đúng phiên bản OMOP CDM đã thống nhất; module này chỉ kiểm tra bốn bảng được chọn, không thay thế kiểm định full CDM.
- Nạp concept ID chuẩn từ OHDSI Standardized Vocabularies và ánh xạ source-to-standard qua quy trình ETL được kiểm soát.
- Xác nhận quy ước person_id: một person_id đã được định danh thống nhất trong toàn bộ phạm vi registry; không suy diễn định danh liên bệnh viện từ các trường không có trong bốn bảng.
- Xác nhận cách biểu diễn ngày, timestamp, timezone, missing values và mã nguồn ở từng bệnh viện.
- Đối chiếu chính sách NULL/required với DDL gốc và cách nạp dữ liệu. Nếu cần phát hiện lỗi trường bắt buộc trước khi CDM từ chối INSERT, phải kiểm tra ở tầng staging/ETL trước CDM.

## B. Rule governance

- Mỗi rule SQL cần có owner, phiên bản, mô tả, severity, expected false-positive rate và trường hợp kiểm thử.
- Thống nhất severity với data steward; một giá trị ngoài khoảng tham chiếu không mặc định là sai.
- Thêm test fixture cho pass/fail/boundary cases và kiểm tra regression trước mỗi lần sửa SQL.
- Chỉ bật kiểm tra thời gian tương lai khi đã thống nhất cut-off dữ liệu và quy tắc prospective data.
- Kiểm tra duplicate candidates cùng chuyên gia nghiệp vụ; không tự xóa các bản ghi giống nhau.
- Concept ID hiện chỉ được kiểm tra giá trị âm; muốn xác minh tồn tại, domain, standardness, validity date cần vocabulary chính thức. Quy trình hiện tại không giả vờ làm được điều đó.

## C. Harmonization và ngưỡng

- Thay các mapping demo bằng `measurement_concept_id` + `unit_concept_id` chính thức khi có; dùng source-value mapping như fallback có kiểm soát.
- Xác minh từng multiplier/offset bằng tài liệu đơn vị và kiểm thử chuyển đổi thuận/nghịch.
- Chốt measurement definitions, feature names và quy tắc bắt buộc numeric/unit với nhóm ETL.
- Chỉ cấu hình clinical bounds sau khi có nguồn hướng dẫn/định nghĩa của registry và phê duyệt chuyên môn. Demo hiện không cài clinical cut-offs phổ quát; SQL chỉ so sánh với `range_low/range_high` sẵn có trong bản ghi.
- Xác định reference/current periods, sample-size minimum, IQR multiplier, PSI thresholds và Isolation Forest contamination trên dữ liệu thật; lưu version cùng mỗi release.
- Đánh giá drift theo mùa vụ, thay đổi quy trình xét nghiệm, thiết bị và chính sách nhập liệu trước khi kết luận là data quality issue.

## D. Hiệu năng và vận hành

- Chạy `EXPLAIN (ANALYZE, BUFFERS)` trên quy mô dữ liệu mục tiêu; điều chỉnh index, batch size, connection pool và thời gian chạy.
- Đặt lịch chạy theo release hoặc incremental window; thiết kế watermark và snapshot để tránh quét toàn bộ dữ liệu không cần thiết.
- Kiểm thử concurrency và khóa/transaction khi nhiều pipeline run cùng lúc; bổ sung advisory lock hoặc job queue trước khi mở cho nhiều người dùng.
- Thiết lập backup/restore, retention policy, monitoring, structured logs và cảnh báo thất bại.
- Đặt quyền riêng: service account chạy pipeline được ghi schema `analytics`, dashboard chỉ được SELECT; hạn chế truy cập CDM theo nguyên tắc tối thiểu.
- Không publish Streamlit trực tiếp ra Internet. Bắt buộc có SSO/identity provider, reverse proxy, TLS, audit log và kiểm tra quyền nếu triển khai trong mạng bệnh viện.

## E. AI agent downstream

- JSONL chỉ chứa issue/evidence tối thiểu cần thiết; không đưa thông tin định danh trực tiếp vào prompt hoặc log.
- Agent chỉ được giải thích và đề xuất. Mọi thay đổi CDM phải có người có thẩm quyền duyệt, lưu before/after, người duyệt, timestamp và reason.
- Đánh giá độ chính xác của đề xuất, tỷ lệ chấp nhận, tỷ lệ sửa sai và mức độ bất đồng giữa reviewer; có cơ chế rollback.

## Phạm vi bị giới hạn có chủ đích

Module hiện chỉ đọc `PERSON`, `CONDITION_OCCURRENCE`, `MEASUREMENT`, `DRUG_EXPOSURE`. Vì vậy không kiểm tra được visit chronology, observation-period coverage, death plausibility, các foreign key đến bảng ngoài phạm vi, concept validity theo vocabulary hay khác biệt theo bệnh viện nếu hospital/source identifier không có trong đầu vào. Không tự tạo cột ngoài chuẩn để lấp các khoảng trống này.


## F. Hiệu năng thực thi trong bản hiện tại

Bản demo đã tách các bước và có thể thay ngưỡng/cấu hình, nhưng cần lưu ý các giới hạn triển khai cụ thể:

- `profiling.py` thực hiện một aggregate scan cho mỗi bảng; với dữ liệu lớn, xác nhận `EXPLAIN (ANALYZE, BUFFERS)` và cân nhắc partitioning hoặc thống kê incremental.
- `src/rules/omop.py` hiện thu kết quả từng rule vào bộ nhớ Python trước khi chuẩn hóa. Khi số finding lớn, cần phân trang/cursor hoặc ghi theo batch vào bảng staging kết quả.
- `phase2_prepare.py` hiện tải toàn bộ `MEASUREMENT`, PERSON và các sự kiện được dùng vào Pandas. Trước khi dùng quy mô registry, cần chuyển tổng hợp/đặc trưng sang SQL theo phân vùng thời gian hoặc xử lý theo batch; không chạy toàn bộ dataset trên một máy Streamlit.
- IQR/PSI và Isolation Forest hiện fit/score dữ liệu trong bộ nhớ. Cần đo số hàng và RAM thực tế; dùng batch scoring, giới hạn feature đã duyệt và lưu model artifact theo phiên bản.
- Các query của từng phase mở connection riêng. Nếu dữ liệu CDM vẫn đang được nạp đồng thời, các phase có thể quan sát những trạng thái dữ liệu khác nhau. Production phải chạy trên snapshot bất biến/release table hoặc điều phối bằng transaction/snapshot nhất quán.
- Pipeline hiện có run history và trạng thái lỗi; trước khi cho nhiều người dùng đồng thời, cần job queue, advisory lock/idempotency policy, timeout, retry có kiểm soát và cơ chế hủy job.
- Module CDM hiện chạy qua CLI. Khi bổ sung dashboard, dùng worker/job service để chạy pipeline và cho dashboard đọc trạng thái, kết quả.

## G. Các bước nghiệm thu bắt buộc

1. Chốt DDL chính thức và kiểm tra schema với đúng bản DDL/ETL của registry.
2. Tạo bộ SQL fixtures cho từng rule: ca hợp lệ, ca vi phạm, biên NULL, leap year, timestamp/date mismatch và ngoại lệ nguồn hợp lệ.
3. Chạy tất cả SQL trên PostgreSQL cùng major version với production; lưu kết quả regression và `EXPLAIN`.
4. Định lượng precision/recall của các candidate sau khi data steward gán nhãn; điều chỉnh severity, thresholds và rule catalog.
5. Benchmark với quy mô mục tiêu, xác định thời gian chạy, RAM, I/O, connection count và concurrency.
6. Kiểm thử phục hồi sau lỗi giữa các phase, tính nhất quán run history và khả năng chạy lại cùng một snapshot.
7. Chỉ triển khai dashboard sau khi có SSO, phân quyền, audit, TLS, backup và mạng nội bộ phù hợp.

Các giới hạn trên là điều kiện nghiệm thu chính thức, không phải phần tùy chọn. Việc code chạy trên synthetic fixture không chứng minh rằng ngưỡng hoặc tỷ lệ false positive phù hợp với dữ liệu bệnh viện thực.
