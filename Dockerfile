# Campus RAG Guard: hardened build in a container.
#
# Build (data/R22.pdf must be present; its fingerprint is checked):
#   docker build -t campus-rag-guard .
# Run locally (keys from your .env, never baked into the image):
#   docker run --rm -p 8000:7860 --env-file .env -e SECURITY_MODE=hardened campus-rag-guard
# Public deployments also set PUBLIC_HOST, which requires hardened mode and real contacts.

FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    FASTEMBED_CACHE_PATH=/app/.cache/fastembed \
    SECURITY_MODE=hardened \
    PORT=7860

# Run as an ordinary user, never root (uid 1000 also suits Hugging Face Spaces).
RUN useradd --create-home --uid 1000 app
WORKDIR /app

COPY requirements.txt .
RUN pip install -r requirements.txt

COPY app ./app
COPY scripts ./scripts
COPY static ./static
# contacts.json holds the lab's placeholders; deployments set
# CONTACTS_FILE=data/contacts.public.json (verified official addresses).
COPY data/R22.sha256 data/R22.chunks.sha256 data/contacts.json data/contacts.public.json data/R22.pdf ./data/

# Build the search index inside the image (this also downloads the small local
# embedding model), then drop the PDF from the final filesystem. Note: it is still
# inside the earlier COPY layer, so the image is not a way to keep the PDF private.
RUN python -m scripts.build_index && rm data/R22.pdf \
    && chown -R app:app /app/data /app/.cache

USER app
EXPOSE 7860

HEALTHCHECK --interval=30s --timeout=5s --start-period=60s --retries=3 \
    CMD python -c "import urllib.request,os; urllib.request.urlopen(f'http://127.0.0.1:{os.environ[\"PORT\"]}/api/health', timeout=4)"

# --proxy-headers: behind the host's proxy, take the client address from
# X-Forwarded-For so rate limits apply per user, not per proxy. Only safe because
# the container port is reachable through that proxy alone.
CMD ["sh", "-c", "exec uvicorn app.main:build_app --factory --host 0.0.0.0 --port ${PORT} --proxy-headers --forwarded-allow-ips='*'"]
