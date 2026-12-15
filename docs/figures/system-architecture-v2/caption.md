## English

**Data quality and harmonization in the Vietnam Heart Failure Registry.** (a) Hospitals supply flat tables with different schemas. The system retains the raw data in Bronze and checks four linked OMOP CDM 5.4 tables in Silver. (b) The harmonization agent scores candidate mappings and solves a global assignment problem. In hybrid mode, only flagged columns are sent to the language model. A reviewer checks the mapping and an isolated trial load before confirming the import. (c) Each data quality (DQ) run produces new proposals for review. Only approved changes can modify Silver. The dashed arrow marks the required DQ rerun after a correction or rollback. (d) PostgreSQL checks the latest run against the data revision and audit ledger, blocks release on unresolved run-wide errors, and enforces the minimum share of eligible patients. A reviewer can then release eligible records to Gold.

## Tiếng Việt

**Kiểm soát chất lượng và chuẩn hóa dữ liệu trong hệ thống đăng ký suy tim Việt Nam.** (a) Các bệnh viện cung cấp bảng dữ liệu có cấu trúc khác nhau. Hệ thống lưu dữ liệu gốc ở Bronze và kiểm tra bốn bảng liên kết theo OMOP CDM 5.4 ở Silver. (b) Agent chuẩn hóa chấm điểm các ánh xạ ứng viên và giải bài toán gán tối ưu toàn cục. Ở chế độ hybrid, chỉ những cột cần xem xét thêm mới được chuyển cho mô hình ngôn ngữ. Người duyệt kiểm tra ánh xạ và kết quả nạp thử trong môi trường cô lập trước khi xác nhận nạp dữ liệu. (c) Mỗi lần kiểm tra chất lượng dữ liệu (DQ) tạo một tập đề xuất mới. Chỉ những thay đổi đã được duyệt mới có thể ghi vào Silver. Mũi tên nét đứt biểu thị yêu cầu chạy lại DQ sau khi sửa hoặc hoàn tác. (d) PostgreSQL đối chiếu lần kiểm tra mới nhất với phiên bản dữ liệu và nhật ký hiệu chỉnh, chặn phát hành khi còn lỗi ảnh hưởng toàn đợt và kiểm tra ngưỡng tỷ lệ bệnh nhân đủ điều kiện. Khi đạt yêu cầu, người duyệt có thể phát hành các hồ sơ đủ điều kiện lên Gold.

## Ghi chú biên tập

- Ma trận ánh xạ và ví dụ đổi chỗ cận dưới, cận trên từ (80, 20) thành (20, 80) chỉ minh họa cơ chế. Các giá trị này không đại diện cho số liệu bệnh nhân hay kết quả thực nghiệm.
- System-2 có thể nhận các cột có độ tin cậy thấp, chênh lệch điểm nhỏ, ánh xạ xung đột hoặc thông tin về đơn vị và định dạng ngày chưa đủ rõ.
- Từ chối hoặc chấp nhận rủi ro có lý do đều giữ nguyên dữ liệu. Cơ chế khóa và kiểm tra lạc quan đối chiếu giá trị hoặc ảnh chụp bản ghi trước khi ghi. Nhật ký bảo toàn nội dung hiệu chỉnh, chỉ cho phép bổ sung thời điểm và người hoàn tác.
- Cổng phát hành yêu cầu ít nhất một bệnh nhân đủ điều kiện. Bệnh nhân có phát hiện nghiêm trọng hơn mức INFO bị loại. Lỗi ERROR hoặc CRITICAL không gắn với bệnh nhân cụ thể chặn toàn bộ đợt phát hành.
