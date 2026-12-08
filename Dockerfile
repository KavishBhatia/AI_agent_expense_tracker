FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 \
    EXPENSE_DB_PATH=/data/expenses.db TRIPS_DB_PATH=/data/trips.db

COPY --from=ghcr.io/astral-sh/uv:latest /uv /usr/local/bin/uv
# Timezone database for TZ=Europe/Berlin (docker-compose.yml); a no-op if the base image already has it
RUN apt-get update && apt-get install -y --no-install-recommends tzdata \
    && rm -rf /var/lib/apt/lists/*
WORKDIR /app

# Dependencies first (cached layer), exactly as locked in uv.lock
COPY pyproject.toml uv.lock README.md ./
RUN uv sync --frozen --no-dev --no-install-project

COPY . .
RUN uv sync --frozen --no-dev \
    && useradd --create-home --uid 1000 app && mkdir /data && chown app /data
USER app

EXPOSE 8050
# Bind address and port are fixed here on purpose; docker-compose.yml and the Caddyfile target app:8050.
# One worker on purpose: the chat session and the recurring catch-up guard live in memory.
CMD ["uv", "run", "--no-sync", "gunicorn", "--workers", "1", "--threads", "8", \
     "--timeout", "120", "--bind", "0.0.0.0:8050", "app:server"]
