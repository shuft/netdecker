#!/usr/bin/env python3
"""Download NetrunnerDB's published decklists, one day at a time, into nrdb/decklists/ (paths.DECKLISTS).

Usage: fetch_decklists.py <start YYYY-MM-DD> <end YYYY-MM-DD> [--refetch-from YYYY-MM-DD]

--refetch-from re-downloads days on or after that date even if saved, so
recent decks pick up the votes and favourites they've gained since.

Polite by design: sequential requests, a short pause between them, and days
already on disk are skipped, so re-running only fetches what's missing.
"""
import json, sys, time, urllib.request
from datetime import date, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))  # run with python3 -I
import nrdb  # noqa: E402
from paths import DECKLISTS as OUT  # noqa: E402

OUT.mkdir(parents=True, exist_ok=True)
URL = nrdb.API + "/decklists/by_date/{}"
HEADERS = {"User-Agent": nrdb.USER_AGENT}

start, end = (date.fromisoformat(a) for a in sys.argv[1:3])
refetch_from = date.fromisoformat(sys.argv[sys.argv.index("--refetch-from") + 1]) if "--refetch-from" in sys.argv else None
d, fetched, lists, errors = start, 0, 0, 0
while d <= end:
    f = OUT / f"{d}.json"
    if not f.exists() or (refetch_from and d >= refetch_from):
        for attempt in range(3):
            try:
                with urllib.request.urlopen(urllib.request.Request(URL.format(d), headers=HEADERS), timeout=30) as r:
                    body = r.read()
                data = json.loads(body)
                f.write_bytes(body)
                fetched += 1
                lists += len(data.get("data", []))
                break
            except Exception as e:  # noqa: BLE001
                if attempt == 2:
                    errors += 1
                    print(f"{d}: {e}", flush=True)
                time.sleep(5 * (attempt + 1))
        time.sleep(0.3)
    if d.day == 1:  # progress, for the Settings page's refresh
        print(f"reached {d}: fetched {fetched} days, {lists} lists, {errors} errors", flush=True)
    d += timedelta(days=1)
print(f"done: fetched {fetched} days, {lists} lists, {errors} errors")
