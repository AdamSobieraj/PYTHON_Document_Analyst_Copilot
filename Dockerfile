# ISO Insight — API (FastAPI + LangGraph + MCP)
# 3.14, not 3.15: zstandard (transitive via langgraph->langsmith) has no cp315
# wheel yet and slim has no gcc, so the 3.15 build fails. Revisit when the
# dependency tree ships cp315 wheels.
FROM python:3.14-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PIP_NO_CACHE_DIR=1 \
    VIRTUAL_ENV=/app/.venv \
    PATH=/app/.venv/bin:$PATH

WORKDIR /app

# uv first: its layer caches until the base image changes.
RUN pip install --no-cache-dir uv

# python:3.14-slim still ships setuptools (deprecated upstream). Nothing in
# this image needs it — uv builds wheels in isolated build envs and no
# dependency imports pkg_resources — and Trivy flags its CVEs (PackageIndex
# path traversal, MANIFEST.in bypass). Remove it so the scan is clean.
# `|| true` keeps the build working if a future base image drops it.
RUN pip uninstall -y setuptools || true

# Lockfile-driven install: `uv sync --frozen` pins EXACTLY the locked
# versions (no re-resolution), so the image is the same environment CI
# tests and pip-audit audits. The lock must stay in sync with pyproject —
# CI enforces that with `uv lock --check`. --no-group dev keeps ruff/mypy/
# pytest out of the image (uv's --no-dev does NOT cover PEP 735 groups).
COPY pyproject.toml uv.lock ./

# Kod aplikacji w układzie src/ (.env celowo NIE trafia do obrazu — patrz
# .dockerignore; konfiguracja jest podawana przez environment / env_file
# w docker-compose).
COPY src ./src
RUN uv sync --frozen --no-group dev

RUN useradd --create-home appuser && chown -R appuser:appuser /app
USER appuser

EXPOSE 8000

# Jeden worker: checkpointer MemorySaver trzyma stan wątków w pamięci procesu —
# więcej workerów oznacza rozdrobnione wątki i zduplikowane połączenia MCP.
# Ten sam obraz służy też Celery workerowi (patrz docker-compose.yml).
CMD ["uvicorn", "iso_insight.api.main:api", "--host", "0.0.0.0", "--port", "8000", "--workers", "1"]
