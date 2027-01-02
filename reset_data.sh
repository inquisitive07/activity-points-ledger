#!/usr/bin/env bash
# Return the presentation data (vtu_ledger_main and its files) to the starting state, for example after a rehearsal.
# It makes a backup first and asks you to type the database name. Everything added since the setup goes, including your
# own uploads; they stay in the backup. No other database and no other files are touched.
set -euo pipefail
cd "$(dirname "$0")"
[ $# -eq 0 ] || { echo "usage: ./reset_data.sh" >&2; exit 1; }
DATABASE=vtu_ledger_main; VOLUME=vtu-backend_storage_main        # fixed on purpose: never a parameter
COMPOSE="docker compose -f vtu-backend/docker-compose.yml -f vtu-backend/docker-compose.frontend.yml"
$COMPOSE exec -T db pg_isready -q -U vtu -d postgres </dev/null || { echo "ERROR: the database is not running. Start it with ./start.sh" >&2; exit 1; }
echo "This removes everything in $DATABASE and its uploaded files, then fills it with the starting data again."
echo "A backup is made first. Your own uploads, claims and awards since the setup will be in that backup only."
printf 'Type %s to continue: ' "$DATABASE"; read -r typed
[ "$typed" = "$DATABASE" ] || { echo "Nothing was changed."; exit 1; }
./backup.sh || { echo "Nothing was removed: the backup failed." >&2; exit 1; }
$COMPOSE stop api-frontend
$COMPOSE exec -T db psql -q -U vtu -d postgres -v ON_ERROR_STOP=1 -c "DROP DATABASE IF EXISTS $DATABASE WITH (FORCE)" </dev/null
docker run --rm -v "$VOLUME:/files" postgres:16-alpine sh -c 'find /files -mindepth 1 -delete'
exec ./start.sh
