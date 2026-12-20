# syntax=docker/dockerfile:1
# --- build stage: resolve dependencies into wheels -------------------------
FROM python:3.12-slim AS builder

WORKDIR /build
COPY requirements.txt requirements-prod.txt ./
RUN pip wheel --no-cache-dir --wheel-dir /wheels \
    -r requirements.txt -r requirements-prod.txt

# --- runtime stage: minimal image, non-root, production server -------------
FROM python:3.12-slim AS runtime

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    STOCK_MARKET_MODE=auto \
    STOCK_DB_PATH=/data/stock.db

WORKDIR /app

RUN groupadd --system app \
    && useradd --system --gid app --home-dir /app --no-create-home app \
    && mkdir -p /data \
    && chown -R app:app /data /app

COPY --from=builder /wheels /wheels
COPY requirements.txt requirements-prod.txt ./
RUN pip install --no-cache-dir --no-index --find-links=/wheels \
    -r requirements.txt -r requirements-prod.txt \
    && rm -rf /wheels

COPY . .

USER app

VOLUME ["/data"]
EXPOSE 5000
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:5000/api/health', timeout=3)"

# One worker: the live price engine runs in-process (shared tick thread).
CMD ["gunicorn", "--bind", "0.0.0.0:5000", "--workers", "1", "--threads", "4", \
     "--timeout", "120", "app:app"]
