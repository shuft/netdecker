"""What you own, worked out from the database (db.py) and the NetrunnerDB card data.

collection(con)  what the binders hold, per title: each batch's pockets x its cards per pocket (the copies each
                 pocket holds), plus its corrections (copies, not multiplied) (was merge.py -> collection.csv)
card_pool(con)   copies owned per title, with where each copy comes from
                 (was card_pool.py -> card-pool.csv):
                   sets and pre-built decks you own (box quantities x count)
                   binder singles: titles the photos show that no owned product contains (copies = the binders')
                   singles added by hand, and copies taken off (lost, traded)
"""
from collections import defaultdict

from nrdb import cards, latest, prebuilts


def collection(con):
    """title -> {copies, pockets, binders ("binder-1:2 binder-3:1", copies per batch), check, side, faction, type}.
    copies: each batch's pockets x its cards per pocket, plus its corrections (copies: not multiplied), never below 0
    for a batch; pockets: the pockets the photos show, with no corrections. Titles at 0 copies dropped."""
    copies, pockets = defaultdict(lambda: defaultdict(int)), defaultdict(int)
    checks = {}
    for r in con.execute("SELECT c.batch, c.title, c.pockets, c.check_note, b.pocket_cards FROM batch_cards c "
                         "JOIN batches b ON b.slug = c.batch ORDER BY c.batch, c.title"):
        copies[r["title"]][r["batch"]] += r["pockets"] * r["pocket_cards"]
        pockets[r["title"]] += r["pockets"]
        if r["check_note"]:
            checks[r["title"]] = r["check_note"]
    lat = latest()
    for r in con.execute("SELECT batch, title, change FROM corrections ORDER BY id"):
        if r["title"] not in lat:
            raise ValueError(f"correction for unknown title {r['title']!r}")
        copies[r["title"]][r["batch"]] += r["change"]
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
    ("binder-single", "", n), ("added", "", n), ("removed", "", -n). A set's card checked by hand (set_checks) gives
    the copies you said you have, never more than the set holds; confirmed counts those checked copies. sources is
    the short form card-pool.csv had. Titles at 0 copies are dropped."""
    coll = collection(con) if coll is None else coll
    lat = latest()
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
    for r in con.execute("SELECT title, copies FROM singles"):
        t, n = r["title"], r["copies"]
        if t not in lat:
            continue
        copies[t] += n
        sources[t].append("added" if n > 0 else "removed")
        parts[t].append(("added" if n > 0 else "removed", "", n))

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
