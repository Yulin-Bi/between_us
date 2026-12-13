#!/usr/bin/env bash
# Daily automated PostgreSQL backup for self-hosted Supabase (keeps ONLY the latest verified archive)
# Keep owners, grants, schema dependencies and publications in a restorable archive.
set -euo pipefail
umask 077

BACKUP_DIR="${BACKUP_DIR:-$HOME/zhijian/backups}"
CONTAINER_NAME="${CONTAINER_NAME:-zhijian-sb-db}"
BACKUP_DB="${BACKUP_DB:-postgres}"
OFFSITE_DIR="${BACKUP_OFFSITE_DIR:-}"
AGE_RECIPIENT="${BACKUP_AGE_RECIPIENT:-}"

if [[ -n "$OFFSITE_DIR" || -n "$AGE_RECIPIENT" ]]; then
  [[ -d "$OFFSITE_DIR" && -n "$AGE_RECIPIENT" ]] || {
    echo 'Set BACKUP_OFFSITE_DIR and BACKUP_AGE_RECIPIENT together.' >&2
    exit 1
  }
  command -v age >/dev/null
fi

mkdir -p "$BACKUP_DIR"
STAMP="$(date -u +%Y%m%dT%H%M%S%NZ)"
OUT_FILE="$BACKUP_DIR/zhijian-pg-${STAMP}.dump"
TMP_FILE="$(mktemp "$BACKUP_DIR/.zhijian-pg-${STAMP}.XXXXXX")"
OFFSITE_TMP=''

cleanup() {
  rm -f -- "$TMP_FILE"
  if [[ -n "$OFFSITE_TMP" ]]; then rm -f -- "$OFFSITE_TMP"; fi
}
trap cleanup EXIT

docker exec "$CONTAINER_NAME" sh -ec '
  export PGPASSWORD="${PGPASSWORD:-${POSTGRES_PASSWORD:-}}"
  exec pg_dump --no-password -U supabase_admin --dbname "$1" --format=custom
' backup "$BACKUP_DB" > "$TMP_FILE"

docker exec -i "$CONTAINER_NAME" pg_restore --file=/dev/null < "$TMP_FILE"
mv -- "$TMP_FILE" "$OUT_FILE"

if [[ -n "$OFFSITE_DIR" ]]; then
  OFFSITE_TMP="$(mktemp "$OFFSITE_DIR/.zhijian-pg-${STAMP}.XXXXXX")"
  age --encrypt --recipient "$AGE_RECIPIENT" "$OUT_FILE" > "$OFFSITE_TMP"
  mv -- "$OFFSITE_TMP" "$OFFSITE_DIR/$(basename "$OUT_FILE").age"
fi

OUT_BASENAME="$(basename "$OUT_FILE")"
find "$BACKUP_DIR" -maxdepth 1 -type f \( -name 'zhijian-pg-*.dump' -o -name 'zhijian-pg-*.sql.gz' \) ! -name "$OUT_BASENAME" -delete
echo "Backup saved (single latest retained): $OUT_FILE ($(du -h "$OUT_FILE" | cut -f1))"
