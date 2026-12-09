# Tài liệu Kiến trúc & Lược đồ Công nghệ Phần mềm (UML 2.5 & Crow's Foot ERD)

Tài liệu này tổng hợp bộ 7 lược đồ chuẩn Công nghệ Phần mềm (UML 2.5 và Crow's Foot ERD) cho hệ thống **Vietnam Heart Failure Registry - Data Quality & Schema Harmonization Agent**, phục vụ rà soát thiết kế trên Obsidian, đối chiếu mã nguồn và trình bày học thuật.

---

## Phần 1: Tổng quan & Danh mục 7 Lược đồ Chuẩn Công nghệ Phần mềm

| STT | Tên lược đồ | Chuẩn ký hiệu | Trọng tâm mô hình hóa | Tệp nguồn |
|---|---|---|---|---|
| 01 | Use Case Diagram | UML 2.5 Use Case | 4 tác nhân, 12 ca sử dụng, quan hệ `«include»` và `«extend»` | [01_use_case.svg](diagrams/svg/01_use_case.svg) |
| 02 | Activity Diagram (Swimlane) | UML 2.5 Activity | 4 làn trách nhiệm E2E từ bảng phẳng đến Cổng Gold | [02_activity_workflow.svg](diagrams/svg/02_activity_workflow.svg) |
| 03 | Sequence Diagram: Hài hòa lược đồ | UML 2.5 Sequence | Nạp Bronze, Profiler, System-1/System-2, Hungarian Solver & HITL `pg_temp` | [03_seq_harmonization.svg](diagrams/svg/03_seq_harmonization.svg) |
| 04 | Sequence Diagram: Kiểm định DQ & Cổng Gold | UML 2.5 Sequence | Thực thi nền bất đồng bộ, polling nhật ký 3 giây, duyệt đề xuất & phát hành Gold | [04_seq_dq_gold.svg](diagrams/svg/04_seq_dq_gold.svg) |
| 05 | Class Diagram | UML 2.5 Class | Mô hình dữ liệu Pydantic, các backend System-1/2, Solver, Compiler & dịch vụ | [05_class_diagram.svg](diagrams/svg/05_class_diagram.svg) |
| 06 | Entity-Relationship Diagram (ERD) | Crow's Foot ERD | 4 tầng Medallion PostgreSQL 16 (`bronze`, `cdm`, `analytics`, `gold`) | [06_erd_medallion.svg](diagrams/svg/06_erd_medallion.svg) |
| 07 | Component & Deployment Diagram | UML 2.5 Component & Deployment | Trình duyệt, Python 3.12 Runtime, Docker PostgreSQL 16 & Cloud AI APIs | [07_component_deployment.svg](diagrams/svg/07_component_deployment.svg) |

---

### 1.1. Lược đồ Use Case (`01_use_case`)

![Sơ đồ Use Case UML 2.5](diagrams/png/01_use_case.png)

Liên kết tài nguyên: [SVG](diagrams/svg/01_use_case.svg) | [PDF vector](diagrams/pdf/01_use_case.pdf) | [Script](diagrams/scripts/gen_01_use_case.py)

- **Vai trò:** Xác định ranh giới hệ thống (`«system» Vietnam HF Registry`), 4 tác nhân tương tác và 12 ca sử dụng chia thành hai phân hệ: (1) Nạp dữ liệu, hài hòa lược đồ lai & Benchmark; (2) Kiểm định chất lượng (DQ), giám sát & phát hành Cổng Gold.
- **Tác nhân chính & phụ:** `Data Engineer`, `Data Steward / Bác sĩ`, `Nguồn dữ liệu Bệnh viện (CSV / JSONL)`, `External AI APIs (Liquid & Gemini)`.
- **Bất biến thiết kế:**
  - Mọi luồng nạp nguồn đều bắt buộc bao hàm (`«include»`) bước nạp Bronze và phân tích hồ sơ `O(1)` trước khi hài hòa sang OMOP CDM 5.4.
  - Bước gọi LLM System-2 chỉ được kích hoạt có điều kiện (`«extend»`) khi độ tin cậy `conf < 0.80` hoặc biên điểm `margin < 0.20`.
  - Việc nạp dữ liệu vào 4 bảng OMOP CDM 5.4 kéo theo (`«include»`) kiểm định DQ nền (33 luật SQL + IQR/PSI/Isolation Forest).

---

### 1.2. Lược đồ Hoạt động Liên làn (`02_activity_workflow`)

![Sơ đồ Hoạt động Liên làn UML 2.5](diagrams/png/02_activity_workflow.png)

Liên kết tài nguyên: [SVG](diagrams/svg/02_activity_workflow.svg) | [PDF vector](diagrams/pdf/02_activity_workflow.pdf) | [Script](diagrams/scripts/gen_02_activity_workflow.py)

- **Vai trò:** Mô tả luồng nghiệp vụ End-to-End (E2E) từ bảng phẳng thô đến snapshot dữ liệu sạch trên tầng Gold, phân tách trách nhiệm theo 4 làn (swimlane): `Data Engineer / Steward`, `Streamlit UI (3 Trang & Ngăn kéo)`, `Harmonization & DQ Engine`, và `PostgreSQL (Medallion) & Gold`.
- **Điểm nhấn quy trình:**
  - Hỗ trợ song song hóa giữa vòng lặp rà soát HITL (chỉnh sửa mapping trên `st.data_editor` và chạy thử `pg_temp`) với quá trình nạp OMOP CDM.
  - Sau khi nạp thành công, pipeline DQ chạy ở luồng nền, cho phép người dùng tiếp tục theo dõi Dashboard và nhật ký động mỗi 3 giây mà không khóa giao diện.
  - Cổng Gold (`Gold Gate`) chỉ cho phép phát hành khi tỷ lệ hồ sơ hợp lệ đạt ngưỡng cấu hình và các đề xuất cần duyệt đã được xử lý.

---

### 1.3. Lược đồ Tuần tự: Nạp nguồn & Hài hòa lai 2 tầng (`03_seq_harmonization`)

![Sơ đồ Tuần tự Hài hòa lai 2 tầng](diagrams/png/03_seq_harmonization.png)

Liên kết tài nguyên: [SVG](diagrams/svg/03_seq_harmonization.svg) | [PDF vector](diagrams/pdf/03_seq_harmonization.pdf) | [Script](diagrams/scripts/gen_03_seq_harmonization.py)

- **Vai trò:** Chi tiết hóa sự phối hợp thông điệp giữa 7 lifeline (`Data Steward`, `Ingest Wizard`, `SourceLoader & Profiler`, `PostgreSQL bronze.* / cdm.*`, `HarmonizerOrchestrator`, `System-1 Liquid API`, `System-2 Gemini LLM`) trong wizard 4 bước.
- **Cơ chế lai 2 tầng & bất biến an toàn:**
  - Dữ liệu gốc được nạp nguyên vẹn dạng văn bản (`TEXT`) vào `bronze.raw_source` qua `COPY`, tránh mất mát dữ liệu do lỗi ép kiểu sớm.
  - `TableProfiler` sinh thống kê phân bố cột (`TableProfile`), chuyển cho backend System-1 (`heuristic` hoặc `liquid_api` / `jev_api`) chấm điểm ứng viên.
  - Khối `alt [conf < 0.80 OR margin < 0.20]` chỉ định tuyến các cột mơ hồ sang LLM System-2; các cột đạt ngưỡng giữ nguyên quyết định System-1 để tối ưu chi phí và độ trễ.
  - `ConstraintSolver` (Hungarian) giải bài toán gán tối ưu 1-1, trước khi người duyệt kiểm tra và chạy thử SQL biên dịch trên bảng tạm `pg_temp`.

---

### 1.4. Lược đồ Tuần tự: Kiểm tra DQ nền, Giám sát động & Cổng Gold (`04_seq_dq_gold`)

![Sơ đồ Tuần tự Kiểm tra DQ và Cổng Gold](diagrams/png/04_seq_dq_gold.png)

Liên kết tài nguyên: [SVG](diagrams/svg/04_seq_dq_gold.svg) | [PDF vector](diagrams/pdf/04_seq_dq_gold.pdf) | [Script](diagrams/scripts/gen_04_seq_dq_gold.py)

- **Vai trò:** Mô tả cơ chế thực thi bất đồng bộ (background thread), truy vấn nhật ký động (live polling) và quy trình phê duyệt - phát hành dữ liệu tin cậy lên Gold qua 7 lifeline (`Dashboard UI`, `Async Runner (ui_backend)`, `DQ Pipeline (Phase 0-5)`, `Rules & ML Engine`, `Proposal Stub (cdm_stub)`, `PostgreSQL (analytics / gold)`, `Data Steward`).
- **Bất biến đồng bộ & giao dịch:**
  - Khối `par` tách biệt luồng chạy DQ nền (`start_dq_check_async`) với vòng `loop` truy vấn `SELECT` bảng `analytics.event_log` mỗi 3 giây của giao diện.
  - Kết hợp 33 luật SQL (có áp dụng ghi đè từ `analytics.rule_override`) cùng phân tích thống kê IQR, PSI và mô hình Isolation Forest (`ml/phase3_models.py`).
  - Lệnh `publish(run_id, threshold)` khóa đọc nhất quán mức `REPEATABLE READ` (và khóa bảng nguồn tương ứng) để ghi nguyên tử vào `gold.omop_release` và 4 bảng `gold.omop_*`.

---

### 1.5. Lược đồ Lớp Kiến trúc (`05_class_diagram`)

![Sơ đồ Lớp Kiến trúc UML 2.5](diagrams/png/05_class_diagram.png)

Liên kết tài nguyên: [SVG](diagrams/svg/05_class_diagram.svg) | [PDF vector](diagrams/pdf/05_class_diagram.pdf) | [Script](diagrams/scripts/gen_05_class_diagram.py)

- **Vai trò:** Mô hình hóa cấu trúc hướng đối tượng và hợp đồng dữ liệu (data contracts) giữa 4 gói chính: `agent.harmonizer.models`, `agent.harmonizer`, `agent.harmonizer.backends`, và `hf_omop_demo`.
- **Các thực thể & quan hệ cốt lõi:**
  - **Mô hình Pydantic (`models.py`):** `TableProfile` (`1..*` `ColumnProfile`), `MappingSpec` (`1..*` `ColumnMapping`), `HarmonizationMetrics`, `DecisionQuestion`, `CandidateScore`.
  - **Dịch vụ hài hòa:** `HarmonizationOrchestrator` điều phối `DecisionBackend` (System-1: `HeuristicDecisionBackend`, `HttpDecisionBackend`) và `LLMBackend` (System-2: `GoogleAIStudioBackend`, `OpenAICompatibleBackend`), kết hợp `ConstraintSolver` và `SQLCompiler`.
  - **Dịch vụ Pipeline & Gold:** `SourceLoader`, `DQPipeline`, `GoldGateService`, `UIBackend` giao tiếp với nhau qua giao diện rõ ràng, tách biệt logic UI khỏi logic xử lý dữ liệu và SQL.

---

### 1.6. Lược đồ Thực thể - Quan hệ Tầng Medallion (`06_erd_medallion`)

![Lược đồ ERD Medallion PostgreSQL 16](diagrams/png/06_erd_medallion.png)

Liên kết tài nguyên: [SVG](diagrams/svg/06_erd_medallion.svg) | [PDF vector](diagrams/pdf/06_erd_medallion.pdf) | [Script](diagrams/scripts/gen_06_erd_medallion.py)

- **Vai trò:** Đặc tả lược đồ cơ sở dữ liệu PostgreSQL 16 theo kiến trúc 4 tầng Medallion + Governance, sử dụng ký hiệu Crow's Foot thể hiện khóa chính (`PK`), khóa ngoại (`FK`) và bản số quan hệ.
- **Cấu trúc 4 phân vùng lược đồ:**
  1. **Tầng Bronze (Thô):** `bronze.raw_source`, `analytics.source_upload`, `analytics.bronze_demo_load` - lưu trữ dữ liệu nguồn phẳng nguyên bản và nhật ký nạp.
  2. **Tầng Silver - OMOP CDM 5.4:** 4 bảng lâm sàng chuẩn hóa `cdm.person`, `cdm.condition_occurrence`, `cdm.measurement`, `cdm.drug_exposure` liên kết qua `person_id`.
  3. **Tầng Analytics & Quản trị DQ:** `analytics.harmonization_run`, `analytics.dq_run`, `analytics.rule_run_summary`, `analytics.issue_group`, `analytics.issue_detail`, `analytics.cdm_proposal`, `analytics.quality_metric`, `analytics.rule_override`, `analytics.event_log`.
  4. **Tầng Gold Release:** `gold.omop_release` liên kết `1..*` với `gold.omop_person`, `gold.omop_condition_occurrence`, `gold.omop_measurement`, `gold.omop_drug_exposure` theo `release_id`.

---

### 1.7. Lược đồ Thành phần & Triển khai (`07_component_deployment`)

![Sơ đồ Thành phần và Triển khai UML 2.5](diagrams/png/07_component_deployment.png)

Liên kết tài nguyên: [SVG](diagrams/svg/07_component_deployment.svg) | [PDF vector](diagrams/pdf/07_component_deployment.pdf) | [Script](diagrams/scripts/gen_07_component_deployment.py)

- **Vai trò:** Minh họa kiến trúc triển khai vật lý và giao diện kết nối giữa các nút thực thi: `Client Browser`, `Local / Docker Host` (Python 3.12 Runtime + Docker PostgreSQL 16), và các dịch vụ AI đám mây bên ngoài.
- **Giao thức & biên giới triển khai:**
  - Người dùng tương tác với `Streamlit Server` qua HTTP/WebSocket trên cổng `8501`.
  - `Python 3.12 Runtime` đóng gói các thành phần `Streamlit Views`, `Harmonizer Agent`, `DQ Pipeline & ML`, `Gold Gate` và kết nối tới container `postgres:16` qua `SQLAlchemy / psycopg` (cổng `5432`).
  - Các kết nối HTTPS ra ngoài (`Liquid AI Decision API`, `Google AI Studio / OpenAI-Compatible LLM`) hoàn toàn tùy chọn; ở cấu hình mặc định `DECISION_BACKEND=heuristic`, toàn bộ hệ thống vận hành khép kín cục bộ không cần internet hay API key.

---

## Phần 2: Bảng Đặc tả Use Case (UC-01 đến UC-08)

| Mã UC | Tên Use Case | Actor | Tiền điều kiện | Luồng chính | Luồng ngoại lệ / rẽ nhánh | Hậu điều kiện |
|---|---|---|---|---|---|---|
| UC-01 | Chọn / Sinh nguồn dữ liệu phẳng & Nạp Bronze | Data Engineer, Data Steward, Nguồn dữ liệu Bệnh viện | PostgreSQL 16 hoạt động; schema `bronze` và `analytics` đã khởi tạo. | 1. Chọn tải tệp CSV/JSONL hoặc chọn 1 trong 5 preset giả lập.<br>2. Hệ thống đọc tệp, chuẩn hóa tên cột và nạp toàn bộ dòng dạng văn bản vào `bronze.raw_source`.<br>3. Ghi bản ghi theo dõi vào `analytics.source_upload`.<br>4. Chạy `TableProfiler` trích xuất thống kê cột (`TableProfile`). | - Tệp sai định dạng, rỗng hoặc lỗi mã hóa UTF-8: báo lỗi ngay tại Wizard bước 1 và không ghi đè `bronze.raw_source`.<br>- Cột trùng tên sau chuẩn hóa: tự động gắn hậu tố phân biệt. | Dữ liệu thô nằm nguyên vẹn trong `bronze.raw_source`; `TableProfile` sẵn sàng cho bước hài hòa. |
| UC-02 | Hài hòa lược đồ lai 2 tầng (System-1 + Solver + System-2) | Data Engineer, Data Steward, External AI APIs | Đã có `TableProfile` hợp lệ từ UC-01; biến môi trường backend được cấu hình. | 1. `HarmonizationOrchestrator` gọi System-1 (`heuristic` hoặc `liquid_api`) chấm điểm ứng viên cho từng cột.<br>2. Chuyển các cột mơ hồ (`conf < 0.80` hoặc `margin < 0.20`) sang LLM System-2 (`google_ai_studio` / `openai_compatible`) nếu ở chế độ `hybrid`.<br>3. Chạy `ConstraintSolver` (Hungarian) giải bài toán gán tối ưu 1-1.<br>4. Lưu `MappingSpec` và `HarmonizationMetrics`. | - Hết hạn mức hoặc lỗi mạng API ngoài: ghi log cảnh báo và fallback về điểm System-1/heuristic.<br>- Chế độ `decision_only` hoặc `heuristic`: bỏ qua bước gọi LLM System-2. | Sinh được `MappingSpec` đầy đủ ánh xạ cột nguồn sang 4 bảng OMOP CDM 5.4 và lưu lịch sử vào `analytics.harmonization_run`. |
| UC-03 | Duyệt ánh xạ HITL & Chạy thử Dry-run (`pg_temp`) | Data Steward / Bác sĩ, Data Engineer | Đã có `MappingSpec` đề xuất từ UC-02. | 1. Hiển thị bảng ánh xạ trên `st.data_editor` kèm độ tin cậy và lý do.<br>2. Người duyệt chỉnh sửa trường đích, định dạng ngày hoặc ánh xạ giới tính nếu cần.<br>3. Nhấn chạy thử Dry-run; `SQLCompiler` sinh câu lệnh SQL và thực thi trên bảng tạm `pg_temp` trong giao dịch rollback.<br>4. Hiển thị bản xem trước số dòng hợp lệ và cảnh báo ép kiểu. | - `validate_mapping_spec` phát hiện thiếu trường bắt buộc hoặc trùng lặp đích: chặn Dry-run và tô sáng lỗi.<br>- SQL lỗi trên `pg_temp`: rollback tự động và trả về thông điệp lỗi chi tiết để người duyệt sửa. | `MappingSpec` được người duyệt xác nhận an toàn về mặt cú pháp và kiểu dữ liệu trước khi ghi thật. |
| UC-04 | Nạp dữ liệu vào 4 bảng OMOP CDM 5.4 (Silver) | Data Engineer, Data Steward | `MappingSpec` đã qua kiểm tra hợp lệ ở UC-03. | 1. `SQLCompiler` biên dịch truy vấn chuyển đổi từ `bronze.raw_source`.<br>2. Thực thi nạp dữ liệu vào `cdm.person`, `cdm.condition_occurrence`, `cdm.measurement`, `cdm.drug_exposure`.<br>3. Ghi sự kiện hoàn tất vào `analytics.event_log`.<br>4. Tự động kích hoạt kiểm định DQ nền (`start_dq_check_async`). | - Vi phạm ràng buộc khóa ngoại hoặc lỗi giao dịch: rollback toàn bộ transaction nạp CDM để tránh dữ liệu nửa vời. | 4 bảng `cdm.*` chứa dữ liệu chuẩn hóa OMOP CDM 5.4 và tiến trình kiểm định DQ nền được khởi chạy. |
| UC-05 | Cấu hình bật / tắt 33 Luật SQL | Data Steward / Bác sĩ, Data Engineer | Danh mục `rules/rule_catalog.csv` đã nạp; bảng `analytics.rule_override` tồn tại. | 1. Mở ngăn kéo **Luật** trên giao diện Dashboard.<br>2. Bật hoặc tắt từng luật trong danh mục 33 luật SQL.<br>3. Hệ thống lưu trạng thái ghi đè vào `analytics.rule_override`.<br>4. Người dùng có thể kích hoạt chạy lại pipeline DQ thủ công hoặc khôi phục mặc định. | - Người dùng nhấn khôi phục mặc định: xóa các bản ghi trong `analytics.rule_override` và nạp lại cấu hình gốc. | Trạng thái kích hoạt của 33 luật được lưu bền vững và áp dụng cho các lần chạy DQ tiếp theo. |
| UC-06 | Chạy kiểm tra DQ nền & Theo dõi Dashboard / Nhật ký động | Data Steward / Bác sĩ, Data Engineer | Dữ liệu có sẵn trong 4 bảng `cdm.*`. | 1. `ui_backend` khởi chạy `run_pipeline` trên luồng nền (`Phase 0-5`).<br>2. Thực thi profiling, 33 luật SQL, chuẩn hóa đơn vị, IQR, PSI và Isolation Forest.<br>3. Sinh nhóm lỗi (`issue_group`), bằng chứng (`issue_detail`) và đề xuất (`cdm_proposal`).<br>4. Dashboard tự động truy vấn `analytics.event_log` mỗi 3 giây và cập nhật biểu đồ. | - Đang có một job DQ khác chạy: `start_dq_check_async` từ chối khởi chạy trùng lặp và thông báo trạng thái đang bận.<br>- Thiếu đầu vào hợp lệ cho ML: bỏ qua mẫu đó khi chấm Isolation Forest và ghi chú trong log. | Lưu trọn vẹn kết quả lần chạy (`analytics.dq_run`), chỉ số chất lượng và danh sách đề xuất sửa lỗi. |
| UC-07 | Duyệt đề xuất chất lượng dữ liệu | Data Steward / Bác sĩ | Có `dq_run` hoàn tất và các bản ghi trong `analytics.cdm_proposal`. | 1. Mở ngăn kéo **Duyệt** trên Dashboard.<br>2. Xem từng nhóm lỗi kèm nguyên nhân, giải thích, mẫu sửa (`fix_template`) và `sql_preview`.<br>3. Chọn chấp nhận (`approve`) hoặc từ chối (`reject`) đề xuất.<br>4. Hệ thống cập nhật trạng thái rà soát và người duyệt vào `analytics.cdm_proposal`. | - Đề xuất có rủi ro cao hoặc cần xác minh lâm sàng: giữ trạng thái chờ hoặc gắn cờ `FLAG_FOR_REVIEW`. | Trạng thái phê duyệt của mọi đề xuất được ghi nhận làm điều kiện xét duyệt cho Cổng Gold. |
| UC-08 | Kiểm tra Cổng Gold & Phát hành Snapshot | Data Steward / Bác sĩ, Data Engineer | Có ít nhất một `dq_run` đã hoàn tất; ngưỡng Gold (`threshold`) được thiết lập. | 1. Gọi `gold.assess` tính tỷ lệ bản ghi đạt chuẩn trên `cdm.*`.<br>2. Nếu đạt ngưỡng và đủ điều kiện, người duyệt nhấn **Duyệt lên Gold**.<br>3. `gold.publish` mở giao dịch `REPEATABLE READ`, khóa đồng bộ nguồn và ghi snapshot vào `gold.omop_release` cùng 4 bảng `gold.omop_*`.<br>4. Ghi nhật ký phát hành vào `analytics.event_log`. | - Tỷ lệ đạt chuẩn thấp hơn ngưỡng `threshold`: Cổng Gold chặn phát hành và hiển thị danh sách điểm nghẽn cần xử lý trước. | Tạo ra một bản phát hành Gold bất biến (`release_id`) phục vụ phân tích và báo cáo tin cậy. |

---

## Phần 3: Ma trận Truy vết Kiến trúc - Mã nguồn (Traceability Matrix)

| Thành phần / Lớp / Bảng trên lược đồ | Vai trò kiến trúc | Tệp mã nguồn xác minh trong repo | Ký hiệu / Thực thể chính |
|---|---|---|---|
| `Dashboard UI`, `Ingest Wizard`, `Benchmark View`, `Drawers` | Giao diện người dùng Streamlit 3 trang và ngăn kéo bên phải | [apps/review_app.py](../apps/review_app.py), [apps/views/dashboard.py](../apps/views/dashboard.py), [apps/views/ingest.py](../apps/views/ingest.py), [apps/views/benchmark.py](../apps/views/benchmark.py), [apps/views/drawers.py](../apps/views/drawers.py) | `review_app.py` điều phối đa trang; `ingest.py` (wizard 4 bước); `drawers.py` (ngăn kéo Luật & Duyệt) |
| `TableProfile`, `ColumnProfile`, `MappingSpec`, `ColumnMapping`, `HarmonizationMetrics` | Hợp đồng dữ liệu Pydantic cho quá trình phân tích và hài hòa | [agent/harmonizer/models.py](../agent/harmonizer/models.py) | `ColumnProfile`, `TableProfile`, `DecisionQuestion`, `CandidateScore`, `ColumnMapping`, `HarmonizationMetrics`, `MappingSpec` |
| `HarmonizationOrchestrator` | Điều phối luồng lai 2 tầng System-1 -> System-2 -> Solver | [agent/harmonizer/orchestrator.py](../agent/harmonizer/orchestrator.py) | `HarmonizationOrchestrator`, `_merge_llm_refinements`, `_resolve_unique_collisions`, `create_orchestrator_from_env` |
| `TableProfiler` | Trích xuất thống kê cột và gợi ý cặp (`pairwise_hints`) từ bảng Bronze | [agent/harmonizer/profiler.py](../agent/harmonizer/profiler.py) | `profile_dataframe`, `profile_bronze_table`, `_compute_pairwise_hints` |
| `ConstraintSolver` | Giải bài toán gán tối ưu toàn cục (Hungarian) tránh trùng ánh xạ | [agent/harmonizer/solver.py](../agent/harmonizer/solver.py) | `solve_table_assignment`, `_apply_pairwise_checks` |
| `SQLCompiler` | Kiểm tra hợp lệ `MappingSpec`, biên dịch SQL sang OMOP CDM và chạy thử `pg_temp` | [agent/harmonizer/sql_compiler.py](../agent/harmonizer/sql_compiler.py) | `validate_mapping_spec`, `compile_bronze_to_cdm_sql`, `dry_run_preview` |
| `DecisionBackend` & `LLMBackend` | Các backend System-1 (`heuristic`, `liquid_api`) và System-2 (`google_ai_studio`, `openai_compatible`) | [agent/harmonizer/backends/base.py](../agent/harmonizer/backends/base.py), [agent/harmonizer/backends/heuristic.py](../agent/harmonizer/backends/heuristic.py), [agent/harmonizer/backends/decision_http.py](../agent/harmonizer/backends/decision_http.py), [agent/harmonizer/backends/llm_backends.py](../agent/harmonizer/backends/llm_backends.py), [agent/harmonizer/catalog.py](../agent/harmonizer/catalog.py) | `HeuristicDecisionBackend`, `HttpDecisionBackend`, `GoogleAIStudioBackend`, `OpenAICompatibleBackend` |
| `SourceLoader` | Đọc CSV/JSONL, chuẩn hóa tên cột và nạp `COPY` vào `bronze.raw_source` | [src/hf_omop_demo/source_loader.py](../src/hf_omop_demo/source_loader.py) | `read_uploaded_file`, `sanitize_columns`, `load_single_source_dataframe` |
| `Async Runner (ui_backend)` | Thực thi DQ bất đồng bộ, quản lý `rule_override`, polling `event_log` & tổng hợp dashboard | [src/hf_omop_demo/ui_backend.py](../src/hf_omop_demo/ui_backend.py), [src/hf_omop_demo/dashboard_data.py](../src/hf_omop_demo/dashboard_data.py) | `start_dq_check_async`, `get_job_status`, `get_recent_events`, `set_rule_enabled`, `get_pipeline_overview` |
| `DQ Pipeline (Phase 0-5)` | Điều phối 5 pha: profiling, luật SQL, chuẩn hóa đơn vị, ML và ghi artifact | [src/hf_omop_demo/pipeline.py](../src/hf_omop_demo/pipeline.py), [src/hf_omop_demo/profiling.py](../src/hf_omop_demo/profiling.py), [src/hf_omop_demo/phase2_prepare.py](../src/hf_omop_demo/phase2_prepare.py), [src/hf_omop_demo/phase4_5.py](../src/hf_omop_demo/phase4_5.py) | `run_pipeline`, `measure_demo_silver` |
| `Rules & ML Engine` | Bộ chạy 33 luật SQL OMOP và các thuật toán IQR, PSI, Isolation Forest | [rules/omop.py](../rules/omop.py), [ml/phase3_models.py](../ml/phase3_models.py) | `_load_rule_catalog`, `_load_rule_overrides`, `run_iqr`, `run_psi`, `run_isolation_forest`, `run_phase3` |
| `Proposal Stub (cdm_stub)` | Gom nhóm lỗi thành đề xuất sửa lỗi kèm `sql_preview` và ghi nhận duyệt | [agent/cdm_stub.py](../agent/cdm_stub.py) | `create_proposals`, `review_proposal`, `build_sql_preview`, `run_demo_check` |
| `Gold Gate Service` | Đánh giá ngưỡng đạt chuẩn và phát hành snapshot nguyên tử lên `gold.omop_*` | [src/hf_omop_demo/gold.py](../src/hf_omop_demo/gold.py) | `assess`, `publish`, `lock_demo_source` |
| Tầng dữ liệu Medallion (`bronze.*`, `cdm.*`, `analytics.*`, `gold.*`) | Định nghĩa toàn bộ bảng, khóa chính, khóa ngoại và chỉ mục PostgreSQL 16 | [sql/00_schema.sql](../sql/00_schema.sql), [sql/init.sql](../sql/init.sql), [src/hf_omop_demo/db.py](../src/hf_omop_demo/db.py) | `bronze.raw_source`, `cdm.*`, `analytics.*`, `gold.omop_*` |

---

## Phần 4: Hướng dẫn Tái biên dịch Lược đồ

Toàn bộ 7 lược đồ được sinh bằng mã Python thuần (`gen_01_*.py` đến `gen_07_*.py` dùng chung thư viện đồ họa `uml_common.py`) và biên dịch sang ảnh PNG độ phân giải cao (bề rộng `2400px`) cùng PDF vector bằng `rsvg-convert`.

### Yêu cầu môi trường
- Python trong `.venv` (Python 3.10+).
- Công cụ dòng lệnh `rsvg-convert` thuộc gói `librsvg` (trên Arch/EndeavourOS: `sudo pacman -S librsvg`; trên Ubuntu/Debian: `sudo apt install librsvg2-bin`).

### Lệnh biên dịch toàn bộ

Chạy từ thư mục gốc của repository:

```bash
.venv/bin/python docs/diagrams/scripts/build_all.py
```

Script `build_all.py` sẽ tự động:
1. Thực thi tuần tự cả 7 script `docs/diagrams/scripts/gen_*.py` để tạo mới `docs/diagrams/svg/*.svg`.
2. Biên dịch mỗi tệp SVG sang `docs/diagrams/png/<name>.png` (`-w 2400`) và `docs/diagrams/pdf/<name>.pdf` (`-f pdf`).
3. Kiểm tra toàn bộ 21 tệp đầu ra (7 SVG + 7 PNG + 7 PDF) đều tồn tại và khác rỗng (`> 0` bytes), kèm bảng thống kê dung lượng.
