"""What you own, worked out from the database (db.py) and the NetrunnerDB card data.

The photos are the source of truth. A card's copies owned are:
  the photos: each batch's counted pockets, with its corrections (collection);
  plus the sets manually added (products: one box's quantities x count), each card trimmed by its set check;
  plus the cards of each deck you've constructed (the assembled table), less those the photos from before then still
  show, until it's deconstructed (deck_parts);
  plus the copies manually added or manually removed (singles), per card and set.
A manually added set is a set that isn't in a binder: its copies add to the photos', and nothing is shared out between
them. Constructing a deck takes its cards out of the binders: they're unseen too, but never counted twice, since until
the binders are photographed again the photos still show them. The Decks page reserves the deck's cards from the
copies owned, so other decks are checked as before. The sets the photos show (suggest_sets.recognise) only label photographed cards:
they add nothing.

collection(con)  what the binders hold, per title: the copies each batch's counted pockets hold (a pocket's own number
                 of cards, else its batch's cards per pocket), plus its corrections (copies, not multiplied)
constructed(con) the decks constructed (assembled), and their cards
deck_parts(con, coll, decks)  the copies those decks add: theirs less what the photos from before still show
card_pool(con)   copies owned per title, as above, with where each copy comes from
pages(con)       where the binders hold each card: batch, page and copies (the Decks page's Pull list)
base_copies(con) copies owned per title before the singles: the photos, the manually added sets and the constructed
                 decks' cards
owned_cards(con) card_pool per title with where its copies came from, by binder (the Cards page's All list)
"""
from collections import defaultdict

from db import COUNTED, batch_copies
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


def pages(con):
    """title -> [(batch, page, copies)], by batch and page: the binder pages each card is on. page: its photo's place in
    the batch (1 for the first), in the Review screen's order (by photo name); copies: the card's counted pockets there
    (db.COUNTED), each holding its own number of cards, else the batch's cards per pocket. Corrections are on no page:
    left out."""
    photos = {}
    for b, ph in con.execute("SELECT batch, photo FROM batch_photos"):
        photos.setdefault(b, []).append(ph)
    page = {(b, ph): i + 1 for b, phs in photos.items() for i, ph in enumerate(sorted(phs))}
    out = defaultdict(list)
    for b, ph, t, n in con.execute(f"""
            SELECT p.batch, p.photo, p.title, SUM(COALESCE(p.cards, b.pocket_cards))
            FROM pockets p JOIN batches b ON b.slug = p.batch WHERE {COUNTED} GROUP BY p.batch, p.photo, p.title"""):
        if (b, ph) in page:
            out[t].append((b, page[b, ph], n))
    return {t: sorted(x) for t, x in out.items()}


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


def constructed(con):
    """The decks constructed (the assembled table): [(deck id, name, {title: copies}, assembled_at)], in the order they
    were constructed, the identity included (decks.deck_cards). A deck the decklists don't have is left out."""
    rows = con.execute("SELECT deck_id, assembled_at FROM assembled ORDER BY assembled_at, deck_id").fetchall()
    if not rows:
        return []
    import decks  # here: decks.py imports this module
    found = decks.deck_cards([r[0] for r in rows])
    return [(i, *found[i], at) for i, at in rows if i in found]


def deck_parts(con, coll, decks):
    """{title: [(deck id, copies)]}: the copies each constructed deck (constructed) adds, none at 0. A deck adds its
    copies of a card less the overlap: the copies of it that batches whose photos were read by the time it was
    constructed (photos_at <= assembled_at) still show, corrections included, which another deck hasn't taken already.
    Decks go in the order they were constructed. So the binders' old photos keep showing the cards and nothing is added,
    until they're photographed again (a batch read later shows only what's left)."""
    if not decks:
        return {}
    read = {r[0]: r[1] or "" for r in con.execute("SELECT slug, photos_at FROM batches")}
    taken, out = defaultdict(int), defaultdict(list)
    for i, _, got, at in decks:
        for t, q in got.items():
            old = sum(k for b, k in coll[t]["by_batch"].items() if read.get(b, "") <= at) if t in coll else 0
            overlap = min(q, max(0, old - taken[t]))
            taken[t] += overlap
            if q - overlap:
                out[t].append((i, q - overlap))
    return out


def card_parts(con, coll=None, decks=None):
    """title -> where its copies come from: [(kind, code, n)], in this order:
      ("binder", "", n)    the copies the photos show (collection)
      ("set", code, n)     a manually added set's copies: one box's quantity x count, or the copies its set check says
                           you have (never more than the set holds); none when that's 0
      ("deck", id, n)      a constructed deck's copies of the card, less those the photos from before it was
                           constructed still show (deck_parts); unseen. None when that's 0
      ("added", set, n)    a singles row: copies manually added in that set ('' when not known)
      ("removed", set, -n) a singles row: copies manually removed (lost, traded)
    Singles rows for a card the card data doesn't have are left out. decks: constructed(con), if read already."""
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
    for t, ds in deck_parts(con, coll, constructed(con) if decks is None else decks).items():
        parts[t] += [("deck", i, n) for i, n in ds]
    for r in con.execute("SELECT title, code, copies FROM singles ORDER BY title, code"):
        if r["title"] in lat:
            parts[r["title"]].append(("added" if r["copies"] > 0 else "removed", r["code"], r["copies"]))
    return parts


def card_pool(con, coll=None, decks=None):
    """title -> {copies, parts, seen, side, faction, type}: copies owned, the photos' plus the manually added sets'
    plus the constructed decks' plus the singles rows' (card_parts lists them: parts); seen: the copies the
    photos show (never a deck's). Titles at 0 copies or fewer are dropped (every copy lost or traded)."""
    coll = collection(con) if coll is None else coll
    lat = latest()
    out = {}
    for t, ps in card_parts(con, coll, decks).items():
        n = sum(k for _, _, k in ps)
        if n <= 0:
            continue
        c = lat[t]
        out[t] = {"copies": n, "parts": ps, "seen": coll[t]["copies"] if t in coll else 0,
                  "side": c["side_code"], "faction": c["faction_code"], "type": c["type_code"]}
    return out


def base_copies(con, coll=None):
    """title -> copies owned before the singles rows: the photos' plus the manually added sets' plus the constructed
    decks'."""
    return {t: n for t, ps in card_parts(con, coll).items()
            if (n := sum(k for kind, _, k in ps if kind in ("binder", "set", "deck")))}


def owned_cards(con):
    """card_pool's titles with where their copies came from: [{title, copies, side, faction, type, from}], by title.
    from: [{batch, name, copies, hand}] for copies the photos show (a batch's, its corrections included; hand: those
    corrections), then [{set, name, copies}] for copies from manually added sets, then [{deck, name, copies}] for the
    copies a constructed deck adds (deck: its id; none when it adds none), then {added: n} for copies manually added, then
    {removed: -n} for copies manually removed (lost, traded). The from copies add up to copies."""
    coll, decks = collection(con), constructed(con)
    names = {r["slug"]: r["name"] for r in con.execute("SELECT slug, name FROM batches")}
    set_names = {p["code"]: p["name"] for p in [*packs(), *prebuilts()]}
    deck_names = {i: name for i, name, *_ in decks}
    out = []
    for t, r in sorted(card_pool(con, coll, decks).items()):
        binders, sets, held, added, removed = [], [], [], 0, 0
        for kind, code, n in r["parts"]:
            if kind == "binder":
                c = coll[t]
                binders = [{"batch": b, "name": names.get(b, b), "copies": k, "hand": c["hand"].get(b, 0)}
                           for b, k in c["by_batch"].items()]
            elif kind == "set":
                sets.append({"set": code, "name": set_names.get(code, code), "copies": n})
            elif kind == "deck":
                held.append({"deck": code, "name": deck_names[code], "copies": n})
            elif kind == "removed":
                removed += n
            else:  # manually added, in any set
                added += n
        src = sorted(binders, key=lambda x: x["name"].lower()) + sets + held
        src += [{"added": added}] if added else []
        src += [{"removed": removed}] if removed else []
        out.append({"title": t, "copies": r["copies"], "side": r["side"], "faction": r["faction"], "type": r["type"],
                    "from": src})
    return out
