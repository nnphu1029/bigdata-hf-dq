CREATE SCHEMA IF NOT EXISTS bronze;     -- dữ liệu thô từ bệnh viện
CREATE SCHEMA IF NOT EXISTS silver;     -- dữ liệu đã chuẩn hóa
CREATE SCHEMA IF NOT EXISTS dq;         -- kết quả phát hiện lỗi
CREATE SCHEMA IF NOT EXISTS proposals;  -- đề xuất sửa của Agent
CREATE SCHEMA IF NOT EXISTS gold;       -- dữ liệu đã duyệt
CREATE SCHEMA IF NOT EXISTS audit;      -- nhật ký
CREATE SCHEMA IF NOT EXISTS eval;       -- ground truth + kết quả đánh giá
