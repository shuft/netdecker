#!/usr/bin/env python3
"""Download one card image per card the deck browser can show into the card images folder (paths.IMAGES), <code>.jpg.

Usage: fetch_images.py            every card in the deck browser's data (decks.py, from the database)
       fetch_images.py CODE...    just these cards (serve.py passes the ones it has no image for)
Sequential with a short pause; images already on disk are skipped.
"""
import os, re, sys, time, urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))  # run with python3 -I
import nrdb  # noqa: E402
from paths import IMAGES as IMG  # noqa: E402

IMG.mkdir(parents=True, exist_ok=True)
HEADERS = {"User-Agent": nrdb.USER_AGENT}

if sys.argv[1:]:
    codes = sorted(set(sys.argv[1:]))
    bad = [c for c in codes if not re.fullmatch(r"[0-9A-Za-z_-]+", c)]
    if bad:
        sys.exit(f"not card codes: {' '.join(bad)}")
else:
    import db, decks
    con = db.connect()
    codes = sorted({c["code"] for c in decks.build(con)["cards"].values()})
    con.close()

got = skipped = failed = 0
for code in codes:
    out = IMG / f"{code}.jpg"
    if out.exists() and out.stat().st_size > 0:
        skipped += 1
        continue
    tmp = IMG / f".{code}.{os.getpid()}.part"  # whole files only, even if two runs overlap or one is cut off
    try:
        with urllib.request.urlopen(urllib.request.Request(nrdb.image_url(code), headers=HEADERS), timeout=30) as r:
            tmp.write_bytes(r.read())
        os.replace(tmp, out)
        got += 1
    except Exception as e:  # noqa: BLE001
        tmp.unlink(missing_ok=True)
        failed += 1
        print(f"{code}: {e}", flush=True)
    time.sleep(0.2)
print(f"images: {got} downloaded, {skipped} already present, {failed} failed")
