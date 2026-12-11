"""Every API route: its method and path, and what it does. serve.py finds the route for a request and sends what it
returns as JSON (or nothing, when it has sent the answer itself: SENT); errors it raises become the answer (common).

Writes that change the collection rebuild the deck browser's data before answering, under the write lock, so the
counts in the page's save message are the new ones; their answer carries the new state for the Sets page.
"""
import json, re
from urllib.parse import parse_qs, unquote

import db, nrdb, ocr, suggest_sets, switch
from paths import slug
from web import ai, batches, collection, netrunnerdb, review, storage
from web.common import LOCK, NAME_OK, Conflict, reading, writing

ROUTES = []   # (method, compiled path, function)
SENT = object()  # a route's answer when it has sent the reply itself (a photo, the deck data)


class Request:
    """One API request as a route sees it: the handler, the path's parts, the query string and the JSON body."""

    def __init__(self, handler, match, query):
        self.handler, self.match, self._query, self._body = handler, match, query, None

    def part(self, i):
        """The path's i-th part (a batch or photo name), decoded."""
        return unquote(self.match.group(i))

    def query(self, key, default=""):
        return (parse_qs(self._query).get(key) or [default])[0]

    @property
    def body(self):
        if self._body is None:
            self._body = self.handler.body()
        return self._body


def route(method, path):
    def add(fn):
        ROUTES.append((method, re.compile(f"^{path}$"), fn))
        return fn
    return add


def find(method, path):
    """(function, match) for a request, or (None, None)."""
    for m, rx, fn in ROUTES:
        if m == method:
            hit = rx.match(path)
            if hit:
                return fn, hit
    return None, None


def rebuilt(changed):
    """The end of a write's answer: whether the deck data was rebuilt, and the state if it was. Call under LOCK."""
    if changed:
        collection.rebuild()
    return {"rebuilt": changed, "state": collection.state() if changed else None}


def batch_name(req, i=1):
    name = req.part(i)
    if not NAME_OK.match(name):
        raise ValueError("bad batch name")
    return name


# the server itself

@route("GET", "/api/health")
def health(req):
    """For Docker's health check and deploy.sh: the server answers, can read the collection database, and which
    version it is (the release tag the image was built from; "dev" otherwise)."""
    with reading() as con:
        con.execute("SELECT count(*) FROM changes").fetchone()
    return {"ok": True, "version": nrdb.VERSION}


# the collection: Sets, Singles and Decks pages

@route("GET", "/api/decks.js")
def deck_data(req):
    req.handler.send_decks(collection.deck_data())
    return SENT


@route("GET", "/api/state")
def state(req):
    return collection.state()


@route("GET", "/api/cards")
def cards(req):
    return {"cards": collection.cards_catalogue()}


@route("GET", "/api/owned")
def owned_cards(req):
    """Every card you own, read only: its copies and where they came from (pool.owned_cards)."""
    return collection.owned_cards()


@route("GET", "/api/assembled")
def assembled(req):
    """{assembled: [deck ids], out_of_binders: [the ids of those whose cards are out of the binders]}."""
    return collection.assembled()


@route("POST", "/api/assembled")
def set_assembled(req):
    """{"id": deck, "on": bool}, or {"import": [ids]}. Taking apart a deck whose cards were out of the binders changes
    the copies owned: the deck data is rebuilt then."""
    with LOCK:
        changed = collection.set_assembled(req.body)
        return {"ok": True, **collection.assembled(), **rebuilt(changed)}


@route("POST", "/api/assembled/out-of-binders")
def set_out_of_binders(req):
    """{"deck_id": deck, "on": bool}: an assembled deck's cards are out of the binders, or back in them. They count as
    unseen copies while it's on. A deck that isn't assembled: 409."""
    with LOCK:
        changed = collection.set_out_of_binders(req.body)
        return {"ok": True, **collection.assembled(), **rebuilt(changed)}


@route("GET", "/api/products/([a-z0-9-]+)/cards")
def product_cards(req):
    return collection.set_cards(req.part(1))


@route("POST", "/api/products")
def save_products(req):
    """The manually added sets, and singles when the body has them (collection.write_singles: every row, or
    {title: copies} for those with no set): one transaction."""
    body = req.body
    with LOCK:
        with writing() as con:
            n = collection.write_products(con, body)
            if "singles" in body:
                collection.write_singles(con, body["singles"])
        log = collection.rebuild()
        return {"ok": True, "products": n, "log": log, "state": collection.state()}


@route("POST", "/api/missing/add")
def add_missing(req):
    """{"cards": [{title, set, copies}]}: Cards → Missing's Add and Add all shown. Each card's copies are added to its
    manually added copies in that set (a set it comes in), which fill that set's missing cards. One transaction."""
    with LOCK:
        with writing() as con:
            cards, copies = collection.add_missing(con, req.body.get("cards"))
        log = collection.rebuild()
        return {"ok": True, "cards": cards, "copies": copies, "log": log, "state": collection.state()}


@route("POST", "/api/checks")
def save_checks(req):
    """{"checks": {code: {title: [owned|null, note?]}}}"""
    body = req.body
    with LOCK:
        with writing() as con:
            n = collection.write_checks(con, body.get("checks") or {})
        if n:
            collection.rebuild()
        return {"ok": True, "titles": n, "state": collection.state()}


@route("POST", "/api/rebuild")
def rebuild(req):
    with LOCK:
        return {"ok": True, "log": collection.rebuild(force=True), "state": collection.state()}


@route("GET", "/api/switch")
def switch_view(req):
    """The switch to photos first (switch.py): when, the sets and set checks it moved (and whether each is manually
    added again), the cards whose copies dropped, and whether its notice was dismissed. at: null when there was none."""
    with reading() as con:
        return switch.view(con)


@route("POST", "/api/switch/restore")
def switch_restore(req):
    """{"codes": [code]}: those sets back as manually added, as the switch moved them, with their set checks. One
    transaction; a code it didn't move, or one already manually added, is refused."""
    codes = req.body.get("codes")
    with LOCK:
        with writing() as con:
            back = switch.restore(con, codes)
        log = collection.rebuild()
        with reading() as con:
            now = switch.view(con)
        return {"ok": True, "restored": [s["code"] for s in back], "switch": now, "log": log,
                "state": collection.state()}


@route("POST", "/api/switch/dismiss")
def switch_dismiss(req):
    """Hide the notice about the switch, for good (settings). Nothing to dismiss when there was no switch: 409."""
    with LOCK:
        with writing() as con:
            try:
                changed = switch.dismiss(con)
            except LookupError:
                raise Conflict("Nothing to dismiss.") from None
    return {"ok": True, "changed": changed, "dismissed": True}


@route("GET", "/api/sets/recognised")
def recognised(req):
    """The sets the photos show, from the photos alone (not the manually added sets): each with its number of boxes and
    its missing cards, the singles no set explains, and the pockets whose printing isn't known
    (suggest_sets.recognise). Reads only."""
    with reading() as con:
        return suggest_sets.recognise(con)


@route("GET", "/api/printings")
def printings(req):
    t = req.query("title")
    return {"title": t, "printings": review.printings_of(t)}


@route("GET", "/api/changes")
def changes(req):
    """The write history, newest first."""
    n = max(0, min(500, int(req.query("limit", "50"))))  # LIMIT -1 would be every row
    with reading() as con:
        ch = db.rows(con, "SELECT id, at, action, detail FROM changes ORDER BY id DESC LIMIT ?", n)
    return {"changes": [{**c, "detail": json.loads(c["detail"])} for c in ch]}


# the Settings page: the AI settings, and NetrunnerDB's

@route("GET", "/api/settings")
def settings(req):
    return {**ai.settings_view(), "nrdb": netrunnerdb.view()}


@route("POST", "/api/settings")
def save_settings(req):
    """The page's one Save: the AI settings, the NetrunnerDB ones when sent ("nrdb"), and the storage places for
    the next start ("storage"). The places' file is written last, after everything else checked out."""
    body = req.body
    if body.get("nrdb") is not None and not isinstance(body["nrdb"], dict):
        raise ValueError("nrdb must be an object")
    with LOCK:
        with writing() as con:
            saved = ai.write_settings(con, body)
            if body.get("nrdb") is not None:
                saved["changed"] = netrunnerdb.write(con, body["nrdb"]) or saved["changed"]
            saved["moved"] = body.get("storage") is not None and storage.write(con, body["storage"])
            saved["changed"] = saved["changed"] or saved["moved"]
    return {"ok": True, **saved, **ai.settings_view(), "nrdb": netrunnerdb.view()}


@route("GET", "/api/storage")
def storage_view(req):
    """Where the data is, the space it takes, and the places saved for the next start."""
    return storage.view()


@route("GET", "/api/nrdb")
def nrdb_status(req):
    """What NetrunnerDB data is here, and the refresh's progress."""
    return netrunnerdb.status()


@route("POST", "/api/nrdb/refresh")
def nrdb_refresh(req):
    """Fetch NetrunnerDB's cards and recent decklists again, in the background."""
    return {"ok": True, **netrunnerdb.refresh()}


@route("POST", "/api/settings/models")
def models(req):
    """The models at the page's address, with its key (saved or not)."""
    with reading() as con:
        _, s, _ = ai.merged_settings(ai.saved_settings(con), req.body)
    return {"ok": True, "models": ocr.models(s)}


@route("POST", "/api/settings/preview")
def preview(req):
    """The prompt with a batch's hints filled in."""
    return ai.preview_prompt(req.body)


@route("POST", "/api/settings/test")
def test_read(req):
    """One photo read with the page's settings. Can take minutes: not under LOCK."""
    return {"ok": True, **ai.test_read(req.body)}


# photo batches

@route("GET", "/api/batches")
def batch_list(req):
    listed = batches.batches()
    return {"batches": listed, **batches.unchecked_total(listed), "running": batches.running_batch(),
            "form": ai.hint_form()}


@route("GET", "/api/unchecked")
def unchecked(req):
    return batches.unchecked_now()


@route("POST", "/api/batches/upload")
def upload(req):
    """A zip as the raw body; the batch's name in the query string."""
    length = int(req.handler.headers.get("Content-Length") or 0)
    with LOCK:
        return {"ok": True, **batches.save_upload(req.query("name").strip(), req.handler.rfile, length)}


@route("GET", "/api/batches/([^/]+)/status")
def batch_status(req):
    return batches.batch_status(batch_name(req))


@route("GET", "/api/batches/([^/]+)/cards")
def batch_cards(req):
    return batches.batch_cards(batch_name(req))


@route("GET", "/api/batches/([^/]+)/suggest")
def suggest(req):
    """Sets the batch's cards suggest you own."""
    name = batch_name(req)
    with reading() as con:
        row = con.execute("SELECT imported_at FROM batches WHERE slug = ?", (slug(name),)).fetchone()
        if not (row and row["imported_at"]):
            raise Conflict("not processed yet")
        return suggest_sets.suggest(con, slug(name))


@route("POST", "/api/batches/([^/]+)/(process|hints)")
def process(req):
    """{side, hints}: save them; process: and start reading (no hints: the ones saved)."""
    name, body = req.part(1), req.body
    with LOCK:
        if req.part(2) == "hints":
            return {"ok": True, "hints": ai.save_hints(name, body.get("side", ""), body.get("hints") or {})}
        batches.start_batch(name, body.get("side", ""), body.get("hints"))
    return {"ok": True}


@route("POST", "/api/batches/([^/]+)/pocket-cards")
def pocket_cards(req):
    """{"cards": n}: how many cards each pocket of the batch holds, 1 to 4, before or after it's read. Once read: its
    cards and corrections too, as /cards gives them."""
    name = batch_name(req)
    with LOCK:
        out, changed = batches.set_pocket_cards(name, req.body.get("cards"))
        done = rebuilt(changed)
    return {"ok": True, **out, **(batches.batch_cards(name) if out["processed"] else {"name": name}), **done}


@route("POST", "/api/batches/([^/]+)/delete")
def delete(req):
    body = req.body
    with LOCK:
        changed = batches.delete_batch(req.part(1), bool(body.get("keep_cards")))
        return {"ok": True, **rebuilt(changed)}


@route("POST", "/api/batches/([^/]+)/corrections")
def corrections(req):
    name, body = req.part(1), req.body
    with LOCK:
        with writing() as con:
            n = batches.write_corrections(con, name, body.get("changes") or {}, body.get("note"), body.get("keep") or ())
        if n:
            collection.rebuild()
    return {"ok": True, "titles": n, **batches.batch_cards(name), "state": collection.state()}


# the Review screen

@route("GET", "/api/batches/([^/]+)/photos")
def batch_photos(req):
    return review.batch_photos(batch_name(req))


@route("GET", "/api/batches/([^/]+)/photo/([^/]+)\\.jpg")
def photo(req):
    """A photo as read (upright); ?w= shrunk to that width at least, ?t= turned that many degrees."""
    w, t = int(req.query("w", "0")), int(req.query("t", "0"))
    req.handler.send_photo(review.photo_file(req.part(1), req.part(2), w, t))
    return SENT


@route("POST", "/api/batches/([^/]+)/pockets")
def pocket(req):
    """One pocket's fix: {photo, pos, title, printing, note}, or {photo, pos, revert: true}; and/or {photo, pos,
    cards}: the copies it holds, 1 to 4, or null for the batch's cards per pocket. Answers the pocket as it is now and
    the batch's corrections (a change to its cards can mark one to check)."""
    name, body = req.part(1), req.body
    with LOCK:
        with writing() as con:
            changed = review.write_pocket(con, name, body)
        done = rebuilt(changed)
    now = review.batch_photos(name)
    one = next(x for ph in now["photos"] if ph["photo"] == body.get("photo")
               for x in ph["pockets"] if x["pos"] == body.get("pos"))
    return {"ok": True, "pocket": one, "corrections": now["corrections"], **done}


@route("POST", "/api/batches/([^/]+)/grid")
def grid(req):
    """{photo, frame, read, turn}: a photo's grid moved by hand (frame null: the automatic one again), or turned."""
    body = req.body
    with LOCK:
        changed = review.move_grid(req.part(1), body)
        return {"ok": True, "reading": bool(body.get("read") or body.get("turn")), **rebuilt(changed)}
