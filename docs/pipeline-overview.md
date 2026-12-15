# Tóm tắt hoạt động pipeline

## 1. Mục tiêu và ranh giới đầu vào

Module nhận dữ liệu đã được ETL sang cấu trúc OMOP CDM 5.4 và chỉ truy cập bốn bảng lâm sàng:

- `cdm.person`
- `cdm.condition_occurrence`
- `cdm.measurement`
- `cdm.drug_exposure`

Các bảng cấu hình `dq_config.*` và bảng theo dõi `analytics.*` là thành phần vận hành do module quản lý; chúng không phải bảng lâm sàng OMOP. Pipeline không cần `OBSERVATION_PERIOD`, `VISIT_OCCURRENCE`, `DEATH`, vocabulary, DQD hay Splink. Các phép kiểm tra cần những bảng đó được loại khỏi phạm vi, không giả lập kết quả.

### Dữ liệu giả lập của demo

Trang **Nạp & Harmonize** cho phép tải CSV/JSONL hoặc sinh bảng phẳng theo preset bằng `src/generator/single_source.py`, sau đó duyệt ánh xạ và chạy thử trước khi nạp CDM. Fixture CLI `src/scripts/seed_demo.py` là luồng sinh dữ liệu thử nghiệm riêng. Cửa sổ tham chiếu/hiện tại dùng cấu hình DQ trong `.env`; không đồng nhất số dòng nguồn với số dòng của bốn bảng CDM sau chuyển đổi.

Generator giữ đơn vị thô theo nguồn, ví dụ creatinine mg/dL hoặc µmol/L. Ca ngoài khoảng dùng giới hạn LVEF giả lập ghi ngay trên bản ghi nguồn. Các lỗi chủ động gồm thiếu kết quả đo, đơn vị chưa ánh xạ, concept ID âm, ngày kết thúc chẩn đoán/thuốc trước ngày bắt đầu, ngoại lệ kỳ hiện tại và sự kiện trùng. Số lỗi chèn được ghi theo mã sự kiện nguồn. Danh mục 33 luật còn bao gồm nhiều trường hợp ngoài tập lỗi của màn hình sinh dữ liệu; fixture `src/scripts/seed_demo.py` cung cấp thêm tình huống kiểm thử.

## 2. Trình tự xử lý

1. **Kết nối và Schema Gate** – PostgreSQL là nguồn dữ liệu; SQLAlchemy quản lý kết nối. Python đối chiếu từng bảng với danh sách cột, kiểu SQL, độ dài VARCHAR, nullability và primary key theo OMOP CDM 5.4. Pipeline dừng nếu cấu trúc không đúng.
2. **Data Profiling** – SQL đếm số dòng và số giá trị NULL trên tất cả trường của bốn bảng. Kết quả lưu theo từng lần chạy để theo dõi completeness.
3. **Custom SQL Rule Engine** – Python đọc `src/rules/rule_catalog.csv`, lần lượt thực thi từng file trong `src/rules/sql/`. Các truy vấn kiểm tra tính hợp lệ, tính nhất quán, quan hệ `person_id`, thời gian, đơn vị và duplicate candidates. Mỗi truy vấn trả về một schema kết quả thống nhất.
4. **Measurement Harmonization** – SQL ghép phép đo với `dq_config.measurement_definition` và `dq_config.measurement_unit_map`. Hệ thống ưu tiên cặp concept ID; nếu mapping concept chưa được khai báo thì sử dụng cặp source value + source unit đã được phê duyệt. Python tính giá trị và khoảng tham chiếu theo đơn vị chuẩn. Dữ liệu gốc không bị ghi đè.
5. **Analysis Feature Dataset** – Pandas gán phép đo vào kỳ theo ngày sự kiện rồi lấy median theo người, năm và kỳ. Nếu hai kỳ nằm trong cùng một năm, hệ thống tạo hai dòng riêng cho người đó. Cờ tiền sử dùng dữ liệu đến cuối kỳ hoặc cuối năm, tùy mốc nào đến trước. Số phơi nhiễm thuốc được tính trong từng kỳ.
6. **Statistical / ML Detection** – NumPy tính IQR và PSI; scikit-learn huấn luyện Isolation Forest trên giai đoạn tham chiếu và chấm điểm giai đoạn hiện tại. Cửa sổ thời gian, ngưỡng PSI, hệ số IQR, contamination và cỡ mẫu tối thiểu lấy từ `.env`.
7. **Issue Normalization** – Python/Pandas hợp nhất kết quả SQL và mô hình vào một schema issue chung: engine, rule, category, severity, scope, table, record, person, timestamp và evidence JSON.
8. **Grouping, Persistence & Export** – PostgreSQL lưu lịch sử chạy và issue theo `run_id`; PyArrow xuất Parquet; JSONL được tạo để chuyển cho AI agent downstream.
9. **Theo dõi kết quả** – CLI trả về tóm tắt lần chạy. Trang **Dashboard** đọc lịch sử, phát hiện và artifact theo `run_id` từ `analytics` và thư mục đầu ra. Trang **Duyệt & Gold** cung cấp luồng duyệt sửa, kiểm tra lại và phát hành dữ liệu đạt điều kiện.

## 3. Sơ đồ

```mermaid
flowchart LR
    A["PostgreSQL · OMOP CDM 5.4 subset<br/>PERSON<br/>CONDITION_OCCURRENCE<br/>MEASUREMENT<br/>DRUG_EXPOSURE"]
    B["Phase 0 · Schema Gate<br/>Columns · SQL types · NULL rules · PK"]
    C["Phase 1 · Data Profiling<br/>Row counts · Field completeness"]
    D["Phase 2 · Custom SQL Rule Engine<br/>Validity · Consistency · Relationships<br/>Temporal · Duplicate candidates"]
    E["Phase 3 · Measurement Harmonization<br/>Local definitions · Unit mapping<br/>Canonical values"]
    F["Phase 4 · Feature Dataset<br/>Patient-year aggregation<br/>Historical condition flags"]
    G["Phase 5 · Statistical / ML<br/>IQR · PSI · Isolation Forest"]
    H["Phase 6 · Issue Normalization<br/>Common issue schema + evidence"]
    I["Phase 7 · Persistence & Export<br/>PostgreSQL · Parquet · JSONL"]
    J["CLI, analytics, artifacts<br/>Run history · Findings · Data profile"]
    K["Downstream AI Agent<br/>Explain · Recommend<br/>Human approval"]
    A --> B --> C --> D --> E --> F --> G --> H --> I
    I --> J
    I --> K
```

## 4. Thành phần công nghệ

| Thành phần | Công nghệ | Trách nhiệm |
|---|---|---|
| Database | PostgreSQL 16 | Lưu CDM subset, cấu hình mapping và kết quả theo run |
| Database access | SQLAlchemy 2 + psycopg2 | Connection pool, transaction và query |
| Schema / DQ rules | PostgreSQL SQL | Kiểm tra cấu trúc và quy tắc xác định |
| Data processing | Pandas | Profiling, chuẩn hóa và tổng hợp feature |
| File I/O | PyArrow / Parquet | Lưu dataset và artifact theo từng lần chạy |
| Numerical analysis | NumPy | IQR, PSI và phép tính thống kê |
| Anomaly detection | scikit-learn | Isolation Forest và preprocessing |
| Kết quả | CLI, PostgreSQL, JSONL/Parquet | Tra lịch sử và phân tích phát hiện |
| Configuration | `.env` + CSV version-controlled | Ngưỡng, cửa sổ tham chiếu và mapping |

## 5. Cách diễn giải mức độ nghiêm trọng

- `ERROR`: vi phạm rõ ràng về cấu trúc/logic, ví dụ không tìm thấy `person_id`, ngày kết thúc trước ngày bắt đầu, concept ID âm.
- `WARNING`: bất thường cần kiểm tra, ví dụ thiếu kết quả đo, ngày tương lai, đơn vị chưa ánh xạ.
- `REVIEW`: candidate hoặc tín hiệu thống kê; không khẳng định là lỗi, ví dụ trùng lặp nghi vấn, giá trị ngoài khoảng tham chiếu, IQR, PSI, Isolation Forest.
- `INFO`: thông tin hỗ trợ ETL/harmonization, ví dụ một measurement chưa có định nghĩa feature.

Không tự động xóa, sửa hoặc hợp nhất bản ghi. Mọi thay đổi dữ liệu lâm sàng phải đi qua quy trình quản trị dữ liệu và phê duyệt có kiểm soát.

## 6. Đầu ra chính

Mỗi lần chạy tạo `outputs/runs/<run_id>/` gồm:

- `schema_validation.json`
- `input_profile/field_completeness.parquet`
- `phase2/measurement_analysis.parquet`
- `phase2/evaluation_feature_dataset.parquet`
- `phase3/iqr_summary.parquet`
- `phase3/psi_summary.parquet`
- `phase3/isolation_forest_scores.parquet`
- `phase3/isolation_forest.joblib` (nếu mô hình được huấn luyện)
- `phase4/issues_detail.parquet` và `issues_detail.jsonl`
- `phase5/issue_groups.parquet` và `issue_groups.jsonl`
- `pipeline_summary.json`

Bản ghi kết quả cũng được lưu trong schema `analytics` với `run_id`, cho phép so sánh lịch sử trong giao diện.
