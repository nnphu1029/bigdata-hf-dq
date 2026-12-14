# Chạy gói HF DQ trên một VM

Gói chạy trên một máy Linux có Docker Engine và Docker Compose. Compose khởi động một giao diện Streamlit, một worker và PostgreSQL 16. Giao diện ở chế độ quản trị lô, dùng chung một cổng cho việc nhận file, duyệt và phát hành. PostgreSQL và các tệp kết quả DQ có volume riêng. Gói này dành cho demo dữ liệu giả lập.

## Khởi động trên VM

Chuyển file nén lên VM, giải nén và vào thư mục `hf-dq-cloud`. Trong thư mục đó, tạo `.env` riêng cho VM.

```bash
cp .env.example .env
chmod 600 .env
```

Đặt `POSTGRES_PASSWORD` riêng trước lần khởi động đầu tiên. Để chạy demo offline, dùng `DECISION_BACKEND=heuristic` và `LLM_BACKEND=none`. Compose dùng địa chỉ nội bộ của container PostgreSQL và tự áp dụng `HF_REGISTRY_MODE=1`. Nếu dùng một file môi trường khác, đặt cùng đường dẫn cho `HF_ENV_FILE` và `docker compose --env-file`.

```bash
docker compose -f docker-compose.cloud.yml up -d --build --wait
docker compose -f docker-compose.cloud.yml ps
```

Giao diện mặc định nghe tại `127.0.0.1:8501` của VM. Với VM truy cập qua SSH, mở tunnel từ máy của bạn rồi vào `http://127.0.0.1:8501`.

```bash
ssh -N -L 8501:127.0.0.1:8501 user@vm
```

Nếu cần truy cập từ trình duyệt trên điện thoại hoặc máy khác, đặt một cổng HTTPS có xác thực phía trước giao diện. Compose chỉ công bố cổng web, còn PostgreSQL nằm trong mạng Docker.

## Kiểm tra luồng trên VM

Mở tab **Sinh dữ liệu giả lập**, gửi một lô của A và một lô của B. Bấm **Cập nhật trạng thái**, chọn từng lô, chạy thử ánh xạ và xác nhận. Worker tự lấy việc tiếp theo từ hàng đợi. Sau khi DQ hoàn tất, có thể duyệt đề xuất và phát hành dữ liệu đủ điều kiện vào Gold chung.

```bash
docker compose -f docker-compose.cloud.yml logs --tail 100 worker
docker compose -f docker-compose.cloud.yml exec app python -m hf_omop_demo.registry_batches --list
```

Dừng bằng `docker compose -f docker-compose.cloud.yml down` để giữ volume. Khi nâng phiên bản, giải nén bản mới, giữ nguyên `.env` của VM và chạy lại `up -d --build --wait` với cùng tên project Compose. Lưu bản sao lưu PostgreSQL trước khi thay đổi hoặc di chuyển VM.
