# Build context: apps/
FROM python:3.13-slim-bookworm@sha256:281d39ff02e3b389401586134ff9e6572954687822a58055ec07a60ded4e0b7f AS deps
COPY business-python/requirements.txt /tmp/requirements.txt
RUN python -m venv /venv && /venv/bin/pip install --no-cache-dir -r /tmp/requirements.txt

FROM python:3.13-slim-bookworm@sha256:281d39ff02e3b389401586134ff9e6572954687822a58055ec07a60ded4e0b7f
RUN useradd -r -u 10001 app && mkdir -p /data/storage && chown app /data/storage
COPY --from=deps /venv /venv
WORKDIR /app
COPY business-python/solob_business ./solob_business
USER 10001
ENV PATH=/venv/bin:$PATH LOCAL_STORAGE_DIR=/data/storage PORT=8102 BIND_HOST=0.0.0.0 PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
EXPOSE 8102
CMD ["python", "-m", "solob_business"]
HEALTHCHECK --interval=10s --timeout=5s --start-period=15s --retries=5 CMD ["python","-c","import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8102/health', timeout=3).status == 200 else 1)"]
