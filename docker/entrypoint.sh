#!/bin/bash
# Prepare /data, then serve. This runs as root; the server becomes $RUN_AS (netdecker) as soon as its port is open.
set -euo pipefail
cd /app/catalogue

mkdir -p "$NETDECKER_PHOTOS" "$NETDECKER_IMAGES" "$NETDECKER_NRDB/decklists" "$NETDECKER_RUNS"

# First start on empty data: fetch the card database so the app can run at all.
if [ ! -s "$NETDECKER_NRDB/cards.json" ]; then
  echo "no card database in $NETDECKER_NRDB: fetching it from NetrunnerDB"
  UA=$(python3 -I -c 'import sys; sys.path.insert(0, sys.argv[1]); import nrdb; print(nrdb.USER_AGENT)' "$PWD")
  for f in cards packs prebuilts cycles; do
    curl -fsS -A "$UA" "https://netrunnerdb.com/api/2.0/public/$f" -o "$NETDECKER_NRDB/$f.json"
  done
  python3 -I symbols.py || true  # the set symbols: a failure says so, and Refresh now tries again
fi
# The collection database: created empty on first start.
[ -e "$NETDECKER_DB" ] || python3 -I db.py create
python3 -I db.py report

# The data belongs to $RUN_AS: hand over anything another user left (the image ran as root until 2026-12-07, and a
# plain `docker exec` still does). Quick when there's nothing to hand over.
if [ -n "${RUN_AS:-}" ]; then
  if [ -d /data ]; then chown "$RUN_AS:$RUN_AS" /data; fi  # the folder itself, so it can make new ones in it
  for d in "$NETDECKER_PHOTOS" "$NETDECKER_IMAGES" "$NETDECKER_NRDB" "$NETDECKER_RUNS" "$(dirname "$NETDECKER_DB")"; do
    find "$d" \( ! -user "$RUN_AS" -o ! -group "$RUN_AS" \) -exec chown -h "$RUN_AS:$RUN_AS" {} +
  done
fi

# The server works the deck data out on request (decks.py) and fetches images for cards that lack one.
exec python3 -I serve.py
