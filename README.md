# MedHarmoniQ — Registry Data Quality & Harmonization

MedHarmoniQ là prototype kiểm soát chất lượng và hài hòa dữ liệu suy tim theo OMOP CDM 5.4. README này là điểm bắt đầu để tìm mã nguồn, cấu trúc thư mục và tài liệu của dự án. Tên module Python `hf_omop_demo` và tên dịch vụ/volume được giữ để tương thích với dữ liệu hiện có.

## Cấu trúc hiện tại

```text
bigdata-hf-dq/
├── README.md                   # Tổng quan, cấu trúc và mục lục tài liệu
├── README2.md                  # Build, triển khai, cấu hình, vận hành và sử dụng
├── Dockerfile                  # Image Python 3.11
├── docker-compose.yml          # PostgreSQL local
├── docker-compose.cloud.yml    # App + worker + PostgreSQL trên VM
├── deploy/ansible/             # Playbook và inventory/env mẫu; hướng dẫn ở README2.md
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

- [Hướng dẫn build, triển khai, cấu hình, vận hành và sử dụng](README2.md).
- [Cloud: triển khai tự động bằng Ansible](README2.md#33-cloud-triển-khai-tự-động-bằng-ansible).
- [Đặc tả giải pháp](docs/solution-specification.pdf) là tài liệu tham chiếu.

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

- [Triển khai trên VM bằng Docker Compose](README2.md#32-docker-compose-trên-vm-linux).
- [Điều kiện sẵn sàng production](docs/production-readiness.md).

## Sơ đồ và hình minh họa

- [Danh mục sơ đồ công nghệ phần mềm](docs/software-engineering-diagrams-vi.md).
- [Sơ đồ UML/ERD](docs/diagrams).
- [Hình minh họa dùng trong báo cáo](docs/figures).
- [Sơ đồ pipeline dạng Mermaid](docs/dq-pipeline.mmd).
- [Tài liệu đặc tả giải pháp](docs/solution-specification.pdf).

Các liên kết đã cập nhật theo tên chuẩn mới. Tài liệu benchmark nằm ở `docs/benchmarks/`; kết quả và log nằm dưới [`outputs/`](outputs/README.md). PDF đặc tả được giữ nguyên nội dung; đổi tên file không sửa nội dung và các ảnh nhúng trong PDF.
