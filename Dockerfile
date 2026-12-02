# syntax=docker/dockerfile:1
# One image, one process, one published port. No credentials at build time.
FROM node:22-bookworm-slim AS frontend
WORKDIR /build
COPY package.json package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY index.html vite.config.js tailwind.config.js postcss.config.js ./
COPY src ./src
COPY public ./public
RUN npm run build

FROM python:3.12-slim-bookworm AS runtime
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    HF_HOME=/opt/shoppie-models \
    HF_HUB_DISABLE_TELEMETRY=1 \
    SHOPPIE_HOST=0.0.0.0 \
    PORT=8080 \
    SHOPPIE_STATIC_DIR=/app/dist \
    SHOPPIE_ENABLE_SBERT=1 \
    SHOPPIE_REQUIRE_SBERT=1 \
    SHOPPIE_ENABLE_OLLAMA=0 \
    PLAYWRIGHT_BROWSERS_PATH=/opt/shoppie-browsers \
    SHOPPIE_BROWSER_CHANNEL=chromium
WORKDIR /app
RUN apt-get update && apt-get install -y --no-install-recommends ca-certificates libgomp1 \
    && rm -rf /var/lib/apt/lists/*
COPY scraper/requirements.txt ./scraper/requirements.txt
COPY requirements-docker.txt ./
RUN python -m pip install --index-url https://download.pytorch.org/whl/cpu 'torch==2.15.0+cpu' \
    && python -m pip install -r requirements-docker.txt \
    && python -m pip check
# Bundled Chromium supports Linux ARM64 and AMD64 without branded Chrome.
RUN python -m playwright install --with-deps chromium \
    && rm -rf /var/lib/apt/lists/*
# Download public weights once. A failed download fails the build, not the demo.
RUN python -c 'from sentence_transformers import SentenceTransformer; m = SentenceTransformer("sentence-transformers/all-MiniLM-L6-v2", device="cpu"); m.encode(["build verification"], normalize_embeddings=True)'
COPY local_search_api.py web_static.py ./
COPY scraper/*.py ./scraper/
COPY normalizer/*.py ./normalizer/
COPY --from=frontend /build/dist ./dist
RUN useradd --uid 10001 --create-home shoppie \
    && chmod -R a+rX /app /opt/shoppie-models /opt/shoppie-browsers
USER shoppie
EXPOSE 8080
HEALTHCHECK --interval=30s --timeout=5s --start-period=60s --retries=3 \
    CMD python -c 'import os, urllib.request; urllib.request.urlopen("http://127.0.0.1:" + os.environ.get("PORT", "8080") + "/api/health", timeout=3).read()'
CMD ["python", "local_search_api.py"]
