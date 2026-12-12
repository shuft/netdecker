#!/usr/bin/env python3
"""Netdecker's collection database: everything you own or decided, in one SQLite file.

Usage:
  db.py create                create an empty database, if there isn't one (the server also does, on first use)
  db.py import-batch <slug>   load runs/<slug>/<slug>-pockets.json (an OCR run's output) as that batch's pockets and
                              cards
  db.py report                pockets, titles and cards owned
  db.py snapshot              write the backup snapshot now
  db.py export <dir>          write every table as CSV, for reading or diffing

Where: paths.DB ($NETDECKER_DB, else catalogue/netdecker.db). The container sets /data/collection/netdecker.db.

In the database (the state you own):
  products     sets and pre-built decks manually added, for sets that aren't in a binder: code, kind, count, name,
               evidence. Their copies add to the photos' (pool.py)
  batches      photo batches: slug (runs/<slug>), name (Photos/<name>), side, the hints its prompt was filled in with
               (factions, sets, note: see ocr.py), when read (imported_at: the last import, a photo read again
               included), when its photos were first read (photos_at: its first import, which reading them again
               keeps; '' for a batch read before schema 8 whose import the change log doesn't have), when photos were removed, and cards per pocket (pocket_cards, 1 to 4): how many copies each
               counted pocket holds, the front card and any behind it
  batch_photos each batch photo's grid of pockets (from pockets.py), and its frame if moved by hand
  pockets      what each pocket holds: per batch, photo and place (r1c1), what the reading decided (read_*), what
               each read said, and what it holds now (title, printing): the reading's, or a hand fix (fixed = 1),
               which a new reading keeps. cards: how many copies the pocket holds when that differs from its batch's
               cards per pocket (1 to 4; NULL: the batch's number), which a new reading keeps while the pocket still
               holds the same title
  batch_cards  what each batch's photos showed: pockets per title, counted from its pockets (a voted or fixed
               pocket with a title). Copies are each counted pocket's cards: its own number, else the batch's cards
               per pocket (batch_copies)
  corrections  hand fixes to a batch's reading: signed change in copies per title (not multiplied by cards per
               pocket). review: set when the batch was read again and its photos now show more (or, for a negative
               fix, fewer) of that title, or when its cards per pocket or one of that title's pockets' cards changed
               (a positive fix), so the fix may count them twice; cleared when the fix is changed or kept
  singles      copies manually added (random buys) or manually removed (lost, traded), per card and set (code: the
               set they came in; '' when not known). Each row -99 to 99, not 0; a card's copies are the sum of its rows,
               never below 0
  set_checks   per manually added set and title, checked by hand: how many of its copies you have (fewer = missing)
  products_before, set_checks_before
               the sets and set checks the switch to photos first moved out (schema 7: switch.py), each with
               moved_at; kept for the record, and copied back when one is restored
  assembled    decks you've built (constructed) from your cards, since assembled_at (to the microsecond, each later
               than the one before: constructed_at), and the deck's name then: their
               cards are out of the binders, so they count as unseen copies, less those the photos from before then
               and the manually added sets and copies still count (pool.py), until the deck is deconstructed (its row
               deleted); routed: 1 once its cards and route are saved (pull.py: when it's constructed; a deck
               constructed before schema 8, on first use)
  assembled_cards
               the copies of each card a constructed deck took (pull.py): the deck's cards you had free when it was
               constructed, the identity included, none of those missing; what pool.py counts it by, with no need of
               the decklists. Deleted with the deck
  assembled_route
               where each constructed deck's cards were taken from (pull.py), saved with its cards: per pocket (batch,
               photo, pos), the title and copies; deleted with the deck. Other decks' Pull lists treat those copies as
               gone while the batch's photos are from before the deck was constructed
  settings     the photo-reading settings and prompt saved on the page (only what differs from ocr.py's defaults),
               and switch_dismissed: when the notice about the switch was dismissed
  meta         schema_version; switch: what the switch to photos first moved, and the cards whose copies it dropped
  changes      every write: when, what, and the rows before and after (an API key shows only as "(set)")
Kept as files: the NetrunnerDB cache (nrdb/), raw OCR runs (runs/), photos, card images.

Backups: a file copy of a live SQLite database can catch it mid-write. After every write the app
saves <db>-snapshot.db (SQLite's backup API, then an atomic rename) and <db>-dump.sql (plain SQL,
diffable): back up those, not the live file. And backups/<db>-<day>.db: the collection as it was at the end of each
of the last 14 days that had changes (keep_day), for when a mistake has already reached the snapshot. To restore:
stop the app, copy the snapshot (or a day's copy) over netdecker.db, delete netdecker.db-wal and netdecker.db-shm,
start the app. The switch to photos first (schema 7) first saves backups/<db>-before-switch.db: the collection as
it was (when that file is there already, it's kept, and the new copy's name has the time in it). A copy from before
the switch is switched again when the app opens it.
"""
import csv, json, os, shutil, sqlite3, sys, threading, time
from datetime import date, datetime, timedelta
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))  # scripts run with python3 -I, which leaves this folder off the path
import paths  # noqa: E402
from paths import DB  # noqa: E402
SCHEMA_VERSION = 8  # 2: batches.hints, settings; 3: pockets, batch_photos, corrections.review; 4: batches.pocket_cards;
#                     5: pockets.cards; 6: singles per card and set (singles.code); 7: photos first (switch.py);
#                     8: batches.photos_at, assembled.name and routed, assembled_cards, assembled_route
DAYS_KEPT = 14  # backups/: the end of each of the last 14 days that had changes
_ready, _ready_lock = set(), threading.Lock()  # databases this process has checked the schema of

SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS products (
  code TEXT PRIMARY KEY,
  kind TEXT NOT NULL CHECK (kind IN ('pack', 'prebuilt')),
  count INTEGER NOT NULL CHECK (count BETWEEN 1 AND 9),
  name TEXT NOT NULL,
  evidence TEXT NOT NULL DEFAULT '');
CREATE TABLE IF NOT EXISTS batches (
  slug TEXT PRIMARY KEY,
  name TEXT NOT NULL,
  side TEXT NOT NULL DEFAULT '' CHECK (side IN ('', 'corp', 'runner')),
  imported_at TEXT,
  hints TEXT NOT NULL DEFAULT '{}',
  photos_removed TEXT,
  pocket_cards INTEGER NOT NULL DEFAULT 1 CHECK (pocket_cards BETWEEN 1 AND 4),
  photos_at TEXT);
CREATE TABLE IF NOT EXISTS batch_cards (
  batch TEXT NOT NULL REFERENCES batches(slug) ON DELETE CASCADE,
  title TEXT NOT NULL,
  pockets INTEGER NOT NULL,
  check_note TEXT NOT NULL DEFAULT '',
  PRIMARY KEY (batch, title));
CREATE TABLE IF NOT EXISTS corrections (
  id INTEGER PRIMARY KEY,
  batch TEXT NOT NULL REFERENCES batches(slug) ON DELETE CASCADE,
  title TEXT NOT NULL,
  change INTEGER NOT NULL,
  note TEXT NOT NULL DEFAULT '',
  review TEXT NOT NULL DEFAULT '');
CREATE TABLE IF NOT EXISTS singles (
  title TEXT NOT NULL,
  code TEXT NOT NULL DEFAULT '',
  copies INTEGER NOT NULL CHECK (copies BETWEEN -99 AND 99 AND copies != 0),
  note TEXT NOT NULL DEFAULT '',
  updated_at TEXT NOT NULL,
  PRIMARY KEY (title, code));
CREATE TABLE IF NOT EXISTS set_checks (
  code TEXT NOT NULL,
  title TEXT NOT NULL,
  owned INTEGER NOT NULL CHECK (owned >= 0),
  note TEXT NOT NULL DEFAULT '',
  updated_at TEXT NOT NULL,
  PRIMARY KEY (code, title));
CREATE TABLE IF NOT EXISTS products_before (
  code TEXT NOT NULL,
  kind TEXT NOT NULL,
  count INTEGER NOT NULL,
  name TEXT NOT NULL,
  evidence TEXT NOT NULL DEFAULT '',
  moved_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS set_checks_before (
  code TEXT NOT NULL,
  title TEXT NOT NULL,
  owned INTEGER NOT NULL,
  note TEXT NOT NULL DEFAULT '',
  updated_at TEXT NOT NULL,
  moved_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS assembled (deck_id INTEGER PRIMARY KEY, assembled_at TEXT NOT NULL,
  name TEXT NOT NULL DEFAULT '',
  routed INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS assembled_cards (
  deck_id INTEGER NOT NULL REFERENCES assembled(deck_id) ON DELETE CASCADE,
  title TEXT NOT NULL,
  copies INTEGER NOT NULL CHECK (copies > 0),
  PRIMARY KEY (deck_id, title));
CREATE TABLE IF NOT EXISTS assembled_route (
  deck_id INTEGER NOT NULL REFERENCES assembled(deck_id) ON DELETE CASCADE,
  batch TEXT NOT NULL,
  photo TEXT NOT NULL,
  pos TEXT NOT NULL,
  title TEXT NOT NULL,
  copies INTEGER NOT NULL CHECK (copies > 0),
  PRIMARY KEY (deck_id, batch, photo, pos));
CREATE TABLE IF NOT EXISTS changes (id INTEGER PRIMARY KEY, at TEXT NOT NULL, action TEXT NOT NULL, detail TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS batch_photos (
  batch TEXT NOT NULL REFERENCES batches(slug) ON DELETE CASCADE,
  photo TEXT NOT NULL,
  rows INTEGER,
  cols INTEGER,
  how TEXT NOT NULL DEFAULT '',
  frame TEXT NOT NULL DEFAULT '',
  PRIMARY KEY (batch, photo));
CREATE TABLE IF NOT EXISTS pockets (
  batch TEXT NOT NULL REFERENCES batches(slug) ON DELETE CASCADE,
  photo TEXT NOT NULL,
  pos TEXT NOT NULL,
  box TEXT NOT NULL DEFAULT '',
  read_state TEXT NOT NULL CHECK (read_state IN ('voted', 'review', 'empty')),
  read_title TEXT NOT NULL DEFAULT '',
  read_printing TEXT NOT NULL DEFAULT '',
  flag TEXT NOT NULL DEFAULT '',
  reads TEXT NOT NULL DEFAULT '[]',
  fixed INTEGER NOT NULL DEFAULT 0 CHECK (fixed IN (0, 1)),
  title TEXT NOT NULL DEFAULT '',
  printing TEXT NOT NULL DEFAULT '',
  note TEXT NOT NULL DEFAULT '',
  updated_at TEXT,
  cards INTEGER CHECK (cards BETWEEN 1 AND 4),
  PRIMARY KEY (batch, photo, pos));
"""
COUNTED = "title != '' AND (fixed = 1 OR read_state = 'voted')"  # the pockets a batch's counts come from
POCKET_CARDS = range(1, 5)  # cards per pocket a batch can have
POCKET_CARDS_FILE = "pocket-cards.txt"  # in runs/<slug>: a batch's cards per pocket until its first import


def now():
    return time.strftime("%Y-%m-%dT%H:%M:%S")


def constructed_at(con, n=1):
    """n times to construct decks at (assembled_at), in order: now to the microsecond, each later than every deck
    constructed already, so the order decks were constructed is never a tie."""
    at = datetime.now()
    last = con.execute("SELECT MAX(assembled_at) FROM assembled").fetchone()[0]
    if last and at.isoformat(timespec="microseconds") <= last:
        at = datetime.fromisoformat(last) + timedelta(microseconds=1)
    return [(at + timedelta(microseconds=k)).isoformat(timespec="microseconds") for k in range(n)]


def connect(path=None):
    """A connection to the database (paths.DB unless given), created or brought up to date on first use."""
    path = Path(path or DB)
    con = sqlite3.connect(str(path), timeout=15)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA foreign_keys = ON")
    con.execute("PRAGMA synchronous = FULL")
    key = str(path.resolve())
    if key not in _ready:
        with _ready_lock:
            if key not in _ready:
                upgrade(con, path)
                con.execute("PRAGMA journal_mode = WAL")  # kept in the file: once is enough
                _ready.add(key)
    return con


def read_only(path=None, older=False, immutable=False):
    """A connection that can only read the database (paths.DB unless given): for reports run by hand on a live or
    copied collection. Nothing is created or brought up to date: a database at another schema version is refused
    (RuntimeError; older: one from an older version is read as it is), and a missing file is an error. A copy or
    snapshot in a folder it can't write to (no -shm file to make) is opened immutable; immutable: always, so not even
    a -shm file is made (a database with changes still in its -wal file is refused: they'd be missed)."""
    path = Path(path or DB)
    if not path.is_file():
        raise FileNotFoundError(f"no database at {path}")
    uri = f"{path.resolve().as_uri()}?mode=ro"
    wal = path.with_name(path.name + "-wal")
    if immutable and wal.is_file() and wal.stat().st_size:
        raise RuntimeError(f"{path} is open in the app, or wasn't closed cleanly: run this on a copy of a snapshot.")
    con = sqlite3.connect(uri + ("&immutable=1" if immutable else ""), uri=True, timeout=15)
    try:
        version = schema_version(con)
    except sqlite3.OperationalError as e:
        code = getattr(e, "sqlite_errorcode", 0)
        if not (code & 0xFF == 14 or code == 1544):  # SQLITE_CANTOPEN, SQLITE_READONLY_DIRECTORY
            raise
        con.close()
        con = sqlite3.connect(uri + "&immutable=1", uri=True, timeout=15)
        version = schema_version(con)
    if version > SCHEMA_VERSION or version < SCHEMA_VERSION and not older:
        con.close()
        raise RuntimeError(newer_schema(version) if version > SCHEMA_VERSION else
                           f"the database is from an older Netdecker (schema {version}; this code knows "
                           f"{SCHEMA_VERSION}): open it with this version's app (or run db.py create on it) to bring "
                           f"it up to date, then read it")
    con.row_factory = sqlite3.Row
    return con


def schema_version(con):
    """The database's schema version (meta.schema_version); 0 without one."""
    try:
        row = con.execute("SELECT value FROM meta WHERE key = 'schema_version'").fetchone()
    except sqlite3.OperationalError as e:
        if "no such table" not in str(e):
            raise
        return 0
    return int(row[0]) if row else 0


def newer_schema(version):
    return (f"the database is from a newer Netdecker (schema {version}; this code knows {SCHEMA_VERSION}): update the "
            f"code, or restore a backup made by this version")


def upgrade(con, path=None):
    """Bring a database made by an older version (or a new one) up to SCHEMA_VERSION (CREATE TABLE IF NOT EXISTS adds
    new tables; new columns need ALTER TABLE). A database from a newer version is refused: this code would get it
    wrong. path: the database's file. Before anything changes, a database the switch to photos first will move sets or
    set checks out of is saved beside it (backup_before_switch; no path: no backup, for a copy in memory)."""
    if schema_version(con) > SCHEMA_VERSION:
        raise RuntimeError(newer_schema(schema_version(con)))
    if path:
        backup_before_switch(con, path)
    con.executescript(SCHEMA)
    row = con.execute("SELECT value FROM meta WHERE key = 'schema_version'").fetchone()
    for table, column, ddl in (("batches", "hints", "hints TEXT NOT NULL DEFAULT '{}'"),
                               ("corrections", "review", "review TEXT NOT NULL DEFAULT ''"),
                               ("batches", "pocket_cards",
                                "pocket_cards INTEGER NOT NULL DEFAULT 1 CHECK (pocket_cards BETWEEN 1 AND 4)"),
                               ("pockets", "cards", "cards INTEGER CHECK (cards BETWEEN 1 AND 4)"),
                               ("batches", "photos_at", "photos_at TEXT"),
                               ("assembled", "name", "name TEXT NOT NULL DEFAULT ''"),
                               ("assembled", "routed", "routed INTEGER NOT NULL DEFAULT 0")):
        if column not in {r["name"] for r in con.execute(f"PRAGMA table_info({table})")}:
            try:
                con.execute(f"ALTER TABLE {table} ADD COLUMN {ddl}")
            except sqlite3.OperationalError as e:  # another connection got there first
                if "duplicate column" not in str(e):
                    raise
    photos_read_at(con)
    singles_by_set(con)
    photos_first(con)
    if not row or int(row["value"]) < SCHEMA_VERSION:
        con.execute("INSERT INTO meta (key, value) VALUES ('schema_version', ?) "
                    "ON CONFLICT (key) DO UPDATE SET value = excluded.value", (str(SCHEMA_VERSION),))
        con.commit()


def photos_read_at(con):
    """Schema 8: batches.photos_at for a batch imported before it was kept: its earliest import in the change log since
    the last batch of that slug was deleted, else '' (read before any deck was constructed, as far as anyone can
    tell)."""
    todo = con.execute("SELECT slug, imported_at FROM batches WHERE photos_at IS NULL AND imported_at IS NOT NULL").fetchall()
    if not todo:
        return
    first = {}
    for r in con.execute("SELECT at, action, detail FROM changes WHERE action IN ('import-batch', 'delete-batch') "
                         "ORDER BY id"):
        b = json.loads(r[2]).get("batch")
        if r[1] == "delete-batch":
            first.pop(b, None)  # a batch of that slug read before it was deleted: not this one
        elif b not in first or r[0] < first[b]:
            first[b] = r[0]
    con.executemany("UPDATE batches SET photos_at = ? WHERE slug = ? AND photos_at IS NULL",
                    [(first.get(r[0], ""), r[0]) for r in todo])
    con.commit()


def singles_by_set(con):
    """Schema 6: singles keyed by card and set. A table from before (one row per card, no code) is rebuilt with its
    rows kept, each with set '' (not known). One transaction: a connection that got there first leaves nothing to do."""
    if "code" in {r["name"] for r in con.execute("PRAGMA table_info(singles)")}:
        return
    con.commit()
    con.execute("BEGIN IMMEDIATE")
    try:
        if "code" not in {r["name"] for r in con.execute("PRAGMA table_info(singles)")}:
            ddl = SCHEMA[SCHEMA.index("CREATE TABLE IF NOT EXISTS singles"):]
            ddl = ddl[:ddl.index(";")].replace("IF NOT EXISTS singles", "singles_new")
            con.execute(ddl)
            con.execute("INSERT INTO singles_new (title, code, copies, note, updated_at) "
                        "SELECT title, '', copies, note, updated_at FROM singles")
            con.execute("DROP TABLE singles")
            con.execute("ALTER TABLE singles_new RENAME TO singles")
        con.commit()
    except BaseException:
        con.rollback()
        raise


def photos_first(con):
    """Schema 7: the photos are the source of truth (switch.py). Every set and set check moves to products_before and
    set_checks_before, with a report of the cards whose copies drop (upgrade has saved the database as it was
    first). One transaction, schema 7 included: a connection that got there first leaves nothing to do. A new database
    has nothing to move."""
    if schema_version(con) >= 7:
        return
    con.commit()
    con.execute("BEGIN IMMEDIATE")
    try:
        if schema_version(con) < 7:
            import switch
            switch.move(con)
            con.execute("INSERT INTO meta (key, value) VALUES ('schema_version', '7') "
                        "ON CONFLICT (key) DO UPDATE SET value = excluded.value")
        con.commit()
    except BaseException:
        con.rollback()
        raise


def before_switch_file(path):
    """Where the switch to photos first keeps the database as it was: backups/<db>-before-switch.db, beside it; when
    that's there already (an earlier switch, or one that didn't finish), it's kept, and the new copy's name has the
    time in it: <db>-before-switch-<YYYYMMDD-HHMMSS>.db. Not a day's copy: keep_day never removes one."""
    path = Path(path)
    file = path.parent / "backups" / f"{path.stem}-before-switch.db"
    n, stamp = 1, time.strftime("%Y%m%d-%H%M%S")
    while file.exists():
        file = file.with_name(f"{path.stem}-before-switch-{stamp}{'' if n == 1 else f'-{n}'}.db")
        n += 1
    return file


def backup_before_switch(con, path):
    """At the start of upgrade, before anything changes: a database below schema 7 with sets or set checks (the switch
    to photos first moves them out) is copied to before_switch_file(path) (SQLite's backup API, then an atomic
    rename). Returns the file, or None with nothing to save."""
    if schema_version(con) >= 7:
        return None
    tables = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    if not sum(con.execute(f"SELECT count(*) FROM {t}").fetchone()[0] for t in ("products", "set_checks") if t in tables):
        return None
    file = before_switch_file(path)
    file.parent.mkdir(parents=True, exist_ok=True)
    tmp = file.with_name(file.name + ".tmp")
    if tmp.exists():
        tmp.unlink()
    out = sqlite3.connect(str(tmp))
    try:
        con.backup(out)
    finally:
        out.close()
    os.replace(tmp, file)
    return file


def rows(con, sql, *args):
    return [dict(r) for r in con.execute(sql, args)]


def log(con, action, **detail):
    """Record a write in the changes table (call inside the write's transaction)."""
    con.execute("INSERT INTO changes (at, action, detail) VALUES (?, ?, ?)",
                (now(), action, json.dumps(detail, ensure_ascii=False, sort_keys=True)))


def snapshot(con):
    """Consistent copies for backups: <db>-snapshot.db and <db>-dump.sql, each replaced atomically; on the first
    change of a day, the last snapshot from an earlier day is kept first (keep_day)."""
    snap, dump = DB.with_name(DB.stem + "-snapshot.db"), DB.with_name(DB.stem + "-dump.sql")
    keep_day(snap)
    tmp = snap.with_name(snap.name + ".tmp")
    if tmp.exists():
        tmp.unlink()
    out = sqlite3.connect(str(tmp))
    con.backup(out)
    out.close()
    os.replace(tmp, snap)
    tmp = dump.with_name(dump.name + ".tmp")
    with open(tmp, "w") as fh:
        for line in con.iterdump():
            fh.write(line + "\n")
    os.replace(tmp, dump)


def keep_day(snap):
    """A snapshot from an earlier day is the collection as it was at the end of that day: before it's replaced, keep it
    as backups/<db>-<that day>.db. The newest DAYS_KEPT are kept: days without changes make no copy, so a quiet
    month doesn't clear them."""
    if not snap.exists():
        return
    day = date.fromtimestamp(snap.stat().st_mtime)
    if day >= date.today():
        return
    folder = snap.parent / "backups"
    copy = folder / f"{DB.stem}-{day.isoformat()}.db"
    if not copy.exists():
        folder.mkdir(exist_ok=True)
        tmp = copy.with_name(copy.name + ".tmp")
        shutil.copy2(snap, tmp)  # the snapshot is a closed, finished file: a plain copy is consistent
        os.replace(tmp, copy)
    for old in sorted(folder.glob(f"{DB.stem}-????-??-??.db"))[:-DAYS_KEPT]:
        old.unlink()


def read_csv(path):
    if not Path(path).exists():
        return []
    with open(path, newline="") as fh:
        return list(csv.DictReader(fh))


def pending_pocket_cards(work):
    """A batch's cards per pocket as kept for its first import (runs/<slug>/pocket-cards.txt); 1 without the file.
    ValueError if the file can't be read or doesn't hold 1 to 4."""
    f = Path(work) / POCKET_CARDS_FILE
    try:
        n = f.read_text().strip() if f.exists() else "1"
    except (OSError, UnicodeDecodeError):
        n = "(unreadable)"
    if not (n.isdigit() and int(n) in POCKET_CARDS):
        raise ValueError(f"{f}: copies in each pocket must be 1 to 4, not {n[:20]!r}")
    return int(n)


def import_batch(con, batch_slug, name=None):
    """Replace a batch's reading with its OCR run's result: its pockets (keeping hand-fixed ones, on photos still in
    the batch, and a pocket's own number of cards while it still holds the same card) and the counts from them. The
    first import takes the batch's cards per pocket from its work folder; a new reading keeps the one it has. Returns
    (pockets, titles)."""
    work = paths.RUNS / batch_slug
    f, pf = work / f"{batch_slug}-collection.csv", work / f"{batch_slug}-pockets.json"
    if not (f.exists() and pf.exists()):
        raise ValueError(f"{batch_slug} has no OCR result ({pf.name})")
    side_f, hints_f = work / "side.txt", work / "hints.json"
    side = side_f.read_text().strip() if side_f.exists() else ""
    hints = json.dumps(json.loads(hints_f.read_text()) if hints_f.exists() else {}, sort_keys=True)
    before = rows(con, "SELECT title, pockets FROM batch_cards WHERE batch = ?", batch_slug)
    known = con.execute("SELECT 1 FROM batches WHERE slug = ?", (batch_slug,)).fetchone()
    con.execute("INSERT INTO batches (slug, name, side, hints, pocket_cards) VALUES (?, ?, ?, ?, ?) "
                "ON CONFLICT (slug) DO UPDATE SET side = excluded.side, hints = excluded.hints"
                + (", name = excluded.name" if name else ""),
                (batch_slug, name or batch_slug, side, hints, 1 if known else pending_pocket_cards(work)))
    run = read_csv(f)
    checks = {r["title"]: r.get("check") or "" for r in run}
    kept = dropped = 0
    photos = json.loads(pf.read_text())["photos"]
    fixes = rows(con, "SELECT photo, pos, title, printing, note, updated_at FROM pockets WHERE batch = ? AND fixed = 1",
                 batch_slug)
    own = rows(con, f"SELECT photo, pos, title, cards FROM pockets WHERE batch = ? AND cards IS NOT NULL AND {COUNTED}",
               batch_slug)
    held = {r["title"]: r["copies"] for r in batch_copies(con, batch_slug)}  # copies per title, before the reading
    con.execute("DELETE FROM pockets WHERE batch = ?", (batch_slug,))
    con.execute("DELETE FROM batch_photos WHERE batch = ? AND frame = ''", (batch_slug,))
    for photo, g in photos.items():
        con.execute("INSERT INTO batch_photos (batch, photo, rows, cols, how) VALUES (?, ?, ?, ?, ?) "
                    "ON CONFLICT (batch, photo) DO UPDATE SET rows = excluded.rows, cols = excluded.cols, "
                    "how = excluded.how", (batch_slug, photo, g.get("rows"), g.get("cols"), g.get("how") or ""))
        for x in g["pockets"]:
            con.execute("INSERT INTO pockets (batch, photo, pos, box, read_state, read_title, read_printing, flag, "
                        "reads, title, printing) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                        (batch_slug, photo, x["pos"], json.dumps(x["box"]) if x["box"] else "", x["state"],
                         x["title"], x["printing"], x["flag"], json.dumps(x["reads"], ensure_ascii=False),
                         x["title"] if x["state"] == "voted" else "", x["printing"]))
    con.execute("DELETE FROM batch_photos WHERE batch = ? AND photo NOT IN (SELECT DISTINCT photo FROM pockets "
                "WHERE batch = ?)", (batch_slug, batch_slug))
    for x in fixes:
        if x["photo"] not in photos:
            dropped += 1
            continue
        kept += 1
        con.execute("INSERT INTO pockets (batch, photo, pos, read_state, fixed, title, printing, note, updated_at) "
                    "VALUES (?, ?, ?, 'empty', 1, ?, ?, ?, ?) ON CONFLICT (batch, photo, pos) DO UPDATE SET "
                    "fixed = 1, title = excluded.title, printing = excluded.printing, note = excluded.note, "
                    "updated_at = excluded.updated_at",
                    (batch_slug, x["photo"], x["pos"], x["title"], x["printing"], x["note"], x["updated_at"]))
    own_kept = sum(con.execute(f"UPDATE pockets SET cards = ? WHERE batch = ? AND photo = ? AND pos = ? AND title = ? "
                               f"AND {COUNTED}", (x["cards"], batch_slug, x["photo"], x["pos"], x["title"])).rowcount
                   for x in own)  # a pocket's own number of cards: only while it holds the same card
    count_pockets(con, batch_slug, checks)
    if not kept:  # the counts must be the run's, card for card
        got = {r["title"]: r["pockets"] for r in con.execute(
            "SELECT title, pockets FROM batch_cards WHERE batch = ?", (batch_slug,))}
        want = {r["title"]: int(r["pockets"]) for r in run}
        if got != want:
            raise ValueError(f"{batch_slug}: its pockets don't add up to its counts "
                             f"({sum(got.values())} against {sum(want.values())})")
    at = now()  # photos_at: the first import's; reading the same photos again keeps it
    con.execute("UPDATE batches SET imported_at = ?, photos_at = COALESCE(photos_at, ?) WHERE slug = ?",
                (at, at, batch_slug))
    after = rows(con, "SELECT title, pockets FROM batch_cards WHERE batch = ?", batch_slug)
    flagged = flag_corrections(con, batch_slug, held, {r["title"]: r["copies"] for r in batch_copies(con, batch_slug)})
    log(con, "import-batch", batch=batch_slug, before=before, after=after,
        **({"hand_fixes_kept": kept, "hand_fixes_dropped": dropped} if kept or dropped else {}),
        **({"own_cards_kept": own_kept, "own_cards_dropped": len(own) - own_kept} if own else {}),
        **({"corrections_to_review": flagged} if flagged else {}))
    return sum(r["pockets"] for r in after), len(after)


def flag_corrections(con, batch_slug, was, now_):
    """After a new reading (was, now_: copies per title the photos show, before and after): mark the batch's title
    corrections that may now count twice. A positive fix whose title the photos now show more of (it may have been
    added because the photos missed it), or a negative one whose title they show fewer of; and a negative one that now
    takes off more than they show. Not changed by themselves: a fix can also be copies stacked behind the front card.
    A note already there stays, the new one after it. Returns the titles marked."""
    out = []
    for r in con.execute("SELECT title, SUM(change) AS net FROM corrections WHERE batch = ? GROUP BY title",
                         (batch_slug,)).fetchall():
        a, b, net = was.get(r["title"], 0), now_.get(r["title"], 0), r["net"]
        if (net > 0 and b > a) or (net < 0 and b < a):
            why = ("now takes off more than that, so check it" if b + net < 0
                   else "was made before that, so it may now count twice")
            note = f"Read again on {now()[:10]}: the photos now show {b} (before: {a}). Your change of {net:+d} {why}."
            con.execute("UPDATE corrections SET review = CASE WHEN review = '' THEN ? ELSE review || ' ' || ? END "
                        "WHERE batch = ? AND title = ?", (note, note, batch_slug, r["title"]))
            out.append(r["title"])
    return out


def flag_for_pocket_cards(con, batch_slug, was, now_):
    """After a batch's cards per pocket changed from was to now_: mark its title corrections that add copies, for titles
    its photos show in a counted pocket that follows the batch's number (the number changes nothing for the others:
    pockets with their own number keep it). Most were added for copies stacked behind the front card, which the new
    number may now count; on a lower number, each such pocket gives fewer copies. A note already there stays, the new
    one after it. Not changed by themselves. Returns the titles marked."""
    following = {r["title"]: r["pockets"] - r["own_pockets"] for r in batch_copies(con, batch_slug)}
    return mark_positive(con, batch_slug, [t for t, n in following.items() if n],
                         f"Copies in each pocket changed from {was} to {now_} on {now()[:10]}.", now_ > was)


def flag_for_pocket(con, batch_slug, title, was, now_):
    """After one counted pocket's cards changed from was to now_ (each its own number, else the batch's): mark the
    batch's title corrections that add copies of its card, as flag_for_pocket_cards does. Returns the titles marked."""
    return mark_positive(con, batch_slug, [title] if was != now_ else [],
                         f"Copies in one {title} pocket changed from {was} to {now_} on {now()[:10]}.", now_ > was)


def mark_positive(con, batch_slug, titles, what, more):
    """Mark the batch's corrections of these titles whose net change adds copies: what changed, then why to check.
    more: the photos now give more copies (the fix may count them twice), else fewer. Returns the titles marked."""
    out = []
    for r in con.execute("SELECT title, SUM(change) AS net FROM corrections WHERE batch = ? GROUP BY title",
                         (batch_slug,)).fetchall():
        if r["net"] <= 0 or r["title"] not in titles:
            continue
        why = "so it may now count twice" if more else "so check it still adds the copies you meant"
        note = f"{what} Your change of {r['net']:+d} was made before that, {why}."
        con.execute("UPDATE corrections SET review = CASE WHEN review = '' THEN ? ELSE review || ' ' || ? END "
                    "WHERE batch = ? AND title = ?", (note, note, batch_slug, r["title"]))
        out.append(r["title"])
    return out


def batch_copies(con, batch_slug=None):
    """What each batch's photos show (one batch's, if given), per title: [{batch, title, pockets, check_note,
    pocket_cards, own_pockets, own_cards, copies}]. pockets: its counted pockets; own_pockets: those with a number of
    cards of their own, holding own_cards between them; copies: what its pockets hold (copies_at the batch's cards per
    pocket). Corrections not counted. Computed, not stored: a change to a batch's number or a pocket's has nothing
    else to keep in step."""
    out = rows(con, f"""
        SELECT c.batch, c.title, c.pockets, c.check_note, b.pocket_cards,
               COUNT(p.cards) AS own_pockets, COALESCE(SUM(p.cards), 0) AS own_cards
        FROM batch_cards c JOIN batches b ON b.slug = c.batch
        LEFT JOIN pockets p ON p.batch = c.batch AND p.title = c.title AND p.cards IS NOT NULL
                               AND (p.fixed = 1 OR p.read_state = 'voted')
        {"WHERE c.batch = ?" if batch_slug else ""}
        GROUP BY c.batch, c.title ORDER BY c.batch, c.title""", *([batch_slug] if batch_slug else []))
    for r in out:
        r["copies"] = copies_at(r, r["pocket_cards"])
    return out


def copies_at(r, per):
    """The copies a batch_copies row's pockets hold at per cards per pocket for the batch (its pockets with their own
    number hold that)."""
    return (r["pockets"] - r["own_pockets"]) * per + r["own_cards"]


def count_pockets(con, batch_slug, checks=None):
    """Rebuild a batch's counts (batch_cards) from its pockets. checks: title -> check note; default: keep the
    notes it has."""
    if checks is None:
        checks = {r["title"]: r["check_note"] for r in con.execute(
            "SELECT title, check_note FROM batch_cards WHERE batch = ?", (batch_slug,))}
    con.execute("DELETE FROM batch_cards WHERE batch = ?", (batch_slug,))
    for r in con.execute(f"SELECT title, count(*) AS n FROM pockets WHERE batch = ? AND {COUNTED} GROUP BY title",
                         (batch_slug,)).fetchall():
        con.execute("INSERT INTO batch_cards (batch, title, pockets, check_note) VALUES (?, ?, ?, ?)",
                    (batch_slug, r["title"], r["n"], checks.get(r["title"], "")))


def report(con):
    import pool
    coll, cp = pool.collection(con), pool.card_pool(con)
    unseen = [r for r in cp.values() if r["seen"] == 0]
    print(f"collection: {sum(r['copies'] for r in coll.values())} cards in {sum(r['pockets'] for r in coll.values())} "
          f"pockets, {len(coll)} titles, {sum(1 for r in coll.values() if r['check'])} to check")
    print(f"card pool: {len(cp)} titles, {sum(r['copies'] for r in cp.values())} cards (the binders, plus the manually "
          f"added sets and cards, and the constructed decks' cards); not in the binders: "
          f"{len(unseen)} titles ({sum(r['copies'] for r in unseen)} cards)")


def export(con, out):
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    for (table,) in con.execute("SELECT name FROM sqlite_master WHERE type = 'table' ORDER BY name"):
        cur = con.execute(f'SELECT * FROM "{table}"')
        with open(out / f"{table}.csv", "w", newline="") as fh:
            w = csv.writer(fh, lineterminator="\n")
            w.writerow([d[0] for d in cur.description])
            w.writerows(cur)
    print(f"exported to {out}")


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else ""
    if cmd == "create":
        existed = DB.exists()
        con = connect()
        snapshot(con)
        print(f"{DB}: {'already there' if existed else 'created'}, schema {SCHEMA_VERSION}")
    elif cmd == "import-batch" and len(sys.argv) == 3:
        con = connect()
        with con:
            p, t = import_batch(con, sys.argv[2])
        snapshot(con)
        print(f"{sys.argv[2]}: {p} pockets, {t} titles")
    elif cmd == "report":
        report(connect())
    elif cmd == "snapshot":
        snapshot(connect())
    elif cmd == "export" and len(sys.argv) == 3:
        export(connect(), sys.argv[2])
    else:
        sys.exit(__doc__)
