#!/usr/bin/env bash
# Local checks for the Vultr files. No network and no server.
set -euo pipefail
root=$(CDPATH= cd -- "$(dirname "$0")/../.." && pwd)
cd "$root"

for f in deploy/vultr/*.sh; do
  bash -n "$f"
done

if env -i bash deploy/vultr/bootstrap.sh --check >/dev/null 2>&1; then
  echo "bootstrap --check should fail without variables" >&2
  exit 1
fi
if env -i SOLOB_DOMAIN=ci.invalid ADMIN_SSH_CIDR=0.0.0.0/0 bash deploy/vultr/bootstrap.sh --check >/dev/null 2>&1; then
  echo "bootstrap --check should refuse the whole internet" >&2
  exit 1
fi
env -i SOLOB_DOMAIN=ci.invalid ADMIN_SSH_CIDR=203.0.113.10/32 bash deploy/vultr/bootstrap.sh --check >/dev/null

if env -i bash deploy/vultr/backup-encrypted.sh >/dev/null 2>&1; then
  echo "backup should refuse an empty environment" >&2
  exit 1
fi

if grep -q 'example.online' deploy/vultr/Caddyfile; then
  echo "Caddyfile must not contain a stand-in domain" >&2
  exit 1
fi
grep -q '{$SOLOB_DOMAIN}' deploy/vultr/Caddyfile
grep -q 'postgres:17' deploy/vultr/docker-compose.yml
grep -q 'flow-worker' deploy/vultr/docker-compose.yml
grep -q 'grading:' deploy/vultr/docker-compose.yml

# The example file must not carry a filled secret or a public address.
if grep -E '^[A-Z0-9_]+=.+' deploy/vultr/env.example | grep -Ev '=(local|simulate|587|14)$'; then
  echo "env.example has a filled value that is not a safe default" >&2
  exit 1
fi

echo "vultr self-check ok"
