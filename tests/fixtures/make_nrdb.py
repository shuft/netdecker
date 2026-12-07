#!/usr/bin/env python3
"""Make tests/fixtures/nrdb/ from a full NetrunnerDB download (catalogue/nrdb/, refresh.sh): a dozen titles with every
printing, their packs and cycles, one pre-built deck cut down to them, and two made-up decklists. Only the fields the
code reads are kept (no card text). Run again only to change which cards the tests use.

Usage: tests/fixtures/make_nrdb.py [<nrdb-dir>]
"""
import json, shutil, sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
SRC = Path(sys.argv[1]) if len(sys.argv) > 1 else HERE.parent.parent / "catalogue" / "nrdb"
OUT = HERE / "nrdb"
TITLES = [
    # corp: an identity with a subtitle, ICE that reads close to a runner card, a card printed many times
    "Jinteki: Personal Evolution", "Hedge Fund", "Ice Wall", "Enigma", "Wotan", "Snare!",
    # runner
    "Gabriel Santiago: Consummate Professional", "Sure Gamble", "Wyrm", "Corroder", "Diesel",
]
CARD_KEYS = ("code", "title", "side_code", "faction_code", "type_code", "pack_code", "position", "quantity",
             "illustrator", "deck_limit", "uniqueness")


def load(name):
    with open(SRC / f"{name}.json") as fh:
        return json.load(fh)


cards_doc = load("cards")
cards = [{k: c.get(k) for k in CARD_KEYS} for c in cards_doc["data"] if c["title"] in TITLES]
missing = set(TITLES) - {c["title"] for c in cards}
assert not missing, missing
codes, pack_codes = {c["code"] for c in cards}, {c["pack_code"] for c in cards}
packs = [p for p in load("packs")["data"] if p["code"] in pack_codes]
cycles = [c for c in load("cycles")["data"] if c["code"] in {p["cycle_code"] for p in packs}]
pre = next(p for p in load("prebuilts")["data"] if set(p["cards"]) & codes)
pre = {**pre, "cards": {k: v for k, v in pre["cards"].items() if k in codes}}

latest = {}
for c in sorted(cards, key=lambda c: c["code"]):
    latest[c["title"]] = c["code"]
corp = {latest["Jinteki: Personal Evolution"]: 1, latest["Hedge Fund"]: 3, latest["Ice Wall"]: 3,
        latest["Enigma"]: 3, latest["Wotan"]: 2, latest["Snare!"]: 3}
runner = {latest["Gabriel Santiago: Consummate Professional"]: 1, latest["Sure Gamble"]: 3, latest["Wyrm"]: 2,
          latest["Corroder"]: 2, latest["Diesel"]: 3}
deck = {"date_creation": "2020-01-01T00:00:00+00:00", "user_name": "tester", "tournament_badge": False}
lists = [{**deck, "id": 101, "uuid": "00000000-0000-0000-0000-000000000101", "name": "Test corp deck",
          "votes_count": 5, "favorites_count": 2, "description": "A deck made up for the tests.", "cards": corp},
         {**deck, "id": 102, "uuid": "00000000-0000-0000-0000-000000000102", "name": "Test runner deck",
          "votes_count": 1, "favorites_count": 0, "description": "", "cards": runner}]

shutil.rmtree(OUT, ignore_errors=True)
(OUT / "decklists").mkdir(parents=True)
meta = {k: v for k, v in cards_doc.items() if k in ("imageUrlTemplate", "version_number")}
for name, data, extra in (("cards", cards, meta), ("packs", packs, {}), ("cycles", cycles, {}), ("prebuilts", [pre], {})):
    (OUT / f"{name}.json").write_text(json.dumps({**extra, "success": True, "data": data}, indent=1, sort_keys=True) + "\n")
(OUT / "decklists" / "2020-01-01.json").write_text(json.dumps({"success": True, "data": lists}, indent=1) + "\n")
print(f"{len(cards)} printings of {len(TITLES)} titles, {len(packs)} packs, {len(cycles)} cycles, 1 pre-built "
      f"({len(pre['cards'])} cards), 2 decklists -> {OUT}")
