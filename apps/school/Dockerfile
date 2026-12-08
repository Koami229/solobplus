# Build context: apps/
FROM python:3.13-slim-bookworm@sha256:281d39ff02e3b389401586134ff9e6572954687822a58055ec07a60ded4e0b7f AS deps
COPY school/requirements.txt /tmp/requirements.txt
RUN python -m venv /venv && /venv/bin/pip install --no-cache-dir -r /tmp/requirements.txt

FROM python:3.13-slim-bookworm@sha256:281d39ff02e3b389401586134ff9e6572954687822a58055ec07a60ded4e0b7f
RUN useradd -r -u 10001 app && mkdir -p /data/storage && chown app /data/storage
COPY --from=deps /venv /venv
WORKDIR /app
COPY school/solob_school ./solob_school
COPY grading/solobgrade.py /grading/solobgrade.py
USER 10001
ENV PATH=/venv/bin:$PATH LOCAL_STORAGE_DIR=/data/storage PYTHONDONTWRITEBYTECODE=1
EXPOSE 8101
CMD ["uvicorn","solob_school.app:app","--host","0.0.0.0","--port","8101"]
HEALTHCHECK --interval=10s --timeout=5s --start-period=15s --retries=5 CMD ["python","-c","import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8101/health', timeout=3).status == 200 else 1)"]
