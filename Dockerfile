# The screens are built here, so the image never depends on a web/dist made by hand.
FROM node:22-slim AS web
WORKDIR /web
COPY web/package.json web/package-lock.json web/.npmrc ./
RUN npm ci
COPY web/ ./
RUN npm run build

FROM python:3.13-slim

# GEMINI_API_KEY is not set here; pass it at run time with `docker run -e GEMINI_API_KEY=...`.
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    KINSIGN_DATA_DIR=/data \
    PORT=8080

WORKDIR /app

# Editable install keeps the package at /app/kinsign, so web/dist resolves to /app/web/dist.
COPY pyproject.toml ./
COPY kinsign/ ./kinsign/
COPY --from=web /web/dist ./web/dist

RUN pip install --no-cache-dir -e . \
    && useradd --uid 10001 --no-create-home --shell /usr/sbin/nologin kinsign \
    && mkdir -p /data \
    && chown 10001:10001 /data

VOLUME /data
USER 10001
EXPOSE 8080

HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
    CMD python -c "import os, urllib.request as u; u.urlopen('http://127.0.0.1:' + os.environ['PORT'] + '/healthz', timeout=4)"

# One worker only: sessions live in process memory. No access log: sign-off tokens appear in URLs.
CMD ["sh", "-c", "exec uvicorn kinsign.server:app --host 0.0.0.0 --port \"$PORT\" --workers 1 --proxy-headers --no-access-log --no-server-header"]
