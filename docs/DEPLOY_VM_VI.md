# Chạy gói HF DQ trên một VM

Gói chạy trên một máy Linux có Docker Engine và Docker Compose. Compose khởi động một giao diện Streamlit, một worker và PostgreSQL 16. Giao diện mặc định có bốn trang Nạp & Harmonize, Dashboard, Duyệt & Gold và Benchmark. PostgreSQL và các tệp kết quả DQ có volume riêng. Gói này dành cho demo dữ liệu giả lập.

## Khởi động trên VM

Chuyển file nén lên VM, giải nén và vào thư mục `hf-dq-cloud`. Trong thư mục đó, tạo `.env` riêng cho VM.

```bash
cp .env.example .env
chmod 600 .env
```

Đặt `POSTGRES_PASSWORD` riêng trước lần khởi động đầu tiên. Để chạy demo offline, dùng `DECISION_BACKEND=heuristic` và `LLM_BACKEND=none`. Compose dùng địa chỉ nội bộ của container PostgreSQL. Đặt `HF_REGISTRY_MODE=0` để dùng giao diện bốn trang, hoặc `HF_REGISTRY_MODE=1` để dùng màn hình quản trị lô. Nếu dùng một file môi trường khác, đặt cùng đường dẫn cho `HF_ENV_FILE` và `docker compose --env-file`.

```bash
docker compose -f docker-compose.cloud.yml up -d --build --wait
docker compose -f docker-compose.cloud.yml ps
```

Giao diện mặc định nghe tại `127.0.0.1:8501` của VM. Với VM truy cập qua SSH, mở tunnel từ máy của bạn rồi vào `http://127.0.0.1:8501`.

```bash
ssh -N -L 8501:127.0.0.1:8501 user@vm
```

## Mở cổng cho người dùng bên ngoài

Để mở trực tiếp cổng 8501 cho demo, sửa hai dòng sau trong `.env` trên VM rồi tạo lại container ứng dụng. Docker sẽ nhận kết nối trên mọi giao diện mạng của VM. [Công bố cổng Docker](https://docs.docker.com/engine/network/port-publishing/)

```dotenv
HF_WEB_BIND=0.0.0.0
HF_WEB_PORT=8501
```

```bash
docker compose -f docker-compose.cloud.yml up -d --no-deps app
docker compose -f docker-compose.cloud.yml port app 8080
curl --fail http://127.0.0.1:8501/_stcore/health
```

Trên Google Cloud, VM cần external IP và một firewall rule cho phép TCP 8501. Trong Cloud Shell, thay các giá trị project, VM, zone và network bên dưới bằng thông tin thực tế. Rule chỉ áp dụng cho VM được gắn tag `hf-dq-web`. [Firewall Google Cloud](https://docs.cloud.google.com/sdk/gcloud/reference/compute/firewall-rules/create)

```bash
gcloud compute instances add-tags TEN_VM --project=PROJECT_ID --zone=ZONE --tags=hf-dq-web
gcloud compute firewall-rules create hf-dq-allow-web --project=PROJECT_ID --network=TEN_NETWORK --allow=tcp:8501 --source-ranges=0.0.0.0/0 --target-tags=hf-dq-web
```

Người dùng mở `http://EXTERNAL_IP:8501`. Nếu VM dùng firewall hệ điều hành hoặc chính sách mạng của tổ chức, cần cho phép TCP 8501 tại lớp đó.

Cổng này cung cấp giao diện quản trị lô đang có, gồm dữ liệu và thao tác duyệt/phát hành cho mọi người truy cập. Mở trực tiếp phù hợp demo dữ liệu giả lập. Khi cần tài khoản truy cập hoặc dữ liệu riêng tư, đặt HTTPS có xác thực phía trước giao diện.

## Kiểm tra luồng trên VM

Trong chế độ mặc định, mở **Nạp & Harmonize**, nạp hoặc sinh một nguồn giả lập, duyệt ánh xạ và xác nhận nạp CDM. Vào **Dashboard** để xem DQ, sau đó vào **Duyệt & Gold** để duyệt kết quả.

Nếu bật `HF_REGISTRY_MODE=1`, mở tab **Sinh dữ liệu giả lập**, gửi một lô của A và một lô của B. Bấm **Cập nhật trạng thái**, chọn từng lô, chạy thử ánh xạ và xác nhận. Worker tự lấy việc tiếp theo từ hàng đợi. Sau khi DQ hoàn tất, có thể duyệt đề xuất và phát hành dữ liệu đủ điều kiện vào Gold chung.

```bash
docker compose -f docker-compose.cloud.yml logs --tail 100 worker
docker compose -f docker-compose.cloud.yml exec app python -m hf_omop_demo.registry_batches --list
```

Dừng bằng `docker compose -f docker-compose.cloud.yml down` để giữ volume. Khi nâng phiên bản, giải nén bản mới, giữ nguyên `.env` của VM và chạy lại `up -d --build --wait` với cùng tên project Compose. Lưu bản sao lưu PostgreSQL trước khi thay đổi hoặc di chuyển VM.
