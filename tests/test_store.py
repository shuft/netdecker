"""The collection database: made and upgraded, a reading imported (hand fixes kept, corrections flagged), and what
you own worked out from sets, binders and singles; the Sets and Singles pages' writes."""
import csv, json, os, shutil, sqlite3, tempfile, time, unittest
from datetime import date, timedelta
from pathlib import Path
from unittest import mock

import support
import db, nrdb, paths, pool
from web import collection


def fresh_db():
    return db.connect(Path(tempfile.mkdtemp(dir=support.TMP)) / "t.db")


def write_reading(slug, photos, side="corp"):
    """A batch's reading as run-binder.sh leaves it: <slug>-pockets.json and <slug>-collection.csv.
    photos: {photo: {pos: title or ""}}, every titled pocket voted."""
    work = paths.RUNS / slug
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
        self.assertEqual(con.execute("SELECT value FROM meta WHERE key = 'schema_version'").fetchone()[0], "3")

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


class OwnedTest(unittest.TestCase):
    """What you own: a set's cards, binder singles (titles no owned set has), singles added or taken off."""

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
        self.assertEqual(cp["Hedge Fund"]["copies"], 2 * self.core["Hedge Fund"] - 1)
        self.assertEqual(cp["Wotan"]["copies"], 2 + 1)  # in no owned set: the pockets count, and one added
        self.assertEqual(cp["Snare!"]["copies"], 2 * self.core["Snare!"])  # in core: the set counts, not the pocket
        self.assertEqual(cp["Snare!"]["pockets_seen"], 1)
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
        for packs, singles in (({"nope": 1}, {}), ({"core": 10}, {}), ({}, {"No Such Card": 1}), ({}, {"Wotan": 10})):
            with self.assertRaises(ValueError), self.con:
                collection.write_products(self.con, {"packs": packs, "prebuilts": {}})
                collection.write_singles(self.con, singles)
        with self.assertRaises(ValueError), self.con:
            collection.write_checks(self.con, {"core": {"Hedge Fund": [1]}})  # core isn't owned
        self.assertEqual(pool.card_pool(self.con), {})


if __name__ == "__main__":
    unittest.main()
