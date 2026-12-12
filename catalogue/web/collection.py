"""Your collection as the Sets, Singles and Decks pages edit it: the manually added sets and pre-built decks, copies
manually added or removed (per card and set), set checks, decks constructed (assembled); and the deck browser's data
(decks.py), rebuilt after writes that change it. What a card's copies add up to is pool.py's.
"""
import gzip, hashlib, os, subprocess, sys, threading, time
from collections import defaultdict

import db, decks, nrdb, paths, pool as owned, pull
from web import netrunnerdb
from web.common import NotFound, reading, writing


DECKS_LOCK = threading.Lock()     # one deck data build at a time
DECK_DATA = {}                    # the last build: key, js, gz, etag, etag_gz, summary
FETCHING = None                   # the fetch_images.py run under way, if any: one at a time


def state():
    cycles = {c["code"]: c for c in nrdb.cycles()}
    with reading() as con:
        have = {r["code"]: r for r in db.rows(con, "SELECT * FROM products")}
        singles = db.rows(con, 'SELECT title, code AS "set", copies, note FROM singles ORDER BY title, code')
        cp = owned.card_pool(con)
        pc = product_checks(con)
    packs = []
    for p in sorted(nrdb.packs(), key=lambda p: (cycles.get(p["cycle_code"], {}).get("position", 99), p["position"])):
        cy = cycles.get(p["cycle_code"], {})
        packs.append({"code": p["code"], "name": p["name"], "cycle": p["cycle_code"], "cycle_name": cy.get("name", p["cycle_code"]),
                      "cycle_position": cy.get("position", 99), "date": p.get("date_release") or "", "size": p.get("size"),
                      "owned": have[p["code"]]["count"] if p["code"] in have else 0,
                      "evidence": have[p["code"]]["evidence"] if p["code"] in have else "", **pc.get(p["code"], {})})
    prebuilts = [{"code": p["code"], "name": p["name"], "date": p.get("date_release") or "",
                  "owned": have[p["code"]]["count"] if p["code"] in have else 0,
                  "evidence": have[p["code"]]["evidence"] if p["code"] in have else "", **pc.get(p["code"], {})}
                 for p in sorted(nrdb.prebuilts(), key=lambda p: p.get("date_release") or "")]
    return {"packs": packs, "prebuilts": prebuilts, "adjustments": singles,
            "summary": {"titles": len(cp), "cards": sum(r["copies"] for r in cp.values())}}


def write_products(con, body):
    """body: {"packs": {code: count}, "prebuilts": {code: count}}; keeps evidence notes and names of unchanged rows."""
    packs = {p["code"]: p for p in nrdb.packs()}
    prebuilts = {p["code"]: p for p in nrdb.prebuilts()}
    old = {r["code"]: r for r in db.rows(con, "SELECT * FROM products ORDER BY rowid")}
    new = []
    for kind, table, names in (("pack", body.get("packs", {}), packs), ("prebuilt", body.get("prebuilts", {}), prebuilts)):
        for code, n in table.items():
            if code not in names:
                raise ValueError(f"unknown {kind} code {code!r}")
            n = int(n)
            if not 0 <= n <= 9:
                raise ValueError(f"count for {code} must be 0-9")
            if n == 0:
                continue
            prev = old.get(code)
            ev = prev["evidence"] if prev and prev["count"] == n else "user (collection editor)"
            name = prev["name"] if prev else names[code]["name"]  # keep hand-written names
            new.append({"code": code, "kind": kind, "count": n, "name": name, "evidence": ev})
    if {r["code"]: r for r in new} != old:
        con.execute("DELETE FROM products")
        con.executemany("INSERT INTO products (code, kind, count, name, evidence) VALUES (:code, :kind, :count, :name, :evidence)", new)
        db.log(con, "products", before=list(old.values()), after=new)
    return len(new)


LIMIT = 99  # copies manually added (or removed) per card and set: the singles table's CHECK


def card_sets():
    """title -> the sets (pack codes) it comes in, from the card data."""
    out = defaultdict(set)
    for c in nrdb.cards():
        out[c["title"]].add(c["pack_code"])
    return out


def single_key(x, sets, need_set=False):
    """(title, set) of a singles row sent as {title, set}: the card must exist, and the set be one it comes in ('' or
    none: not known, unless need_set)."""
    t, code = x.get("title"), x.get("set") or ""
    if not isinstance(t, str) or t not in sets:
        raise ValueError(f"no card called {t!r}")
    if need_set and not code:
        raise ValueError(f"Pick a set for {t}.")
    if code and code not in sets[t]:
        raise ValueError(f"{t} doesn't come in that set")
    return t, code


def write_singles(con, table):
    """Copies manually added (negative: manually removed, lost or traded), per card and set, each -99 to 99; 0 drops
    the row. A card whose rows change can't end up owning fewer than 0 copies. table: [{title, set, copies}], every row: replaces the singles table; or {title: copies}: the rows with
    no set ('', not known) only, the rows with a set kept as they are."""
    sets = card_sets()
    old = {(r["title"], r["code"]): r for r in db.rows(con, "SELECT * FROM singles ORDER BY title, code")}
    if isinstance(table, dict):
        sent = [{"title": t, "set": "", "copies": n} for t, n in table.items()]
        want = {k: r["copies"] for k, r in old.items() if k[1]}
    elif isinstance(table, list) and all(isinstance(x, dict) for x in table):
        sent, want = table, {}
    else:
        raise ValueError("singles: send [{title, set, copies}], or {title: copies}")
    named = set()
    for x in sent:
        k = single_key(x, sets)
        if k in named:
            raise ValueError(f"{k[0]} is listed twice for one set")
        named.add(k)
        n = int(x.get("copies") or 0)
        if not -LIMIT <= n <= LIMIT:
            raise ValueError(f"copies for {k[0]} must be -{LIMIT} to {LIMIT}")
        want[k] = n
    base, mine = owned.base_copies(con), defaultdict(dict)
    for (t, code), n in want.items():
        mine[t][code] = n
    for t, rows in sorted(mine.items()):  # only the cards whose rows change: one already below 0 can still be saved
        if {c: n for c, n in rows.items() if n} != {c: r["copies"] for (u, c), r in old.items() if u == t} \
                and base.get(t, 0) + sum(rows.values()) < 0:
            raise ValueError(f"{t}: you'd own fewer than 0 copies.")
    new = []
    for (t, code), n in sorted(want.items()):
        if n:
            prev = old.get((t, code))
            same = prev and prev["copies"] == n
            new.append({"title": t, "code": code, "copies": n,
                        "note": prev["note"] if same else "user (collection editor)",
                        "updated_at": prev["updated_at"] if same else db.now()})
    if {(r["title"], r["code"]): r for r in new} != old:
        con.execute("DELETE FROM singles")
        con.executemany("INSERT INTO singles (title, code, copies, note, updated_at) "
                        "VALUES (:title, :code, :copies, :note, :updated_at)", new)
        db.log(con, "singles", before=list(old.values()), after=new)


def add_missing(con, items):
    """Cards → Missing: items [{title, set, copies}], copies 1 to 99 added to that card and set's manually added copies
    (a card and set sent twice: added together); a card's copies there stay 99 at most. Logged as one change. Returns
    (cards, copies) added."""
    if not (isinstance(items, list) and items and all(isinstance(x, dict) for x in items)):
        raise ValueError("send the cards to add: [{title, set, copies}]")
    sets, names = card_sets(), {p["code"]: p["name"] for p in nrdb.packs()}
    add = defaultdict(int)
    for x in items:
        k, n = single_key(x, sets, need_set=True), x.get("copies")
        if not (isinstance(n, int) and not isinstance(n, bool) and 1 <= n <= LIMIT):
            raise ValueError(f"copies for {k[0]} must be 1 to {LIMIT}")
        add[k] += n
    before, after = [], []
    for (t, code), n in sorted(add.items()):
        prev = con.execute("SELECT * FROM singles WHERE title = ? AND code = ?", (t, code)).fetchone()
        total = (prev["copies"] if prev else 0) + n
        if total > LIMIT:
            raise ValueError(f"{t} in {names.get(code, code)}: {LIMIT} manually added copies at most")
        if prev:
            before.append(dict(prev))
        if total:
            row = {"title": t, "code": code, "copies": total, "note": "user (missing cards)", "updated_at": db.now()}
            con.execute("INSERT INTO singles (title, code, copies, note, updated_at) "
                        "VALUES (:title, :code, :copies, :note, :updated_at) ON CONFLICT (title, code) DO UPDATE SET "
                        "copies = excluded.copies, note = excluded.note, updated_at = excluded.updated_at", row)
            after.append(row)
        else:  # it had copies manually removed: back to none
            con.execute("DELETE FROM singles WHERE title = ? AND code = ?", (t, code))
    db.log(con, "missing-add", added=[{"title": t, "code": c, "copies": n} for (t, c), n in sorted(add.items())],
           before=before, after=after)
    return len({t for t, _ in add}), sum(add.values())


def product_checks(con):
    """code -> {to_check, missing}: a manually added set's cards you haven't checked, and copies you've said you
    don't have. A manually added set isn't in a binder: the photos check none of its cards."""
    checks, out = owned.set_checks(con), {}
    for code, got in owned.product_cards(con):
        chk = {t: checks[code, t]["owned"] for t in got if (code, t) in checks}
        out[code] = {"to_check": sum(1 for t in got if t not in chk),
                     "missing": sum(max(0, got[t] - n) for t, n in chk.items())}
    return out


def set_cards(code):
    """A manually added set's cards: the copies it gives, and the set checks."""
    lat = nrdb.latest()
    with reading() as con:
        got = next((g for c, g in owned.product_cards(con) if c == code), None)
        if got is None:
            raise NotFound(f"{code!r} isn't a manually added set; save it first")
        checks = owned.set_checks(con)
    out = []
    for t, q in got.items():
        c, chk = lat.get(t, {}), checks.get((code, t)) or {}
        out.append({"title": t, "copies": q, "owned": chk.get("owned"), "note": chk.get("note", ""),
                    "side": c.get("side_code", ""), "faction": c.get("faction_code", ""),
                    "type": c.get("type_code", "")})
    return {"code": code, "cards": sorted(out, key=lambda r: r["title"])}


def write_checks(con, table):
    """table: {code: {title: [owned, note?]}} for manually added sets: how many of that set's copies you have.
    owned null removes the check (back to assuming the set is complete)."""
    got = dict(owned.product_cards(con))
    old = owned.set_checks(con)
    before, after = [], []
    for code, rows in table.items():
        if code not in got:
            raise ValueError(f"{code!r} isn't a manually added set")
        for t, pair in rows.items():
            if t not in got[code]:
                raise ValueError(f"{t!r} isn't in {code}")
            n = None if pair[0] is None else int(pair[0])
            if n is not None and not 0 <= n <= got[code][t]:
                raise ValueError(f"{t} in {code}: you can own 0 to {got[code][t]}")
            prev = old.get((code, t))
            note = str(pair[1]).strip()[:200] if len(pair) > 1 else (prev["note"] if prev else "")
            if (prev["owned"], prev["note"]) == (n, note) if prev else n is None:
                continue
            before.append(prev)
            if n is None:
                con.execute("DELETE FROM set_checks WHERE code = ? AND title = ?", (code, t))
            else:
                con.execute("INSERT INTO set_checks (code, title, owned, note, updated_at) VALUES (?, ?, ?, ?, ?) "
                            "ON CONFLICT (code, title) DO UPDATE SET owned = excluded.owned, note = excluded.note, "
                            "updated_at = excluded.updated_at", (code, t, n, note, db.now()))
            after.append({"code": code, "title": t, "owned": n, "note": note})
    if after:
        db.log(con, "set-checks", before=before, after=after)
    return len(after)


def cards_catalogue():
    """Every card title, for Cards → Manually added: latest printing's details, every set it comes in (sets: codes),
    plus owned copies now, before any manually added or removed (base: the photos' and the manually added sets'),
    where they come from (parts: pool.card_parts) and the copies the photos show (seen)."""
    packs, sets = {p["code"]: p["name"] for p in nrdb.packs()}, card_sets()
    with reading() as con:
        coll = owned.collection(con)
        cp, base = owned.card_pool(con, coll), owned.base_copies(con, coll)
    return [{"title": t, "side": c["side_code"], "faction": c["faction_code"], "type": c["type_code"],
             "pack": packs.get(c["pack_code"], c["pack_code"]), "sets": sorted(sets.get(t, ())), "base": base.get(t, 0),
             "owned": cp[t]["copies"] if t in cp else 0,
             "parts": cp[t]["parts"] if t in cp else [],
             "seen": cp[t]["seen"] if t in cp else 0}
            for t, c in sorted(nrdb.latest().items())]


def owned_cards():
    """Every card you own, with where its copies came from (pool.owned_cards), and the totals the header shows."""
    with reading() as con:
        rows = owned.owned_cards(con)
    return {"titles": len(rows), "cards": sum(r["copies"] for r in rows), "owned": rows}


def assembled():
    """The decks constructed (assembled), in the order they were: {assembled: [ids], took: {id: {title: copies}}}, each
    under the id the deck browser shows it by (identical lists are merged under the best scored one, which a newer
    list can take over); took: the copies each took (pool.constructed), which are in that deck."""
    with reading() as con:
        rows = owned.constructed(con)
    took = {}
    for i, _, got, _ in rows:
        took.setdefault(decks.kept_id(i) or i, got)  # one id per deck: the earliest constructed
    return {"assembled": list(took), "took": {str(i): got for i, got in took.items()}}


def save_routes():
    """Save the copies and route of constructed decks that have none (pull.save_routes): decks constructed before they
    were saved, on first use; a deck stored under two ids of the same list becomes one (the earliest constructed). Done
    here, not when the database is upgraded, as it needs the decklists. Logged, so the deck data is built again."""
    with reading() as con:
        todo = pull.unrouted(con)
    if todo:
        with writing() as con:
            gone = pull.merge_duplicates(con)
            done = pull.save_routes(con)
            if done or gone:
                db.log(con, "assembled-cards", decks=done, **({"merged": gone} if gone else {}))


def set_assembled(body):
    """{"id": deck, "on": bool} constructs or deconstructs one deck; {"import": [ids]} adds a browser's old list, in its
    order. Any id
    of identical lists merged is the same deck. A constructed deck's cards are out of the binders: they count, less
    those the photos from before, the sets and the singles still count (pool.deck_parts), until it's deconstructed.
    Constructing saves the copies the deck took and its route (pull.save_routes); deconstructing deletes them, so those
    pockets hold the cards again. Returns whether the decks constructed changed (so may the copies)."""
    if not ("import" in body and isinstance(body["import"], list) or "id" in body and "on" in body):
        raise ValueError('send {"id": deck, "on": true or false}, or {"import": [deck ids]}')
    save_routes()
    changed = False
    with writing() as con:
        if "import" in body:
            add = [i for i in dict.fromkeys(int(i) for i in body["import"]) if pull.stored_id(con, i) is None]
            add = [i for n, i in enumerate(add) if all(decks.kept_id(i) is None or decks.kept_id(i) != decks.kept_id(j)
                                                       for j in add[:n])]  # one id per list
            # in the browser's order: the first constructed first
            con.executemany("INSERT INTO assembled (deck_id, assembled_at) VALUES (?, ?)",
                            list(zip(add, db.constructed_at(con, len(add)))))
            if add:
                pull.save_routes(con)
                changed = True
                db.log(con, "assembled-import", added=add)
        else:
            i, on = int(body["id"]), bool(body["on"])
            mine = pull.stored_ids(con, i)
            if on:
                if not mine:
                    con.execute("INSERT INTO assembled (deck_id, assembled_at) VALUES (?, ?)",
                                (i, *db.constructed_at(con)))
                    pull.save_routes(con)
                    changed = True
                    db.log(con, "assemble", deck=i)
            elif mine:  # every id it's stored under
                for table in ("assembled_route", "assembled_cards", "assembled"):
                    con.executemany(f"DELETE FROM {table} WHERE deck_id = ?", [(x,) for x in mine])
                changed = True
                db.log(con, "release", deck=i)
    return changed


def pull_list(deck_id):
    """The deck's Pull list (pull.pull_list), after saving the copies and routes of decks constructed before they were
    saved. NotFound for a deck the decklists don't have."""
    save_routes()
    with reading() as con:
        try:
            return pull.pull_list(con, deck_id)
        except LookupError as e:
            raise NotFound(str(e)) from None


def deck_data(force=False):
    """The deck browser's data (decks.py) for the database and nrdb as they are now. The last build is kept while
    nothing has changed: every write adds a row to changes, and decks.signature() follows refresh.sh."""
    global DECK_DATA
    save_routes()  # decks constructed before their copies were saved count from them
    with DECKS_LOCK, reading() as con:
        con.execute("BEGIN")  # one snapshot: the build sees the database as of the change in its key
        key = (con.execute("SELECT COALESCE(MAX(id), 0) FROM changes").fetchone()[0], decks.signature())
        if force or DECK_DATA.get("key") != key:
            t0 = time.time()
            r = decks.build(con)
            tag = hashlib.sha1(r["js"]).hexdigest()[:20]  # of the content: a write that changes nothing here still gets a 304
            DECK_DATA = {"key": key, "js": r["js"], "gz": gzip.compress(r["js"], compresslevel=6, mtime=0),
                         "etag": f'"{tag}"', "etag_gz": f'"{tag}-gz"', "summary": decks.summary(r)}
            sys.stderr.write(f"deck data built in {time.time() - t0:.2f}s: {DECK_DATA['summary']}\n")
            fetch_images(c["code"] for c in r["cards"].values())
        return DECK_DATA


def fetch_images(codes):
    """Cards the deck browser shows that have no image yet: fetched quietly in the background."""
    global FETCHING
    if FETCHING and FETCHING.poll() is None:
        return  # still fetching: the next rebuild after it ends picks up whatever it couldn't get
    img = paths.IMAGES
    missing = sorted(c for c in set(codes) if not ((img / f"{c}.jpg").exists() and (img / f"{c}.jpg").stat().st_size))
    if missing:
        FETCHING = subprocess.Popen([sys.executable, "-I", str(paths.CODE / "fetch_images.py"), *missing], cwd=paths.CODE,
                                    env={**os.environ, **paths.env(), **netrunnerdb.env()}, stdout=subprocess.DEVNULL,
                                    stderr=subprocess.DEVNULL)


def rebuild(force=False):
    """After a write: the deck data now rather than at the next page load, for the counts in save messages."""
    return deck_data(force)["summary"]
