FROM python:3.14-slim AS base

COPY --from=ghcr.io/astral-sh/uv:0.13.15 /uv /uvx /bin/

RUN useradd --create-home --uid 10001 appuser
WORKDIR /app/backend

COPY backend/pyproject.toml backend/uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project

COPY backend/src ./src
COPY backend/migrations ./migrations
COPY backend/alembic.ini ./alembic.ini
COPY backend/evals/datasets/golden_v0.jsonl ./evals/datasets/golden_v0.jsonl

RUN chown -R appuser:appuser /app
USER appuser

ENV PATH="/app/backend/.venv/bin:$PATH"
ENV PYTHONPATH="/app/backend/src"
ENV DOCINT_HOST="0.0.0.0"
ENV DOCINT_PORT="8000"

CMD ["python", "-m", "app.api.main"]


FROM base AS worker-ocr

USER root
RUN apt-get update && apt-get install -y --no-install-recommends \
    tesseract-ocr tesseract-ocr-eng tesseract-ocr-ben \
    libgl1 libglib2.0-0 libgomp1 \
    && rm -rf /var/lib/apt/lists/*

COPY backend/ocr_worker ./ocr_worker
RUN cd /app/backend/ocr_worker && uv sync --frozen --no-dev --no-install-project

RUN chown -R appuser:appuser /app
USER appuser

ARG PREWARM_PADDLEOCR=false
RUN if [ "$PREWARM_PADDLEOCR" = "true" ]; then \
    /app/backend/ocr_worker/.venv/bin/python -c "from paddleocr import PaddleOCR; PaddleOCR(lang='en'); PaddleOCR(lang='bn')"; \
    fi

ENV OCR_MODE="auto"
CMD ["python", "-m", "app.jobs.worker"]
