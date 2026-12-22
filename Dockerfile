FROM python:3.11-slim-bookworm

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    STREAMLIT_BROWSER_GATHER_USAGE_STATS=false \
    STREAMLIT_SERVER_FILE_WATCHER_TYPE=none \
    PORT=8080

WORKDIR /app

COPY requirements.txt ./
RUN python -m pip install --no-cache-dir -r requirements.txt

COPY pyproject.toml ./
COPY src/ ./src/
COPY config/ ./config/
COPY demo_reference_eu_si_1000_seed42.csv ./
COPY outputs/runs/ ./outputs/runs/

RUN python -m pip install --no-cache-dir --no-deps -e . \
    && useradd --create-home --uid 10001 hf-dq \
    && chown -R hf-dq:hf-dq /app/outputs

USER hf-dq
EXPOSE 8080

CMD ["sh", "-c", "python -m scripts.init_database && exec python -m streamlit run src/apps/review_app.py --server.address=0.0.0.0 --server.port=\"$PORT\" --server.headless=true"]
