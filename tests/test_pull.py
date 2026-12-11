"""The Pull list's route (pull.py): one place in the binders to take each copy from, fewest binders then fewest pages;
saved when a deck is constructed, those pockets kept from other decks' routes until the binder is photographed again
or the deck deconstructed; and the API."""
import json, tempfile, unittest
from pathlib import Path
from unittest import mock

import support
import db, decks, paths, pull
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
        folder = Path(tempfile.mkdtemp(dir=support.TMP))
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
        k = self.pull(202)  # constructed: its saved route; its Enigma, never photographed, counts as owned (pool.py)
        self.assertEqual((k["elsewhere"], k["missing"]), ([["Enigma", 1]], []))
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
        self.assertEqual(self.places(201), {"Blue": {1: [["Hedge Fund", 2]]}})  # only what was read by then
        self.assertEqual(self.places(202), {"Red": {1: [["Hedge Fund", 2]]}, "Blue": {1: [["Enigma", 1]]}})
        self.assertEqual([tuple(r) for r in self.con.execute("SELECT deck_id, routed FROM assembled ORDER BY deck_id")],
                         [(201, 1), (202, 1)])
        self.assertFalse(pull.unrouted(self.con))
        rows = self.con.execute("SELECT deck_id, batch, pos FROM assembled_route ORDER BY rowid").fetchall()
        self.assertEqual([tuple(r) for r in rows], [(201, "blue", "r1c1"), (201, "blue", "r1c3"),
                                                    (202, "red", "r1c1"), (202, "red", "r1c2"), (202, "blue", "r1c2")])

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


if __name__ == "__main__":
    unittest.main()
