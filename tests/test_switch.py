"""Photos first: what you own counted from the photos, the manually added sets and the singles (pool.py); the switch
from the old rule (schema 7: switch.py): the sets and set checks moved out, the cards whose copies drop, the backup,
the read-only preview, putting a set back and hiding the notice; and the callers that changed with it."""
import json, os, sqlite3, subprocess, sys, tempfile, unittest
from pathlib import Path
from unittest import mock

import support
import db, decks, nrdb, pool, suggest_sets, switch
from web import collection

# A collection as schema 6 kept it: a binder showing Hedge Fund, Snare! and two Wotan; core and a pre-built deck owned,
# one set check (2 of core's 3 Hedge Fund); singles: an Enigma added in core, a Wotan removed.
V6_ROWS = """
INSERT INTO meta VALUES ('schema_version', '6');
INSERT INTO batches (slug, name, imported_at) VALUES ('b1', 'Binder One', '2026-01-01T10:00:00');
INSERT INTO batch_cards (batch, title, pockets) VALUES ('b1', 'Hedge Fund', 1), ('b1', 'Snare!', 1), ('b1', 'Wotan', 2);
INSERT INTO products (code, kind, count, name, evidence) VALUES ('core', 'pack', 1, 'Core Set', '11 unique seen'),
  ('2015-world-champion-corp-deck', 'prebuilt', 1, '2015 World Champion Corp Deck', 'user (collection editor)');
INSERT INTO set_checks (code, title, owned, note, updated_at) VALUES ('core', 'Hedge Fund', 2, 'one lost', '2026-01-02T10:00:00');
INSERT INTO singles (title, code, copies, note, updated_at) VALUES ('Enigma', 'core', 1, 'bought', '2026-01-03T10:00:00'),
  ('Wotan', '', -1, 'traded', '2026-01-04T10:00:00');
"""
# the old rule: core (Hedge Fund checked at 2) and the deck (3 Hedge Fund, 2 Enigma), the binder only for Wotan (in no
# set), then the singles; the new one: the binder and the singles only, until a set is put back
CLASSIC = {"Corroder": 2, "Wyrm": 2, "Gabriel Santiago: Consummate Professional": 1, "Diesel": 3, "Sure Gamble": 3,
           "Jinteki: Personal Evolution": 1, "Snare!": 3, "Ice Wall": 3, "Hedge Fund": 2 + 3, "Enigma": 3 + 2 + 1,
           "Wotan": 2 - 1}
AFTER = {"Hedge Fund": 1, "Snare!": 1, "Wotan": 1, "Enigma": 1}
DROPS = [{"title": "Enigma", "before": 6, "after": 1}, {"title": "Hedge Fund", "before": 5, "after": 1},
         {"title": "Diesel", "before": 3, "after": 0}, {"title": "Ice Wall", "before": 3, "after": 0},
         {"title": "Sure Gamble", "before": 3, "after": 0}, {"title": "Corroder", "before": 2, "after": 0},
         {"title": "Snare!", "before": 3, "after": 1}, {"title": "Wyrm", "before": 2, "after": 0},
         {"title": "Gabriel Santiago: Consummate Professional", "before": 1, "after": 0},
         {"title": "Jinteki: Personal Evolution", "before": 1, "after": 0}]


def schema_6():
    """db.SCHEMA as schema 6 had it: without the tables the switch moves rows to."""
    s = db.SCHEMA
    for table in ("products_before", "set_checks_before"):
        start = s.index(f"CREATE TABLE IF NOT EXISTS {table}")
        s = s[:start] + s[s.index(";", start) + 1:]
    assert "_before" not in s
    return s


def v6_database(folder=None, rows=V6_ROWS):
    """A schema 6 database file, closed, with nothing beside it."""
    folder = Path(folder or tempfile.mkdtemp(dir=support.TMP))
    path = folder / "t.db"
    con = sqlite3.connect(path)
    con.executescript(schema_6() + rows)
    con.commit()
    con.close()
    return path


def reopen(path):
    """db.connect as a new process would: its schema checked again."""
    db._ready.discard(str(Path(path).resolve()))
    return db.connect(path)


def copies(con):
    return {t: r["copies"] for t, r in pool.card_pool(con).items()}


class ModelTest(unittest.TestCase):
    """A card's copies: the photos' plus each manually added set's (trimmed by its set check) plus the singles."""

    def setUp(self):
        path = v6_database()
        con = sqlite3.connect(path)
        with con:  # schema 7 from the start: nothing to move, the rows below are photos-first ones
            con.execute("DELETE FROM products")
            con.execute("DELETE FROM set_checks")
        con.close()
        self.con = db.connect(path)

    def test_the_photos_alone(self):
        self.assertEqual(copies(self.con), AFTER)

    def test_a_set_adds_to_the_photos_and_nothing_is_shared_out(self):
        with self.con:
            collection.write_products(self.con, {"packs": {"core": 1}, "prebuilts": {}})
        got = copies(self.con)
        self.assertEqual((got["Hedge Fund"], got["Snare!"], got["Enigma"], got["Diesel"], got["Wotan"]),
                         (1 + 3, 1 + 3, 3 + 1, 3, 1))
        self.assertEqual(pool.card_pool(self.con)["Enigma"]["parts"], [("set", "core", 3), ("added", "core", 1)])

    def test_a_set_check_trims_its_set_and_only_its_set(self):
        with self.con:
            collection.write_products(self.con, {"packs": {"core": 1, "sg": 1}, "prebuilts": {}})
            collection.write_checks(self.con, {"core": {"Hedge Fund": [1, "two lost"], "Diesel": [0]}})
        cp = pool.card_pool(self.con)
        self.assertEqual(cp["Hedge Fund"]["parts"], [("binder", "", 1), ("set", "core", 1), ("set", "sg", 3)])
        self.assertEqual(cp["Hedge Fund"]["copies"], 5)
        self.assertNotIn("Diesel", cp)  # checked at 0: the set gives none
        self.assertEqual(pool.base_copies(self.con)["Hedge Fund"], 5)

    def test_singles_can_take_a_card_to_none(self):
        with self.con:
            collection.write_singles(self.con, [{"title": "Hedge Fund", "set": "", "copies": -1},
                                                {"title": "Wotan", "set": "", "copies": -2}])
        self.assertNotIn("Hedge Fund", copies(self.con))
        self.assertNotIn("Wotan", copies(self.con))  # 2 seen, 2 removed
        self.assertEqual(pool.base_copies(self.con)["Wotan"], 2)


class MigrationTest(unittest.TestCase):
    def setUp(self):
        self.path = v6_database()
        self.con = db.connect(self.path)

    def test_the_sets_and_set_checks_move_out_and_the_singles_stay(self):
        con = self.con
        self.assertEqual(db.schema_version(con), db.SCHEMA_VERSION)
        self.assertEqual(db.rows(con, "SELECT * FROM products") + db.rows(con, "SELECT * FROM set_checks"), [])
        moved = db.rows(con, "SELECT code, kind, count, name, evidence, moved_at FROM products_before ORDER BY rowid")
        at = moved[0]["moved_at"]
        self.assertEqual(moved, [
            {"code": "core", "kind": "pack", "count": 1, "name": "Core Set", "evidence": "11 unique seen", "moved_at": at},
            {"code": "2015-world-champion-corp-deck", "kind": "prebuilt", "count": 1,
             "name": "2015 World Champion Corp Deck", "evidence": "user (collection editor)", "moved_at": at}])
        self.assertEqual(db.rows(con, "SELECT * FROM set_checks_before"), [
            {"code": "core", "title": "Hedge Fund", "owned": 2, "note": "one lost", "updated_at": "2026-01-02T10:00:00",
             "moved_at": at}])
        self.assertEqual(db.rows(con, "SELECT title, code, copies FROM singles ORDER BY title"),
                         [{"title": "Enigma", "code": "core", "copies": 1}, {"title": "Wotan", "code": "", "copies": -1}])
        self.assertEqual(copies(con), AFTER)

    def test_the_drops_and_one_change_logged(self):
        r = switch.report(self.con)
        self.assertEqual((r["from_version"], r["drops"]), (6, DROPS))
        log = db.rows(self.con, "SELECT action, detail FROM changes")
        self.assertEqual([x["action"] for x in log], ["switch"])
        detail = json.loads(log[0]["detail"])
        self.assertEqual(([s["code"] for s in detail["sets"]], [(c["code"], c["title"], c["owned"]) for c in detail["checks"]],
                          detail["drops"]), (["core", "2015-world-champion-corp-deck"], [("core", "Hedge Fund", 2)], DROPS))

    def test_the_drops_are_the_old_count_against_the_new(self):
        old = sqlite3.connect(self.path.parent / "backups" / "t-before-switch.db")
        old.row_factory = sqlite3.Row
        self.assertEqual(switch.classic(old), CLASSIC)
        old.close()
        for d in DROPS:
            self.assertEqual((CLASSIC[d["title"]], AFTER.get(d["title"], 0)), (d["before"], d["after"]), d["title"])
        self.assertEqual({d["title"] for d in DROPS}, {t for t, n in CLASSIC.items() if AFTER.get(t, 0) < n})

    def test_the_database_as_it_was_is_kept(self):
        backup = self.path.parent / "backups" / "t-before-switch.db"
        old = sqlite3.connect(backup)
        self.assertEqual(old.execute("SELECT value FROM meta WHERE key = 'schema_version'").fetchone()[0], "6")
        self.assertIsNone(old.execute("SELECT 1 FROM sqlite_master WHERE name = 'products_before'").fetchone())
        self.assertEqual(old.execute("SELECT code, count FROM products ORDER BY rowid").fetchall(),
                         [("core", 1), ("2015-world-champion-corp-deck", 1)])
        self.assertEqual(old.execute("SELECT count(*) FROM set_checks").fetchone()[0], 1)
        old.close()
        self.assertEqual(list(backup.parent.glob("t-????-??-??.db")), [])  # not a day's copy: keep_day leaves it

    def test_a_backup_already_there_is_kept(self):
        path = v6_database()
        first = path.parent / "backups" / "t-before-switch.db"
        first.parent.mkdir()
        first.write_bytes(b"an earlier copy")
        db.connect(path).close()
        self.assertEqual(first.read_bytes(), b"an earlier copy")
        new = [f for f in first.parent.iterdir() if f != first]
        self.assertEqual(len(new), 1)
        self.assertRegex(new[0].name, r"^t-before-switch-\d{8}-\d{6}\.db$")
        old = sqlite3.connect(new[0])
        self.assertEqual(old.execute("SELECT count(*) FROM products").fetchone()[0], 2)
        old.close()

    def test_the_backup_is_made_before_anything_changes(self):
        start = schema_6().index("CREATE TABLE IF NOT EXISTS singles")
        schema5 = (schema_6()[:start] + "CREATE TABLE IF NOT EXISTS singles (title TEXT PRIMARY KEY, copies INTEGER NOT "
                   "NULL, note TEXT NOT NULL DEFAULT '', updated_at TEXT NOT NULL)" + schema_6()[schema_6().index(";", start):])
        path = Path(tempfile.mkdtemp(dir=support.TMP)) / "t.db"
        old = sqlite3.connect(path)
        old.executescript(schema5 + "INSERT INTO meta VALUES ('schema_version', '5');"
                          "INSERT INTO products (code, kind, count, name) VALUES ('core', 'pack', 1, 'Core Set');"
                          "INSERT INTO singles VALUES ('Wotan', 1, '', '2026-01-01T10:00:00');")
        old.commit()
        old.close()
        con = db.connect(path)
        self.assertEqual((db.schema_version(con), [r[0] for r in con.execute("SELECT code FROM products_before")]),
                         (db.SCHEMA_VERSION, ["core"]))
        old = sqlite3.connect(path.parent / "backups" / "t-before-switch.db")  # as schema 5 left it
        self.assertEqual(old.execute("SELECT value FROM meta WHERE key = 'schema_version'").fetchone()[0], "5")
        self.assertEqual([r[1] for r in old.execute("PRAGMA table_info(singles)")], ["title", "copies", "note", "updated_at"])
        self.assertEqual(old.execute("SELECT count(*) FROM sqlite_master WHERE name LIKE '%_before'").fetchone()[0], 0)
        old.close()

    def test_it_runs_once(self):
        con = reopen(self.path)
        self.assertEqual(con.execute("SELECT count(*) FROM changes WHERE action = 'switch'").fetchone()[0], 1)
        self.assertEqual(con.execute("SELECT count(*) FROM products_before").fetchone()[0], 2)
        with con:
            collection.write_products(con, {"packs": {"sg": 1}, "prebuilts": {}})
        con = reopen(self.path)
        self.assertEqual([r[0] for r in con.execute("SELECT code FROM products")], ["sg"])  # a new set stays
        self.assertEqual(con.execute("SELECT count(*) FROM products_before").fetchone()[0], 2)

    def test_a_new_database_has_nothing_to_move(self):
        path = Path(tempfile.mkdtemp(dir=support.TMP)) / "new.db"
        con = db.connect(path)
        self.assertEqual(db.schema_version(con), db.SCHEMA_VERSION)
        self.assertEqual((switch.report(con), switch.view(con)),
                         (None, {"at": None, "sets": [], "drops": [], "dismissed": False}))
        self.assertEqual(con.execute("SELECT count(*) FROM changes").fetchone()[0], 0)
        self.assertFalse((path.parent / "backups").exists())

    def test_a_schema_6_database_with_no_sets_has_nothing_to_move(self):
        path = v6_database(rows=V6_ROWS.split("INSERT INTO products")[0])
        con = db.connect(path)
        self.assertEqual((db.schema_version(con), switch.report(con)), (db.SCHEMA_VERSION, None))
        self.assertFalse((path.parent / "backups").exists())

    def test_without_the_card_data_the_sets_still_move(self):
        path = v6_database()
        with mock.patch.object(pool, "latest", side_effect=FileNotFoundError("no cards.json")):
            con = db.connect(path)
        self.assertEqual(con.execute("SELECT count(*) FROM products_before").fetchone()[0], 2)
        v = switch.view(con)
        self.assertEqual((v["drops"], v["drops_error"]), ([], "FileNotFoundError: no cards.json"))

    def test_the_view(self):
        v = switch.view(self.con)
        self.assertEqual(v, {"at": switch.report(self.con)["at"], "dismissed": False, "drops": DROPS, "sets": [
            {"code": "core", "name": "Core Set", "kind": "pack", "count": 1, "restored": False,
             "checks": [{"title": "Hedge Fund", "owned": 2, "note": "one lost"}]},
            {"code": "2015-world-champion-corp-deck", "name": "2015 World Champion Corp Deck", "kind": "prebuilt",
             "count": 1, "restored": False, "checks": []}]})


class RestoreTest(unittest.TestCase):
    def setUp(self):
        self.con = db.connect(v6_database())

    def test_a_set_back_with_its_set_checks(self):
        with self.con:
            back = switch.restore(self.con, ["core"])
        self.assertEqual(back, [{"code": "core", "kind": "pack", "count": 1, "name": "Core Set", "evidence": ""}])
        self.assertEqual(db.rows(self.con, "SELECT code, count, name, evidence FROM products"),
                         [{"code": "core", "count": 1, "name": "Core Set", "evidence": ""}])  # its old note cleared
        self.assertEqual(self.con.execute("SELECT evidence FROM products_before WHERE code = 'core'").fetchone()[0],
                         "11 unique seen")  # kept there, for the record
        self.assertEqual(db.rows(self.con, "SELECT code, title, owned, note FROM set_checks"),
                         [{"code": "core", "title": "Hedge Fund", "owned": 2, "note": "one lost"}])
        self.assertEqual(copies(self.con)["Hedge Fund"], 1 + 2)  # the photos, and the set as checked
        self.assertEqual(self.con.execute("SELECT count(*) FROM products_before").fetchone()[0], 2)  # kept
        self.assertEqual([s["restored"] for s in switch.view(self.con)["sets"]], [True, False])
        last = json.loads(self.con.execute("SELECT detail FROM changes WHERE action = 'switch-restore'").fetchone()[0])
        self.assertEqual(([s["code"] for s in last["sets"]], [c["title"] for c in last["checks"]]), (["core"], ["Hedge Fund"]))

    def test_a_check_made_since_is_kept(self):
        with self.con:
            self.con.execute("INSERT INTO set_checks (code, title, owned, note, updated_at) "
                             "VALUES ('core', 'Hedge Fund', 0, 'all gone', '2026-12-01T10:00:00')")
            switch.restore(self.con, ["core"])
        self.assertEqual(db.rows(self.con, "SELECT title, owned, note FROM set_checks"),
                         [{"title": "Hedge Fund", "owned": 0, "note": "all gone"}])
        last = json.loads(self.con.execute("SELECT detail FROM changes WHERE action = 'switch-restore'").fetchone()[0])
        self.assertEqual((last["checks"], [c["owned"] for c in last["checks_kept"]]), ([], [0]))

    def test_the_drops_are_worked_out_now(self):
        with self.con:
            switch.restore(self.con, ["core"])
        d = {x["title"]: (x["before"], x["after"]) for x in switch.view(self.con)["drops"]}
        self.assertEqual(d, {"Hedge Fund": (5, 1 + 2), "Enigma": (6, 1 + 3)})  # core's own cards are all back
        self.assertEqual(switch.report(self.con)["drops"], DROPS)  # the record as it was

    def test_refused_changing_nothing(self):
        with self.con:
            switch.restore(self.con, ["2015-world-champion-corp-deck"])
        for codes, error in ((["2015-world-champion-corp-deck"], "2015 World Champion Corp Deck is already manually added."),
                             (["core", "sg"], "'sg' isn't a set to put back"),
                             (["core", "core"], "core is listed twice"),
                             ([], 'send the sets to put back: {"codes": [code, …]}'),
                             ("core", 'send the sets to put back: {"codes": [code, …]}')):
            with self.assertRaises(ValueError) as e, self.con:
                switch.restore(self.con, codes)
            self.assertEqual(str(e.exception), error)
        self.assertEqual([r[0] for r in self.con.execute("SELECT code FROM products")], ["2015-world-champion-corp-deck"])
        self.assertEqual(self.con.execute("SELECT count(*) FROM set_checks").fetchone()[0], 0)

    def test_dismissed_once(self):
        with self.con:
            self.assertTrue(switch.dismiss(self.con))
        with self.con:
            self.assertFalse(switch.dismiss(self.con))
        self.assertTrue(switch.view(self.con)["dismissed"])
        self.assertEqual(self.con.execute("SELECT count(*) FROM changes WHERE action = 'switch-dismiss'").fetchone()[0], 1)
        new = db.connect(Path(tempfile.mkdtemp(dir=support.TMP)) / "new.db")
        with self.assertRaises(LookupError):
            switch.dismiss(new)


class PreviewTest(unittest.TestCase):
    def run_preview(self, *args):
        return subprocess.run([sys.executable, "-I", str(support.CAT / "switch.py"), "--preview", *map(str, args)],
                              capture_output=True, text=True)

    def test_it_changes_nothing(self):
        path = v6_database()
        before = (path.read_bytes(), path.stat().st_mtime_ns, sorted(os.listdir(path.parent)))
        out = self.run_preview(path, "--json")
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertEqual((path.read_bytes(), path.stat().st_mtime_ns, sorted(os.listdir(path.parent))), before)
        r = json.loads(out.stdout)
        self.assertEqual((r["schema"], r["done"], r["at"], r["drops"], r["stray_checks"]), (6, False, None, DROPS, []))
        self.assertEqual([(s["code"], s["count"], s["checks"]) for s in r["sets"]],
                         [("core", 1, [{"title": "Hedge Fund", "owned": 2, "note": "one lost"}]),
                          ("2015-world-champion-corp-deck", 1, [])])
        con = db.connect(path)  # the switch itself does what the preview said
        self.assertEqual(switch.report(con)["drops"], r["drops"])

    def test_as_text(self):
        path = v6_database()
        text = self.run_preview(path).stdout
        self.assertIn("schema 6. The switch to photos first would move\n2 sets and 1 set check:", text)
        self.assertIn("  Core Set (core) x1\n    set check: Hedge Fund: you have 2 (one lost)\n", text)
        self.assertIn("Cards whose copies would drop: 10 cards, 26 copies\n  Enigma: 6 -> 1\n  Hedge Fund: 5 -> 1\n", text)
        db.connect(path).close()
        text = self.run_preview(path).stdout
        self.assertRegex(text, rf"schema {db.SCHEMA_VERSION}, switched to photos first on \d{{4}}-\d\d-\d\dT[\d:]+: it "
                               r"moved\n2 sets")
        self.assertIn("Cards whose copies dropped: 10 cards", text)
        self.assertEqual(self.run_preview(Path(tempfile.mkdtemp(dir=support.TMP)) / "none.db").returncode, 1)
        fresh = Path(tempfile.mkdtemp(dir=support.TMP)) / "t.db"
        db.connect(fresh).close()
        self.assertEqual(self.run_preview(fresh).stdout, f"{fresh}: schema {db.SCHEMA_VERSION}, nothing was moved.\n")
        empty = v6_database(rows=V6_ROWS.split("INSERT INTO products")[0])
        self.assertEqual(self.run_preview(empty).stdout, f"{empty}: schema 6, nothing would be moved.\n")

    def test_a_database_with_changes_in_its_wal_file_is_refused(self):
        path = v6_database()
        con = sqlite3.connect(path)
        con.execute("PRAGMA journal_mode = WAL")
        con.execute("PRAGMA wal_autocheckpoint = 0")
        with con:
            con.execute("DELETE FROM singles")
        try:
            out = self.run_preview(path)
            self.assertEqual((out.returncode, out.stdout), (1, ""))
            self.assertIn("is open in the app, or wasn't closed cleanly: run this on a copy of a snapshot.", out.stderr)
            self.assertNotIn("Traceback", out.stderr)
        finally:
            con.close()

    def test_read_only_takes_an_older_schema_only_when_asked(self):
        path = v6_database()
        with self.assertRaisesRegex(RuntimeError, "from an older Netdecker"):
            db.read_only(path)
        ro = db.read_only(path, older=True, immutable=True)
        self.assertEqual(db.schema_version(ro), 6)
        ro.close()
        self.assertEqual(os.listdir(path.parent), ["t.db"])


class CallersTest(unittest.TestCase):
    """What changed with the count: the set dialog, the sets list, the Cards page's catalogue and the deck data."""

    def setUp(self):
        self.path = Path(tempfile.mkdtemp(dir=support.TMP)) / "t.db"
        self.con = sqlite3.connect(self.path)
        self.con.executescript(db.SCHEMA + V6_ROWS.replace("'schema_version', '6'", "'schema_version', '7'"))
        self.con.commit()
        self.con.close()
        self.con = db.connect(self.path)  # schema 7: core and the deck are manually added sets
        self.patch = mock.patch.object(db, "DB", self.path)
        self.patch.start()

    def tearDown(self):
        self.patch.stop()
        self.con.close()

    def test_the_set_dialog_and_the_sets_list(self):
        cards = {c["title"]: c for c in collection.set_cards("core")["cards"]}
        self.assertEqual(cards["Hedge Fund"], {"title": "Hedge Fund", "copies": 3, "owned": 2, "note": "one lost",
                                               "side": "corp", "faction": "neutral-corp", "type": "operation"})
        self.assertEqual(list(cards), sorted(cards))
        checks = collection.product_checks(self.con)  # a set isn't in a binder: every card not checked is to check
        self.assertEqual(checks["core"], {"to_check": 9, "missing": 1})
        self.assertEqual(checks["2015-world-champion-corp-deck"], {"to_check": 2, "missing": 0})

    def test_the_cards_catalogue(self):
        cards = {c["title"]: c for c in collection.cards_catalogue()}
        hf = cards["Hedge Fund"]
        self.assertEqual((hf["owned"], hf["base"], hf["seen"]), (1 + 2 + 3, 1 + 2 + 3, 1))
        self.assertEqual(hf["parts"], [("binder", "", 1), ("set", "core", 2), ("set", "2015-world-champion-corp-deck", 3)])
        self.assertNotIn("sources", hf)
        self.assertEqual((cards["Wotan"]["owned"], cards["Wotan"]["base"]), (1, 2))

    def test_the_deck_data(self):
        r = decks.build(self.con)
        cp = pool.card_pool(self.con)
        self.assertTrue(r["cards"])
        for t, e in r["cards"].items():
            self.assertEqual(e["owned"], cp[t]["copies"] if t in cp else 0, t)
            self.assertFalse({"sources", "confirmed", "seen"} & set(e), t)
        self.assertEqual((r["cards"]["Hedge Fund"]["binders"], r["cards"]["Hedge Fund"]["code"]), ("b1:1", "01110"))

    def test_the_deck_data_prints_a_card_as_in_a_set_the_photos_show(self):
        path = Path(tempfile.mkdtemp(dir=support.TMP)) / "t.db"
        con = db.connect(path)
        code = {(c["pack_code"], c["title"]): c["code"] for c in nrdb.cards()}
        self.assertEqual(decks.build(con, 99)["cards"]["Hedge Fund"]["code"], code["sg", "Hedge Fund"])  # the latest
        with con:  # five of core's cards, printed there: core is a set the photos show, and no set is manually added
            con.execute("INSERT INTO batches (slug, name, imported_at) VALUES ('b1', 'B1', '2026-12-01')")
            for i, t in enumerate(("Wyrm", "Corroder", "Diesel", "Snare!", "Ice Wall")):
                con.execute("INSERT INTO pockets (batch, photo, pos, read_state, title, printing) "
                            "VALUES ('b1', 'P1', ?, 'voted', ?, ?)", (f"r1c{i + 1}", t, code["core", t]))
            db.count_pockets(con, "b1")
        self.assertEqual([s["code"] for s in suggest_sets.recognise(con)["sets"]], ["core"])
        cards = decks.build(con, 99)["cards"]
        self.assertEqual((cards["Hedge Fund"]["code"], cards["Ice Wall"]["code"], cards["Wotan"]["code"]),
                         (code["core", "Hedge Fund"], code["core", "Ice Wall"], code["st", "Wotan"]))
        con.close()

    def test_a_batch_suggests_a_second_copy_of_a_set(self):
        with self.con:
            self.con.execute("INSERT INTO batch_cards (batch, title, pockets) VALUES ('b1', 'Diesel', 4)")
        extra = suggest_sets.suggest(self.con, "b1")["extra_copies"]
        self.assertEqual([(e["code"], e["titles"]) for e in extra], [("core", ["Diesel"])])  # 4 shown, core gives 3


class ServerTest(unittest.TestCase):
    """The API, on a server started on a schema 6 database: switched as it starts."""

    @classmethod
    def setUpClass(cls):
        folder = Path(tempfile.mkdtemp(prefix="netdecker-server-", dir=support.TMP))
        env = support.data_folder(folder)
        v6_database(folder).rename(env["NETDECKER_DB"])
        cls.srv = support.Server(env, folder)
        cls.fresh = support.Server()

    @classmethod
    def tearDownClass(cls):
        cls.srv.stop()
        cls.fresh.stop()

    def test_no_switch(self):
        self.assertEqual(self.fresh.ok("GET", "/api/switch"), {"at": None, "sets": [], "drops": [], "dismissed": False})
        self.assertEqual(self.fresh.post("/api/switch/dismiss", {})[:3:2], (409, {"error": "Nothing to dismiss."}))
        self.assertEqual(self.fresh.post("/api/switch/restore", {"codes": ["core"]})[:3:2],
                         (400, {"error": "'core' isn't a set to put back"}))

    def test_the_switch_a_set_put_back_and_the_notice_dismissed(self):
        j = self.srv.ok("GET", "/api/switch")
        self.assertRegex(j["at"], r"^\d{4}-\d\d-\d\dT")
        self.assertEqual((j["drops"], [s["code"] for s in j["sets"]], j["dismissed"]),
                         (DROPS, ["core", "2015-world-champion-corp-deck"], False))
        self.assertTrue((Path(self.srv.env["NETDECKER_DB"]).parent / "backups" / "test-before-switch.db").exists())
        cards = {c["title"]: c["owned"] for c in self.srv.ok("GET", "/api/cards")["cards"]}
        self.assertEqual({t: n for t, n in cards.items() if n}, AFTER)

        j = self.srv.ok("POST", "/api/switch/restore", {"codes": ["core"]})
        self.assertEqual((j["restored"], [s["restored"] for s in j["switch"]["sets"]]), (["core"], [True, False]))
        core = next(p for p in j["state"]["packs"] if p["code"] == "core")
        self.assertEqual((core["owned"], core["to_check"], core["missing"]), (1, 9, 1))
        self.assertEqual(self.srv.ok("GET", "/api/products/core/cards")["cards"][0].get("seen"), None)
        status, _, err = self.srv.post("/api/switch/restore", {"codes": ["core"]})
        self.assertEqual((status, err), (400, {"error": "Core Set is already manually added."}))
        self.assertEqual(self.srv.ok("GET", "/api/changes?limit=1")["changes"][0]["action"], "switch-restore")

        self.assertEqual(self.srv.ok("POST", "/api/switch/dismiss", {}), {"ok": True, "changed": True, "dismissed": True})
        self.assertEqual(self.srv.ok("POST", "/api/switch/dismiss", {})["changed"], False)
        self.assertTrue(self.srv.ok("GET", "/api/switch")["dismissed"])
        self.assertNotIn("Traceback", self.srv.log.read_text())


if __name__ == "__main__":
    unittest.main()
