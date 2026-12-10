"""What you own, worked out from the database (db.py) and the NetrunnerDB card data.

The photos are the source of truth. A card's copies owned are:
  the photos: each batch's counted pockets, with its corrections (collection);
  plus the sets manually added (products: one box's quantities x count), each card trimmed by its set check;
  plus the copies manually added or manually removed (singles), per card and set.
A manually added set is a set that isn't in a binder: its copies add to the photos', and nothing is shared out between
them. The sets the photos show (suggest_sets.recognise) only label photographed cards: they add nothing.

collection(con)  what the binders hold, per title: the copies each batch's counted pockets hold (a pocket's own number
                 of cards, else its batch's cards per pocket), plus its corrections (copies, not multiplied)
card_pool(con)   copies owned per title, as above, with where each copy comes from
base_copies(con) copies owned per title before the singles: the photos and the manually added sets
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
    """The manually added sets (products), as saved: [(code, {title: copies})], copies = one box's quantity x count."""
    by_pack = defaultdict(list)
    for c in cards():
        by_pack[c["pack_code"]].append(c)
    by_code = {c["code"]: c for c in cards()}
    pre = {p["code"]: p for p in prebuilts()}
    out = []
    for p in con.execute("SELECT code, kind, count FROM products ORDER BY rowid"):
        n, got = p["count"], defaultdict(int)
        if p["kind"] == "pack":
            for c in by_pack[p["code"]]:
                got[c["title"]] += c["quantity"] * n
        else:
            for code, q in pre[p["code"]]["cards"].items():
                got[by_code[code]["title"]] += q * n
        out.append((p["code"], dict(got)))
    return out


def set_checks(con):
    """(code, title) -> {owned, note}: how many of a manually added set's copies you have, checked by hand."""
    return {(r["code"], r["title"]): dict(r) for r in con.execute("SELECT code, title, owned, note FROM set_checks")}


def card_parts(con, coll=None):
    """title -> where its copies come from: [(kind, code, n)], in this order:
      ("binder", "", n)    the copies the photos show (collection)
      ("set", code, n)     a manually added set's copies: one box's quantity x count, or the copies its set check says
                           you have (never more than the set holds); none when that's 0
      ("added", set, n)    a singles row: copies manually added in that set ('' when not known)
      ("removed", set, -n) a singles row: copies manually removed (lost, traded)
    Singles rows for a card the card data doesn't have are left out."""
    coll = collection(con) if coll is None else coll
    lat = latest()
    checks = set_checks(con)
    parts = defaultdict(list)
    for t, r in coll.items():
        parts[t].append(("binder", "", r["copies"]))
    for code, got in product_cards(con):
        for t, q in got.items():
            chk = checks.get((code, t))
            give = min(q, chk["owned"]) if chk else q
            if give:
                parts[t].append(("set", code, give))
    for r in con.execute("SELECT title, code, copies FROM singles ORDER BY title, code"):
        if r["title"] in lat:
            parts[r["title"]].append(("added" if r["copies"] > 0 else "removed", r["code"], r["copies"]))
    return parts


def card_pool(con, coll=None):
    """title -> {copies, parts, seen, side, faction, type}: copies owned, the photos' plus the manually added sets'
    plus the singles rows' (card_parts lists them: parts); seen: the copies the photos show. Titles at 0 copies or
    fewer are dropped (every copy lost or traded)."""
    coll = collection(con) if coll is None else coll
    lat = latest()
    out = {}
    for t, ps in card_parts(con, coll).items():
        n = sum(k for _, _, k in ps)
        if n <= 0:
            continue
        c = lat[t]
        out[t] = {"copies": n, "parts": ps, "seen": coll[t]["copies"] if t in coll else 0,
                  "side": c["side_code"], "faction": c["faction_code"], "type": c["type_code"]}
    return out


def base_copies(con, coll=None):
    """title -> copies owned before the singles rows: the photos' plus the manually added sets'."""
    return {t: n for t, ps in card_parts(con, coll).items()
            if (n := sum(k for kind, _, k in ps if kind in ("binder", "set")))}


def owned_cards(con):
    """card_pool's titles with where their copies came from: [{title, copies, side, faction, type, from}], by title.
    from: [{batch, name, copies, hand}] for copies the photos show (a batch's, its corrections included; hand: those
    corrections), then [{set, name, copies}] for copies from manually added sets, then {added: n} for copies manually
    added, then {removed: -n} for copies manually removed (lost, traded). The from copies add up to copies."""
    coll = collection(con)
    names = {r["slug"]: r["name"] for r in con.execute("SELECT slug, name FROM batches")}
    set_names = {p["code"]: p["name"] for p in [*packs(), *prebuilts()]}
    out = []
    for t, r in sorted(card_pool(con, coll).items()):
        binders, sets, added, removed = [], [], 0, 0
        for kind, code, n in r["parts"]:
            if kind == "binder":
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
