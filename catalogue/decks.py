#!/usr/bin/env python3
"""The deck browser's data (site/decks.html), worked out from the database and NetrunnerDB's decklists.

index()                  every published decklist in nrdb/decklists, read once and kept in memory, compactly:
                         identical lists merged (best score kept, the others counted as dupes), each list as ids of
                         (title, copies) pairs, its other fields as JSON already encoded. Read again when refresh.sh
                         changes nrdb (signature()).
build(con, max_missing)  what decks.html shows, from the cards you own now (pool.py):
                           js      the page's data, as UTF-8 bytes: window.CARDS = {…}; window.DECKS = […];
                                   window.BINDERS = {…};
                                   CARDS  title-keyed info for every card the page can show, as printed in a
                                          set you have (manually added, or shown by the photos), else its latest
                                          printing: owned copies, binder locations (copies not in them are in a
                                          manually added set, or manually added), text, image code
                                   DECKS  published lists (both sides) you can build or are at most max_missing cards
                                          short of (default 3: the most-wanted view looks one card further than the
                                          deck filters), and every assembled deck however short (one more than
                                          max_missing short has "far": the Constructed tab's only), best score
                                          first; then a constructed deck the decklists no longer have, from what was
                                          saved with it ("stub": its name, and the copies it took)
                                   BINDERS  each batch's name by its slug: the binders as the page names them
                           cards   CARDS as a dict (fetch_images.py wants its codes); binders: BINDERS as a dict
                           sides   {side: [buildable, near-miss]}, far decks left out; scanned: decklists read
summary(result)          those counts in one line
deck_cards(ids)          the decks with these ids, as the index has them: name, and copies per title (pull.py saves
                         a constructed deck's cards); any id of identical lists merged finds them
kept_id(i)               the id the deck browser shows deck i under

Usage: decks.py [--max-missing N] [--js FILE]   build from the database ($NETDECKER_DB): print counts and timings,
                                                and write the page's data to FILE if given
"""
import gc, json, os, sys, threading, time
from array import array
from collections import defaultdict
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))  # run with python3 -I
import nrdb, pool as owned, suggest_sets  # noqa: E402
from paths import DECKLISTS  # noqa: E402

_lock = threading.Lock()
_index = None
_json = json.JSONEncoder(ensure_ascii=False, separators=(",", ":"))  # one, not one per json.dumps call


def enc(o):
    """JSON as the page has always had it (build_site.py's settings), UTF-8 encoded."""
    return _json.encode(o).encode("utf-8", "replace")


def signature():
    """What the index is read from: cards.json and packs.json, and the decklist files (count, newest change).
    fetch_decklists.py rewrites files in place, so the folder's own time isn't enough."""
    count = newest = 0
    with os.scandir(DECKLISTS) as it:
        for e in it:
            if e.name.endswith(".json") and not e.name.startswith("."):
                count += 1
                newest = max(newest, e.stat().st_mtime_ns)
    return (*nrdb.mtimes(), count, newest)


class Index:
    """Everything about the published decklists that doesn't depend on your collection.

    Lists are kept best score first (then oldest; ties in the order first seen), as columns: list g's pair ids
    are ids[starts[g]:starts[g + 1]], sorted by title; ident[g] is its identity's pair id; deck_id[g] its id (the
    kept list's, the one the page shows); group_of maps every list's id, the merged ones' too, to its g; its JSON
    object up to
    and including "identity" is heads[head_at[g]:head_at[g + 1]], and tail[g] is the rest after "cards"
    ("dupes", "desc"). Encoded once here, so a build only adds "side", "missing" and "cards"."""

    def __init__(self, sig):
        t0 = time.time()
        self.sig = sig
        by_code = {c["code"]: c for c in nrdb.cards()}
        self.cards = sorted(by_code.values(), key=lambda c: c["code"])
        card = {code: (c["title"], c["type_code"] == "identity") for code, c in by_code.items()}
        self.pack_names = {p["code"]: p["name"] for p in nrdb.packs()}

        # every pack a title is printed in, oldest first: where to look for a copy you're short of
        printed = defaultdict(list)
        for c in self.cards:
            name = self.pack_names.get(c["pack_code"], c["pack_code"])
            if name not in printed[c["title"]]:
                printed[c["title"]].append(name)
        self.printed = dict(printed)

        pair_ids = {}  # (title, copies) -> id
        groups = {}    # a list's pair ids (array bytes) -> [score, date, head, identity pair id, desc, dupes, id]
        member = {}    # every list's id -> its group's key: a list merged into another keeps its group
        self.scanned = 0
        for f in nrdb.decklist_files():
            with open(f) as fh:
                lists = json.load(fh).get("data", [])
            for d in lists:
                self.scanned += 1
                need, ident = defaultdict(int), None
                for code, q in d["cards"].items():
                    c = card.get(code)
                    if not c:
                        break  # a card NetrunnerDB's card data doesn't have: skip the list
                    if c[1]:
                        ident = c[0]
                    need[c[0]] += q
                else:
                    if not ident:
                        continue
                    key = array("I", [pair_ids.setdefault(tq, len(pair_ids)) for tq in sorted(need.items())]).tobytes()
                    score = d["favorites_count"] + d["votes_count"]
                    member[d["id"]] = key
                    g = groups.get(key)
                    if g:
                        g[5] += 1
                        if g[0] >= score:
                            continue  # same cards as a list seen earlier with at least this score
                    date = d["date_creation"][:10]
                    head = enc({"id": d["id"], "uuid": d["uuid"], "name": d["name"], "user": d["user_name"],
                                "date": date, "score": score, "favs": d["favorites_count"], "votes": d["votes_count"],
                                "tourney": bool(d["tournament_badge"]), "identity": ident})[:-1]
                    # descriptions are most of the data: keep them where people are likely to read them
                    desc = (d.get("description") or "")[:2000] if score >= 5 else ""
                    kept = [score, date, head, pair_ids[ident, need[ident]], desc]
                    if g:
                        g[:5], g[6] = kept, d["id"]
                    else:
                        groups[key] = kept + [0, d["id"]]

        self.pair_title = [t for t, _ in pair_ids]
        self.pair_copies = [q for _, q in pair_ids]
        self.pair_json = [enc([t, q]) for t, q in pair_ids]
        self.ids, self.starts, self.ident, self.deck_id = array("I"), array("I", [0]), array("I"), array("I")
        heads, self.head_at, self.tail, tails = bytearray(), array("I", [0]), [], {}
        at = {}
        for key, (score, date, head, ident, desc, dupes, deck_id) in sorted(groups.items(),
                                                                             key=lambda kv: (-kv[1][0], kv[1][1])):
            at[key] = len(self.deck_id)
            self.ids.frombytes(key)
            self.starts.append(len(self.ids))
            self.ident.append(ident)
            self.deck_id.append(deck_id)
            heads += head
            self.head_at.append(len(heads))
            tail = enc({"dupes": dupes, "desc": desc})[1:]
            self.tail.append(tails.setdefault(tail, tail))  # most are the same few: no description
        self.group_of = {i: at[k] for i, k in member.items()}
        del groups, member, at
        self.heads = memoryview(bytes(heads))  # one block, not 73k small ones: the parse's memory can go back
        self.seconds = time.time() - t0


def index():
    """The decklist index, read on first use and again whenever nrdb changes."""
    global _index
    sig = signature()
    with _lock:
        if _index is None or _index.sig != sig:
            _index = None  # let the old one go before reading the new: one copy in memory at a time
            collecting = gc.isenabled()
            gc.disable()  # reading makes millions of objects and no cycles: collecting meanwhile only costs time
            try:
                _index = Index(sig)
            finally:
                if collecting:
                    gc.enable()
        return _index


def kept_id(i):
    """The id the deck browser shows deck i under: identical lists are merged under the one kept (the best scored), which
    a newer list can take over. None for a deck the decklists don't have (or no decklists at all)."""
    if not DECKLISTS.is_dir():
        return None
    ix = index()
    g = ix.group_of.get(i)
    return None if g is None else ix.deck_id[g]


def deck_cards(ids):
    """{id: (name, {title: copies})} for the decks with these ids, the identity included, as the deck browser has
    them (a list's cards by title; identical lists merged, under the id of the one kept: any of their ids finds them).
    A deck the decklists don't have (or no decklists at all) is left out."""
    if not DECKLISTS.is_dir():
        return {}
    ix, out = index(), {}
    for i in ids:
        g = ix.group_of.get(i)
        if g is None:  # not in the decklists
            continue
        name = json.loads(bytes(ix.heads[ix.head_at[g]:ix.head_at[g + 1]]) + b"}")["name"]
        out[i] = (name, {ix.pair_title[p]: ix.pair_copies[p] for p in ix.ids[ix.starts[g]:ix.starts[g + 1]]})
    return out


def build(con, max_missing=3):
    ix = index()
    coll = owned.collection(con)
    pool = owned.card_pool(con, coll)
    # the sets you have: the manually added packs, and the sets the photos show (once a build: it's kept till a change)
    owned_packs = {r["code"] for r in con.execute("SELECT code FROM products WHERE kind = 'pack'")}
    owned_packs |= {s["code"] for s in suggest_sets.recognise(con)["sets"]}

    # representative printing per title: latest printing in a set you have, else latest overall
    rep = {}
    for c in ix.cards:
        t = c["title"]
        if c["pack_code"] in owned_packs or t not in rep or rep[t]["pack_code"] not in owned_packs:
            rep[t] = c

    # cards short of each (title, copies) pair; a list is short the sum over its pairs
    have = {t: int(p["copies"]) for t, p in pool.items()}
    # the constructed (assembled) decks, however short: the Decks page lists them from here (by any of a merged list's ids)
    assembled = {ix.group_of[i] for (i,) in con.execute("SELECT deck_id FROM assembled") if i in ix.group_of}
    short = [max(0, q - have.get(t, 0)) for t, q in zip(ix.pair_title, ix.pair_copies)]
    titles, pair_json, ids, starts = ix.pair_title, ix.pair_json, ix.ids, ix.starts
    decks, used, sides, side_json = [], set(pool), defaultdict(lambda: [0, 0]), {}
    heads, head_at = ix.heads, ix.head_at
    for g in range(len(ix.tail)):
        lst = ids[starts[g]:starts[g + 1]]
        missing = sum(map(short.__getitem__, lst))
        far = missing > max_missing  # kept only for being constructed: the Constructed tab's, counted nowhere else
        if far and g not in assembled:
            continue
        ip = ix.ident[g]
        side = rep[titles[ip]]["side_code"]
        if not far:
            sides[side][0 if missing == 0 else 1] += 1
        if side not in side_json:
            side_json[side] = enc(side)
        decks.append(b"".join((heads[head_at[g]:head_at[g + 1]], b',"side":', side_json[side],
                               b',"far":true' if far else b"", b',"missing":%d,"cards":[' % missing,
                               b",".join([pair_json[i] for i in lst if i != ip]), b"],", ix.tail[g])))
        used.update(map(titles.__getitem__, lst))

    # a constructed deck the decklists no longer have: still counted, so still listed, from what was saved with it (its
    # name, and the copies it took); the Constructed tab's only
    took = defaultdict(dict)
    for i, t, q in con.execute("SELECT deck_id, title, copies FROM assembled_cards"):
        took[i][t] = q
    for i, name in con.execute("SELECT deck_id, name FROM assembled ORDER BY assembled_at, deck_id").fetchall():
        if i in ix.group_of:
            continue
        got = {t: q for t, q in took[i].items() if t in rep}
        ident = next((t for t in sorted(got) if rep[t]["type_code"] == "identity"), "")
        side = next((rep[t]["side_code"] for t in [ident, *sorted(got)] if t), "")
        decks.append(enc({"id": i, "uuid": "", "name": name or str(i), "user": "", "date": "", "score": 0, "favs": 0,
                          "votes": 0, "tourney": False, "identity": ident, "side": side, "far": True, "stub": True,
                          "missing": 0, "cards": [[t, q] for t, q in sorted(got.items()) if t != ident], "dupes": 0,
                          "desc": ""}))
        used.update(got)

    binders = {t: r["binders"] for t, r in coll.items()}

    def card_entry(t):
        c = rep[t]
        p = pool.get(t)
        e = {
            "code": c["code"], "side": c["side_code"], "faction": c["faction_code"], "type": c["type_code"],
            "kw": c.get("keywords", ""), "text": c.get("text", ""), "cost": c.get("cost"),
            "inf": c.get("faction_cost", 0), "limit": c.get("deck_limit", 3),
            "pack": ix.pack_names.get(c["pack_code"], c["pack_code"]),
            "printed": ix.printed[t],
            "owned": int(p["copies"]) if p else 0,
            "binders": binders.get(t, ""),
        }
        for k in ("strength", "memory_cost", "advancement_cost", "agenda_points", "trash_cost",
                  "minimum_deck_size", "influence_limit", "base_link", "uniqueness"):
            if c.get(k) is not None:
                e[k] = c[k]
        return e

    cards = {t: card_entry(t) for t in sorted(used)}
    names = {r[0]: r[1] for r in con.execute("SELECT slug, name FROM batches ORDER BY slug")}
    js = b"".join((b"window.CARDS = ", enc(cards), b";\nwindow.DECKS = [", b",".join(decks), b"];\nwindow.BINDERS = ",
                   enc(names), b";\n"))
    return {"js": js, "cards": cards, "binders": names, "sides": dict(sides), "scanned": ix.scanned}


def summary(r):
    return (f"scanned {r['scanned']} decklists -> {sum(a + b for a, b in r['sides'].values())} distinct decks; "
            + ", ".join(f"{s}: {a} buildable + {b} near-miss" for s, (a, b) in sorted(r["sides"].items()))
            + f"; {len(r['cards'])} cards")


if __name__ == "__main__":
    import db
    args = sys.argv[1:]
    max_missing = int(args[args.index("--max-missing") + 1]) if "--max-missing" in args else 3
    t0 = time.time()
    ix = index()
    t1 = time.time()
    con = db.connect()
    r = build(con, max_missing)
    con.close()
    t2 = time.time()
    if "--js" in args:
        Path(args[args.index("--js") + 1]).write_bytes(r["js"])
    print(summary(r))
    print(f"index {t1 - t0:.2f}s ({len(ix.tail)} distinct lists, {len(ix.pair_title)} title/copies pairs); "
          f"build {t2 - t1:.3f}s, {len(r['js']) / 1e6:.1f} MB")
