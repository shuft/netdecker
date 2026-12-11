"""The Pull list's route: one place in the binders to take each copy of a deck's cards from.

From the counted pockets (db.COUNTED), each holding its own number of cards, else its batch's cards per pocket:
  1. fewest binders: the binder (batch) holding most of the copies still needed first, then the next;
  2. in a binder, fewest pages: the page holding most of them first; on a page, pockets in reading order;
  3. a binder or page chosen gives every copy it can, so extra copies come from places already on the route.
Ties go to the batch's slug, then the lower page: the same collection always gives the same route. A page is a photo's
place in its batch (1 for the first), in the Review screen's order (by photo name). The deck's identity isn't pulled:
the Pull list lists the rest of its cards.

A constructed deck's route is saved when it's constructed (assembled_route) and is its Pull list from then on. Other
routes treat those copies as gone from their pockets while the batch's photos are from before that deck was
constructed (photos_at <= assembled_at): a binder photographed again shows what's left. Deconstructing a deck deletes
its route. Copies owned don't depend on routes (pool.py).

pull_list(con, deck_id)  the Pull list: the route by binder and page, and whether it's the deck's saved one
save(con, deck_id)       work out a deck's route and keep it (when it's constructed)
"""
from collections import defaultdict

import db, decks, nrdb
from paths import pos_order


def page_numbers(con):
    """(batch, photo) -> its page: its place in the batch, 1 for the first, by photo name (as the Review screen)."""
    photos = defaultdict(list)
    for b, ph in con.execute("SELECT batch, photo FROM batch_photos"):
        photos[b].append(ph)
    return {(b, ph): i + 1 for b, phs in photos.items() for i, ph in enumerate(sorted(phs))}


def pockets(con, deck_id=None):
    """{(batch, photo, pos): [title, copies]}: the counted pockets and the copies in them, less those other constructed
    decks' routes took (while the batch's photos are from before that deck was constructed). deck_id: the deck the
    route is for, whose own saved route doesn't count against it."""
    out = {(r[0], r[1], r[2]): [r[3], r[4]] for r in con.execute(f"""
        SELECT p.batch, p.photo, p.pos, p.title, COALESCE(p.cards, b.pocket_cards)
        FROM pockets p JOIN batches b ON b.slug = p.batch WHERE {db.COUNTED}""")}
    for r in con.execute("""
            SELECT r.batch, r.photo, r.pos, r.title, r.copies FROM assembled_route r
            JOIN assembled a ON a.deck_id = r.deck_id JOIN batches b ON b.slug = r.batch
            WHERE r.deck_id IS NOT ? AND COALESCE(b.photos_at, '') <= a.assembled_at""", (deck_id,)):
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


def deck_need(deck_id):
    """The copies of each card the deck needs, its identity left out (the Pull list's cards); None for a deck the
    decklists don't have."""
    found = decks.deck_cards([deck_id]).get(deck_id)
    if not found:
        return None
    lat = nrdb.latest()
    return {t: q for t, q in found[1].items() if lat.get(t, {}).get("type_code") != "identity"}


def route_for(con, deck_id):
    """A new route for the deck, around the pockets constructed decks' routes took; None for a deck the decklists
    don't have."""
    need = deck_need(deck_id)
    return None if need is None else plan(need, pockets(con, deck_id), page_numbers(con))


def save(con, deck_id):
    """Work out the deck's route and keep it as its own (inside the caller's transaction): when it's constructed."""
    con.execute("DELETE FROM assembled_route WHERE deck_id = ?", (deck_id,))
    con.executemany("INSERT INTO assembled_route (deck_id, batch, photo, pos, title, copies) VALUES (?, ?, ?, ?, ?, ?)",
                    [(deck_id, *r) for r in route_for(con, deck_id) or []])


def pull_list(con, deck_id):
    """{deck, saved, binders: [{batch, name, pages: [{page, cards: [[title, copies]]}]}]}: the route by binder (in the
    order taken) and page (in page order), each page's cards in reading order. saved: a constructed deck's, kept when
    it was constructed (a pocket whose photo has gone from its batch is left out); else worked out now, around the
    pockets constructed decks took. LookupError for a deck the decklists don't have."""
    pages = page_numbers(con)
    saved = con.execute("SELECT 1 FROM assembled WHERE deck_id = ?", (deck_id,)).fetchone() is not None
    if saved:
        route = [(r[0], r[1], r[2], r[3], r[4]) for r in con.execute(
            "SELECT batch, photo, pos, title, copies FROM assembled_route WHERE deck_id = ? ORDER BY rowid", (deck_id,))]
    else:
        route = route_for(con, deck_id)
        if route is None:
            raise LookupError(f"no deck {deck_id} in the decklists")
    names = {r[0]: r[1] for r in con.execute("SELECT slug, name FROM batches")}
    binders = {}
    for b, ph, pos, t, n in route:
        if (b, ph) not in pages:
            continue
        cards = binders.setdefault(b, {}).setdefault(pages[b, ph], {})
        cards.setdefault(t, [pos_order(pos), 0])[1] += n
    return {"deck": deck_id, "saved": saved, "binders": [
        {"batch": b, "name": names.get(b, b), "pages": [
            {"page": p, "cards": [[t, n] for t, (_, n) in sorted(cards.items(), key=lambda kv: kv[1][0])]}
            for p, cards in sorted(ps.items())]}
        for b, ps in binders.items()]}
