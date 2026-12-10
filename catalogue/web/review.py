"""The Review screen: a read batch's photos with their grids and pockets; a grid moved by hand or a photo turned (and
read again); what one pocket holds, fixed by hand; and the photos themselves, shrunk for the page.
"""
import json, os, subprocess, sys

import db, nrdb, paths
from web.batches import read_again
from web.common import AGAIN, BUSY, NAME_OK, PHOTO_OK, NotFound, processed_batch, reading, running_batch, writing


THUMBS = (160, 480, 1200)  # the widths a photo is shrunk to, on demand (runs/<slug>/thumb/<width>/)
PRINTINGS = {}


def printings_of(title):
    """A title's printings, oldest first: [{code, pack, number, year, illustrator}]."""
    cache = PRINTINGS.get("index")
    if not cache or cache[0] is not nrdb.cards():
        packs = {p["code"]: p for p in nrdb.packs()}
        idx = {}
        for c in nrdb.cards():
            p = packs.get(c["pack_code"], {})
            idx.setdefault(c["title"], []).append({
                "code": c["code"], "pack": p.get("name", c["pack_code"]), "number": c.get("position"),
                "year": (p.get("date_release") or "")[:4], "illustrator": c.get("illustrator") or ""})
        for v in idx.values():
            v.sort(key=lambda x: (x["year"] or "9999", x["code"]))
        cache = PRINTINGS["index"] = (nrdb.cards(), idx)
    return cache[1].get(title, [])


def batch_photos(name):
    """A read batch's photos, each with its grid and its pockets (the reading, and any hand fix), the printings of
    every title they mention, the batch's title corrections (the Cards tab), which count on top, and its cards per
    pocket. A pocket's cards: its own number of cards, or None when it holds the batch's number; pick_set: a counted
    card whose set the reading missed (nrdb.set_unknown), to pick on the Review screen."""
    with reading() as con:
        s = processed_batch(con, name)
        per = con.execute("SELECT pocket_cards FROM batches WHERE slug = ?", (s,)).fetchone()[0]
        photos = db.rows(con, "SELECT photo, rows, cols, how, frame FROM batch_photos WHERE batch = ?", s)
        rows = db.rows(con, "SELECT * FROM pockets WHERE batch = ?", s)
        fixes = {r["title"]: {"change": r["n"], "review": r["review"] or ""} for r in con.execute(
            "SELECT title, SUM(change) AS n, MAX(review) AS review FROM corrections WHERE batch = ? GROUP BY title",
            (s,)) if r["n"]}
    by, titles = {}, set()
    for r in rows:
        reads = json.loads(r["reads"] or "[]")
        state = "fixed" if r["fixed"] else r["read_state"]
        counted = bool(r["title"]) and (bool(r["fixed"]) or r["read_state"] == "voted")
        by.setdefault(r["photo"], []).append({
            "pos": r["pos"], "box": json.loads(r["box"]) if r["box"] else None, "state": state,
            "title": r["title"], "printing": r["printing"], "flag": r["flag"], "note": r["note"], "reads": reads,
            "read_state": r["read_state"], "read_title": r["read_title"], "read_printing": r["read_printing"],
            "cards": r["cards"], "counted": counted, "pick_set": counted and nrdb.set_unknown(r["title"], r["printing"])})
        titles |= {r["title"], r["read_title"]} | {x.get("title") or "" for x in reads}
    jpeg = paths.RUNS / s / "jpeg"
    out = []
    for ph in sorted(photos, key=lambda r: r["photo"]):
        ps = sorted(by.get(ph["photo"], []), key=lambda x: paths.pos_order(x["pos"]))
        frame = json.loads(ph["frame"]) if ph["frame"] else None
        f = jpeg / f"{ph['photo']}.jpg"
        out.append({**ph, "frame": frame, "grid": frame or frame_of(ps), "image": f.exists(),
                    "v": f.stat().st_mtime_ns // 1_000_000 if f.exists() else 0, "pockets": ps,
                    "review": sum(1 for x in ps if x["state"] == "review")})
    return {"name": name, "photos": out, "corrections": fixes, "pocket_cards": per, "reading": AGAIN.get(name) if name in BUSY else None,
            "printings": {t: printings_of(t) for t in sorted(titles - {""})}}


def frame_of(pockets):
    """The grid the Review screen's editor starts from when none was drawn by hand: each page's outer corners, rows
    and columns, from its pockets' boxes (L- and R- pockets: two pages). None when no pocket has a box."""
    pages = {}
    for k in pockets:
        m, b = paths.POS.match(k["pos"]), k["box"]
        if not m or not b:
            continue
        pg = pages.setdefault(m[1] or "", [1.0, 1.0, 0.0, 0.0, 0, 0])
        pages[m[1] or ""] = [min(pg[0], b[0]), min(pg[1], b[1]), max(pg[2], b[2]), max(pg[3], b[3]),
                             max(pg[4], int(m[2])), max(pg[5], int(m[3]))]
    fit = lambda v: round(min(1.0, max(0.0, v)), 4)  # noqa: E731  (a guessed grid can run off the photo)
    return {"pages": [{"corners": [[fit(x1), fit(y1)], [fit(x2), fit(y1)], [fit(x2), fit(y2)], [fit(x1), fit(y2)]],
                       "rows": min(3, r), "cols": min(3, c)}
                      for _, (x1, y1, x2, y2, r, c) in sorted(pages.items())]} if pages else None


def check_frame(frame):
    """A grid from the editor, checked: one page or two, each with four corners (fractions of the photo, top left
    first, clockwise; up to half the photo beyond its edges, for a row the photo cuts off) and 1 to 3 rows and
    columns."""
    if not isinstance(frame, dict) or not isinstance(frame.get("pages"), list) or not 1 <= len(frame["pages"]) <= 2:
        raise ValueError("a grid has one page or two")
    pages = []
    for pg in frame["pages"]:
        try:
            corners = [[min(1.5, max(-0.5, float(v))) for v in c] for c in pg["corners"]]
            rows, cols = int(pg["rows"]), int(pg["cols"])
        except (KeyError, TypeError, ValueError):
            raise ValueError("each page needs four corners, and its rows and columns") from None
        if len(corners) != 4 or any(len(c) != 2 for c in corners) or not (1 <= rows <= 3 and 1 <= cols <= 3):
            raise ValueError("each page needs four corners, and 1 to 3 rows and columns")
        area = abs(sum(corners[i][0] * corners[i - 3][1] - corners[i - 3][0] * corners[i][1] for i in range(4))) / 2
        if area < 0.01:
            raise ValueError("a page is too small: drag its corners onto the cards")
        pages.append({"corners": [[round(x, 4), round(y, 4)] for x, y in corners], "rows": rows, "cols": cols})
    return {"pages": pages}


def run_step(args):
    """Run one of the pipeline's scripts on a batch; its last lines become the error if it fails."""
    r = subprocess.run([sys.executable, "-I", *args], cwd=paths.CODE, capture_output=True, text=True,
                       env={**os.environ, **paths.env()})
    if r.returncode:
        raise ValueError(f"{args[0]} failed: " + " ".join((r.stderr or r.stdout).strip().splitlines()[-3:]))
    return r.stdout


def place_again(name, s):
    """Vote a batch's stored reads again (its grid changed) and import the result. True when the copies it shows
    changed (the same pockets in other places can drop a pocket's own number of cards)."""
    work = paths.RUNS / s
    crops = ["--crops", str(work / "crop" / "read")] if (work / "crop" / "read").is_dir() else []
    run_step(["validate.py", str(work / s), *crops, *(str(work / r) for r in paths.READS)])
    with writing() as con:
        count = lambda: {r["title"]: r["copies"] for r in db.batch_copies(con, s)}  # noqa: E731
        before = count()
        db.import_batch(con, s, name)
        return count() != before


def move_grid(name, body):
    """A photo's grid as drawn on the Review screen: {photo, frame (null: back to the automatic one), read, turn}.
    Saves it, finds the photo's pockets from it, and places the batch's cards again from its stored reads. read: then
    reads that photo's cards on their own again, as a batch job. turn (90, 180 or 270 degrees clockwise): the photo
    is turned first (turn_jpeg), the frame is drawn on the turned photo, and the photo is read again from the start.
    True when the counts changed (decks need rebuilding)."""
    photo, read, turn = str(body.get("photo") or ""), bool(body.get("read")), body.get("turn") or 0
    if turn and (type(turn) is not int or turn not in (90, 180, 270)):
        raise ValueError("a photo turns by 90, 180 or 270 degrees")
    s, had = one_photo(name, photo, read or bool(turn), "this photo was deleted, so it can't be turned" if turn
                       else "this photo was deleted, so its grid can't be moved")
    frame = check_frame(body["frame"]) if body.get("frame") else None
    if turn:
        turn_jpeg(name, s, photo, turn)
        if frame or had["frame"]:  # a grid drawn before was on the photo as it was: the page sends it turned
            set_frame(name, s, photo, frame, had)
        read_again(name, s, photo, whole=True)
        return False
    set_frame(name, s, photo, frame, had)
    run_step(["pockets.py", str(paths.RUNS / s), "--photo", photo])
    changed = place_again(name, s)
    if read:
        read_again(name, s, photo, whole=False)
    return changed


def one_photo(name, photo, read, gone):
    """Checks before changing one photo of a read batch: (slug, its batch_photos row). read: a reading will start.
    gone: the error when its JPEG was deleted."""
    with reading() as con:
        s = processed_batch(con, name)
        had = con.execute("SELECT frame FROM batch_photos WHERE batch = ? AND photo = ?", (s, photo)).fetchone()
    if had is None or not PHOTO_OK.match(photo):
        raise ValueError(f"no photo {photo!r} in {name}")
    if not (paths.RUNS / s / "jpeg" / f"{photo}.jpg").is_file():
        raise ValueError(gone)
    if name in BUSY:
        raise ValueError(f"{name} is being read: wait for it to finish")
    if read and running_batch():
        raise ValueError(f"already reading {running_batch()!r}; one batch at a time")
    return s, had


def set_frame(name, s, photo, frame, had):
    """Save a photo's grid drawn by hand (None: none), in the database and in frames.json for pockets.py."""
    with writing() as con:
        con.execute("UPDATE batch_photos SET frame = ? WHERE batch = ? AND photo = ?",
                    (json.dumps(frame, sort_keys=True) if frame else "", s, photo))
        db.log(con, "grid", batch=s, name=name, photo=photo, after=frame,
               before=json.loads(had["frame"]) if had["frame"] else None)
        frames = {r["photo"]: json.loads(r["frame"]) for r in con.execute(
            "SELECT photo, frame FROM batch_photos WHERE batch = ? AND frame != ''", (s,))}
    (paths.RUNS / s / "frames.json").write_text(json.dumps(frames, indent=1, sort_keys=True) + "\n")


def turn_jpeg(name, s, photo, turn):
    """Turn a photo the reading had sideways or upside down, turn degrees clockwise. The batch's JPEG is turned, and
    the turn is added to rotations.txt as "manual": reorient.py leaves it alone, and run-binder.sh turns the photo the
    same way if it converts it again. Its old reads and close-ups go: it has to be read again from the start."""
    work = paths.RUNS / s
    run_step(["imgtool.py", "rotate", str(turn), str(work / "jpeg" / f"{photo}.jpg")])
    rot = work / "rotations.txt"
    lines = rot.read_text().splitlines() if rot.exists() else []
    was = next((int(f[1]) for f in (ln.split() for ln in reversed(lines))
                if len(f) >= 3 and f[0] == photo and f[2] != "reverted"), 0)  # as run-binder.sh reads it
    rot.write_text("\n".join(lines + [f"{photo} {(was + turn) % 360} manual"]) + "\n")
    for run in paths.READS + paths.OLD_READS:
        for ext in ("json", "bad", "err"):
            (work / run / f"{photo}.{ext}").unlink(missing_ok=True)
    for folder in ("crop/jpeg", "crop/read"):
        for f in (work / folder).glob(f"{photo}.*") if (work / folder).is_dir() else []:
            f.unlink()
    with writing() as con:
        db.log(con, "turn", batch=s, name=name, photo=photo, turn=turn, total=(was + turn) % 360)


def photo_file(name, photo, width=None, turn=0):
    """A batch photo's JPEG as read (upright), or a copy shrunk to the nearest of THUMBS at least width wide. turn
    (with a width): the copy turned that many degrees clockwise, as the Review screen shows a turn before it's saved."""
    if not NAME_OK.match(name) or not PHOTO_OK.match(photo) or ".." in photo or turn not in (0, 90, 180, 270):
        raise ValueError("bad photo name")
    src = paths.work(name) / "jpeg" / f"{photo}.jpg"
    if not src.is_file():
        raise NotFound("no such photo")
    if not width:
        return src
    w = next((x for x in THUMBS if x >= width), THUMBS[-1])
    dst = paths.work(name) / "thumb" / (f"{w}-turned-{turn}" if turn else str(w)) / f"{photo}.jpg"
    if not dst.exists() or dst.stat().st_mtime < src.stat().st_mtime:
        from PIL import Image, ImageOps
        dst.parent.mkdir(parents=True, exist_ok=True)
        with Image.open(src) as im:
            im = ImageOps.exif_transpose(im).convert("RGB")
            if turn:
                im = im.rotate(-turn, expand=True)  # PIL turns counter-clockwise
            im.thumbnail((w, w * 4), Image.LANCZOS)
            tmp = dst.with_name(dst.name + ".tmp")
            im.save(tmp, "JPEG", quality=82)
        os.replace(tmp, dst)
    return dst


def write_pocket(con, name, body):
    """Fix what one pocket holds: {photo, pos, title ("" for no card), printing, note}, or {photo, pos, revert: true}
    to go back to the reading; and/or {cards}: how many copies it holds (1 to 4), or null for the batch's cards per
    pocket. Cards alone leave what it holds as it is (not a hand fix); a fix keeps its cards while it still holds a
    counted card. The batch's counts follow. A change that takes copies from a title is refused while that title's
    correction would then take off more than the photos show; one that newly counts a pocket for a title marks that
    title's positive corrections to check, as a new reading showing more does. Returns True when the counts changed
    (decks need rebuilding)."""
    s = processed_batch(con, name)
    photo, pos = str(body.get("photo") or ""), str(body.get("pos") or "")
    row = con.execute("SELECT * FROM pockets WHERE batch = ? AND photo = ? AND pos = ?", (s, photo, pos)).fetchone()
    if not row:
        raise ValueError(f"no pocket {pos!r} on {photo!r}")
    keys = ("fixed", "title", "printing", "note", "cards")
    before = {k: row[k] for k in keys}
    new = dict(before)
    if "cards" in body:
        cards = body["cards"]
        if cards is not None and (type(cards) is not int or cards not in db.POCKET_CARDS):
            raise ValueError("cards in this pocket: a whole number from 1 to 4, or null for the batch's number")
        if name in BUSY:
            raise ValueError(f"{name!r} is being read; wait for it to finish")
    if body.get("revert"):
        new.update(fixed=0, title=row["read_title"] if row["read_state"] == "voted" else "",
                   printing=row["read_printing"], note="")
    elif {"title", "printing", "note"} & set(body) or "cards" not in body:
        title = " ".join(str(body.get("title") or "").split())
        if title and title not in nrdb.latest():
            raise ValueError(f"no card titled {title!r}")
        codes = [x["code"] for x in printings_of(title)] if title else []
        printing = str(body.get("printing") or "")
        if printing and printing not in codes:
            raise ValueError(f"{title} doesn't come in that set ({printing})" if title else "An empty pocket has no set")
        if not printing and len(codes) == 1:
            printing = codes[0]
        note = " ".join(str(body.get("note") or "").split())
        if len(note) > 200:
            raise ValueError("note: 200 characters at most")
        new.update(fixed=1, title=title, printing=printing, note=note)
    counted = lambda x: bool(x["title"]) and (bool(x["fixed"]) or row["read_state"] == "voted")  # noqa: E731
    if "cards" in body:
        if not counted(new):
            raise ValueError("This pocket's card is still to check: confirm it first, then set how many it holds."
                             if row["read_state"] == "review" and not new["fixed"] else
                             "There's no card in this pocket to count.")
        new["cards"] = body["cards"]
    elif not counted(new):
        new["cards"] = None  # no counted card: nothing for a number of its own to count
    if new == before:
        return False
    was, now_ = (row["title"] if counted(before) else ""), (new["title"] if counted(new) else "")
    per = con.execute("SELECT pocket_cards FROM batches WHERE slug = ?", (s,)).fetchone()[0]
    held = lambda x: x["cards"] or per  # noqa: E731  (the copies a counted pocket holds)
    recount = bool(was) and was == now_ and held(before) != held(new)  # the same card, a different number of copies
    moved = was != now_  # another card, or none: its copies leave one title (and join another)
    flagged = []
    if recount or (moved and was):
        net = con.execute("SELECT SUM(change) FROM corrections WHERE batch = ? AND title = ?", (s, was)).fetchone()[0]
        had = next((r["copies"] for r in db.batch_copies(con, s) if r["title"] == was), None)
        shown = max(0, (had or 0) - held(before) + (held(new) if recount else 0))
        if net and had is not None and net + shown < 0:  # counts out of step (no row): nothing to check against
            how = (f"with {held(new)} in this pocket" if recount else
                   f"once this pocket holds {now_}" if now_ else "once this pocket is empty")
            raise ValueError(f"{was}'s change of {net:+d} would take off more copies than the photos show {how} "
                             f"({shown}). Change that correction first.")
    if recount:
        flagged = db.flag_for_pocket(con, s, was, held(before), held(new))
    elif moved and now_:  # a pocket newly counted for a title adds its copies: as a new reading showing more does
        day, n = db.now()[:10], held(new)
        what = (f"{now_} in one pocket was confirmed on {day}, adding {n}." if not was and row["read_state"] == "review"
                else f"One pocket was changed to {now_} on {day}, adding {n}.")
        flagged = db.mark_positive(con, s, [now_], what, True)
    con.execute("UPDATE pockets SET fixed = ?, title = ?, printing = ?, note = ?, cards = ?, updated_at = ? "
                "WHERE batch = ? AND photo = ? AND pos = ?",
                (new["fixed"], new["title"], new["printing"], new["note"], new["cards"], db.now(), s, photo, pos))
    if was != now_:
        db.count_pockets(con, s)
    db.log(con, "pocket", batch=s, name=name, photo=photo, pos=pos, before=before, after=new,
           counts={"less": was, "more": now_} if was != now_ else {},
           **({"corrections_to_review": flagged} if flagged else {}))
    return was != now_ or recount
