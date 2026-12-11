#!/usr/bin/env bash
# Return to the previous recorded release id. Data is left in place (migrations are additive).
set -euo pipefail
ROOT=${SOLOB_ROOT:-/opt/solob}
id=${1:?usage: rollback-compose.sh <release-id>}
prev="$ROOT/releases/$id/previous"
if [ ! -f "$prev" ]; then
  echo "No previous release recorded for $id." >&2
  exit 1
fi
target=$(cat "$prev")
if [ ! -d "$ROOT/releases/$target" ]; then
  echo "Previous release $target is not on disk." >&2
  exit 1
fi
printf '%s\n' "$target" > "$ROOT/releases/current"
echo "rollback recorded $target"
echo "Rebuild that release on the VM with the same git checkout, then run release-compose.sh."
