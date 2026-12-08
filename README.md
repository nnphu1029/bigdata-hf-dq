# Vietnam Heart Failure Registry — Data Quality Agent

Hệ thống mô phỏng pipeline kiểm soát chất lượng và hài hòa dữ liệu cho registry suy tim quốc gia
từ nhiều bệnh viện: sinh dữ liệu giả lập, chuẩn hóa sang OMOP rút gọn, phát hiện lỗi bằng luật và
Isolation Forest, Agent đề xuất sửa, người duyệt phê duyệt, phát hành dữ liệu tin cậy lên Gold.

Dữ liệu demo hoàn toàn giả lập. Xem [pipeline phát hiện](docs/pipeline.pdf) và [tài liệu đặc tả giải pháp](docs/T%C3%A0i%20li%E1%BB%87u%20%C4%91%E1%BA%B7c%20t%E1%BA%A3%20gi%E1%BA%A3i%20ph%C3%A1p.pdf).

**Màn hình chính** hiển thị dashboard OMOP với panel điều hướng bên trái và nhật ký bên phải. Luồng tạo dữ liệu và kiểm tra OMOP, cùng luồng Bronze → Gold, có mã nguồn trong repo. PostgreSQL có thể chạy bằng container PostgreSQL 16 trong Compose hoặc trên máy chủ được cấu hình qua `.env`.

## 1. Yêu cầu
- PostgreSQL 16. Nếu dùng container, cài Docker Desktop hoặc Docker Engine + Compose.
- Python 3.10 trở lên (Python 3.11 đã dùng để kiểm thử)
- Git

## 2. Build và khởi động bản demo local

Lệnh `pip install -e .` build và cài package Python ở chế độ editable từ `pyproject.toml`. Streamlit chạy bằng Python trên máy. Compose khởi động PostgreSQL từ image `postgres:16`.

Nếu cập nhật từ bản cũ, chạy lại `pip install -e .` trong môi trường ảo để Python nhận cấu trúc `src/`, rồi khởi động Streamlit theo đường dẫn mới bên dưới.

### Windows PowerShell

Khởi động Docker Desktop, rồi chạy từ terminal:

```powershell
git clone https://github.com/nnphu1029/bigdata-hf-dq.git
cd bigdata-hf-dq
Copy-Item .env.example .env
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m pip install -e .
docker compose up -d postgres
docker compose ps
```

Nếu máy dùng Python Launcher, có thể tạo môi trường bằng `py -3.11 -m venv .venv`. Khi PostgreSQL báo `healthy`, chạy các lệnh sau.

```powershell
.\.venv\Scripts\python.exe src\scripts\validate_project.py
.\.venv\Scripts\python.exe src\scripts\init_database.py
.\.venv\Scripts\python.exe -m streamlit run src\apps\review_app.py
```

### Linux/macOS

```bash
git clone https://github.com/nnphu1029/bigdata-hf-dq.git
cd bigdata-hf-dq
cp .env.example .env
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python -m pip install -e .
docker compose up -d postgres
docker compose ps
```

Khi PostgreSQL báo `healthy`:

```bash
.venv/bin/python src/scripts/validate_project.py
.venv/bin/python src/scripts/init_database.py
.venv/bin/python -m streamlit run src/apps/review_app.py
```

Mở [http://localhost:8501](http://localhost:8501). Khi khởi tạo volume lần đầu, PostgreSQL chạy `src/sql/init.sql` để tạo các schema nền. `src/scripts/init_database.py` tạo và kiểm tra các bảng OMOP và bảng theo dõi. Nếu cổng 5432 đã được dùng, đổi `POSTGRES_PORT` trong `.env` trước khi chạy Compose. Dùng `docker compose down` để dừng PostgreSQL và giữ volume dữ liệu.

Nếu gặp `ImportError: cannot import name ...` ngay sau khi sửa code, kiểm tra lại từ một tiến trình Streamlit mới bằng cách nhấn `Ctrl+C` trong terminal đang chạy app rồi chạy lại lệnh trên. Khi phát triển, có thể bật theo dõi mã nguồn ở ngoài `src/apps/` bằng cách chạy `$env:PYTHONPATH = (Join-Path (Get-Location).Path 'src')` trên PowerShell hoặc `export PYTHONPATH="$PWD/src"` trên Bash từ thư mục gốc repo trước khi khởi động Streamlit.

Nếu dùng PostgreSQL có sẵn, tạo database demo riêng, cập nhật `POSTGRES_*` trong `.env` và bỏ qua các lệnh Compose. Chạy `python src/loader/run_sql.py src/sql/init.sql` bằng Python của môi trường ảo trước bước `src/scripts/init_database.py`.

### Tạo wheel (tùy chọn)

Để tạo gói Python trong `dist/`, chạy lệnh sau từ thư mục gốc repo. Lần build đầu cần truy cập nguồn gói Python để lấy các phụ thuộc build.

```powershell
.\.venv\Scripts\python.exe -m pip wheel --no-deps --wheel-dir dist .
```

Trên Linux/macOS, dùng `.venv/bin/python -m pip wheel --no-deps --wheel-dir dist .`. Wheel chỉ đóng gói các module Python khai báo trong `pyproject.toml`. Demo dùng cả mã giao diện, luật SQL và tệp cấu hình trong repo, vì vậy hãy dùng bản cài editable ở trên để chạy local.

## 3. Cấu hình
Tệp `.env` (mẫu trong `.env.example`):
| Biến | Mặc định | Ý nghĩa |
|---|---|---|
| POSTGRES_USER / PASSWORD / DB | hf / hf_password / hfregistry | Tài khoản và CSDL |
| POSTGRES_HOST / PORT | localhost / 5432 | Địa chỉ PostgreSQL |

Các tham số cho demo OMOP:

- Danh mục 33 luật, trạng thái bật/tắt và mức nghiêm trọng nằm trong `src/rules/rule_catalog.csv`. Truy vấn cho từng luật nằm trong `src/rules/sql/`.
- Định nghĩa phép đo và ánh xạ đơn vị nằm trong `config/measurement_definitions.csv` và `config/unit_mapping.csv`. Chạy `src/scripts/load_configuration.py` để nạp lại sau khi sửa.
- Tỷ lệ lỗi khi sinh dữ liệu chỉnh trên trang **Sinh dữ liệu**. Biến `DQ_IF_CONTAMINATION` đặt tỷ lệ bất thường dự kiến cho Isolation Forest, mặc định `0.05`.
- Chu kỳ đo và ngưỡng Gold chỉnh trong **Cài đặt làm mới**. Agent stub dùng mẫu cố định và không cần khóa API.

## 4. Chạy demo trên Streamlit

`src/apps/review_app.py` mở giao diện ba cột cuộn riêng. Panel trái chứa **Màn hình chính** và **Sinh dữ liệu**. Cột giữa hiển thị trang đang chọn. Khung **Nhật ký xử lý** luôn ở cột phải và dùng chung giữa các trang.

Trên trang **Sinh dữ liệu**, cấu hình số sự kiện, seed và tỷ lệ lỗi cho chế độ **OMOP CDM**. Hai nút **Sinh dữ liệu** và **Gửi và chuẩn hóa** trên Màn hình chính dùng cùng cấu hình và bộ dữ liệu xem trước. Bấm **Kiểm tra lỗi & gửi đề xuất** để chạy bộ phát hiện và gửi đề xuất của Agent stub xuống phần **Phê duyệt đề xuất** ở cuối trang. Duyệt đề xuất ghi nhận quyết định rà soát. Danh mục luật lấy từ `src/rules/rule_catalog.csv` và `src/rules/sql/`; kết quả lưu theo lần chạy trong `analytics`.

Mở dashboard riêng bằng `python -m streamlit run src/apps/app.py` để xem tổng quan, bộ lọc phát hiện và bằng chứng, hồ sơ dữ liệu, kết quả IQR/PSI/Isolation Forest và lịch sử chạy.

Ở **Màn hình chính**, nút **⚙ Cài đặt làm mới** cho phép bật/tắt lịch đo lại Silver và đổi chu kỳ, mặc định 60 giây. Khi trang đang mở và đã có lô OMOP, bộ luật SQL và ML chạy lại để cập nhật biểu đồ. **Làm mới ngay** chạy một lần đo theo yêu cầu. Nút **Kiểm tra lỗi & gửi đề xuất** là thao tác riêng để gọi Agent stub. Ô **Ngưỡng Gold** tiếp tục dùng kết quả kiểm tra phục vụ phát hành. Dashboard riêng ở `src/apps/app.py` đọc lại kết quả theo chu kỳ.

Trong cùng một lô, khi người dùng chạy lại **Kiểm tra lỗi & gửi đề xuất**, đề xuất giữ trạng thái, người duyệt và thời điểm duyệt nếu nhóm phát hiện, bằng chứng và nội dung đề xuất vẫn khớp. Nhóm có thay đổi sẽ chờ rà soát lại. Mục **Lần kiểm tra để xem đề xuất** cho phép xem lịch sử phê duyệt của lô hiện tại. Người dùng vẫn bấm **Duyệt lên Gold** để phát hành.

Chọn đề xuất có cột **Có SQL** để xem lệnh sửa do stub tạo cho mã chẩn đoán OMOP âm, số lần cấp lại thuốc hoặc số ngày dùng thuốc âm, hay trường số có NaN/vô cực trong phép đo và lượng thuốc. Stub đề xuất đặt mã chẩn đoán âm về `0` (chưa ánh xạ) và các giá trị tùy chọn không hợp lệ về `NULL`. Lệnh kiểm tra lại khóa bản ghi cùng giá trị phát hiện. Nút duyệt chỉ lưu quyết định.

Biểu đồ của giao diện demo xuất hiện sau khi lô hiện tại đã gửi và có kết quả kiểm tra. **Xóa dữ liệu demo** bên cạnh nút cài đặt cần xác nhận trước khi xóa dữ liệu demo trong Bronze, Silver/OMOP và Gold. Lịch sử kiểm tra và cấu hình được giữ lại.

Ô **Đạt / Chưa đạt** so tỷ lệ người đủ điều kiện của lô OMOP demo với **Ngưỡng lên Gold (%)** trong cùng menu, mặc định 90%. Người đủ điều kiện là người không có phát hiện gắn cá nhân ngoài mức `INFO` ở lần kiểm tra hiện tại. **Duyệt lên Gold** phát hành thủ công bốn bảng của nhóm đủ điều kiện vào `gold.omop_*`, kèm mã lần chạy. Khi gửi lô mới, cần kiểm tra lại trước khi phát hành.

Trong luồng OMOP, **số bản ghi gốc** là số sự kiện nguồn. Một người có thể có sự kiện ở cả kỳ tham chiếu và kỳ hiện tại để demo phân tích theo người-năm. Dữ liệu sinh tám chỉ số đo đã cấu hình, giữ đơn vị nguồn và sử dụng mã thuốc, concept chẩn đoán giả lập. Ca lỗi được chèn vào dữ liệu thuộc bốn bảng đang kiểm tra. Nhãn sinh dữ liệu dùng mã sự kiện nguồn, còn luật CDM trả khóa của từng bảng.

Luồng Bronze → Gold vẫn có thể chạy bằng CLI và smoke test. Giao diện chính dùng luồng OMOP CDM.

### Kiểm thử sau khi cài

Trên Windows, với PostgreSQL đang chạy:

```powershell
.\.venv\Scripts\python.exe tests\smoke_e2e.py
```

Trên Linux/macOS dùng `.venv/bin/python tests/smoke_e2e.py`. Kiểm thử tạo lại database riêng `hfregistry_test`, chạy các chu trình Bronze → Gold rồi xóa database test.

## 5. Vận hành bằng dòng lệnh

### Pipeline OMOP dùng cho demo Streamlit

Chạy từ thư mục gốc repo sau khi cài đặt mục 2. Ví dụ dưới đây tạo một database riêng cho CLI trong Compose với tài khoản mặc định `hf`. Chạy `createdb` một lần và thay tên người dùng nếu đã đổi trong `.env`.

```powershell
docker compose exec postgres createdb -U hf hfregistry_cdm_demo
$env:POSTGRES_DB = "hfregistry_cdm_demo"
.\.venv\Scripts\python.exe src\loader\run_sql.py src\sql\init.sql
.\.venv\Scripts\python.exe src\scripts\init_database.py
.\.venv\Scripts\python.exe src\generator\generate.py --cdm --n 1000 --seed 42 --out data\omop_demo
.\.venv\Scripts\python.exe src\loader\load_bronze.py --data data\omop_demo
.\.venv\Scripts\python.exe -c "from hf_omop_demo.bronze_etl import normalize_bronze; print(normalize_bronze())"
.\.venv\Scripts\python.exe src\scripts\run_pipeline.py
```

Trên Linux/macOS, dùng `export POSTGRES_DB=hfregistry_cdm_demo`, `.venv/bin/python` và đường dẫn với dấu `/`. Nếu dùng PostgreSQL ngoài Compose, tạo database trên máy chủ đó và cập nhật kết nối trước khi chạy các lệnh Python.

`run_pipeline.py` chạy hồ sơ dữ liệu, 33 luật SQL, chuẩn hóa đơn vị phục vụ phân tích, IQR, PSI và Isolation Forest. Kết quả và mã lần chạy lưu trong `analytics`; các tệp JSONL và Parquet nằm dưới `outputs/runs/<run_id>/`. Để chạy kiểm tra và Agent stub từ dòng lệnh, thay lệnh cuối bằng:

```powershell
.\.venv\Scripts\python.exe -c "from agent.cdm_stub import run_demo_check; from hf_omop_demo.db import get_engine; from hf_omop_demo.pipeline import run_pipeline; run_demo_check(get_engine(), run_pipeline, report=print)"
```

Mở Streamlit từ cùng terminal để xem và duyệt đề xuất trên database này. Phát hành Gold bằng nút **Duyệt lên Gold**. Khi làm xong, xóa biến ghi đè bằng `Remove-Item Env:POSTGRES_DB` trên PowerShell hoặc `unset POSTGRES_DB` trên Bash.

### Kiểm tra trực tiếp dữ liệu OMOP đã nạp

Bốn bảng đầu vào là `cdm.person`, `cdm.condition_occurrence`, `cdm.measurement` và `cdm.drug_exposure`. Nếu dùng dữ liệu đã ETL, trỏ kết nối đến database đó rồi chạy `src/scripts/load_configuration.py`, `src/scripts/validate_schema.py` và `src/scripts/run_pipeline.py`.

Để tạo nhanh dữ liệu OMOP giả lập trong database test riêng, chạy `src/scripts/seed_demo.py` với `ALLOW_DEMO_RESET=true` trước khi chạy pipeline. Script seed thay dữ liệu trong bốn bảng CDM, cấu hình kiểm tra và lịch sử chạy của database đích. Xóa biến `ALLOW_DEMO_RESET` sau bước seed. Xem [luồng xử lý OMOP](docs/PIPELINE_OVERVIEW.md) và [danh mục luật](docs/SQL_RULES.md).

### CLI cho benchmark Bronze → Gold theo lượt khám

Các lệnh này dùng schema `silver`, `dq`, `proposals` và Agent `src/agent/agent_stub.py`. Dùng database demo riêng cho luồng benchmark.

```powershell
python src\generator\generate.py --n 100000 --seed 42 --out data\n100k
python src\loader\load_bronze.py --data data\n100k
python src\loader\run_sql.py src\sql\10_silver_omop.sql
python src\loader\run_sql.py src\rules\20_dq_rules.sql
python src\ml\isolation_forest.py --contamination 0.012
python src\loader\run_sql.py src\sql\30_error_groups.sql
python src\agent\agent_stub.py
python src\execution\executor.py --auto                 # áp dụng các đề xuất tự động
python src\execution\executor.py --approve-suggested    # mô phỏng người duyệt chấp nhận đề xuất có mẫu sửa
python src\evaluation\evaluate.py --label demo          # Precision / Recall phát hiện
python src\evaluation\evaluate_corrections.py --label demo   # độ chính xác sửa lỗi
```
Benchmark đầy đủ (ghi đè dữ liệu hiện có):
```powershell
python src\benchmark\run_benchmark.py --n 100000 --label n100k
python src\benchmark\run_benchmark.py --n 1000000 --label n1m
```
Kết quả lưu ở các bảng `eval.detection_results`, `eval.correction_results`, `eval.benchmark_stages`. Các log benchmark 100K và 1M đã nộp nằm trong `logs/`; log sinh thêm được Git bỏ qua.

## 6. Kiến trúc tóm tắt

Demo Streamlit đi qua Bronze, bốn bảng OMOP trong `cdm` (Silver), luật SQL và ML, Agent stub và phê duyệt. Các bản ghi đủ điều kiện được phát hành thủ công vào `gold.omop_*`.

Luồng benchmark theo lượt khám dùng các thành phần sau:
- **Bronze** (schema `bronze`): dữ liệu thô nguyên bản của 3 bệnh viện (CSV, CSV, JSON lines)
- **Silver** (schema `silver`, `vocab`): OMOP CDM rút gọn (person, visit_occurrence, condition_occurrence,
  measurement, observation, death, care_site), giữ giá trị gốc trong cột `*_source_value`
- **Phát hiện** (schema `dq`): 7 luật SQL + Isolation Forest (chỉ chạy trên bản ghi chưa bị luật gắn cờ),
  gom nhóm lỗi
- **Agent** (schema `proposals`): mỗi nhóm lỗi một đề xuất gồm nguyên nhân, giải thích, mẫu sửa, SQL, độ tin cậy.
  Hiện là Agent giả (quy tắc cố định) với đúng định dạng vào/ra của Agent LLM
- **Thực thi** (`src/execution/executor.py`): chỉ cho UPDATE/DELETE trên schema silver; ghi `audit.change_log`
  (append-only, có trigger chặn sửa/xóa)
- **Gold** (schema `gold`): phát hành theo release; mỗi lần khám có trạng thái clean, corrected hoặc
  accepted_with_flag. Cổng Gold chạy lại luật và Isolation Forest trên Silver. ML chấm các lượt khám
  qua bộ lọc luật; lượt khám thiếu đầu vào ML hợp lệ được giữ ở Silver.

## 7. Chuẩn đầu vào / đầu ra của Agent

Trong demo Streamlit, `src/agent/cdm_stub.py` đọc nhóm lỗi từ `analytics.issue_group` và bằng chứng từ `analytics.issue_detail`. Stub lưu khuyến nghị, SQL xem trước nếu có mẫu, cùng trạng thái rà soát vào `analytics.cdm_proposal`.

Trong luồng benchmark theo lượt khám, `src/agent/agent_stub.py` dùng định dạng sau.

Đầu vào (mỗi nhóm lỗi, từ `dq.error_groups`): group_id, error_type, rule_id, field, hospital, variant,
n_findings, example_record, sample_findings.

Đầu ra (ghi vào `proposals.proposals`): root_cause, explanation, fix_template
(DIVIDE_BY_FACTOR | REINTERPRET_SOURCE_UNIT | DELETE_DUPLICATE | REPLACE_CODE | FLAG_FOR_REVIEW), params,
sql_preview, confidence, risk, needs_human.

Để thay Agent: viết hàm cùng chữ ký `decide(group, valid_icd)` trong `src/agent/agent_stub.py` và giữ nguyên
định dạng trả về.

## 8. Hạn chế đã biết
- Dữ liệu giả lập; kết quả đo là trên dữ liệu tự sinh, không đại diện dữ liệu bệnh viện thật
- "Gửi" dữ liệu hiện thay thế Bronze, chưa nạp cộng dồn theo lô
- Agent là bản giả, chưa gọi LLM
- Chưa có Airflow, kho đối tượng kiểu S3, dbt hay vocabulary OMOP đầy đủ

## 9. Cấu trúc thư mục
| Thư mục | Nội dung |
|---|---|
| `src/apps/` | Giao diện Streamlit, điều hướng, phê duyệt, dashboard và CSS |
| `src/generator/` | Sinh dữ liệu nguồn ba bệnh viện và fixture OMOP |
| `src/loader/`, `src/sql/` | Nạp Bronze, định nghĩa schema và ánh xạ sang Silver/OMOP |
| `src/rules/` | Bộ luật Silver, danh mục 33 luật OMOP, bộ chạy luật và SQL của từng luật |
| `src/ml/` | IQR, PSI và Isolation Forest |
| `src/hf_omop_demo/`, `src/pipeline/` | Điều phối pipeline, chuẩn hóa đặc trưng, gom kết quả và phát hành Gold |
| `src/agent/`, `src/execution/` | Agent stub, xét chính sách và thực thi đề xuất |
| `config/` | Cấu hình dùng chung, gồm mapping phép đo, đơn vị và chính sách Agent |
| `src/benchmark/`, `src/evaluation/`, `tests/` | Benchmark, đánh giá và kiểm thử |
| `docs/` | Tài liệu pipeline, sơ đồ và tài liệu PDF |
