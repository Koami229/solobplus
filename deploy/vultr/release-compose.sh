#!/usr/bin/env bash
# Start or update the production compose stack. Prints a release id. Does not invent a host.
set -euo pipefail
ROOT=${SOLOB_ROOT:-/opt/solob}
ENV_FILE=${SOLOB_ENV_FILE:-$ROOT/apps/.env}
cd "$ROOT"
test -f "$ENV_FILE"
set -a
# shellcheck disable=SC1090
. "$ENV_FILE"
set +a
: "${SOLOB_DOMAIN:?SOLOB_DOMAIN is required}"
: "${POSTGRES_PASSWORD:?POSTGRES_PASSWORD is required}"
: "${SESSION_SECRET:?SESSION_SECRET is required}"
: "${SERVICE_SECRET:?SERVICE_SECRET is required}"

compose=(docker compose -f deploy/vultr/docker-compose.yml --env-file "$ENV_FILE")
id=$(date -u +%Y%m%dT%H%M%SZ)
install -d -m 700 "$ROOT/releases/$id"
if [ -f "$ROOT/releases/current" ]; then
  cp "$ROOT/releases/current" "$ROOT/releases/$id/previous"
fi
"${compose[@]}" --profile manual build
"${compose[@]}" up -d
printf '%s\n' "$id" > "$ROOT/releases/current"
echo "$id"
