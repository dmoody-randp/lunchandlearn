# LLM Arena contestant harness — one container per contestant (Fargate, 1 vCPU / 2 GB).
# Build context: harness/   e.g.  docker build -t llm-arena-harness harness/
ARG BASE_IMAGE=python:3.12-slim
FROM ${BASE_IMAGE}

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PYTHONPATH=/app

# git: some task check commands / workspaces use it. bash is already present in the base image.
RUN apt-get update \
    && apt-get install -y --no-install-recommends git \
    && rm -rf /var/lib/apt/lists/*

# Non-root user; /workspace is the only writable working area the agent is pointed at.
RUN useradd --create-home --uid 10001 --shell /bin/bash arena \
    && mkdir -p /workspace /app \
    && chown arena:arena /workspace

WORKDIR /app
COPY requirements.txt .
RUN pip install -r requirements.txt

COPY arena_harness ./arena_harness

USER arena
WORKDIR /workspace

# Configuration comes from env vars set by the Step Functions ECS override:
# MATCH_ID SIDE MODEL_KEY BEDROCK_ID TASK_ID ARTIFACTS_BUCKET TASKS_TABLE (AWS_REGION defaults to us-east-1)
ENTRYPOINT ["python", "-m", "arena_harness"]
