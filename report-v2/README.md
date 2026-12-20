# MedHarmoniQ

[Đọc PDF](main.pdf) hoặc mở [tệp chính](main.tex) bằng XeLaTeX. Bản thảo gồm bảy mục, bốn phụ lục và tài liệu tham khảo. Mỗi tệp trong sections chứa một phần nội dung. Hai tệp results.tex và quality-results.tex thuộc cùng mục VI. Tệp trace.tex vẽ đồ thị từ data/trace.dat.

## Biên dịch

Từ thư mục report-v2, dùng TeX Live có XeLaTeX, Babel tiếng Việt, BibTeX và PGFPlots cùng các phông TeX Gyre Termes, TeX Gyre Cursor, Noto Sans.

```bash
latexmk -xelatex -interaction=nonstopmode -halt-on-error main.tex
```

## Đối chiếu số liệu

Gói có thư mục outputs cùng cấp với report-v2. Các tệp nguồn số liệu nằm trong outputs/runs/docker_20261220/runs/report_validation. Chương trình analyze.py dùng Python, NumPy và pandas để tái tính thống kê từ các tệp này. Việc biên dịch PDF không cần chạy chương trình.

```bash
python analyze.py
(cd ../outputs/runs/docker_20261220 && sha256sum -c checksums.sha256)
```

| Phép thử | Tệp đối chiếu |
|---|---|
| E1 | batches.json |
| E2 | coma.csv, rules_100.jsonl, conversion_cases.csv |
| E3 | injections.csv, dqd.csv |
| E4 | corrections.csv |
| E5 | queue.csv |
| E6 | release.csv |
| E7 | scale/*.json, scale/postgres.csv, scale_checks.csv |
| E8 | diagnosis.csv, incidents.csv |
| Phụ lục A | names.csv, mapping.csv, iqr.csv, replay.csv, masked.csv, priority.csv, overhead.csv, stream.csv |

Trong E4, chương trình tính tỷ lệ sửa đúng trên 100 ca thuộc phạm vi chung của R1 và R2 và trên cả 200 ca có căn cứ sửa. Hai chỉ số về xung đột và đề xuất đổi ngày thuộc nhóm 300 ca cần bảo toàn.

Trong E8, nhật ký chỉ lưu thời gian chẩn đoán đúng. Chương trình ghép các ca theo quy mô, hạt giống, mã ca và loại sự cố. Hai cột cuối của bảng E8 dùng 109 cặp có đủ thời gian của cả hai nhánh.

Ở E7 bỏ hạt giống 100 khi tính các thống kê chính. Dấu trống trong chỉ số tài nguyên của data/scale.csv thể hiện cửa sổ thiếu mẫu. Không thay bằng 0. Mỗi số liệu ở hai nhánh E6 và E7 được diễn giải theo quy trình của riêng kịch bản đó.

## Nội dung các phụ lục

- Phụ lục A – Thử nghiệm bổ sung về xử lý và giám sát
- Phụ lục B – Đánh giá tác tử hài hòa dữ liệu hai tầng
- Phụ lục C – Kiểm định dữ liệu và xác nhận hiệu chỉnh
- Phụ lục D – Chi phí tạo và lưu đề xuất hiệu chỉnh

Các hình về khối chức năng, tác tử hài hòa và tác tử hiệu chỉnh dùng bản PDF gốc trong figures. Phụ lục B dùng riêng bốn CSV lưu ngày 09/12/2026 trong data/hybrid theo tài liệu docs/harmonization-agent-design-vi.md. Chạy `python hybrid.py` để tính lại các số trung bình và số cột chuyển theo cấu hình. Các số liệu này không thuộc đợt Docker. Khi cấu hình lai không chuyển cột nào, tệp lưu system2_backend bằng none. Bảng đó vẫn thuộc cấu hình lai.

Hình 1 sử dụng hình bối cảnh tại trang chiếu 4 của nhóm MedHarmoniQ. Các phụ lục C và D có dữ liệu đối chiếu trong data/verification. Danh mục gồm 33 luật, còn phép đo riêng của tác tử hiệu chỉnh có 18 lượt. Chạy `python verify_appendices.py` để tổng hợp lại phân bố quy tắc, số lần vượt ngưỡng và thời gian tạo, lưu đề xuất. Chương trình chỉ dùng thư viện chuẩn Python.
