#!/usr/bin/env bash
# Restore a backup made by ./backup.sh.
#   ./restore.sh <backup folder> main|real|demo         into a NEW database and a NEW file store, to look at or test
#   ./restore.sh <backup folder> main|real|demo --replace  over the environment itself, after a fresh backup and after you
#                                                       type its name. Everything saved since that backup is lost.
set -euo pipefail
usage() { sed -n '2,5p' "$0" >&2; exit 1; }
[ $# -ge 2 ] && [ $# -le 3 ] || usage
FROM=$(cd "$1" 2>/dev/null && pwd) || { echo "ERROR: no such folder: $1" >&2; exit 1; }
NAME=$2; MODE=${3:-}
case "$NAME" in main) DATABASE=vtu_ledger_main; VOLUME=storage_main ;; real) DATABASE=vtu_ledger_real; VOLUME=storage_real ;; demo) DATABASE=vtu_ledger_frontend; VOLUME=storage_frontend ;; *) usage ;; esac
[ -z "$MODE" ] || [ "$MODE" = --replace ] || usage
cd "$(dirname "$0")"
[ -f "$FROM/$NAME.dump" ] && [ -f "$FROM/$NAME-files.tar" ] || { echo "ERROR: $FROM has no '$NAME' backup" >&2; exit 1; }
(cd "$FROM" && shasum -a 256 -c SHA256SUMS >/dev/null) || { echo "ERROR: the backup is damaged (checksums differ)" >&2; exit 1; }

ROOT=$PWD; cd vtu-backend
COMPOSE="docker compose -f docker-compose.yml -f docker-compose.frontend.yml"
db() { $COMPOSE exec -T db "$@"; }
db pg_isready -q -U vtu -d postgres </dev/null || { echo "ERROR: the database is not running. Start it with ./start.sh" >&2; exit 1; }
STAMP=$(date +%Y%m%d%H%M%S)
if [ "$MODE" = --replace ]; then
  echo "This replaces ALL data and files of the $NAME environment ($DATABASE) with the backup in $FROM."
  printf 'Type %s to continue: ' "$DATABASE"; read -r typed
  [ "$typed" = "$DATABASE" ] || { echo "Nothing was changed."; exit 1; }
  "$ROOT/backup.sh"                                                       # what is there now stays recoverable
fi
# Always restore into something new first: the environment is touched only once that has worked.
NEW_DB="restored_${NAME}_$STAMP"; NEW_VOLUME="vtu-restored-$NAME-$STAMP"
db createdb -U vtu "$NEW_DB"
db psql -q -U vtu -d postgres -c "REVOKE CONNECT ON DATABASE $NEW_DB FROM PUBLIC"
db pg_restore -U vtu -d "$NEW_DB" --no-privileges --exit-on-error < "$FROM/$NAME.dump"
docker volume create "$NEW_VOLUME" >/dev/null
docker run --rm -i -v "$NEW_VOLUME:/files" postgres:16-alpine tar -C /files -xf - < "$FROM/$NAME-files.tar"
echo "Restored: $(db psql -U vtu -d "$NEW_DB" -Atc "SELECT count(*) || ' students, ' || (SELECT count(*) FROM point_ledger) || ' awards, ' || (SELECT count(*) FROM document) || ' documents' FROM student")"
if [ "$MODE" != --replace ]; then
  echo "Database: $NEW_DB   Files: Docker volume $NEW_VOLUME"
  echo "The $NAME environment was not touched. To remove this copy later:"
  echo "  (cd vtu-backend && $COMPOSE exec db dropdb -U vtu $NEW_DB) && docker volume rm $NEW_VOLUME"
  exit 0
fi
$COMPOSE stop api-frontend
db psql -q -U vtu -d postgres -v ON_ERROR_STOP=1 <<SQL
SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname = '$DATABASE' \g /dev/null
BEGIN;
ALTER DATABASE $DATABASE RENAME TO replaced_${NAME}_$STAMP;
ALTER DATABASE $NEW_DB RENAME TO $DATABASE;
COMMIT;
SQL
docker run --rm -v "$NEW_VOLUME:/from:ro" -v "vtu-backend_$VOLUME:/files" postgres:16-alpine cp -a /from/. /files/
docker volume rm "$NEW_VOLUME" >/dev/null
echo "Done. The previous database is kept as replaced_${NAME}_$STAMP. ./start.sh opens vtu_ledger_main only."
