# Vietnam Heart Failure Registry — Data Quality Agent

Hệ thống demo kiểm soát chất lượng và hài hòa dữ liệu registry suy tim từ nhiều bệnh viện: nạp dữ liệu nguồn, ánh xạ sang OMOP CDM 5.4 rút gọn, phát hiện lỗi, đề xuất sửa có người duyệt và phát hành dữ liệu đạt điều kiện vào Gold.

README này hướng dẫn **build mã nguồn, triển khai hệ thống, cấu hình, vận hành và sử dụng**. Dữ liệu demo hoàn toàn giả lập; phạm vi CDM gồm bốn bảng `person`, `condition_occurrence`, `measurement` và `drug_exposure`.

## 1. Kiến trúc và các cách chạy

Luồng chính: **CSV/JSONL → Bronze → Harmonization + duyệt ánh xạ → CDM → DQ → duyệt/sửa → chạy lại DQ → Gold**.

- **Harmonization Agent**: lập hồ sơ dữ liệu, chấm điểm ánh xạ bằng heuristic hoặc Decision API, giải bài toán gán Hungarian; có thể gọi LLM cho các cột chưa rõ. Người dùng duyệt ánh xạ và dry-run trước khi nạp CDM.
- **Phát hiện DQ**: 33 luật SQL, chuẩn hóa đơn vị phục vụ phân tích, IQR, PSI và Isolation Forest; lưu kết quả trong schema `analytics`.
- **Correction Agent**: đề xuất sửa, xem trước Before/After, duyệt và áp dụng có sổ cái `analytics.cdm_correction`, hỗ trợ hoàn tác. LLM mặc định chỉ giải thích.
- **Gold Gate**: kiểm tra revision, kết quả DQ mới nhất, lỗi chặn và ngưỡng bệnh nhân sạch trước khi phát hành thủ công vào `gold.omop_*`.
- **Chế độ nhiều bệnh viện**: hàng đợi lô trong database trung tâm, database xử lý riêng từng lô, worker và bộ dữ liệu chung `registry_gold.omop_*`.

| Cách chạy | Thành phần | Phù hợp |
|---|---|---|
| Local | Python/Streamlit trên máy, PostgreSQL qua `docker-compose.yml` hoặc máy chủ riêng | Phát triển, chạy demo từng nguồn |
| Docker trên VM | `docker-compose.cloud.yml`: `app`, `worker`, `postgres` | Triển khai cả hệ thống demo |
| Registry nhiều bệnh viện | Bật `HF_REGISTRY_MODE=1`, chạy worker | Gửi lô A/B/C, duyệt và phát hành Gold chung |

## 2. Yêu cầu và build mã nguồn

- Git; Python **3.10 trở lên** (Dockerfile dùng Python 3.11).
- PostgreSQL **16**. Cài Docker Desktop hoặc Docker Engine và Docker Compose v2 nếu dùng container.
- Kết nối mạng để tải các gói Python và image khi cài/build lần đầu. Demo heuristic không cần API key.
- Chạy các lệnh trong README từ thư mục gốc repository.

### 2.1. Cài đặt trên Windows PowerShell

```powershell
git clone https://github.com/nnphu1029/bigdata-hf-dq.git
cd bigdata-hf-dq
Copy-Item .env.example .env
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m pip install -e .
.\.venv\Scripts\python.exe src\scripts\validate_project.py
```

Nếu đã có `.env`, giữ cấu hình hiện tại. Có thể dùng `py -3.11 -m venv .venv` để chọn Python 3.11.

### 2.2. Cài đặt trên Linux/macOS

```bash
git clone https://github.com/nnphu1029/bigdata-hf-dq.git
cd bigdata-hf-dq
cp .env.example .env
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python -m pip install -e .
.venv/bin/python src/scripts/validate_project.py
```

`requirements.txt` cài cả thư viện lõi và giao diện Streamlit/Plotly; `pip install -e .` build và cài package theo `pyproject.toml` ở chế độ editable. Dự án Python không có bước biên dịch ứng dụng riêng. Kiểm tra tĩnh thành công sẽ in `PROJECT VALIDATION PASSED`.

### 2.3. Đóng gói wheel hoặc build image

Tạo wheel trong `dist/`:

```powershell
.\.venv\Scripts\python.exe -m pip wheel --no-deps --wheel-dir dist .
```

Trên Linux/macOS thay đường dẫn Python bằng `.venv/bin/python`. Wheel chứa các package Python khai báo trong `pyproject.toml`; ứng dụng còn sử dụng SQL, CSV cấu hình và tệp kết quả trong repository. Để chạy demo, dùng checkout cùng bản cài editable hoặc Docker image chứa các tài nguyên này.

Build image từ `Dockerfile`:

```bash
docker build -t hf-dq-vm:local .
```

Image cài dependencies, mã nguồn và cấu hình; chạy bằng user `hf-dq`, nghe cổng `8080`. Lệnh mặc định khởi tạo bảng rồi mở Streamlit. Build image chưa khởi động PostgreSQL; dùng Compose ở mục 3.2 để triển khai đầy đủ.

## 3. Triển khai hệ thống

### 3.1. Local: PostgreSQL container và ứng dụng Python

Sửa `.env` theo mục 4. Để chạy hoàn toàn offline sau cài đặt, đặt `DECISION_BACKEND=heuristic` và `LLM_BACKEND=none`.

```bash
docker compose up -d postgres
docker compose ps
```

Khi PostgreSQL báo `healthy`, chạy trên Windows:

```powershell
.\.venv\Scripts\python.exe src\scripts\init_database.py
.\.venv\Scripts\python.exe -m streamlit run src\apps\review_app.py
```

Hoặc trên Linux/macOS:

```bash
.venv/bin/python src/scripts/init_database.py
.venv/bin/python -m streamlit run src/apps/review_app.py
```

Mở [http://localhost:8501](http://localhost:8501). Compose local chỉ chạy PostgreSQL, gắn cổng vào `127.0.0.1` và lưu database trong volume `pgdata`. Khi tạo volume lần đầu, PostgreSQL chạy `src/sql/init.sql`. Script `init_database.py` tạo đối tượng còn thiếu và kiểm tra schema CDM, không seed hoặc xóa dữ liệu lâm sàng.

Nếu dùng PostgreSQL có sẵn, tạo database demo riêng, cấu hình `POSTGRES_*`, bỏ qua lệnh Compose và chạy lần lượt bằng Python của môi trường ảo:

```bash
python src/loader/run_sql.py src/sql/init.sql
python src/scripts/init_database.py
```

### 3.2. Docker Compose trên VM Linux

Trên VM đã có Docker Engine và Compose v2, clone repository rồi tạo `.env` từ `.env.example`. Đặt `POSTGRES_PASSWORD` riêng trước lần chạy đầu tiên, `DECISION_BACKEND=heuristic`, `LLM_BACKEND=none`; chọn `HF_REGISTRY_MODE=0` cho giao diện mặc định hoặc `1` cho quản trị lô.

```bash
chmod 600 .env
docker compose -f docker-compose.cloud.yml up -d --build --wait
docker compose -f docker-compose.cloud.yml ps
```

Compose này khởi động `postgres`, `app` và `worker`. Ứng dụng/worker kết nối nội bộ tới `postgres:5432`; PostgreSQL không công bố cổng ra máy host. Dữ liệu nằm trong volume `pgdata`, kết quả DQ nằm trong `runoutputs`.

Giao diện mặc định ở `127.0.0.1:8501` của VM. Từ máy cá nhân mở SSH tunnel:

```bash
ssh -N -L 8501:127.0.0.1:8501 user@vm
```

Sau đó truy cập [http://127.0.0.1:8501](http://127.0.0.1:8501). Muốn công bố cổng demo ra ngoài, đặt `HF_WEB_BIND=0.0.0.0`, mở firewall phù hợp và tạo lại `app`. Giao diện có quyền duyệt/phát hành; khi cần kiểm soát truy cập, đặt HTTPS và xác thực phía trước. Chi tiết trong [hướng dẫn triển khai VM](docs/DEPLOY_VM_VI.md).

Nếu dùng tệp môi trường khác, phải truyền cùng tệp cho cả Compose interpolation và runtime:

```bash
HF_ENV_FILE=.env.vm docker compose --env-file .env.vm -f docker-compose.cloud.yml up -d --build --wait
```

## 4. Cấu hình

Ứng dụng đọc `.env` ở gốc repository; biến đã đặt trong môi trường tiến trình được ưu tiên. Không commit `.env` hoặc API key. Khởi động lại tiến trình/container sau khi đổi cấu hình môi trường.

### 4.1. Database và giao diện

| Biến | Giá trị mẫu/mặc định | Ý nghĩa |
|---|---|---|
| `POSTGRES_USER` | `hf` | User PostgreSQL |
| `POSTGRES_PASSWORD` | `hf_password` trong mẫu local | Mật khẩu; thay khi triển khai |
| `POSTGRES_DB` | `hfregistry` | Database chính; database trung tâm trong registry mode |
| `POSTGRES_HOST` | `localhost` trong mẫu | Host khi chạy Python local; cloud Compose dùng `postgres` |
| `POSTGRES_PORT` | `5432` | Cổng kết nối local; cloud Compose dùng cổng nội bộ 5432 |
| `HF_WEB_BIND` / `HF_WEB_PORT` | `127.0.0.1` / `8501` | Địa chỉ/cổng công bố của cloud Compose |
| `HF_REGISTRY_MODE` | `0` trong cloud Compose | `1`: giao diện quản trị lô; thêm vào `.env` khi cần |
| `HF_SUBMISSION_HOSPITAL` | Trống | Cổng gửi lô riêng `A`, `B` hoặc `C` khi chạy local; cloud Compose để trống |

### 4.2. Harmonization và Correction Agent

| Biến | Giá trị trong `.env.example` | Ý nghĩa |
|---|---|---|
| `HARMONIZER_MODE` | `hybrid` | `hybrid`, `decision_only`, `llm_only`, `heuristic` |
| `DECISION_BACKEND` | `heuristic` | System-1: heuristic offline, `liquid_api` hoặc `jev_api` |
| `DECISION_API_URL`, `DECISION_API_KEY`, `DECISION_MODEL` | Trống | Endpoint, khóa và model của Decision API |
| `LLM_BACKEND` | `google_ai_studio` | System-2; đặt `none` để tắt gọi LLM |
| `LLM_MODEL` | `gemini-3.5-flash-lite` | Tên model cấu hình trong repository |
| `GOOGLE_AI_STUDIO_API_KEY` | Trống | Khóa khi dùng backend Google AI Studio |
| `LLM_API_URL`, `LLM_API_KEY` | Trống | Base URL và khóa khi dùng `openai_compatible` |
| `HARMONIZER_CONF_THRESHOLD` | `0.80` | Ngưỡng tin cậy System-1 |
| `HARMONIZER_MARGIN_THRESHOLD` | `0.20` | Chênh lệch tối thiểu giữa hai ứng viên đứng đầu |
| `CORRECTION_ALLOW_LLM_EDITS` | Không bật | `1` cho phép thử nghiệm sinh phép sửa từ LLM |

Các tên model trên là giá trị mẫu của mã nguồn; khi dùng API cần cấu hình endpoint/model được tài khoản của bạn hỗ trợ. Có thể nhập backend và khóa tại phần **Nâng cao: Backend & Model** trong luồng ánh xạ. Chế độ sinh phép sửa bằng LLM chỉ dành cho thử nghiệm dữ liệu giả lập; luồng mặc định dùng bộ sửa tất định và người duyệt.

### 4.3. Luật, đơn vị đo và tham số DQ

- `src/rules/rule_catalog.csv`: danh mục 33 luật, mức nghiêm trọng và bật/tắt; truy vấn trong `src/rules/sql/`. Giao diện **Luật** cho phép cấu hình luật của demo.
- `config/measurement_definitions.csv` và `config/unit_mapping.csv`: định nghĩa phép đo và chuyển đổi đơn vị. `python src/scripts/load_configuration.py` nạp cấu hình ban đầu khi các bảng cấu hình còn trống; script **không ghi đè cấu hình đã có**. Thay đổi cấu hình đang sử dụng cần được rà soát và cập nhật có chủ đích.
- Ngưỡng Gold và cài đặt làm mới được điều chỉnh trên giao diện. Tỷ lệ lỗi giả lập được chọn khi sinh dữ liệu.

Các biến DQ có thể bổ sung vào `.env`; định nghĩa và kiểm tra hợp lệ nằm trong `src/hf_omop_demo/settings.py`:

| Biến | Mặc định |
|---|---|
| `DQ_REFERENCE_START` / `DQ_REFERENCE_END` | `2024-01-01` / `2025-12-31` |
| `DQ_CURRENT_START` / `DQ_CURRENT_END` | `2026-01-01` / `2026-12-31` |
| `DQ_IQR_MULTIPLIER` | `1.5` |
| `DQ_PSI_WARNING_THRESHOLD` / `DQ_PSI_HIGH_THRESHOLD` | `0.10` / `0.25` |
| `DQ_MIN_REFERENCE_GROUP` / `DQ_MIN_CURRENT_GROUP` | `20` / `10` |
| `DQ_IF_CONTAMINATION` / `DQ_IF_MIN_REFERENCE_ROWS` | `0.05` / `30` |
| `DQ_MINIMUM_BIRTH_YEAR` | `1850` |

Chọn cửa sổ phù hợp dữ liệu thực nghiệm; khoảng tham chiếu phải kết thúc trước khoảng hiện tại. Contamination phải thuộc `(0, 0.5]`.

## 5. Hướng dẫn sử dụng

### 5.1. Luồng demo trên Streamlit

1. **Nạp & Harmonize** (`/`): upload một bảng phẳng CSV/JSONL hoặc sinh dữ liệu giả lập; chọn nguồn, lập hồ sơ và suy luận ánh xạ. Xem/chỉnh ánh xạ, chạy **Dry-run** rồi xác nhận nạp CDM.
2. **Dashboard** (`/dashboard`): theo dõi lần chạy DQ, số phát hiện, điểm chất lượng và nhật ký; chọn run cũ để xem lịch sử. DQ được kích hoạt sau bước nạp dữ liệu.
3. **Duyệt & Gold** (`/duyet-va-gold`): xem nhóm đề xuất, đối chiếu Before/After và ghi quyết định. Sau khi áp dụng sửa hoặc hoàn tác, chạy lại DQ trước khi đánh giá Gold.
4. Trong tab **Cổng Gold & Phát hành**, xem điều kiện chặn và ngưỡng, rồi bấm **Phát hành Gold** khi đủ điều kiện. Việc chấp nhận rủi ro không đồng nghĩa lỗi đã được sửa.
5. **Benchmark** (`/benchmark`): xem kết quả đánh giá hiệu năng và độ chính xác đã lưu.

### 5.2. Vận hành bằng CLI

Ví dụ PowerShell sau tạo database demo CLI riêng bằng tài khoản mẫu `hf`. `seed_demo.py` **reset dữ liệu demo trong database đang chọn**; chỉ bật `ALLOW_DEMO_RESET` cho database thử nghiệm này.

```powershell
docker compose exec postgres createdb -U hf hfregistry_cdm_demo
$env:POSTGRES_DB = 'hfregistry_cdm_demo'
.\.venv\Scripts\python.exe src\loader\run_sql.py src\sql\init.sql
.\.venv\Scripts\python.exe src\scripts\init_database.py
$env:ALLOW_DEMO_RESET = 'true'
.\.venv\Scripts\python.exe src\scripts\seed_demo.py
Remove-Item Env:ALLOW_DEMO_RESET
.\.venv\Scripts\python.exe src\scripts\run_pipeline.py
```

Trên Linux/macOS dùng `.venv/bin/python`, dấu `/`, `export POSTGRES_DB=hfregistry_cdm_demo`, `export ALLOW_DEMO_RESET=true` và `unset ALLOW_DEMO_RESET` tương ứng. Nếu tài khoản/database khác mẫu, thay tham số `createdb` cho phù hợp.

Để chạy DQ cùng bước sinh đề xuất Correction Agent:

```powershell
.\.venv\Scripts\python.exe -c "from agent.cdm_stub import run_demo_check; from hf_omop_demo.db import get_engine; from hf_omop_demo.pipeline import run_pipeline; run_demo_check(get_engine(), run_pipeline, report=print)"
```

Mở Streamlit từ cùng terminal để duyệt trên database vừa chọn. Khi quay về database trong `.env`, dùng `Remove-Item Env:POSTGRES_DB` (Bash: `unset POSTGRES_DB`) trước khi mở lại ứng dụng.

Với bốn bảng OMOP đã ETL sẵn, trỏ kết nối đến database đó, kiểm tra/nạp cấu hình ban đầu nếu cần rồi chạy:

```bash
python src/scripts/validate_schema.py
python src/scripts/run_pipeline.py
```

Dùng Python trong môi trường ảo. Kết quả lưu trong `analytics.dq_run`, `analytics.issue_detail`, `analytics.issue_group` và `outputs/runs/<run_id>/`, gồm `pipeline_summary.json` hoặc `pipeline_error.json` khi thất bại.

### 5.3. Registry nhiều bệnh viện

Database trung tâm lưu hàng đợi và Gold chung. Worker cần quyền tạo database xử lý riêng từng lô. Với local, mở terminal worker:

```powershell
.\.venv\Scripts\python.exe -m hf_omop_demo.registry_batches
```

Ở terminal khác, bật giao diện quản trị:

```powershell
$env:HF_REGISTRY_MODE = '1'
.\.venv\Scripts\python.exe -m streamlit run src/apps/review_app.py
```

Gửi lô A/B/C → worker chuẩn bị ánh xạ → quản trị viên dry-run và duyệt → worker chạy DQ → duyệt sửa và đưa lô chạy DQ lại → phát hành Gold chung. Cloud Compose đã có worker; chỉ cần đặt `HF_REGISTRY_MODE=1` rồi tạo lại dịch vụ.

Kiểm tra hàng đợi local:

```powershell
.\.venv\Scripts\python.exe -m hf_omop_demo.registry_batches --list --hospital A
```

Gold chung lưu trong `registry_gold.release` và bốn bảng `registry_gold.omop_*`. Danh tính demo giữ theo lô, chưa đối chiếu cùng người qua nhiều bệnh viện. Xem [hướng dẫn nhiều bệnh viện](docs/MULTI_HOSPITAL_GOLD_VI.md) để mở cổng gửi riêng và chạy nhiều worker.

## 6. Vận hành, giám sát và bảo trì

Với cloud Compose:

```bash
docker compose -f docker-compose.cloud.yml ps
docker compose -f docker-compose.cloud.yml logs --tail 100 app worker
docker compose -f docker-compose.cloud.yml exec app python -m hf_omop_demo.registry_batches --list
curl --fail http://127.0.0.1:8501/_stcore/health
```

- **Dừng local**: nhấn `Ctrl+C` tại terminal Streamlit/worker, rồi `docker compose down`.
- **Dừng cloud**: `docker compose -f docker-compose.cloud.yml down`. Lệnh `down` giữ named volume; thêm `-v` sẽ xóa volume dữ liệu.
- **Cập nhật local**: cài lại `requirements.txt` và `pip install -e .`, chạy `validate_project.py`, `init_database.py`, sau đó mở lại ứng dụng.
- **Cập nhật cloud**: sao lưu trước, giữ `.env` và tên project Compose `hf-dq-cloud`, rồi chạy lại `up -d --build --wait`.
- **Sao lưu**: lưu PostgreSQL, `.env` tại nơi bảo mật và tệp kết quả. Với registry mode cần cả database trung tâm và các database từng lô để giữ lịch sử.

Ví dụ sao lưu toàn bộ PostgreSQL cloud vào file bên trong container rồi sao chép ra host:

```bash
docker compose -f docker-compose.cloud.yml exec postgres sh -c 'pg_dumpall -U "$POSTGRES_USER" > /tmp/hf-registry-backup.sql'
docker compose -f docker-compose.cloud.yml cp postgres:/tmp/hf-registry-backup.sql ./hf-registry-backup.sql
```

Khôi phục vào PostgreSQL thử nghiệm riêng trước khi thay hệ thống đang dùng. Với Compose local, bỏ `-f docker-compose.cloud.yml` trong ví dụ.

| Hiện tượng | Cách xử lý |
|---|---|
| Không kết nối được database | Kiểm tra `compose ps`, log `postgres`, `POSTGRES_*` và database đã tạo; chờ trạng thái `healthy` |
| Cổng 5432 đang bận | Đổi `POSTGRES_PORT` trong `.env` rồi tạo lại PostgreSQL local; cloud không công bố cổng này |
| Đổi mật khẩu `.env` nhưng đăng nhập thất bại | Biến khởi tạo PostgreSQL chỉ có tác dụng với volume mới; database có sẵn cần đổi mật khẩu role tương ứng |
| `ModuleNotFoundError` / lỗi import sau cập nhật | Dùng đúng Python của `.venv`, chạy lại `pip install -e .` và mở tiến trình Streamlit mới |
| Lỗi API hoặc thiếu key | Chọn `DECISION_BACKEND=heuristic`, `LLM_BACKEND=none` để chạy offline; kiểm tra backend/model khi bật API |
| Gold bị chặn sau khi sửa | Chạy lại DQ trên revision hiện tại, kiểm tra lỗi chặn và ngưỡng trong tab Gold |
| Lô chờ không tiến triển | Kiểm tra worker, quyền tạo database và bước duyệt ánh xạ đang chờ |

## 7. Kiểm tra và benchmark

Trên Windows, dùng Python đã cài dependencies:

```powershell
.\.venv\Scripts\python.exe src\scripts\validate_project.py
.\.venv\Scripts\python.exe -m unittest discover -s tests -p test_core.py
.\.venv\Scripts\python.exe -m unittest discover -s tests -p test_harmonizer.py
```

Kiểm tra toàn bộ bằng pytest (cài riêng vì không nằm trong `requirements.txt`):

```powershell
.\.venv\Scripts\python.exe -m pip install pytest
.\.venv\Scripts\python.exe -m pytest -q
```

Các kiểm tra tích hợp cần PostgreSQL và có thể tạo/xóa database thử nghiệm hoặc sửa fixture. Chạy trên máy chủ/database demo riêng. Kiểm tra luồng registry riêng: `python tests/registry_batches_e2e.py`. Trên Linux/macOS thay executable bằng `.venv/bin/python`.

Benchmark ánh xạ offline, không cần gọi LLM:

```powershell
.\.venv\Scripts\python.exe src\benchmark\harmonization\eval_harmonizer.py --modes heuristic --n 1000
```

Xem [thiết kế và kết quả benchmark](docs/benchmarks/README.md) để chạy scalability, Correction Agent và Bronze → Gold. Kết quả chính nằm trong `outputs/runs/`, smoke test nhỏ trong `outputs/smoke/`. N của scalability là dòng Bronze; N của Correction benchmark là tổng dòng CDM, cần phân biệt khi so sánh.

## 8. Cấu trúc mã nguồn và tài liệu

| Đường dẫn | Nội dung |
|---|---|
| `src/apps/` | Giao diện Streamlit, các trang và thành phần UI |
| `src/agent/harmonizer/` | Profiler, backend, solver, compiler và điều phối ánh xạ |
| `src/agent/correction/`, `src/agent/cdm_stub.py` | Đề xuất, giải thích, preview, áp dụng và hoàn tác sửa |
| `src/hf_omop_demo/` | Pipeline DQ, Gold Gate, registry worker và backend UI |
| `src/rules/`, `src/ml/` | Luật SQL và mô hình thống kê/ML |
| `src/generator/`, `src/loader/`, `src/sql/` | Sinh dữ liệu, nạp SQL và schema |
| `src/scripts/`, `src/benchmark/`, `tests/` | CLI, benchmark và kiểm thử |
| `config/` | Định nghĩa phép đo và ánh xạ đơn vị |
| `docs/`, `outputs/`, `logs/` | Tài liệu, kết quả chạy và log |

Tài liệu liên quan:

- [Mục lục tài liệu](docs/README.md), [luồng pipeline OMOP](docs/PIPELINE_OVERVIEW.md) và [33 luật SQL](docs/SQL_RULES.md).
- [Thiết kế Harmonization Agent](docs/HARMONIZATION_AGENT_DESIGN_VI.md).
- [Correction Agent](docs/CORRECTION_AGENT_VI.md) và [cơ chế an toàn khi sửa/hoàn tác](docs/CORRECTION_HARDENING_VI.md).
- [Bộ 7 sơ đồ thiết kế phần mềm](docs/SOFTWARE_ENGINEERING_DIAGRAMS_VI.md) và [pipeline PDF](docs/pipeline.pdf).
- [Mức sẵn sàng production](docs/PRODUCTION_READINESS.md).

## 9. Phạm vi và hạn chế

Đây là bản demo trên dữ liệu giả lập, chưa thay thế thẩm định lâm sàng. Phạm vi gồm bốn bảng OMOP CDM 5.4, chưa nạp đầy đủ OHDSI Standardized Vocabularies. Chưa tích hợp SSO/phân quyền, Airflow hoặc incremental batching cho production. Các cổng theo bệnh viện giới hạn phạm vi hiển thị của tiến trình; triển khai thực tế cần cơ chế xác thực và định tuyến riêng.
