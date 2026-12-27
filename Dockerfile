FROM python:3.12-slim

WORKDIR /srv
COPY requirements.txt .
RUN pip install --no-cache-dir --upgrade --upgrade-strategy eager -r requirements.txt
COPY app ./app

# Matches the pi-bot user on the host so it owns the mounted data directories.
RUN useradd --system --uid 1003 --no-create-home pi-bot
USER pi-bot

ENV DATABASE_PATH=/data/media_planner.db \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    SQLITE_TMPDIR=/tmp
EXPOSE 8000
# Loopback only behind nginx (see docker-compose.yml).
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--proxy-headers", "--forwarded-allow-ips", "*", "--no-server-header"]
