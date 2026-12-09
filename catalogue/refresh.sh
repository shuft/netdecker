#!/usr/bin/env bash
# Refresh card data, set symbols and decklists from NetrunnerDB. The deck browser picks them up on its next load.
# Usage: catalogue/refresh.sh [days-to-recount]   (default: NRDB_RECOUNT_DAYS, else 60)
#   Your collection (the database, db.py) is not touched. The Settings page runs this (Refresh now), with its
#   NetrunnerDB fields as NRDB_API, NRDB_RECOUNT_DAYS and NRDB_IMAGES.
#   The set symbols (symbols.py) come from NetrunnerDB's website: NRDB_API's address, from /api/ on left out. If they
#   can't be had, the last ones are kept and the refresh goes on: the card data matters more.
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
cd "$HERE"
RECOUNT_DAYS=${1:-${NRDB_RECOUNT_DAYS:-60}}
API=${NRDB_API:-https://netrunnerdb.com/api/2.0/public}  # nrdb.API
UA=$(python3 -I -c 'import sys; sys.path.insert(0, sys.argv[1]); import nrdb; print(nrdb.USER_AGENT)' "$HERE")
PLACES=$(python3 -I paths.py); eval "$PLACES"  # where the data is: NETDECKER_* (paths.py)
NRDB=$NETDECKER_NRDB
mkdir -p "$NRDB/decklists"

echo "== card data"
for f in cards packs prebuilts cycles; do
  curl -sf -A "$UA" "$API/$f" -o "$NRDB/$f.json.new"
  python3 -I -c "import json,sys; d=json.load(open(sys.argv[1])); assert d.get('success') and d['data'], 'bad response'" "$NRDB/$f.json.new"
  mv "$NRDB/$f.json.new" "$NRDB/$f.json"
done
python3 -I -c "import json,sys; d=json.load(open(sys.argv[1])); print(len(d['data']), 'cards, updated', d.get('last_updated'))" "$NRDB/cards.json"
python3 -I symbols.py || true  # it says what went wrong, and keeps the last symbols

echo "== decklists (new days, and the last $RECOUNT_DAYS days re-counted)"
today=$(date +%F)
recount_from=$(python3 -I -c 'import datetime,sys; print(datetime.date.today() - datetime.timedelta(days=int(sys.argv[1])))' "$RECOUNT_DAYS")
last=$(ls "$NRDB/decklists" | sort | tail -1 | sed 's/\.json$//')
start=$recount_from  # a new install starts here; otherwise from the last day saved, if that's earlier
if [ -n "$last" ] && [[ "$last" < "$recount_from" ]]; then start=$last; fi
python3 -I fetch_decklists.py "$start" "$today" --refetch-from "$recount_from"

echo "done: the deck browser shows the new data the next time you open it, and then downloads pictures of new cards"
