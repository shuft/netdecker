"""Photo batches: the list, uploading a zip of photos, reading a batch (run-binder.sh as a background job, then its
result imported), deleting one, its cards per pocket, and the title corrections made to what a batch's photos showed.
"""
import json, os, re, shutil, subprocess, tempfile, threading, time, zipfile
from pathlib import Path

import db, nrdb, ocr, paths, validate
from paths import slug
from web.ai import merged_settings, packs_in_order, pending_hints, save_hints, saved_settings
from web.collection import rebuild
from web.common import (AGAIN, BUSY, IMAGE_EXT, JOBS, LOCK, NAME_OK, photo_count, processed_batch, reading,
                        running_batch, writing)


MAX_UPLOAD = 4 * 1024**3          # 4 GB: a zip of photos
MAX_UNPACKED = 4 * 1024**3        # what a zip may unpack to (photos hardly compress), and in how many files
MAX_FILES = 3000


FLAGGED = "read_state = 'voted' AND flag != '' AND flag != ? AND fixed = 0"  # a counted pocket to check (? validate.SETTLED)


def batch_rows(con):
    """slug -> a batch's row, with cards (the copies its pockets hold: db.batch_copies; corrections not counted),
    titles, what its Review button counts (to_check: pick_set counts the counted cards whose set the reading missed,
    nrdb.set_unknown, unless flagged already), and its unchecked cards: pockets the reading couldn't settle (review, not
    fixed), not in the collection until checked, and the cards they'd hold at the batch's cards per pocket (such a
    pocket has no number of its own)."""
    out = {r["slug"]: {**r, "cards": 0, "titles": 0} for r in db.rows(con, "SELECT * FROM batches")}
    for r in db.batch_copies(con):
        out[r["batch"]]["cards"] += r["copies"]
        out[r["batch"]]["titles"] += 1
    for r in con.execute("SELECT batch, SUM(read_state = 'review' AND fixed = 0) AS review, SUM(fixed) AS fixed, "
                         f"SUM({FLAGGED}) AS flagged, "
                         "COUNT(*) AS pockets FROM pockets GROUP BY batch", (validate.SETTLED,)):
        if r["batch"] in out:
            out[r["batch"]].update(review=r["review"], fixed=r["fixed"], pockets=r["pockets"], flagged=r["flagged"])
    for r in con.execute("SELECT batch, COUNT(DISTINCT title) AS n FROM corrections WHERE review != '' GROUP BY batch"):
        if r["batch"] in out:
            out[r["batch"]]["fix_checks"] = r["n"]
    for r in db.rows(con, f"SELECT batch, title, printing FROM pockets WHERE {db.COUNTED} AND NOT ({FLAGGED})",
                     validate.SETTLED):   # counted cards whose set the reading missed (not flagged: those count already)
        if r["batch"] in out and nrdb.set_unknown(r["title"], r["printing"]):
            out[r["batch"]]["pick_set"] = out[r["batch"]].get("pick_set", 0) + 1
    for r in out.values():   # what the batch's Review button counts: pockets the app wasn't sure of, fixes to recheck,
        r["to_check"] = ((r.get("review") or 0) + (r.get("flagged") or 0) + (r.get("fix_checks") or 0)   # sets to pick
                         + (r.get("pick_set") or 0))
        r["unchecked"] = r.get("review") or 0
        r["unchecked_cards"] = r["unchecked"] * r["pocket_cards"]
    return out


def unchecked_total(listed):
    """Across the batches listed (batches(), or batch_rows' rows): the unchecked pockets, the cards they'd hold, and
    the batches with any, and their names."""
    names = sorted(b["name"] for b in listed if b["unchecked"])
    return {"unchecked": sum(b["unchecked"] for b in listed),
            "unchecked_cards": sum(b["unchecked_cards"] for b in listed),
            "unchecked_batches": len(names), "unchecked_names": names}


def unchecked_now():
    """unchecked_total from the database alone, for a page that needs no more of the batches list (the Decks page):
    only a read batch has pockets, so it's the list's total without counting photos or building the hints form."""
    with reading() as con:
        return unchecked_total(list(batch_rows(con).values()))


def batches():
    with reading() as con:
        known = batch_rows(con)
    out = []
    for d in sorted(paths.PHOTOS.iterdir()) if paths.PHOTOS.is_dir() else []:
        if not d.is_dir() or d.name.startswith("."):
            continue
        r = known.pop(slug(d.name), None)
        side, hints = pending_hints(d.name, r or {})
        out.append({"name": d.name, "photos": photo_count(d), "side": side, "hints": hints,
                    "pocket_cards": r["pocket_cards"] if r else pending_pocket_cards(paths.work(d.name)),
                    "cards": r["cards"] if r else 0, "titles": r["titles"] if r else 0,
                    "added": time.strftime("%Y-%m-%d", time.localtime(d.stat().st_mtime)),
                    "processed": bool(r and r["imported_at"]), "running": d.name in BUSY,
                    "review": (r or {}).get("review"), "fixed": (r or {}).get("fixed"),
                    "to_check": (r or {}).get("to_check", 0), "unchecked": (r or {}).get("unchecked", 0),
                    "unchecked_cards": (r or {}).get("unchecked_cards", 0)})
    # batches whose photos were deleted but whose cards were kept
    for r in known.values():
        if r["imported_at"]:
            out.append({"name": r["name"], "photos": 0, "cards_only": True, "side": r["side"],
                        "hints": json.loads(r["hints"] or "{}"), "pocket_cards": r["pocket_cards"],
                        "cards": r["cards"], "titles": r["titles"], "added": r["photos_removed"] or "",
                        "processed": True, "running": r["name"] in BUSY, "review": r.get("review"), "fixed": r.get("fixed"),
                        "to_check": r.get("to_check", 0), "unchecked": r["unchecked"],
                        "unchecked_cards": r["unchecked_cards"]})
    return out


IMPORTED = re.compile(r"imported \d+ cards \((\d+) titles\) into the collection; decks rebuilt")  # process.log's last line


def shown_log(line):
    """A process.log line as the page shows it: the import's own line in short ("Imported 9 cards", the distinct
    cards); any other line as it is. The file keeps the full line."""
    m = IMPORTED.fullmatch(line)
    return f"Imported {m[1]} card{'' if m[1] == '1' else 's'}" if m else line


def batch_status(name):
    work = paths.work(name)
    reads = {r: len(list((work / r).glob("*.json"))) if (work / r).is_dir() else 0 for r in paths.READS}
    job = JOBS.get(name)
    log = (work / "process.log").read_text(errors="replace").splitlines()[-6:] if (work / "process.log").exists() else []
    with reading() as con:
        r = con.execute("SELECT imported_at FROM batches WHERE slug = ?", (slug(name),)).fetchone()
    return {"name": name, "photos": photo_count(paths.PHOTOS / name), "reads": reads,
            "running": name in BUSY, "exit": job.poll() if job and name not in BUSY else None,
            "processed": bool(r and r["imported_at"]), "log": [shown_log(x) for x in log]}


def start_batch(name, side="", hints=None):
    """Read a batch's photos with the saved settings and its side and hints (hints None: the ones saved for it)."""
    if not (paths.PHOTOS / name).is_dir() or not NAME_OK.match(name):
        raise ValueError(f"no photo folder named {name!r}")
    other = running_batch()
    if other:
        raise ValueError(f"Already processing {other}: one batch at a time")
    with reading() as con:
        _, s, template = merged_settings(saved_settings(con), {})
    if hints is None:  # the ones saved, less any faction of the other side (the side may have just changed)
        hints = pending_hints(name)[1]
        if side and hints.get("factions"):
            hints["factions"] = [c for c in hints["factions"] if ocr.FACTIONS.get(c, ("", side))[1] == side]
    hints = save_hints(name, side, hints)
    work = paths.work(name)
    prompt = ocr.render(template, ocr.hint_values(side, hints, dict(packs_in_order())))
    (work / "prompt.txt").write_text(prompt)  # as sent: ocr.py compares it with what earlier reads were made with
    (work / "ocr-settings.json").write_text(json.dumps(
        {**{k: v for k, v in s.items() if k != "api_key"}, "side": side, "hints": hints,
         "started": time.strftime("%Y-%m-%d %H:%M:%S")}, indent=1) + "\n")
    start_job(name, [side] if side else [], {**ocr.to_env(s), "OCR_PROMPT_FILE": str(work / "prompt.txt")})


def start_job(name, args, env, first_line=""):
    """Run run-binder.sh on a batch in the background, its output in runs/<slug>/process.log; when it ends well,
    finish_batch imports the result. The batch is BUSY until then."""
    work = paths.work(name)
    with open(work / "process.log", "w") as log:  # the job writes to its own copy of the file
        if first_line:
            log.write(first_line + "\n")
            log.flush()
        BUSY.add(name)
        JOBS[name] = subprocess.Popen(["bash", str(paths.CODE / "run-binder.sh"), name, *args], cwd=paths.CODE, stdout=log,
                                      stderr=subprocess.STDOUT, env={**os.environ, **paths.env(), **env})
    threading.Thread(target=finish_batch, args=(name, JOBS[name], work), daemon=True).start()


def finish_batch(name, job, work):
    """When the OCR run ends well, its result becomes the batch's cards in the database; decks are rebuilt."""
    try:
        if job.wait() != 0:
            return
        with LOCK:
            with writing() as con:
                _, titles = db.import_batch(con, slug(name), name)
                cards = sum(r["copies"] for r in db.batch_copies(con, slug(name)))
            rebuild()
        with open(work / "process.log", "a") as fh:
            fh.write(f"imported {cards} cards ({titles} titles) into the collection; decks rebuilt\n")
    except Exception as e:  # noqa: BLE001
        with open(work / "process.log", "a") as fh:
            fh.write(f"import failed: {e}\n")
        job.returncode = job.returncode or 1  # show the batch as failed
    finally:
        BUSY.discard(name)
        AGAIN.pop(name, None)


def read_again(name, s, photo, whole):
    """Read one photo again as a batch job, then vote and import, as processing does. whole: from the start (it was
    turned): its three reads, then each card on its own. Otherwise just each card on its own (its grid moved)."""
    work = paths.RUNS / s
    with reading() as con:
        _, st, _ = merged_settings(saved_settings(con), {})
    env = {**ocr.to_env(st), ("READ_AGAIN" if whole else "CLOSEUPS_FOR"): photo}
    if whole and (work / "prompt.txt").is_file():
        env["OCR_PROMPT_FILE"] = str(work / "prompt.txt")  # as the batch was read, with its side and hints
    AGAIN[name] = {"photo": photo, "whole": whole}
    start_job(name, [], env, f"reading {photo} again from the start, after it was turned" if whole
              else f"reading the cards on {photo} on their own again, after its grid was moved")


def delete_batch(name, keep_cards):
    """Delete a batch's photos and OCR files for good. keep_cards: its cards stay in the collection
    (as a batch with no photos); otherwise they and its corrections go too. Returns: rebuild needed."""
    s = slug(name)
    photos, work = paths.PHOTOS / name, paths.RUNS / s
    with reading() as con:
        row = con.execute("SELECT * FROM batches WHERE slug = ?", (s,)).fetchone()
    processed = bool(row and row["imported_at"])
    if not NAME_OK.match(name) or not (photos.is_dir() or row):
        raise ValueError(f"no photo batch named {name!r}")
    if name in BUSY:
        raise ValueError(f"{name!r} is being processed; wait for it to finish")
    if row:
        with writing() as con:
            if keep_cards and processed:
                con.execute("UPDATE batches SET photos_removed = ? WHERE slug = ?", (time.strftime("%Y-%m-%d"), s))
                db.log(con, "remove-photos", batch=s, name=name)
            else:
                db.log(con, "delete-batch", batch=s, name=name, row=dict(row),
                       cards=db.rows(con, "SELECT title, pockets, check_note FROM batch_cards WHERE batch = ?", s),
                       corrections=db.rows(con, "SELECT title, change, note FROM corrections WHERE batch = ?", s),
                       fixed_pockets=db.rows(con, "SELECT photo, pos, read_title, title, printing, note, cards "
                                                  "FROM pockets WHERE batch = ? AND (fixed = 1 OR cards IS NOT NULL)", s))
                con.execute("DELETE FROM batches WHERE slug = ?", (s,))  # cascades to its cards and corrections
    if photos.is_dir():
        shutil.rmtree(photos)
    if work.is_dir():
        shutil.rmtree(work)  # OCR working files; kept cards live in the database
    JOBS.pop(name, None)
    return processed and not keep_cards


def batch_cards(name):
    """What a batch's photos showed and the corrections made to it, per title: read, the copies its pockets hold
    (db.batch_copies: each pocket's own number of cards, else the batch's cards per pocket), and change, the copies
    added or taken off by hand."""
    lat = nrdb.latest()
    with reading() as con:
        s = processed_batch(con, name)
        per = con.execute("SELECT pocket_cards FROM batches WHERE slug = ?", (s,)).fetchone()[0]
        read = {r["title"]: r for r in db.batch_copies(con, s)}
        fixes = db.rows(con, "SELECT title, change, note, review FROM corrections WHERE batch = ? ORDER BY id", s)
    out = {t: {"title": t, "read": r["copies"], "pockets": r["pockets"], "change": 0, "notes": [],
               "check": r["check_note"], "review": ""} for t, r in read.items()}
    for f in fixes:
        r = out.setdefault(f["title"], {"title": f["title"], "read": 0, "pockets": 0, "change": 0, "notes": [],
                                        "check": "", "review": ""})
        r["change"] += f["change"]
        r["review"] = f["review"] or r["review"]
        if f["note"]:
            r["notes"].append(f["note"])
    for t, r in out.items():
        c = lat.get(t, {})
        r.update(side=c.get("side_code", ""), faction=c.get("faction_code", ""), type=c.get("type_code", ""))
    return {"name": name, "pocket_cards": per, "cards": sorted(out.values(), key=lambda r: r["title"])}


def write_corrections(con, name, changes, note, keep=()):
    """changes: {title: net change in copies wanted} (not multiplied by cards per pocket). A title whose net changes
    gets a row with the difference; one back at 0 loses its rows (the photos' reading stands). keep: titles whose fix
    stays as it is, checked after a new reading (their review notes go). Returns the number of titles changed."""
    s = processed_batch(con, name)
    titles = set(nrdb.latest())
    note = (note or "").strip()[:200] or "user (corrections screen)"
    read = {r["title"]: r["copies"] for r in db.batch_copies(con, s)}
    before = db.rows(con, "SELECT id, title, change, note FROM corrections WHERE batch = ? ORDER BY id", s)
    net = {}
    for r in before:
        net[r["title"]] = net.get(r["title"], 0) + r["change"]
    done = 0
    for t, n in sorted(changes.items()):
        if t not in titles:
            raise ValueError(f"no card called {t!r}")
        n = int(n)
        if not -99 <= n <= 99 or read.get(t, 0) + n < 0:
            raise ValueError(f"{t}: {read.get(t, 0)} recognised on the photos, so the change must be "
                             f"{-read.get(t, 0)} to 99")
        if n == net.get(t, 0):
            continue
        con.execute("UPDATE corrections SET review = '' WHERE batch = ? AND title = ?", (s, t))
        if n == 0:
            con.execute("DELETE FROM corrections WHERE batch = ? AND title = ?", (s, t))
        else:
            con.execute("INSERT INTO corrections (batch, title, change, note) VALUES (?, ?, ?, ?)",
                        (s, t, n - net.get(t, 0), note))
        done += 1
    kept = [t for t in keep if t in net and con.execute(
        "SELECT 1 FROM corrections WHERE batch = ? AND title = ? AND review != ''", (s, t)).fetchone()]
    for t in kept:
        con.execute("UPDATE corrections SET review = '' WHERE batch = ? AND title = ?", (s, t))
    if done or kept:
        db.log(con, "corrections", batch=s, name=name, before=before,
               after=db.rows(con, "SELECT id, title, change, note FROM corrections WHERE batch = ? ORDER BY id", s),
               **({"kept_after_check": kept} if kept else {}))
    return done  # only count changes need the decks rebuilt


def pending_pocket_cards(work):
    """A batch's cards per pocket kept for its first import, for showing: a file that's bad counts as 1 (the import
    itself refuses it, and setting the number again writes it anew)."""
    try:
        return db.pending_pocket_cards(work)
    except ValueError:
        return 1


def set_pocket_cards(name, cards):
    """Set how many cards each counted pocket of a batch holds (1 to 4), at any time. Before its first reading it's
    kept in runs/<slug>/pocket-cards.txt for the import; once read, in the database (the file kept in step while the
    work folder is there), also after its photos were removed. Pockets with a number of their own keep it. A lower
    number is refused while a correction would then take off more copies than the photos show. A change marks the batch's corrections that add copies for
    review, and is logged. Returns ({pocket_cards, was, processed, corrections_to_review}, whether the collection
    changed)."""
    if type(cards) is not int or cards not in db.POCKET_CARDS:
        raise ValueError("copies in each pocket: a whole number from 1 to 4")
    s = slug(name)
    photos, work = paths.PHOTOS / name, paths.RUNS / s
    with reading() as con:
        row = con.execute("SELECT imported_at, pocket_cards FROM batches WHERE slug = ?", (s,)).fetchone()
    if not NAME_OK.match(name) or not (photos.is_dir() or row):
        raise ValueError(f"no photo batch named {name!r}")
    if name in BUSY:
        raise ValueError(f"{name} is being processed: wait for it to finish")
    keep = lambda: (work / db.POCKET_CARDS_FILE).write_text(f"{cards}\n")  # noqa: E731  (a bad file too)
    if not row:  # not read yet: for its first import
        was = pending_pocket_cards(work)
        work.mkdir(parents=True, exist_ok=True)
        if cards == was:
            keep()
        else:
            with writing() as con:
                db.log(con, "pocket-cards", batch=s, name=name, before=was, after=cards, kept_for="its first reading")
                keep()
        return {"pocket_cards": cards, "was": was, "processed": False, "corrections_to_review": []}, False
    was, flagged = row["pocket_cards"], []
    if cards == was:
        if work.is_dir():
            keep()
    else:
        with writing() as con:
            shown = {r["title"]: db.copies_at(r, cards) for r in db.batch_copies(con, s)}
            short = [(r["title"], r["net"], shown.get(r["title"], 0)) for r in con.execute(
                "SELECT title, SUM(change) AS net FROM corrections WHERE batch = ? GROUP BY title ORDER BY title", (s,))
                if r["net"] + shown.get(r["title"], 0) < 0]
            if short:
                raise ValueError("; ".join(f"{t}'s change of {net:+d} would take off more copies than the photos show "
                                           f"at {cards} per pocket ({shown})" for t, net, shown in short)
                                 + ". Change those corrections first.")
            con.execute("UPDATE batches SET pocket_cards = ? WHERE slug = ?", (cards, s))
            flagged = db.flag_for_pocket_cards(con, s, was, cards)
            db.log(con, "pocket-cards", batch=s, name=name, before=was, after=cards,
                   **({"corrections_to_review": flagged} if flagged else {}))
            if work.is_dir():
                keep()
    return ({"pocket_cards": cards, "was": was, "processed": bool(row["imported_at"]),
             "corrections_to_review": flagged}, cards != was)


def save_upload(name, rfile, length):
    """Stream a zip to a temp file, then extract only image files, flattened, into Photos/<name>/."""
    if not NAME_OK.match(name):
        raise ValueError("folder name: letters, numbers, spaces, - and _ only")
    dest = paths.PHOTOS / name
    if dest.exists():
        raise ValueError(f"Photos/{name} already exists; pick another name")
    with reading() as con:
        if con.execute("SELECT 1 FROM batches WHERE slug = ?", (slug(name),)).fetchone():
            raise ValueError(f"a batch called {name!r} already exists (its photos were removed); pick another name")
    if not 0 < length <= MAX_UPLOAD:
        raise ValueError("zip is empty or larger than 4 GB")
    (paths.RUNS).mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=paths.RUNS) as tmp:
        zpath = Path(tmp) / "upload.zip"
        with open(zpath, "wb") as fh:
            left = length
            while left:
                chunk = rfile.read(min(left, 1 << 20))
                if not chunk:
                    raise ValueError("upload interrupted")
                fh.write(chunk); left -= len(chunk)
        if not zipfile.is_zipfile(zpath):
            raise ValueError("that file isn't a zip")
        with zipfile.ZipFile(zpath) as z:
            infos = z.infolist()
        if len(infos) > MAX_FILES or sum(i.file_size for i in infos) > MAX_UNPACKED:
            raise ValueError(f"that zip is too big: {MAX_FILES:,} files and 4 GB unpacked at most")
        dest.mkdir(parents=True)
        kept, skipped = 0, 0
        with zipfile.ZipFile(zpath) as z:
            for info in z.infolist():
                base = Path(info.filename.replace("\\", "/")).name  # drop any path: nothing lands outside dest
                if info.is_dir() or "__MACOSX" in info.filename or not base or base.startswith(".") \
                        or Path(base).suffix.lower() not in IMAGE_EXT:
                    skipped += not info.is_dir()
                    continue
                target = dest / base
                n = 1
                while target.exists():  # same filename in two zip folders: keep both
                    target = dest / f"{Path(base).stem}-{n}{Path(base).suffix}"; n += 1
                with z.open(info) as src, open(target, "wb") as out:
                    shutil.copyfileobj(src, out)
                kept += 1
        if not kept:
            dest.rmdir()
            raise ValueError("no photos (HEIC/JPG/PNG) found in the zip")
    return {"name": name, "photos": kept, "skipped": skipped}
