#!/usr/bin/env bash
# Stop the API and the database. All data is kept (this never removes a volume). Close the website with Ctrl+C.
set -euo pipefail
cd "$(dirname "$0")/vtu-backend"
docker info >/dev/null 2>&1 || { echo "Docker is not running: nothing to stop."; exit 0; }
docker compose -f docker-compose.yml -f docker-compose.frontend.yml stop
echo "Stopped. Your data is kept. Start again with ./start.sh"
