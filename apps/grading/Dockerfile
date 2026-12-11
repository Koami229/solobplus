# Build context: repository root.
#   docker build -f apps/grading/Dockerfile .
# The process reads one SOLOBGRADE1 job on stdin and exits. It is not a daemon.
FROM debian:bookworm-slim AS build
RUN apt-get update && apt-get install -y --no-install-recommends cmake make g++ ca-certificates \
    && rm -rf /var/lib/apt/lists/*
WORKDIR /src
COPY apps/grading /src
RUN cmake -S . -B build && cmake --build build --target solob-grade

FROM debian:bookworm-slim
RUN useradd -r -u 10001 app
COPY --from=build /src/build/solob-grade /usr/local/bin/solob-grade
USER 10001
ENTRYPOINT ["/usr/local/bin/solob-grade"]
