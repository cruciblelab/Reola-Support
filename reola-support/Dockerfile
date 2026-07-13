FROM python:3.11-slim

# Don't buffer stdout/stderr (so logs show up promptly under Docker) and don't
# write .pyc files into the image layer.
ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1

WORKDIR /app

# libmagic1 is the system library python-magic binds to for upload sniffing.
# curl is used by the HEALTHCHECK below.
RUN apt-get update && apt-get install -y --no-install-recommends \
    libmagic1 \
    curl \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY server/ ./server/

# Run as an unprivileged account, not root (mirrors the bare-metal installer,
# which runs the systemd service as a dedicated 'reola-support' user). data/ and
# uploads/ are the only writable paths, so create them and hand them to that
# user before dropping privileges.
RUN useradd --system --no-create-home --shell /usr/sbin/nologin reola-support \
    && mkdir -p data uploads \
    && chown -R reola-support:reola-support /app

USER reola-support

EXPOSE 8000

# Surfaces the app's own /health check to the orchestrator (compose, swarm, k8s)
# so a wedged-but-listening process is restarted instead of silently serving
# errors. /health returns 503 when the DB is unreachable, which fails the probe.
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD curl -fsS http://127.0.0.1:8000/health || exit 1

CMD ["python", "-m", "uvicorn", "server.main:app", "--host", "0.0.0.0", "--port", "8000"]
