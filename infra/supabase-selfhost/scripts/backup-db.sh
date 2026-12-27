#!/usr/bin/env bash
# Daily automated PostgreSQL backup for self-hosted Supabase (retain multiple verified recovery points)
# Keep owners, grants, schema dependencies and publications in a restorable archive.
set -euo pipefail
umask 077

warn() {
  printf '%s\n' "$1" >&2
  if command -v logger >/dev/null; then
    logger -p user.warning -t zhijian-backup -- "$1" || true
  fi
}
trap 'rc=$?; if (( rc != 0 )); then warn "Backup failed (exit $rc). Check the service and last verified archive."; fi' EXIT

BACKUP_DIR="${BACKUP_DIR:-$HOME/zhijian/backups}"
CONTAINER_NAME="${CONTAINER_NAME:-zhijian-sb-db}"
BACKUP_DB="${BACKUP_DB:-postgres}"
KEEP="${BACKUP_KEEP:-7}"
if [[ ! "$KEEP" =~ ^[1-9][0-9]{0,3}$ ]] || (( KEEP < 2 )); then
  echo 'BACKUP_KEEP must be an integer from 2 to 9999.' >&2
  exit 2
fi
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
exec 9>"$BACKUP_DIR/.backup.lock"
flock -n 9 || { echo 'Backup already running' >&2; exit 1; }
STAMP="$(date -u +%Y%m%dT%H%M%S%NZ)"
OUT_FILE="$BACKUP_DIR/zhijian-pg-${STAMP}.dump"
TMP_FILE="$(mktemp "$BACKUP_DIR/.zhijian-pg-${STAMP}.XXXXXX")"
OFFSITE_TMP=''

cleanup() {
  rm -f -- "$TMP_FILE"
  if [[ -n "$OFFSITE_TMP" ]]; then rm -f -- "$OFFSITE_TMP"; fi
}
trap 'rc=$?; cleanup; if (( rc != 0 )); then warn "Backup failed (exit $rc). Check the service and last verified archive."; fi' EXIT

if [[ ! -s "$BACKUP_DIR/restore-drill.latest" ]] ||
   [[ -n "$(find "$BACKUP_DIR/restore-drill.latest" -maxdepth 0 -mtime +29 -print -quit)" ]]; then
  warn 'No verified restore drill in the last 30 days.'
fi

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

# Prune only files in our timestamped format, after *all* required steps
# succeeded. Never remove the new archive even after a system clock reset.
shopt -s nullglob
export LC_ALL=C
archives=("$BACKUP_DIR"/zhijian-pg-*.dump)
kept=1
for ((i=${#archives[@]}-1; i>=0; i--)); do
  old="${archives[i]}"
  [[ "$old" != "$OUT_FILE" && -f "$old" && ! -L "$old" ]] || continue
  [[ "${old##*/}" =~ ^zhijian-pg-[0-9]{8}T[0-9]{15}Z\.dump$ ]] || continue
  if (( kept < KEEP )); then
    ((kept+=1))
  else
    rm -- "$old"
  fi
done
echo "Backup verified ($kept of $KEEP retained): $OUT_FILE ($(du -h "$OUT_FILE" | cut -f1))"
