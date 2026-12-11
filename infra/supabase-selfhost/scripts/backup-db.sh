#!/usr/bin/env bash
# Daily automated PostgreSQL backup for self-hosted Supabase (keeps last 14 days)
# Uses temp file + gzip integrity test + atomic rename so a failed dump never leaves a corrupt archive.
set -euo pipefail

BACKUP_DIR="${BACKUP_DIR:-$HOME/zhijian/backups}"
RETENTION_DAYS="${RETENTION_DAYS:-14}"
CONTAINER_NAME="${CONTAINER_NAME:-zhijian-sb-db}"

mkdir -p "$BACKUP_DIR"
STAMP="$(date -u +%Y%m%dT%H%M%SZ)"
TMP_FILE="$BACKUP_DIR/.zhijian-pg-${STAMP}.sql.gz.tmp"
OUT_FILE="$BACKUP_DIR/zhijian-pg-${STAMP}.sql.gz"

trap 'rm -f "$TMP_FILE"' ERR

docker exec "$CONTAINER_NAME" pg_dump \
  -U supabase_admin \
  -d postgres \
  --schema=auth \
  --schema=public \
  --schema=private \
  --no-owner \
  --no-privileges \
  | gzip -9 > "$TMP_FILE"

gzip -t "$TMP_FILE"
chmod 600 "$TMP_FILE"
mv -f "$TMP_FILE" "$OUT_FILE"

find "$BACKUP_DIR" -name 'zhijian-pg-*.sql.gz' -mtime +"$RETENTION_DAYS" -delete
echo "Backup saved: $OUT_FILE ($(du -h "$OUT_FILE" | cut -f1))"
