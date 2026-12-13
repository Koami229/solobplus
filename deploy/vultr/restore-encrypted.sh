#!/usr/bin/env bash
# Download the newest encrypted dump, decrypt it, restore into a throwaway database, then drop it.
# Refuses to run when a variable is empty. Does not replace the live database.
set -euo pipefail
: "${POSTGRES_PASSWORD:?POSTGRES_PASSWORD is required}"
: "${BACKUP_PASSPHRASE:?BACKUP_PASSPHRASE is required}"
: "${BACKUP_S3_ENDPOINT:?BACKUP_S3_ENDPOINT is required}"
: "${BACKUP_S3_BUCKET:?BACKUP_S3_BUCKET is required}"
: "${BACKUP_S3_ACCESS_KEY:?BACKUP_S3_ACCESS_KEY is required}"
: "${BACKUP_S3_SECRET_KEY:?BACKUP_S3_SECRET_KEY is required}"

PGHOST=${PGHOST:-127.0.0.1}
PGPORT=${PGPORT:-5432}
PGUSER=${PGUSER:-solob}
PGDATABASE=${PGDATABASE:-solob}
export AWS_ACCESS_KEY_ID="$BACKUP_S3_ACCESS_KEY"
export AWS_SECRET_ACCESS_KEY="$BACKUP_S3_SECRET_KEY"
export AWS_DEFAULT_REGION="${BACKUP_S3_REGION:-us-east-1}"
export PGPASSWORD="$POSTGRES_PASSWORD"

key=${1:-$(aws s3 ls "s3://$BACKUP_S3_BUCKET/solob/" --endpoint-url "$BACKUP_S3_ENDPOINT" | awk '/solob-.*\.dump\.enc$/ {print $4}' | sort | tail -1)}
if [ -z "$key" ]; then
  echo "No encrypted dump in the bucket." >&2
  exit 1
fi
workdir=$(mktemp -d)
trap 'rm -rf "$workdir"' EXIT
aws s3 cp "s3://$BACKUP_S3_BUCKET/solob/$key" "$workdir/dump.enc" --endpoint-url "$BACKUP_S3_ENDPOINT"
aws s3 cp "s3://$BACKUP_S3_BUCKET/solob/${key}.sha256" "$workdir/dump.enc.sha256" --endpoint-url "$BACKUP_S3_ENDPOINT"
echo "$(cat "$workdir/dump.enc.sha256")  $workdir/dump.enc" | sha256sum -c -
openssl enc -d -aes-256-cbc -pbkdf2 -in "$workdir/dump.enc" -out "$workdir/dump" -pass env:BACKUP_PASSPHRASE

scratch="solob_restore_$(date +%s)"
createdb -h "$PGHOST" -p "$PGPORT" -U "$PGUSER" "$scratch"
cleanup() { dropdb -h "$PGHOST" -p "$PGPORT" -U "$PGUSER" "$scratch" || true; }
trap 'cleanup; rm -rf "$workdir"' EXIT
pg_restore --no-owner -h "$PGHOST" -p "$PGPORT" -U "$PGUSER" -d "$scratch" "$workdir/dump"
live=$(psql -h "$PGHOST" -p "$PGPORT" -U "$PGUSER" -d "$PGDATABASE" -Atc "SELECT count(*) FROM information_schema.tables WHERE table_schema='public'")
copy=$(psql -h "$PGHOST" -p "$PGPORT" -U "$PGUSER" -d "$scratch" -Atc "SELECT count(*) FROM information_schema.tables WHERE table_schema='public'")
if [ "$live" != "$copy" ]; then
  echo "restore-test mismatch live=$live copy=$copy" >&2
  exit 1
fi
echo "restore-test ok $key tables=$copy"
