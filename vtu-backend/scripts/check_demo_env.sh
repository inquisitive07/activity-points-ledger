#!/usr/bin/env bash
# Read-only preflight: React (5173) -> API (8002) -> the database of the chosen environment.
# Run from vtu-backend/:  ./scripts/check_demo_env.sh [vtu_ledger_real | vtu_ledger_frontend]   (default: the demo)
# It changes nothing: no migration, no restart, no login. Each failed check prints the fix.
set -u
cd "$(dirname "$0")/.." || exit 1
API=http://localhost:8002
ORIGIN=http://localhost:5173
COMPOSE="docker compose -f docker-compose.yml -f docker-compose.frontend.yml"
DATABASE=${1:-vtu_ledger_frontend}
fail=0
ok()  { printf '  ok    %s\n' "$1"; }
bad() { printf '  FAIL  %s\n        fix: %s\n' "$1" "$2"; fail=1; }

echo "Checking the environment"

# 1. The React app must call the 8002 API (never 8001, which serves vtu_ledger).
env_url=$(grep -E '^VITE_API_BASE_URL=' ../vtu-ledger/.env 2>/dev/null | tail -1 | cut -d= -f2-)
if [ "$env_url" = "$API" ]; then ok "vtu-ledger/.env VITE_API_BASE_URL=$API"
else bad "vtu-ledger/.env VITE_API_BASE_URL is '${env_url:-unset}'" "set VITE_API_BASE_URL=$API, then restart npm run dev"; fi

# 2. The api-frontend container must use the chosen database.
db_name=$($COMPOSE exec -T api-frontend sh -c 'echo "${DATABASE_URL##*/}"' 2>/dev/null | tr -d '\r')
if [ "$db_name" = "$DATABASE" ]; then ok "api-frontend uses database $DATABASE"
elif [ -z "$db_name" ]; then bad "api-frontend container is not running" "run ./start.sh"
else bad "api-frontend uses database '$db_name'" "run ./start.sh (real) or ./start.sh --demo"; fi

# 3. /health: the database answers AND its schema matches the code (503 = a migration is pending).
health=$(curl -s -m 10 -w '\n%{http_code}' "$API/health" 2>/dev/null)
code=$(printf '%s' "$health" | tail -1); body=$(printf '%s' "$health" | sed '$d')
case "$code" in
  200) ok "API $API/health: $body" ;;
  503) bad "API schema out of date: $body" \
           "$COMPOSE exec api-frontend alembic upgrade head   (applies pending migrations to $DATABASE)" ;;
  000) bad "API $API is not reachable" "run ./start.sh; then: docker logs vtu-backend-api-frontend-1" ;;
  *)   bad "API /health answered HTTP $code: $body" "docker logs --tail 80 vtu-backend-api-frontend-1" ;;
esac

# 4. CORS: the browser at 5173 may send authenticated requests.
allowed=$(curl -s -m 10 -o /dev/null -D - -X OPTIONS "$API/requests" -H "Origin: $ORIGIN" \
  -H 'Access-Control-Request-Method: GET' -H 'Access-Control-Request-Headers: authorization' 2>/dev/null \
  | tr -d '\r' | awk -F': ' 'tolower($1)=="access-control-allow-origin"{print $2}')
if [ "$allowed" = "$ORIGIN" ]; then ok "CORS allows $ORIGIN"
else bad "CORS does not allow $ORIGIN" "add $ORIGIN to CORS_ORIGINS in .env.real or .env.frontend, then restart api-frontend"; fi

# 5. Vite dev server (optional at this point).
if curl -s -m 5 -o /dev/null "$ORIGIN"; then ok "React dev server is up at $ORIGIN"
else printf '  info  React dev server not running: cd ../vtu-ledger && npm run dev\n'; fi

[ $fail -eq 0 ] && echo "All checks passed." || echo "Some checks failed (see fixes above)."
exit $fail
