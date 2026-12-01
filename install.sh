#!/usr/bin/env bash
# Idempotent installer for series-fetcher + its own MeTube instance.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$ROOT"

say() { printf '\n== %s\n' "$*"; }

if ! command -v docker >/dev/null 2>&1; then
  say "Docker is missing. Installing it via the official script (sudo password may be requested)."
  if command -v curl >/dev/null 2>&1; then
    curl -fsSL https://get.docker.com | sudo sh
  elif command -v wget >/dev/null 2>&1; then
    wget -qO- https://get.docker.com | sudo sh
  else
    echo "Neither curl nor wget is available. Install Docker manually, then rerun this script." >&2
    exit 1
  fi
fi

if ! docker info >/dev/null 2>&1; then
  echo "Docker is installed but this user cannot reach the daemon. Run:" >&2
  echo "  sudo usermod -aG docker \"\$USER\" && newgrp docker" >&2
  exit 1
fi

if ! docker compose version >/dev/null 2>&1; then
  echo "Docker Compose v2 is required (docker compose version)." >&2
  exit 1
fi

say "Creating directories"
mkdir -p downloads metube-state fetcher-state

if [ ! -f .env ]; then
  cp .env.example .env
  chmod 600 .env
  say "Created .env from .env.example (mode 600)"
else
  say "Keeping existing .env"
fi

set -a
# shellcheck disable=SC1091
. ./.env
set +a
FETCHER_PORT="${FETCHER_PORT:-3000}"
METUBE_PORT="${METUBE_PORT:-8086}"

say "Pulling pinned images"
docker compose pull

say "Starting containers"
docker compose up -d

say "Waiting for services"
for _ in $(seq 1 30); do
  if curl -fsS --max-time 3 "http://127.0.0.1:${FETCHER_PORT}/health" >/dev/null 2>&1; then
    break
  fi
  sleep 1
done

if ! curl -fsS --max-time 3 "http://127.0.0.1:${FETCHER_PORT}/health" >/dev/null 2>&1; then
  echo "Fetcher did not become healthy. Check: docker compose logs fetcher" >&2
  exit 1
fi

say "Done"
printf 'Fetcher UI: http://localhost:%s/\n' "$FETCHER_PORT"
printf 'MeTube UI:  http://localhost:%s/\n' "$METUBE_PORT"
printf 'Data:       %s\n' "$ROOT"
printf 'Edit config: %s/.env (then: docker compose up -d)\n' "$ROOT"
