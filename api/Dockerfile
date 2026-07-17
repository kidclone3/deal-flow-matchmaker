# api service image (spec §8, R4). FastAPI dashboard/API is wired in Phase 3;
# this builds the project so `docker compose build api` works today.
FROM python:3.12-slim

COPY --from=ghcr.io/astral-sh/uv:latest /uv /bin/uv

WORKDIR /app
COPY pyproject.toml ./
COPY spine ./spine
COPY api ./api

RUN uv sync --no-dev || uv pip install --system asyncpg structlog jsonschema pyyaml fastapi uvicorn

ENV PYTHONUNBUFFERED=1
EXPOSE 8000
# Phase 3 wires api/app.py; stub keeps the container valid until then.
CMD ["python", "-c", "print('api stub — FastAPI app wired in Phase 3'); import time; time.sleep(3600)"]
