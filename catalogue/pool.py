"""What you own, worked out from the database (db.py) and the NetrunnerDB card data.

collection(con)  what the binders hold, per title: the copies each batch's counted pockets hold (a pocket's own number
                 of cards, else its batch's cards per pocket), plus its corrections (copies, not multiplied)
                 (was merge.py -> collection.csv)
card_pool(con)   copies owned per title, with where each copy comes from
                 (was card_pool.py -> card-pool.csv):
                   sets and pre-built decks you own (box quantities x count)
                   binder singles: titles the photos show that no owned product contains (copies = the binders')
                   copies manually added, and copies manually removed (lost, traded): each row of singles, per
                   card and set
owned_cards(con) card_pool per title with where its copies came from, by binder (the Cards page's All list)
"""
from collections import defaultdict

from db import batch_copies
from nrdb import cards, latest, packs, prebuilts


def collection(con):
    """title -> {copies, pockets, binders ("binder-1:2 binder-3:1", copies per batch), by_batch, hand, check, side,
    faction, type}. copies: what each batch's pockets hold (db.batch_copies), plus its corrections (copies: not
    multiplied), never below 0 for a batch; by_batch: those per batch ({slug: copies}, none at 0); hand: each batch's
    corrections ({slug: change}, none at 0); pockets: the pockets the photos show, with no corrections. Titles at 0
    copies dropped."""
    copies, pockets, hand = defaultdict(lambda: defaultdict(int)), defaultdict(int), defaultdict(lambda: defaultdict(int))
    checks = {}
    for r in batch_copies(con):
        copies[r["title"]][r["batch"]] += r["copies"]
        pockets[r["title"]] += r["pockets"]
        if r["check_note"]:
            checks[r["title"]] = r["check_note"]
    lat = latest()
    for r in con.execute("SELECT batch, title, change FROM corrections ORDER BY id"):
        if r["title"] not in lat:
            raise ValueError(f"a correction for an unknown card: {r['title']!r}")
        copies[r["title"]][r["batch"]] += r["change"]
        hand[r["title"]][r["batch"]] += r["change"]
        checks.pop(r["title"], None)  # a person has looked at it
    out = {}
    for t, by in copies.items():
        # a guard: a fix can't take off more than its batch gives (write_corrections and set_pocket_cards refuse it),
        # but a new reading that shows fewer can leave one doing so until it's changed
        by = {b: max(0, k) for b, k in by.items()}
        n = sum(by.values())
        if n <= 0:
            continue
        c = lat[t]
        out[t] = {"copies": n, "pockets": pockets[t],
                  "binders": " ".join(f"{b}:{k}" for b, k in sorted(by.items()) if k),
                  "by_batch": {b: k for b, k in sorted(by.items()) if k}, "hand": {b: k for b, k in hand[t].items() if k},
                  "check": checks.get(t, ""), "side": c["side_code"], "faction": c["faction_code"], "type": c["type_code"]}
    return out


def product_cards(con):
    """Owned products in card-pool order: [(code, label, {title: copies})], copies = per-box quantity x count."""
    by_pack = defaultdict(list)
    for c in cards():
        by_pack[c["pack_code"]].append(c)
    by_code = {c["code"]: c for c in cards()}
    pre = {p["code"]: p for p in prebuilts()}
    out = []
    for p in con.execute("SELECT code, kind, count FROM products ORDER BY rowid"):
        n, got = p["count"], defaultdict(int)
        if p["kind"] == "pack":
            label = p["code"]
            for c in by_pack[p["code"]]:
                got[c["title"]] += c["quantity"] * n
        else:
            label = p["code"].replace("-world-champion-", "-wc-").replace("-deck", "")
            for code, q in pre[p["code"]]["cards"].items():
                got[by_code[code]["title"]] += q * n
        out.append((p["code"], label, dict(got)))
    return out


def seen_by_product(con, coll=None, prods=None):
    """(code, title) -> copies the binders show (collection) that count toward that owned product. The binders count
    per title, so a title in several products is shared out in product order: each takes what it can hold."""
    coll = collection(con) if coll is None else coll
    left = {t: r["copies"] for t, r in coll.items()}
    out = {}
    for code, _, got in product_cards(con) if prods is None else prods:
        for t, q in got.items():
            s = min(q, left.get(t, 0))
            out[code, t] = s
            if s:
                left[t] -= s
    return out


def set_checks(con):
    """(code, title) -> {owned, note}: how many of that product's copies you have, checked by hand."""
    return {(r["code"], r["title"]): dict(r) for r in con.execute("SELECT code, title, owned, note FROM set_checks")}


def card_pool(con, coll=None):
    """title -> {copies, sources, parts, seen, confirmed, note, side, faction, type}.

    seen: the copies the binders show (collection). parts lists where the copies come from: ("set", code, n),
    ("binder-single", "", n), ("added", set, n), ("removed", set, -n): a singles row each, set '' when not known. A
    set's card checked by hand (set_checks) gives the copies you said you have, never more than the set holds;
    confirmed counts those checked copies. sources is the short form card-pool.csv had. Titles at 0 copies are
    dropped."""
    coll = collection(con) if coll is None else coll
    lat = latest()
    copies, sources, parts, confirmed = from_sets_and_binders(con, coll)
    for r in con.execute("SELECT title, code, copies FROM singles ORDER BY title, code"):
        t, n = r["title"], r["copies"]
        if t not in lat:
            continue
        copies[t] += n
        sources[t].append("added" if n > 0 else "removed")
        parts[t].append(("added" if n > 0 else "removed", r["code"], n))

    out = {}
    for t, n in copies.items():
        if n <= 0:
            continue  # every copy lost or traded
        c = lat[t]
        s = coll[t]["copies"] if t in coll else 0
        out[t] = {"copies": n, "sources": " ".join(sorted(set(sources[t]))), "parts": parts[t],
                  "seen": s, "confirmed": confirmed[t], "note": "more seen than owned" if s > n else "",
                  "side": c["side_code"], "faction": c["faction_code"], "type": c["type_code"]}
    return out


def from_sets_and_binders(con, coll=None):
    """card_pool before the copies manually added or removed: (copies, sources, parts, confirmed), each per title."""
    coll = collection(con) if coll is None else coll
    checks = set_checks(con)
    copies, sources, parts, confirmed = defaultdict(int), defaultdict(list), defaultdict(list), defaultdict(int)
    for code, label, got in product_cards(con):
        for t, q in got.items():
            chk = checks.get((code, t))
            give = min(q, chk["owned"]) if chk else q
            if give:
                copies[t] += give
                sources[t].append(label)
                parts[t].append(("set", code, give))
                if chk:
                    confirmed[t] += give
    for t, r in coll.items():
        if t not in copies:
            copies[t] = r["copies"]
            sources[t].append("single")
            parts[t].append(("binder-single", "", r["copies"]))
    return copies, sources, parts, confirmed


def owned_cards(con):
    """card_pool's titles with where their copies came from: [{title, copies, side, faction, type, from}], by title.
    from: [{batch, name, copies, hand}] for copies the binders show (a batch's, its corrections included; hand: those
    corrections), then [{set, name, copies}] for copies from sets you own (manually added), then {added: n} for singles
    manually added, then {removed: -n} for copies taken off (lost, traded). The from copies add up to copies."""
    coll = collection(con)
    names = {r["slug"]: r["name"] for r in con.execute("SELECT slug, name FROM batches")}
    set_names = {p["code"]: p["name"] for p in [*packs(), *prebuilts()]}
    out = []
    for t, r in sorted(card_pool(con, coll).items()):
        binders, sets, added, removed = [], [], 0, 0
        for kind, code, n in r["parts"]:
            if kind == "binder-single":
                c = coll[t]
                binders = [{"batch": b, "name": names.get(b, b), "copies": k, "hand": c["hand"].get(b, 0)}
                           for b, k in c["by_batch"].items()]
            elif kind == "set":
                sets.append({"set": code, "name": set_names.get(code, code), "copies": n})
            elif kind == "removed":
                removed += n
            else:  # manually added, in any set
                added += n
        src = sorted(binders, key=lambda x: x["name"].lower()) + sets
        src += [{"added": added}] if added else []
        src += [{"removed": removed}] if removed else []
        out.append({"title": t, "copies": r["copies"], "side": r["side"], "faction": r["faction"], "type": r["type"],
                    "from": src})
    return out
