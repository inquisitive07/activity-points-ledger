#!/usr/bin/env bash
# Start the whole project: database, API and website. Safe to run as often as you like; it never deletes data.
#   ./start.sh            then open http://localhost:5173 (Ctrl+C stops the website only)
#   ./start.sh --build    also rebuild the API image (after changing requirements*.txt or the Dockerfile)
#   ./stop.sh             stop everything, keeping all data
#   ./reset_data.sh       back to the starting data, after a backup
set -euo pipefail
cd "$(dirname "$0")"
ROOT=$PWD
say()  { printf '\n==> %s\n' "$1"; }
die()  { printf '\nERROR: %s\n' "$1" >&2; exit 1; }
BUILD=
for option in "$@"; do
  case "$option" in --build) BUILD=1 ;; *) die "unknown option '$option' (only --build)" ;; esac
done

command -v docker >/dev/null || die "Docker is not installed. Get Docker Desktop from https://www.docker.com"
command -v npm >/dev/null || die "Node.js is not installed. Get it from https://nodejs.org"

say "Docker"
if ! docker info >/dev/null 2>&1; then
  [ "$(uname)" = Darwin ] && open -a Docker
  printf 'waiting for Docker Desktop'
  for _ in $(seq 90); do docker info >/dev/null 2>&1 && break; printf '.'; sleep 2; done; echo
  docker info >/dev/null 2>&1 || die "Docker did not start. Open Docker Desktop, wait until it is running, and try again."
fi
echo "running"

say "Settings"
value() { sed -n "s|^$2=||p" "$1" | tail -1; }     # value FILE KEY
put() {                                           # put FILE KEY VALUE: replace the line, or add it
  local tmp; tmp=$(mktemp "$1.XXXXXX")            # private (0600) and in the same folder
  awk -v k="$2" -v v="$3" 'index($0, k "=") == 1 { if (!d) print k "=" v; d = 1; next } { print } END { if (!d) print k "=" v }' "$1" > "$tmp"
  mv "$tmp" "$1"
}
new_env() {                                       # template -> private env file with its own random JWT secret
  [ -f "$2" ] && return
  (umask 077; cat "$1" > "$2"); put "$2" JWT_SECRET "$(openssl rand -hex 32)"; echo "created $2"
}
new_env vtu-backend/.env.example vtu-backend/.env
MAIN=vtu-backend/.env.main
new_env vtu-backend/.env.main.example $MAIN
chmod 600 vtu-backend/.env $MAIN
[ -n "$(value $MAIN SAMPLE_PASSWORD)" ] || { put $MAIN SAMPLE_PASSWORD "$(openssl rand -hex 6)"; echo "new password for the sample logins (in $MAIN)"; }
[ -n "$(value vtu-backend/.env DB_PASSWORD)" ] || { put vtu-backend/.env DB_PASSWORD "$(openssl rand -hex 24)"; echo "new database password"; }
OWNER="postgresql+psycopg://vtu:$(value vtu-backend/.env DB_PASSWORD)@db:5432"
put vtu-backend/.env DATABASE_URL "$OWNER/vtu_ledger"
app_env() {                                       # app_env FILE ACCOUNT DATABASE: the API's own account, and the owner for migrations
  case "$(value "$1" DATABASE_URL)" in
    *"://$2:APP_PASSWORD@"*) ;;                   # straight from the template
    *"://$2:"*) put "$1" MIGRATION_DATABASE_URL "$OWNER/$3"; return ;;
  esac
  put "$1" DATABASE_URL "postgresql+psycopg://$2:$(openssl rand -hex 24)@db:5432/$3"
  put "$1" MIGRATION_DATABASE_URL "$OWNER/$3"
}
DATABASE=vtu_ledger_main
app_env $MAIN ledger_main $DATABASE
[ -f vtu-ledger/.env ] || { cp vtu-ledger/.env.example vtu-ledger/.env; echo "created vtu-ledger/.env"; }
echo "ok: $DATABASE"

cd vtu-backend
COMPOSE="docker compose -f docker-compose.yml -f docker-compose.frontend.yml"

say "Database"
$COMPOSE up -d --wait db
psql() { $COMPOSE exec -T db psql -U vtu -v ON_ERROR_STOP=1 "$@"; }
# Keep the owner's password equal to .env (inside the container no password is needed). Through stdin: never in `ps`.
echo "ALTER ROLE vtu PASSWORD '$(value .env DB_PASSWORD)'" | psql -q -d postgres
echo 'REVOKE CONNECT ON DATABASE vtu_ledger FROM PUBLIC' | psql -q -d postgres      # the API accounts open only their own database
if [ "$(psql -d postgres -Atc "SELECT 1 FROM pg_database WHERE datname = '$DATABASE'")" != 1 ]; then
  psql -d postgres -c "CREATE DATABASE $DATABASE"
fi

say "API"
if [ -n "$BUILD" ] || ! docker image inspect vtu-backend-api >/dev/null 2>&1; then
  echo "building the image (the first time takes several minutes)"
  $COMPOSE build api
fi
$COMPOSE up -d --no-deps api-frontend             # applies pending migrations, then starts
printf 'waiting for http://localhost:8002/health'
for _ in $(seq 90); do curl -fs -m 5 -o /dev/null http://localhost:8002/health && break; printf '.'; sleep 2; done; echo
curl -fs -m 5 -o /dev/null http://localhost:8002/health || {
  $COMPOSE logs --tail 40 api-frontend; die "The API did not become healthy. Its last log lines are above."; }
$COMPOSE exec -T api-frontend python scripts/seed_main.py              # students, clubs, activity: only into an empty database
LOGINS="$ROOT/vtu-ledger/src/dev/sample-logins.local.json"             # names real students: private and git-ignored
mkdir -p "$(dirname "$LOGINS")"
(umask 077; $COMPOSE exec -T api-frontend python scripts/seed_main.py --logins > "$LOGINS.tmp") && mv "$LOGINS.tmp" "$LOGINS"
./scripts/check_env.sh "$DATABASE" || die "The checks above failed."

say "Website"
cd "$ROOT/vtu-ledger"
if [ ! -d node_modules ] || [ package-lock.json -nt node_modules/.package-lock.json ]; then npm install; fi
if pid=$(lsof -tiTCP:5173 -sTCP:LISTEN 2>/dev/null | head -1) && [ -n "$pid" ]; then
  if curl -s -m 5 http://localhost:5173 | grep -q '/src/main.jsx'; then
    echo "already running at http://localhost:5173"; exit 0
  fi
  die "Port 5173 is used by another program (process $pid: $(ps -o comm= -p "$pid")). Close it and try again."
fi
echo "http://localhost:5173  (Ctrl+C stops the website; ./stop.sh stops the rest)"
exec npm run dev -- --strictPort
