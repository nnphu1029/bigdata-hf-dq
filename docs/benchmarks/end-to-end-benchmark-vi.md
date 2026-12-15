# Benchmark từ Bronze đến Gold

## 1. Thiết kế thực nghiệm và đánh giá

### Mục tiêu đo

- So sánh thời gian **tác tử hài hòa** tạo ánh xạ và **tác tử hiệu chỉnh** tạo và lưu đề xuất tại cùng ba mốc dữ liệu. Ghi riêng thời gian lập hồ sơ nguồn, phát hiện lỗi và áp dụng bản sửa.
- Đo thời gian toàn tuyến **Bronze → Silver → kiểm định → đề xuất → áp dụng → kiểm định lại → Gold**. Báo quy mô đầu vào, quy mô Silver và Gold, thời gian từng công đoạn, thông lượng toàn tuyến và bộ nhớ đỉnh của tiến trình Python.

### Dữ liệu và cấu hình

| Thuộc tính | Thiết lập |
| --- | --- |
| Đơn vị quy mô | Dòng nguồn nạp vào Bronze. Ba mốc là 100.000, 1.000.000 và 10.000.000 dòng, mỗi mốc lặp ba lượt |
| Dữ liệu | Tệp nguồn mô phỏng cùng lược đồ ở cả ba mốc. Mỗi 100 dòng thuộc một người, gồm 20 dòng có phép đo LVEF, trong đó có một chẩn đoán và một đợt dùng thuốc. Các dòng còn lại chỉ mang thông tin người bệnh. Ngày phép đo được chia giữa năm 2025 và 2026 |
| Dữ liệu cần sửa | Một cặp cận tham chiếu đảo cho mỗi 20 người bệnh. Mật độ cơ sở giữ nguyên ở cả ba mốc. Thử tải lỗi cao ở 1 triệu dòng bằng cách đảo cận của một phép đo mỗi hai người. Chỉ áp dụng nhóm bản sửa cận đã xác định trước |
| Tác tử | Tác tử hài hòa dùng quy tắc cục bộ với mẫu 1.000 dòng. Tác tử hiệu chỉnh chạy bằng quy tắc, dùng bằng chứng từ lần kiểm định. Hai tác tử chạy cùng mã trên cả ba mốc |
| PostgreSQL | Container PostgreSQL 16 cách ly, giới hạn bộ nhớ 1.536 MB, `shared_buffers=128MB`, `work_mem=24MB`, `temp_file_limit=2500000` KB. CSDL mới ở mỗi mốc |
| Nạp và phát hành | COPY theo lô 50.000 dòng. Gold dùng ngưỡng 90%. Benchmark gọi hàm áp dụng bản sửa và phát hành trên dữ liệu tổng hợp với vai trò người duyệt mô phỏng |

Khối lượng Silver theo thiết kế là **23 bản ghi cho mỗi 100 dòng nguồn**. Kết quả vì vậy áp dụng cho lược đồ nguồn thưa này. Benchmark Bronze → Silver trước đây có khoảng mười bản ghi OMOP trên mỗi dòng nguồn và là một tải khác.

### Cách đo

1. Bắt đầu đồng hồ tổng sau khởi tạo schema và nạp cấu hình. Toàn tuyến bao gồm sinh dữ liệu tổng hợp, tuần tự hóa và COPY, lập hồ sơ, ánh xạ, ghi Silver, hai lần kiểm định, tạo đề xuất, áp dụng sửa, xét Gold và kiểm đếm đầu ra đã phát hành.
2. Tách thời gian hai tác tử khỏi khâu phát hiện và ghi CSDL. Tác tử hài hòa nhận hồ sơ mẫu và trả ánh xạ. Tác tử hiệu chỉnh đọc bằng chứng, tạo đề xuất và lưu chúng để duyệt. Thời gian áp dụng bản sửa được ghi riêng.
3. Chạy ba vòng tuần tự. Mỗi vòng gồm 100.000 dòng, 1 triệu dòng tải lỗi thông thường, 1 triệu dòng tải lỗi cao và 10 triệu dòng. Mỗi lượt có CSDL và tiến trình Python riêng. Báo trung vị và khoảng min–max. Thông lượng toàn tuyến là số dòng nguồn chia thời gian tổng. RSS đỉnh là bộ nhớ của tiến trình Python, tính riêng từ PostgreSQL.
4. Ghi trạng thái sau từng công đoạn vào JSON. Khi Gold bị chặn, ghi trạng thái cổng và công đoạn cuối. Thời gian chờ người duyệt và thao tác trên trình duyệt nằm ngoài kịch bản đo.

### Tái lập

Đặt các biến `POSTGRES_HOST`, `POSTGRES_PORT`, `POSTGRES_USER` và `POSTGRES_PASSWORD` trỏ đến một máy chủ thử nghiệm cách ly có quyền tạo CSDL. Công cụ tạo CSDL riêng và dọn CSDL đó sau mỗi lượt. Lệnh dưới đây tái lập 12 lượt đo ngày 15/12/2026. Mỗi lượt có tiến trình Python riêng để RSS đỉnh không bị cộng dồn. Giới hạn mỗi lượt 850 giây và mỗi câu SQL 600 giây.

```bash
export PYTHONPATH=src OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 MKL_NUM_THREADS=1
for trial in 1 2 3; do
  for workload in '100000 20' '1000000 20' '1000000 2' '10000000 20'; do
    read -r rows flip <<< "$workload"
    stem="outputs/runs/presentation_benchmark/repeated_20261215/${rows}_flip${flip}_r${trial}"
    mkdir -p "$(dirname "$stem")"
    timeout --kill-after=15s 850s .venv/bin/python -m benchmark.eval_e2e \
      --rows "$rows" --flip-every "$flip" --output "$stem.json" > "$stem.log" 2>&1
    printf '%s\n' "$?" > "$stem.exit"
  done
done
```

Mã thực nghiệm nằm ở [eval_e2e.py](../../src/benchmark/eval_e2e.py).


## 2. Kết quả hai tác tử

| Chỉ số | 100.000 | 1.000.000 | 10.000.000 |
| --- | ---: | ---: | ---: |
| Lập hồ sơ Bronze (giây) | 0,049 [0,048–0,063] | 0,065 [0,064–0,080] | 0,322 [0,311–0,331] |
| Tác tử hài hòa (ms) | 1,18 [1,15–1,20] | 1,20 [1,15–2,39] | 1,23 [1,21–1,27] |
| Tác tử hiệu chỉnh (ms) | 21,05 [19,10–33,98] | 33,82 [30,78–34,18] | 199,76 [193,86–200,05] |
| Phát hiện đầu vào của tác tử hiệu chỉnh | 147 [147–147] | 1.381 [1.381–1.381] | 14.229 [14.229–14.229] |

## 3. Kết quả toàn tuyến

Thời gian tính bằng giây, báo theo **trung vị [nhỏ nhất–lớn nhất]**. Số lượt khả dụng hiển thị cạnh chỉ số nếu thấp hơn ba.

| Chỉ số | 100.000 | 1.000.000 | 10.000.000 |
| --- | ---: | ---: | ---: |
| Sinh và nạp Bronze | 0,336 [0,324–0,346] | 3,098 [3,095–3,282] | 31,404 [31,258–32,199] |
| Ghi Silver | 0,910 [0,905–0,922] | 9,378 [9,110–9,837] | 109,232 [103,566–119,376] |
| Kiểm định lần đầu | 0,994 [0,979–1,031] | 4,885 [4,862–5,182] | 42,376 [40,769–43,548] |
| Tạo đề xuất | 0,021 [0,019–0,034] | 0,034 [0,031–0,034] | 0,200 [0,194–0,200] |
| Áp dụng bản sửa | 0,079 [0,067–0,082] | 1,080 [1,070–1,094] | 48,391 [47,198–52,804] |
| Kiểm định lại | 0,916 [0,872–0,959] | 4,470 [4,334–4,749] | 36,522 [34,636–37,243] |
| Tạo lại đề xuất | 0,005 [0,004–0,005] | 0,005 [0,005–0,005] | 0,006 [0,006–0,006] |
| Xét cổng và phát hành Gold | 0,034 [0,034–0,035] | 0,278 [0,254–0,368] | 4,707 [2,680–4,899] |
| **Toàn tuyến** | 3,332 [3,331–3,431] | 23,579 [22,882–24,350] | 268,437 [266,598–289,817] |

| Chỉ số | 100.000 | 1.000.000 | 10.000.000 |
| --- | ---: | ---: | ---: |
| Hoàn tất đến Gold | 3/3 | 3/3 | 3/3 |
| Dòng Silver | 23.000 [23.000–23.000] | 230.000 [230.000–230.000] | 2.300.000 [2.300.000–2.300.000] |
| Dòng Gold | 21.919 [21.919–21.919] | 221.237 [221.237–221.237] | 2.202.733 [2.202.733–2.202.733] |
| Thông lượng (dòng nguồn/giây) | 30.008 [29.148–30.017] | 42.411 [41.067–43.703] | 37.253 [34.505–37.510] |
| RSS đỉnh Python (MB) | 309,9 [309,5–310,2] | 575,4 [575,2–575,6] | 2.849,8 [2.849,2–2.849,8] |

Khi tăng từ 1 triệu lên 10 triệu dòng nguồn, trung vị thời gian toàn tuyến tăng **11,38 lần**. Thời gian xét và phát hành Gold chỉ được tính cho lượt hoàn tất phát hành. Số liệu bộ nhớ của máy chủ PostgreSQL chưa được thu riêng.

## 4. Ảnh hưởng của lượng lỗi

| Chỉ số | 500 phép đo đảo cận | 5.000 phép đo đảo cận |
| --- | ---: | ---: |
| Tạo đề xuất (ms) | 33,82 [30,78–34,18] | 139,84 [133,85–155,57] |
| Áp dụng bản sửa (giây) | 1,080 [1,070–1,094] | 44,525 [43,436–45,848] |
| Kiểm định lại (giây) | 4,470 [4,334–4,749] | 4,522 [4,433–4,552] |
| Số ô đã cập nhật | 1.000 [1.000–1.000] | 10.000 [10.000–10.000] |

Với lượng lỗi tăng **10 lần**, trung vị thời gian áp dụng bản sửa tăng **41,22 lần**. Hai cấu hình giữ nguyên số dòng, lược đồ, số bản ghi Silver và loại lỗi. Ở tải cao, mỗi người được chọn vẫn chỉ có một phép đo bị đảo cận. So sánh thời gian kiểm định lại giúp phân biệt chi phí ghi sửa với chi phí của khâu quét lại dữ liệu.

## 5. Trạng thái và dữ liệu từng lượt

Cả 12 lượt đều hoàn tất đến Gold.

- 100.000 dòng, đảo cận mỗi 20 người: [Lượt 1](../../outputs/runs/presentation_benchmark/repeated_20261215/100000_flip20_r1.json), [Lượt 2](../../outputs/runs/presentation_benchmark/repeated_20261215/100000_flip20_r2.json), [Lượt 3](../../outputs/runs/presentation_benchmark/repeated_20261215/100000_flip20_r3.json)
- 1.000.000 dòng, đảo cận mỗi 20 người: [Lượt 1](../../outputs/runs/presentation_benchmark/repeated_20261215/1000000_flip20_r1.json), [Lượt 2](../../outputs/runs/presentation_benchmark/repeated_20261215/1000000_flip20_r2.json), [Lượt 3](../../outputs/runs/presentation_benchmark/repeated_20261215/1000000_flip20_r3.json)
- 10.000.000 dòng, đảo cận mỗi 20 người: [Lượt 1](../../outputs/runs/presentation_benchmark/repeated_20261215/10000000_flip20_r1.json), [Lượt 2](../../outputs/runs/presentation_benchmark/repeated_20261215/10000000_flip20_r2.json), [Lượt 3](../../outputs/runs/presentation_benchmark/repeated_20261215/10000000_flip20_r3.json)
- 1.000.000 dòng, đảo cận mỗi 2 người: [Lượt 1](../../outputs/runs/presentation_benchmark/repeated_20261215/1000000_flip2_r1.json), [Lượt 2](../../outputs/runs/presentation_benchmark/repeated_20261215/1000000_flip2_r2.json), [Lượt 3](../../outputs/runs/presentation_benchmark/repeated_20261215/1000000_flip2_r3.json)
