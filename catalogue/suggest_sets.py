#!/usr/bin/env python3
"""Which sets the photos show: per batch against the sets you own (suggest), or for the whole collection from the
photos alone (recognise), their missing cards less the copies manually added in that set.

Usage: suggest_sets.py <batch-slug> [--json] [--pretend-unowned code,code]
       suggest_sets.py --photos [<batch-slug>] [--json]
  <batch-slug>  a batch in the database (db.py), e.g. binder-1, once its photos have been read
  --pretend-unowned   treat these owned packs as not owned (for testing)
  --photos      the sets the photos show, with their missing cards (recognise): every batch, or the one given.
                Opens the database read-only (db.read_only): NETDECKER_DB and NETDECKER_NRDB say which.

suggest(con, batch): what a batch adds to the sets you own.
  1. Cards an owned product already contains are "already owned". If the batch
     shows more copies of a card (what its pockets hold) than the owned
     copies, that's a hint of a second copy of the set ("extra copies").
  2. The rest are explained greedily by packs you don't own: each round picks
     the pack covering most remaining titles, weighting titles printed only in
     that pack (strong evidence) above reprinted ones.
  3. Whatever is left (no pack covers 2+ titles, nothing unique) is listed as
     likely singles or misreads.

recognise(con, batch=None): the sets the photos show, from the photos alone (the products you own aren't read).
  Copies: each counted pocket's (db.COUNTED) own number of cards, else its batch's cards per pocket; the cards behind
  the front one are taken to be the same printing. Corrections aren't photos: not counted.
  1. Settled pockets: a title printed in one pack, or a pocket whose printing (the close-up read's, or a hand fix) is
     known. Their copies count for that pack, and they are the only evidence of a set.
  2. A set is recognised when its settled titles are at least MIN_TITLES and, counting those printed only in that pack
     twice (a reprint's printing comes from reading small print, and can be wrong), make at least MIN_SHARE of the
     pack's titles. One or two titles of a pack are singles, not a set.
  3. How many: for each settled title of the set, copies seen / copies in one box; the median, rounded, at least 1.
     The median ignores a few titles with extra singles or lost copies.
  4. Unsettled pockets (a title printed in several packs, its printing not read) are then counted, whole, in one of
     those packs: a recognised set with room for all its copies (its boxes hold them) first, then a recognised set, then
     the pack with most settled titles, then the oldest printing. They are listed (unsettled) to settle on the Review
     screen.
  5. Each set: the copies its boxes hold, those seen, and the missing cards (holds - seen, per title, when > 0).
     Copies beyond what the boxes hold, and the cards of packs not recognised, are singles.
  6. Copies manually added with a set (singles.code) then fill that set's missing cards, up to what its boxes hold:
     reported apart from the copies seen (added). Only for every batch (they're in none), and only once a set is
     recognised: which sets, and how many boxes, come from the photos alone. Manually added copies with no set, and
     copies manually removed, fill nothing.
  Reads only: nothing in the database is changed.
"""
import json, statistics, sys
from collections import defaultdict
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))  # run with python3 -I
import db, nrdb, pool as owned  # noqa: E402


def suggest(con, batch_slug, pretend_unowned=()):
    shown = db.batch_copies(con, batch_slug)
    batch, held = {r["title"]: r["pockets"] for r in shown}, {r["title"]: r["copies"] for r in shown}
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
    for t in batch:
        if title_packs[t] & set(owned_packs):
            already.append(t)
            if held[t] > pool.get(t, 0):  # more copies than owned: maybe a second copy of an owned set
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


MIN_TITLES = 3     # recognise: a set needs at least this many of its titles settled in the photos,
MIN_SHARE = 1 / 3  # and those titles, the ones printed only in that pack counted twice, a third of the pack's titles


def recognise(con, batch=None):
    """The sets the photos show (every batch's, or one batch's), from the photos alone: the module's notes say how.
    Reads only. Returns {batch, pockets, copies, settled, rules, sets, singles, unsettled}:
      pockets, copies, settled  counted pockets, the copies they hold, and the pockets whose printing is known
      sets       [{code, name, cycle, cycle_name, date, count (boxes), box_ratio (the median of seen / one box), titles
                 (the pack's), titles_seen, settled_titles, unique_titles (seen, printed only in this pack),
                 copies_full (what count boxes hold), copies_seen (of those, in the photos), copies_added (of those,
                 manually added with this set: step 6), missing_copies, missing: [{title, copies, holds, seen, added,
                 faction, sets (every set the card comes in, in release order)}]}], in release order
      singles    [{title, copies, pack, pack_name, beyond_set}]: copies no recognised set explains. pack: their
                 printing's, None when it isn't known; beyond_set: more than a recognised set's boxes hold
      unsettled  [{batch, name, photo, pos, title, copies, counted_in, printed_in}]: pockets whose printing isn't
                 known, the pack they were counted in, and every pack the title is printed in (oldest first)"""
    packs = {p["code"]: p for p in nrdb.packs()}
    cycles = {c["code"]: c for c in nrdb.cycles()}
    data = nrdb.cards()  # one read of the card data for every decision below: a refresh can't come between them
    by_code, index = {c["code"]: c for c in data}, nrdb.title_index(data)
    box, title_packs, faction = defaultdict(dict), defaultdict(set), {}  # pack -> title -> copies in one box; title -> its packs
    for c in by_code.values():
        box[c["pack_code"]][c["title"]] = box[c["pack_code"]].get(c["title"], 0) + (c.get("quantity") or 0)
        title_packs[c["title"]].add(c["pack_code"])
        faction[c["title"]] = c.get("faction_code") or ""

    def age(p):
        return packs.get(p, {}).get("date_release") or "9999", p

    def release(p):  # the order sets are listed in
        pk = packs.get(p, {})
        return (cycles.get(pk.get("cycle_code"), {}).get("position") or 999, pk.get("position") or 999, p)

    pockets = db.rows(con, f"""
        SELECT p.batch, b.name, p.photo, p.pos, p.title, p.printing, COALESCE(p.cards, b.pocket_cards) AS copies
        FROM pockets p JOIN batches b ON b.slug = p.batch
        WHERE {db.COUNTED} {"AND p.batch = ?" if batch else ""}
        ORDER BY p.batch, p.photo, p.pos""", *([batch] if batch else []))
    settled = defaultdict(lambda: defaultdict(int))  # pack -> title -> copies, from pockets whose printing is known
    singles = defaultdict(int)                       # (title, pack or None, beyond_set) -> copies
    unsettled = []
    for r in pockets:
        t, ps = r["title"], title_packs.get(r["title"])
        if not ps:  # not in the card data (it changed since the reading): a single
            singles[t, None, False] += r["copies"]
            continue
        c = by_code.get(r["printing"])
        if nrdb.set_unknown(t, r["printing"], index) or (len(ps) > 1 and not c):  # in several packs, printing not read
            unsettled.append(r)
        else:
            settled[next(iter(ps)) if len(ps) == 1 else c["pack_code"]][t] += r["copies"]

    count, ratio = {}, {}  # recognised sets: boxes, and the median they come from
    for p, seen in settled.items():
        weight = sum(1 + (title_packs[t] == {p}) for t in seen)
        if len(seen) >= MIN_TITLES and weight >= MIN_SHARE * len(box[p]):
            ratio[p] = statistics.median(n / (box[p][t] or 1) for t, n in seen.items())
            count[p] = max(1, int(ratio[p] + 0.5))

    total, guessed = defaultdict(lambda: defaultdict(int)), defaultdict(lambda: defaultdict(int))
    for p, seen in settled.items():
        total[p].update(seen)
    for r in sorted(unsettled, key=lambda r: (r["title"], r["batch"], r["photo"], r["pos"])):
        t = r["title"]
        r["counted_in"] = min(title_packs[t], key=lambda p: (  # room for all its copies: one pocket isn't split
            not (p in count and total[p][t] + r["copies"] <= count[p] * box[p][t]), p not in count,
            -len(settled.get(p, ())), age(p)))
        total[r["counted_in"]][t] += r["copies"]
        guessed[r["counted_in"]][t] += r["copies"]

    for p, seen in total.items():
        for t, got in seen.items():
            extra = got - min(got, count.get(p, 0) * box[p][t])
            g = min(extra, guessed[p][t])  # the unsettled copies first: their printing isn't known
            if g:
                singles[t, None, p in count] += g
            if extra - g:
                singles[t, p, p in count] += extra - g

    manual = defaultdict(int)  # (pack, title) -> copies manually added with that set: every batch's report only
    for r in [] if batch else con.execute("SELECT code, title, copies FROM singles WHERE code != '' AND copies > 0"):
        manual[r["code"], r["title"]] += r["copies"]

    sets = []
    for p, n in count.items():
        seen, missing, held, added = total[p], [], 0, 0
        for t, q in sorted(box[p].items()):
            holds, got = q * n, seen.get(t, 0)
            held += min(got, holds)
            put = min(manual[p, t], max(0, holds - got))  # what's left to fill, at most
            added += put
            if got + put < holds:
                missing.append({"title": t, "copies": holds - got - put, "holds": holds, "seen": got, "added": put,
                                "faction": faction.get(t, ""), "sets": sorted(title_packs[t], key=release)})
        pk = packs.get(p, {})
        cy = cycles.get(pk.get("cycle_code"), {})
        sets.append({
            "code": p, "name": pk.get("name", p), "cycle": pk.get("cycle_code", ""), "cycle_name": cy.get("name", ""),
            "date": pk.get("date_release") or "", "count": n, "box_ratio": round(ratio[p], 2),
            "titles": len(box[p]), "titles_seen": sum(1 for k in seen.values() if k), "settled_titles": len(settled[p]),
            "unique_titles": sum(1 for t, k in seen.items() if k and title_packs[t] == {p}),
            "copies_full": sum(box[p].values()) * n, "copies_seen": held, "copies_added": added,
            "missing_copies": sum(m["copies"] for m in missing), "missing": missing,
            "_order": release(p)})
    sets.sort(key=lambda s: s.pop("_order"))
    return {
        "batch": batch, "pockets": len(pockets), "copies": sum(r["copies"] for r in pockets),
        "settled": len(pockets) - len(unsettled), "rules": {"min_titles": MIN_TITLES, "min_share": round(MIN_SHARE, 3)},
        "sets": sets,
        "singles": [{"title": t, "copies": k, "pack": p, "pack_name": packs.get(p, {}).get("name", "") if p else "",
                     "beyond_set": b} for (t, p, b), k in sorted(singles.items(), key=lambda e: (e[0][0], e[0][1] or ""))],
        "unsettled": [{"batch": r["batch"], "name": r["name"], "photo": r["photo"], "pos": r["pos"], "title": r["title"],
                       "copies": r["copies"], "counted_in": r["counted_in"],
                       "printed_in": sorted(title_packs[r["title"]], key=age)} for r in unsettled],
    }


def print_recognised(r):
    """recognise's report as text."""
    print(f"{r['batch'] or 'every batch'}: {r['pockets']} counted pockets holding {r['copies']} cards; "
          f"{r['settled']} with a known printing, {r['pockets'] - r['settled']} without (UNSETTLED below)")
    for s in r["sets"]:
        print(f"  SET {s['name']} ({s['code']}, {s['cycle_name']}) x{s['count']}: {s['titles_seen']}/{s['titles']} "
              f"titles seen ({s['settled_titles']} settled, {s['unique_titles']} only in this pack); "
              f"{s['copies_seen']}/{s['copies_full']} cards, {s['copies_added']} manually added, "
              f"{s['missing_copies']} missing")
        if s["missing"]:
            print("      missing: " + ", ".join(f"{m['title']} x{m['copies']}" for m in s["missing"]))
    for x in r["singles"]:
        where = x["pack_name"] or "printing not known"
        print(f"  SINGLE {x['title']} x{x['copies']} ({where}{'; more than the set holds' if x['beyond_set'] else ''})")
    for u in r["unsettled"]:
        print(f"  UNSETTLED {u['name']} {u['photo']} {u['pos']}: {u['title']} x{u['copies']}, counted in "
              f"{u['counted_in']} (printed in {', '.join(u['printed_in'])})")


if __name__ == "__main__":
    if "--photos" in sys.argv:
        args = [a for a in sys.argv[1:] if not a.startswith("--")]
        try:
            con = db.read_only()
        except (OSError, RuntimeError) as e:
            sys.exit(f"suggest_sets.py: {e}")
        if args and not con.execute("SELECT 1 FROM batches WHERE slug = ?", (args[0],)).fetchone():
            sys.exit(f"suggest_sets.py: no batch {args[0]!r} in {db.DB}")
        r = recognise(con, args[0] if args else None)
        if "--json" in sys.argv:
            print(json.dumps(r, indent=1, ensure_ascii=False))
        else:
            print_recognised(r)
        sys.exit()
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
