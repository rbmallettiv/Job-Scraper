FROM python:3.12-slim

# Playwright deps
RUN apt-get update && apt-get install -y --no-install-recommends \
    wget gnupg ca-certificates fonts-liberation \
    libnss3 libatk-bridge2.0-0 libdrm2 libxkbcommon0 libxcomposite1 libxdamage1 \
    libxfixes3 libxrandr2 libgbm1 libpango-1.0-0 libcairo2 libasound2 libatspi2.0-0 \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt && \
    python -m playwright install chromium

COPY . .

# Persistent data lives on a Fly volume mounted at /data
ENV JOBS_DB_PATH=/data/jobs.db
RUN mkdir -p /data

EXPOSE 8080
CMD ["sh", "-c", "python migrate.py || true && uvicorn app.main:app --host 0.0.0.0 --port 8080"]
