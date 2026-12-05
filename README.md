# Vietnam HF Registry – Data Quality Agent (prototype)

## Yêu cầu
Docker + Docker Compose, Python 3.10+

## Cài đặt (làm 1 lần)
```bash
cp .env.example .env
python -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -r requirements.txt
docker compose up -d             # dựng PostgreSQL, tự tạo các schema
docker compose ps                # chờ trạng thái healthy
```

## Chạy
```bash
python generator/generate.py --n 100000 --seed 42 --out data/n100k   # sinh dữ liệu + lỗi + nhãn
python loader/load_bronze.py --data data/n100k                       # nạp vào Postgres
```

## Kiểm tra nhanh
```bash
docker exec -it hf-postgres psql -U hf -d hfregistry -c "SELECT count(*) FROM bronze.hospital_a;"
```

## Bước 4: Bronze -> Silver (OMOP rút gọn)
```bash
python loader/run_sql.py sql/10_silver_omop.sql
python loader/run_sql.py sql/11_check_silver.sql   # hoặc xem bằng psql
```
