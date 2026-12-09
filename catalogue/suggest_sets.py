#!/usr/bin/env python3
"""Suggest which sets a processed photo batch adds to the collection.

Usage: suggest_sets.py <batch-slug> [--json] [--pretend-unowned code,code]
  <batch-slug>  a batch in the database (db.py), e.g. binder-1, once its photos have been read
  --pretend-unowned   treat these owned packs as not owned (for testing)

Steps:
  1. Cards an owned product already contains are "already owned". If the batch
     shows more copies of a card (pockets x its cards per pocket) than the owned
     copies, that's a hint of a second copy of the set ("extra copies").
  2. The rest are explained greedily by packs you don't own: each round picks
     the pack covering most remaining titles, weighting titles printed only in
     that pack (strong evidence) above reprinted ones.
  3. Whatever is left (no pack covers 2+ titles, nothing unique) is listed as
     likely singles or misreads.
"""
import json, sys
from collections import defaultdict
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))  # run with python3 -I
import db, nrdb, pool as owned  # noqa: E402


def suggest(con, batch_slug, pretend_unowned=()):
    batch = {r["title"]: r["pockets"] for r in con.execute("SELECT title, pockets FROM batch_cards WHERE batch = ?", (batch_slug,))}
    per = (con.execute("SELECT pocket_cards FROM batches WHERE slug = ?", (batch_slug,)).fetchone() or [1])[0]
    cards = nrdb.cards()
    packs = {p["code"]: p for p in nrdb.packs()}
    cycles = {c["code"]: c["name"] for c in nrdb.cycles()}
    products = [dict(r) for r in con.execute("SELECT code, kind, count FROM products") if r["code"] not in pretend_unowned]
    owned_packs = {r["code"]: r["count"] for r in products if r["kind"] == "pack"}
    pool = {t: r["copies"] for t, r in owned.card_pool(con).items()}
    if pretend_unowned:  # recompute copies without the pretend-unowned packs
        pool = defaultdict(int)
        for c in cards:
            if c["pack_code"] in owned_packs:
                pool[c["title"]] += c["quantity"] * owned_packs[c["pack_code"]]

    title_packs, pack_titles, qty = defaultdict(set), defaultdict(set), defaultdict(dict)
    for c in cards:
        title_packs[c["title"]].add(c["pack_code"])
        pack_titles[c["pack_code"]].add(c["title"])
        qty[c["title"]][c["pack_code"]] = c["quantity"]

    already, extra = [], defaultdict(list)
    remaining = set()
    for t, n in batch.items():
        if title_packs[t] & set(owned_packs):
            already.append(t)
            if n * per > pool.get(t, 0):  # more copies than owned: maybe a second copy of an owned set
                for p in title_packs[t] & set(owned_packs):
                    extra[p].append(t)
        else:
            remaining.add(t)

    suggestions = []
    while remaining:
        best, best_key = None, (0, 0)
        for p in {p for t in remaining for p in title_packs[t]}:
            cover = remaining & pack_titles[p]
            unique = {t for t in cover if title_packs[t] == {p}}
            key = (len(cover) + 2 * len(unique), len(unique))
            if key > best_key:
                best, best_key = p, key
        cover = remaining & pack_titles[best]
        unique = {t for t in cover if title_packs[t] == {best}}
        if len(cover) < 2 and not unique:
            break  # one reprinted card is no evidence of a set
        pk = packs[best]
        suggestions.append({
            "code": best, "name": pk["name"], "cycle": cycles.get(pk["cycle_code"], pk["cycle_code"]),
            "date": pk.get("date_release") or "", "size": len(pack_titles[best]),
            "found": len(cover), "unique": len(unique),
            "titles": sorted(cover), "unique_titles": sorted(unique),
            "confidence": "high" if len(unique) >= 3 or len(cover) >= 0.3 * len(pack_titles[best]) else
                          "medium" if unique else "low",
        })
        remaining -= cover

    leftovers = sorted(remaining)
    return {
        "batch": batch_slug, "titles": len(batch), "pockets": sum(batch.values()),
        "already_owned": sorted(already),
        "suggestions": suggestions,
        "extra_copies": sorted(({"code": p, "name": packs[p]["name"], "owned": owned_packs[p], "titles": sorted(ts)}
                                for p, ts in extra.items()), key=lambda e: -len(e["titles"])),
        "leftovers": [{"title": t, "pockets": batch[t], "printed_in": sorted(packs[p]["name"] for p in title_packs[t])}
                      for t in leftovers],
    }


if __name__ == "__main__":
    pretend = sys.argv[sys.argv.index("--pretend-unowned") + 1].split(",") if "--pretend-unowned" in sys.argv else ()
    r = suggest(db.connect(), sys.argv[1], pretend)
    if "--json" in sys.argv:
        print(json.dumps(r, indent=1, ensure_ascii=False))
        sys.exit()
    print(f"{r['batch']}: {r['titles']} titles in {r['pockets']} pockets; {len(r['already_owned'])} already owned")
    for s in r["suggestions"]:
        print(f"  NEW? {s['name']} ({s['cycle']}, {s['date'][:4]}): {s['found']}/{s['size']} titles, "
              f"{s['unique']} only in this pack [{s['confidence']}]")
    for e in r["extra_copies"][:8]:
        print(f"  EXTRA COPY? {e['name']} (own {e['owned']}): {len(e['titles'])} cards beyond owned copies")
    for l in r["leftovers"]:
        print(f"  LEFTOVER: {l['title']} x{l['pockets']} (printed in {', '.join(l['printed_in'])})")
