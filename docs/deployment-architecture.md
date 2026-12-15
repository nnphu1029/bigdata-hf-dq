# Mô hình triển khai theo đặc tả

Đối chiếu Chương 7 của [Solution specification](solution-specification.pdf), [Dockerfile](../Dockerfile) và [Compose cloud](../docker-compose.cloud.yml). Thay thế bộ hình `07_component_deployment` cũ dùng Python 3.12 và UI ba trang.

```mermaid
flowchart LR
    U[Trình duyệt] --> T[SSH tunnel hoặc Tailscale do quản trị viên cấu hình]
    subgraph VM[Ubuntu VM · GCE e2-standard-4 tham chiếu]
        T --> P[127.0.0.1:8501]
        P --> A[app · Streamlit :8080 · Python 3.11]
        W[worker · registry_batches · Python 3.11] --> DB[(postgres:5432 · PostgreSQL 16)]
        A --> DB
        DB --> V[(pgdata)]
        A --> O[(runoutputs)]
        W --> O
    end
    A -. HTTPS tùy chọn .-> AI[Decision API / LLM]
    W -. HTTPS tùy chọn .-> AI
```

PostgreSQL không công bố cổng ra host. Bốn trang UI: Nạp & Harmonize, Dashboard, Duyệt & Gold, Benchmark. Worker cần quyền tạo database khi xử lý các lô registry. Gold chỉ được phát hành qua luồng có người duyệt.

Ansible cấu hình VM hiện hữu, checkout source theo commit, build và chạy Compose: [hướng dẫn](../README2.md#33-cloud-triển-khai-tự-động-bằng-ansible). Playbook không tạo VM, không cấu hình DNS/Tailscale và không mở dịch vụ công khai. Mặc định chạy heuristic không gọi API.

4 vCPU/16 GB/60 GB là cấu hình tham chiếu, không bảo đảm chạy hết mọi mức tải. Tải dày có bằng chứng OOM; không nhầm giới hạn container trong benchmark với cấu hình vận hành mặc định.
