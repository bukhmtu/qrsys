# QRSYS container: the API and the web client in one image. Use with docker-compose.yml (PostgreSQL).
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY backend/app backend/app
COPY frontend frontend
COPY deploy deploy

# backend/data is only scratch space: the database is PostgreSQL (DATABASE_URL) and photos live in it
RUN useradd --system --uid 10001 qrsys && mkdir -p backend/data && chown -R qrsys backend/data
USER qrsys

EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s \
  CMD python -c "import os, urllib.request; urllib.request.urlopen(f'http://127.0.0.1:{os.getenv(\"PORT\", \"8000\")}/api/health', timeout=4)"

# one worker: on first start it creates the tables and the seed data. PORT is set by hosts such as Render.
CMD ["sh", "-c", "exec python -m uvicorn app.main:app --app-dir backend --host 0.0.0.0 --port ${PORT:-8000} --workers 1 --proxy-headers --forwarded-allow-ips '*' --no-server-header"]
