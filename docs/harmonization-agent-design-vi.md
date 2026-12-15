# Thiết kế Kiến trúc và Bản thảo Báo cáo Học thuật: Tác tử Hài hòa Lược đồ Y tế Lai Hai Tầng (Hybrid Harmonization Agent)

> **Trạng thái tài liệu:** Bản thiết kế và bản thảo học thuật (Sẵn sàng duyệt sơ đồ ASCII ở Mục 1 trước khi vẽ hình vector chuẩn IEEE/ACL; toàn bộ số liệu thực nghiệm ở Mục 2 đã được cập nhật từ kết quả benchmark tinh chỉnh danh mục ngữ nghĩa và benchmark mở rộng quy mô 10.000 đến 1.000.000 bản ghi).

---

## Mục 1 - Phác thảo sơ đồ kiến trúc dạng ASCII (Chờ duyệt trước khi vẽ vector IEEE)

### Hình 1 - Toàn cảnh luồng xử lý từ bảng phẳng bệnh viện đến Cổng Gold OMOP CDM 5.4

```text
+---------------------------------------------------------------------------------------------------+
| [1] NGUỒN DỮ LIỆU THÔ BỆNH VIỆN (Tầng Bronze)                                                     |
| 1 bảng phẳng bất kỳ (CSV / JSONL / Excel): tên cột tự do, đơn vị hỗn hợp, ngày tháng không đồng   |
| nhất, có thể thiếu tiêu đề hoặc chứa 15% dữ liệu nhiễu/khuyết                                     |
+-------------------------------------------------+-------------------------------------------------+
                                                  |
                                                  v
+---------------------------------------------------------------------------------------------------+
| [2] BỘ LẬP HỒ SƠ THỐNG KÊ CỘT & CẶP CỘT - O(1) LẤY MẪU                                            |
| - Đọc tối đa K = 1.000 dòng đầu (độ phức tạp bất biến theo tổng số bản ghi N)                     |
| - Trích xuất: kiểu dữ liệu, tỷ lệ khuyết, độ đa dạng, phân vị (min/p05/median/p95/max),           |
|   tỷ lệ khớp mẫu (ICD-10, ngày tháng, đơn vị), giá trị mẫu đại diện                               |
| - Gợi ý cặp cột (Pairwise Hints): huyết áp (SBP > DBP), khoảng tham chiếu (low < high),           |
|   thứ tự thời gian (ngày bắt đầu <= ngày kết thúc)                                                |
+-------------------------------------------------+-------------------------------------------------+
                                                  |
                                                  v
+---------------------------------------------------------------------------------------------------+
| [3] TÁC TỬ HÀI HÒA LAI HAI TẦNG (HYBRID HARMONIZATION AGENT)                                      |
|                                                                                                   |
|  +---------------------------------------------------------------------------------------------+  |
|  | Tầng System-1: Mô hình quyết định đã hiệu chuẩn (Calibrated Decision Model)                 |  |
|  | -> Xuất phân phối xác suất cho từng cột: khe ngữ nghĩa, đơn vị đo, định dạng ngày, giới tính|  |
|  +----------------------------------------------+----------------------------------------------+  |
|                                                 |                                                 |
|                                                 v                                                 |
|  +---------------------------------------------------------------------------------------------+  |
|  | Bộ giải gán toàn bảng (Hungarian / Linear Sum Assignment) + Kiểm tra ràng buộc cặp cột      |  |
|  | -> Tối ưu cực tiểu tổng -log(p) toàn bảng, chống trùng lặp khe duy nhất, hoán vị cặp ngược  |  |
|  +----------------------------------------------+----------------------------------------------+  |
|                                                 |                                                 |
|                                                 v                                                 |
|  +---------------------------------------------------------------------------------------------+  |
|  | Cổng định tuyến ngưỡng tin cậy & biên (Uncertainty Escalation Gate)                         |  |
|  | - Đạt chuẩn (p >= 0,80 & biên >= 0,20 & không xung đột & chắc chắn đơn vị/ngày) --> CHỐT    |  |
|  | - Mơ hồ / Xung đột / Ngoài ngưỡng --> Leo thang chỉ các cột cần rà soát sang System-2       |  |
|  +----------------------------------------------+----------------------------------------------+  |
|                                                 | (chỉ tập con cột mơ hồ)                         |
|                                                 v                                                 |
|  +---------------------------------------------------------------------------------------------+  |
|  | Tầng System-2: Mô hình ngôn ngữ lớn dự phòng (LLM Fallback) + Hậu kiểm chống đụng độ        |  |
|  | -> Suy luận ngữ nghĩa cột viết tắt lạ / ẩn tiêu đề, hợp nhất bản thảo, bảo toàn tính duy nhất|  |
|  +---------------------------------------------------------------------------------------------+  |
+-------------------------------------------------+-------------------------------------------------+
                                                  |
                                                  v
+---------------------------------------------------------------------------------------------------+
| [4] DUYỆT NGƯỜI-TRONG-VÒNG-LẶP (HUMAN-IN-THE-LOOP) & CHẠY THỬ CÔ LẬP (DRY-RUN)                    |
| - Chuyên viên quản trị dữ liệu xem bảng ánh xạ, xác suất, giải thích và chỉnh sửa nếu cần         |
| - Chạy thử trên 200 dòng vào bảng tạm cô lập theo giao dịch (không khóa, không ghi đè kho chính)  |
+-------------------------------------------------+-------------------------------------------------+
                                                  | (sau khi phê duyệt)
                                                  v
+---------------------------------------------------------------------------------------------------+
| [5] TRÌNH BIÊN DỊCH SQL AN TOÀN (SAFE SQL COMPILER)                                               |
| - Bọc định danh/chuỗi chống tiêm lệnh SQL, ép kiểu an toàn (giữ NaN/Inf, kiểm lịch năm nhuận)     |
| - Xoay bảng rộng -> dài cho phép đo; bảo toàn nguyên vẹn giá trị phi chuẩn / sai đơn vị / khuyết  |
+-------------------------------------------------+-------------------------------------------------+
                                                  |
                                                  v
+---------------------------------------------------------------------------------------------------+
| [6] KHO CHUẨN OMOP CDM 5.4 (Tầng Silver - 4 bảng lâm sàng cốt lõi)                                |
| [ PERSON ]   |   [ CONDITION_OCCURRENCE ]   |   [ MEASUREMENT ]   |   [ DRUG_EXPOSURE ]           |
+-------------------------------------------------+-------------------------------------------------+
                                                  |
                                                  v
+---------------------------------------------------------------------------------------------------+
| [7] TẦNG KIỂM ĐỊNH CHẤT LƯỢNG DỮ LIỆU & CỔNG GOLD                                                 |
| - 33 luật kiểm định xác định (tính hợp lệ, đầy đủ, khóa ngoại, thời gian, nhất quán, trùng lặp)   |
| - Chuẩn hóa đơn vị xét nghiệm & Phát hiện bất thường học máy (IQR, PSI, Isolation Forest)         |
| - Gom nhóm lỗi -> Tác tử giải thích & đề xuất sửa -> Duyệt sửa -> Cổng Gold sẵn sàng phân tích    |
+---------------------------------------------------------------------------------------------------+
```

**Ghi chú duyệt hình vẽ vector (Hình 1):** Bố cục dự kiến theo chiều dọc hoặc 2 hàng ngang gọn chuẩn 2 cột IEEE (`figure*`), mã màu phân tầng: Tầng dữ liệu thô (xám đá), Tầng Profiling và Tác tử lai (xanh lam đậm cho System-1/Solver, cam nhấn cho System-2), Tầng Kiểm soát & Biên dịch an toàn (xanh ngọc), Tầng OMOP CDM và Cổng Gold (xanh lá/vàng hổ phách).

---

### Hình 2 - Cơ chế phân luồng quyết định System-1 / System-2, giải quyết xung đột và kiểm tra cặp cột

```text
                       [ Hồ sơ thống kê bảng (N cột) + Gợi ý cặp cột ]
                                              |
                                              v
              +---------------------------------------------------------------+
              | SYSTEM-1: Mô hình quyết định đã hiệu chuẩn                    |
              | Sinh ma trận xác suất P(cột i -> khe ngữ nghĩa j)             |
              | cùng phân phối đơn vị đo, định dạng ngày và mã giới tính      |
              +-------------------------------+-------------------------------+
                                              |
                                              v
              +---------------------------------------------------------------+
              | BỘ GIẢI GÁN TOÀN BẢNG (HUNGARIAN / LINEAR SUM ASSIGNMENT)     |
              | - Ma trận chi phí C[i, j] = -log(P[i, j])                     |
              | - Thêm N cột "bỏ qua không ánh xạ" tách biệt cho từng cột     |
              | - Đảm bảo mỗi khe duy nhất được gán cho tối đa 1 cột nguồn    |
              +-------------------------------+-------------------------------+
                                              |
                                              v
              +---------------------------------------------------------------+
              | KIỂM TRA RÀNG BUỘC CẶP CỘT (PAIRWISE CONSISTENCY CHECKS)      |
              | 1. Huyết áp: nếu cột giá trị cao hơn bị gán Tâm trương và     |
              |    cột thấp hơn bị gán Tâm thu --> Hoán đổi + Gắn cờ xung đột |
              | 2. Khoảng tham chiếu: nếu cận dưới > cận trên --> Hoán đổi    |
              | 3. Thời gian: nếu ngày kết thúc < ngày bắt đầu --> Hoán đổi   |
              +-------------------------------+-------------------------------+
                                              |
                                              v
              +---------------------------------------------------------------+
              | CỔNG KIỂM TRA ĐỘ BẤT ĐỊNH (ĐÁNH GIÁ TỪNG CỘT i)               |
              | Kiểm tra 6 điều kiện leo thang:                               |
              |  (1) Độ tin cậy thấp:            p_assigned < 0,80            |
              |  (2) Biên phân biệt hẹp:         (p_1 - p_2) < 0,20           |
              |  (3) Có xung đột cặp cột:        cờ xung đột = Đúng           |
              |  (4) Bỏ qua mơ hồ:               gán bỏ qua nhưng p_2 > 0,25  |
              |  (5) Đơn vị đo chưa chắc chắn:   p_unit < 0,65 (nhiều đơn vị) |
              |  (6) Định dạng ngày chưa chắc:   p_date < 0,70                |
              +---------------+-------------------------------+---------------+
                              |                               |
             KHÔNG vi phạm    |                               | VI PHẠM ít nhất 1 điều kiện
             (chiếm ~83,5% cột)|                               | (chiếm ~16,5% cột mơ hồ)
                              v                               v
         +---------------------------------+     +-----------------------------------------+
         | CHỐT QUYẾT ĐỊNH TẠI SYSTEM-1    |     | LEO THANG SANG SYSTEM-2 (LLM DỰ PHÒNG)  |
         | - Không tốn token sinh văn bản  |     | - Gửi hồ sơ bảng + bản thảo System-1    |
         | - Độ trễ thấp, giữ nguyên nhãn  |     | - Chỉ yêu cầu suy luận lại tập cột mơ hồ|
         +----------------+----------------+     +--------------------+--------------------+
                          |                                           |
                          +---------------------+---------------------+
                                                |
                                                v
              +---------------------------------------------------------------+
              | HỢP NHẤT & HẬU KIỂM CHỐNG ĐỤNG ĐỘ KHE DUY NHẤT                |
              | - Nếu System-2 gán trùng khe duy nhất đã được System-1 chốt:  |
              |   ưu tiên nhánh System-1 hoặc nhánh có độ tin cậy cao hơn     |
              | - Cột thua cuộc chuyển về trạng thái bỏ qua + gắn cờ chờ duyệt|
              +-------------------------------+-------------------------------+
                                              |
                                              v
                       [ Bản đặc tả ánh xạ hoàn chỉnh gửi Chuyên viên duyệt ]
```

**Ghi chú duyệt hình vẽ vector (Hình 2):** Sơ đồ luồng quyết định dạng hai nhánh song song gọn gàng, làm nổi bật điểm tách luồng (Decision Diamond) với 6 tiêu chí bất định và vòng hậu kiểm chống đụng độ sau khi hợp nhất hai tầng.

---

## Mục 2 - Bản nháp nội dung báo cáo học thuật (Chuẩn IEEE/ACL)

### 2.1 Đặt vấn đề và động cơ nghiên cứu

Trong các hệ thống đăng ký bệnh lý đa trung tâm, chẳng hạn như hệ thống theo dõi bệnh nhân suy tim, chuẩn mô hình dữ liệu chung OMOP CDM phiên bản 5.4 đóng vai trò nền tảng để thống nhất phân tích lâm sàng và kiểm định chất lượng dữ liệu. Tuy nhiên, trên thực tế vận hành tại các bệnh viện, dữ liệu hồ sơ bệnh án điện tử hiếm khi được lưu trữ sẵn theo cấu trúc chuẩn hóa. Phần lớn các đơn vị trích xuất dữ liệu dưới dạng một bảng phẳng duy nhất cho mỗi đợt tổng hợp, trong đó tên cột thay đổi tùy ý theo phần mềm quản lý bệnh viện, ngôn ngữ địa phương hoặc quy ước viết tắt nội bộ, đi kèm sự không đồng nhất về định dạng ngày tháng, mã hóa giới tính và đơn vị xét nghiệm giữa hệ đo lường thông thường và hệ đơn vị quốc tế.

Một thách thức kỹ thuật nghiêm trọng phát sinh ngay ở khâu tiếp nhận dữ liệu là cách tổ chức đầu vào của quy trình chuyển đổi. Nếu hệ thống yêu cầu chia tách dữ liệu nguồn thành nhiều tệp rời rạc theo từng thực thể rồi ghép nối lại ở khâu xử lý sau, mọi sai lệch về khóa liên kết hoặc độ hạt sự kiện đều có thể dẫn đến hiện tượng tích Đề-các và bùng nổ số lượng bản ghi phép đo, làm sai lệch hoàn toàn các chỉ số thống kê lâm sàng ở tầng kiểm định phía sau. Do đó, thiết kế tiếp nhận trực tiếp một bảng phẳng tổng hợp duy nhất từ bệnh viện giúp bảo toàn trọn vẹn quan hệ đồng thời giữa bệnh nhân, chẩn đoán, các chỉ số xét nghiệm và đơn thuốc trên cùng một lượt khám, đồng thời giảm thiểu chi phí tiền xử lý thủ công tại nguồn.

Để tự động hóa bước ánh xạ từ bảng phẳng bất kỳ sang bốn bảng lâm sàng cốt lõi của OMOP CDM (gồm bảng thông tin bệnh nhân, bảng chẩn đoán bệnh, bảng phép đo lâm sàng và bảng phơi nhiễm thuốc), các phương pháp truyền thống dựa trên tập luật khớp từ khóa thường nhanh nhưng dễ gãy khi gặp tên cột viết tắt chưa từng thấy hoặc bị ẩn hoàn toàn tiêu đề. Ngược lại, việc gửi toàn bộ lược đồ sang các mô hình ngôn ngữ lớn tạo sinh mang lại khả năng suy luận ngữ nghĩa linh hoạt nhưng phải đánh đổi bằng chi phí tính toán cao, lượng token sinh ra lớn, độ trễ kéo dài và rủi ro ảo giác khi gán trùng các khe ngữ nghĩa duy nhất. Xuất phát từ thực tế này, chúng tôi đề xuất kiến trúc Tác tử Hài hòa Lai Hai Tầng, kết hợp tốc độ và độ hiệu chuẩn xác suất của mô hình quyết định ở tầng thứ nhất với năng lực suy luận ngữ nghĩa sâu của mô hình ngôn ngữ lớn ở tầng thứ hai, đặt dưới sự giám sát chặt chẽ của bài toán tối ưu gán toàn bảng và quy trình duyệt có con người trong vòng lặp.

### 2.2 Kiến trúc Tác tử Hài hòa lai hai tầng

Kiến trúc đề xuất được tổ chức thành một chuỗi xử lý phân tầng rõ ràng nhằm tách biệt hoàn toàn chi phí suy luận trí tuệ nhân tạo khỏi quy mô hàng triệu bản ghi của kho dữ liệu, đồng thời bảo đảm tính nhất quán toán học của bản ánh xạ trước khi thực thi chuyển đổi.

**Lập hồ sơ thống kê giới hạn hằng số theo quy mô dữ liệu.** Thay vì quét toàn bộ tập dữ liệu thô hoặc gửi dữ liệu bệnh nhân trực tiếp cho mô hình trí tuệ nhân tạo, bộ lập hồ sơ chỉ trích xuất một mẫu giới hạn cố định ở phần đầu của bảng nguồn (mặc định tối đa 1.000 bản ghi). Với mỗi cột, thành phần này tính toán các đặc trưng thống kê tóm lược gồm kiểu dữ liệu suy diễn, tỷ lệ giá trị khuyết, tỷ lệ giá trị duy nhất, tỷ lệ số nguyên, các phân vị phân bố (cực tiểu, phân vị thứ 5, trung vị, phân vị thứ 95, cực đại, trung bình và độ lệch chuẩn), tỷ lệ khớp các biểu thức chính quy đặc trưng cho mã bệnh quốc tế, định dạng ngày tháng và ký hiệu đơn vị đo, kèm theo một số ít giá trị đại diện không trùng lặp. Song song đó, bộ lập hồ sơ thực hiện phân tích quan hệ cặp cột nhằm phát hiện các quy luật sinh học và thời gian bất biến: cặp chỉ số huyết áp luôn thỏa mãn huyết áp tâm thu lớn hơn huyết áp tâm trương trên 95% mẫu hợp lệ với tỷ lệ sinh lý phù hợp; cặp ngưỡng tham chiếu luôn thỏa mãn cận dưới nhỏ hơn cận trên; và cặp cột ngày tháng có quan hệ thứ tự thời gian ổn định. Nhờ giới hạn kích thước mẫu cố định, độ phức tạp thời gian và lượng dữ liệu truyền sang tác tử luôn giữ ở mức hằng số $O(1)$, không phụ thuộc vào việc bảng nguồn chứa hàng nghìn hay hàng triệu bản ghi.

**Tầng System-1 sử dụng mô hình quyết định đã hiệu chuẩn.** Tầng xử lý nhanh tiếp nhận bản hồ sơ thống kê của từng cột và đánh giá phân phối xác suất hậu nghiệm trên tập danh mục khe ngữ nghĩa chuẩn, đồng thời dự đoán phân phối xác suất cho đơn vị đo, định dạng ngày tháng và quy ước mã hóa giới tính tương ứng. Khác với các bộ phân loại chỉ trả về nhãn rời rạc hoặc các mô hình ngôn ngữ tạo sinh thường có xu hướng quá tự tin vào dự đoán sai, mô hình quyết định ở tầng System-1 được hiệu chuẩn xác suất chặt chẽ để độ tin cậy phản ánh trung thực xác suất đúng thực tế. Đặc tính hiệu chuẩn này là tiền đề cốt lõi giúp hệ thống nhận diện chính xác ranh giới giữa những cột quen thuộc có thể chốt ngay và những cột mơ hồ cần hỗ trợ suy luận sâu.

**Bài toán gán tối ưu toàn bảng và kiểm tra ràng buộc lâm sàng.** Việc gán độc lập từng cột theo xác suất lớn nhất cục bộ dễ dẫn đến xung đột khi hai cột nguồn cùng tranh chấp một khe ngữ nghĩa duy nhất của mô hình đích (ví dụ hai cột đều được dự đoán là ngày nhập viện hoặc huyết áp tâm thu). Để loại bỏ hoàn toàn xung đột này, hệ thống mô hình hóa bài toán ánh xạ toàn bảng dưới dạng bài toán gán tuyến tính tối ưu cực tiểu hóa tổng chi phí logarit âm của xác suất trên toàn bộ các cột. Ma trận chi phí được mở rộng thêm các cột bỏ qua riêng biệt cho từng thuộc tính nguồn, cho phép các cột nhiễu hoặc cột hành chính ngoài phạm vi được loại trừ một cách tự nhiên mà không tranh chấp khe hợp lệ. Sau khi thuật toán tối ưu tìm ra nghiệm gán toàn cục không trùng lặp, tầng hậu kiểm đối chiếu trực tiếp với các gợi ý cặp cột đã trích xuất: nếu phát hiện sự đảo ngược phi sinh lý giữa huyết áp tâm thu và tâm trương, giữa cận dưới và cận trên của khoảng tham chiếu, hoặc giữa ngày bắt đầu và ngày kết thúc điều trị, hệ thống tự động hoán đổi về đúng thứ tự lâm sàng và gắn cờ xung đột để đưa vào diện rà soát.

**Cổng định tuyến độ bất định và tầng System-2 dự phòng.** Kết quả từ bộ giải gán toàn bảng đi qua cổng định tuyến đa tiêu chí. Một ánh xạ cột chỉ được chốt ngay tại tầng System-1 khi đồng thời thỏa mãn toàn bộ các điều kiện an toàn: xác suất khe được gán đạt ngưỡng tin cậy tối thiểu, khoảng cách biên giữa khe tốt nhất và khe đứng thứ hai đủ rộng để loại trừ sự nhập nhằng, không mang cờ xung đột cặp cột, không rơi vào trạng thái bỏ qua mơ hồ khi ứng viên đứng thứ hai vẫn có xác suất đáng kể, và đạt đủ độ chắc chắn về đơn vị đo cũng như định dạng ngày tháng. Chỉ tập con các cột vi phạm ít nhất một tiêu chí bất định mới được leo thang sang tầng System-2 là mô hình ngôn ngữ lớn dự phòng. Khi kích hoạt, tầng System-2 nhận bức tranh tổng thể của hồ sơ bảng kèm bản thảo ánh xạ đã chốt từ System-1 để suy luận ngữ nghĩa cho riêng các cột mơ hồ (chẳng hạn các cột viết tắt địa phương hiếm gặp hoặc bảng bị ẩn hoàn toàn tên cột). Sau khi hợp nhất kết quả từ tầng System-2, một bước hậu kiểm cuối cùng tiếp tục bảo đảm tính duy nhất của mọi khe ngữ nghĩa trên toàn bảng, ưu tiên các quyết định chắc chắn và gắn cờ chờ duyệt cho mọi xung đột phát sinh.

**Duyệt có con người trong vòng lặp và chạy thử cô lập.** Tác tử không bao giờ tự động ghi đè kho dữ liệu chuẩn. Bản đặc tả ánh xạ hoàn chỉnh, kèm theo độ tin cậy, biên phân biệt, danh sách ứng viên hàng đầu và giải thích bằng ngôn ngữ tự nhiên, được trình bày cho chuyên viên quản trị dữ liệu xem xét và hiệu chỉnh trực tiếp nếu cần. Trước khi thực thi trên toàn bộ dữ liệu, hệ thống cho phép kích hoạt chế độ chạy thử cô lập trên một tập mẫu nhỏ vào các bảng tạm thuộc phạm vi phiên giao dịch. Các bảng tạm này được khởi tạo với cấu trúc giống hệt bảng đích và tự động hủy khi kết thúc giao dịch, giúp kiểm chứng số lượng bản ghi sinh ra và xem trước dữ liệu đầu ra mà hoàn toàn không gây khóa bảng hay làm biến đổi trạng thái kho chuẩn.

### 2.3 An toàn chuyển đổi dữ liệu và bảo toàn tín hiệu lỗi

Một nguyên tắc thiết kế mang tính sống còn trong hệ thống kiểm định chất lượng dữ liệu y tế là khâu chuyển đổi lược đồ tuyệt đối không được âm thầm sửa chữa hoặc lọc bỏ các sai phạm nghiệp vụ, bởi hành vi đó sẽ tạo ra ảo giác dữ liệu sạch và làm mù tầng kiểm định chất lượng phía sau. Trình biên dịch truy vấn chuyển đổi của hệ thống được xây dựng xoay quanh hai mục tiêu song hành: an toàn thực thi tuyệt đối và bảo toàn trung thực mọi tín hiệu lỗi từ nguồn.

Về mặt an toàn thực thi, trình biên dịch không chấp nhận mã truy vấn sinh tự do từ mô hình ngôn ngữ lớn. Thay vào đó, nó tiếp nhận bản đặc tả ánh xạ có cấu trúc đã qua xác thực nghiêm ngặt (đối chiếu sự tồn tại của mọi cột nguồn, kiểm tra tính duy nhất của khe ngữ nghĩa và sự hiện diện của các trường định danh, năm sinh và mốc thời gian bắt buộc) rồi biên dịch xác định thành chuỗi lệnh truy vấn chuẩn hóa. Mọi tên cột và hằng chuỗi đều được bọc trích dẫn an toàn nhằm loại trừ hoàn toàn nguy cơ tiêm mã lệnh. Các biểu thức ép kiểu số nguyên, số thực và ngày tháng đều được bảo vệ bằng cơ chế kiểm tra định dạng và kiểm tra tính hợp lệ của lịch dương bao gồm cả quy tắc năm nhuận, bảo đảm quá trình nạp hàng triệu bản ghi không bao giờ bị đổ vỡ giữa chừng bởi một ô dữ liệu lỗi định dạng.

Về mặt bảo toàn tín hiệu lỗi, trình biên dịch duy trì nguyên trạng các khuyết tật dữ liệu để tầng kiểm định 33 luật và mô hình học máy phía sau có thể phát hiện và báo cáo đầy đủ. Cụ thể, các giá trị số phi hữu hạn đặc biệt (như giá trị không phải số hoặc vô cực) được bảo toàn đúng ngữ nghĩa số thực thay vì bị xóa thành trống; các chỉ số xét nghiệm được xoay từ cấu trúc bảng rộng sang bảng dài mà không lọc bỏ các bản ghi thiếu giá trị đo, giúp giữ nguyên dấu vết thiếu kết quả xét nghiệm; các đơn vị đo bất thường hoặc chưa nằm trong danh mục ánh xạ được giữ nguyên từ cột ghi đè đơn vị của bệnh viện thay vì bị ép đổi sang đơn vị chuẩn; tương tự, các mã bệnh nhân bị khuyết được cấp khóa giữ chỗ xác định thay vì làm rơi bản ghi, còn các mốc thời gian nghịch lý (chẳng hạn ngày kết thúc sớm hơn ngày bắt đầu) hay các chỉ số sinh lý ngoài khoảng tham chiếu đều được chuyển thẳng sang tầng chuẩn hóa để hệ thống kiểm định chất lượng ghi nhận bằng chứng minh bạch.

### 2.4 Thực nghiệm và Đánh giá

**Thiết lập thực nghiệm không rò rỉ dữ liệu.** Để đánh giá khách quan năng lực tổng quát hóa của tác tử mà không xảy ra hiện tượng học tủ tên cột, chúng tôi xây dựng bộ kiểm chuẩn gồm sáu kịch bản bảng phẳng bệnh viện tổng hợp dựa trên cùng một quy trình sinh quần thể suy tim có tiêm lỗi kiểm soát. Sáu kịch bản được chia làm hai nhóm rõ rệt. Nhóm thứ nhất gồm ba kịch bản lược đồ chuẩn quen thuộc: bệnh viện tiếng Việt tiêu chuẩn với định dạng ngày theo chuẩn Việt Nam và đơn vị truyền thống; bệnh viện theo chuẩn quốc tế sử dụng hệ đơn vị SI; và lược đồ rút gọn với mã giới tính dạng số cùng mã bệnh bỏ dấu chấm. Nhóm thứ hai gồm ba kịch bản kiểm tra độ bền hoàn toàn chưa từng thấy đối với bộ luật nền: lược đồ dùng toàn bộ từ viết tắt tiếng Việt lạ; lược đồ ẩn hoàn toàn tên cột bằng các mã đánh số vô nghĩa buộc hệ thống phải suy luận thuần túy từ phân phối thống kê và quan hệ cặp cột; và kịch bản viết tắt tiếng Việt lạ kèm nhiễu nặng với tỷ lệ thiếu dữ liệu 15% cùng các lỗi khoảng giá trị, sai đơn vị, nghịch lý thời gian, mã hóa, ngoại lệ và trùng lặp.

Hệ thống được đánh giá trên năm chỉ số chính: độ chính xác gán khe ngữ nghĩa hàng đầu, điểm trung bình điều hòa vĩ mô giữa các lớp (Macro-F1), độ chính xác suy diễn đơn vị đo, độ chính xác nhận diện định dạng ngày tháng, và sai số hiệu chuẩn kỳ vọng (Expected Calibration Error - ECE) đo mức chênh lệch giữa độ tin cậy dự đoán và xác suất đúng thực tế, cùng với các chỉ số chi phí vận hành gồm tỷ lệ cột phải leo thang sang tầng System-2, độ trễ xử lý trung bình và lượng token sinh ra trên mỗi bảng.

**Kết quả đối chứng giữa các chế độ vận hành.** Bảng 1 tổng hợp hiệu năng trung bình trên toàn bộ sáu kịch bản và nhóm riêng ba kịch bản chưa từng thấy từ các đợt chạy thực nghiệm đã xác minh.

| Chế độ vận hành | Top-1 (6 kịch bản) | Macro-F1 (6 kịch bản) | Đơn vị đo (6 kịch bản) | Ngày tháng | ECE (thấp hơn tốt hơn) | Top-1 (3 kịch bản lạ) | Tỷ lệ leo thang System-2 | Độ trễ TB (ms) | Token đầu ra TB / bảng |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| Luật thủ công đơn lẻ | 90,16% | 88,40% | 75,00% | 100,00% | 0,2689 | 80,31% | 0,00% | 1,7 | 0 |
| System-1 bản nhẹ đơn lẻ | 92,94% | 92,36% | 68,75% | 100,00% | 0,0835 | 85,87% | 0,00% | 2.797,5 | 0 |
| System-1 bản nâng cao đơn lẻ | 96,44% | 95,28% | 79,17% | 100,00% | 0,0495 | 92,88% | 0,00% | 2.427,6 | 0 |
| Lai (Luật thủ công + System-2) | 95,74% | 94,91% | 79,17% | 100,00% | 0,1701 | 91,49% | 60,12% | 3.393,2 | 1.198,3 |
| Lai (System-1 nhẹ + System-2) | 95,71% | 95,14% | 79,17% | 100,00% | 0,0748 | 91,43% | 20,65% | 3.524,9 | 399,0 |
| **Lai (System-1 nâng cao + System-2)** | **97,83%** | **97,22%** | **85,42%** | **100,00%** | **0,0296** | **95,65%** | **16,46%** | **3.773,1** | **325,0** |
| Chỉ dùng System-2 toàn bảng | 99,28% | 98,61% | 83,33% | 100,00% | 0,0222 | 98,55% | 100,00% | 4.258,3 | 1.720,8 |

**Phân tích sâu về hiệu chuẩn xác suất và tỷ lệ leo thang.** Số liệu thực nghiệm cho thấy ba phát hiện quan trọng. Thứ nhất, bộ luật thủ công tuy đạt độ chính xác tuyệt đối trên ba kịch bản quen thuộc nhưng sụt giảm mạnh xuống còn 80,31% trên ba kịch bản chưa từng thấy (chỉ còn 75,00% khi gặp lược đồ viết tắt lạ kèm 15% nhiễu thiếu dữ liệu) và có sai số hiệu chuẩn rất cao (0,2689 trung bình toàn bộ và 0,3991 trên nhóm kịch bản lạ). Khi ghép bộ luật này vào kiến trúc lai, sự thiếu hiệu chuẩn khiến hệ thống phải đẩy trung bình 60,12% số cột (và tới 91,67% ở nhóm kịch bản lạ) lên mô hình ngôn ngữ lớn, làm mất lợi thế tiết kiệm chi phí.

Thứ hai, việc thay thế tầng System-1 bằng mô hình quyết định đã hiệu chuẩn tạo ra bước nhảy vọt về cả độ chính xác lẫn chất lượng ước lượng độ tin cậy. Phiên bản nâng cao của System-1 khi chạy độc lập đã giảm sai số hiệu chuẩn xuống 0,0495 (thấp hơn 5,43 lần so với luật thủ công), đạt độ chính xác gán khe 96,44% trên toàn bộ sáu kịch bản và 92,88% trên nhóm ba kịch bản chưa từng thấy (trong đó đạt 100,00% ở cả hai kịch bản viết tắt tiếng Việt lạ và nhiễu nặng 15%, chỉ riêng kịch bản ẩn hoàn toàn tên cột đạt 86,96% nhờ suy luận thuần phân phối thống kê và cặp cột).

Thứ ba, khi kết hợp System-1 phiên bản nâng cao với System-2 trong kiến trúc lai, hệ thống đạt độ chính xác gán ngữ nghĩa 97,83%, điểm trung bình điều hòa vĩ mô 97,22%, độ chính xác đơn vị đo 85,42% trên toàn bộ sáu kịch bản (vượt mức 83,33% của phương án chỉ dùng mô hình ngôn ngữ lớn toàn bảng) và đạt 87,50% độ chính xác đơn vị trên nhóm ba kịch bản chưa từng thấy, đồng thời giảm sai số hiệu chuẩn xuống còn 0,0296. Đặc biệt, chế độ lai đạt độ chính xác tuyệt đối 100,00% trên 5 trên 6 kịch bản, bao gồm cả kịch bản viết tắt tiếng Việt lạ và kịch bản có 15% nhiễu. Quan trọng hơn, cơ chế định tuyến theo độ bất định giúp cắt giảm tỷ lệ cột phải leo thang xuống chỉ còn 16,46% (giảm 83,54% số cột cần gọi mô hình ngôn ngữ lớn so với gọi toàn bảng) và giảm lượng token đầu ra trung bình từ 1.720,8 xuống còn 325,0 token mỗi bảng (tiết kiệm khoảng 81,1% chi phí sinh văn bản), trong khi độ chính xác gán khe chỉ chênh lệch 1,45 điểm phần trăm so với phương án gọi toàn bảng. Xét về độ trễ tường, chế độ lai (3,77 giây) thực tế nhanh hơn cả chế độ chỉ dùng mô hình ngôn ngữ lớn toàn bảng (4,26 giây) nhờ lượng token sinh ra ít hơn đáng kể dù thực hiện tuần tự hai cuộc gọi mạng; khi triển khai System-1 nội bộ trên phần cứng cục bộ, độ trễ tầng thứ nhất sẽ còn giảm mạnh hơn nữa.

**Khả năng mở rộng quy mô và tính bất biến chi phí tác tử.** Nhờ thiết kế lấy mẫu cố định ở tầng lập hồ sơ, số lần gọi tác tử, lượng token tiêu thụ và thời gian suy luận ánh xạ về mặt lý thuyết là hoàn toàn bất biến $O(1)$ khi quy mô bảng nguồn tăng từ 10.000 lên 1.000.000 bản ghi, trong khi thời gian biên dịch và nạp dữ liệu sang bốn bảng đích tăng tuyến tính theo băng thông cơ sở dữ liệu. Bảng 2 dưới đây tổng hợp kết quả đo đạc thực nghiệm mở rộng quy mô trên cơ sở dữ liệu quan hệ với chế độ lai (System-1 nâng cao kết hợp System-2).

| Quy mô bảng nguồn (số bản ghi) | Tổng bản ghi OMOP sinh ra | Thời gian nạp bảng thô (s) | Thời gian lập hồ sơ $O(1)$ (s) | Thời gian suy luận Tác tử lai (s) | Token Tác tử (vào / ra) | Thời gian biên dịch & chuyển đổi SQL (s) | Bộ nhớ đỉnh (MB) |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| 10.000 bản ghi | 100.423 | 0,066 | 0,103 | 2,627 | 19.612 / 116 | 0,905 | 314,5 |
| 100.000 bản ghi | 1.003.632 | 0,612 | 0,103 | 2,892 | 19.623 / 90 | 9,092 | 314,5 |
| 1.000.000 bản ghi | 10.034.174 | 6,374 | 0,142 | 2,759 | 19.627 / 104 | 142,175 | 314,5 |

Kết quả trên Bảng 2 xác nhận trọn vẹn giả thuyết thiết kế khi tăng quy mô dữ liệu đầu vào lên 100 lần (từ 10.000 bản ghi lên 1.000.000 bản ghi thô, tương ứng 10.034.174 bản ghi chuẩn đầu ra gồm 333.334 bệnh nhân, 1.000.000 chẩn đoán, 8.000.000 phép đo và 700.840 đơn thuốc). Thứ nhất, chi phí trí tuệ nhân tạo giữ nguyên bất biến theo $O(1)$: thời gian lập hồ sơ chỉ dao động trong khoảng 0,103 đến 0,142 giây, thời gian suy luận tác tử lai ổn định ở mức 2,627 đến 2,892 giây với lượng token gần như không đổi (khoảng 19,6 nghìn token đầu vào và 90 đến 116 token đầu ra, tỷ lệ leo thang 4,17%, độ chính xác gán khe đạt 100,00% ở cả ba mốc quy mô), và thời gian biên dịch truy vấn luôn dưới 0,10 mili-giây. Thứ hai, khâu nạp dữ liệu theo luồng đạt thông lượng ổn định 151,4 đến 163,5 nghìn bản ghi mỗi giây (6,374 giây cho 1 triệu dòng), còn khâu chuyển đổi sang kho chuẩn đạt thông lượng 70,6 nghìn bản ghi đích mỗi giây ở mốc 10 triệu bản ghi (142,175 giây). Đặc biệt, nhờ toàn bộ phép xoay bảng và chuẩn hóa được đẩy xuống thực thi theo tập hợp bên trong cơ sở dữ liệu thay vì nạp vào bộ nhớ ứng dụng, mức tiêu thụ bộ nhớ đỉnh của tiến trình điều phối giữ phẳng tuyệt đối ở mức 314,5 MB trên cả ba mốc quy mô.

### 2.5 Hạn chế và Hướng phát triển

Mặc dù kiến trúc Tác tử Hài hòa Lai Hai Tầng đã chứng minh được hiệu quả cân bằng giữa độ chính xác, tính hiệu chuẩn và chi phí suy luận trên bộ kiểm chuẩn sáu kịch bản, nghiên cứu vẫn tồn tại bốn giới hạn cốt lõi cần được giải quyết trước khi triển khai ở quy mô bệnh viện thực tế.

**Quyền riêng tư dữ liệu y tế khi gọi dịch vụ đám mây.** Hiện tại, dù hệ thống chỉ gửi hồ sơ thống kê tổng hợp cùng một số ít giá trị mẫu đại diện thay vì toàn bộ bảng dữ liệu bệnh nhân, việc truyền các mẫu giá trị từ hồ sơ bệnh án thật ra các giao diện dịch vụ đám mây bên ngoài vẫn tiềm ẩn rủi ro rò rỉ thông tin định danh cá nhân (đặc biệt ở các cột văn bản tự do hoặc mã định danh chưa ẩn danh hóa) và có thể vi phạm quy định bảo vệ dữ liệu y tế tại bệnh viện. Hướng khắc phục trực tiếp trong giai đoạn sản xuất là chuyển toàn bộ cả hai tầng sang mô hình trọng số mở triển khai nội bộ trong hạ tầng mạng kín của bệnh viện (on-premise), kết hợp cơ chế che mặt nạ các mẫu giá trị nhạy cảm trước khi lập hồ sơ.

**Giới hạn của dữ liệu kiểm chuẩn tổng hợp.** Toàn bộ thực nghiệm đánh giá hiện nay được thực hiện trên tập dữ liệu bệnh viện tổng hợp có kiểm soát lỗi. Dữ liệu bệnh viện thực tế thường phức tạp hơn nhiều với các cột ghép đa thông tin (ví dụ huyết áp ghi chung trong một chuỗi văn bản), đơn vị viết sai chính tả không nhất quán trong cùng một cột, mã bệnh hỗn hợp nhiều phiên bản và hiện tượng trôi phân phối theo mùa vụ hoặc thay đổi thiết bị xét nghiệm. Do đó, việc đánh giá lại độ chính xác, sai số hiệu chuẩn và tỷ lệ cảnh báo giả trên dữ liệu lâm sàng thực tế đã ẩn danh hóa cùng đội ngũ chuyên viên quản trị dữ liệu là bước nghiệm thu bắt buộc.

**Phạm vi bốn bảng lâm sàng cốt lõi.** Hệ thống hiện khóa phạm vi ánh xạ và kiểm định trong bốn bảng trọng tâm của mô hình OMOP CDM 5.4 (thông tin bệnh nhân, chẩn đoán, phép đo và đơn thuốc). Các thực thể quan trọng khác như lượt khám, giai đoạn quan sát và tử vong chưa nằm trong phạm vi xử lý, kéo theo việc chưa thể kiểm tra các quy tắc nhất quán theo chuỗi lượt khám hay tính hợp lý sau thời điểm tử vong. Mở rộng danh mục khe ngữ nghĩa sang nhóm bảng lượt khám và giai đoạn quan sát là hướng phát triển tự nhiên tiếp theo.

**Đối chiếu từ vựng chuẩn hóa chính thức.** Trong phiên bản hiện tại, việc ánh xạ mã chẩn đoán và đơn vị xét nghiệm mới dừng ở bảng tra cứu rút gọn phục vụ bài toán suy tim và chưa tích hợp kho từ vựng chuẩn hóa chính thức của cộng đồng OHDSI. Do đó, hệ thống chưa thể xác minh tính tồn tại, miền ngữ nghĩa, tính tiêu chuẩn hay hiệu lực thời gian của mã khái niệm ở quy mô toàn bệnh viện. Tích hợp từ vựng chuẩn hóa chính thức kết hợp dịch vụ đối chiếu khái niệm tự động có duyệt chuyên môn sẽ hoàn thiện chuỗi chuẩn hóa từ dữ liệu thô đến kho phân tích đạt chuẩn nghiên cứu đa trung tâm.

---

## Mục 3 - Phụ lục kỹ thuật (Appendix)

Phần phụ lục này lưu giữ toàn bộ chi tiết cài đặt mã nguồn, cấu hình mô hình, tham số ngưỡng, đặc tả bộ kịch bản kiểm chuẩn và câu lệnh tái lập thực nghiệm, tách biệt hoàn toàn khỏi thân báo cáo học thuật ở Mục 2.

### 3.1 Bảng ánh xạ thành phần kiến trúc sang tệp mã nguồn thực tế

| Thành phần kiến trúc | Đường dẫn tệp mã nguồn | Vai trò kỹ thuật chính |
| :--- | :--- | :--- |
| Bộ lập hồ sơ thống kê $O(1)$ | `agent/harmonizer/profiler.py` | Hàm `profile_dataframe()` và `profile_bronze_table()` lấy mẫu tối đa `sample_rows=1000`, tính phân vị, tỷ lệ regex (`_RE_ICD10`, `_RE_DATE_YMD`, `_RE_DATE_SLASH`, `_KNOWN_UNIT_TOKENS`) và `_compute_pairwise_hints()`. |
| Danh mục khe ngữ nghĩa | `agent/harmonizer/catalog.py` | Định nghĩa `SEMANTIC_SLOTS`, `UNIQUE_SLOT_NAMES`, `MEASUREMENT_SLOT_META`, chuẩn hóa chuỗi đơn vị ASCII (`normalize_ascii_unit()`). |
| Mô hình dữ liệu đặc tả | `agent/harmonizer/models.py` | Các schema Pydantic: `ColumnProfile`, `TableProfile`, `CandidateScore`, `ColumnMapping`, `HarmonizationMetrics`, `MappingSpec`. |
| Điều phối lai hai tầng | `agent/harmonizer/orchestrator.py` | Lớp `HarmonizationOrchestrator`, hàm `create_orchestrator_from_env()`, hợp nhất quyết định `_merge_llm_refinements()`, hậu kiểm chống trùng khe duy nhất `_resolve_unique_collisions()`. |
| Bộ giải gán toàn bảng | `agent/harmonizer/solver.py` | Hàm `solve_table_assignment()` dùng `scipy.optimize.linear_sum_assignment` trên ma trận chi phí `-log(p)`, hậu kiểm cặp cột `_apply_pairwise_checks()` và đánh cờ `needs_review`. |
| Giao diện backend System-1 & System-2 | `agent/harmonizer/backends/base.py`, `heuristic.py`, `decision_http.py`, `llm_backends.py` | `HeuristicDecisionBackend`, `JevDecisionBackend`, `KaggleDecisionHTTPBackend`, `GoogleAIStudioLLMBackend`, `OpenAICompatibleLLMBackend`. |
| Trình biên dịch SQL an toàn & Dry-run | `agent/harmonizer/sql_compiler.py` | `validate_mapping_spec()`, `compile_bronze_to_cdm_sql()` (sinh SQL PostgreSQL 16 với `CROSS JOIN LATERAL`, `_safe_int_expr`, `_safe_float_expr`, `_safe_date_expr`, `_calendar_guard`), `dry_run_preview()` trên `pg_temp.preview_*`. |
| Máy chủ mô hình quyết định cục bộ/Kaggle | `scripts/kaggle_decision_server.py` | Phục vụ mô hình quyết định trọng số mở (ví dụ `LiquidAI/d1-2B`) qua HTTP API. |
| Sinh dữ liệu phẳng đa bệnh viện | `generator/single_source.py` | Định nghĩa `SCHEMA_PRESETS` (5 preset) và `build_single_source_dataset()` tái sử dụng bộ tiêm lỗi từ `generator/generate.py`. |
| Giao diện duyệt Human-in-the-Loop | `apps/ingestion_tab.py`, `apps/app.py` | Giao diện Streamlit nạp tệp, chạy đề xuất ánh xạ, chỉnh sửa bảng ánh xạ, chạy thử cô lập và phê duyệt nạp vào `cdm.*`. |
| Bộ kiểm chuẩn Harmonizer | `benchmark/harmonization/eval_harmonizer.py` | Chạy đánh giá zero-leakage trên 6 kịch bản, xuất `summary_*.csv` và `details_*.json` vào `outputs/runs/harmonization_benchmark/`. |
| Bộ kiểm chuẩn mở rộng quy mô Harmonizer | `benchmark/harmonization/eval_scalability.py` | Đo thời gian nạp `COPY`, lập hồ sơ $O(1)$, suy luận Hybrid Agent, biên dịch & thực thi SQL sang 4 bảng `cdm.*` và `peak_rss_mb` ở quy mô `10K / 100K / 1M` bản ghi, xuất `scalability_*.csv` vào `outputs/runs/scalability_benchmark/`. |
| Bộ kiểm chuẩn mở rộng quy mô E2E | `benchmark/run_benchmark.py` | Đo thời gian 11 công đoạn pipeline cho quy mô $N$ bản ghi và ghi bảng `eval.benchmark_stages`. |
| Kiểm thử đơn vị & tích hợp | `tests/test_harmonizer.py`, `tests/test_harmonizer_e2e.py` | Kiểm thử profiler, solver, SQL compiler, xử lý lỗi đặc biệt và luồng end-to-end với PostgreSQL. |

### 3.2 Cấu hình mô hình, biến môi trường và các ngưỡng định tuyến

Các tham số điều phối được nạp qua biến môi trường (trong `.env` hoặc ghi đè lúc chạy tại `create_orchestrator_from_env()`):

- **Biến cấu hình System-1 (Decision Backend):**
  - `DECISION_BACKEND`: giá trị hỗ trợ `heuristic` (mặc định), `jev_api` / `liquid_api` (mô hình hiệu chuẩn `d1.2`, `d1.3-ultra`), hoặc `kaggle_http` (mô hình tự triển khai như `LiquidAI/d1-2B`).
  - `DECISION_API_URL`, `DECISION_API_KEY`, `DECISION_MODEL`.
- **Biến cấu hình System-2 (LLM Backend):**
  - `LLM_BACKEND`: giá trị hỗ trợ `google_ai_studio` (mặc định `gemini-3.5-flash-lite`) hoặc `openai_compatible` (mặc định `Gemma-4-31B-it` cho triển khai nội bộ / vLLM).
  - `GOOGLE_AI_STUDIO_API_KEY`, `LLM_API_URL`, `LLM_API_KEY`, `LLM_MODEL`.
- **Các ngưỡng tại Cổng định tuyến độ bất định (`solver.py` và `orchestrator.py`):**
  - Ngưỡng độ tin cậy khe ngữ nghĩa: `HARMONIZER_CONF_THRESHOLD = 0.80` (`assigned_prob < 0.80` -> `needs_review = True`).
  - Ngưỡng biên phân biệt Top-1 / Top-2: `HARMONIZER_MARGIN_THRESHOLD = 0.20` (`margin < 0.20` -> `needs_review = True`).
  - Ngưỡng bỏ qua mơ hồ (`ambiguous_ignore`): gán `unmapped_ignore` nhưng `ranked[1][1] > 0.25` và `ranked[0][0] != "unmapped_ignore"`.
  - Ngưỡng độ tin cậy đơn vị đo (`unit_uncertain`): với khe phép đo có nhiều hơn 1 đơn vị cho phép, `unit_conf < 0.65`.
  - Ngưỡng độ tin cậy định dạng ngày (`date_uncertain`): với khe kiểu ngày, `date_conf < 0.70`.
  - Ngưỡng xung đột cặp cột (`in_conflict`): bị hoán vị tại `_apply_pairwise_checks()` (huyết áp `gt_rate >= 0.95` và tỷ lệ trung vị `0.45..0.85`; khoảng tham chiếu `low < high >= 0.95`; ngày tháng `ordered >= 0.90`).
- **Thông số lấy mẫu cố định:**
  - `profiler.py`: `sample_rows = 1000`.
  - `sql_compiler.py` (`dry_run_preview`): `sample_rows = 200`, `preview_rows = 15`, bảng tạm `pg_temp.preview_{person,condition_occurrence,measurement,drug_exposure}` với `ON COMMIT DROP`.

### 3.3 Danh mục 5 presets, 1 kịch bản nhiễu 15% và truy xuất tệp benchmark

Bộ kiểm chuẩn tại `benchmark/harmonization/eval_harmonizer.py` đánh giá trên 6 kịch bản (mỗi kịch bản `n=1000` bản ghi):

| Mã kịch bản (`case`) | Preset gốc | Số cột | Định dạng ngày | Mã giới tính | Đơn vị xét nghiệm chính | Đặc điểm kiểm thử nổi bật |
| :--- | :--- | :---: | :---: | :---: | :--- | :--- |
| `vn_hospital` | `vn_hospital` | 24 | `DD/MM/YYYY` | `NAM_NU` (`Nam`/`Nu`) | `mg/dL`, `pg/mL`, `mmol/L`, `/min` | Tên cột tiếng Việt chuẩn, có thêm cột nhiễu khoa phòng `khoa_dieu_tri`. |
| `eu_si_hospital` | `eu_si_hospital` | 23 | `YYYY-MM-DD` | `M_F` (`M`/`F`) | `umol/L`, `ng/L`, `mmol/L`, `/min` | Tên cột tiếng Anh theo chuẩn đơn vị SI quốc tế. |
| `compact_jsonl` | `compact_jsonl` | 23 | `YYYY-MM-DD` | `NUM_1_2` (`1`/`2`) | `mg/dL`, `ng/L`, `mEq/L`, `bpm` | Tên cột rút gọn (`pid`, `yob`, `hr`, `sbp`, `dbp`), ICD-10 bỏ dấu chấm (`I509`). |
| `unseen_vn_abbrev` | `unseen_vn_abbrev` | 24 | `DD/MM/YYYY` | `NAM_NU` | `umol/L`, `pg/mL`, `mEq/L`, `bpm` | Từ viết tắt tiếng Việt lạ chưa thấy (`pstm`, `cre_ht`, `ha_tt`, `ha_ttr`, `phong_ban`). |
| `header_blind` | `header_blind` | 23 | `YYYY-MM-DD` | `M_F` | `umol/L`, `pg/mL`, `mmol/L`, `/min` | Ẩn toàn bộ tên cột thành `c01..c23`, kiểm tra suy luận thuần thống kê và cặp cột. |
| `unseen_vn_abbrev_dirty15` | `unseen_vn_abbrev` | 24 | `DD/MM/YYYY` | `NAM_NU` | `umol/L`, `pg/mL`, `mEq/L`, `bpm` | Như `unseen_vn_abbrev` (`seed+1`) nhưng tiêm nhiễu mạnh: `missing=0.15`, `range=0.05`, `unit=0.05`, `temporal=0.03`, `coding=0.03`, `outlier=0.03`, `duplicate=0.03`. |

**Nguồn số liệu đã xác minh dùng cho Bảng 1 và Bảng 2 (Mục 2.4):**
- `outputs/runs/harmonization_benchmark/summary_20261209_021622.csv`: các chế độ `heuristic`, `hybrid` (`heuristic` + `google_ai_studio:gemini-3.5-flash-lite`) và `llm_only` (`google_ai_studio:gemini-3.5-flash-lite`).
- `outputs/runs/harmonization_benchmark/summary_20261209_021711.csv`: các chế độ `decision_only` và `hybrid` với `liquid_api:d1.2` (+ `google_ai_studio:gemini-3.5-flash-lite`).
- `outputs/runs/harmonization_benchmark/summary_20261209_021823.csv`: các chế độ `decision_only` và `hybrid` với `liquid_api:d1.3-ultra` (+ `google_ai_studio:gemini-3.5-flash-lite`).
- `outputs/runs/scalability_benchmark/scalability_20261209_022017.csv`: kết quả mở rộng quy mô `10.000 -> 100.000 -> 1.000.000` bản ghi thô (`100.423 -> 1.003.632 -> 10.034.174` bản ghi OMOP CDM) với `liquid_api:d1.3-ultra` + `google_ai_studio:gemini-3.5-flash-lite`.

### 3.4 Lệnh tái lập kiểm thử và benchmark

```bash
# 1. Chạy bộ kiểm thử đơn vị cho Harmonization Agent (profiler, solver, sql_compiler)
pytest tests/test_harmonizer.py -v

# 2. Chạy kiểm thử tích hợp end-to-end với PostgreSQL (dry-run + nạp 4 bảng cdm.*)
pytest tests/test_harmonizer_e2e.py -v

# 3. Chạy benchmark zero-leakage cho các chế độ heuristic, hybrid và llm_only
python benchmark/harmonization/eval_harmonizer.py \
  --modes heuristic hybrid llm_only \
  --n 1000 --seed 42

# 4. Chạy benchmark với System-1 Decision API (ví dụ d1.3-ultra) và System-2 LLM
DECISION_BACKEND=liquid_api DECISION_MODEL=d1.3-ultra \
python benchmark/harmonization/eval_harmonizer.py \
  --modes decision_only hybrid \
  --n 1000 --seed 42

# 5. Chạy benchmark mở rộng quy mô Harmonization + SQL Transform (10K / 100K / 1M bản ghi)
DECISION_BACKEND=liquid_api DECISION_MODEL=d1.3-ultra \
python benchmark/harmonization/eval_scalability.py \
  --scales 10000 100000 1000000

# 6. Chạy benchmark mở rộng quy mô toàn pipeline (10K / 100K / 1M bản ghi)
python benchmark/run_benchmark.py --n 10000 --label n10k
python benchmark/run_benchmark.py --n 100000 --label n100k
python benchmark/run_benchmark.py --n 1000000 --label n1m
```
