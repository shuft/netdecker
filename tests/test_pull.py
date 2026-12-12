"""The Pull list's route (pull.py): one place in the binders to take each copy from, fewest binders then fewest pages;
saved when a deck is constructed, those pockets kept from other decks' routes until the binder is photographed again
or the deck deconstructed; and the API."""
import contextlib, io, json, re, shutil, subprocess, tempfile, unittest
from pathlib import Path
from unittest import mock

import support
import db, decks, paths, pool, pull, switch
from web import collection

CODES = {"Jinteki: Personal Evolution": "31050", "Hedge Fund": "30075", "Ice Wall": "31077", "Enigma": "31081",
         "Snare!": "31054", "Wotan": "04030"}
BEFORE, AFTER = "2000-01-01T10:00:00", "9000-01-01T10:00:00"  # photos read before any deck was constructed, and after


def held(*binders):
    """pockets() and page_numbers() for binders given as (slug, [page: [title or (title, copies), ...]]): pockets
    r1c1, r1c2… in each page's order."""
    pockets, pages = {}, {}
    for slug, ps in binders:
        for n, cards in enumerate(ps):
            pages[slug, f"P{n + 1}"] = n + 1
            for k, c in enumerate(cards):
                t, q = c if isinstance(c, tuple) else (c, 1)
                pockets[slug, f"P{n + 1}", f"r1c{k + 1}"] = [t, q]
    return pockets, pages


def by_place(route):
    """{(batch, photo): {title: copies}} from a route."""
    out = {}
    for b, ph, _, t, n in route:
        out.setdefault((b, ph), {}).setdefault(t, 0)
        out[b, ph][t] += n
    return out


def taken(route):
    out = {}
    for *_, t, n in route:
        out[t] = out.get(t, 0) + n
    return out


class PlanTest(unittest.TestCase):
    def test_the_same_collection_gives_the_same_route(self):
        pockets, pages = held(("a", [["Hedge Fund", "Ice Wall"], ["Hedge Fund"]]), ("b", [["Hedge Fund", "Ice Wall"]]))
        need = {"Hedge Fund": 2, "Ice Wall": 1}
        first = pull.plan(need, pockets, pages)
        shuffled = dict(reversed(list(pockets.items())))
        self.assertEqual(pull.plan(dict(reversed(list(need.items()))), shuffled, pages), first)
        self.assertEqual(first, [("a", "P1", "r1c1", "Hedge Fund", 1), ("a", "P1", "r1c2", "Ice Wall", 1),
                                 ("a", "P2", "r1c1", "Hedge Fund", 1)])

    def test_fewest_binders(self):
        """b holds the whole deck: nothing from a, though a comes first and holds some of it."""
        pockets, pages = held(("a", [["Hedge Fund", "Ice Wall"]]),
                              ("b", [["Hedge Fund", "Hedge Fund"], ["Ice Wall", "Hedge Fund", "Ice Wall"]]))
        route = pull.plan({"Hedge Fund": 3, "Ice Wall": 2}, pockets, pages)
        self.assertEqual({b for b, *_ in route}, {"b"})
        self.assertEqual(taken(route), {"Hedge Fund": 3, "Ice Wall": 2})

    def test_fewest_pages_and_pockets_in_reading_order(self):
        pockets, pages = held(("a", [["Hedge Fund"], ["Ice Wall", ("Hedge Fund", 2), "Hedge Fund"]]))
        route = pull.plan({"Hedge Fund": 2, "Ice Wall": 1}, pockets, pages)
        self.assertEqual(route, [("a", "P2", "r1c1", "Ice Wall", 1), ("a", "P2", "r1c2", "Hedge Fund", 2)])

    def test_a_card_split_across_binders_adds_up(self):
        pockets, pages = held(("a", [["Hedge Fund", "Hedge Fund", "Ice Wall"]]), ("b", [["Hedge Fund", "Enigma"]]))
        route = pull.plan({"Hedge Fund": 3, "Ice Wall": 1}, pockets, pages)
        self.assertEqual(by_place(route), {("a", "P1"): {"Hedge Fund": 2, "Ice Wall": 1}, ("b", "P1"): {"Hedge Fund": 1}})
        self.assertEqual(taken(route), {"Hedge Fund": 3, "Ice Wall": 1})

    def test_extra_copies_come_from_where_the_route_goes_already(self):
        """b holds more Hedge Fund, but a holds Enigma too: a's other page gives the last Hedge Fund."""
        pockets, pages = held(("a", [["Enigma", "Hedge Fund"], ["Wotan", "Hedge Fund"]]),
                              ("b", [[("Hedge Fund", 5)]]))
        route = pull.plan({"Hedge Fund": 2, "Enigma": 1}, pockets, pages)
        self.assertEqual(by_place(route), {("a", "P1"): {"Enigma": 1, "Hedge Fund": 1}, ("a", "P2"): {"Hedge Fund": 1}})

    def test_never_more_than_needed_nor_than_held(self):
        pockets, pages = held(("a", [[("Hedge Fund", 3)]]))
        self.assertEqual(pull.plan({"Hedge Fund": 2, "Wotan": 1}, pockets, pages), [("a", "P1", "r1c1", "Hedge Fund", 2)])
        self.assertEqual(pull.plan({"Hedge Fund": 5}, pockets, pages), [("a", "P1", "r1c1", "Hedge Fund", 3)])
        self.assertEqual(pull.plan({}, pockets, pages), [])


def decklist(i, name, cards):
    return {"id": i, "uuid": f"u{i}", "name": name, "user_name": "someone", "date_creation": "2020-01-01T10:00:00+00:00",
            "favorites_count": 1, "votes_count": 0, "tournament_badge": False, "description": "",
            "cards": {CODES[t]: q for t, q in cards.items()}}


class RouteTest(unittest.TestCase):
    """On a database: decks 201 and 202 want the same Hedge Fund."""

    def setUp(self):
        folder = self.folder = Path(tempfile.mkdtemp(dir=support.TMP))
        (folder / "decklists").mkdir()
        (folder / "decklists" / "2020-01-01.json").write_text(json.dumps({"data": [
            decklist(201, "Built deck", {"Jinteki: Personal Evolution": 1, "Hedge Fund": 2, "Ice Wall": 1}),
            decklist(202, "Other deck", {"Jinteki: Personal Evolution": 1, "Hedge Fund": 2, "Enigma": 1})]}))
        self.patches = [mock.patch.object(db, "DB", folder / "t.db"),
                        mock.patch.object(paths, "DECKLISTS", folder / "decklists"),
                        mock.patch.object(decks, "DECKLISTS", folder / "decklists")]
        for p in self.patches:
            p.start()
        self.con = db.connect(folder / "t.db")

    def tearDown(self):
        self.con.close()
        for p in self.patches:
            p.stop()

    def binder(self, slug, pages, at=BEFORE, state="voted"):
        """A batch read at at: pages of titles, a card per pocket, each counted (read_state voted) or not."""
        with self.con:
            self.con.execute("INSERT INTO batches (slug, name, imported_at, photos_at) VALUES (?, ?, ?, ?)",
                             (slug, slug.title(), at, at))
            for n, cards in enumerate(pages):
                self.con.execute("INSERT INTO batch_photos (batch, photo) VALUES (?, ?)", (slug, f"P{n + 1}"))
                for k, t in enumerate(cards):
                    self.con.execute("INSERT INTO pockets (batch, photo, pos, read_state, title) VALUES (?, ?, ?, ?, ?)",
                                     (slug, f"P{n + 1}", f"r1c{k + 1}", state, t))
            db.count_pockets(self.con, slug)

    def pull(self, deck):
        return collection.pull_list(deck)

    def places(self, deck):
        """{binder name: {page: [[title, copies]]}} of the deck's Pull list."""
        return {b["name"]: {p["page"]: p["cards"] for p in b["pages"]} for b in self.pull(deck)["binders"]}

    def construct(self, deck, on=True):
        return collection.set_assembled({"id": deck, "on": on})

    def test_the_pull_list_by_binder_and_page(self):
        self.binder("blue", [["Wotan", "Hedge Fund"], ["Ice Wall", "Hedge Fund", "Enigma"]])
        self.binder("red", [["Hedge Fund"]])
        j = self.pull(201)
        self.assertEqual((j["deck"], j["saved"]), (201, False))
        self.assertEqual(self.places(201), {"Blue": {1: [["Hedge Fund", 1]], 2: [["Ice Wall", 1], ["Hedge Fund", 1]]}})
        self.assertEqual(j["binders"][0]["batch"], "blue")

    def test_uncounted_pockets_are_never_on_the_route(self):
        self.binder("blue", [["Hedge Fund", "Hedge Fund", "Ice Wall"]], state="review")
        self.binder("red", [["Hedge Fund"]])
        self.assertEqual(self.places(201), {"Red": {1: [["Hedge Fund", 1]]}})

    def test_saved_when_constructed(self):
        self.binder("blue", [["Hedge Fund", "Ice Wall", "Hedge Fund"]])
        self.construct(201)
        rows = [tuple(r) for r in self.con.execute("SELECT deck_id, batch, photo, pos, title, copies FROM assembled_route")]
        self.assertEqual(rows, [(201, "blue", "P1", "r1c1", "Hedge Fund", 1), (201, "blue", "P1", "r1c2", "Ice Wall", 1),
                                (201, "blue", "P1", "r1c3", "Hedge Fund", 1)])
        self.assertEqual(self.con.execute("SELECT routed FROM assembled").fetchone()[0], 1)
        self.binder("red", [["Hedge Fund", "Hedge Fund", "Ice Wall"]])  # a better route now: the saved one stays
        j = self.pull(201)
        self.assertTrue(j["saved"])
        self.assertEqual(self.places(201), {"Blue": {1: [["Hedge Fund", 2], ["Ice Wall", 1]]}})

    def test_a_second_deck_avoids_the_first_decks_pockets(self):
        self.binder("blue", [["Hedge Fund", "Hedge Fund", "Ice Wall"], ["Enigma"]])
        self.binder("red", [["Hedge Fund", "Hedge Fund"]])
        self.assertEqual(self.places(202), {"Blue": {1: [["Hedge Fund", 2]], 2: [["Enigma", 1]]}})
        self.construct(201)
        self.assertEqual(self.places(202), {"Red": {1: [["Hedge Fund", 2]]}, "Blue": {2: [["Enigma", 1]]}})
        self.construct(202)
        self.assertEqual(self.places(201), {"Blue": {1: [["Hedge Fund", 2], ["Ice Wall", 1]]}})  # each its own
        self.assertEqual(self.places(202), {"Red": {1: [["Hedge Fund", 2]]}, "Blue": {2: [["Enigma", 1]]}})

    def test_a_binder_photographed_again_ignores_the_old_routes(self):
        self.binder("blue", [["Hedge Fund", "Hedge Fund", "Ice Wall"], ["Enigma"]])
        self.binder("red", [["Hedge Fund", "Hedge Fund"]])
        self.construct(201)
        with self.con:  # blue read again after: what it shows is what's left in it
            self.con.execute("UPDATE batches SET photos_at = ? WHERE slug = 'blue'", (AFTER,))
        self.assertEqual(self.places(202), {"Blue": {1: [["Hedge Fund", 2]], 2: [["Enigma", 1]]}})

    def test_deconstructing_frees_the_pockets(self):
        self.binder("blue", [["Hedge Fund", "Hedge Fund", "Ice Wall"], ["Enigma"]])
        self.binder("red", [["Hedge Fund", "Hedge Fund"]])
        self.construct(201)
        self.assertTrue(self.construct(201, on=False))
        self.assertEqual(self.con.execute("SELECT COUNT(*) FROM assembled_route").fetchone()[0], 0)
        self.assertEqual(self.places(202), {"Blue": {1: [["Hedge Fund", 2]], 2: [["Enigma", 1]]}})
        self.assertFalse(self.pull(201)["saved"])

    def test_the_identity_isnt_pulled_and_counting_doesnt_change(self):
        self.binder("blue", [["Jinteki: Personal Evolution", "Hedge Fund", "Hedge Fund", "Ice Wall"]])
        before = collection.owned_cards()
        self.construct(201)
        self.assertNotIn("Jinteki: Personal Evolution", json.dumps(self.pull(201)))
        self.assertEqual(collection.owned_cards(), before)

    def test_every_copy_the_deck_needs_in_one_place(self):
        """Three Hedge Fund in the binders, two of them in the other deck; an Ice Wall manually added."""
        self.binder("blue", [["Hedge Fund", "Hedge Fund", "Hedge Fund"]])
        with self.con:
            collection.write_singles(self.con, {"Ice Wall": 1})
        self.construct(202)
        j = self.pull(201)
        self.assertEqual(self.places(201), {"Blue": {1: [["Hedge Fund", 1]]}})
        self.assertEqual(j["elsewhere"], [["Ice Wall", 1]])
        self.assertEqual(j["missing"], [{"title": "Hedge Fund", "copies": 1, "unowned": 0, "in_use": ["Other deck"]}])
        k = self.pull(202)  # constructed: its saved route; its Enigma never owned, so still missing
        self.assertEqual((k["elsewhere"], k["missing"]), ([], [{"title": "Enigma", "copies": 1, "unowned": 1, "in_use": []}]))
        for deck, need in ((201, {"Hedge Fund": 2, "Ice Wall": 1}), (202, {"Hedge Fund": 2, "Enigma": 1})):
            j, got = self.pull(deck), {}
            for t, n in [c for b in j["binders"] for p in b["pages"] for c in p["cards"]] + j["elsewhere"] + \
                    [[m["title"], m["copies"]] for m in j["missing"]]:
                got[t] = got.get(t, 0) + n
            self.assertEqual(got, need)

    def test_decks_constructed_before_routes_get_theirs_on_first_use(self):
        """Constructed in January and February, before routes were saved; red read in between."""
        self.binder("blue", [["Hedge Fund", "Enigma", "Hedge Fund"]])
        self.binder("red", [["Hedge Fund", "Hedge Fund", "Ice Wall"]], at="2026-01-15T10:00:00")
        with self.con:
            self.con.execute("INSERT INTO assembled (deck_id, assembled_at) VALUES (202, '2026-02-01T10:00:00'), "
                             "(201, '2026-01-01T10:00:00')")
        self.assertTrue(pull.unrouted(self.con))
        self.assertEqual(self.places(201), {"Blue": {1: [["Hedge Fund", 2]]},  # its route: what was read by then
                                            "Red": {1: [["Ice Wall", 1]]}})  # what it lacked, in a free pocket now
        self.assertEqual(self.places(202), {"Red": {1: [["Hedge Fund", 2]]}, "Blue": {1: [["Enigma", 1]]}})
        self.assertEqual([tuple(r) for r in self.con.execute("SELECT deck_id, routed FROM assembled ORDER BY deck_id")],
                         [(201, 1), (202, 1)])
        self.assertFalse(pull.unrouted(self.con))
        took = {}  # the copies each took: 201 none of red's, read after it; 202 what 201 left
        for i, t, q in self.con.execute("SELECT deck_id, title, copies FROM assembled_cards"):
            took.setdefault(i, {})[t] = q
        self.assertEqual(took, {201: {"Hedge Fund": 2}, 202: {"Hedge Fund": 2, "Enigma": 1}})
        self.assertEqual(self.con.execute("SELECT name FROM assembled WHERE deck_id = 201").fetchone()[0], "Built deck")
        rows = self.con.execute("SELECT deck_id, batch, pos FROM assembled_route ORDER BY rowid").fetchall()
        self.assertEqual([tuple(r) for r in rows], [(201, "blue", "r1c1"), (201, "blue", "r1c3"),
                                                    (202, "red", "r1c1"), (202, "red", "r1c2"), (202, "blue", "r1c2")])

    def test_a_saved_routes_pocket_showing_another_card_now(self):
        self.binder("blue", [["Hedge Fund", "Hedge Fund", "Ice Wall"]])
        self.construct(201)
        with self.con:  # fixed by hand since: it holds a Wotan
            self.con.execute("UPDATE pockets SET title = 'Wotan', fixed = 1 WHERE pos = 'r1c1'")
        j = self.pull(201)
        self.assertEqual(self.places(201), {"Blue": {1: [["Hedge Fund", 1], ["Ice Wall", 1]]}})
        self.assertEqual((j["elsewhere"], j["missing"]), ([["Hedge Fund", 1]], []))

    def test_a_constructed_deck_gets_what_it_lacks_from_free_pockets(self):
        """Blue holds a Hedge Fund, and another added on its Cards tab (in no pocket); no Ice Wall when the deck was
        constructed. Red, photographed since, holds an Ice Wall and a Hedge Fund the deck doesn't need."""
        self.binder("blue", [["Hedge Fund"]])
        with self.con:
            self.con.execute("INSERT INTO corrections (batch, title, change) VALUES ('blue', 'Hedge Fund', 1)")
        self.construct(201)
        self.binder("red", [["Ice Wall", "Hedge Fund"]], at=AFTER)
        j = self.pull(201)
        self.assertEqual(self.places(201), {"Blue": {1: [["Hedge Fund", 1]]}, "Red": {1: [["Ice Wall", 1]]}})
        self.assertEqual((j["elsewhere"], j["missing"]), ([["Hedge Fund", 1]], []))  # only the copy in no pocket
        with self.con:  # constructed since: the other deck, which took red's Ice Wall
            self.con.execute("INSERT INTO assembled (deck_id, assembled_at, routed) VALUES (202, ?, 1)", (AFTER,))
            self.con.execute("INSERT INTO assembled_cards (deck_id, title, copies) VALUES (202, 'Ice Wall', 1)")
            self.con.execute("INSERT INTO assembled_route (deck_id, batch, photo, pos, title, copies) "
                             "VALUES (202, 'red', 'P1', 'r1c1', 'Ice Wall', 1)")
        j = self.pull(201)  # constructed first: it keeps its copies, but the Ice Wall is in the other deck
        self.assertEqual(self.places(201), {"Blue": {1: [["Hedge Fund", 1]]}})
        self.assertEqual(j["elsewhere"], [["Hedge Fund", 1]])  # the copy in no pocket, never the other deck's
        self.assertEqual(j["missing"], [{"title": "Ice Wall", "copies": 1, "unowned": 0, "in_use": ["Other deck"]}])
        self.assertEqual(collection.assembled()["took"]["202"], {"Ice Wall": 1})  # what the Decks page counts it by
        self.assertEqual(self.pull(202)["missing"], [  # the later deck: what 201 left
            {"title": "Enigma", "copies": 1, "unowned": 1, "in_use": []},
            {"title": "Hedge Fund", "copies": 1, "unowned": 0, "in_use": ["Built deck"]}])

    def test_the_deck_constructed_first_gets_the_copies(self):
        """Two Hedge Fund, which both decks want: 202 constructed first gets them, 201 is short, never the reverse."""
        self.binder("blue", [["Hedge Fund", "Hedge Fund", "Ice Wall", "Enigma"]])
        self.construct(202)
        self.construct(201)  # in the same second, most likely: still after 202, whatever the ids
        self.assertEqual(collection.assembled()["assembled"], [202, 201])  # the Decks page's order too
        self.assertEqual(self.places(202), {"Blue": {1: [["Hedge Fund", 2], ["Enigma", 1]]}})
        self.assertEqual(self.pull(202)["missing"], [])
        self.assertEqual(self.places(201), {"Blue": {1: [["Ice Wall", 1]]}})
        self.assertEqual(self.pull(201)["missing"],
                         [{"title": "Hedge Fund", "copies": 2, "unowned": 0, "in_use": ["Other deck"]}])

    def test_construction_times_never_tie(self):
        """To the microsecond, each later than the last, from a clock behind them too; the old whole seconds sort first."""
        with self.con:
            self.con.execute("INSERT INTO assembled (deck_id, assembled_at) VALUES (999, '2026-01-01T10:00:00')")
            at = db.constructed_at(self.con, 2)
            self.assertTrue("2026-01-01T10:00:00" < at[0] < at[1])
            self.assertRegex(at[0], r"T\d\d:\d\d:\d\d\.\d{6}$")
            self.con.execute("UPDATE assembled SET assembled_at = '9000-01-01T10:00:00.999999'")
            self.assertEqual(db.constructed_at(self.con, 3), ["9000-01-01T10:00:01.000000", "9000-01-01T10:00:01.000001",
                                                              "9000-01-01T10:00:01.000002"])

    def test_an_old_list_keeps_its_order(self):
        """A browser's list from before the server kept it: constructed in that order, not by id."""
        self.binder("blue", [["Hedge Fund", "Hedge Fund", "Ice Wall", "Enigma"]])
        collection.set_assembled({"import": [202, 201, 202]})
        self.assertEqual(collection.assembled()["assembled"], [202, 201])
        self.assertEqual(self.pull(202)["missing"], [])  # first: the Hedge Fund are its
        self.assertEqual([m["title"] for m in self.pull(201)["missing"]], ["Hedge Fund"])

    def test_a_list_merged_into_a_newer_one_stays_constructed(self):
        """Deck 203: the same cards as 201, scored higher: it takes over 201's list after 201 was constructed."""
        self.binder("blue", [["Jinteki: Personal Evolution", "Hedge Fund", "Hedge Fund", "Ice Wall"]])
        self.construct(201)
        same = decklist(203, "Same deck", {"Jinteki: Personal Evolution": 1, "Hedge Fund": 2, "Ice Wall": 1})
        same["favorites_count"] = 50
        (self.folder / "decklists" / "2020-01-02.json").write_text(json.dumps({"data": [same]}))
        self.assertEqual(decks.kept_id(201), 203)
        self.assertEqual(collection.assembled()["assembled"], [203])
        self.assertEqual(set(decks.deck_cards([201, 203])), {201, 203})
        js = decks.build(self.con)["js"].decode()
        ids = [d["id"] for d in json.loads(js[js.index("window.DECKS = ") + 15:js.index(";\nwindow.BINDERS = ")])]
        self.assertIn(203, ids)
        self.assertNotIn(201, ids)
        self.assertTrue(self.pull(203)["saved"])
        self.assertEqual(self.places(203), {"Blue": {1: [["Hedge Fund", 2], ["Ice Wall", 1]]}})
        self.assertFalse(self.construct(203))  # constructed already, under 201
        self.assertTrue(self.construct(203, on=False))
        self.assertEqual(collection.assembled()["assembled"], [])

    def test_a_deck_stored_under_two_ids_becomes_one(self):
        """201 and 203 constructed when they were different lists' ids; 203 now has 201's list."""
        self.binder("blue", [["Hedge Fund", "Hedge Fund", "Ice Wall"]])
        with self.con:
            self.con.execute("INSERT INTO assembled (deck_id, assembled_at) VALUES (203, '2026-01-02T10:00:00'), "
                             "(201, '2026-01-01T10:00:00')")
        same = decklist(203, "Same deck", {"Jinteki: Personal Evolution": 1, "Hedge Fund": 2, "Ice Wall": 1})
        same["favorites_count"] = 50
        (self.folder / "decklists" / "2020-01-02.json").write_text(json.dumps({"data": [same]}))
        self.assertEqual(collection.assembled()["assembled"], [203])  # once
        self.assertEqual(pull.duplicates(self.con), [[201, 203]])
        self.pull(203)  # first use: the earliest kept, with its copies and route
        self.assertEqual([tuple(r) for r in self.con.execute("SELECT deck_id, assembled_at FROM assembled")],
                         [(201, "2026-01-01T10:00:00")])
        self.assertEqual(self.places(203), {"Blue": {1: [["Hedge Fund", 2], ["Ice Wall", 1]]}})
        with self.con:  # stored twice again (as a database from before could be): Deconstruct takes both
            self.con.execute("INSERT INTO assembled (deck_id, assembled_at, routed) VALUES (203, '2026-01-02T10:00:00', 1)")
        self.assertTrue(self.construct(203, on=False))
        self.assertEqual(self.con.execute("SELECT COUNT(*) FROM assembled").fetchone()[0], 0)

    def test_a_constructed_deck_gone_from_the_decklists(self):
        self.binder("blue", [["Jinteki: Personal Evolution", "Hedge Fund", "Hedge Fund", "Ice Wall"]])
        self.construct(201)
        (self.folder / "decklists" / "2020-01-01.json").write_text(json.dumps({"data": [
            decklist(202, "Other deck", {"Jinteki: Personal Evolution": 1, "Hedge Fund": 2, "Enigma": 1})]}))
        self.assertEqual(collection.assembled()["assembled"], [201])
        js = decks.build(self.con, 99)["js"].decode()
        listed = {d["id"]: d for d in json.loads(js[js.index("window.DECKS = ") + 15:js.index(";\nwindow.BINDERS = ")])}
        stub = listed[201]  # in the deck data still: the Decks page keeps it, and counts the copies it took, in order
        self.assertEqual(collection.assembled(), {"assembled": [201], "took": {"201": {
            "Jinteki: Personal Evolution": 1, "Hedge Fund": 2, "Ice Wall": 1}}})
        self.assertEqual((stub["name"], stub["identity"], stub["side"], stub["cards"], stub["far"], stub["stub"]),
                         ("Built deck", "Jinteki: Personal Evolution", "corp", [["Hedge Fund", 2], ["Ice Wall", 1]],
                          True, True))
        self.assertEqual(self.places(201), {"Blue": {1: [["Hedge Fund", 2], ["Ice Wall", 1]]}})  # its saved route
        self.assertTrue(self.construct(201, on=False))
        self.assertEqual(collection.assembled()["assembled"], [])
        with self.assertRaises(collection.NotFound):
            self.pull(201)

    def test_a_deck_saved_late_counts_without_the_decks_after_it(self):
        """201, constructed first, saved after 202, whose copies (photographed since) count now."""
        self.binder("blue", [["Hedge Fund", "Ice Wall"]])
        with self.con:
            self.con.execute("INSERT INTO assembled (deck_id, assembled_at) VALUES (201, '2026-01-01T10:00:00')")
            self.con.execute("INSERT INTO assembled (deck_id, assembled_at, routed) VALUES (202, '2026-01-02T10:00:00', 1)")
            self.con.execute("INSERT INTO assembled_cards (deck_id, title, copies) VALUES (202, 'Hedge Fund', 3)")
            self.con.execute("INSERT INTO assembled_route (deck_id, batch, photo, pos, title, copies) "
                             "VALUES (202, 'gone', 'P1', 'r1c1', 'Hedge Fund', 3)")
        owned = {r["title"]: r["copies"] for r in collection.owned_cards()["owned"]}
        self.assertEqual(owned["Hedge Fund"], 3)  # blue's one, then two more of 202's (blue still shows one)
        self.pull(201)
        took = {r[0]: r[1] for r in self.con.execute("SELECT title, copies FROM assembled_cards WHERE deck_id = 201")}
        self.assertEqual(took, {"Hedge Fund": 1, "Ice Wall": 1})  # blue's one, not 202's

    def test_counting_never_reads_the_decklists(self):
        self.binder("blue", [["Hedge Fund", "Hedge Fund", "Ice Wall"]])
        self.construct(201)
        with mock.patch.object(decks, "index", side_effect=AssertionError("the decklists were read")):
            pool.card_pool(self.con)
            pool.base_copies(self.con)
            pool.owned_cards(self.con)
            self.assertEqual([(i, name) for i, name, *_ in pool.constructed(self.con)], [(201, "Built deck")])
            with contextlib.redirect_stdout(io.StringIO()):
                db.report(self.con)
            with self.con:
                collection.write_products(self.con, {"packs": {"core": 1}, "prebuilts": {}})
                self.assertNotIn("drops_error", switch.move(self.con))

    def test_a_deck_the_decklists_dont_have(self):
        with self.assertRaises(collection.NotFound):
            self.pull(999)


class PullApiTest(unittest.TestCase):
    """The API, on the test card data's decklists: 101 is a corp deck. Nothing owned, so every card missing."""

    @classmethod
    def setUpClass(cls):
        cls.srv = support.Server()

    @classmethod
    def tearDownClass(cls):
        cls.srv.stop()

    def test_the_pull_list(self):
        s = self.srv
        j = s.ok("GET", "/api/pull/101")
        self.assertEqual((j["deck"], j["saved"], j["binders"], j["elsewhere"]), (101, False, [], []))
        self.assertEqual(sum(m["copies"] for m in j["missing"]), 14)  # its 15 cards but the identity: none owned
        self.assertIn({"title": "Hedge Fund", "copies": 3, "unowned": 3, "in_use": []}, j["missing"])
        s.ok("POST", "/api/assembled", {"id": 101, "on": True})
        self.assertTrue(s.ok("GET", "/api/pull/101")["saved"])
        s.ok("POST", "/api/assembled", {"id": 101, "on": False})
        self.assertEqual(s.get("/api/pull/999")[0], 404)
        self.assertEqual(s.get("/api/pull/abc")[0], 404)


@unittest.skipUnless(shutil.which("node"), "node isn't installed")
class PullPageTest(unittest.TestCase):
    """The Decks page's Pull tab (decks.js pullOf and pullTab), run in node: what it shows while the Pull list is on
    its way, and an answer that comes after a newer one is dropped."""

    def run_page(self, script):
        src = (support.CAT / "site" / "decks.js").read_text()
        harness = """
const src = %s;
const grab = (re) => { const m = src.match(re); if (!m) throw new Error("not found: " + re); return m[0]; };
const esc = (s) => String(s), $ = () => ({ hidden: false }), CARDS = {};
let shown = { id: 1, tab: "pull" }, opened = 0, answers = [];
const openDeck = () => { opened++; };
const api = () => new Promise((ok) => answers.push(ok));
eval(grab(/const pulls = [^\\n]+/).replace("const ", "var "));
eval(grab(/function pullOf\\([\\s\\S]+?\\n}\\n/));
eval(grab(/function pullTab\\([\\s\\S]+?\\n}\\n/));
const line = () => "";
const empty = { binders: [], elsewhere: [], missing: [] };
(async () => { %s })().catch((e) => { console.error(e); process.exit(1); });
""" % (json.dumps(src), script)
        r = subprocess.run(["node", "-e", harness], capture_output=True, text=True, timeout=30)
        self.assertEqual(r.returncode, 0, r.stderr)
        return r.stdout

    def test_working_out_while_on_its_way(self):
        out = self.run_page('console.log(pullTab({ id: 1, cards: [] }));')
        self.assertIn("Working out the Pull list…", out)

    def test_a_failed_answer_is_asked_again(self):
        out = self.run_page("""
pullOf({ id: 1 });
answers[0]({ error: "The server answered 500." });
await new Promise((r) => setTimeout(r));
console.log(pullTab({ id: 1, cards: [] }));   // shown once
pullOf({ id: 1 });                           // opened again: asked again
console.log(answers.length);""")
        self.assertIn("The server answered 500.", out)
        self.assertEqual(out.strip().splitlines()[-1], "2")

    def test_an_old_answer_is_dropped(self):
        out = self.run_page("""
pullOf({ id: 1 });                  // asked
pulls.clear(); pullOf({ id: 1 });   // the data changed: asked again
answers[1]({ ...empty, elsewhere: [["New", 1]] });
await new Promise((r) => setTimeout(r));
answers[0]({ ...empty, elsewhere: [["Old", 1]] });
await new Promise((r) => setTimeout(r));
console.log(JSON.stringify(pulls.get(1).elsewhere));""")
        self.assertEqual(json.loads(out), [["New", 1]])



@unittest.skipUnless(shutil.which("node"), "node isn't installed")
class SharedCardsPageTest(unittest.TestCase):
    """The Decks page's count of what each deck can use (decks.js recompute), run in node: two constructed decks want
    both Hedge Fund. The one constructed first has them, as on the Pull list; the other is short, in use by the first."""

    def run_page(self, script):
        src = (support.CAT / "site" / "decks.js").read_text()
        harness = """
const src = %s;
const grab = (re) => { const m = src.match(re); if (!m) throw new Error("not found: " + re); return m[0]; };
const esc = (s) => String(s), nCopies = (n) => `${n} cop${n === 1 ? "y" : "ies"}`;
const CARDS = { "Ident": { owned: 3 }, "Hedge Fund": { owned: 2 }, "Ice Wall": { owned: 1 }, "Enigma": { owned: 1 } };
const DECKS = [{ id: 1, name: "First", identity: "Ident", cards: [["Hedge Fund", 2], ["Ice Wall", 1]] },
               { id: 2, name: "Second", identity: "Ident", cards: [["Hedge Fund", 2], ["Enigma", 1]] },
               { id: 3, name: "Neither", identity: "Ident", cards: [["Hedge Fund", 1]] }];
const DECK_BY_ID = new Map(DECKS.map((d) => [d.id, d]));
var assembled = [], took = {};
for (const re of [/let avail = [^\\n]+/, /const deckCards = [^\\n]+/, /const isAssembled = [^\\n]+/, /const freeFor = [^\\n]+/,
                  /const availFor = [^\\n]+/, /const inUse = [^\\n]+/]) eval(grab(re).replace(/^(let|const) /, "var "));
eval(grab(/function recompute\\([\\s\\S]+?\\n}\\n/));
eval(grab(/function where\\([\\s\\S]+?\\n}\\n/));
eval(grab(/function statusBadge\\([\\s\\S]+?\\n}\\n/));
eval(grab(/function missingCards\\([\\s\\S]+?\\n}\\n/));
const look = () => DECKS.map((d) => ({ name: d.name, short: d.short, badge: statusBadge(d, true),
  hf: where("Hedge Fund", 2, d).label, missing: missingCards(d) }));
%s
""" % (json.dumps(src), script)
        r = subprocess.run(["node", "-e", harness], capture_output=True, text=True, timeout=30)
        self.assertEqual(r.returncode, 0, r.stderr)
        return [json.loads(x) for x in r.stdout.splitlines()]

    def test_the_deck_constructed_first_has_the_copies(self):
        first, second = self.run_page("""
assembled = [1, 2]; recompute(); console.log(JSON.stringify(look()));
assembled = [2, 1]; recompute(); console.log(JSON.stringify(look()));""")
        a, b, other = first
        self.assertEqual((a["short"], a["badge"], a["hf"], a["missing"]), (0, "", "not in your binders", ""))
        self.assertEqual((b["short"], b["hf"]), (2, "in use: First"))
        self.assertIn("2 copies also in another constructed deck", b["badge"])
        self.assertEqual(b["missing"], "Hedge Fund ×2 (in a constructed deck)")
        self.assertEqual((other["short"], other["hf"]), (1, "in use: First, Second"))  # not constructed: both reserve
        a, b, other = second  # constructed the other way round
        self.assertEqual((a["short"], a["hf"]), (2, "in use: Second"))
        self.assertEqual((b["short"], b["badge"]), (0, ""))
        self.assertEqual(other["short"], 1)

    def test_copies_a_later_deck_took_are_in_it(self):
        """As the Pull list's: Second, constructed after First, took the one Ice Wall (the server's took): First has
        priority, but the card is in Second, so First is short of it, in use by Second."""
        out, = self.run_page("""
assembled = [1, 2]; took = { 1: { "Hedge Fund": 2 }, 2: { "Ice Wall": 1 } }; recompute();
const [a, b] = DECKS;
console.log(JSON.stringify([a.short, where("Ice Wall", 1, a).label, statusBadge(a, true), b.short, where("Hedge Fund", 2, b).label]));""")
        self.assertEqual(out, [1, "in use: Second", '<span class="badge warn">1 copy also in another constructed deck</span>',
                               2, "in use: First"])

    def test_the_servers_order_after_each_change(self):
        """Construct: the page counts at once, then by the server's answer (its order, and what each deck took)."""
        out = self.run_page("""
const store = {}, localStorage = { getItem: (k) => store[k] ?? null, setItem: (k, v) => { store[k] = v; } };
const pulls = new Map(), renderAssembled = () => {}, refresh = () => {}, reloadDecks = async () => {};
let answer;
const api = (path, body) => new Promise((ok) => { answer = ok; });
eval(grab(/function useServer\\([\\s\\S]+?\\n}\\n/));
eval(grab(/const postAssembled = [\\s\\S]+?\\n}\\);\\n/).replace("const ", "var "));
eval(grab(/function setAssembled\\([\\s\\S]+?\\n}\\n/));
(async () => {
  setAssembled(2, true);
  console.log(JSON.stringify([assembled, DECKS[1].short]));
  answer({ assembled: [1, 2, 99], took: { 1: { "Hedge Fund": 2 } }, rebuilt: true });   // 99: in no deck data
  await new Promise((r) => setTimeout(r));
  console.log(JSON.stringify([assembled, DECKS[0].short, DECKS[1].short, took, store.assembled]));
})();""")
        self.assertEqual(out[0], [[2], 0])
        self.assertEqual(out[1], [[1, 2], 0, 2, {"1": {"Hedge Fund": 2}}, "[1,2]"])

    def test_a_constructed_deck_short_of_copies_never_owned(self):
        out, = self.run_page("""
CARDS["Enigma"].owned = 0; assembled = [1, 2]; recompute(); console.log(JSON.stringify(look()));""")
        self.assertEqual(out[1]["badge"], '<span class="badge warn">2 copies also in another constructed deck</span>'
                                          '<span class="badge warn">1 missing</span>')


@unittest.skipUnless(shutil.which("node"), "node isn't installed")
class ConstructedTilesTest(unittest.TestCase):
    """The Constructed tab's tiles (decks.js deckTile), run in node, and their grid (decks.css)."""

    def run_page(self, script):
        src = (support.CAT / "site" / "decks.js").read_text()
        harness = """
const src = %s;
const grab = (re) => { const m = src.match(re); if (!m) throw new Error("not found: " + re); return m[0]; };
const esc = (s) => String(s), IMG = (c) => `img/${c.code}.jpg`, factionOf = () => "jinteki", isAssembled = () => true;
const nCopies = (n) => `${n} copies`;
const CARDS = { "Ident": { code: "01" }, "Bee": { code: "02" }, "Sea": { code: "03" }, "Ay": { code: "04" } };
eval(grab(/function stackOf\\([\\s\\S]+?\\n}\\n/));
eval(grab(/function deckTile\\([\\s\\S]+?\\n}\\n/));
eval(grab(/function noImage\\([\\s\\S]+?\\n}\\n/));
eval(grab(/function statusBadge\\([\\s\\S]+?\\n}\\n/));
%s
""" % (json.dumps(src), script)
        r = subprocess.run(["node", "-e", harness], capture_output=True, text=True, timeout=30)
        self.assertEqual(r.returncode, 0, r.stderr)
        return r.stdout

    def test_the_identity_on_top_of_the_two_cards_with_most_copies(self):
        out = self.run_page("""
const d = { id: 7, name: "Deck", identity: "Ident", short: 0, cards: [["Ay", 2], ["Sea", 3], ["Bee", 3], ["Dee", 1]] };
console.log(JSON.stringify(stackOf(d)));
console.log(JSON.stringify([...deckTile(d).matchAll(/class="scard (s[0-9])">(<img src="([^"]+)")?/g)].map((m) => [m[1], m[3] || ""])));
console.log(JSON.stringify(stackOf({ identity: "Ident", cards: [["Dee", 1]] })));
console.log(deckTile({ id: 8, name: "Short", identity: "Ident", short: 0, cards: [["Dee", 1]] }));""").splitlines()
        self.assertEqual(json.loads(out[0]), ["Sea", "Bee", "Ident"])  # bottom to top: ties by title
        self.assertEqual(json.loads(out[1]), [["s2", "img/03.jpg"], ["s1", "img/02.jpg"], ["s0", "img/01.jpg"]])
        self.assertEqual(json.loads(out[2]), ["Dee", "Ident"])
        tile = "\n".join(out[3:])
        self.assertIn('<span class="scard s1"></span>', tile)  # a card the data doesn't have: its place, no image
        self.assertIn('tabindex="0"', tile)
        self.assertNotIn("constructed", tile.replace("constructed deck", ""))  # no pill on this tab

    def test_an_image_that_doesnt_load_leaves_its_place(self):
        out = self.run_page("""
let gone = 0;
const img = { tagName: "IMG", closest: (sel) => sel === ".scard" ? {} : null, remove: () => { gone++; } };
noImage({ target: img });
noImage({ target: { tagName: "IMG", closest: () => null, remove: () => { gone += 10; } } });  // not a tile's
console.log(gone);""")
        self.assertEqual(out.strip(), "1")

    def test_three_columns_then_two_then_one(self):
        css = (support.CAT / "site" / "decks.css").read_text()
        cols = {None: re.search(r"^\.tiles \{[^}]*grid-template-columns: repeat\((\d)", css, re.M)[1]}
        for width, n in re.findall(r"@media \(max-width: (\d+)px\) \{ \.tiles \{ grid-template-columns: "
                                   r"(?:repeat\((\d), minmax|minmax)", css):
            cols[int(width)] = n or "1"
        self.assertEqual(cols, {None: "3", 1099: "2", 719: "1"})


if __name__ == "__main__":
    unittest.main()
