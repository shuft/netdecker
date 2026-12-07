#!/usr/bin/env bash
# Update the Netdecker container on your server to the newest published image, then check it answers.
# GitHub Actions builds and publishes the image (.github/workflows/ci.yml): main as :edge, a release tag v1.2.3 as
# :latest. The server's compose file says which one it follows (docker-compose.yml is an example). The data is never
# touched: it's in the stack's data folder.
# Where the server is: deploy.env beside this script (not in git; copy deploy.env.example):
#   DEPLOY_SSH    user@host: the Docker host, reached over ssh
#   DEPLOY_KEY    an ssh key file (optional: ssh's own choice otherwise)
#   DEPLOY_STACK  the compose stack's folder on that host
#   DEPLOY_URL    the app's address, checked after the restart (optional)
# Usage: ./deploy.sh
set -euo pipefail
cd "$(dirname "$0")"
[ -f deploy.env ] && . ./deploy.env
: "${DEPLOY_SSH:?not set: copy deploy.env.example to deploy.env and fill it in}"
: "${DEPLOY_STACK:?not set: copy deploy.env.example to deploy.env and fill it in}"
RSH="ssh"; [ -n "${DEPLOY_KEY:-}" ] && RSH="ssh -i $DEPLOY_KEY -o IdentitiesOnly=yes"
$RSH "$DEPLOY_SSH" "cd '$DEPLOY_STACK' && docker compose pull --quiet && docker compose up -d 2>&1 | tail -3"
[ -n "${DEPLOY_URL:-}" ] || { echo "restarted (no DEPLOY_URL to check)"; exit 0; }
for i in $(seq 1 60); do
  if health=$(curl -fsS "${DEPLOY_URL%/}/api/health" 2>/dev/null); then
    echo "up: $DEPLOY_URL, version $(python3 -c 'import json, sys; print(json.load(sys.stdin).get("version", "?"))' <<<"$health")"
    exit 0
  fi
  sleep 2
done
echo "not answering yet: ssh in and check 'docker compose logs' in $DEPLOY_STACK" >&2; exit 1
