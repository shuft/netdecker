"""The Pull list: where to take a deck's cards from. The route through the binders gives one place for each copy
that's in a pocket; the rest are not in your binders, or missing.

The route, from the counted pockets (db.COUNTED), each holding its own number of cards, else its batch's cards per
pocket:
  1. fewest binders: the binder (batch) holding most of the copies still needed first, then the next;
  2. in a binder, fewest pages: the page holding most of them first; on a page, pockets in reading order;
  3. a binder or page chosen gives every copy it can, so extra copies come from places already on the route.
Ties go to the batch's slug, then the lower page: the same collection always gives the same route. A page is a photo's
place in its batch (1 for the first), in the Review screen's order (by photo name). The deck's identity isn't pulled:
the Pull list lists the rest of its cards.

A constructed deck's route is saved when it's constructed (assembled_route) and is its Pull list from then on. Other
routes treat those copies as gone from their pockets while the batch's photos are from before that deck was
constructed (photos_at <= assembled_at): a binder photographed again shows what's left. Deconstructing a deck deletes
its route. Saved with the route: the copies of each card the deck took (assembled_cards), what pool.py counts it by. A
deck constructed before these were saved gets them on first use, in the order the decks were constructed, from the
batches read by then and the pockets earlier decks' routes left.

pull_list(con, deck_id)  the Pull list: the route by binder and page, the cards not in your binders, and those missing
save_routes(con)         save the copies and route of every constructed deck that has none (when one is constructed)
stored_id(con, deck_id)  the id a deck is constructed under (identical lists are merged under one id); stored_ids:
                         all of them, which merge_duplicates brings down to one
"""
from collections import defaultdict

import db, decks, nrdb, pool
from paths import pos_order


def page_numbers(con):
    """(batch, photo) -> its page: its place in the batch, 1 for the first, by photo name (as the Review screen)."""
    photos = defaultdict(list)
    for b, ph in con.execute("SELECT batch, photo FROM batch_photos"):
        photos[b].append(ph)
    return {(b, ph): i + 1 for b, phs in photos.items() for i, ph in enumerate(sorted(phs))}


def pockets(con, deck_id=None, before=None):
    """{(batch, photo, pos): [title, copies]}: the counted pockets and the copies in them, less those other constructed
    decks' routes took (while the batch's photos are from before that deck was constructed). deck_id: the deck the
    route is for, whose own saved route doesn't count against it. before: only batches whose photos were read by then,
    and only decks constructed by then (a route worked out for a deck constructed at that time)."""
    out = {(r[0], r[1], r[2]): [r[3], r[4]] for r in con.execute(f"""
        SELECT p.batch, p.photo, p.pos, p.title, COALESCE(p.cards, b.pocket_cards)
        FROM pockets p JOIN batches b ON b.slug = p.batch
        WHERE {db.COUNTED} AND (? IS NULL OR COALESCE(b.photos_at, '') <= ?)""", (before, before))}
    for r in con.execute("""
            SELECT r.batch, r.photo, r.pos, r.title, r.copies FROM assembled_route r
            JOIN assembled a ON a.deck_id = r.deck_id JOIN batches b ON b.slug = r.batch
            WHERE r.deck_id IS NOT ? AND COALESCE(b.photos_at, '') <= a.assembled_at
              AND (? IS NULL OR a.assembled_at <= ?)""", (deck_id, before, before)):
        p = out.get((r[0], r[1], r[2]))
        if p and p[0] == r[3]:
            p[1] = max(0, p[1] - r[4])
    return out


def plan(need, held, pages):
    """The route for need ({title: copies}) through held (pockets()), pages: page_numbers(). Returns [(batch, photo,
    pos, title, copies)], in the order taken: the module's notes say how."""
    need = {t: q for t, q in need.items() if q > 0}
    left = {k: list(v) for k, v in held.items() if v[1] > 0 and v[0] in need and k[:2] in pages}

    def cover(keys):  # the copies still needed that these pockets hold
        got = defaultdict(int)
        for k in keys:
            got[left[k][0]] += left[k][1]
        return sum(min(n, need.get(t, 0)) for t, n in got.items())

    route = []
    while need:
        by_batch = defaultdict(list)
        for k in left:
            by_batch[k[0]].append(k)
        best = max(sorted(by_batch), key=lambda b: cover(by_batch[b]), default=None)
        if best is None or not cover(by_batch[best]):
            break
        while True:
            by_page = defaultdict(list)
            for k in by_batch[best]:
                by_page[pages[k[:2]]].append(k)
            page = max(sorted(by_page), key=lambda p: cover(by_page[p]), default=None)
            if page is None or not cover(by_page[page]):
                break
            for k in sorted(by_page[page], key=lambda k: pos_order(k[2])):
                t, n = left[k]
                take = min(n, need.get(t, 0))
                if take:
                    route.append((*k, t, take))
                    left[k][1] -= take
                    need[t] -= take
                    if not need[t]:
                        del need[t]
        for k in by_batch[best]:
            left.pop(k, None)  # a binder is chosen once
    return route


def without_identity(cards):
    """A deck's cards but its identity: what the Pull list and the route pull."""
    lat = nrdb.latest()
    return {t: q for t, q in cards.items() if lat.get(t, {}).get("type_code") != "identity"}


def stored_ids(con, deck_id):
    """The ids deck_id is constructed under (the assembled table's), earliest constructed first: itself, or other ids of
    the same list, identical lists being merged under the best scored one; [] when it isn't constructed."""
    ids = [r[0] for r in con.execute("SELECT deck_id FROM assembled ORDER BY assembled_at, deck_id")]
    k = decks.kept_id(deck_id)
    return [i for i in ids if i == deck_id or k is not None and decks.kept_id(i) == k]


def stored_id(con, deck_id):
    """The id deck_id is constructed under (stored_ids: the earliest), or None when it isn't constructed."""
    return next(iter(stored_ids(con, deck_id)), None)


def duplicates(con):
    """[[ids]]: decks constructed under more than one id of the same list (rows from before identical lists were
    matched), each earliest constructed first."""
    groups = defaultdict(list)
    for (i,) in con.execute("SELECT deck_id FROM assembled ORDER BY assembled_at, deck_id"):
        k = decks.kept_id(i)
        if k is not None:
            groups[k].append(i)
    return [ids for ids in groups.values() if len(ids) > 1]


def merge_duplicates(con):
    """One row per constructed deck: of a list stored under more than one id, the earliest constructed is kept, with
    its copies and route; the rest are deleted (inside the caller's transaction). Returns the ids deleted."""
    gone = [i for ids in duplicates(con) for i in ids[1:]]
    for i in gone:
        for table in ("assembled_route", "assembled_cards", "assembled"):
            con.execute(f"DELETE FROM {table} WHERE deck_id = ?", (i,))
    return gone


def reserved(con):
    """[(deck id, name, {title: copies}, assembled_at)]: each constructed deck's cards, as the Decks page reserves them
    (all of the deck's, the identity included, by the decklists; else the copies it took), in the order constructed."""
    rows = pool.constructed(con)
    found = decks.deck_cards([r[0] for r in rows])
    return [(i, *(found.get(i) or (name, took)), at) for i, name, took, at in rows]


def free_copies(owned, cards, others):
    """{title: copies} of cards the deck can have: owned, less the others' reservations (reserved()), never more than
    the deck's own copies."""
    return {t: min(q, max(0, owned.get(t, 0) - sum(got.get(t, 0) for _, _, got, _ in others))) for t, q in cards.items()}


def save_routes(con):
    """Save the cards and route of every constructed deck that has none (assembled.routed 0), in the order they were
    constructed (inside the caller's transaction). Run when a deck is constructed, and on first use for decks
    constructed before they were saved. A deck the decklists don't have is left until they do. Returns the decks done.
      cards  the copies it took (assembled_cards): of each card, what you had free when it was constructed: the copies
             owned with only the decks constructed before it, less those in batches read after it (they can't have
             held its cards), less the earlier constructed decks' reservations. A card missing then stays missing
      route  where they came from, the identity included: from the batches read by the time it was constructed and
             the pockets earlier decks' routes left. pool.py counts the copies taken from the pockets"""
    merge_duplicates(con)
    rows = con.execute("SELECT deck_id, assembled_at FROM assembled WHERE routed = 0 ORDER BY assembled_at, deck_id"
                       ).fetchall()
    found = decks.deck_cards([i for i, _ in rows]) if rows else {}
    done = []
    for i, at in rows:
        if i not in found:
            continue
        name, cards = found[i]
        coll, built = pool.collection(con), pool.constructed(con)
        before = [r for r in built if (r[3], r[0]) < (at, i)]  # not the decks constructed after it
        owned = {t: r["copies"] for t, r in pool.card_pool(con, coll, before).items()}
        read = {r[0]: r[1] or "" for r in con.execute("SELECT slug, photos_at FROM batches")}
        for t in cards:
            later = sum(n for b, n in coll[t]["by_batch"].items() if read.get(b, "") > at) if t in coll else 0
            owned[t] = owned.get(t, 0) - later
        earlier = [r for r in reserved(con) if (r[3], r[0]) < (at, i)]
        took = free_copies(owned, cards, earlier)
        con.execute("DELETE FROM assembled_cards WHERE deck_id = ?", (i,))
        con.executemany("INSERT INTO assembled_cards (deck_id, title, copies) VALUES (?, ?, ?)",
                        [(i, t, n) for t, n in sorted(took.items()) if n > 0])
        con.execute("DELETE FROM assembled_route WHERE deck_id = ?", (i,))
        con.executemany("INSERT INTO assembled_route (deck_id, batch, photo, pos, title, copies) VALUES (?, ?, ?, ?, ?, ?)",
                        [(i, *r) for r in plan(took, pockets(con, i, at), page_numbers(con))])
        con.execute("UPDATE assembled SET routed = 1, name = ? WHERE deck_id = ?", (name, i))
        done.append(i)
    return done


def unrouted(con):
    """Whether save_routes has work to do: a constructed deck the decklists have with no cards and route saved yet, or
    one stored twice (duplicates)."""
    ids = [r[0] for r in con.execute("SELECT deck_id FROM assembled WHERE routed = 0")]
    return bool(ids and decks.deck_cards(ids)) or bool(duplicates(con))


def pull_list(con, deck_id):
    """{deck, saved, binders, elsewhere, missing}: the deck's Pull list, every copy it needs (its identity left out) in
    one of three places:
      binders    the route, [{batch, name, pages: [{page, cards: [[title, copies]]}]}], by binder (in the order taken)
                 and page (in page order), each page's cards in reading order
      elsewhere  [[title, copies]]: copies you own that the route can't place in a pocket (manually added, in a
                 manually added set, a binder's copies added on its Cards tab, or a saved route's pocket that shows
                 another card now), by title
      missing    [{title, copies, unowned, in_use}], by title: copies the deck can't have. unowned: those you don't own;
                 in_use: the constructed decks the rest are in
    The copies the deck can have, as the Decks page counts them: owned (pool.card_pool), less the constructed decks'
    (reserved()): all of them, or for a constructed deck those constructed before it (the first constructed has the
    copies, never short because of a later one), and the copies the decks constructed after it took (pool.constructed):
    those are in that deck, so missing here, in use by it. A deck not constructed: its route is worked out now, around the pockets constructed decks
    took. A constructed deck (saved): the route kept when it was constructed (a pocket whose photo has gone from its
    batch, or that shows another card now, left out), and the copies it took from outside the binders; then any it
    still lacks, from the pockets no constructed deck took (in any binder, one photographed since included), then
    from free copies outside the binders. Any id of identical lists merged finds the deck. Run save_routes first.
    A constructed deck the decklists no longer have: its cards are the copies it took. LookupError for a deck the
    decklists don't have that isn't constructed."""
    found = decks.deck_cards([deck_id]).get(deck_id)
    if found is None and con.execute("SELECT 1 FROM assembled WHERE deck_id = ?", (deck_id,)).fetchone():
        found = ("", {r[0]: r[1] for r in con.execute(  # constructed, gone from the decklists: the copies it took
            "SELECT title, copies FROM assembled_cards WHERE deck_id = ?", (deck_id,))})
    if found is None:
        raise LookupError(f"no deck {deck_id} in the decklists")
    need = without_identity(found[1])
    mine = stored_id(con, deck_id)
    held = reserved(con)  # in the order constructed
    k = [r[0] for r in held].index(mine) if mine is not None else len(held)
    others = held[:k] + [(i, held[j][1], took, at) for j, (i, _, took, at) in enumerate(pool.constructed(con))
                         if j > k]  # before it: their cards; after it: the copies they took (named as reserved() does)
    owned = {t: r["copies"] for t, r in pool.card_pool(con).items()}
    can, missing = free_copies(owned, need, others), []
    for t, q in sorted(need.items()):
        if can[t] < q:
            unowned = min(q - can[t], max(0, q - owned.get(t, 0)))
            missing.append({"title": t, "copies": q - can[t], "unowned": unowned,
                            "in_use": [name for _, name, got, _ in others if got.get(t)] if q - can[t] > unowned else []})
    pages = page_numbers(con)
    left, outside, binders = dict(can), {}, {}

    def take(route):  # onto the Pull list by binder and page, never more than the deck can have
        for b, ph, pos, t, n in route:
            n = min(n, left.get(t, 0))
            if (b, ph) not in pages or not n:
                continue
            left[t] -= n
            cards = binders.setdefault(b, {}).setdefault(pages[b, ph], {})
            cards.setdefault(t, [pos_order(pos), 0])[1] += n

    if mine is None:
        take(plan(can, pockets(con, deck_id), pages))
    else:
        saved = [tuple(r) for r in con.execute("SELECT batch, photo, pos, title, copies FROM assembled_route "
                                               "WHERE deck_id = ? ORDER BY rowid", (mine,))]
        now = {(r[0], r[1], r[2]): r[3] for r in con.execute("SELECT batch, photo, pos, title FROM pockets")}
        take([r for r in saved if now.get(r[:3]) == r[3]])
        took = {r[0]: r[1] for r in con.execute("SELECT title, copies FROM assembled_cards WHERE deck_id = ?", (mine,))}
        for t in need:  # the copies it took from outside the binders
            n = min(left[t], max(0, took.get(t, 0) - sum(r[4] for r in saved if r[3] == t)))
            if n:
                outside[t], left[t] = n, left[t] - n
        take(plan(left, pockets(con), pages))  # what it still lacks: free pockets in any binder
    for t, n in left.items():  # then free copies outside the binders
        if n:
            outside[t] = outside.get(t, 0) + n
    names = {r[0]: r[1] for r in con.execute("SELECT slug, name FROM batches")}
    return {"deck": deck_id, "saved": mine is not None, "binders": [
        {"batch": b, "name": names.get(b, b), "pages": [
            {"page": p, "cards": [[t, n] for t, (_, n) in sorted(cards.items(), key=lambda kv: kv[1][0])]}
            for p, cards in sorted(ps.items())]}
        for b, ps in binders.items()],
        "elsewhere": [[t, n] for t, n in sorted(outside.items())],
        "missing": missing}
