# Build context: repository root
FROM python:3.13-slim-bookworm@sha256:281d39ff02e3b389401586134ff9e6572954687822a58055ec07a60ded4e0b7f AS deps
COPY apps/flow/requirements.txt /tmp/requirements.txt
RUN python -m venv /venv && /venv/bin/pip install --no-cache-dir -r /tmp/requirements.txt

FROM debian:bookworm-slim AS grader
RUN apt-get update && apt-get install -y --no-install-recommends cmake make g++ ca-certificates \
    && rm -rf /var/lib/apt/lists/*
WORKDIR /src
COPY apps/grading /src
RUN cmake -S . -B build && cmake --build build --target solob-grade

FROM python:3.13-slim-bookworm@sha256:281d39ff02e3b389401586134ff9e6572954687822a58055ec07a60ded4e0b7f
RUN useradd -r -u 10001 app
COPY --from=deps /venv /venv
COPY --from=grader /src/build/solob-grade /grading/build/solob-grade
WORKDIR /app
COPY apps/flow/solob_flow ./solob_flow
COPY apps/grading/solobgrade.py /grading/solobgrade.py
COPY workflows /workflows
USER 10001
ENV PATH=/venv/bin:$PATH SOLOB_WORKFLOWS=/workflows GRADER_BIN=/grading/build/solob-grade PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
EXPOSE 8103
CMD ["uvicorn", "solob_flow.app:app", "--host", "0.0.0.0", "--port", "8103"]
HEALTHCHECK --interval=10s --timeout=5s --start-period=15s --retries=5 CMD ["python","-c","import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8103/health', timeout=3).status == 200 else 1)"]
