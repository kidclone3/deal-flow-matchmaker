# Build the React founder portal once; FastAPI serves the immutable output.
FROM node:22-alpine AS frontend
WORKDIR /frontend
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci
COPY frontend ./
RUN npm run build

# API service image: FastAPI + founder portal + NIC operator dashboard.
FROM python:3.12-slim

COPY --from=ghcr.io/astral-sh/uv:latest /uv /bin/uv

WORKDIR /app
COPY pyproject.toml ./
COPY spine ./spine
COPY api ./api
COPY dashboard ./dashboard
COPY scripts ./scripts
COPY migrations ./migrations
COPY seed ./seed
# schemas/ is read at import time by spine.outreach and spine.sagas (R2); the API crashes on startup without it
COPY schemas ./schemas
COPY --from=frontend /frontend/dist ./frontend/dist

RUN uv pip install --system asyncpg argon2-cffi httpx structlog jsonschema pyyaml fastapi uvicorn

ENV PYTHONUNBUFFERED=1
EXPOSE 8000
CMD ["uvicorn", "api.app:app", "--host", "0.0.0.0", "--port", "8000"]
