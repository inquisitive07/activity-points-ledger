#!/usr/bin/env bash
# Back up the database AND the uploaded files of every environment that exists (main, and the earlier real and demo). Changes nothing.
#   ./backup.sh             -> ../activity-points-ledger-backups/<date-time>/
#   ./backup.sh /some/dir   -> /some/dir/<date-time>/      (for example an external disk)
# The backup contains student data: it is readable by you only. Keep it out of Git and off shared drives.
set -euo pipefail
cd "$(dirname "$0")"
case "${1:-}" in -*) echo "usage: ./backup.sh [folder]" >&2; exit 1 ;; esac
PARENT=${1:-../activity-points-ledger-backups}
[ -d "$PARENT" ] || { [ $# -eq 0 ] && mkdir -m 700 "$PARENT"; } || { echo "ERROR: no such folder: $PARENT" >&2; exit 1; }
DEST=$(cd "$PARENT" && pwd)/$(date +%Y-%m-%d-%H%M%S)
case "$DEST" in "$PWD"/*) echo "ERROR: choose a folder outside the project, so student data can never be committed" >&2; exit 1 ;; esac
cd vtu-backend
COMPOSE="docker compose -f docker-compose.yml -f docker-compose.frontend.yml"
db() { $COMPOSE exec -T db "$@"; }
db pg_isready -q -U vtu -d postgres || { echo "ERROR: the database is not running. Start it with ./start.sh" >&2; exit 1; }
umask 077
mkdir "$DEST"
fail() { echo "ERROR: $1. This backup is NOT complete: $DEST" >&2; exit 1; }

for env in "main vtu_ledger_main storage_main" "real vtu_ledger_real storage_real" "demo vtu_ledger_frontend storage_frontend"; do
  read -r name database volume <<< "$env"
  [ "$(db psql -U vtu -d postgres -Atc "SELECT 1 FROM pg_database WHERE datname = '$database'")" = 1 ] || continue
  # Database first, then files: files are only ever added, so every file the database names is in the archive.
  db pg_dump -U vtu -Fc "$database" > "$DEST/$name.dump" || fail "the $name database could not be saved"
  db pg_restore -l < "$DEST/$name.dump" > /dev/null || fail "the saved $name database cannot be read"
  docker run --rm -v "vtu-backend_$volume:/files:ro" postgres:16-alpine tar -C /files -cf - . > "$DEST/$name-files.tar" \
    || fail "the $name files could not be saved"
  tar -tf "$DEST/$name-files.tar" | sed 's|^\./||' | sort > "$DEST/.have"
  db psql -U vtu -d "$database" -Atc "SELECT storage_key FROM document" | sort > "$DEST/.need"
  missing=$(comm -13 "$DEST/.have" "$DEST/.need" | wc -l | tr -d ' ')
  echo "$name: $(db psql -U vtu -d "$database" -Atc "SELECT count(*) || ' students, ' || (SELECT count(*) FROM point_ledger) || ' awards, ' || (SELECT count(*) FROM document) || ' documents' FROM student")"
  [ "$missing" = 0 ] || echo "  WARNING: $missing document(s) have no stored file. They were already missing before this backup."
  rm "$DEST/.have" "$DEST/.need"
done
(cd "$DEST" && shasum -a 256 -- *.dump *.tar > SHA256SUMS)
echo "Saved and checked: $DEST"
