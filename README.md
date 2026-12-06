# Vietnam Heart Failure Registry — Data Quality Agent

Hệ thống mô phỏng pipeline kiểm soát chất lượng và hài hòa dữ liệu cho registry suy tim quốc gia
từ nhiều bệnh viện: sinh dữ liệu giả lập, chuẩn hóa sang OMOP rút gọn, phát hiện lỗi bằng luật và
Isolation Forest, Agent đề xuất sửa, người duyệt phê duyệt, phát hành dữ liệu tin cậy lên Gold.

Dữ liệu demo hoàn toàn giả lập. Tài liệu thiết kế nằm trong [Tài liệu đặc tả giải pháp.pdf](T%C3%A0i%20li%E1%BB%87u%20%C4%91%E1%BA%B7c%20t%E1%BA%A3%20gi%E1%BA%A3i%20ph%C3%A1p.pdf).

## 1. Yêu cầu
- Docker Desktop (hoặc Docker Engine + Compose)
- Python 3.10 trở lên (Python 3.11 đã dùng để kiểm thử)
- Git

## 2. Chạy bản demo sau khi clone

### Windows PowerShell

Khởi động Docker Desktop, rồi chạy từ terminal:

```powershell
git clone https://github.com/nnphu1029/bigdata-hf-dq.git
cd bigdata-hf-dq
Copy-Item .env.example .env
py -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
docker compose up -d
docker compose ps
```

Nếu máy dùng lệnh `python`, thay `py -m venv .venv` bằng `python -m venv .venv`. Khi PostgreSQL báo `healthy`:

```powershell
.\.venv\Scripts\python.exe -m streamlit run app\review_app.py
```

### Linux/macOS

```bash
git clone https://github.com/nnphu1029/bigdata-hf-dq.git
cd bigdata-hf-dq
cp .env.example .env
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
docker compose up -d
docker compose ps
```

Khi PostgreSQL báo `healthy`:

```bash
.venv/bin/python -m streamlit run app/review_app.py
```

Mở [http://localhost:8501](http://localhost:8501). PostgreSQL tự tạo schema khi khởi tạo volume lần đầu. Nếu cổng 5432 đã được dùng, đổi `POSTGRES_PORT` trong `.env` trước khi chạy Compose. Dùng `docker compose down` để dừng PostgreSQL và giữ volume dữ liệu.

## 3. Cấu hình
Tệp `.env` (mẫu trong `.env.example`):
| Biến | Mặc định | Ý nghĩa |
|---|---|---|
| POSTGRES_USER / PASSWORD / DB | hf / hf_password / hfregistry | Tài khoản và CSDL |
| POSTGRES_HOST / PORT | localhost / 5432 | Địa chỉ PostgreSQL |

Các tham số nghiệp vụ:
- Luật, khoảng hợp lệ và mức nghiêm trọng: `config/rules.json`. Trang **Luật kiểm tra** lưu cấu hình và sinh lại `sql/20_dq_rules.sql`.
- Tỷ lệ lỗi chèn khi sinh dữ liệu: `ERROR_RATES` trong `generator/generate.py` hoặc thanh trượt trên giao diện
- Isolation Forest: tham số `--contamination` (mặc định 0.012)
- Chính sách tự động và người duyệt: `config/agent_policy.json`, chỉnh ở trang **Agent**. Agent stub không cần khóa API.

## 4. Chạy demo trên Streamlit

1. **Sinh và gửi dữ liệu** — dùng 1.000 lượt khám, seed 42. Bấm **Sinh dữ liệu**, xem trước theo bệnh viện, rồi bấm **Gửi và chuẩn hóa**. Gửi lô mới sẽ thay thế Bronze, Silver, phát hiện, đề xuất và Gold của lô trước.
2. **Phát hiện và xử lý lỗi** — bấm **Phát hiện lỗi và tạo đề xuất** để chạy luật, Isolation Forest và Agent stub. Chọn **Áp dụng các đề xuất tự động** hoặc duyệt từng đề xuất.
3. **Kiểm tra và phát hành Gold** — xem trạng thái từng nhóm lượt khám, chỉnh chu kỳ tái kiểm và ngưỡng đủ điều kiện. Mặc định là 5 phút trong phiên Streamlit đang mở và ngưỡng 90%. Khi bấm **Phát hành lên Gold**, hệ thống tái kiểm và xét ngưỡng trong cùng giao dịch ghi Gold.

Trang **Luật kiểm tra** và trang **Agent** nằm ở thanh bên. Luật mới có hiệu lực từ lần kiểm tra tiếp theo. Chính sách Agent mới có hiệu lực từ lần tạo đề xuất tiếp theo, ví dụ sau khi gửi một lô demo mới.

### Kiểm thử sau khi cài

Trên Windows, với PostgreSQL đang chạy:

```powershell
.\.venv\Scripts\python.exe tests\smoke_e2e.py
```

Trên Linux/macOS dùng `.venv/bin/python tests/smoke_e2e.py`. Kiểm thử tạo lại database riêng `hfregistry_test`, chạy các chu trình Bronze → Gold rồi xóa database test.

## 5. Vận hành bằng dòng lệnh
```powershell
python generator\generate.py --n 100000 --seed 42 --out data\n100k
python loader\load_bronze.py --data data\n100k
python loader\run_sql.py sql\10_silver_omop.sql
python loader\run_sql.py sql\20_dq_rules.sql
python ml\isolation_forest.py --contamination 0.012
python loader\run_sql.py sql\30_error_groups.sql
python agent\agent_stub.py
python execution\executor.py --auto                 # áp dụng các đề xuất tự động
python execution\executor.py --approve-suggested    # mô phỏng người duyệt chấp nhận đề xuất có mẫu sửa
python evaluation\evaluate.py --label demo          # Precision / Recall phát hiện
python evaluation\evaluate_corrections.py --label demo   # độ chính xác sửa lỗi
```
Benchmark đầy đủ (ghi đè dữ liệu hiện có):
```powershell
python benchmark\run_benchmark.py --n 100000 --label n100k
python benchmark\run_benchmark.py --n 1000000 --label n1m
```
Kết quả lưu ở các bảng `eval.detection_results`, `eval.correction_results`, `eval.benchmark_stages`. Các log benchmark 100K và 1M đã nộp nằm trong `logs/`; log sinh thêm được Git bỏ qua.

## 6. Kiến trúc tóm tắt
- **Bronze** (schema `bronze`): dữ liệu thô nguyên bản của 3 bệnh viện (CSV, CSV, JSON lines)
- **Silver** (schema `silver`, `vocab`): OMOP CDM rút gọn (person, visit_occurrence, condition_occurrence,
  measurement, observation, death, care_site), giữ giá trị gốc trong cột `*_source_value`
- **Phát hiện** (schema `dq`): 7 luật SQL + Isolation Forest (chỉ chạy trên bản ghi chưa bị luật gắn cờ),
  gom nhóm lỗi
- **Agent** (schema `proposals`): mỗi nhóm lỗi một đề xuất gồm nguyên nhân, giải thích, mẫu sửa, SQL, độ tin cậy.
  Hiện là Agent giả (quy tắc cố định) với đúng định dạng vào/ra của Agent LLM
- **Thực thi** (`execution/executor.py`): chỉ cho UPDATE/DELETE trên schema silver; ghi `audit.change_log`
  (append-only, có trigger chặn sửa/xóa)
- **Gold** (schema `gold`): phát hành theo release; mỗi lần khám có trạng thái clean, corrected hoặc
  accepted_with_flag. Cổng Gold chạy lại luật và Isolation Forest trên Silver. ML chấm các lượt khám
  qua bộ lọc luật; lượt khám thiếu đầu vào ML hợp lệ được giữ ở Silver.

## 7. Chuẩn đầu vào / đầu ra của Agent
Đầu vào (mỗi nhóm lỗi, từ `dq.error_groups`): group_id, error_type, rule_id, field, hospital, variant,
n_findings, example_record, sample_findings.

Đầu ra (ghi vào `proposals.proposals`): root_cause, explanation, fix_template
(DIVIDE_BY_FACTOR | REINTERPRET_SOURCE_UNIT | DELETE_DUPLICATE | REPLACE_CODE | FLAG_FOR_REVIEW), params,
sql_preview, confidence, risk, needs_human.

Để thay Agent: viết hàm cùng chữ ký `decide(group, valid_icd)` trong `agent/agent_stub.py` và giữ nguyên
định dạng trả về.

## 8. Hạn chế đã biết
- Dữ liệu giả lập; kết quả đo là trên dữ liệu tự sinh, không đại diện dữ liệu bệnh viện thật
- "Gửi" dữ liệu hiện thay thế Bronze, chưa nạp cộng dồn theo lô
- Agent là bản giả, chưa gọi LLM
- Chưa có Airflow, kho đối tượng kiểu S3, dbt hay vocabulary OMOP đầy đủ

## 9. Cấu trúc thư mục
generator/ (sinh dữ liệu) | loader/ (nạp, chạy SQL) | sql/ | ml/ | agent/ | execution/ | evaluation/ |
benchmark/ | pipeline/ (Gold, gửi dữ liệu) | app/ (giao diện Streamlit)
