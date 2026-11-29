FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 HAMSEDA_DATA_DIR=/data
WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY app ./app
COPY web ./web
COPY data ./data

RUN useradd --system --uid 1000 hamseda && mkdir -p /data && chown hamseda /data
USER hamseda
VOLUME /data
EXPOSE 8000

# --proxy-headers: trust X-Forwarded-For from Caddy so rate limits see real IPs.
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--proxy-headers", "--forwarded-allow-ips", "*"]
