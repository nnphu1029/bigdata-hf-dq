# Log pipeline lịch sử

Lưu trữ 22 log trước đây nằm trực tiếp trong `logs/`, chia theo quy mô:

- `n100k/`: 11 log của các bước sinh dữ liệu, Bronze, Silver/OMOP, kiểm tra,
  đề xuất sửa và đánh giá.
- `n1m/`: 11 log tương ứng cho mức 1 triệu bản ghi.

Tên và nội dung file được giữ nguyên; hash SHA-256 đã được đối chiếu khi di chuyển.
Các đường dẫn ghi trong nội dung log là đường dẫn ở thời điểm chạy lịch sử.
Không suy ra khả năng tái lập với mã hiện tại chỉ từ các log này.

Kết quả benchmark hiện tại: [mục lục benchmark](../../../docs/benchmarks/README.md).
