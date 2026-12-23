# MedHarmoniQ — Registry Data Quality & Harmonization

MedHarmoniQ là prototype kiểm soát chất lượng và hài hòa dữ liệu suy tim theo OMOP CDM 5.4. README này là điểm bắt đầu để tìm mã nguồn, cấu trúc thư mục và tài liệu của dự án. Tên module Python `hf_omop_demo` và tên dịch vụ/volume được giữ để tương thích với dữ liệu hiện có.

## Khởi động nhanh trên Windows

1. Giải nén toàn bộ mã nguồn hoặc clone repository. Mở Docker Desktop và chờ Docker sẵn sàng.
2. Mở PowerShell tại thư mục chứa [Start-MedHarmoniQ.ps1](Start-MedHarmoniQ.ps1) và `docker-compose.cloud.yml`.
3. Chạy lệnh sau.

```powershell
.\Start-MedHarmoniQ.ps1
```

Script dùng dự án Docker Compose `medharmoniq-demo` và cấu hình `.env.demo`. Script build ứng dụng, khởi động PostgreSQL, chạy ba kiểm thử tích hợp trên cơ sở dữ liệu tạm rồi khởi động `app` và `worker`. Nếu một bước thất bại, xem thông báo lỗi đầu tiên trong PowerShell.

Khi các dịch vụ đã sẵn sàng, mở <http://localhost:8501> nếu dùng cổng mặc định. Chọn **＋ Lô mới** trên thanh bên. Script bật giao diện hợp nhất với `HF_REGISTRY_MODE=2`. Mỗi máy chạy Docker riêng có dữ liệu riêng. Để xem cùng một lô, cả nhóm cần truy cập cùng một hệ thống.

**Nếu đã có dữ liệu**, giữ lại `.env.demo` và các volume hiện có. Không đưa tệp chứa mật khẩu lên GitHub. Lệnh `docker compose up` dùng cấu hình mặc định của dự án và chỉ khởi động PostgreSQL.

[Hướng dẫn sử dụng và xử lý lỗi](HUONG_DAN_GOLD.md) · [Phạm vi kiểm thử](Bao_cao_Gold.md)

## Cấu trúc hiện tại

```text
bigdata-hf-dq/
├── README.md                   # Tổng quan, cấu trúc và mục lục tài liệu
├── Start-MedHarmoniQ.ps1       # Khởi động hệ thống trên Windows
├── Dockerfile                  # Image Python 3.11
├── docker-compose.yml          # PostgreSQL local
├── docker-compose.cloud.yml    # App + worker + PostgreSQL trên VM
├── deploy/ansible/             # Playbook và inventory/env mẫu; hướng dẫn bên dưới
├── docs/
│   ├── solution-specification.pdf
│   ├── deployment-architecture.md
│   ├── *-vi.md                 # Thiết kế, vận hành, đối chiếu tiếng Việt
│   ├── benchmarks/             # Thiết kế và báo cáo benchmark
│   ├── diagrams/{svg,png,pdf}/ # Sáu sơ đồ thiết kế được giữ lại
│   └── figures/                # system-architecture-v2, harmonization-mechanism,
│                              # correction-mechanism, registry-challenges
├── src/                       # Apps, agents, pipeline, SQL, generator, benchmark
├── config/                    # Định nghĩa phép đo và ánh xạ đơn vị
├── tests/                     # Kiểm thử
└── outputs/                   # Kết quả, manifest và log của từng lần chạy
```

## Quy ước tên

- Tài liệu và thư mục hình dùng tiếng Anh ASCII `lower-kebab-case`, ví dụ `solution-specification.pdf`, `correction-agent-vi.md`, `system-architecture-v2/`.
- Giữ tên chuẩn `README.md`, `Dockerfile` và tên cấu hình mà công cụ đang sử dụng. `-vi` chỉ ngôn ngữ tài liệu tiếng Việt.
- Sơ đồ đánh số `01-use-case.svg`; cùng sơ đồ có chung tên gốc giữa SVG, PNG và PDF. Trong thư mục figure, dùng `figure.svg`, `figure.png`, `figure.pdf` và `caption.md` khi có đủ các bản.
- Không đổi tên package/module Python, schema SQL, tệp kết quả hoặc run ID; các tên này được source và bằng chứng benchmark tham chiếu.
- Đã loại bỏ ba bản xuất của sơ đồ deployment cũ (`07_component_deployment`), thay bằng `deployment-architecture.md`. Không có thư mục `logs/` riêng; log benchmark nằm cùng kết quả dưới `outputs/runs/`.

## Build, triển khai và sử dụng

- [Cài đặt và chạy local](#local).
- [Triển khai Docker Compose trên VM](#docker-compose-vm).
- [Cloud: triển khai tự động bằng Ansible](#ansible).
- [Đặc tả giải pháp](docs/solution-specification.pdf) là tài liệu tham chiếu.

<a id="local"></a>
### Cài đặt và chạy local

Để dùng giao diện hợp nhất khi chạy Python ngoài Docker, sau khi cấu hình PostgreSQL hãy đặt `$env:HF_REGISTRY_MODE = "2"` ở PowerShell chạy Streamlit. Trong cửa sổ PowerShell thứ hai cùng thư mục, chạy `.venv/Scripts/python.exe -m hf_omop_demo.registry_batches` với cùng cấu hình PostgreSQL. Cách chạy Streamlit riêng bên dưới mặc định mở giao diện cũ nếu không đặt biến.

Yêu cầu Python 3.10+ và Docker Compose; Dockerfile dùng Python 3.11, PostgreSQL dùng phiên bản 16. Chạy các lệnh sau từ thư mục gốc dự án trên PowerShell:

```powershell
python -m venv .venv
.venv/Scripts/python.exe -m pip install -r requirements.txt
.venv/Scripts/python.exe -m pip install -e .
if (!(Test-Path .env)) { Copy-Item .env.example .env }
```

Trong `.env`, đặt `POSTGRES_HOST=localhost`, `DECISION_BACKEND=heuristic`, `HARMONIZER_MODE=heuristic` và `LLM_BACKEND=none` để chạy không gọi API sau khi cài các thư viện. Sau đó:

```powershell
docker compose up -d --wait postgres
.venv/Scripts/python.exe src/scripts/init_database.py
.venv/Scripts/python.exe -m streamlit run src/apps/review_app.py
```

Trên Linux/macOS, dùng `python3` và thay `.venv/Scripts/python.exe` bằng `.venv/bin/python`; sao chép `.env.example` thành `.env` nếu chưa có. Mở <http://localhost:8501>, nạp dữ liệu, duyệt mapping và dry-run, import CDM, kiểm tra DQ, duyệt đề xuất sửa rồi chạy lại DQ. Phát hành Gold cần thao tác duyệt rõ ràng. Chỉ khởi tạo database mới; không chạy script seed/reset trên database có dữ liệu cần giữ.

## Benchmark

[Danh mục benchmark và kết quả chính](docs/benchmarks/README.md): thiết kế, cách chạy,
báo cáo, đơn vị dữ liệu và đường dẫn kết quả.

- [Benchmark end-to-end tải thưa, lặp ba lượt](docs/benchmarks/end-to-end-benchmark-vi.md).
- [Hình trình bày đã phân loại và phạm vi diễn giải](docs/figures/presentation/README.md).

## Agent và luồng dữ liệu

- [Thiết kế Harmonization Agent](docs/harmonization-agent-design-vi.md).
- [Correction Agent](docs/correction-agent-vi.md).
- [Các thay đổi bảo vệ luồng correction](docs/correction-hardening-vi.md).
- [Tổng quan pipeline](docs/pipeline-overview.md).
- [Luồng nhiều bệnh viện và Gold](docs/multi-hospital-gold-vi.md).
- [Danh mục luật SQL](docs/sql-rules.md).

## Triển khai và vận hành

- [Triển khai trên VM bằng Docker Compose](#docker-compose-vm).
- [Điều kiện sẵn sàng production](docs/production-readiness.md).

<a id="docker-compose-vm"></a>
### Docker Compose trên VM Linux

Trên VM đã cài Docker Compose, chuẩn bị `.env` từ `.env.example` nếu chưa có. Đặt mật khẩu riêng trong `POSTGRES_PASSWORD` trước khi tạo volume, cùng `HF_WEB_BIND=127.0.0.1`, `HF_WEB_PORT=8501` và các tùy chọn heuristic như hướng dẫn local. Chạy:

```bash
docker compose -f docker-compose.cloud.yml up -d --build --wait
docker compose -f docker-compose.cloud.yml logs --tail 100 app worker
```

Compose chạy app, worker và PostgreSQL. Từ máy cá nhân, mở tunnel `ssh -N -L 8501:127.0.0.1:8501 USER@VM`, rồi truy cập <http://localhost:8501>. Lệnh `docker compose -f docker-compose.cloud.yml down` giữ volume; chỉ thêm `-v` khi chủ động muốn xóa dữ liệu. Xem [kiến trúc triển khai](docs/deployment-architecture.md).

<a id="ansible"></a>
### Triển khai tự động bằng Ansible

Chạy Ansible từ Linux/WSL để cấu hình VM Ubuntu hiện hữu. Playbook không tạo VM. Cài thư viện trong `deploy/ansible/requirements.txt`, sao chép `inventory.example.ini` thành `inventory.ini` và `runtime.env.example` thành `runtime.env` trong cùng thư mục. Điền địa chỉ VM, tài khoản SSH và mật khẩu PostgreSQL riêng; giữ các giá trị bind/port trong file mẫu.

Từ thư mục gốc dự án, chạy lệnh sau với `COMMIT_SHA` là SHA Git đầy đủ 40 ký tự và `ABSOLUTE_ENV_PATH` là đường dẫn tuyệt đối đến `runtime.env` trên máy chạy Ansible:

```bash
ansible-playbook -i deploy/ansible/inventory.ini deploy/ansible/deploy.yml --ask-become-pass -e hf_revision=COMMIT_SHA -e hf_env_source=ABSOLUTE_ENV_PATH
```

Nếu VM chưa có Docker, thêm `-e hf_install_docker=true`. Sau khi triển khai, truy cập ứng dụng qua SSH tunnel như phần Docker Compose.

## Sơ đồ và hình minh họa

- [Danh mục sơ đồ công nghệ phần mềm](docs/software-engineering-diagrams-vi.md).
- [Sơ đồ UML/ERD](docs/diagrams).
- [Hình minh họa dùng trong báo cáo](docs/figures).
- [Sơ đồ pipeline dạng Mermaid](docs/dq-pipeline.mmd).
- [Tài liệu đặc tả giải pháp](docs/solution-specification.pdf).

Các liên kết đã cập nhật theo tên chuẩn mới. Tài liệu benchmark nằm ở `docs/benchmarks/`; kết quả và log nằm dưới [`outputs/`](outputs/README.md). PDF đặc tả được giữ nguyên nội dung; đổi tên file không sửa nội dung và các ảnh nhúng trong PDF.
