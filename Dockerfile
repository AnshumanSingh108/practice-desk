# Single-container deployment (API + in-process worker + built UI). Used for the hosted demo (Hugging Face Space,
# Docker SDK). Local development does not need it: see README "Run locally".
FROM node:22-slim AS ui
WORKDIR /ui
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY frontend/ .
RUN npm run build

FROM python:3.13-slim
RUN apt-get update && apt-get install -y --no-install-recommends tesseract-ocr libgl1 libglib2.0-0 \
    && rm -rf /var/lib/apt/lists/*
# Spaces run the container as uid 1000
RUN useradd -m -u 1000 app
WORKDIR /app
COPY backend/requirements.txt backend/requirements.txt
RUN pip install --no-cache-dir -r backend/requirements.txt
ENV FASTEMBED_CACHE_PATH=/app/.fastembed
# bake the embedding model into the image so the first question is not a download
RUN python -c "from fastembed import TextEmbedding; TextEmbedding('BAAI/bge-small-en-v1.5')"
COPY backend backend
COPY scripts scripts
COPY --from=ui /ui/dist frontend/dist
RUN mkdir -p /app/storage && chown -R app:app /app
USER app
ENV STORAGE_DIR=/app/storage \
    BLOB_MIRROR=true \
    RUN_WORKER_IN_API=true \
    COOKIE_SECURE=true \
    EMBEDDING_BACKEND=fastembed \
    PORT=7860 \
    PYTHONUNBUFFERED=1
EXPOSE 7860
CMD ["sh", "scripts/start.sh"]
