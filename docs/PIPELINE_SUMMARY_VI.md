# Tóm tắt pipeline xử lý dữ liệu

## Mục tiêu và phạm vi

Module nhận dữ liệu đã được chuyển đổi sang cấu trúc OMOP CDM 5.4 và chỉ đọc bốn bảng lâm sàng: `PERSON`, `CONDITION_OCCURRENCE`, `MEASUREMENT`, `DRUG_EXPOSURE`. Không sử dụng DQD, Splink hay các bảng ngoài phạm vi. Các schema `dq_config` và `analytics` chỉ lưu cấu hình vận hành và kết quả của module, không mở rộng cấu trúc bảng CDM.

## Sơ đồ tổng thể

```mermaid
flowchart LR
    A["PostgreSQL · OMOP CDM 5.4 subset\nPERSON · CONDITION_OCCURRENCE\nMEASUREMENT · DRUG_EXPOSURE"]
    B["Phase 0 · Schema & Config Gate\nColumns · Types · NULLability · PK\nMapping validation"]
    C["Phase 1 · Data Profiling\nRow counts · Field completeness"]
    D["Phase 2 · Custom SQL Rules\nValidity · Completeness · Relationships\nTemporal · Consistency · Duplicates"]
    E["Phase 3 · Measurement Harmonization\nMeasurement definition · Unit mapping\nCanonical numeric values"]
    F["Phase 4 · Analysis Dataset\nPatient-year aggregation\nCondition history · Drug exposure count"]
    G["Phase 5 · Anomaly Detection\nIQR · PSI · Isolation Forest"]
    H["Phase 6 · Issue Normalization\nCommon issue schema · Evidence"]
    I["Phase 7 · Grouping & Export\nPostgreSQL · Parquet · JSONL"]
    J["CLI · analytics · artifacts\nRun status · Findings · Trends"]
    K["Downstream AI Agent\nExplain · Recommend · Human approval"]
    A --> B --> C --> D --> E --> F --> G --> H --> I
    I --> J
    I --> K
```

## Cách hoạt động

1. **Schema & Config Gate:** kiểm tra bốn bảng có đúng cột, kiểu dữ liệu, độ dài, NOT NULL và khóa chính theo cấu hình OMOP CDM 5.4 đã chọn; kiểm tra các mapping đang hoạt động và hệ số chuyển đổi.
2. **Data Profiling:** thống kê số bản ghi và tỷ lệ NULL cho từng cột. Tỷ lệ thiếu không tự động được xem là lỗi vì nhiều trường OMOP là tùy chọn.
3. **Custom SQL Rules:** Python đọc `rule_catalog.csv` và chạy từng truy vấn độc lập trong `src/rules/sql/`. Các rule kiểm tra giá trị không hợp lệ, ngày tháng, quan hệ `person_id`, đơn vị, kết quả đo và candidate trùng lặp. Mỗi rule trả về `table_name`, `record_id`, `person_id`, `event_timestamp`, `evidence_json`.
4. **Measurement Harmonization:** kết hợp phép đo với định nghĩa và mapping ở `dq_config`; ưu tiên cặp concept ID, sau đó mới dùng cặp source value/source unit. Giá trị chuẩn hóa được lưu riêng, không ghi đè dữ liệu gốc.
5. **Analysis Dataset:** tổng hợp phép đo theo `person_id`, năm và kỳ tham chiếu/hiện tại dựa trên ngày sự kiện. Lấy median cho các lần đo lặp, bổ sung tuổi, tiền sử đến cuối phần năm thuộc kỳ và số phơi nhiễm thuốc trong kỳ.
6. **Anomaly Detection:** IQR phát hiện ngoại lệ một biến; PSI so sánh phân phối giữa kỳ tham chiếu và kỳ hiện tại; Isolation Forest đánh giá bất thường đa biến ở cấp patient-year.
7. **Issue Normalization:** chuẩn hóa kết quả từ SQL và mô hình về một định dạng thống nhất, giữ lại engine, rule, severity, phạm vi và bằng chứng.
8. **Grouping & Export:** nhóm các vấn đề cùng loại, lưu lịch sử theo `run_id`, xuất Parquet để phân tích và JSONL để chuyển sang agent downstream.
9. **Theo dõi kết quả:** CLI báo trạng thái lần chạy. Tab **Giám sát kết quả** trong **Demo OMOP CDM** hiển thị lịch sử, findings và artifact mô hình theo lần chạy.

## Công nghệ và vai trò

| Lớp | Công nghệ | Vai trò |
|---|---|---|
| Lưu trữ | PostgreSQL 16 | Dữ liệu CDM subset, mapping, kết quả và lịch sử |
| Kết nối | SQLAlchemy 2, psycopg2 | Pool kết nối, truy vấn có tham số và transaction |
| Kiểm tra xác định | PostgreSQL SQL | Các rule có thể giải thích, kiểm toán và kiểm thử |
| Xử lý | Python, Pandas | Profiling, harmonization, feature engineering |
| Phân tích số | NumPy | IQR, PSI và xử lý số liệu |
| Machine learning | scikit-learn | Isolation Forest và preprocessing |
| File format | PyArrow, Parquet, JSONL | Lưu artifact và trao đổi kết quả |
| Kết quả | CLI, PostgreSQL, JSONL/Parquet | Theo dõi pipeline, lịch sử chạy và điều tra issue |
| Kiểm thử | Python `unittest`, static validator | Kiểm tra cấu hình, logic số và phạm vi SQL trước khi tích hợp PostgreSQL |
| Cấu hình | `.env`, CSV có version control | Tham số, ngưỡng, danh mục rule và mapping |

## Trạng thái thực thi và giới hạn quy mô

Bản demo sử dụng các truy vấn tổng hợp PostgreSQL và Pandas/NumPy/scikit-learn trong bộ nhớ. Đây là nền tảng để thử nghiệm quy tắc và giao diện; trước khi xử lý hàng triệu bản ghi cần bổ sung batch/incremental execution, snapshot nhất quán, kiểm thử tải và worker riêng cho pipeline.

## Ranh giới diễn giải

- `ERROR` là vi phạm logic rõ ràng; `WARNING` là bất thường cần xem xét; `REVIEW` là candidate/tín hiệu thống kê; `INFO` là thông tin hỗ trợ hài hòa dữ liệu.
- Không tự động sửa, xóa hoặc hợp nhất bản ghi.
- Không có vocabulary nên không xác nhận được concept ID có tồn tại, thuộc domain nào, có phải Standard Concept hay còn hiệu lực.
- Không có visit, observation period và death nên không kiểm tra được những quy tắc phụ thuộc các bảng đó.
- Không có định danh nguồn bệnh viện trong bốn bảng nên không suy ra được chất lượng theo bệnh viện.
- Bốn bảng là phạm vi module được chọn, không phải một OMOP CDM instance đầy đủ và không đại diện cho chứng nhận tuân thủ toàn bộ CDM.
