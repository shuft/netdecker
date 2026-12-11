"""The collection database: made and upgraded, a reading imported (hand fixes kept, corrections flagged), a batch's
cards per pocket and one pocket's own number, its unchecked cards, and what you own worked out from the photos, the
manually added sets and the singles; the Sets and Singles pages' writes."""
import csv, json, os, re, shutil, sqlite3, tempfile, time, unittest
from datetime import date, timedelta
from pathlib import Path
from unittest import mock

import support
import db, decks, nrdb, paths, pool, suggest_sets
from web import batches, collection, review
from web.common import BUSY, reading, writing


def fresh_db():
    return db.connect(Path(tempfile.mkdtemp(dir=support.TMP)) / "t.db")


def write_reading(slug, photos, side="corp", runs=None):
    """A batch's reading as run-binder.sh leaves it: <slug>-pockets.json and <slug>-collection.csv (in runs, else
    paths.RUNS). photos: {photo: {pos: title or ""}}, every titled pocket voted."""
    work = Path(runs or paths.RUNS) / slug
    work.mkdir(parents=True, exist_ok=True)
    (work / "side.txt").write_text(side + "\n")
    out, counts = {}, {}
    for photo, pockets in photos.items():
        out[photo] = {"rows": 1, "cols": len(pockets), "how": "reads", "empty": [], "pockets": [
            {"pos": pos, "box": [0, 0, 1, 1], "state": "voted" if t else "empty", "title": t, "printing": "",
             "flag": "", "reads": []} for pos, t in pockets.items()]}
        for t in pockets.values():
            if t:
                counts[t] = counts.get(t, 0) + 1
    (work / f"{slug}-pockets.json").write_text(json.dumps({"photos": out}))
    with open(work / f"{slug}-collection.csv", "w", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["title", "pockets", "side", "faction", "type", "check"])
        for t, n in sorted(counts.items()):
            w.writerow([t, n, "", "", "", ""])


def cards_of(con, slug):
    return {r["title"]: r["pockets"] for r in con.execute("SELECT title, pockets FROM batch_cards WHERE batch = ?",
                                                          (slug,))}


class SchemaTest(unittest.TestCase):
    def test_a_new_database_is_at_the_current_version(self):
        con = fresh_db()
        self.assertEqual(con.execute("SELECT value FROM meta WHERE key = 'schema_version'").fetchone()[0],
                         str(db.SCHEMA_VERSION))

    def test_an_older_database_is_brought_up_to_date(self):
        path = Path(tempfile.mkdtemp(dir=support.TMP)) / "old.db"
        old = sqlite3.connect(path)
        old.executescript("CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);"
                          "INSERT INTO meta VALUES ('schema_version', '2');"
                          "CREATE TABLE batches (slug TEXT PRIMARY KEY, name TEXT NOT NULL, side TEXT NOT NULL "
                          "DEFAULT '', imported_at TEXT, photos_removed TEXT);"
                          "INSERT INTO batches (slug, name) VALUES ('b', 'B');")
        old.commit()
        old.close()
        con = db.connect(path)
        self.assertEqual(con.execute("SELECT hints FROM batches").fetchone()[0], "{}")
        self.assertEqual(con.execute("SELECT value FROM meta WHERE key = 'schema_version'").fetchone()[0],
                         str(db.SCHEMA_VERSION))

    def test_a_schema_3_database_gets_one_card_per_pocket_and_counts_as_before(self):
        path = Path(tempfile.mkdtemp(dir=support.TMP)) / "v3.db"
        schema3 = db.SCHEMA.replace(",\n  pocket_cards INTEGER NOT NULL DEFAULT 1 CHECK (pocket_cards BETWEEN 1 AND 4)", "")
        self.assertNotIn("pocket_cards", schema3)
        old = sqlite3.connect(path)
        old.executescript(schema3 + "INSERT INTO meta VALUES ('schema_version', '3');"
                          "INSERT INTO batches (slug, name, imported_at) VALUES ('b', 'B', '2026-01-01');"
                          "INSERT INTO batch_cards (batch, title, pockets) VALUES ('b', 'Hedge Fund', 2);"
                          "INSERT INTO corrections (batch, title, change) VALUES ('b', 'Hedge Fund', 1);")
        old.commit()
        old.close()
        con = db.connect(path)
        self.assertEqual(con.execute("SELECT pocket_cards FROM batches").fetchone()[0], 1)
        self.assertEqual(con.execute("SELECT value FROM meta WHERE key = 'schema_version'").fetchone()[0],
                         str(db.SCHEMA_VERSION))
        self.assertEqual(pool.collection(con)["Hedge Fund"]["copies"], 3)
        with self.assertRaises(sqlite3.IntegrityError), con:
            con.execute("UPDATE batches SET pocket_cards = 5")

    def test_a_schema_4_database_gets_pockets_with_the_batch_number_and_counts_as_before(self):
        path = Path(tempfile.mkdtemp(dir=support.TMP)) / "v4.db"
        schema4 = db.SCHEMA.replace("\n  cards INTEGER CHECK (cards BETWEEN 1 AND 4),", "")
        self.assertNotIn("\n  cards ", schema4)
        old = sqlite3.connect(path)
        old.executescript(schema4 + "INSERT INTO meta VALUES ('schema_version', '4');"
                          "INSERT INTO batches (slug, name, imported_at, pocket_cards) VALUES ('b', 'B', '2026-01-01', 2);"
                          "INSERT INTO pockets (batch, photo, pos, read_state, title) "
                          "VALUES ('b', 'P1', 'r1c1', 'voted', 'Hedge Fund'), ('b', 'P1', 'r1c2', 'voted', 'Hedge Fund');"
                          "INSERT INTO batch_cards (batch, title, pockets) VALUES ('b', 'Hedge Fund', 2);")
        old.commit()
        old.close()
        con = db.connect(path)
        self.assertEqual(con.execute("SELECT value FROM meta WHERE key = 'schema_version'").fetchone()[0],
                         str(db.SCHEMA_VERSION))
        self.assertEqual([r[0] for r in con.execute("SELECT cards FROM pockets")], [None, None])
        self.assertEqual(pool.collection(con)["Hedge Fund"]["copies"], 4)
        for bad in (0, 5):
            with self.assertRaises(sqlite3.IntegrityError), con:
                con.execute("UPDATE pockets SET cards = ?", (bad,))

    def test_a_schema_5_database_keeps_its_singles_with_no_set(self):
        path = Path(tempfile.mkdtemp(dir=support.TMP)) / "v5.db"
        start = db.SCHEMA.index("CREATE TABLE IF NOT EXISTS singles")
        schema5 = (db.SCHEMA[:start] + "CREATE TABLE IF NOT EXISTS singles (title TEXT PRIMARY KEY, copies INTEGER NOT "
                   "NULL CHECK (copies BETWEEN -9 AND 9 AND copies != 0), note TEXT NOT NULL DEFAULT '', updated_at "
                   "TEXT NOT NULL)" + db.SCHEMA[db.SCHEMA.index(";", start):])
        old = sqlite3.connect(path)
        old.executescript(schema5 + "INSERT INTO meta VALUES ('schema_version', '5');"
                          "INSERT INTO singles VALUES ('Wotan', 2, 'bought', '2026-01-01T10:00:00'), "
                          "('Hedge Fund', -1, 'lost', '2026-01-02T10:00:00');")
        old.commit()
        old.close()
        con = db.connect(path)
        self.assertEqual(con.execute("SELECT value FROM meta WHERE key = 'schema_version'").fetchone()[0],
                         str(db.SCHEMA_VERSION))
        self.assertEqual(db.rows(con, "SELECT * FROM singles ORDER BY title"), [
            {"title": "Hedge Fund", "code": "", "copies": -1, "note": "lost", "updated_at": "2026-01-02T10:00:00"},
            {"title": "Wotan", "code": "", "copies": 2, "note": "bought", "updated_at": "2026-01-01T10:00:00"}])
        self.assertEqual({t: r["copies"] for t, r in pool.card_pool(con).items()}, {"Wotan": 2})  # as before
        with con:  # a card can now have a row for each set
            con.execute("INSERT INTO singles (title, code, copies, updated_at) VALUES ('Wotan', 'st', 1, 'now')")
        self.assertEqual(pool.card_pool(con)["Wotan"]["copies"], 3)
        with self.assertRaises(sqlite3.IntegrityError), con:
            con.execute("INSERT INTO singles (title, code, copies, updated_at) VALUES ('Wotan', 'st', 1, 'now')")
        for bad in (0, 100, -100):  # -99 to 99 a row now
            with self.assertRaises(sqlite3.IntegrityError), con:
                con.execute("UPDATE singles SET copies = ? WHERE code = 'st'", (bad,))
        for good in (99, -99, 1):
            with con:
                con.execute("UPDATE singles SET copies = ? WHERE code = 'st'", (good,))
        db._ready.discard(str(path.resolve()))  # as a new process would: nothing left to do
        self.assertEqual(len(db.rows(db.connect(path), "SELECT * FROM singles")), 3)

    def test_a_schema_7_database_gets_when_its_photos_were_first_read(self):
        path = Path(tempfile.mkdtemp(dir=support.TMP)) / "v7.db"
        schema7 = db.SCHEMA.replace(",\n  photos_at TEXT", "").replace(",\n  name TEXT NOT NULL DEFAULT '',\n  routed "
                                                                       "INTEGER NOT NULL DEFAULT 0", "")
        schema7 = re.sub(r"CREATE TABLE IF NOT EXISTS assembled_(route|cards) \(.*?\);", "", schema7, flags=re.S)
        self.assertNotIn("photos_at", schema7)
        self.assertNotIn("routed", schema7)
        old = sqlite3.connect(path)
        old.executescript(schema7 + "INSERT INTO meta VALUES ('schema_version', '7');"
                          "INSERT INTO assembled VALUES (101, '2026-01-01T10:00:00');"
                          "INSERT INTO batches (slug, name, imported_at) VALUES ('b1', 'B1', '2026-03-01T10:00:00'), "
                          "('b2', 'B2', '2026-03-02T10:00:00'), ('b3', 'B3', NULL), ('b4', 'B4', '2026-03-04T10:00:00'), "
                          "('b5', 'B5', '2026-03-05T10:00:00'), ('b6', 'B6', '2026-03-06T10:00:00');"
                          # b5: a batch of that slug read, deleted, and this one read since; b6: read, then deleted
                          "INSERT INTO changes (at, action, detail) VALUES "
                          "('2026-01-02T10:00:00', 'import-batch', '{\"batch\": \"b5\", \"before\": []}'), "
                          "('2026-01-03T10:00:00', 'delete-batch', '{\"batch\": \"b5\"}'), "
                          "('2026-01-04T10:00:00', 'import-batch', '{\"batch\": \"b5\", \"before\": []}'), "
                          "('2026-01-05T10:00:00', 'import-batch', '{\"batch\": \"b6\", \"before\": []}'), "
                          "('2026-01-06T10:00:00', 'delete-batch', '{\"batch\": \"b6\"}');"
                          # b1: read on 1 February, then again; b2: its earliest import in the log read something
                          # already (a log trimmed before it); b4: no import in the log; b3: never read
                          "INSERT INTO changes (at, action, detail) VALUES "
                          "('2026-02-01T10:00:00', 'import-batch', '{\"batch\": \"b1\", \"before\": []}'), "
                          "('2026-02-05T10:00:00', 'import-batch', '{\"batch\": \"b2\", \"before\": [{\"title\": "
                          "\"Wotan\", \"pockets\": 1}]}'), "
                          "('2026-03-01T10:00:00', 'import-batch', '{\"batch\": \"b1\", \"before\": [{\"title\": "
                          "\"Wotan\", \"pockets\": 1}]}');")
        old.commit()
        old.close()
        con = db.connect(path)
        self.assertEqual(db.schema_version(con), 8)
        self.assertEqual(db.rows(con, "SELECT slug, photos_at FROM batches ORDER BY slug"), [
            {"slug": "b1", "photos_at": "2026-02-01T10:00:00"}, {"slug": "b2", "photos_at": "2026-02-05T10:00:00"},
            {"slug": "b3", "photos_at": None}, {"slug": "b4", "photos_at": ""},  # b4: older than any deck
            {"slug": "b5", "photos_at": "2026-01-04T10:00:00"}, {"slug": "b6", "photos_at": ""}])
        self.assertEqual(db.rows(con, "SELECT * FROM assembled"),  # constructed then: counts from then (pool.py), and
                         [{"deck_id": 101, "assembled_at": "2026-01-01T10:00:00", "name": "", "routed": 0}])  # to save
        self.assertEqual(db.rows(con, "SELECT * FROM assembled_route"), [])
        db._ready.discard(str(path.resolve()))  # as a new process would: nothing left to do
        self.assertEqual(len(db.rows(db.connect(path), "SELECT * FROM batches WHERE photos_at IS NOT NULL")), 5)
        fresh = fresh_db()  # a new database has it from the start
        self.assertIn("photos_at", {r["name"] for r in fresh.execute("PRAGMA table_info(batches)")})

    def test_reading_a_batch_again_keeps_when_its_photos_were_first_read(self):
        con = fresh_db()
        write_reading("again", {"P1": {"r1c1": "Wotan"}})
        try:
            with con:
                db.import_batch(con, "again")
            first = con.execute("SELECT photos_at, imported_at FROM batches").fetchone()
            self.assertEqual(first[0], first[1])
            with con:
                con.execute("UPDATE batches SET photos_at = '2026-01-01T10:00:00', imported_at = '2026-01-01T10:00:00'")
                db.import_batch(con, "again")  # its photos read again: a new import, the same photos
        finally:
            shutil.rmtree(paths.RUNS / "again")
        at = con.execute("SELECT photos_at, imported_at FROM batches").fetchone()
        self.assertEqual(at[0], "2026-01-01T10:00:00")
        self.assertGreater(at[1], at[0])

    def test_a_database_from_a_newer_version_is_refused(self):
        path = Path(tempfile.mkdtemp(dir=support.TMP)) / "new.db"
        db.connect(path).execute("UPDATE meta SET value = '10' WHERE key = 'schema_version'").connection.commit()
        db._ready.discard(str(path.resolve()))  # as a new process would
        with self.assertRaises(RuntimeError):
            db.connect(path)


class BackupTest(unittest.TestCase):
    def test_the_end_of_each_day_with_changes_is_kept_for_fourteen_of_them(self):
        folder = Path(tempfile.mkdtemp(dir=support.TMP))
        with mock.patch.object(db, "DB", folder / "t.db"):
            con = db.connect(db.DB)
            snap, backups, today = folder / "t-snapshot.db", folder / "backups", date.today()
            db.snapshot(con)
            self.assertFalse(backups.exists())  # the first snapshot: no earlier day to keep
            for n in range(20, 0, -1):  # a change on each of 20 earlier days, the oldest first
                noon = time.mktime((today - timedelta(days=n)).timetuple()) + 12 * 3600
                os.utime(snap, (noon, noon))
                db.snapshot(con)
            kept = sorted(p.name for p in backups.iterdir())
            self.assertEqual(kept, [f"t-{today - timedelta(days=n)}.db" for n in range(14, 0, -1)])
            db.snapshot(con)  # another change today: today's end isn't known yet
            self.assertEqual(len(list(backups.iterdir())), 14)
            day = sqlite3.connect(backups / kept[-1])  # a day's copy is a whole database
            self.assertEqual(day.execute("SELECT value FROM meta WHERE key = 'schema_version'").fetchone()[0],
                             str(db.SCHEMA_VERSION))
            day.close()
            con.close()


class ImportTest(unittest.TestCase):
    slug = "import-test"

    def setUp(self):
        self.con = fresh_db()

    def tearDown(self):
        shutil.rmtree(paths.RUNS / self.slug, ignore_errors=True)

    def test_a_reading_becomes_the_batch_cards(self):
        write_reading(self.slug, {"P1": {"r1c1": "Hedge Fund", "r1c2": "Hedge Fund", "r1c3": ""},
                                  "P2": {"r1c1": "Ice Wall"}})
        with self.con:
            self.assertEqual(db.import_batch(self.con, self.slug, "Import Test"), (3, 2))
        self.assertEqual(cards_of(self.con, self.slug), {"Hedge Fund": 2, "Ice Wall": 1})
        row = self.con.execute("SELECT name, side, imported_at FROM batches").fetchone()
        self.assertEqual((row["name"], row["side"], bool(row["imported_at"])), ("Import Test", "corp", True))

    def test_a_hand_fix_outlives_a_new_reading_while_its_photo_is_there(self):
        write_reading(self.slug, {"P1": {"r1c1": "Hedge Fund"}, "P2": {"r1c1": "Ice Wall"}})
        with self.con:
            db.import_batch(self.con, self.slug)
            for photo in ("P1", "P2"):
                self.con.execute("UPDATE pockets SET fixed = 1, title = 'Enigma' WHERE photo = ?", (photo,))
        write_reading(self.slug, {"P1": {"r1c1": "Hedge Fund"}})  # P2 is gone
        with self.con:
            db.import_batch(self.con, self.slug)
        self.assertEqual(cards_of(self.con, self.slug), {"Enigma": 1})
        last = json.loads(self.con.execute("SELECT detail FROM changes ORDER BY id DESC").fetchone()[0])
        self.assertEqual((last["hand_fixes_kept"], last["hand_fixes_dropped"]), (1, 1))

    def test_a_correction_that_may_now_count_twice_is_flagged(self):
        write_reading(self.slug, {"P1": {"r1c1": "Hedge Fund"}})
        with self.con:
            db.import_batch(self.con, self.slug)
            self.con.execute("INSERT INTO corrections (batch, title, change, note) VALUES (?, 'Hedge Fund', 1, '')",
                             (self.slug,))
        write_reading(self.slug, {"P1": {"r1c1": "Hedge Fund", "r1c2": "Hedge Fund"}})  # the photos now show it
        with self.con:
            db.import_batch(self.con, self.slug)
        review = self.con.execute("SELECT review FROM corrections").fetchone()[0]
        self.assertIn("may now count twice", review)

    def test_a_new_reading_keeps_a_note_already_there(self):
        write_reading(self.slug, {"P1": {"r1c1": "Hedge Fund"}})
        with self.con:
            db.import_batch(self.con, self.slug)
            self.con.execute("INSERT INTO corrections (batch, title, change, note, review) "
                             "VALUES (?, 'Hedge Fund', 1, '', 'Cards per pocket changed from 1 to 2.')", (self.slug,))
        write_reading(self.slug, {"P1": {"r1c1": "Hedge Fund", "r1c2": "Hedge Fund"}})  # the photos now show more
        with self.con:
            db.import_batch(self.con, self.slug)
        review = self.con.execute("SELECT review FROM corrections").fetchone()[0]
        self.assertRegex(review, r"^Cards per pocket changed from 1 to 2\. Read again on \d{4}-\d\d-\d\d: the photos now "
                                 r"show 2 \(before: 1\)\. Your change of \+1 was made before that, so it may now count twice\.$")

    def test_pockets_that_dont_add_up_are_refused(self):
        write_reading(self.slug, {"P1": {"r1c1": "Hedge Fund"}})
        with open(paths.RUNS / self.slug / f"{self.slug}-collection.csv", "a", newline="") as fh:
            csv.writer(fh).writerow(["Ice Wall", 1, "", "", "", ""])
        with self.assertRaises(ValueError), self.con:
            db.import_batch(self.con, self.slug)
        self.assertEqual(cards_of(self.con, self.slug), {})  # the transaction rolled back

    def test_no_reading_no_import(self):
        with self.assertRaises(ValueError):
            db.import_batch(self.con, "never-read")


class BatchCase(unittest.TestCase):
    """A batch with a photo folder, read with write_reading; what it counts, and the last change logged."""
    name, slug = "Pocket Test", "pocket-test"

    def setUp(self):
        (paths.PHOTOS / self.name).mkdir(parents=True)

    def tearDown(self):
        shutil.rmtree(paths.PHOTOS / self.name, ignore_errors=True)
        shutil.rmtree(paths.RUNS / self.slug, ignore_errors=True)
        with writing() as con:
            con.execute("DELETE FROM batches WHERE slug = ?", (self.slug,))

    def read(self, photos):
        """The batch read (again): its pockets imported, as finishing a reading does."""
        write_reading(self.slug, photos)
        with writing() as con:
            db.import_batch(con, self.slug, self.name)

    def listed(self):
        return next(b for b in batches.batches() if b["name"] == self.name)

    def stored(self):
        with reading() as con:
            return con.execute("SELECT pocket_cards FROM batches WHERE slug = ?", (self.slug,)).fetchone()[0]

    def copies(self):
        with reading() as con:
            return {t: (r["copies"], r["pockets"]) for t, r in pool.collection(con).items()}

    def last_change(self):
        with reading() as con:
            r = con.execute("SELECT action, detail FROM changes ORDER BY id DESC").fetchone()
        return r["action"], json.loads(r["detail"])


class PocketCardsTest(BatchCase):
    """Cards per pocket: how many copies each counted pocket of a batch holds, set before or after it's read."""

    def test_one_card_per_pocket_unless_set(self):
        self.assertEqual(self.listed()["pocket_cards"], 1)
        self.read({"P1": {"r1c1": "Hedge Fund", "r1c2": "Hedge Fund"}})
        self.assertEqual(self.stored(), 1)
        self.assertEqual(self.copies()["Hedge Fund"], (2, 2))

    def test_set_before_reading_is_kept_for_the_first_import(self):
        out, changed = batches.set_pocket_cards(self.name, 3)
        self.assertEqual((out["pocket_cards"], out["was"], out["processed"], changed), (3, 1, False, False))
        self.assertEqual((paths.RUNS / self.slug / "pocket-cards.txt").read_text(), "3\n")
        self.assertEqual(self.listed()["pocket_cards"], 3)
        self.assertEqual(self.last_change(), ("pocket-cards", {"batch": self.slug, "name": self.name, "before": 1,
                                                               "after": 3, "kept_for": "its first reading"}))
        self.read({"P1": {"r1c1": "Hedge Fund", "r1c2": "Hedge Fund", "r1c3": "Ice Wall"}})
        self.assertEqual(self.stored(), 3)
        self.assertEqual(self.copies(), {"Hedge Fund": (6, 2), "Ice Wall": (3, 1)})
        self.assertEqual((self.listed()["cards"], self.listed()["pocket_cards"]), (9, 3))

    def test_a_change_after_reading_counts_copies_not_pockets_and_a_new_reading_keeps_it(self):
        self.read({"P1": {"r1c1": "Hedge Fund", "r1c2": "Hedge Fund", "r1c3": "Ice Wall"}})
        out, changed = batches.set_pocket_cards(self.name, 2)
        self.assertEqual((out["was"], out["processed"], changed), (1, True, True))
        with reading() as con:
            self.assertEqual(cards_of(con, self.slug), {"Hedge Fund": 2, "Ice Wall": 1})  # still pockets
        self.assertEqual(self.copies(), {"Hedge Fund": (4, 2), "Ice Wall": (2, 1)})
        self.assertEqual({c["title"]: (c["read"], c["pockets"]) for c in batches.batch_cards(self.name)["cards"]},
                         {"Hedge Fund": (4, 2), "Ice Wall": (2, 1)})
        self.assertEqual((paths.RUNS / self.slug / "pocket-cards.txt").read_text(), "2\n")  # kept in step
        self.assertEqual(self.last_change(), ("pocket-cards", {"batch": self.slug, "name": self.name,
                                                               "before": 1, "after": 2}))
        (paths.RUNS / self.slug / "pocket-cards.txt").write_text("4\n")  # only the first import reads it
        self.read({"P1": {"r1c1": "Hedge Fund", "r1c2": "Ice Wall"}})
        self.assertEqual(self.stored(), 2)
        self.assertEqual(self.copies(), {"Hedge Fund": (2, 1), "Ice Wall": (2, 1)})
        self.assertEqual(batches.set_pocket_cards(self.name, 2)[1], False)  # the same again: no change

    def test_corrections_count_as_copies_and_positive_ones_are_marked_for_review(self):
        self.read({"P1": {"r1c1": "Hedge Fund", "r1c2": "Ice Wall"}})
        with writing() as con:
            batches.write_corrections(con, self.name, {"Hedge Fund": 2, "Ice Wall": -1}, "behind the front card")
        out, _ = batches.set_pocket_cards(self.name, 3)
        self.assertEqual(out["corrections_to_review"], ["Hedge Fund"])
        self.assertEqual(self.copies(), {"Hedge Fund": (1 * 3 + 2, 1), "Ice Wall": (1 * 3 - 1, 1)})  # not multiplied
        with reading() as con:
            fixes = {r["title"]: (r["change"], r["review"]) for r in con.execute("SELECT * FROM corrections")}
        self.assertEqual(fixes["Ice Wall"], (-1, ""))
        self.assertEqual(fixes["Hedge Fund"][0], 2)
        self.assertEqual(fixes["Hedge Fund"][1],
                         f"Copies in each pocket changed from 1 to 3 on {db.now()[:10]}. Your change of +2 was made before "
                         "that, so it may now count twice.")
        self.assertEqual(self.last_change()[1]["corrections_to_review"], ["Hedge Fund"])
        self.assertEqual(self.listed()["to_check"], 1 + 2)  # the change to recheck; two cards whose set wasn't read
        with writing() as con, self.assertRaises(ValueError):  # the change can't take off more than the photos show
            batches.write_corrections(con, self.name, {"Ice Wall": -4}, "")

    def test_lowering_is_refused_while_a_correction_would_take_off_more_than_the_photos_show(self):
        self.read({"P1": {"r1c1": "Hedge Fund", "r1c2": "Ice Wall"}})
        batches.set_pocket_cards(self.name, 3)
        with writing() as con:
            batches.write_corrections(con, self.name, {"Ice Wall": -2}, "two traded")
        changes = self.last_change()
        with self.assertRaises(ValueError) as e:
            batches.set_pocket_cards(self.name, 1)
        self.assertEqual(str(e.exception), "Ice Wall's change of -2 would take off more copies than the photos show "
                                           "at 1 per pocket (1). Change those corrections first.")
        self.assertEqual(self.stored(), 3)  # nothing changed
        self.assertEqual((paths.RUNS / self.slug / "pocket-cards.txt").read_text(), "3\n")
        self.assertEqual(self.last_change(), changes)
        self.assertEqual(self.copies(), {"Hedge Fund": (3, 1), "Ice Wall": (1, 1)})
        batches.set_pocket_cards(self.name, 2)  # it fits: 2 - 2
        with writing() as con:
            batches.write_corrections(con, self.name, {"Ice Wall": -1}, "one traded")
        self.assertEqual(batches.set_pocket_cards(self.name, 1)[1], True)
        self.assertEqual(self.copies(), {"Hedge Fund": (1, 1)})

    def test_only_titles_the_photos_show_are_marked_and_a_note_already_there_stays(self):
        self.read({"P1": {"r1c1": "Hedge Fund"}})
        with writing() as con:
            batches.write_corrections(con, self.name, {"Hedge Fund": 1, "Ice Wall": 1}, "")
            con.execute("UPDATE corrections SET review = 'Read again earlier.' WHERE title = 'Hedge Fund'")
        out, _ = batches.set_pocket_cards(self.name, 2)
        self.assertEqual(out["corrections_to_review"], ["Hedge Fund"])  # no pocket shows Ice Wall
        with reading() as con:
            review = {r["title"]: r["review"] for r in con.execute("SELECT title, review FROM corrections")}
        self.assertEqual(review["Ice Wall"], "")
        self.assertTrue(review["Hedge Fund"].startswith("Read again earlier. Copies in each pocket changed from 1 to 2"),
                        review["Hedge Fund"])

    def test_a_bad_pocket_cards_file(self):
        f = paths.RUNS / self.slug / "pocket-cards.txt"
        f.parent.mkdir(parents=True)
        f.write_text("lots\n")
        self.assertEqual(self.listed()["pocket_cards"], 1)  # the list still works
        with self.assertRaisesRegex(ValueError, "copies in each pocket must be 1 to 4, not 'lots'"):
            self.read({"P1": {"r1c1": "Hedge Fund"}})  # the first import refuses it
        out, _ = batches.set_pocket_cards(self.name, 2)
        self.assertEqual((out["was"], f.read_text()), (1, "2\n"))  # written anew
        self.read({"P1": {"r1c1": "Hedge Fund"}})
        f.write_text("\xff\xfe")
        self.read({"P1": {"r1c1": "Hedge Fund", "r1c2": "Hedge Fund"}})  # a new reading doesn't open it
        self.assertEqual((self.stored(), self.listed()["pocket_cards"]), (2, 2))
        batches.set_pocket_cards(self.name, 2)
        self.assertEqual(f.read_text(), "2\n")

    def test_a_batch_whose_photos_were_removed(self):
        self.read({"P1": {"r1c1": "Hedge Fund"}})
        batches.delete_batch(self.name, keep_cards=True)
        out, changed = batches.set_pocket_cards(self.name, 4)
        self.assertEqual((out["processed"], changed), (True, True))
        self.assertEqual(self.copies(), {"Hedge Fund": (4, 1)})
        self.assertFalse((paths.RUNS / self.slug).exists())  # the database only
        self.assertEqual(self.listed()["pocket_cards"], 4)

    def test_refused_while_reading_out_of_range_or_with_no_batch(self):
        for bad in (0, 5, "2", 2.0, True, None):
            with self.assertRaises(ValueError, msg=repr(bad)):
                batches.set_pocket_cards(self.name, bad)
        with self.assertRaises(ValueError):
            batches.set_pocket_cards("No Such Batch", 2)
        BUSY.add(self.name)
        try:
            with self.assertRaisesRegex(ValueError, "being processed"):
                batches.set_pocket_cards(self.name, 2)
        finally:
            BUSY.discard(self.name)
        self.assertFalse((paths.RUNS / self.slug).exists())


class OwnPocketCardsTest(BatchCase):
    """One pocket's own number of cards, over its batch's cards per pocket: set and cleared on the Review screen."""
    name, slug = "Own Cards Test", "own-cards-test"

    def setUp(self):
        super().setUp()
        self.read({"P1": {"r1c1": "Ice Wall", "r1c2": "Ice Wall", "r1c3": "Hedge Fund", "r1c4": ""}})

    def fix(self, pos, **body):
        """The Review screen's pocket fix; True when the counts changed."""
        with writing() as con:
            return review.write_pocket(con, self.name, {"photo": "P1", "pos": pos, **body})

    def pocket(self, pos):
        return next(k for ph in review.batch_photos(self.name)["photos"] for k in ph["pockets"] if k["pos"] == pos)

    def fixes(self):
        with reading() as con:
            return {r["title"]: (r["change"], r["review"]) for r in con.execute("SELECT * FROM corrections")}

    def test_a_pocket_holds_the_batch_number_until_set_and_cleared(self):
        self.assertEqual({self.pocket(p)["cards"] for p in ("r1c1", "r1c2", "r1c3", "r1c4")}, {None})
        self.assertEqual(self.fix("r1c1", cards=3), True)
        self.assertEqual(self.pocket("r1c1")["cards"], 3)
        self.assertEqual(self.copies(), {"Ice Wall": (3 + 1, 2), "Hedge Fund": (1, 1)})
        self.assertEqual(self.last_change(), ("pocket", {
            "batch": self.slug, "name": self.name, "photo": "P1", "pos": "r1c1", "counts": {},
            "before": {"fixed": 0, "title": "Ice Wall", "printing": "", "note": "", "cards": None},
            "after": {"fixed": 0, "title": "Ice Wall", "printing": "", "note": "", "cards": 3}}))
        self.assertEqual(self.fix("r1c1", cards=3), False)  # the same again: nothing written
        self.assertEqual(self.fix("r1c1", cards=None), True)
        self.assertEqual((self.pocket("r1c1")["cards"], self.copies()["Ice Wall"]), (None, (2, 2)))

    def test_every_count_uses_it(self):
        self.fix("r1c1", cards=4)
        self.fix("r1c3", cards=2)
        self.assertEqual(self.copies(), {"Ice Wall": (4 + 1, 2), "Hedge Fund": (2, 1)})
        self.assertEqual({c["title"]: (c["read"], c["pockets"]) for c in batches.batch_cards(self.name)["cards"]},
                         {"Ice Wall": (5, 2), "Hedge Fund": (2, 1)})
        self.assertEqual(self.listed()["cards"], 7)
        with writing() as con:
            con.execute("INSERT INTO products (code, kind, count, name) VALUES ('core', 'pack', 1, 'Core Set')")
        try:
            with reading() as con:
                self.assertEqual(cards_of(con, self.slug), {"Ice Wall": 2, "Hedge Fund": 1})  # still pockets
                extra = suggest_sets.suggest(con, self.slug)["extra_copies"]
            self.assertEqual([e["titles"] for e in extra], [["Ice Wall"]])  # 5 shown, the set has 3 (2 pockets x 1)
        finally:
            with writing() as con:
                con.execute("DELETE FROM products")
        with writing() as con, self.assertRaisesRegex(ValueError, "Ice Wall: 5 recognised on the photos"):
            batches.write_corrections(con, self.name, {"Ice Wall": -6}, "")
        with mock.patch("builtins.print") as out, reading() as con:
            db.report(con)
        self.assertIn("collection: 7 cards in 3 pockets", out.call_args_list[0].args[0])

    def test_the_batch_number_leaves_a_pocket_with_its_own_alone(self):
        self.fix("r1c1", cards=3)
        self.fix("r1c3", cards=1)
        with writing() as con:
            batches.write_corrections(con, self.name, {"Ice Wall": 1, "Hedge Fund": 1}, "behind the front card")
        out, changed = batches.set_pocket_cards(self.name, 2)
        self.assertEqual((changed, self.pocket("r1c1")["cards"], self.pocket("r1c2")["cards"]), (True, 3, None))
        self.assertEqual(self.copies(), {"Ice Wall": (3 + 2 + 1, 2), "Hedge Fund": (1 + 1, 1)})
        self.assertEqual(out["corrections_to_review"], ["Ice Wall"])  # Hedge Fund's only pocket keeps its 1
        self.assertEqual(self.fixes()["Hedge Fund"], (1, ""))

    def test_lowering_the_batch_number_checks_the_real_copies(self):
        batches.set_pocket_cards(self.name, 2)
        self.fix("r1c1", cards=3)  # Ice Wall: 3 + 2
        with writing() as con:
            batches.write_corrections(con, self.name, {"Ice Wall": -4}, "four traded")
        self.assertEqual(batches.set_pocket_cards(self.name, 1)[1], True)  # 3 + 1 - 4: fits (pockets x 1 wouldn't)
        self.assertEqual(self.copies(), {"Hedge Fund": (1, 1)})
        batches.set_pocket_cards(self.name, 2)
        with writing() as con:
            batches.write_corrections(con, self.name, {"Ice Wall": -5}, "five traded")
        with self.assertRaises(ValueError) as e:
            batches.set_pocket_cards(self.name, 1)
        self.assertEqual(str(e.exception), "Ice Wall's change of -5 would take off more copies than the photos show "
                                           "at 1 per pocket (4). Change those corrections first.")
        with self.assertRaises(ValueError) as e:  # nor may the pocket's own number take off what a fix needs
            self.fix("r1c1", cards=2)
        self.assertEqual(str(e.exception), "Ice Wall's change of -5 would take off more copies than the photos show "
                                           "with 2 in this pocket (4). Change that correction first.")
        self.assertEqual(self.pocket("r1c1")["cards"], 3)

    def test_a_title_fix_keeps_the_number_and_the_number_alone_isnt_a_title_fix(self):
        self.fix("r1c1", cards=3)
        k = self.pocket("r1c1")
        self.assertEqual((k["state"], k["title"], k["counted"]), ("voted", "Ice Wall", True))  # still the reading's
        self.assertEqual(self.fix("r1c1", title="Enigma"), True)
        k = self.pocket("r1c1")
        self.assertEqual((k["state"], k["title"], k["cards"]), ("fixed", "Enigma", 3))
        self.assertEqual(self.copies(), {"Ice Wall": (1, 1), "Enigma": (3, 1), "Hedge Fund": (1, 1)})
        self.fix("r1c1", revert=True)
        self.assertEqual((self.pocket("r1c1")["state"], self.pocket("r1c1")["cards"]), ("voted", 3))
        self.fix("r1c1", title="")  # no card: nothing left for its number to count
        self.assertEqual(self.pocket("r1c1")["cards"], None)
        self.fix("r1c1", title="Ice Wall")
        self.assertEqual(self.copies()["Ice Wall"], (2, 2))
        self.fix("r1c2", title="Ice Wall", note="checked", cards=2)  # both at once
        self.assertEqual((self.pocket("r1c2")["state"], self.pocket("r1c2")["cards"]), ("fixed", 2))

    def test_refused_out_of_range_while_reading_and_with_no_counted_card(self):
        for bad in (0, 5, "2", 2.0, True):
            with self.assertRaisesRegex(ValueError, "copies in this pocket: a whole number from 1 to 4", msg=repr(bad)):
                self.fix("r1c1", cards=bad)
        with self.assertRaisesRegex(ValueError, "^There's no card in this pocket to count.$"):
            self.fix("r1c4", cards=2)
        with writing() as con:
            con.execute("UPDATE pockets SET read_state = 'review', title = '' WHERE pos = 'r1c3'")
        with self.assertRaisesRegex(ValueError, "still to check: confirm it first"):
            self.fix("r1c3", cards=2)
        BUSY.add(self.name)
        try:
            with self.assertRaisesRegex(ValueError, "being processed"):
                self.fix("r1c1", cards=2)
        finally:
            BUSY.discard(self.name)
        with reading() as con:
            self.assertEqual(con.execute("SELECT COUNT(*) FROM pockets WHERE cards IS NOT NULL").fetchone()[0], 0)

    def test_a_change_marks_that_titles_positive_corrections_for_review(self):
        with writing() as con:
            batches.write_corrections(con, self.name, {"Ice Wall": 2, "Hedge Fund": 1}, "behind the front card")
            con.execute("UPDATE corrections SET review = 'Read again earlier.' WHERE title = 'Ice Wall'")
        self.fix("r1c1", cards=1)  # the batch's number already: no more copies, nothing marked
        self.assertEqual(self.fixes()["Ice Wall"], (2, "Read again earlier."))
        self.fix("r1c1", cards=3)
        day = db.now()[:10]
        self.assertEqual(self.fixes(), {
            "Ice Wall": (2, f"Read again earlier. Copies in one Ice Wall pocket changed from 1 to 3 on {day}. Your change "
                            "of +2 was made before that, so it may now count twice."),
            "Hedge Fund": (1, "")})
        self.assertEqual(self.last_change()[1]["corrections_to_review"], ["Ice Wall"])
        with writing() as con:
            batches.write_corrections(con, self.name, {}, "", keep=["Ice Wall"])
        self.fix("r1c1", cards=None)  # fewer
        self.assertEqual(self.fixes()["Ice Wall"][1], f"Copies in one Ice Wall pocket changed from 3 to 1 on {day}. Your "
                                                      "change of +2 was made before that, so check it still adds the "
                                                      "copies you meant.")

    def test_a_new_reading_keeps_the_number_only_for_the_same_card(self):
        self.fix("r1c1", cards=3)
        self.fix("r1c3", cards=2)
        self.fix("r1c2", title="Ice Wall", cards=4)  # a hand fix: kept, and its number with it
        self.read({"P1": {"r1c1": "Ice Wall", "r1c2": "Enigma", "r1c3": "Enigma", "r1c4": ""}})
        self.assertEqual([self.pocket(p)["cards"] for p in ("r1c1", "r1c2", "r1c3")], [3, 4, None])
        self.assertEqual(self.copies(), {"Ice Wall": (3 + 4, 2), "Enigma": (1, 1)})
        action, detail = self.last_change()
        self.assertEqual((action, detail["own_cards_kept"], detail["own_cards_dropped"]), ("import-batch", 2, 1))

    def test_a_grid_moved_by_hand_rebuilds_when_only_the_copies_change(self):
        self.fix("r1c3", cards=3)  # Hedge Fund: 3
        with writing() as con:
            batches.write_corrections(con, self.name, {"Hedge Fund": -2}, "two traded")
        write_reading(self.slug, {"P1": {"r1c1": "Hedge Fund", "r1c2": "Ice Wall", "r1c3": "Ice Wall", "r1c4": ""}})
        with mock.patch.object(review, "run_step"):  # the same pockets per title, in other places
            self.assertEqual(review.place_again(self.name, self.slug), True)
        self.assertEqual(self.pocket("r1c3")["cards"], None)  # it holds Ice Wall now: its own number went
        self.assertEqual(self.copies(), {"Ice Wall": (2, 2)})  # Hedge Fund: 1 - 2, kept at 0

    def test_a_new_reading_that_drops_a_pockets_number_marks_a_correction_that_now_takes_off_too_much(self):
        self.fix("r1c3", cards=3)
        with writing() as con:
            batches.write_corrections(con, self.name, {"Hedge Fund": -2, "Ice Wall": -1}, "traded")
        self.read({"P1": {"r1c1": "Ice Wall", "r1c2": "Ice Wall", "r1c3": "", "r1c4": "Hedge Fund"}})
        self.assertEqual(self.fixes(), {
            "Hedge Fund": (-2, f"Read again on {db.now()[:10]}: the photos now show 1 (before: 3). Your change of -2 now "
                               "takes off more than that, so check it."),
            "Ice Wall": (-1, "")})  # the same copies as before
        self.assertEqual(self.last_change()[1]["corrections_to_review"], ["Hedge Fund"])

    def test_a_new_card_in_a_pocket_is_checked_against_both_titles(self):
        self.fix("r1c1", cards=3)  # Ice Wall: 3 + 1
        with writing() as con:
            batches.write_corrections(con, self.name, {"Ice Wall": -2, "Enigma": 1}, "")
        for title, how in (("Enigma", "once this pocket holds Enigma"), ("", "once this pocket is empty")):
            with self.assertRaises(ValueError) as e:
                self.fix("r1c1", title=title)
            self.assertEqual(str(e.exception), f"Ice Wall's change of -2 would take off more copies than the photos "
                                               f"show {how} (1). Change that correction first.")
        self.assertEqual(self.pocket("r1c1")["title"], "Ice Wall")
        day = db.now()[:10]
        self.fix("r1c2", title="Enigma")  # one card: Ice Wall still shows 3; Enigma gains one copy
        self.assertEqual(self.fixes()["Enigma"], (1, f"One pocket was changed to Enigma on {day}, adding 1. Your change "
                                                     "of +1 was made before that, so it may now count twice."))
        with writing() as con:
            batches.write_corrections(con, self.name, {"Ice Wall": 0}, "", keep=["Enigma"])
        self.fix("r1c1", title="Enigma")
        self.assertEqual(self.fixes()["Enigma"], (1, f"One pocket was changed to Enigma on {day}, adding 3. Your change "
                                                     "of +1 was made before that, so it may now count twice."))
        self.assertEqual(self.copies(), {"Enigma": (1 + 3 + 1, 2), "Hedge Fund": (1, 1)})

    def test_a_one_card_pocket_moved_off_a_title_is_checked_too(self):
        with writing() as con:
            batches.write_corrections(con, self.name, {"Hedge Fund": -1}, "traded")
        with self.assertRaises(ValueError) as e:
            self.fix("r1c3", title="Enigma")
        self.assertEqual(str(e.exception), "Hedge Fund's change of -1 would take off more copies than the photos show "
                                           "once this pocket holds Enigma (0). Change that correction first.")
        self.assertEqual(self.copies(), {"Ice Wall": (2, 2)})  # Hedge Fund: 1 - 1

    def test_a_confirmed_pocket_marks_its_titles_corrections_whatever_the_batch_number(self):
        with writing() as con:
            con.execute("UPDATE pockets SET read_state = 'review', title = '', read_title = 'Hedge Fund' "
                        "WHERE batch = ? AND pos IN ('r1c3', 'r1c4')", (self.slug,))
            db.count_pockets(con, self.slug)
            batches.write_corrections(con, self.name, {"Hedge Fund": 1}, "the photos missed it")
        day = db.now()[:10]
        for pos, per in (("r1c3", 1), ("r1c4", 2)):
            batches.set_pocket_cards(self.name, per)
            with writing() as con:
                batches.write_corrections(con, self.name, {}, "", keep=["Hedge Fund"])
            self.assertEqual(self.fix(pos, title="Hedge Fund"), True)  # Confirm
            self.assertEqual(self.fixes()["Hedge Fund"], (1, f"Hedge Fund in one pocket was confirmed on {day}, adding "
                                                             f"{per}. Your change of +1 was made before that, so it may "
                                                             "now count twice."))

    def test_counts_out_of_step_give_a_message_not_a_crash(self):
        with writing() as con:
            con.execute("DELETE FROM batch_cards WHERE batch = ?", (self.slug,))
            batches.write_corrections(con, self.name, {"Ice Wall": 1}, "")
        self.assertEqual(self.fix("r1c1", cards=3), True)
        with writing() as con:
            con.execute("DELETE FROM batch_cards WHERE batch = ?", (self.slug,))
        self.assertEqual(self.fix("r1c1", cards=None), True)  # 3 to 1, a positive correction and no row: no "photos show -2"
        self.assertEqual(self.pocket("r1c1")["cards"], None)


class UncheckedTest(BatchCase):
    """Unchecked cards: pockets the reading couldn't settle aren't counted until checked on the Review screen. The
    batches list gives each batch's, and the total across batches."""
    name, slug = "Unchecked Test", "unchecked-test"
    other, other_slug = "Unchecked Other", "unchecked-other"
    unread = "Unchecked Unread"

    def setUp(self):
        super().setUp()
        self.read({"P1": {"r1c1": "Ice Wall", "r1c2": "Hedge Fund", "r1c3": "Enigma", "r1c4": "Wotan"}})
        self.unsettle(self.slug, "r1c1", "r1c2")
        with writing() as con:  # flagged, but read: counted, so not unchecked
            con.execute("UPDATE pockets SET flag = 'the reads disagreed' WHERE batch = ? AND pos = 'r1c3'", (self.slug,))

    def tearDown(self):
        super().tearDown()
        for name in (self.other, self.unread):
            shutil.rmtree(paths.PHOTOS / name, ignore_errors=True)
        shutil.rmtree(paths.RUNS / self.other_slug, ignore_errors=True)
        with writing() as con:
            con.execute("DELETE FROM batches WHERE slug = ?", (self.other_slug,))

    def unsettle(self, slug, *pos):
        """Pockets the reading couldn't settle: to check, no card counted."""
        with writing() as con:
            con.execute(f"UPDATE pockets SET read_state = 'review', title = '', read_title = 'Ice Wall' "
                        f"WHERE batch = ? AND pos IN ({', '.join('?' * len(pos))})", (slug, *pos))
            db.count_pockets(con, slug)

    def counts(self, b):
        return b["unchecked"], b["unchecked_cards"], b["to_check"], b["cards"]

    def test_each_batch_at_one_and_three_cards_per_pocket(self):
        self.assertEqual(self.counts(self.listed()), (2, 2, 3, 2))  # to check: the two unchecked and the flagged one
        batches.set_pocket_cards(self.name, 3)
        self.assertEqual(self.counts(self.listed()), (2, 6, 3, 6))

    def test_a_checked_pocket_is_counted_not_unchecked(self):
        with writing() as con:
            review.write_pocket(con, self.name, {"photo": "P1", "pos": "r1c1", "title": "Ice Wall"})  # Confirm
            self.assertEqual(con.execute("SELECT fixed FROM pockets WHERE batch = ? AND pos = 'r1c1'",
                                         (self.slug,)).fetchone()[0], 1)
        self.assertEqual(self.counts(self.listed()), (1, 1, 3, 3))  # to check: Ice Wall's set, not read, is now one

    def test_the_total_across_batches(self):
        (paths.PHOTOS / self.other).mkdir()
        (paths.PHOTOS / self.unread).mkdir()  # not read yet: nothing unchecked
        write_reading(self.other_slug, {"P1": {"r1c1": "Hedge Fund", "r1c2": "Wotan"}})
        with writing() as con:
            db.import_batch(con, self.other_slug, self.other)
        self.unsettle(self.other_slug, "r1c2")
        batches.set_pocket_cards(self.other, 3)
        listed = batches.batches()
        self.assertEqual(self.counts(next(b for b in listed if b["name"] == self.other)), (1, 3, 2, 3))  # and Hedge Fund's set
        self.assertEqual(self.counts(next(b for b in listed if b["name"] == self.unread))[:2], (0, 0))
        both = [self.other, self.name]
        self.assertEqual(batches.unchecked_total(listed), {"unchecked": 3, "unchecked_cards": 2 + 3,
                                                           "unchecked_batches": 2, "unchecked_names": both})
        batches.set_pocket_cards(self.name, 3)
        total = {"unchecked": 3, "unchecked_cards": 6 + 3, "unchecked_batches": 2, "unchecked_names": both}
        self.assertEqual(batches.unchecked_total(batches.batches()), total)
        self.assertEqual(batches.unchecked_now(), total)  # the Decks page's: the same, from the database alone
        with writing() as con:
            for pos in ("r1c1", "r1c2"):
                review.write_pocket(con, self.name, {"photo": "P1", "pos": pos, "title": "Ice Wall"})
        total = {"unchecked": 1, "unchecked_cards": 3, "unchecked_batches": 1, "unchecked_names": [self.other]}
        self.assertEqual(batches.unchecked_total(batches.batches()), total)
        self.assertEqual(batches.unchecked_now(), total)


class PickSetTest(BatchCase):
    """A counted card whose set the reading missed (its title in several packs, no printing): one to check on the
    Review screen, but counted, so not unchecked. Picking its printing clears it; a title in one pack never is one."""
    name, slug = "Pick Set Test", "pick-set-test"

    def setUp(self):
        super().setUp()
        self.read({"P1": {"r1c1": "Ice Wall", "r1c2": "Wotan"}})   # Ice Wall: in several packs; Wotan: in one

    def pockets(self):
        return {k["pos"]: k for ph in review.batch_photos(self.name)["photos"] for k in ph["pockets"]}

    def test_in_to_check_and_the_photos_not_unchecked(self):
        b = self.listed()
        self.assertEqual((b["to_check"], b["unchecked"], b["unchecked_cards"], b["cards"]), (1, 0, 0, 2))
        ks = self.pockets()
        self.assertEqual((ks["r1c1"]["pick_set"], ks["r1c2"]["pick_set"]), (True, False))
        self.assertEqual(batches.unchecked_total([b])["unchecked"], 0)
        with reading() as con:
            self.assertEqual([u["title"] for u in suggest_sets.recognise(con, self.slug)["unsettled"]], ["Ice Wall"])

    def test_a_printing_not_of_the_title_still_counts(self):
        with writing() as con:
            con.execute("UPDATE pockets SET printing = '01110' WHERE batch = ? AND pos = 'r1c1'", (self.slug,))  # Hedge Fund's
        self.assertEqual(self.listed()["to_check"], 1)
        self.assertTrue(self.pockets()["r1c1"]["pick_set"])

    def test_picking_a_printing_clears_it_and_keeps_the_count(self):
        before = self.copies()
        with writing() as con:
            changed = review.write_pocket(con, self.name, {"photo": "P1", "pos": "r1c1", "title": "Ice Wall",
                                                           "printing": "01103", "note": ""})
        self.assertFalse(changed)   # the same card: nothing to rebuild
        self.assertEqual(self.copies(), before)
        self.assertEqual(self.listed()["to_check"], 0)
        self.assertFalse(self.pockets()["r1c1"]["pick_set"])

    def test_a_title_in_one_pack_never_is_one(self):
        for printing in ("", "01103", "nope"):
            self.assertFalse(nrdb.set_unknown("Wotan", printing))
        self.assertFalse(nrdb.set_unknown("No Such Card", ""))
        self.assertTrue(nrdb.set_unknown("Ice Wall", ""))
        self.assertFalse(nrdb.set_unknown("Ice Wall", "31077"))

    def test_a_flagged_pocket_counts_once(self):
        with writing() as con:
            con.execute("UPDATE pockets SET flag = 'the reads disagreed' WHERE batch = ? AND pos = 'r1c1'", (self.slug,))
        self.assertEqual(self.listed()["to_check"], 1)


class ShownLogTest(unittest.TestCase):
    """The processing log as a batch card shows it: the import's line in short, other lines as they are."""

    def test_the_import_line_in_short(self):
        self.assertEqual(batches.shown_log("imported 12 cards (9 titles) into the collection; decks rebuilt"), "Imported 9 cards")
        self.assertEqual(batches.shown_log("imported 2 cards (1 titles) into the collection; decks rebuilt"), "Imported 1 card")
        self.assertEqual(batches.shown_log("import failed: no pockets"), "import failed: no pockets")


class OwnedCardsTest(unittest.TestCase):
    """The Cards page's All list (pool.owned_cards): every card you own, its copies, and where they came from."""

    def setUp(self):
        self.con = fresh_db()
        for slug, name, photo in (("oc-one", "Binder One", {"r1c1": "Wotan", "r1c2": "Wotan", "r1c3": "Hedge Fund"}),
                                  ("oc-two", "Binder Two", {"r1c1": "Wotan", "r1c2": "Enigma"})):
            write_reading(slug, {"P1": photo})
            try:
                with self.con:
                    db.import_batch(self.con, slug, name)
            finally:
                shutil.rmtree(paths.RUNS / slug)
        with self.con:
            self.con.execute("INSERT INTO corrections (batch, title, change) VALUES ('oc-two', 'Enigma', 1)")
            collection.write_products(self.con, {"packs": {"sg": 1}, "prebuilts": {}})  # Sure Gamble, Hedge Fund
            collection.write_singles(self.con, {"Sure Gamble": 2, "Wotan": -1})
        self.rows = {r["title"]: r for r in pool.owned_cards(self.con)}

    def test_where_the_copies_came_from(self):
        self.assertEqual({t: (r["copies"], r["from"]) for t, r in self.rows.items()}, {
            "Wotan": (2, [{"batch": "oc-one", "name": "Binder One", "copies": 2, "hand": 0},   # seen in two binders,
                          {"batch": "oc-two", "name": "Binder Two", "copies": 1, "hand": 0},   # one taken off by hand
                          {"removed": -1}]),
            "Enigma": (2, [{"batch": "oc-two", "name": "Binder Two", "copies": 2, "hand": 1}]),   # a correction
            "Hedge Fund": (4, [{"batch": "oc-one", "name": "Binder One", "copies": 1, "hand": 0},   # the photos, plus
                               {"set": "sg", "name": "System Gateway", "copies": 3}]),   # a manually added set
            "Sure Gamble": (5, [{"set": "sg", "name": "System Gateway", "copies": 3}, {"added": 2}])})   # and two singles

    def test_the_sources_add_up_and_the_totals_match_the_card_pool(self):
        cp = pool.card_pool(self.con)
        self.assertEqual({t: r["copies"] for t, r in self.rows.items()}, {t: r["copies"] for t, r in cp.items()})
        for t, r in self.rows.items():
            self.assertEqual(sum(x["copies"] if "copies" in x else x.get("added", x.get("removed", 0)) for x in r["from"]),
                             r["copies"], t)
        self.assertEqual(self.rows["Enigma"]["faction"], pool.collection(self.con)["Enigma"]["faction"])

    def test_the_answer_has_the_headers_totals(self):
        j, s = collection.owned_cards(), collection.state()["summary"]
        self.assertEqual((j["titles"], j["cards"]), (s["titles"], s["cards"]))
        self.assertEqual(len(j["owned"]), j["titles"])


class BindersTest(unittest.TestCase):
    """The deck data carries each binder's name, for the Pull list."""

    def test_in_the_deck_data_by_their_names(self):
        con = fresh_db()
        with con:
            con.execute("INSERT INTO batches (slug, name) VALUES ('b', 'B'), ('my-blue-folder', 'My blue folder')")
        r = decks.build(con, 99)
        self.assertEqual(r["binders"], {"b": "B", "my-blue-folder": "My blue folder"})
        js = r["js"].decode()
        self.assertEqual(json.loads(js[js.index("window.BINDERS = ") + 17:-2]), r["binders"])


class OwnedTest(unittest.TestCase):
    """What you own: the photos' copies, plus a manually added set's, plus the copies manually added or removed. Nothing
    is shared out between them."""

    def setUp(self):
        self.con = fresh_db()
        self.core = {c["title"]: c["quantity"] for c in nrdb.cards() if c["pack_code"] == "core"}

    def save(self, packs=None, singles=None):
        with self.con:
            collection.write_products(self.con, {"packs": packs or {}, "prebuilts": {}})
            collection.write_singles(self.con, singles or {})

    def test_sets_binders_and_singles(self):
        self.save({"core": 2}, {"Wotan": 1, "Hedge Fund": -1})
        write_reading("owned-test", {"P1": {"r1c1": "Wotan", "r1c2": "Wotan", "r1c3": "Snare!"}})
        try:
            with self.con:
                db.import_batch(self.con, "owned-test")
        finally:
            shutil.rmtree(paths.RUNS / "owned-test")
        cp = pool.card_pool(self.con)
        self.assertEqual(cp["Hedge Fund"]["copies"], 2 * self.core["Hedge Fund"] - 1)  # the set, one removed
        self.assertEqual(cp["Wotan"]["copies"], 2 + 1)  # the pockets, and one added
        self.assertEqual(cp["Snare!"]["copies"], 2 * self.core["Snare!"] + 1)  # in core and in a pocket: both count
        self.assertEqual((cp["Snare!"]["seen"], cp["Snare!"]["parts"]),
                         (1, [("binder", "", 1), ("set", "core", 2 * self.core["Snare!"])]))
        self.assertEqual(pool.base_copies(self.con)["Snare!"], 2 * self.core["Snare!"] + 1)
        self.assertEqual(pool.base_copies(self.con)["Hedge Fund"], 2 * self.core["Hedge Fund"])  # before the singles
        self.assertEqual(cp["Wotan"]["parts"], [("binder", "", 2), ("added", "", 1)])
        self.assertNotIn("Wyrm", {t for t, r in cp.items() if r["side"] == "corp"})

    def test_set_checks_count_the_copies_you_said_you_have(self):
        self.save({"core": 1})
        with self.con:
            self.assertEqual(collection.write_checks(self.con, {"core": {"Hedge Fund": [1, "one lost"]}}), 1)
        self.assertEqual(pool.card_pool(self.con)["Hedge Fund"]["copies"], 1)
        with self.con:
            collection.write_checks(self.con, {"core": {"Hedge Fund": [None]}})  # back to a full set
        self.assertEqual(pool.card_pool(self.con)["Hedge Fund"]["copies"], self.core["Hedge Fund"])

    def test_bad_writes_are_refused(self):
        for packs, singles in (({"nope": 1}, {}), ({"core": 10}, {}), ({}, {"No Such Card": 1}), ({}, {"Wotan": 100})):
            with self.assertRaises(ValueError), self.con:
                collection.write_products(self.con, {"packs": packs, "prebuilts": {}})
                collection.write_singles(self.con, singles)
        with self.assertRaises(ValueError), self.con:
            collection.write_checks(self.con, {"core": {"Hedge Fund": [1]}})  # core isn't owned
        self.assertEqual(pool.card_pool(self.con), {})



class SinglesBySetTest(unittest.TestCase):
    """Copies manually added per card and set: the singles editor's rows, and adding from Cards → Missing."""

    def setUp(self):
        self.con = fresh_db()

    def rows(self):
        return {(r["title"], r["code"]): r["copies"] for r in self.con.execute("SELECT * FROM singles")}

    def logged(self, action):
        return [json.loads(r[0]) for r in self.con.execute("SELECT detail FROM changes WHERE action = ? ORDER BY id",
                                                           (action,))]

    def test_a_cards_rows_add_up_and_the_editor_keeps_the_ones_with_a_set(self):
        with self.con:
            collection.write_singles(self.con, [{"title": "Hedge Fund", "set": "core", "copies": 2},
                                                {"title": "Hedge Fund", "set": "sg", "copies": 1},
                                                {"title": "Hedge Fund", "copies": -1}])
        self.assertEqual(self.rows(), {("Hedge Fund", "core"): 2, ("Hedge Fund", "sg"): 1, ("Hedge Fund", ""): -1})
        hf = pool.card_pool(self.con)["Hedge Fund"]
        self.assertEqual((hf["copies"], hf["parts"]), (2, [("removed", "", -1), ("added", "core", 2), ("added", "sg", 1)]))
        with self.con:
            collection.write_singles(self.con, {"Hedge Fund": 3, "Wotan": 1})  # the editor's {title: copies}: no set
        self.assertEqual(self.rows(), {("Hedge Fund", "core"): 2, ("Hedge Fund", "sg"): 1, ("Hedge Fund", ""): 3,
                                       ("Wotan", ""): 1})
        with self.con:
            collection.write_singles(self.con, {})
        self.assertEqual(self.rows(), {("Hedge Fund", "core"): 2, ("Hedge Fund", "sg"): 1})
        self.assertEqual(len(self.logged("singles")), 3)

    def test_a_set_the_card_doesnt_come_in_is_refused(self):
        for table, error in (([{"title": "Hedge Fund", "set": "st", "copies": 1}], "Hedge Fund doesn't come in that set"),
                             ([{"title": "Hedge Fund", "set": "nope", "copies": 1}], "Hedge Fund doesn't come in that set"),
                             ([{"title": "Wotan", "set": "st", "copies": 1}, {"title": "Wotan", "set": "st", "copies": 2}],
                              "Wotan is listed twice for one set"),
                             ([{"title": "Wotan", "set": "st", "copies": 100}], "copies for Wotan must be -99 to 99")):
            with self.assertRaises(ValueError) as e, self.con:
                collection.write_singles(self.con, table)
            self.assertEqual(str(e.exception), error)
        self.assertEqual(self.rows(), {})

    def test_a_row_moved_to_a_set_and_rows_joined_as_the_page_sends_them(self):
        with self.con:
            collection.write_singles(self.con, [{"title": "Enigma", "set": "", "copies": 2},
                                                {"title": "Enigma", "set": "core", "copies": 3},
                                                {"title": "Wotan", "set": "", "copies": 1}])
        before = pool.card_pool(self.con)["Enigma"]["copies"]
        with self.con:  # the page moved Enigma's row with no set to core, joining the one there; Wotan to st
            collection.write_singles(self.con, [{"title": "Enigma", "set": "core", "copies": 5},
                                                {"title": "Wotan", "set": "st", "copies": 1}])
        self.assertEqual(self.rows(), {("Enigma", "core"): 5, ("Wotan", "st"): 1})
        self.assertEqual(pool.card_pool(self.con)["Enigma"]["copies"], before)  # moving copies changes no total
        last = self.logged("singles")[-1]
        self.assertEqual(([(r["code"], r["copies"]) for r in last["before"]], [(r["code"], r["copies"]) for r in last["after"]]),
                         ([("", 2), ("core", 3), ("", 1)], [("core", 5), ("st", 1)]))

    def test_each_row_stays_within_minus_99_to_99(self):
        with self.con:
            collection.write_singles(self.con, [{"title": "Enigma", "set": "core", "copies": 99},
                                                {"title": "Enigma", "set": "su21", "copies": -99}])
        self.assertEqual(self.rows(), {("Enigma", "core"): 99, ("Enigma", "su21"): -99})
        for n in (100, -100):
            with self.assertRaises(ValueError) as e, self.con:
                collection.write_singles(self.con, [{"title": "Enigma", "set": "core", "copies": n}])
            self.assertEqual(str(e.exception), "copies for Enigma must be -99 to 99")
        self.assertEqual(self.rows(), {("Enigma", "core"): 99, ("Enigma", "su21"): -99})

    def test_a_card_cant_be_owned_fewer_than_0_times(self):
        with self.con:
            collection.write_products(self.con, {"packs": {"sg": 1}, "prebuilts": {}})  # 3 Hedge Fund
            collection.write_singles(self.con, [{"title": "Hedge Fund", "set": "sg", "copies": -2},
                                                {"title": "Hedge Fund", "set": "", "copies": -1}])  # 0: allowed
        for table in ([{"title": "Hedge Fund", "set": "sg", "copies": -4}], [{"title": "Wotan", "set": "", "copies": -1}],
                      {"Wotan": -1}):
            with self.assertRaises(ValueError) as e, self.con:
                collection.write_singles(self.con, table)
            self.assertEqual(str(e.exception), f"{table[0]['title'] if isinstance(table, list) else 'Wotan'}: "
                                               "you'd own fewer than 0 copies.")
        self.assertEqual(self.rows(), {("Hedge Fund", "sg"): -2, ("Hedge Fund", ""): -1})
        with self.con:  # a card already below 0 (from before this check) whose rows don't change: saved as it is
            self.con.execute("INSERT INTO singles (title, code, copies, updated_at) VALUES ('Wotan', '', -2, 'then')")
            collection.write_singles(self.con, [{"title": "Wotan", "set": "", "copies": -2},
                                                {"title": "Enigma", "set": "core", "copies": 1}])
        self.assertEqual(self.rows()[("Wotan", "")], -2)

    def test_adding_from_missing(self):
        with self.con:
            self.assertEqual(collection.add_missing(self.con, [{"title": "Enigma", "set": "core", "copies": 2},
                                                               {"title": "Enigma", "set": "su21", "copies": 3},
                                                               {"title": "Wyrm", "set": "core", "copies": 1}]), (2, 6))
            collection.add_missing(self.con, [{"title": "Enigma", "set": "core", "copies": 1}])  # adds to the row
        self.assertEqual(self.rows(), {("Enigma", "core"): 3, ("Enigma", "su21"): 3, ("Wyrm", "core"): 1})
        self.assertEqual(pool.card_pool(self.con)["Enigma"]["copies"], 6)
        last = self.logged("missing-add")[-1]
        self.assertEqual((last["added"], [r["copies"] for r in last["before"]], [r["copies"] for r in last["after"]]),
                         ([{"title": "Enigma", "code": "core", "copies": 1}], [2], [3]))

    def test_adding_to_copies_manually_removed_can_bring_them_back_to_none(self):
        with self.con:
            collection.write_products(self.con, {"packs": {"sg": 1}, "prebuilts": {}})
            collection.write_singles(self.con, [{"title": "Hedge Fund", "set": "sg", "copies": -1}])
            collection.add_missing(self.con, [{"title": "Hedge Fund", "set": "sg", "copies": 1}])
        self.assertEqual(self.rows(), {})

    def test_a_big_set_can_be_filled(self):  # four boxes of a card with 3 a box: 12 missing, one add
        with self.con:
            self.assertEqual(collection.add_missing(self.con, [{"title": "Hedge Fund", "set": "core", "copies": 12}]), (1, 12))
            collection.add_missing(self.con, [{"title": "Hedge Fund", "set": "core", "copies": 87}])
        self.assertEqual(self.rows(), {("Hedge Fund", "core"): 99})

    def test_bad_adds_are_refused_and_change_nothing(self):
        hf = {"title": "Hedge Fund", "set": "core"}
        for items, error in (([{**hf, "set": "st", "copies": 1}], "Hedge Fund doesn't come in that set"),
                             ([{"title": "Hedge Fund", "copies": 1}], "Pick a set for Hedge Fund."),
                             ([{**hf, "copies": 0}], "copies for Hedge Fund must be 1 to 99"),
                             ([{**hf, "copies": 100}], "copies for Hedge Fund must be 1 to 99"),
                             ([{**hf, "copies": "2"}], "copies for Hedge Fund must be 1 to 99"),
                             ([{**hf, "title": "No Such Card", "copies": 1}], "no card called 'No Such Card'"),
                             ([{**hf, "copies": 50}, {**hf, "copies": 50}], "Hedge Fund in Core Set: 99 manually "
                                                                            "added copies at most"),
                             ([], "send the cards to add: [{title, set, copies}]")):
            with self.assertRaises(ValueError) as e, self.con:
                collection.add_missing(self.con, items)
            self.assertEqual(str(e.exception), error)
        self.assertEqual((self.rows(), self.logged("missing-add")), ({}, []))


if __name__ == "__main__":
    unittest.main()
