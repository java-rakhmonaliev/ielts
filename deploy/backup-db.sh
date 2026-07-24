#!/bin/bash
# Nightly Postgres backup to S3.
#
# The box has no AWS CLI (not packaged on this Ubuntu release), but the web
# container already has boto3 and picks up the instance role, so the upload
# goes through there rather than installing anything new.
#
# Keeps the last 14 days locally as a fast restore path; S3 keeps everything.
set -euo pipefail

cd /opt/app
COMPOSE="docker compose --env-file .env --env-file .image.env"
DB=$(grep '^POSTGRES_DB=' .env | cut -d= -f2)
DBUSER=$(grep '^POSTGRES_USER=' .env | cut -d= -f2)
STAMP=$(date +%F-%H%M)
OUT="/var/backups/ielts/db-${STAMP}.sql.gz"

mkdir -p /var/backups/ielts
$COMPOSE exec -T db pg_dump -U "$DBUSER" "$DB" | gzip > "$OUT"

# A truncated dump is worse than none: it restores cleanly and silently loses
# rows. Check the archive is intact and ends the way pg_dump ends before it is
# treated as a backup at all.
gzip -t "$OUT"
zcat "$OUT" | tail -5 | grep -q 'PostgreSQL database dump complete' || {
  echo "backup $OUT is truncated — not uploading" >&2
  exit 1
}

KEY="backups/db-${STAMP}.sql.gz" $COMPOSE exec -T \
  -e KEY web python -c '
import os, sys, boto3
bucket = os.environ["AWS_STORAGE_BUCKET_NAME"]
key = os.environ["KEY"]
boto3.client("s3").upload_fileobj(sys.stdin.buffer, bucket, key)
print("uploaded s3://%s/%s" % (bucket, key))
' < "$OUT"

find /var/backups/ielts -name 'db-*.sql.gz' -mtime +14 -delete
echo "backup complete: $OUT"
