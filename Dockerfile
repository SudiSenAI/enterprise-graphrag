# syntax=docker/dockerfile:1
#
# One file, two images:
#   app  query API and the build stage                       (no torch, a few hundred MB)
#   ml   embedder service and the extract and publish stages (torch and baked-in model weights)
#
#   docker build --target app -t rcc-graph/app .
#   docker build --target ml  -t rcc-graph/ml  .

ARG PYTHON_IMAGE=python:3.13-slim
ARG UV_IMAGE=ghcr.io/astral-sh/uv:0.14.0

FROM ${UV_IMAGE} AS uv

# --- shared base ----------------------------------------------------------------------------------
FROM ${PYTHON_IMAGE} AS base
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 PATH=/opt/venv/bin:$PATH
RUN groupadd --gid 10001 rcc \
 && useradd --uid 10001 --gid rcc --no-create-home --shell /usr/sbin/nologin rcc \
 && install -d -o rcc -g rcc /data
WORKDIR /app

# --- dependency layers: rebuilt only when the lock file changes -------------------------------------
FROM base AS deps-app
COPY --from=uv /uv /usr/local/bin/uv
ENV UV_PROJECT_ENVIRONMENT=/opt/venv UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never
COPY pyproject.toml uv.lock README.md ./
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen --no-dev --no-install-project
COPY src ./src
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen --no-dev --no-editable

FROM deps-app AS deps-ml
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen --no-dev --no-editable --extra ml

# --- model weights, pinned to exact commits in rcc_graph/models.py ----------------------------------
FROM deps-ml AS weights
# Comma-separated. Set to one model, or leave empty, for a smaller image.
ARG CHAT_MODELS=TinyLlama,Qwen
ENV HF_HOME=/models HF_HUB_DISABLE_TELEMETRY=1
COPY docker/download_models.py /tmp/download_models.py
RUN python /tmp/download_models.py "${CHAT_MODELS}"

# --- runtime images ---------------------------------------------------------------------------------
FROM base AS ml
COPY --from=deps-ml /opt/venv /opt/venv
COPY --from=weights /models /models
# Offline mode: a container never fetches weights, so a Hugging Face outage cannot stop a run.
ENV HF_HOME=/models HF_HUB_OFFLINE=1 HF_HUB_DISABLE_TELEMETRY=1 TOKENIZERS_PARALLELISM=false
USER rcc
EXPOSE 8001
HEALTHCHECK --interval=15s --timeout=5s --start-period=90s --retries=3 \
  CMD ["python", "-c", "import urllib.request as u; u.urlopen('http://127.0.0.1:8001/healthz', timeout=3)"]
CMD ["uvicorn", "rcc_graph.services.embedder:create_app", "--factory", "--host", "0.0.0.0", "--port", "8001", "--no-access-log"]

FROM base AS app
COPY --from=deps-app /opt/venv /opt/venv
USER rcc
EXPOSE 8000
HEALTHCHECK --interval=15s --timeout=5s --start-period=30s --retries=3 \
  CMD ["python", "-c", "import urllib.request as u; u.urlopen('http://127.0.0.1:8000/healthz', timeout=3)"]
CMD ["uvicorn", "rcc_graph.services.api:create_app", "--factory", "--host", "0.0.0.0", "--port", "8000", "--no-access-log", "--timeout-graceful-shutdown", "25"]
