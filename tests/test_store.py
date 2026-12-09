"""The collection database: made and upgraded, a reading imported (hand fixes kept, corrections flagged), a batch's
cards per pocket, and what you own worked out from sets, binders and singles; the Sets and Singles pages' writes."""
import csv, json, os, shutil, sqlite3, tempfile, time, unittest
from datetime import date, timedelta
from pathlib import Path
from unittest import mock

import support
import db, nrdb, paths, pool
from web import batches, collection
from web.common import BUSY, reading, writing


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
        self.assertEqual(con.execute("SELECT value FROM meta WHERE key = 'schema_version'").fetchone()[0], "4")
        self.assertEqual(pool.collection(con)["Hedge Fund"]["copies"], 3)
        with self.assertRaises(sqlite3.IntegrityError), con:
            con.execute("UPDATE batches SET pocket_cards = 5")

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


class PocketCardsTest(unittest.TestCase):
    """Cards per pocket: how many copies each counted pocket of a batch holds, set before or after it's read."""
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
                         f"Cards per pocket changed from 1 to 3 on {db.now()[:10]}. Your change of +2 was made before "
                         "that, so it may now count twice.")
        self.assertEqual(self.last_change()[1]["corrections_to_review"], ["Hedge Fund"])
        self.assertEqual(self.listed()["to_check"], 1)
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
        self.assertTrue(review["Hedge Fund"].startswith("Read again earlier. Cards per pocket changed from 1 to 2"),
                        review["Hedge Fund"])

    def test_a_bad_pocket_cards_file(self):
        f = paths.RUNS / self.slug / "pocket-cards.txt"
        f.parent.mkdir(parents=True)
        f.write_text("lots\n")
        self.assertEqual(self.listed()["pocket_cards"], 1)  # the list still works
        with self.assertRaisesRegex(ValueError, "cards per pocket must be 1 to 4, not 'lots'"):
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
            with self.assertRaisesRegex(ValueError, "being read"):
                batches.set_pocket_cards(self.name, 2)
        finally:
            BUSY.discard(self.name)
        self.assertFalse((paths.RUNS / self.slug).exists())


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
        self.assertEqual(cp["Snare!"]["seen"], 1)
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
