# Danh mục quy tắc Custom SQL

## Mục đích

Bộ SQL này là lớp kiểm tra xác định (deterministic data-quality rules) cho module đăng ký suy tim, chỉ đọc bốn bảng OMOP CDM 5.4:

- `cdm.person`
- `cdm.condition_occurrence`
- `cdm.measurement`
- `cdm.drug_exposure`

Mỗi rule là một file độc lập trong `src/rules/sql/`, được khai báo tại `src/rules/rule_catalog.csv`. Python đọc catalog, kiểm tra file và thực thi các rule đang bật. Các SQL không `INSERT`, `UPDATE` hoặc `DELETE` dữ liệu lâm sàng.

## Hợp đồng đầu ra của mỗi SQL

Mọi truy vấn phải trả về đúng các trường dùng chung:

| Trường | Ý nghĩa |
|---|---|
| `table_name` | Bảng CDM phát hiện vấn đề |
| `record_id` | Khóa chính của bản ghi có vấn đề, chuyển thành text để thống nhất |
| `person_id` | Người bệnh liên quan; có thể NULL với cảnh báo cấp quần thể do thuật toán thống kê tạo ra, không áp dụng cho các rule SQL cấp bản ghi |
| `event_timestamp` | Thời điểm sự kiện nếu có |
| `evidence_json` | Các giá trị nguồn liên quan để người kiểm tra hiểu lý do phát hiện |

Severity trong catalog:

- `ERROR`: mâu thuẫn hoặc giá trị không hợp lệ theo quy tắc rõ ràng.
- `WARNING`: bất thường cần đối chiếu nguồn hoặc data steward.
- `REVIEW`: candidate/tín hiệu có thể vẫn hợp lệ về nghiệp vụ hoặc lâm sàng.
- `INFO`: thông tin cấu hình/hài hòa dữ liệu, không khẳng định lỗi.

## Danh mục 33 quy tắc

### PERSON

| Rule ID | SQL file | Mức độ | Nội dung kiểm tra |
|---|---|---|---|
| `PERSON_BIRTH_YEAR_RANGE` | `person_birth_year_range.sql` | WARNING | Năm sinh thấp hơn ngưỡng cấu hình hoặc lớn hơn năm hiện tại. Ngưỡng thấp là tham số cấu hình, không phải tiêu chuẩn tuổi tham gia nghiên cứu. |
| `PERSON_BIRTH_COMPONENTS_INVALID` | `person_birth_components_invalid.sql` | ERROR | Tháng/ngày sinh nằm ngoài phạm vi; ngày không có tháng; ngày vượt số ngày của tháng đã khai báo. Không tự suy diễn phần ngày/tháng bị thiếu. |
| `PERSON_BIRTH_DATETIME_MISMATCH` | `person_birth_datetime_mismatch.sql` | WARNING | Năm, tháng hoặc ngày trong `birth_datetime` mâu thuẫn với thành phần ngày sinh được cung cấp. |

### Concept ID trên bốn bảng

| Rule ID | SQL file | Mức độ | Nội dung kiểm tra |
|---|---|---|---|
| `CONCEPT_ID_NEGATIVE` | `concept_id_negative.sql` | ERROR | Phát hiện concept ID âm trên các trường concept được chọn. Concept ID bằng 0 không bị coi là lỗi chỉ bởi rule này. Không xác minh concept có tồn tại, đúng domain, standard hay còn hiệu lực vì module không nạp vocabulary. |

### CONDITION_OCCURRENCE

| Rule ID | SQL file | Mức độ | Nội dung kiểm tra |
|---|---|---|---|
| `CONDITION_PERSON_REFERENCE` | `condition_person_reference.sql` | ERROR | `person_id` của bản ghi chẩn đoán không tìm thấy trong `PERSON`. |
| `CONDITION_DATE_ORDER` | `condition_date_order.sql` | ERROR | Ngày kết thúc hoặc cặp datetime kết thúc sớm hơn thời điểm bắt đầu. |
| `CONDITION_DATETIME_MISMATCH` | `condition_datetime_mismatch.sql` | WARNING | Phần ngày của datetime không trùng với trường date tương ứng. |
| `CONDITION_BEFORE_BIRTH` | `condition_before_birth.sql` | ERROR | Ngày bắt đầu hoặc kết thúc sự kiện chẩn đoán sớm hơn ngày sinh sớm nhất có thể suy ra từ dữ liệu hiện có. |
| `CONDITION_FUTURE_DATE` | `condition_future_date.sql` | WARNING | Ngày bắt đầu hoặc kết thúc nằm sau ngày chạy kiểm tra; bản ghi prospective có thể hợp lệ nên không tự sửa. |
| `CONDITION_DUPLICATE_CANDIDATE` | `condition_duplicate_candidate.sql` | REVIEW | Nhóm bản ghi trùng người, concept, khoảng thời gian, loại và trạng thái. Chỉ là candidate; tái phát hoặc nhiều nguồn ghi nhận có thể hợp lệ. |

### MEASUREMENT

| Rule ID | SQL file | Mức độ | Nội dung kiểm tra |
|---|---|---|---|
| `MEASUREMENT_PERSON_REFERENCE` | `measurement_person_reference.sql` | ERROR | `person_id` của phép đo không tìm thấy trong `PERSON`. |
| `MEASUREMENT_RESULT_MISSING` | `measurement_result_missing.sql` | WARNING | Chỉ áp dụng với phép đo được khai báo trong `dq_config.measurement_definition` là bắt buộc có kết quả số; cảnh báo khi `value_as_number` trống, kể cả khi có coded result. |
| `MEASUREMENT_RESULT_CONFLICT` | `measurement_result_conflict.sql` | WARNING | Cả `value_as_number` và `value_as_concept_id` cùng được cung cấp; cần xem xét quy ước ETL của nguồn. |
| `MEASUREMENT_NONFINITE_VALUE` | `measurement_nonfinite_value.sql` | ERROR | Giá trị đo hoặc giới hạn tham chiếu là `NaN`, `Infinity` hoặc `-Infinity`. |
| `MEASUREMENT_RANGE_ORDER` | `measurement_range_order.sql` | ERROR | `range_low` lớn hơn `range_high`. |
| `MEASUREMENT_OUTSIDE_RECORDED_RANGE` | `measurement_outside_recorded_range.sql` | REVIEW | Giá trị nằm ngoài khoảng tham chiếu được ghi trong chính bản ghi. Giá trị bất thường về lâm sàng vẫn có thể đúng. |
| `MEASUREMENT_DEFINITION_UNMAPPED` | `measurement_definition_unmapped.sql` | INFO | Phép đo số không có định nghĩa phân tích đang hoạt động; chưa thể đưa vào feature chuẩn hóa. |
| `MEASUREMENT_UNIT_UNMAPPED` | `measurement_unit_unmapped.sql` | WARNING | Phép đo được cấu hình bắt buộc đơn vị nhưng không khớp mapping concept-pair hoặc source-value/source-unit đang hoạt động. |
| `MEASUREMENT_DATETIME_MISMATCH` | `measurement_datetime_mismatch.sql` | WARNING | Ngày của `measurement_datetime` không khớp `measurement_date`. |
| `MEASUREMENT_BEFORE_BIRTH` | `measurement_before_birth.sql` | ERROR | Ngày phép đo sớm hơn ngày sinh sớm nhất có thể suy ra. |
| `MEASUREMENT_FUTURE_DATE` | `measurement_future_date.sql` | WARNING | Ngày phép đo nằm sau ngày chạy kiểm tra. |
| `MEASUREMENT_DUPLICATE_CANDIDATE` | `measurement_duplicate_candidate.sql` | REVIEW | Nhóm phép đo trùng người, concept, thời điểm, kết quả, đơn vị, loại và operator. Nhiều phép đo cùng ngày có thể vẫn hợp lệ. |

### DRUG_EXPOSURE

| Rule ID | SQL file | Mức độ | Nội dung kiểm tra |
|---|---|---|---|
| `DRUG_PERSON_REFERENCE` | `drug_person_reference.sql` | ERROR | `person_id` của lần phơi nhiễm thuốc không tìm thấy trong `PERSON`. |
| `DRUG_DATE_ORDER` | `drug_date_order.sql` | ERROR | Ngày hoặc datetime kết thúc sớm hơn ngày hoặc datetime bắt đầu. |
| `DRUG_DATETIME_MISMATCH` | `drug_datetime_mismatch.sql` | WARNING | Phần ngày của datetime bắt đầu/kết thúc không khớp date tương ứng. |
| `DRUG_BEFORE_BIRTH` | `drug_before_birth.sql` | ERROR | Ngày bắt đầu phơi nhiễm thuốc sớm hơn ngày sinh sớm nhất có thể suy ra. |
| `DRUG_FUTURE_DATE` | `drug_future_date.sql` | WARNING | Ngày bắt đầu hoặc kết thúc trong tương lai; có thể là dữ liệu kê đơn prospective. |
| `DRUG_NEGATIVE_QUANTITY` | `drug_negative_quantity.sql` | REVIEW | Số lượng âm có thể là reversal/adjustment tùy hệ thống nguồn; không tự động kết luận sai. |
| `DRUG_NEGATIVE_REFILLS` | `drug_negative_refills.sql` | ERROR | Số lần cấp lại âm. NULL vẫn được chấp nhận khi nguồn không cung cấp. |
| `DRUG_NEGATIVE_DAYS_SUPPLY` | `drug_negative_days_supply.sql` | ERROR | Số ngày cung cấp thuốc âm. Trường NULL không bị báo lỗi. |
| `DRUG_DURATION_MISMATCH` | `drug_duration_mismatch.sql` | REVIEW | `days_supply` khác đáng kể khoảng ngày phơi nhiễm tính cả ngày đầu/cuối; partial fill, stockpiling và quy ước nguồn có thể giải thích sai khác. |
| `DRUG_DUPLICATE_CANDIDATE` | `drug_duplicate_candidate.sql` | REVIEW | Nhóm bản ghi trùng người, thuốc, khoảng thời gian, loại thuốc, route, số lượng, days supply và refills. Không tự gộp. |
| `DRUG_NONFINITE_QUANTITY` | `drug_nonfinite_quantity.sql` | ERROR | `quantity` có giá trị `NaN` hoặc vô cực, không phù hợp cho tổng hợp số học. |

## Các nguyên tắc khi diễn giải

Với luật tìm trùng, concept ID chưa ánh xạ dùng mã hoặc tên nguồn để phân biệt chẩn đoán, phép đo và thuốc. Phép đo thiếu concept ID đơn vị dùng đơn vị nguồn để so khớp.

1. **Không tự động sửa/xóa:** SQL chỉ trả về bản ghi và bằng chứng. Data steward phải xem xét nguồn trước khi xác nhận hoặc sửa.
2. **Không đánh đồng NULL với lỗi:** các cột OMOP tùy chọn có thể NULL hợp lệ. Chỉ các trường/loại measurement được quy định rõ mới bị kiểm tra completeness theo rule.
3. **Không đồng nhất bất thường với sai dữ liệu:** kết quả đo ngoài khoảng tham chiếu, drug quantity âm, duplicate candidates và future dates có thể cần điều tra thay vì tự động loại bỏ.
4. **Không xác minh vocabulary:** rule `CONCEPT_ID_NEGATIVE` chỉ phát hiện ID âm; không thay được OHDSI Standardized Vocabularies.
5. **Không kiểm tra bảng ngoài phạm vi:** các tham chiếu tới `VISIT_OCCURRENCE`, `OBSERVATION_PERIOD`, `DEATH`, `CONCEPT` và các bảng khác không được truy vấn.
6. **Rule versioning:** mỗi lần sửa SQL hoặc catalog phải tạo code review, regression test và ghi nhận hash cấu hình trong `configuration_validation.json` của lần chạy.

## Kiểm thử và thực thi

Kiểm tra tĩnh danh mục và phạm vi SQL:

```bash
python src/scripts/validate_project.py
```

Kiểm tra Python core tests:

```bash
python -m unittest discover -s tests -v
```

Chạy toàn bộ rules với PostgreSQL thật:

```bash
python src/scripts/validate_schema.py
python src/scripts/run_pipeline.py
```

Các kiểm tra tĩnh không thay thế kiểm thử SQL runtime trên PostgreSQL. Trước khi đưa vào registry chính thức, cần tạo fixture pass/fail/boundary cho từng rule, chạy regression trên database có cùng phiên bản PostgreSQL và kiểm tra kế hoạch thực thi với quy mô dữ liệu mục tiêu.
