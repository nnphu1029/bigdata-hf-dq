# BÁO CÁO SỬA LỖI MÃ NGUỒN – CORRECTION AGENT (bản hardening)

Nguồn: bản ZIP `bigdata-hf-dq-master.zip` được người dùng tải lên trong cuộc trò chuyện.
Phạm vi: module `src/agent/correction/`, đường đi phê duyệt ở Streamlit,
`src/agent/cdm_stub.py`, ràng buộc xuất Gold và cấu hình gói Python.

## Mức độ xác nhận

- Đây là bản vá **các lỗi và lỗ hổng an toàn đã nhận diện**, không phải bảo đảm tuyệt đối mọi lỗi phần mềm hoặc mọi quyết định lâm sàng đều chính xác.
- Kiểm thử tự động offline đã chạy. Kiểm thử tích hợp **chưa chạy với PostgreSQL 16 và Streamlit thực** trong môi trường tạo bản vá này.
- Tuyệt đối chỉ dùng dữ liệu Synthea / cơ sở dữ liệu demo độc lập trước khi cân nhắc dữ liệu thật.

## 1. Những thay đổi đã thực hiện

| Vấn đề | Trước | Sau / file liên quan |
|---|---|---|
| Xóa bản ghi nghi trùng | Chỉ kiểm tra bản ghi xóa/giữ còn tồn tại | Chỉ đề xuất khi hai dòng **hoàn toàn giống nhau trừ PK**; giữ ảnh chụp đầy đủ của CẢ HAI; kiểm tra lại trong giao dịch dưới khóa dòng, dữ liệu lệch sẽ bị từ chối (`models.py`, `fixers.py`, `executor.py`). |
| Đề xuất xóa cũ thiếu bằng chứng | Có thể xóa mà không có snapshot | Từ chối và yêu cầu chạy lại kiểm định để tạo đề xuất mới. |
| Đánh dấu "xử lý thủ công" khi chưa sửa | `approved` dù không có thay đổi | Đổi thành `accepted_risk` và bắt buộc nhập lý do; không được xem như đã sửa (`cdm_stub.py`, `dq_review.py`). |
| Thao tác không đủ bao phủ nhóm | Nhóm được xem là `applied` | Dùng `applied_partial`, ghi chú rõ cần kiểm định lại, và liên kết sự kiện sửa đến **từng issue_id** (`executor.py`, `dq_review.py`). |
| Gold có thể dùng DQ cũ sau sửa | Nhắc kiểm tra lại bằng session UI | Gold Gate kiểm tra bền vững trong PostgreSQL: mọi `applied_at`/`rolled_back_at` từ sau DQ hoàn thành đều chặn publish (`gold.py`). |
| Gold không xét lỗi cấp hệ thống | Lọc chỉ theo `person_id` | Chặn khi DQ còn `ERROR`/`CRITICAL` không gắn được bệnh nhân. |
| Đề xuất được duyệt ở run cũ | Có thể mang trạng thái sang run mới | Mỗi DQ run tạo đề xuất `pending` mới; không kế thừa phê duyệt cũ (`cdm_stub.py`). |
| Sửa có thao tác mâu thuẫn | Có thể nhiều update cùng ô | Phát hiện và từ chối các thao tác trùng/xung đột hoặc vừa update vừa delete một dòng (`models.py`, `engine.py`, `executor.py`). |
| Giá trị mới sai định dạng | Có thể gửi nguyên sang DB để báo lỗi SQL | Kiểm tra kiểu số hữu hạn, giới hạn số nguyên, ngày, dấu thời gian và chiều dài chuỗi trước khi ghi (`models.py`). |
| AI sinh giá trị bất kỳ | Có thể đề xuất thay dữ liệu lâm sàng khi có API | Mặc định **chỉ giải thích**, không sinh thao tác sửa. Chỉ mở thử nghiệm trong dữ liệu tổng hợp bằng `CORRECTION_ALLOW_LLM_EDITS=1`, mọi thao tác vẫn cần duyệt (`engine.py`). |
| Quy tắc giả định ngày/đơn vị | Một số nguy cơ thấp quá mức | Hạ độ tin cậy, nâng mức rủi ro khi suy luận cận đo, ngày, kết quả từ nguồn và trùng bản ghi (`fixers.py`). |
| Hoàn tác khi đã có sửa mới | Có thể khôi phục ghi đè phiên xử lý sau | Từ chối rollback nếu có sửa mới hơn từ **đề xuất khác** trên cùng bản ghi (`executor.py`). |
| Duyệt hàng loạt | Hiện nút mặc định | Mặc định tắt; chỉ bật khi chủ động đặt `CORRECTION_ALLOW_BULK=1` trong môi trường DEMO (`dq_review.py`). |
| Cài đặt package thiếu module | Thiếu `agent.correction` trong `pyproject.toml` | Đã thêm; kiểm tra gói wheel chứa đủ 7 file `agent/correction/*.py`. |

## 2. Đầu vào / đầu ra sau vá

**Đầu vào:**
- `cdm.person`, `cdm.condition_occurrence`, `cdm.measurement`, `cdm.drug_exposure` trong PostgreSQL.
- `analytics.issue_detail`, `analytics.issue_group` từ DQ.
- Quyết định của bác sĩ/Data Steward qua giao diện Streamlit.

**Đầu ra:**
- Những thay đổi đã duyệt được ghi trong `cdm.*` (giao dịch cơ sở dữ liệu).
- `analytics.cdm_proposal`: trạng thái đề xuất. `status=approved` chỉ sau khi đã thực thi;
  `status=accepted_risk` nghĩa là chấp nhận để nguyên, **không phải đã sửa**.
- `applied_status=applied_partial` biểu thị chỉ một phần vấn đề của nhóm có thay đổi;
  không được tính toàn bộ nhóm đã giải quyết.
- `analytics.cdm_correction`: lịch sử chi tiết trước/sau, có dấu hoàn tác.
- `analytics.cdm_correction_issue`: ánh xạ giữa mỗi lần sửa và các mã `issue_id` được tác động.
- `analytics.cdm_correction_issue_current` (VIEW: bảng nhìn ảo): lịch sử **chưa hoàn tác** để thuận tiện cho báo cáo.
- Chạy DQ mới trước khi Gold cho phép phát hành bản dữ liệu sau sửa.

> **Không được tính** mọi dòng `analytics.cdm_correction_issue_current` là đã hết lỗi.
> Đó là các thao tác sửa đã áp dụng; cần so sánh với lỗi ở DQ run mới.

## 3. Nâng cấp CSDL

Hàm `ensure_correction_tables()` tạo các bảng/view bổ sung, kiểm tra và cập nhật
ràng buộc trạng thái ở `analytics.cdm_proposal`. Tài khoản DB cần quyền DDL
(quyền tạo/sửa cấu trúc bảng). Nên sao lưu database demo trước khi chạy.

Mọi đề xuất xóa trùng được tạo **trước bản vá** đều thiếu ảnh chụp đầy đủ.
Chương trình sẽ từ chối thực hiện. Hãy chạy lại DQ để tạo đề xuất mới.

## 4. Các phép kiểm thử đã chạy

### Offline (đã chạy trong môi trường tạo bản vá)
- Kiểm tra cú pháp toàn bộ mã nguồn Python.
- Toàn bộ `unittest discover` (trừ kiểm thử yêu cầu dịch vụ chưa có trong môi trường).
- Các kiểm thử an toàn mới:
  - Chặn xóa khi dòng cần xóa hoặc dòng giữ lại đã thay đổi.
  - Chỉ đề xuất xóa khi mọi cột lâm sàng và nguồn đều giống.
  - Từ chối xóa thiếu snapshot, xóa bệnh nhân, đề xuất xung đột.
  - Không cho điền NULL vào cột bắt buộc; từ chối số, ngày không hợp lệ.
  - AI không được tạo thao tác sửa nếu chưa bật cấu hình thử nghiệm.
  - Không báo cả nhóm đã sửa khi chỉ sửa một phần.
  - Gold Gate từ chối dữ liệu đã sửa sau lần DQ cuối.
  - Không đánh dấu `approved` cho đề xuất thủ công chưa thực thi.
  - Từ chối rollback khi có thay đổi mới hơn.

### BẮT BUỘC chạy thêm trên máy của nhóm (chưa thể chứng minh ở đây)
- Khởi chạy PostgreSQL 16 trong Docker.
- Tạo **database test riêng**; chạy seed/demo và kiểm định trước.
- Duyệt và áp dụng một `FixOp` update trên đúng bảng; xem `analytics.cdm_correction`.
- Duyệt một đề xuất delete (trong bộ tổng hợp và có snapshot), thử chỉnh dòng trước khi duyệt: phải bị từ chối.
- Áp dụng rồi thử Gold: phải báo chưa đủ điều kiện cho đến khi DQ chạy lại.
- Rollback một đề xuất nhiều cột: dữ liệu phải trở lại y như ban đầu.
- Kiểm tra `analytics.cdm_correction_issue_current` chỉ có các sửa chưa hoàn tác.
- Đo correction accuracy dựa trên Ground Truth; **chưa có số liệu này**.

## 5. Chạy thử trên Windows PowerShell

Tải ZIP bản vá, giải nén vào thư mục mới. Không ghi đè trực tiếp repository
của nhóm trước khi review/merge.

```powershell
# Chạy trong thư mục gốc bigdata-hf-dq-master
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m pip install -e .
.\.venv\Scripts\python.exe -m unittest discover -s tests -p "test_correction*.py" -v
```

Để thử tích hợp trong PostgreSQL **riêng**:

```powershell
# Mở Docker Desktop trước
docker compose up -d postgres

# Tạo DB riêng; nếu đã tồn tại thì dùng tên mới, không drop DB đang dùng
docker compose exec postgres createdb -U hf hfregistry_correction_test
$env:POSTGRES_DB = "hfregistry_correction_test"

.\.venv\Scripts\python.exe src\scripts\init_database.py

# CẢNH BÁO: seed.py TRUNCATE 4 bảng cdm.* trong DB được trỏ đến.
# Chỉ chạy khi biến POSTGRES_DB vẫn là hfregistry_correction_test.
$env:ALLOW_DEMO_RESET = "true"
.\.venv\Scripts\python.exe -m generator.seed
Remove-Item Env:ALLOW_DEMO_RESET

.\.venv\Scripts\python.exe -m unittest discover -s tests -p "test_correction_agent.py" -v
```

Chạy giao diện:
```powershell
.\.venv\Scripts\python.exe -m streamlit run src\apps\review_app.py
```

Lưu ý `test_correction_agent.py` có vòng test thực sự sửa và hoàn tác.
Chỉ chạy với DB test biệt lập, không dùng trên dữ liệu nhóm đang triển khai.

## 6. Giới hạn chưa được giải quyết

1. Chưa có kiểm thử tích hợp PostgreSQL thực và Streamlit UI trong môi trường tạo bản vá.
2. Chưa thể bảo đảm mọi đề xuất AI/heuristic đều đúng về lâm sàng; chỉ chặn những sai phạm xác định được và yêu cầu con người phê duyệt.
3. Việc sửa những quan hệ nhiều bảng và đối sánh bệnh nhân trùng giữa bệnh viện cần quy trình riêng.
4. Chưa đo được correction accuracy trên dataset Synthea 500/1000/3000.
5. Chưa chứng minh thời gian/bộ nhớ khi sửa trên 100K–10M bản ghi.
6. Mọi ứng dụng y tế thực tế cần thêm xác thực người dùng, phân quyền và chính sách bảo mật.

**Đánh giá:** mã nguồn đã được gia cố để giảm các lỗi đã phát hiện, nhưng
chưa thể tuyên bố sẵn sàng đưa vào sử dụng lâm sàng hoặc rằng mọi lỗi đều được sửa.
