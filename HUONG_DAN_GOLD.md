# MedHarmoniQ – Sửa dữ liệu và phát hành Gold

## Chạy trên Windows

Mở Docker Desktop. Nếu đang cập nhật, chờ các tác vụ cũ hoàn tất và giữ lại tệp `.env.demo` của dự án `medharmoniq-demo`. Tránh chạy đồng thời hai bản trên cùng cổng. Lệnh `down -v` xóa các volume của dự án, bao gồm dữ liệu PostgreSQL.

Nếu tải mã nguồn từ GitHub, giải nén trước. Mở thư mục có cả `Start-MedHarmoniQ.ps1` và `docker-compose.cloud.yml`, nhập `pwsh` vào thanh địa chỉ File Explorer rồi nhấn Enter. Cũng có thể mở PowerShell trực tiếp tại thư mục này.

```powershell
.\Start-MedHarmoniQ.ps1
```

Script ưu tiên `.env.demo` trong thư mục hiện tại. Nếu thiếu, script tìm cấu hình cũ trong các thư mục demo đã biết ở Documents. Trên máy mới chưa có volume, script tạo mật khẩu ngẫu nhiên và mặc định tắt LLM. Khi có volume nhưng thiếu cấu hình phù hợp, hãy khôi phục đúng `.env.demo` đã dùng để tạo database. Không chia sẻ mật khẩu hoặc đưa tệp này lên GitHub.

Script chạy lần lượt `scripts.check_gold_review`, `scripts.check_source_review` và `scripts.check_manual_review` trước khi khởi động ứng dụng. Các kiểm thử cần quyền tạo và xóa cơ sở dữ liệu tạm. Khi hoàn tất, trình duyệt mở địa chỉ ứng dụng, mặc định là <http://localhost:8501>.

### Khi khởi động gặp lỗi

- Nếu PowerShell báo không tìm thấy script, kiểm tra thư mục hiện tại bằng `Get-Location` và `Test-Path .\Start-MedHarmoniQ.ps1`.
- Nếu Windows chặn tệp tải về, chỉ sau khi kiểm tra nguồn và nội dung script, chạy `Unblock-File -LiteralPath .\Start-MedHarmoniQ.ps1` rồi thử lại.
- Nếu gặp `No module named scripts.check_...`, kiểm tra thư mục `src/scripts` có đủ ba tệp kiểm thử và tải lại toàn bộ mã nguồn cùng nhánh.
- Để kiểm tra dịch vụ và xem nhật ký trên máy đã có `.env.demo`, chạy các lệnh dưới đây trong PowerShell.

```powershell
$env:HF_ENV_FILE = ".env.demo"
docker compose --env-file .env.demo -p medharmoniq-demo -f docker-compose.cloud.yml ps
docker compose --env-file .env.demo -p medharmoniq-demo -f docker-compose.cloud.yml logs --tail 100 app worker postgres
```

## Sử dụng năm trang chức năng

1. **Nạp & Harmonize**. Chọn ＋ Lô mới ở thanh bên, chọn bệnh viện rồi tải tệp hoặc sinh dữ liệu. Để tái hiện thử nghiệm UI, chọn VN hoặc EU SI, 1.000 dòng, seed 42, giữ tỷ lệ lỗi mặc định. Mở Nâng cao để điều chỉnh từng loại hoặc Bỏ chọn tất cả để tạo lô sạch.
2. Nhấn Tiếp theo, nạp Bronze và chờ worker. Xem Profile, sang Mapping Agent. Worker tạo ánh xạ heuristic ban đầu. Muốn đổi chế độ, chọn rồi bấm Phân tích & Đề xuất Mapping. Dùng heuristic và LLM none để chạy nội bộ. Dịch vụ bên ngoài cần API hợp lệ và có thể nhận mẫu dữ liệu. Chỉ sử dụng nguồn được phép chia sẻ.
3. Rà soát các cột hoặc dùng khuôn demo với lô giả lập. Xem Dry-run rồi nhập người duyệt và xác nhận nạp. Đổi lô trước khi xác nhận sẽ bỏ bản nháp. Nếu hàng đợi không chuyển, kiểm tra container worker và nhấn Cập nhật trạng thái.
4. **Dashboard**. Xem dữ liệu của lô đang chọn, biểu đồ, luật, lịch sử và bằng chứng. DQ Score là kết quả tại lúc kiểm định. Tỷ lệ đạt Gold có thể tăng sau xác minh. Khi đang xem lịch sử, quay về lượt hiện tại để xem KPI và đi tới bước duyệt.
5. **Duyệt & Gold**. Thực hiện quy trình bên dưới. Dùng một nơi duy nhất để sửa, kiểm định lại và phát hành. Dashboard không có lệnh xóa dữ liệu, thay luật hoặc tạo lượt kiểm tra độc lập.
6. **Benchmark**. Xem tệp kết quả đã lưu. Đây là trang chỉ đọc độc lập với lô, không chạy lại thực nghiệm.
7. **Quản lý lô**. Lọc theo bệnh viện, xem trạng thái và danh sách Gold chung. Chọn lô trên thanh bên, truy cập lại đúng bước của lô hoặc xem biên nhận đã khóa. Các lô cũ được đọc từ cùng registry. Dữ liệu từng chạy ở chế độ một nguồn không tự động nhập vào registry.

### Cấu hình

Dùng HF_REGISTRY_MODE=2 cho giao diện hợp nhất. Chế độ 0 giữ ứng dụng một nguồn. Chế độ 1 giữ màn hình registry cũ. Khi HF_SUBMISSION_HOSPITAL được đặt, ứng dụng giới hạn chức năng theo luồng gửi của bệnh viện. Phân quyền thực tế cần triển khai ở lớp truy cập.

## Ngưỡng và danh sách sửa

**Ngưỡng Gold (%)** nằm phía trên tổng quan lô ở bước duyệt. Nhập số nguyên 1–100 và nhấn Enter. Mặc định là 90%. Giá trị được giữ riêng cho lô trong phiên hiện tại, kể cả khi kiểm định lại. Tải lại trình duyệt có thể mở phiên mới. Khi phát hành, hệ thống lưu ngưỡng vào biên nhận và báo cáo JSON. Đổi ngưỡng không sửa hồ sơ, gỡ cảnh báo hoặc chạy lại DQ. Kiểm tra lại ô xác nhận trước khi phát hành.

Ví dụ với 334 hồ sơ, ngưỡng 90% cần ít nhất 301 hồ sơ, 91% cần 304 và 100% cần 334. Chỉ đưa những hồ sơ đủ điều kiện vào Gold.

**Sửa thủ công** tự loại phép đo đã khớp cả trị số và đơn vị với bản gốc giả lập trước khi chia trang. Cảnh báo IQR hợp lệ vẫn nằm trong Xác minh thống kê. Khi thiếu chứng cứ hoặc không xác định được dòng nguồn, mục đó không được tự điền và không được tính là đã khớp. Tắt tự tra cứu để kiểm tra bằng chứng từ riêng. Khi hết mục trong một nhóm, chuyển sang nhóm khác. Kiểm định lại sau khi hoàn tất sửa.

## Bản gốc trong PostgreSQL

**Lô mới.** Mở Nạp & Harmonize → ＋ Lô mới → Sinh nguồn giả lập. Chọn bệnh viện, cấu trúc, số dòng và seed. Bật tiêm lỗi nếu muốn thực hành sửa. Tệp gửi tới Bronze giữ nguyên. MedHarmoniQ lưu bản trước tiêm và các thông số tạo dữ liệu cùng lúc với thao tác gửi lô. Không cần Excel.

**Lô cũ.** Chọn đúng lô chưa phát hành ở trạng thái Chờ duyệt DQ / Gold, ví dụ lô VN có mã bắt đầu bằng 6b475403. Nhấn Khôi phục bản gốc giả lập một lần. MedHarmoniQ đối chiếu toàn bộ tệp trước khi lưu, không thay đổi lịch sử hoặc kích hoạt DQ. Nếu khác phiên bản bộ sinh hoặc nội dung không khớp, dùng chứng từ riêng. Lô đã phát hành giữ nguyên. Tệp do người dùng tải lên không được tự nhận diện là dữ liệu mô phỏng.

**Ánh xạ.** Kiểm tra đúng cột ID, ngày, chỉ số và đơn vị. Với tên cột lạ hoặc rút gọn, có thể chọn Dùng khuôn cột và đơn vị của bộ sinh cho lượt demo, sau đó chạy thử và xác nhận. Tùy chọn này dùng cấu trúc đã biết của mẫu. Không bật khi đánh giá khả năng ánh xạ của Agent.

**Đối chiếu.** Sau khi xử lý đề xuất Agent, chọn Sửa thủ công. Công tắc Tự tra cứu bản gốc từ PostgreSQL mặc định bật ở lô đã có bản gốc. Chọn loại lỗi và xem trước từng mục. Kiểm tra và bấm Xác nhận và lưu phép đo. Không có thay đổi nếu chưa bấm. Hết nhóm thì đổi loại lỗi. Chỉ sửa khi giá trị khác bản gốc, không thay đổi giá trị đúng vì bị đánh dấu IQR. Tắt công tắc để nhập tay hoặc dùng CSV riêng.

**Xác minh.** Xem cột Trước tiêm lỗi và So với bản gốc trong bảng xem trước. Nếu có khác biệt, đối chiếu lại và xử lý trước khi xác nhận. Không xác minh hàng loạt các mục chưa đủ căn cứ. MedHarmoniQ không tự xác minh. Sau khi sửa xong, kiểm định lại trước khi xác minh.

**Thực nghiệm.** Chứng từ giả lập chỉ dùng để minh họa hoặc kiểm thử có giám sát. Không dùng kết quả dựa trên đáp án gốc làm điểm sửa lỗi độc lập. Không đưa kho demo_reference vào chương trình đo E1–E8.

## Một lô, một người duyệt, một công việc tại mỗi thời điểm

Chọn lô đã kiểm định. Tên người duyệt dùng cho duyệt đề xuất, sửa, xác minh và hoàn tác. Tên do người dùng nhập, không phải cơ chế xác thực danh tính. Không đưa tên bệnh nhân hoặc thông tin định danh vào lý do và mã chứng từ.

| Mục công việc | Thao tác |
|---|---|
| Đề xuất của Agent | Xem phương án trước/sau. Duyệt thực thi hoặc từ chối. Chọn phương án đã áp dụng để hoàn tác trong cùng lần kiểm định. Các cảnh báo cấp lô như PSI cần rà soát riêng. |
| Sửa thủ công | Có chứng từ cho thấy kết quả bị thiếu, sai trị số hoặc sai nhãn đơn vị. Sửa một trường trên một phép đo mỗi lần. |
| Xác minh thống kê | Số đo bất thường nhưng đúng. Xác minh hoặc thu hồi, không ghi trị số mới. Chỉ dùng sau lần kiểm định cuối. |
| Lịch sử sửa thủ công | Tra cứu trước/sau, người sửa, căn cứ và hoàn tác khi chưa phát hành. |
| Lịch sử xác minh | Tra cứu quyết định theo hồ sơ, người duyệt hoặc lần kiểm định. Muốn thu hồi, dùng Xác minh thống kê → Đã xác minh. |

### Sửa một phép đo

1. Xử lý đề xuất của Agent trước. Những phép đo có phương án tự động đang chờ, kể cả dòng cần giữ khi xóa trùng, được tách khỏi danh sách sửa thủ công.
2. Chọn Sửa thủ công. Chọn loại lỗi, mã hồ sơ (0 nghĩa là tất cả), rồi chọn phép đo. Nếu cùng phép đo có nhiều cảnh báo, ưu tiên đơn vị, kết quả thiếu, ngoài khoảng ghi nhận, sau đó mới đến ngoại lệ thống kê. Sau mỗi lần sửa, phép đo được ẩn đến lần kiểm định tiếp theo.
3. Đọc dòng Bronze (đầu vào), giá trị OMOP (đã chuẩn hóa), đơn vị và ngày. Không có nguồn duy nhất thì cần xử lý tại nguồn. Khớp với tệp nhập không chứng minh trị số gốc đúng.
4. Chỉ dùng chứng từ độc lập để nhập trị số theo đúng đơn vị hiện tại. Dấu phẩy hoặc chấm là dấu thập phân, không dùng dấu phân tách hàng nghìn. Sửa nhãn đơn vị chỉ thay nhãn, không quy đổi số. Nếu cả số và đơn vị sai, kiểm tra lại nguồn và ánh xạ. Không sửa trị số chỉ để đưa nó về khoảng tham chiếu.
5. Kiểm tra bảng trước/sau, nhập mã chứng từ tối thiểu 3 ký tự, lý do tối thiểu 8 ký tự, đánh dấu xác nhận và bấm Lưu một thay đổi. Có thể sửa tiếp các phép đo khác trước khi kiểm định lại.
6. Nếu cần hoàn tác, chọn Lịch sử sửa thủ công, chọn lần sửa, nhập căn cứ rồi bấm Hoàn tác. Bản ghi đã thay đổi hoặc có lần sửa mới hơn còn hiệu lực sẽ bị chặn.
7. Nhấn Đưa lô vào hàng đợi kiểm tra lại rồi Cập nhật trạng thái. Sửa hoặc hoàn tác khiến kết quả cũ hết hiệu lực. Không kiểm định lại sau mỗi lần xác minh. Xác minh cũ vẫn nằm trong lịch sử nhưng không chuyển sang lượt mới.
8. Xác minh thống kê cho phép chọn cùng quy tắc IQR, tối đa 50 cảnh báo/lượt. Với bất thường theo năm, xem từng hồ sơ. Nếu bảng ghi Đã sửa có chứng từ, cần đọc lại căn cứ trước khi xác nhận. Khi thiếu căn cứ hãy để chờ.
9. Chỉ phát hành Gold khi đạt ngưỡng và có kết quả hợp lệ. Không hạ ngưỡng để vượt kiểm soát. Sau phát hành, lịch sử vẫn tra cứu được nhưng không sửa trong lô đó nữa.

## Sử dụng màn hình quản lý lô

1. Nếu chưa có lô, chọn ＋ Lô mới. Khi có lô, chọn bệnh viện và lô đang làm. Màn hình kiểm tra trạng thái mỗi 4 giây khi đang đợi worker.
2. Xem trước ánh xạ. Mỗi lần sửa bảng ánh xạ cần xem trước lại. Nhập tên người duyệt ánh xạ và xác nhận nạp.
3. Nhập tên Người duyệt cho lô. Xử lý các đề xuất có phương án. Nếu chưa có căn cứ thì dừng hoặc từ chối. Không duyệt chỉ để tăng tỷ lệ. Khi không còn phương án chờ, chuyển sang sửa thủ công. Kiểm định lại sau thay đổi. Lượt mới có thể phát sinh nhóm đề xuất mới.
4. Dùng Chi tiết hồ sơ bị giữ lại để xem số người theo quy tắc. Ưu tiên cột Chỉ còn 1 cảnh báo khi có căn cứ. Tổng số theo nhóm có thể lớn hơn số hồ sơ bị giữ lại. Các lượt kiểm định cũ có thể thiếu số liệu tại thời điểm kiểm định.
5. Chỉ xác minh khi không còn sửa dữ liệu. Nếu đã đạt ngưỡng đã chọn, xem lại số được phát hành và giữ lại. Kiểm tra tên người duyệt, đánh dấu xác nhận và phát hành. Lô đã phát hành được khóa. Tải báo cáo JSON ở phần tổng quan để giữ số liệu đã tổng hợp.

### CSV đối chiếu riêng

Trong Sửa thủ công, tắt Tự tra cứu bản gốc từ PostgreSQL nếu đang bật. Mở Đối chiếu bằng CSV riêng và tải mẫu cột. Chọn phép đo để đọc thông tin nguồn. Giữ nguyên thứ tự cột, dùng CSV UTF-8 phân cách bằng dấu phẩy, tối đa 2 MB, một lô mỗi file. Ví dụ cấu trúc bên dưới dùng mã lô minh họa.

```csv
batch_id,source_id,date,measurement,old_value,unit,new_value,reference,reason
THAY-MA-LO,A-0000018,2026-04-02,NT-proBNP,MISSING,ng/L,2439,DEMO-A-0000018,Đối chiếu với mẫu trước tiêm lỗi
```

- batch_id là mã lô đầy đủ hiển thị dưới trạng thái. source_id là mã dòng nguồn. Ngày dùng YYYY-MM-DD. measurement là tên chỉ số trên giao diện.
- old_value là trị số hiện tại hoặc MISSING nếu thiếu. unit là đơn vị hiện tại. Nếu sửa nhãn đơn vị, ghi nhãn mới vào new_value và giữ nguyên trị số. Nếu sửa trị số, new_value là số mới cùng đơn vị.
- reference dài 3–100 ký tự. reason dài 8–400 ký tự. Không nhập dữ liệu nhận dạng bệnh nhân. Giữ tệp chứng từ độc lập, web không lưu bản gốc của tệp tham chiếu riêng.
- Hệ thống kiểm tra trùng dòng, mã lô, ngày, chỉ số và đơn vị. Việc khớp dữ liệu không xác thực nguồn chứng từ. Người duyệt vẫn phải đối chiếu trước khi lưu.
