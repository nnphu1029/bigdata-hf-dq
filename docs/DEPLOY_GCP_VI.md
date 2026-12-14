# Triển khai bản demo trên Google Cloud

Cloud Run chạy Streamlit. Cloud SQL for PostgreSQL 16 lưu dữ liệu Bronze, CDM, lịch sử DQ và các bản phát hành Gold. Hướng dẫn dùng `asia-southeast1` (Singapore), giữ Cloud Run sau lớp xác thực IAM và dùng dữ liệu giả lập cho demo. [Kết nối Cloud Run với Cloud SQL](https://docs.cloud.google.com/sql/docs/postgres/connect-run)

## Chuẩn bị project

Đăng nhập Google Cloud CLI bằng `gcloud auth login`. Chọn project đã bật billing. Cloud SQL tính phí khi instance chạy, kể cả khi ứng dụng Cloud Run không có người dùng. [Giá Cloud SQL](https://cloud.google.com/sql/pricing)

Từ thư mục gốc repo, đặt các biến sau trong PowerShell. Thay tên instance, database, tài khoản và secret nếu dùng tài nguyên có sẵn.

```powershell
$HfProject = 'your-project-id'
$HfRegion = 'asia-southeast1'
$HfService = 'hf-dq'
$HfSqlInstance = 'hf-dq-postgres'
$HfDatabase = 'hfregistry'
$HfDbUser = 'hf'
$HfSecret = 'hf-dq-postgres-password'
$HfIdentity = 'hf-dq-run'
$HfServiceAccount = "$HfIdentity@$HfProject.iam.gserviceaccount.com"

gcloud services enable run.googleapis.com cloudbuild.googleapis.com artifactregistry.googleapis.com `
  compute.googleapis.com sqladmin.googleapis.com secretmanager.googleapis.com --project=$HfProject
```

Nếu cần instance mới cho demo, tạo Cloud SQL Enterprise với PostgreSQL 16, cấu hình shared core và 10 GB dung lượng. Mẫu dưới đây dùng kết nối Cloud SQL tích hợp qua public IP của instance với Cloud SQL Auth Proxy. Để danh sách **Authorized networks** trống. [Tạo instance PostgreSQL](https://docs.cloud.google.com/sql/docs/postgres/create-instance) · [Kết nối qua Unix socket](https://docs.cloud.google.com/sql/docs/postgres/connect-run#connect_with_unix_sockets)

```powershell
gcloud sql instances create $HfSqlInstance --project=$HfProject --region=$HfRegion `
  --database-version=POSTGRES_16 --edition=enterprise --tier=db-f1-micro `
  --storage-type=SSD --storage-size=10GB
gcloud sql databases create $HfDatabase --instance=$HfSqlInstance --project=$HfProject
```

Trong Google Cloud Console, tạo PostgreSQL user `$HfDbUser` và lưu mật khẩu của tài khoản đó vào secret `$HfSecret` trong Secret Manager. Dùng tài khoản chủ sở hữu database để cấp quyền tạo schema cho user ứng dụng. Với tên mặc định, lệnh SQL là `GRANT CREATE ON DATABASE hfregistry TO hf;`. [Quản lý người dùng PostgreSQL](https://docs.cloud.google.com/sql/docs/postgres/create-manage-users) · [Tạo secret](https://docs.cloud.google.com/secret-manager/docs/creating-and-accessing-secrets)

Tạo service account cho ứng dụng và cấp quyền kết nối Cloud SQL và đọc đúng secret trên. Tài khoản deploy cần quyền sử dụng service account này. Tài khoản build của project cần quyền `roles/run.builder` để build từ source. [Quyền triển khai từ source](https://docs.cloud.google.com/run/docs/deploying-source-code) · [Cấu hình secret cho Cloud Run](https://docs.cloud.google.com/run/docs/configuring/services/secrets)

```powershell
gcloud iam service-accounts create $HfIdentity --project=$HfProject
gcloud projects add-iam-policy-binding $HfProject `
  --member="serviceAccount:$HfServiceAccount" --role=roles/cloudsql.client
gcloud secrets add-iam-policy-binding $HfSecret --project=$HfProject `
  --member="serviceAccount:$HfServiceAccount" --role=roles/secretmanager.secretAccessor
```

## Deploy và kiểm tra

`gcloud meta list-files-for-upload` cho biết chính xác danh sách file được gửi đi. Dockerfile khởi tạo schema khi container start và chạy Streamlit trên cổng `PORT` do Cloud Run cấp. Chế độ heuristic dùng được với dữ liệu giả lập mà không cần API key.

```powershell
$HfConnection = gcloud sql instances describe $HfSqlInstance --project=$HfProject --format='value(connectionName)'
if ($LASTEXITCODE -ne 0 -or -not $HfConnection) { throw 'Không lấy được Cloud SQL connection name.' }

gcloud run deploy $HfService --project=$HfProject --region=$HfRegion --source=. `
  --service-account=$HfServiceAccount --no-allow-unauthenticated --invoker-iam-check `
  --execution-environment=gen2 --add-cloudsql-instances=$HfConnection `
  --set-env-vars="POSTGRES_HOST=/cloudsql/$HfConnection,POSTGRES_PORT=5432,POSTGRES_DB=$HfDatabase,POSTGRES_USER=$HfDbUser,HARMONIZER_MODE=heuristic,DECISION_BACKEND=heuristic,LLM_BACKEND=none" `
  --set-secrets="POSTGRES_PASSWORD=${HfSecret}:1" `
  --cpu=1 --memory=2Gi --max=1 --timeout=3600 --no-cpu-throttling
```

Để kiểm tra bằng trình duyệt, dùng tài khoản có quyền `roles/run.invoker` trên dịch vụ và mở `http://127.0.0.1:8080` sau khi chạy proxy. Vào **Nạp & Harmonize**, sinh một lô dữ liệu giả lập nhỏ rồi kiểm tra kết quả DQ trên **Dashboard**. [Truy cập Cloud Run qua proxy xác thực](https://docs.cloud.google.com/run/docs/authenticating/developers)

```powershell
gcloud run services proxy $HfService --project=$HfProject --region=$HfRegion --port=8080
```

Cloud Run dùng tối đa một instance vì trạng thái tiến trình DQ hiện nằm trong bộ nhớ của ứng dụng. CPU vẫn khả dụng ngoài request khi instance đang chạy. Một đợt scale về 0 hoặc lần khởi động lại có thể ngắt tác vụ đang chạy và làm mất các tệp kết quả cục bộ trong `outputs/runs/`. Dữ liệu đã ghi vào Cloud SQL được giữ lại. [Cấp CPU theo instance](https://docs.cloud.google.com/run/docs/configuring/billing-settings) · [Hệ thống tệp Cloud Run](https://docs.cloud.google.com/run/docs/container-contract#filesystem)
