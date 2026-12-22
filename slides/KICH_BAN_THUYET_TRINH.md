# MedHarmoniQ, kịch bản thuyết trình nhóm 7

**Thời lượng dự kiến 12:15**, gồm 2 phút 30 giây demo, chưa tính hỏi đáp. Chưa bấm giờ diễn tập.

Bài chính kết thúc ở trang 24. Hai trang phụ lục 25 và 26 chỉ dùng khi có câu hỏi. Trên HTML, dùng phím mũi tên để đi tuần tự qua từng bước hiệu ứng ở slide 6 và từng phần phóng to ở slide 9, 10 và 11 (giữ Shift + mũi tên để nhảy qua nhanh). Nhấn Esc để thu về toàn cảnh, N để xem ghi chú, F để toàn màn hình.

| Người trình bày | Nội dung | Slide | Thời gian | Thời lượng |
|---|---|---:|---:|---:|
| Nguyễn Ngọc Phú | Hợp chuẩn, Related Work và giải pháp | 1–7 | 00:00 đến 02:30 | 02:30 |
| Đỗ Hoàng Đạt | Đặc tả và kiến trúc | 8–11 | 02:30 đến 04:25 | 01:55 |
| Đỗ Minh Nhật | Bốn RQ và kết quả thực nghiệm | 12–19 | 04:25 đến 08:55 | 04:30 |
| Ngô Phú Quang Dương | Thảo luận và kết luận | 20–21 | 08:55 đến 09:35 | 00:40 |
| Trần Gia Hoàng Nam | Demo đơn viện | 22–23 | 09:35 đến 12:10 | 02:35 |
| Nguyễn Ngọc Phú | Mời hỏi đáp | 24 | 12:10 đến 12:15 | 00:05 |

## Lời dẫn

### 01. MedHarmoniQ (00:00)

Em xin chào quý thầy cô và các bạn. Nhóm 7 giới thiệu MedHarmoniQ, hệ thống tác tử hài hòa lược đồ và kiểm soát chất lượng dữ liệu cho Sổ bộ Suy tim Quốc gia. Nhóm minh họa cách đưa dữ liệu bệnh viện về lược đồ chung trên dữ liệu giả lập và đo hiệu năng ở từng công đoạn.

### 02. Nội dung tổng quát (00:15)

Từ hai nút thắt là xác nhận ngữ nghĩa khi chuẩn hóa lược đồ và kiểm soát lỗi qua nhiều công đoạn, nhóm đặt bốn câu hỏi về chất lượng, hiệu năng và truy vết, rồi trình bày kiến trúc, thực nghiệm và giới hạn. Cuối cùng, Nam minh họa một lần duyệt trên Streamlit.

### 03. Giới thiệu vấn đề (00:25)

Trong công cuộc chuyển đổi số y tế, các bệnh viện phải đưa dữ liệu từ hệ thống nội bộ về chuẩn sổ bộ quốc gia. Nhưng một kết quả vắng mặt trong sổ bộ có thể do viện chưa gửi, do ghép nhầm cột hay do bị loại ở bước kiểm định. Phần này làm rõ hai nút thắt cốt lõi dẫn tới thiết kế của nhóm.

### 04. Cán bộ chuyển đổi số & Bài toán Hợp chuẩn (00:30)

Trong chuyển đổi số y tế, cán bộ chuyển đổi số phải gom dữ liệu từ cơ sở dữ liệu riêng của từng bệnh viện về một quy chuẩn chung quốc gia; trong đồ án này nhóm dùng OMOP CDM, một chuẩn bảng dữ liệu y tế quốc tế, làm lược đồ đích. Như minh họa bên trái, tệp nguồn các viện gửi về lệch nhau ngay từ gốc: cùng chỉ số huyết áp tâm thu nhưng nơi đặt ha_tt, nơi đặt SBP; ngược lại ha_tt và ha_ttr rất giống tên nhưng là tâm thu và tâm trương dễ đảo ngược; xét nghiệm thận creatinine nơi ghi mg/dL, nơi ghi µmol/L chênh gần 88 lần, lại lẫn chữ ERR, thiếu dòng, trùng dòng và mã bệnh nhân cục bộ. Nếu gộp sai một cột hay một đơn vị sẽ làm mất cả nhóm xét nghiệm hoặc sai đánh giá bệnh. Đồ án xử lý chuẩn hóa theo từng lô bệnh viện, chưa giải bài toán nhận diện một người khám ở nhiều viện.

*Nguồn đối chiếu*  MedHarmoniQ, báo cáo v2, Hình 1 và mục II

### 05. Hai nút thắt cốt lõi & Áp lực vận hành (01:00)

Trước hiện trạng đó, vì sao cách làm cũ thất bại? Có hai nút thắt cốt lõi và một áp lực vận hành. Nút thắt thứ nhất: chỉ ghép cột tự động theo tên sẽ bỏ sót hoặc đảo nghĩa khi bệnh viện đổi quy ước đặt tên, nên cần người có chuyên môn y tế hoặc dữ liệu xác nhận ngữ nghĩa lược đồ (schema) giữa các bộ dữ liệu khác nhau. Nút thắt thứ hai: lỗi không chỉ nằm ở tệp gốc mà sinh thêm dọc đường xử lý, từ mất cột hay lệch đơn vị khi chuyển đổi, xóa nhầm ca suy tim nặng ở bước lọc ngoại lệ, đến việc bản sửa duyệt trễ ghi đè dữ liệu mới bệnh viện vừa bổ sung. Thứ ba, ở quy mô hàng triệu dòng với nhiều phiên bản tệp nguồn cập nhật liên tục, rà tay là bất khả thi và khi xảy ra sự cố phải lần ngược chính xác tới đúng phiên bản nguồn gây lỗi.

*Nguồn đối chiếu*  MedHarmoniQ, báo cáo v2, mục I, II và IV

### 06. Cơ sở lựa chọn & Hướng tiếp cận liên quan (01:35)

Trước khi vào giải pháp, nhóm chốt ba lựa chọn nền tảng so với các hướng cùng họ. Bước 1 nêu ba vấn đề cần giải; bước 2 đưa ra các phương án cùng họ và điểm yếu; bước 3 chốt ba lựa chọn OMOP CDM 5.4, kiến trúc Medallion và System-1 leo thang có con người trong vòng lặp (HITL).

*Nguồn đối chiếu*  MedHarmoniQ, báo cáo v2, mục III (OMOP CDM 5.4, Medallion, Valentine/COMA)

### 07. Giải pháp đề xuất: MedHarmoniQ (02:05)

Trên ba nền tảng đó, MedHarmoniQ mang lại ba đóng góp cốt lõi. Thứ nhất, tác tử hài hòa chuẩn hóa lược đồ đa nguồn và đẩy cột mơ hồ cho LLM tùy chọn cùng chuyên gia chốt ngữ nghĩa ở HITL 1. Thứ hai, kiểm định đa tầng và tác tử hiệu chỉnh tạo đề xuất sửa kèm bằng chứng, chống ghi đè để chuyên gia duyệt ở HITL 2. Thứ ba, cơ chế phát hành bền vững tự khóa cổng Gold và buộc chạy lại DQ khi có bất kỳ thay đổi hay hoàn tác nào, đồng thời lưu sổ cái và vết phiên bản để truy ngược đúng tệp nguồn khi có sự cố. Mời Đạt trình bày kiến trúc chi tiết của hệ thống.

*Nguồn đối chiếu*  Quy trình MedHarmoniQ · Nhóm 7

### 08. Đặc tả phần mềm & Kiến trúc MedHarmoniQ (02:30)

Em là Đỗ Hoàng Đạt. Em sẽ trình bày kiến trúc tổng thể và chỉ rõ hai điểm chuyên gia xác nhận ánh xạ và duyệt sửa trước khi dữ liệu vào Gold.

### 09. Kiến trúc tổng thể MedHarmoniQ (02:35)

Theo hàng trên từ trái sang phải theo mô hình 4 tầng Medallion: Bronze giữ dữ liệu nguồn nguyên bản, Silver lưu dữ liệu đã chuẩn hóa về 4 bảng OMOP, Analytics lưu kết quả kiểm tra chất lượng dữ liệu (DQ), và Gold chỉ nhận các hồ sơ đạt chuẩn. Nhấn Tiếp để phóng to từng chặng của luồng (a) trước khi đi sâu vào tác tử hài hòa ở (b) và tác tử hiệu chỉnh ở (c).

<details><summary>Giải thích thêm khi phóng to hình</summary>

Chặng đầu của luồng (a): dữ liệu CSV hoặc JSONL từ nhiều bệnh viện được giữ nguyên bản ở Bronze để đối chiếu, rồi chuẩn hóa sang 4 bảng OMOP CDM 5.4 ở Silver với khóa tách theo từng lô.

Chặng giữa của luồng (a): sau khi chuẩn hóa đơn vị đo, hệ thống chạy 33 luật SQL ở 4 mức cảnh báo kết hợp IQR, Isolation Forest và PSI. Kết quả lưu vào Analytics gồm dq_run, issue_group và issue_detail để tác tử hiệu chỉnh xây đề xuất có bằng chứng.

Chặng cuối của luồng (a): cổng Gold kiểm tra ba điều kiện gồm lượt DQ mới nhất và sổ cái sạch, không có lỗi toàn lô, và tỷ lệ hồ sơ sạch đạt ngưỡng. Mọi thay đổi sửa hay hoàn tác đều khóa cổng và buộc kiểm định lại trước khi phát hành thủ công sang Gold.

</details>

*Nguồn đối chiếu*  Kiến trúc hệ thống MedHarmoniQ · Nhóm 7

### 10. Tác tử hài hòa: Cơ chế leo thang chọn lọc (03:15)

Chỉ dòng BN006. Ở ví dụ này, cr_mau là tên cột creatinine tại nguồn, nối lại bài toán ký hiệu ERR và cặp huyết áp tâm thu ha_tt, tâm trương ha_ttr ở slide 4. Cơ chế hai tầng gồm System-1 xử lý nhanh bằng quy tắc hoặc mô hình nhỏ kèm thuật toán ghép tối ưu 1-1 Hungarian, còn System-2 chỉ gọi LLM khi cột còn mơ hồ; trước khi ghi thật, hệ thống chạy thử trên bảng tạm tự hủy (pg_temp). Xác suất trên hình chỉ dùng để giải thích cơ chế. Nhánh LLM là tùy chọn; phép thử E2 chỉ dùng quy tắc, còn Phụ lục B đánh giá riêng cấu hình lai.

<details><summary>Giải thích thêm khi phóng to hình</summary>

Chỉ BN051 với cặp 125 và 75 rồi nhìn sang ma trận. Ha_tt có điểm DBP là 0,62 và ha_ttr có điểm SBP là 0,66. Hungarian tối thiểu hóa tổng chi phí âm log xác suất. Kiểm tra quan hệ giữa các cột phát hiện xung đột, nên hai cột cần được xem xét thêm.

Đọc từ phải sang trái. Hình thoi rẽ lên nhánh xanh cho ma_bn và cr_mau, rẽ xuống nhánh cam cho hai cột huyết áp. Với backend phù hợp, Gemini xử lý phần còn mơ hồ. Sau khi hợp nhất, hệ thống kiểm tra trùng vị trí đích và chuyển cho người duyệt.

Chỉ dòng cuối bên phải. ERR chưa thể diễn giải thành số, nên trường số để NULL và trường nguồn giữ nguyên ERR. Không gán giá trị 0. Bảng xem trước tạo bằng ON COMMIT DROP. Bản ghi còn thiếu kết quả cần đi qua kiểm định.

</details>

*Nguồn đối chiếu*  Cơ chế hài hòa lược đồ MedHarmoniQ · Nhóm 7

### 11. Tác tử hiệu chỉnh an toàn & Bảo vệ dữ liệu (03:50)

Chỉ vào hai cận 80 và 20. Tác tử đề xuất đổi chỗ, người duyệt kiểm tra căn cứ. Khi ghi, bộ thực thi khóa dòng rồi đọc lại giá trị. Nếu dữ liệu đã đổi, thao tác cũ phải dừng. Sau khi ghi, hệ thống lưu lịch sử và kiểm định lại. Mời Nhật trình bày các phép thử.

<details><summary>Giải thích thêm khi phóng to hình</summary>

Chỉ hai loại đề xuất bên phải: mỗi FixOp là một lệnh sửa đã qua kiểm tra hợp lệ, trong đó UPDATE đổi cặp cận đo bị đảo 80, 20 thành 20, 80, còn DELETE lưu ảnh chụp cả dòng xóa và dòng giữ. Nếu thiếu bằng chứng thì chuyển duyệt thủ công. Cờ CORRECTION_ALLOW_LLM_EDITS mặc định bằng 0 nên LLM tùy chọn chỉ giải thích, tuyệt đối không dùng SQL do LLM sinh. Khi thực thi, bộ Executor dùng khóa REVIEW_LOCK để chống sửa chồng chéo và ghi lịch sử vào sổ nhật ký chỉ ghi thêm (Audit ledger).

Chỉ nhánh đỏ ABORT. Nếu người khác đã đổi cận 80 thành giá trị khác, Guard sẽ dừng toàn bộ đề xuất. Nếu qua kiểm tra, thay đổi dữ liệu và lịch sử cùng được ghi. Sổ cái lưu người duyệt, thời điểm và dữ liệu trước, sau để phục vụ hoàn tác.

Chỉ mũi tên từ Safe rollback xuống Gold gate blocked. Hoàn tác cũng là một thay đổi nên hệ thống không dùng lại kết quả kiểm định cũ. Dấu thời gian nằm ở PostgreSQL và vẫn còn khi tải lại giao diện. Mời Nhật trình bày kết quả thực nghiệm.

</details>

*Nguồn đối chiếu*  Cơ chế hiệu chỉnh MedHarmoniQ · Nhóm 7

### 12. Thực nghiệm & Đánh giá hiệu năng (04:25)

Một kết quả tốt ở bước ghép cột chưa đủ chứng minh rằng dữ liệu cuối cùng đúng và đủ. Nhóm đặt bốn câu hỏi nghiên cứu rồi kiểm tra từng khâu và đo hiệu năng toàn quy trình.

### 13. Câu hỏi nghiên cứu (04:30)

Bốn câu hỏi nghiên cứu định hướng toàn bộ phần thực nghiệm ngay sau đây: RQ1 kiểm tra chuẩn hóa lược đồ và bảo toàn phép đo; RQ2 kiểm tra kiểm soát lỗi đa công đoạn; RQ3 đo hiệu năng lên tới 10 triệu dòng; RQ4 đo độ chính xác và tốc độ truy vết nguồn gốc.

*Nguồn đối chiếu*  MedHarmoniQ, báo cáo v2, mục I, bốn câu hỏi nghiên cứu

### 14. Thiết kế thực nghiệm theo bốn câu hỏi (04:55)

E1 cho cùng 32 hồ sơ ở cả hai thứ tự nạp, không có sự kiện nào sai lô trong 892 sự kiện mỗi lượt. Phép này chưa kiểm tra định danh liên viện. E6 mô phỏng xét Gold trên ánh xạ đã xác nhận, còn E7 thực sự ghi Gold. Các phép thử không dùng chung một mẫu số.

*Nguồn đối chiếu*  MedHarmoniQ, báo cáo v2, mục V, thiết kế E1 đến E8

### 15. RQ1. Ghép đúng cột có giữ đủ phép đo? (05:25)

Hai phương án khác cả đầu vào và cách ghép: COMA là công cụ đối sánh lược đồ kinh điển chỉ đọc tên cột và cấu trúc bảng, còn nhánh quy tắc đọc thêm 100 dòng mẫu. Macro-F1 đo độ cân bằng chính xác và phủ đều giữa các vai trò cột. Năm khuôn nhân mười seed tạo 50 bảng, không phải 50 bệnh viện. Trong phép thử riêng, đổi creatinine_mgdl thành lab_cr_local làm mất 300 kết quả. Ánh xạ chuẩn dùng đáp án có sẵn. Nhóm cần đối chiếu từng loại xét nghiệm với nguồn. Phụ lục B đo Hybrid riêng trên sáu bảng, không gộp vào E2. Với các cột có dữ liệu, nhánh tự động đạt 1.200/1.500. Hai nhánh đều không sinh thừa khi cột vắng. Trong đợt riêng ở Phụ lục B, chuyển chọn lọc từ Liquid d1.3-ultra sang Gemini nâng Top-1 từ 96,44% lên 97,83%.

*Nguồn đối chiếu*  MedHarmoniQ, mục VI, E2. ¹ Top-1 trên 2 trong 5 kiểu lược đồ. Điểm chung tính trên 50 bảng. Phụ lục B đo Hybrid riêng.

### 16. RQ2. Lỗi nào có thể sửa an toàn? (06:05)

E3 đếm cặp dòng và luật. Năm nhóm lỗi là sai khóa, ngày, đơn vị, số lượng và trùng lặp. E4 có 500 ca mỗi lượt, trong đó 300 ca cần giữ nguyên: tác tử chặn 100 xung đột, giữ 100 giá trị hiếm, người duyệt từ chối 100 ca đổi ngày. E5 lấy trung bình 10 lượt, so sánh ưu tiên xung đột với FIFO tức duyệt theo thứ tự đến trước làm trước. Xem được nhiều xung đột chưa chứng minh giảm số lần ghi sai vì mọi nhánh đều có chốt bảo vệ.

*Nguồn đối chiếu*  MedHarmoniQ, báo cáo v2, mục VI, E3 đến E5

### 17. RQ2. Bao nhiêu dòng sạch vào được Gold? (06:50)

Ở mức 1%, hai nhánh kiểm đủ năm nhóm đều giữ 918.000/990.000 dòng sạch. Chặn 800 hồ sơ mỗi lượt kéo theo 9 dòng sạch mỗi hồ sơ, tức mất 72.000 qua 10 lượt. Ngưỡng xét lô tính theo hồ sơ, không theo dòng. Khi lỗi tăng lên 5%, dù xử lý hết 1.000 bản trùng thì mỗi lượt còn 4.000/10.000 hồ sơ bị chặn. Lỗi tập trung có thể cho kết quả khác. Hai nhánh ngang nhau về đầu ra ở đây. Cùng ngân sách, MedHarmoniQ loại 10.000 bản trùng còn SQL loại 0 vì xếp bản trùng cuối. Chênh lệch này chưa làm thay đổi quyết định phát hành.

*Nguồn đối chiếu*  MedHarmoniQ, mục VI, E6. Bao phủ tính trên dòng sạch. Nhóm giới hạn 492 lượt xem phát hiện mỗi lô, với ánh xạ đã xác nhận.

### 18. RQ3. Hiệu năng khi tăng đến 10 triệu dòng (07:35)

Worker có hạn mức 2 CPU và 10 GiB, PostgreSQL 16 có 2 CPU và 2 GiB. Mỗi mức tải bỏ lượt làm nóng rồi đo seed 101 đến 105. Cả 5 lượt 10 triệu dòng đều xong, thời gian từ 262,792 đến 289,407 giây. Trung vị tỷ số theo cặp là 2,52. SQL có đỉnh RAM Python trung vị 271,04 MiB và giữ 100.000 hồ sơ ở mức lớn nhất. Hai quy trình khác bộ kiểm tra và cách loại hồ sơ. Không thể quy toàn bộ chênh lệch cho tác tử hoặc kết luận SQL chính xác hơn. Khi tăng từ 1 lên 10 triệu dòng, thời gian tăng 11,96 lần theo trung vị tỷ số từng cặp. Ở 10 triệu dòng có 2,3 triệu bản ghi Silver. Hai lần kiểm định mất lần lượt 40,608 và 35,578 giây. Thời gian nạp Bronze gồm sinh dữ liệu là 43,208 giây. Đây là các trung vị riêng.

*Nguồn đối chiếu*  MedHarmoniQ, mục VI, E7. RAM là đỉnh của tiến trình Python. SQL dùng 271,04 MiB ở 10 triệu dòng. Tỷ số lấy trung vị 5 cặp.

### 19. RQ4. Truy vết có tìm đúng nguồn sự cố? (08:20)

Mỗi quy mô có 70 sự cố. Có khi phiên bản mới xuất hiện sau lúc tác vụ đọc dữ liệu. Chọn bản mới nhất sẽ chỉ sai nguồn. Trong từng quy mô, cách này bỏ sót 192 kết quả và báo thừa 13. Truy vết đủ lịch sử tìm đúng 249 và không báo thừa. Nhật ký chỉ lưu thời gian chẩn đoán đúng, nên phải so trên 109 cặp. Đây là mô phỏng với lịch sử đầy đủ. Khi lịch sử tăng từ 4 lên 400 khối, trên tập cùng đúng tại từng quy mô, thời gian truy vết trung bình tăng từ 1,245 lên 25,922 µs.

*Nguồn đối chiếu*  MedHarmoniQ, mục VI, E8. Thời gian chẩn đoán chỉ tính 109 ca cả hai cùng đúng, chưa gồm bước khoanh vùng ảnh hưởng.

### 20. Thảo luận, Hạn chế & Hướng phát triển (08:55)

Mời Dương tổng kết giá trị của hệ thống và các giới hạn mà nhóm cần xử lý tiếp.

### 21. Kết luận và hướng phát triển (09:00)

Khi ánh xạ và bộ kiểm tra đã ổn định, SQL chạy nhanh hơn trong E7. Giá trị của MedHarmoniQ nằm ở việc hỗ trợ người có chuyên môn xác nhận ánh xạ khi tiếp nhận schema mới, duyệt sửa có bằng chứng, chạy lại DQ trước Gold và truy vết nguồn. Nhóm chưa có dữ liệu viện thật để đo thời gian nhân viên tiết kiệm được. Mời Nam minh họa hai lần duyệt.

*Nguồn đối chiếu*  MedHarmoniQ, báo cáo v2, mục VII, kết luận và giới hạn

### 22. Minh họa hệ thống (Live Demo) (09:35)

Em là Nam. Em sẽ minh họa hai lần duyệt đó trên một lô giả lập ở giao diện đơn viện: lần đầu xác nhận ngữ nghĩa cột, lần sau duyệt bản sửa trước khi xét Gold.

### 23. Demo trên bốn trang Streamlit (09:40)

Dùng chế độ đơn viện và dữ liệu giả lập. Chạy thử ánh xạ trên tối đa 200 dòng, xem kết quả kiểm định rồi mở một đề xuất. Chỉ ra giá trị trước và sau khi sửa. Kiểm tra lại DQ trước khi xét Gold. Nếu lô chưa đạt, giải thích lý do dừng. Trang Benchmark dùng số liệu riêng của Phụ lục B.

*Nguồn đối chiếu*  MedHarmoniQ, giao diện đơn viện và Phụ lục B

### 24. Cảm ơn & Hỏi đáp (12:10)

Nhóm 7 xin cảm ơn quý thầy cô và các bạn. Mời đặt câu hỏi. Phú điều phối, Đạt trả lời kiến trúc, Nam phụ trách demo và Gold, Nhật phụ trách số liệu, Dương phụ trách giới hạn và hướng phát triển. Nếu cần giải thích vai trò người dùng hoặc hạ tầng, mở trang 25 hoặc 26 trong phụ lục.

## Phụ lục dùng khi hỏi đáp

### 25. Tác nhân & Ca sử dụng nghiệp vụ (Use Case)

Chỉ kỹ sư dữ liệu và người duyệt ở bên trái. Kỹ sư rà ánh xạ và kết quả nạp thử. Người phụ trách dữ liệu hoặc bác sĩ xem bằng chứng, quyết định sửa và xét phát hành Gold. Nhánh màu cam dẫn tới System-2 khi ánh xạ chưa rõ và đã cấu hình backend. Nhóm đã dùng giao diện đơn viện trong phần demo.

*Nguồn đối chiếu*  Lược đồ Use Case UML 2.5 · Nhóm 7

### 26. Hạ tầng triển khai & 4 tầng Medallion

Chỉ máy chủ ở giữa. Ở chế độ đơn viện, Streamlit có bốn trang. System-1 dùng Heuristic khi chưa cấu hình backend khác. PostgreSQL lưu các bảng OMOP ở Silver và sổ cái hiệu chỉnh ở Analytics. Nhánh đa viện có thêm worker xử lý từng lô.

*Nguồn đối chiếu*  Sơ đồ triển khai MedHarmoniQ · Nhóm 7

## Demo ngắn, slide 23

Chuẩn bị trước trên cơ sở dữ liệu demo riêng ở chế độ đơn viện. Chọn 1.000 dòng giả lập, seed 42 và thử trước một đề xuất có thể áp dụng. Dùng heuristic khi không có kết nối AI. Giữ sẵn một lượt DQ đã hoàn thành để tránh chờ.

- **0–40 giây.** Chỉ một tên cột viết tắt, giải thích căn cứ chọn trường đích và xem kết quả nạp thử trên tối đa 200 dòng. Chưa thể từ mẫu này kết luận toàn bộ phép đo trong lô đều đủ.
- **40–70 giây.** Mở Dashboard, chỉ một phát hiện và bằng chứng tương ứng.
- **70–130 giây.** Tại Duyệt & Gold, xem trước thay đổi. Sau khi sửa trên dữ liệu demo, chỉ ra vì sao phải kiểm định lại. Nếu không đạt ngưỡng, giải thích lý do và dừng tại đó.
- **130–150 giây.** Chốt quyết định phát hành. Chỉ mở Benchmark nếu còn giờ. Số liệu Hybrid thuộc Phụ lục B, tách khỏi phép đo E2.

<details><summary>Thao tác đầy đủ khi diễn tập</summary>

1. Ở Nạp & Harmonize, chọn preset viết tắt lạ, 1.000 bản ghi và seed 42. Chuẩn bị dữ liệu có lỗi trên DB demo riêng. Chọn heuristic nếu chạy offline. Rà vai trò cột, đơn vị và định dạng ngày. Chạy thử trên tối đa 200 dòng, nhập người duyệt rồi nạp CDM.
 
2. Ở Dashboard, mở một phát hiện và chỉ ra bằng chứng trên dòng nguồn. Không cần đổi luật.
 
3. Ở Duyệt & Gold, chọn đề xuất có thao tác hợp lệ. Đối chiếu giá trị trước và sau. Sau khi duyệt, chạy lại DQ rồi xem tỷ lệ hồ sơ đạt và lý do chặn. Chỉ minh họa phát hành khi đủ điều kiện trên DB demo.
 
4. Nếu còn giờ, mở Benchmark. Chọn summary_20261209_021823.csv cho Hybrid và summary_20261209_021622.csv cho heuristic và LLM-only. Giải thích đây là lần đo riêng ngày 09/12. Mời Phú điều phối hỏi đáp.

</details>

## Câu hỏi phản biện

**1. Tại sao Top-1 đạt 93,70% mà vẫn mất sạch một xét nghiệm?**

Top-1 trung bình trên 50 bảng cho mỗi bảng cùng trọng số. Phép thử riêng đổi tên cột thành lab_cr_local làm nhánh tự động bỏ sót 300/300 phép đo. Chỉ định đúng cột khôi phục cả 300. Tên cột nội bộ cần người có chuyên môn xác nhận ngữ nghĩa và đối soát số phép đo theo từng loại, khớp với nút thắt đã nêu ở slide 5. Xem E2, slide 15.

**2. Đối chứng COMA có công bằng?**

Hai cấu hình có đầu vào khác nhau. COMA chỉ đọc lược đồ, bộ quy tắc đọc thêm 100 dòng và dùng tri thức riêng của sổ bộ. Chỉ có thể so hai cấu hình cụ thể trên 5 mẫu lược đồ và 10 seed. Chưa đo riêng tác dụng của mẫu giá trị hoặc khả năng tổng quát sang viện mới.

**3. Tại sao trình bày Hybrid nhưng E2 dùng quy tắc?**

E2 đánh giá cấu hình quy tắc trên 50 bảng. Phụ lục B đo riêng 6 bảng mỗi cấu hình. Liquid d1.3-ultra đạt 96,44% Top-1, thêm Gemini chọn lọc đạt 97,83%. Trung bình mỗi bảng dùng 325 output token so với khoảng 1.721 của LLM-only. Chỉ số token đầu ra chưa phản ánh tổng chi phí API. Không gộp hai đợt đo.

**4. Đã kiểm chứng đủ 33 luật hay khả năng sửa tự động chưa?**

E3 chấm 5 nhóm lỗi đã chèn. E4 cho SQL và tác tử cùng sửa đúng 100/100 ca chung. Tác tử xử lý thêm 100 ca ngoài phạm vi SQL đã viết. Trong 300 ca cần giữ nguyên, người duyệt mô phỏng đã bác 100 đề xuất đổi ngày. E4 quay về SAVEPOINT trong giao dịch mở, chưa xác nhận hoàn tác sau commit.

**5. Tại sao ưu tiên xung đột nếu hệ thống đã chặn ghi đè?**

E5 phân biệt mục tiêu xem ca rủi ro với mục tiêu sửa ca có căn cứ. Chọn hết 100 xung đột làm hết ngân sách duyệt. Mọi nhánh vẫn kiểm tra trước khi ghi, nên chưa thể quy số ca được xem thành số lỗi ghi đè tránh được.

**6. Bao phủ 92,73% có đồng nghĩa 92,73% hồ sơ đạt không?**

Ở mức lỗi 1%, mỗi lượt còn 9.200/10.000 hồ sơ đủ điều kiện, tức 92%. Số dòng sạch giữ lại là 91.800/99.000, tức 92,73%. Mỗi lượt mất 800 × 9 = 7.200 dòng sạch đi cùng hồ sơ bị chặn. Mười lượt mất 72.000 dòng. Ngưỡng lô 90% tính trên hồ sơ.

**7. Tại sao 5% dòng lỗi lại chặn toàn bộ lô?**

Lỗi phân tán trên 5.000 hồ sơ trong mỗi 10.000 hồ sơ. Chỉ 1.000 bản trùng có thể loại riêng, nên 4.000 hồ sơ vẫn bị chặn. Mỗi lô còn tối đa 60% hồ sơ đạt. Cùng ngân sách 492 phát hiện/lô, MedHarmoniQ loại đủ 10.000 bản trùng qua 60 lô còn SQL loại 0 vì xếp bản trùng cuối. Cả hai vẫn dừng 60/60 lô. Nếu lỗi tập trung hoặc đổi ngưỡng, kết quả có thể khác.

**8. SQL nhanh hơn, vậy hệ thống có ích ở đâu?**

SQL cấu hình sẵn phù hợp khi ánh xạ và luật đã ổn định. MedHarmoniQ hỗ trợ rà cột mới, xem bằng chứng và kiểm tra lại trạng thái trước khi ghi. E6 cho đầu ra ngang nhau với SQL kiểm đủ 5 nhóm. E7 thay đổi nhiều bước cùng lúc, chưa quy được chi phí riêng của từng tác tử hay số giờ nhân công tiết kiệm.

**9. Mốc 10 triệu đo gì? Vì sao chia hai trung vị không ra 2,52?**

10 triệu dòng nguồn tạo 100.000 hồ sơ và 2.300.000 dòng Silver. MedHarmoniQ giữ 96.022 hồ sơ và 2.208.506 dòng Gold. Trung vị 275,654 giây tính cả sinh nguồn. Thông lượng là 10.000.000 / 275,654 ≈ 36.277 dòng nguồn/giây. Tính tỷ số thời gian của hai nhánh theo từng seed rồi lấy trung vị cho 2,52. Tỷ số của hai trung vị là đại lượng khác. RAM Python và PostgreSQL đo riêng. Nạp theo khối 25.000 dòng chỉ giới hạn bộ đệm nạp. Ở lượt seed 102, hai đỉnh RAM gần hai lần kiểm định, nhưng log chưa đủ để gán mức tăng cho một hàm cụ thể. Khi tăng từ 1 lên 10 triệu dòng, trung vị hệ số tăng thời gian của MedHarmoniQ là 11,96.

**10. Tìm ra sự cố chỉ sau 10 microgiây?**

Thời gian chờ phát hiện trung bình 7,417 giây với chu kỳ quan sát 15 giây. Sau đó mới chẩn đoán. Chỉ 109 ca cả hai cùng đúng có đủ cặp thời gian. Truy vết mất 10,128 µs và chọn phiên bản mới nhất mất 0,291 µs. Chưa tính thời gian khoanh vùng ảnh hưởng. Ở từng quy mô, chọn bản mới nhất tìm đúng 57 trong 249 kết quả bị ảnh hưởng và báo thừa 13, còn truy vết đúng đủ 249. Khi lịch sử tăng từ 4 lên 400 khối, chẩn đoán truy vết trên tập cùng đúng tăng từ 1,245 lên 25,922 µs. Lịch sử bị thiếu có thể làm mất lợi thế truy vết.

**11. Đã ghép được cùng bệnh nhân đi hai viện chưa?**

E1 xác nhận sự kiện giữ đúng lô khi trùng mã cục bộ. Mỗi cặp mã lô và mã người bệnh tạo hồ sơ riêng. Nhóm chưa đánh giá định danh một người ở nhiều bệnh viện, sai liên kết trong cùng lô hoặc lợi ích lâm sàng.

## Nguồn kiểm tra

Dùng báo cáo MedHarmoniQ v2 tại commit 1a75bf1, mục I, IV, V, VI, VII và Phụ lục B, C. Bộ dữ liệu và script đối chiếu nằm trong MedHarmoniQ-v2.zip ở gốc dự án. Các số Docker là thống kê tính lại từ dữ liệu lưu ngày 20/12/2026. Các số Hybrid thuộc lần đo riêng ngày 09/12/2026.
