"""Sets recognised from the photos alone (suggest_sets.recognise): printings counted in their packs, pockets whose
printing isn't known counted in a pack the photos support, which packs make a set and how many boxes, the missing
cards (less the copies manually added in that set), the singles; and that it only reads. On the test card data: Wyrm is printed only in core, Wotan only in st."""
import json, os, subprocess, sys, tempfile, unittest
from pathlib import Path
from unittest import mock

import support
import db, nrdb, suggest_sets


class RecogniseTest(unittest.TestCase):
    def setUp(self):
        self.path = Path(tempfile.mkdtemp(dir=support.TMP)) / "t.db"
        self.con = db.connect(self.path)
        self.code = {(c["pack_code"], c["title"]): c["code"] for c in nrdb.cards()}

    def tearDown(self):
        self.con.close()

    def batch(self, slug, pockets, per=1):
        """A read batch with per cards per pocket; pockets: (title, pack its printing is from or None, own cards or
        None), each counted (voted)."""
        with self.con:
            self.con.execute("INSERT INTO batches (slug, name, imported_at, pocket_cards) VALUES (?, ?, '2026-12-01', ?)",
                             (slug, slug.title(), per))
            for i, (title, pack, cards) in enumerate(pockets):
                self.con.execute("INSERT INTO pockets (batch, photo, pos, read_state, title, printing, cards) "
                                 "VALUES (?, 'P1', ?, 'voted', ?, ?, ?)",
                                 (slug, f"r1c{i + 1}", title, self.code[pack, title] if pack else "", cards))

    def sets(self, r):
        return {s["code"]: s for s in r["sets"]}

    def singles(self, r):
        return {(x["title"], x["pack"], x["beyond_set"]): x["copies"] for x in r["singles"]}

    def test_printings_count_in_their_pack_and_one_or_two_cards_of_a_pack_are_singles(self):
        self.batch("b1", [("Wyrm", None, None), ("Corroder", "core", None), ("Diesel", "core", None),
                          ("Snare!", "core", None), ("Ice Wall", "core", None),  # 5 of core's 10 titles: a set
                          ("Enigma", "su21", None), ("Wotan", None, None),
                          ("Sure Gamble", "sg", None), ("Hedge Fund", "sg", None)])  # 2 of sg: singles
        r = suggest_sets.recognise(self.con)
        self.assertEqual((r["pockets"], r["copies"], r["settled"], r["unsettled"]), (9, 9, 9, []))
        self.assertEqual(list(self.sets(r)), ["core"])
        core = self.sets(r)["core"]
        self.assertEqual((core["name"], core["cycle"], core["count"], core["titles"], core["titles_seen"],
                          core["settled_titles"], core["unique_titles"]), ("Core Set", "core", 1, 10, 5, 5, 1))
        self.assertEqual(self.singles(r), {("Enigma", "su21", False): 1, ("Wotan", "st", False): 1,
                                           ("Sure Gamble", "sg", False): 1, ("Hedge Fund", "sg", False): 1})

    def test_a_printing_the_card_data_no_longer_has_is_not_known_and_nothing_breaks(self):
        self.batch("b1", [("Ice Wall", "core", None), ("Hedge Fund", "core", None)])
        full = nrdb.cards()
        older = [c for c in full if c["code"] != self.code["core", "Ice Wall"]]   # the read recognise makes
        reads = iter([older])
        with mock.patch.object(nrdb, "cards", side_effect=lambda: next(reads, full)):   # then a refresh adds it back
            r = suggest_sets.recognise(self.con)
        self.assertEqual([u["title"] for u in r["unsettled"]], ["Ice Wall"])
        self.assertFalse(nrdb.set_unknown("Ice Wall", self.code["core", "Ice Wall"]))   # by the latest data: known
        self.assertTrue(nrdb.set_unknown("Ice Wall", self.code["core", "Ice Wall"], nrdb.title_index(older)))

    def test_one_box_its_missing_cards_and_copies_beyond_it(self):
        self.batch("b1", [("Diesel", "core", None), ("Snare!", "core", None), ("Ice Wall", "core", None),
                          ("Hedge Fund", "core", None), ("Wyrm", None, None)], per=3)  # Wyrm: 3, a box holds 2
        r = suggest_sets.recognise(self.con)
        core = self.sets(r)["core"]
        self.assertEqual((core["count"], core["box_ratio"]), (1, 1.0))
        self.assertEqual({m["title"]: (m["copies"], m["holds"], m["seen"]) for m in core["missing"]},
                         {"Corroder": (2, 2, 0), "Gabriel Santiago: Consummate Professional": (1, 1, 0),
                          "Sure Gamble": (3, 3, 0), "Jinteki: Personal Evolution": (1, 1, 0), "Enigma": (3, 3, 0)})
        self.assertEqual((core["copies_full"], core["copies_seen"], core["missing_copies"]), (24, 14, 10))
        self.assertEqual({m["title"]: m["faction"] for m in core["missing"]}["Corroder"], "anarch")  # for the Missing list
        self.assertEqual(self.singles(r), {("Wyrm", "core", True): 1})

    def test_two_boxes_from_own_pocket_numbers_and_the_cards_behind_the_front_one(self):
        self.batch("b1", [("Diesel", "core", None), ("Diesel", "core", None), ("Snare!", "core", None),
                          ("Snare!", "core", None), ("Ice Wall", "core", 4), ("Ice Wall", "core", 2),
                          ("Hedge Fund", "core", None), ("Hedge Fund", "core", None),  # 3 a pocket: 6, two boxes
                          ("Wyrm", None, 4), ("Enigma", "core", 1)], per=3)
        r = suggest_sets.recognise(self.con)
        core = self.sets(r)["core"]
        self.assertEqual((r["copies"], core["count"]), (3 * 6 + 4 + 2 + 4 + 1, 2))
        self.assertEqual({m["title"]: m["copies"] for m in core["missing"]},
                         {"Corroder": 4, "Gabriel Santiago: Consummate Professional": 2, "Sure Gamble": 6,
                          "Jinteki: Personal Evolution": 2, "Enigma": 5})
        self.assertEqual((core["copies_full"], core["copies_seen"], core["missing_copies"]), (48, 29, 19))
        self.assertEqual(r["singles"], [])  # every card behind a core Hedge Fund is a core one: none for core2 or sg

    def test_a_pocket_whose_printing_isnt_known_goes_to_a_set_the_photos_support_and_is_listed(self):
        self.batch("b1", [("Wyrm", None, None),  # one core title: not a set, but some evidence for core
                          ("Diesel", "core2", None), ("Snare!", "core2", None), ("Ice Wall", "core2", None),
                          ("Enigma", "core2", None),  # core2: a set
                          ("Jinteki: Personal Evolution", "sc19", None),
                          ("Gabriel Santiago: Consummate Professional", "sc19", None),  # two sc19 titles: not a set
                          ("Hedge Fund", None, None),  # core, core2, sc19, sg: core2, the set, not core, the oldest
                          ("Corroder", None, None)])  # core, sc19, su21: no set; sc19, the most titles, not core
        r = suggest_sets.recognise(self.con)
        self.assertEqual(list(self.sets(r)), ["core2"])
        self.assertEqual((r["settled"], [(u["title"], u["counted_in"], u["printed_in"], u["photo"], u["pos"], u["name"])
                                         for u in r["unsettled"]]),
                         (7, [("Hedge Fund", "core2", ["core", "core2", "sc19", "sg"], "P1", "r1c8", "B1"),
                              ("Corroder", "sc19", ["core", "sc19", "su21"], "P1", "r1c9", "B1")]))
        hf = next(m for m in self.sets(r)["core2"]["missing"] if m["title"] == "Hedge Fund")
        self.assertEqual((hf["copies"], hf["holds"], hf["seen"]), (2, 3, 1))  # the unsettled one counts there
        self.assertEqual(self.sets(r)["core2"]["titles_seen"], 5)
        self.assertEqual(self.singles(r), {("Wyrm", "core", False): 1, ("Jinteki: Personal Evolution", "sc19", False): 1,
                                           ("Gabriel Santiago: Consummate Professional", "sc19", False): 1,
                                           ("Corroder", None, False): 1})  # its printing isn't known

    def test_a_set_with_room_before_one_with_more_evidence(self):
        self.batch("b1", [("Wyrm", None, None), ("Corroder", "core", None), ("Diesel", "core", None),
                          ("Snare!", "core", None), ("Hedge Fund", "core", 3),  # core: 3 Hedge Fund, all it holds
                          ("Ice Wall", "core2", None), ("Enigma", "core2", None), ("Sure Gamble", "core2", None),
                          ("Hedge Fund", None, None)])
        r = suggest_sets.recognise(self.con)
        self.assertEqual(list(self.sets(r)), ["core", "core2"])
        self.assertEqual([u["counted_in"] for u in r["unsettled"]], ["core2"])
        self.assertEqual(r["singles"], [])

    def test_a_pocket_goes_where_there_is_room_for_all_its_copies(self):
        self.batch("b1", [("Wyrm", None, None), ("Corroder", "core", None), ("Diesel", "core", None),
                          ("Snare!", "core", None), ("Hedge Fund", "core", None),  # core: room for 2 more Hedge Fund
                          ("Ice Wall", "core2", None), ("Enigma", "core2", None), ("Sure Gamble", "core2", None),
                          ("Hedge Fund", None, 3)])  # 3 behind one front: core2, the set with room for all 3
        r = suggest_sets.recognise(self.con)
        self.assertEqual(list(self.sets(r)), ["core", "core2"])
        self.assertEqual([(u["counted_in"], u["copies"]) for u in r["unsettled"]], [("core2", 3)])
        self.assertEqual(r["singles"], [])

    def test_a_set_or_cycle_with_no_position_is_listed_last(self):
        packs = [{**p, "position": None} if p["code"] == "core" else p for p in nrdb.packs()]
        cycles = [{**c, "position": None} if c["code"] == "core" else c for c in nrdb.cycles()]
        self.batch("b1", [("Wyrm", None, None), ("Corroder", "core", None), ("Diesel", "core", None),
                          ("Snare!", "core", None), ("Ice Wall", "core2", None), ("Enigma", "core2", None),
                          ("Sure Gamble", "core2", None)])
        with mock.patch.object(nrdb, "packs", return_value=packs), mock.patch.object(nrdb, "cycles", return_value=cycles):
            r = suggest_sets.recognise(self.con)
        self.assertEqual(list(self.sets(r)), ["core2", "core"])

    def test_more_unsettled_copies_than_the_sets_hold_are_singles(self):
        self.batch("b1", [("Wyrm", None, None), ("Corroder", "core", None), ("Diesel", "core", None),
                          ("Snare!", "core", None), ("Hedge Fund", None, 4)])
        r = suggest_sets.recognise(self.con)
        self.assertEqual(r["unsettled"][0]["counted_in"], "core")
        self.assertEqual(self.singles(r), {("Hedge Fund", None, True): 1})

    def test_only_counted_pockets_and_one_batch_when_asked(self):
        self.batch("b1", [("Wotan", None, None)])
        self.batch("b2", [("Wyrm", None, 2)], per=1)
        with self.con:
            self.con.execute("INSERT INTO pockets (batch, photo, pos, read_state, title) "
                             "VALUES ('b1', 'P2', 'r1c1', 'review', 'Enigma')")  # not voted, not fixed: not counted
            self.con.execute("INSERT INTO pockets (batch, photo, pos, read_state, fixed, title, printing) "
                             "VALUES ('b1', 'P2', 'r1c2', 'empty', 1, 'Diesel', '20038')")  # a hand fix: counted
        r = suggest_sets.recognise(self.con)
        self.assertEqual((r["batch"], r["pockets"], r["copies"]), (None, 3, 4))
        self.assertEqual(self.singles(r), {("Wotan", "st", False): 1, ("Wyrm", "core", False): 2,
                                           ("Diesel", "core2", False): 1})
        r = suggest_sets.recognise(self.con, "b2")
        self.assertEqual((r["batch"], r["pockets"], self.singles(r)), ("b2", 1, {("Wyrm", "core", False): 2}))

    def add(self, *rows):
        """Copies manually added: (title, set code, copies)."""
        with self.con:
            self.con.executemany("INSERT INTO singles (title, code, copies, updated_at) VALUES (?, ?, ?, 'now')", rows)

    ONE_CORE = [("Diesel", "core", None), ("Snare!", "core", None), ("Ice Wall", "core", None),
                ("Hedge Fund", "core", None), ("Wyrm", None, None)]   # 3 a pocket: one core box, Wyrm one beyond it

    def test_copies_manually_added_with_a_set_fill_its_gaps_and_are_reported_as_added(self):
        self.batch("b1", self.ONE_CORE, per=3)
        self.add(("Enigma", "core", 2), ("Corroder", "core", 5), ("Sure Gamble", "core", 3),  # Corroder: 2 fit
                 ("Wyrm", "core", 1), ("Enigma", "su21", 3))   # Wyrm: no gap; su21 isn't a set in the photos
        r = suggest_sets.recognise(self.con)
        core = self.sets(r)["core"]
        self.assertEqual({m["title"]: (m["copies"], m["holds"], m["seen"], m["added"]) for m in core["missing"]},
                         {"Gabriel Santiago: Consummate Professional": (1, 1, 0, 0),
                          "Jinteki: Personal Evolution": (1, 1, 0, 0), "Enigma": (1, 3, 0, 2)})
        self.assertEqual((core["copies_full"], core["copies_seen"], core["copies_added"], core["missing_copies"]),
                         (24, 14, 7, 3))
        self.assertEqual((list(self.sets(r)), core["count"]), (["core"], 1))
        self.assertEqual({m["title"]: m["sets"] for m in core["missing"]}["Enigma"],
                         ["core", "core2", "sc19", "su21"])  # every set it comes in, in release order
        self.assertEqual(self.singles(r), {("Wyrm", "core", True): 1})   # the photos' singles: as they were
        one = self.sets(suggest_sets.recognise(self.con, "b1"))["core"]  # one batch's: the photos alone
        self.assertEqual((one["copies_added"], one["missing_copies"]), (0, 10))

    def test_a_set_whose_gaps_are_all_filled_by_copies_manually_added_misses_nothing(self):
        self.batch("b1", self.ONE_CORE, per=3)
        self.add(*[(m["title"], "core", m["copies"]) for m in self.sets(suggest_sets.recognise(self.con))["core"]["missing"]])
        core = self.sets(suggest_sets.recognise(self.con))["core"]
        self.assertEqual((core["copies_seen"], core["copies_added"], core["copies_full"], core["missing_copies"],
                          core["missing"]), (14, 10, 24, 0, []))

    def test_a_set_isnt_discovered_and_has_no_more_boxes_from_copies_manually_added(self):
        self.batch("b1", [("Corroder", "core", None), ("Diesel", "core", None)])   # two core titles: not a set
        self.add(*[(t, "core", 9) for t in ("Ice Wall", "Snare!", "Enigma", "Wyrm", "Hedge Fund")])
        self.assertEqual(suggest_sets.recognise(self.con)["sets"], [])
        self.batch("b2", self.ONE_CORE, per=3)
        core = self.sets(suggest_sets.recognise(self.con))["core"]
        self.assertEqual((core["count"], core["box_ratio"]), (1, 1.0))

    def test_copies_manually_added_with_no_set_or_manually_removed_fill_nothing(self):
        self.batch("b1", self.ONE_CORE, per=3)
        self.add(("Enigma", "", 3), ("Sure Gamble", "core", -2))
        core = self.sets(suggest_sets.recognise(self.con))["core"]
        self.assertEqual((core["copies_added"], core["missing_copies"]), (0, 10))
        self.assertEqual({m["title"]: m["copies"] for m in core["missing"]}["Enigma"], 3)

    def test_it_only_reads(self):
        self.batch("b1", [("Wyrm", None, None), ("Corroder", "core", None), ("Diesel", "core", None),
                          ("Snare!", "core", None), ("Hedge Fund", None, None)])
        before = self.con.total_changes
        want = suggest_sets.recognise(self.con)
        self.assertEqual(self.con.total_changes, before)
        self.assertEqual(self.con.execute("SELECT count(*) FROM changes").fetchone()[0], 0)
        ro = db.read_only(self.path)  # a connection that can't write gets the same
        try:
            self.assertEqual(suggest_sets.recognise(ro), want)
            with self.assertRaises(Exception):
                ro.execute("DELETE FROM pockets")
        finally:
            ro.close()
        with self.assertRaises(FileNotFoundError):
            db.read_only(self.path.with_name("none.db"))

    def set_schema(self, version):
        with self.con:
            self.con.execute("UPDATE meta SET value = ? WHERE key = 'schema_version'", (str(version),))

    def test_another_schema_version_is_refused(self):
        env = {**os.environ, "NETDECKER_DB": str(self.path)}
        run = [sys.executable, "-I", str(support.CAT / "suggest_sets.py"), "--photos"]
        for version, words in ((db.SCHEMA_VERSION - 1, "from an older Netdecker"),
                               (db.SCHEMA_VERSION + 1, "from a newer Netdecker")):
            self.set_schema(version)
            with self.assertRaisesRegex(RuntimeError, words):
                db.read_only(self.path)
            out = subprocess.run(run, env=env, capture_output=True, text=True)
            self.assertEqual((out.returncode, out.stdout), (1, ""))
            self.assertIn(words, out.stderr)
            self.assertNotIn("Traceback", out.stderr)
        self.set_schema(db.SCHEMA_VERSION)
        db.read_only(self.path).close()

    def test_a_copy_in_a_folder_it_cant_write_to(self):
        self.batch("b1", [("Wotan", None, None)])
        want = suggest_sets.recognise(self.con)
        self.con.close()  # the last connection: the -wal and -shm files go
        folder = self.path.parent
        self.assertEqual(sorted(f.name for f in folder.iterdir()), ["t.db"])
        folder.chmod(0o555)
        try:
            ro = db.read_only(self.path)
            self.assertEqual(suggest_sets.recognise(ro), want)
            ro.close()
        finally:
            folder.chmod(0o755)
        self.con = db.connect(self.path)

    def test_a_batch_it_doesnt_have_is_an_error(self):
        self.batch("b1", [("Wotan", None, None)])
        env = {**os.environ, "NETDECKER_DB": str(self.path)}
        out = subprocess.run([sys.executable, "-I", str(support.CAT / "suggest_sets.py"), "--photos", "nope"], env=env,
                             capture_output=True, text=True)
        self.assertEqual((out.returncode, out.stdout), (1, ""))
        self.assertIn("no batch 'nope'", out.stderr)
        self.assertNotIn("Traceback", out.stderr)

    def test_by_hand(self):
        self.batch("b1", [("Wyrm", None, None), ("Corroder", "core", None), ("Diesel", "core", None),
                          ("Snare!", "core", None), ("Hedge Fund", None, None), ("Wotan", None, None)])
        want = json.loads(json.dumps(suggest_sets.recognise(self.con)))
        env = {**os.environ, "NETDECKER_DB": str(self.path)}
        run = [sys.executable, "-I", str(support.CAT / "suggest_sets.py"), "--photos"]
        out = subprocess.run(run + ["--json"], env=env, capture_output=True, text=True, check=True).stdout
        self.assertEqual(json.loads(out), want)
        text = subprocess.run(run, env=env, capture_output=True, text=True, check=True).stdout
        self.assertIn("SET Core Set (core, Core Set) x1: 5/10 titles seen", text)
        self.assertIn("UNSETTLED B1 P1 r1c5: Hedge Fund x1, counted in core (printed in core, core2, sc19, sg)", text)
        self.assertIn("SINGLE Wotan x1 (Second Thoughts)", text)


if __name__ == "__main__":
    unittest.main()
