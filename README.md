# Vietnam Heart Failure Registry - Data Quality Agent (prototype)

Hệ thống mô phỏng pipeline kiểm soát chất lượng và hài hòa dữ liệu cho registry suy tim quốc gia
từ nhiều bệnh viện: sinh dữ liệu giả lập, chuẩn hóa sang OMOP rút gọn, phát hiện lỗi bằng luật và
Isolation Forest, Agent đề xuất sửa, người duyệt phê duyệt, phát hành dữ liệu tin cậy lên Gold.

Dữ liệu hoàn toàn giả lập, không chứa thông tin bệnh nhân thật.

## 1. Yêu cầu
- Docker Desktop (hoặc Docker Engine + Compose)
- Python 3.10 trở lên
- Git

## 2. Cài đặt và build
```powershell
git clone https://github.com/nnphu1029/bigdata-hf-dq.git
cd bigdata-hf-dq
copy .env.example .env                 # Linux/macOS: cp .env.example .env
python -m venv .venv
.venv\Scripts\Activate.ps1             # Linux/macOS: source .venv/bin/activate
pip install -r requirements.txt
docker compose up -d                   # dựng PostgreSQL 16, tự tạo các schema
docker compose ps                      # đợi trạng thái healthy
```
Nếu PowerShell chặn chạy script: `Set-ExecutionPolicy -Scope CurrentUser RemoteSigned`.

## 3. Cấu hình
Tệp `.env` (mẫu trong `.env.example`):
| Biến | Mặc định | Ý nghĩa |
|---|---|---|
| POSTGRES_USER / PASSWORD / DB | hf / hf_password / hfregistry | Tài khoản và CSDL |
| POSTGRES_HOST / PORT | localhost / 5432 | Địa chỉ PostgreSQL |

Các tham số nghiệp vụ:
- Ngưỡng khoảng giá trị hợp lệ: bảng `vocab.measurement_map` (cột plausible_min, plausible_max)
- Tỷ lệ lỗi chèn khi sinh dữ liệu: `ERROR_RATES` trong `generator/generate.py` hoặc thanh trượt trên giao diện
- Isolation Forest: tham số `--contamination` (mặc định 0.012)
- Chính sách tự động / người duyệt: hiện đặt trong hàm `decide()` của `agent/agent_stub.py`

## 4. Vận hành bằng giao diện web (khuyến nghị cho demo)
```powershell
streamlit run app\review_app.py
```
Mở http://localhost:8501. Các trang theo thứ tự:
1. **Sinh va gui du lieu**: sinh dữ liệu 3 bệnh viện, quan sát, gửi lên Bronze
2. **Chay pipeline**: Silver, luật, Isolation Forest, gom nhóm, Agent, tự động sửa, đánh giá
3. **review app**: người duyệt xem, sửa, phê duyệt hoặc từ chối từng nhóm đề xuất
4. **Chat luong Gold**: cổng chất lượng Silver -> Gold, phát hành, bảng kết quả đo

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
Kết quả lưu ở các bảng `eval.detection_results`, `eval.correction_results`, `eval.benchmark_stages`.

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
  accepted_with_flag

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
- Re-check chỉ chạy lại luật, chưa chạy lại Isolation Forest
- Chưa có Airflow, kho đối tượng kiểu S3, dbt hay vocabulary OMOP đầy đủ

## 9. Cấu trúc thư mục
generator/ (sinh dữ liệu) | loader/ (nạp, chạy SQL) | sql/ | ml/ | agent/ | execution/ | evaluation/ |
benchmark/ | pipeline/ (Gold, gửi dữ liệu) | app/ (giao diện Streamlit)