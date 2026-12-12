FROM python:3.12-slim

WORKDIR /app
ENV PYTHONUNBUFFERED=1 \
    STOCK_MARKET_MODE=auto \
    STOCK_DB_PATH=/data/stock.db
VOLUME ["/data"]

COPY requirements.txt requirements-prod.txt ./
RUN pip install --no-cache-dir -r requirements.txt -r requirements-prod.txt

COPY . .

EXPOSE 5000
# One worker: the live price engine runs in-process (shared tick thread).
CMD ["gunicorn", "--bind", "0.0.0.0:5000", "--workers", "1", "--threads", "4", \
     "--timeout", "120", "app:app"]
