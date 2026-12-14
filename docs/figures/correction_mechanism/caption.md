## English

**Figure 3. Correction safeguards in the Vietnam Heart Failure Registry.** (A) Each data quality (DQ) run requires fresh review. Deterministic rules propose a range swap (1) or capture both rows before proposing to delete an exact duplicate (2). Under the default policy, the optional Gemini 3.5 Flash-Lite advisor only explains proposals. (B) After human approval, the agent checks the current values or snapshots and commits changes and their audit records together. A failed guard aborts the transaction. Partial coverage means that some issues in the group remain unaddressed. A correction or subsequent rollback invalidates the previous DQ assessment and blocks Gold release pending reassessment.

## Tiếng Việt

**Hình 3. Cơ chế bảo vệ dữ liệu khi hiệu chỉnh trong hệ thống đăng ký suy tim Việt Nam.** (A) Sau mỗi lần kiểm tra chất lượng dữ liệu (DQ), người duyệt phải xem xét lại các đề xuất. Hai ví dụ minh họa cách bộ quy tắc đề xuất hoán đổi hai cận bị đảo (1) hoặc lưu ảnh chụp cả hai dòng trước khi đề xuất xóa một dòng trùng (2). Theo cấu hình mặc định, nếu được bật, Gemini 3.5 Flash-Lite chỉ giải thích đề xuất. (B) Khi đề xuất được duyệt, agent đối chiếu dữ liệu hiện tại với giá trị cũ hoặc ảnh chụp rồi ghi thay đổi và nhật ký trong cùng một giao dịch. Nếu đối chiếu thất bại, hệ thống hủy toàn bộ giao dịch. Trạng thái áp dụng một phần cho biết vẫn còn lỗi trong nhóm chưa được xử lý. Cả việc hiệu chỉnh và hoàn tác sau đó đều làm mất hiệu lực kết quả DQ trước đó và chặn phát hành Gold cho đến khi đánh giá lại.

## Ghi chú biên tập

- Hai ví dụ UPDATE và DELETE chỉ minh họa cơ chế. Các giá trị trong hình không phải dữ liệu bệnh nhân hay kết quả thực nghiệm.
- Hai dòng trùng phải giống nhau ở mọi cột trừ khóa chính. Khi áp dụng, từng dòng phải khớp với ảnh chụp của chính nó, kể cả khóa chính.
- UPDATE bỏ qua ô đã bằng giá trị đích. Nếu mọi thao tác đều bị bỏ qua, hệ thống không ghi nhận đề xuất là đã áp dụng.
- Trigger cấm xóa bản ghi nhật ký và chỉ cho phép cập nhật thời điểm cùng người hoàn tác. Chạy lại DQ là điều kiện cần để xét phát hành Gold. Các điều kiện còn lại ở Hình 1 vẫn phải được đáp ứng.
