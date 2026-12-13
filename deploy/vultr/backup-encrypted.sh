#!/usr/bin/env bash
# Encrypt a Postgres custom dump and upload it. Refuses to run when a variable is empty.
# Does not print secret values.
set -euo pipefail
: "${POSTGRES_PASSWORD:?POSTGRES_PASSWORD is required}"
: "${BACKUP_PASSPHRASE:?BACKUP_PASSPHRASE is required}"
: "${BACKUP_S3_ENDPOINT:?BACKUP_S3_ENDPOINT is required}"
: "${BACKUP_S3_BUCKET:?BACKUP_S3_BUCKET is required}"
: "${BACKUP_S3_ACCESS_KEY:?BACKUP_S3_ACCESS_KEY is required}"
: "${BACKUP_S3_SECRET_KEY:?BACKUP_S3_SECRET_KEY is required}"

ROOT=${SOLOB_ROOT:-/opt/solob}
PGHOST=${PGHOST:-127.0.0.1}
PGPORT=${PGPORT:-5432}
PGUSER=${PGUSER:-solob}
PGDATABASE=${PGDATABASE:-solob}
KEEP=${BACKUP_KEEP:-14}
workdir=$(mktemp -d)
trap 'rm -rf "$workdir"' EXIT
stamp=$(date -u +%Y%m%dT%H%M%SZ)
plain="$workdir/solob-$stamp.dump"
enc="$workdir/solob-$stamp.dump.enc"

export PGPASSWORD="$POSTGRES_PASSWORD"
pg_dump -h "$PGHOST" -p "$PGPORT" -U "$PGUSER" -Fc -f "$plain" "$PGDATABASE"
openssl enc -aes-256-cbc -pbkdf2 -salt -in "$plain" -out "$enc" -pass env:BACKUP_PASSPHRASE
sha256sum "$enc" | awk '{print $1}' > "$enc.sha256"
chmod 600 "$enc" "$enc.sha256"

export AWS_ACCESS_KEY_ID="$BACKUP_S3_ACCESS_KEY"
export AWS_SECRET_ACCESS_KEY="$BACKUP_S3_SECRET_KEY"
export AWS_DEFAULT_REGION="${BACKUP_S3_REGION:-us-east-1}"
aws s3 cp "$enc" "s3://$BACKUP_S3_BUCKET/solob/solob-$stamp.dump.enc" --endpoint-url "$BACKUP_S3_ENDPOINT"
aws s3 cp "$enc.sha256" "s3://$BACKUP_S3_BUCKET/solob/solob-$stamp.dump.enc.sha256" --endpoint-url "$BACKUP_S3_ENDPOINT"

mapfile -t old < <(aws s3 ls "s3://$BACKUP_S3_BUCKET/solob/" --endpoint-url "$BACKUP_S3_ENDPOINT" | awk '/solob-.*\.dump\.enc$/ {print $4}' | sort)
if [ "${#old[@]}" -gt "$KEEP" ]; then
  remove=$((${#old[@]} - KEEP))
  for name in "${old[@]:0:remove}"; do
    aws s3 rm "s3://$BACKUP_S3_BUCKET/solob/$name" --endpoint-url "$BACKUP_S3_ENDPOINT"
    aws s3 rm "s3://$BACKUP_S3_BUCKET/solob/${name}.sha256" --endpoint-url "$BACKUP_S3_ENDPOINT" || true
  done
fi
install -d -m 700 "$ROOT/logs"
echo "$(date -Is) backup-encrypted ok solob-$stamp.dump.enc" >> "$ROOT/logs/backup.log"
echo "solob-$stamp.dump.enc"
