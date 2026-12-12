"""Constructed decks (the assembled table): the copies each took, what you had free when it was constructed, are out of
the binders, so they count as unseen copies, less those the photos from before, the sets and the singles still count,
so nothing counts twice, until the deck is deconstructed; where the copies came from; the reservation on the Decks page
staying neutral; constructed decks always in the deck data; and the API."""
import json, tempfile, unittest
from pathlib import Path
from unittest import mock

import support
import db, decks, paths, pool, suggest_sets
from web import collection

# Two corp decks sharing their identity and Hedge Fund: one to build, one to check against what's left.
BUILT = {"Jinteki: Personal Evolution": 1, "Hedge Fund": 3, "Ice Wall": 3}
OTHER = {"Jinteki: Personal Evolution": 1, "Hedge Fund": 2, "Enigma": 3}
CODES = {"Jinteki: Personal Evolution": "31050", "Hedge Fund": "30075", "Ice Wall": "31077", "Enigma": "31081"}
BEFORE, AFTER = "2000-01-01T10:00:00", "9000-01-01T10:00:00"  # photos read before any deck was constructed, and after


def decklist(i, name, cards, score):
    return {"id": i, "uuid": f"u{i}", "name": name, "user_name": "someone", "date_creation": "2020-01-01T10:00:00+00:00",
            "favorites_count": score, "votes_count": 0, "tournament_badge": False, "description": "",
            "cards": {CODES[t]: q for t, q in cards.items()}}


def short(owned, assembled, deck):
    """Cards deck is short of on the Decks page (decks.js recompute and availFor): what's owned, less every assembled
    deck's cards, plus the deck's own when it's one of them."""
    avail = dict(owned)
    for d in assembled:
        for t, q in d.items():
            avail[t] = avail.get(t, 0) - q
    return sum(max(0, q - max(0, avail.get(t, 0) + (q if deck in assembled else 0))) for t, q in deck.items())


class ConstructedTest(unittest.TestCase):
    def setUp(self):
        folder = Path(tempfile.mkdtemp(dir=support.TMP))
        (folder / "decklists").mkdir()
        (folder / "decklists" / "2020-01-01.json").write_text(json.dumps({"data": [
            decklist(201, "Built deck", BUILT, 5), decklist(202, "Other deck", OTHER, 4)]}))
        self.path = folder / "t.db"
        self.patches = [mock.patch.object(db, "DB", self.path), mock.patch.object(paths, "DECKLISTS", folder / "decklists"),
                        mock.patch.object(decks, "DECKLISTS", folder / "decklists")]
        for p in self.patches:
            p.start()
        self.con = db.connect(self.path)
        self.photos("old", {"Jinteki: Personal Evolution": 1, "Hedge Fund": 3, "Ice Wall": 3, "Enigma": 3})

    def tearDown(self):
        self.con.close()
        for p in self.patches:
            p.stop()

    def photos(self, slug, cards, at=BEFORE):
        """A batch whose photos were read at at, showing these cards, a card per pocket."""
        with self.con:
            self.con.execute("INSERT INTO batches (slug, name, imported_at, photos_at) VALUES (?, ?, ?, ?)",
                             (slug, slug.title(), at, at))
            self.con.execute("INSERT INTO batch_photos (batch, photo) VALUES (?, 'P1')", (slug,))
            for n, t in enumerate(t for t, k in cards.items() for _ in range(k)):
                self.con.execute("INSERT INTO pockets (batch, photo, pos, read_state, title) "
                                 "VALUES (?, 'P1', ?, 'voted', ?)", (slug, f"r1c{n + 1}", t))
            db.count_pockets(self.con, slug)

    def again(self, cards):
        """The binders photographed again: the old batch removed, a new one read after the decks were constructed."""
        with self.con:
            self.con.execute("DELETE FROM batches WHERE slug = 'old'")
        self.photos("new", cards, AFTER)

    def construct(self, deck=201, on=True):
        return collection.set_assembled({"id": deck, "on": on})

    def owned(self):
        return {t: r["copies"] for t, r in pool.card_pool(self.con).items()}

    def took(self, deck):
        return {r[0]: r[1] for r in self.con.execute("SELECT title, copies FROM assembled_cards WHERE deck_id = ?", (deck,))}

    def deck_parts(self):
        return {t: [x for x in r["parts"] if x[0] == "deck"] for t, r in pool.card_pool(self.con).items()
                if any(x[0] == "deck" for x in r["parts"])}

    def test_constructed_while_the_photos_still_show_the_cards_nothing_counts_twice(self):
        before = self.owned()
        self.assertTrue(self.construct())
        self.assertEqual(self.owned(), before)
        self.assertEqual(self.deck_parts(), {})
        with self.con:  # its photos read again after: still the same photos
            self.con.execute("UPDATE batches SET imported_at = ?", (AFTER,))
        self.assertEqual(self.owned(), before)

    def test_photographed_again_without_them_the_decks_copies_are_added(self):
        self.construct()
        self.again({"Enigma": 3})
        cp = pool.card_pool(self.con)
        self.assertEqual({t: r["copies"] for t, r in cp.items()}, {"Enigma": 3, **BUILT})
        self.assertEqual(cp["Hedge Fund"]["parts"], [("deck", 201, 3)])
        self.assertEqual(cp["Hedge Fund"]["seen"], 0)  # unseen: never counted as photographed
        self.assertEqual(pool.base_copies(self.con)["Ice Wall"], 3)  # before the singles, like a manually added set

    def test_deconstructed_its_cards_stop_counting(self):
        self.construct()
        self.again({"Enigma": 3})
        self.assertTrue(self.construct(on=False))  # the decks constructed changed
        self.assertEqual(collection.assembled()["assembled"], [])
        self.assertEqual(self.owned(), {"Enigma": 3})
        self.assertFalse(self.construct(on=False))  # not constructed: nothing changes
        log = [(r["action"], json.loads(r["detail"])) for r in self.con.execute("SELECT action, detail FROM changes ORDER BY id")]
        self.assertEqual(log, [("assemble", {"deck": 201}), ("release", {"deck": 201})])

    def test_extra_copies_kept_in_the_binders_still_count(self):
        """Six Hedge Fund in the binders, three of them taken for the deck: six, before and after photographing."""
        with self.con:
            self.con.execute("DELETE FROM batches")
        self.photos("old", {"Jinteki: Personal Evolution": 1, "Hedge Fund": 6, "Ice Wall": 3})
        self.construct()
        self.assertEqual(self.owned()["Hedge Fund"], 6)
        self.again({"Hedge Fund": 3})
        self.assertEqual(self.owned(), {"Hedge Fund": 6, "Jinteki: Personal Evolution": 1, "Ice Wall": 3})
        self.assertEqual(pool.card_pool(self.con)["Hedge Fund"]["parts"], [("binder", "", 3), ("deck", 201, 3)])

    def test_a_card_missing_when_constructed_stays_missing(self):
        with self.con:  # one Ice Wall fewer in the photos than the deck holds: never owned
            self.con.execute("INSERT INTO corrections (batch, title, change) VALUES ('old', 'Ice Wall', -1)")
        self.construct()
        self.assertEqual(self.took(201)["Ice Wall"], 2)
        self.assertEqual((self.deck_parts(), self.owned()["Ice Wall"]), ({}, 2))
        self.again({})  # photographed again without the deck's cards: the two it took
        self.assertEqual(self.owned()["Ice Wall"], 2)

    def test_two_decks_dont_both_count_the_same_copies(self):
        """Three Hedge Fund in the binders, both decks use them: still three, before and after photographing again."""
        self.construct(201)
        self.construct(202)  # what's left for it: its Enigma; not the identity nor Hedge Fund, which the first took
        self.assertEqual(self.took(202), {"Enigma": 3})
        self.assertEqual(self.owned(), {"Jinteki: Personal Evolution": 1, "Hedge Fund": 3, "Ice Wall": 3, "Enigma": 3})
        self.again({})  # both decks' cards out of the binders, and nothing else in them
        self.assertEqual(self.deck_parts(), {"Jinteki: Personal Evolution": [("deck", 201, 1)],
                                             "Hedge Fund": [("deck", 201, 3)], "Ice Wall": [("deck", 201, 3)],
                                             "Enigma": [("deck", 202, 3)]})
        self.assertEqual(self.owned(), {"Jinteki: Personal Evolution": 1, "Hedge Fund": 3, "Ice Wall": 3, "Enigma": 3})
        built = decks.build(self.con, 99)  # the second deck is still short of what the first holds
        self.assertEqual(short(self.owned(), [BUILT, OTHER], OTHER), 3)
        self.assertEqual({t: built["cards"][t]["owned"] for t in ("Hedge Fund", "Enigma")}, {"Hedge Fund": 3, "Enigma": 3})

    def test_cards_from_a_set_or_manually_added_count_once(self):
        with self.con:
            self.con.execute("DELETE FROM batches")
            collection.write_products(self.con, {"packs": {"core": 1}, "prebuilts": {}})
            collection.write_singles(self.con, {"Jinteki: Personal Evolution": 1, "Ice Wall": 3})
        before = self.owned()
        self.construct()
        self.assertEqual(self.took(201)["Hedge Fund"], min(3, before["Hedge Fund"]))
        self.assertEqual((self.deck_parts(), self.owned()), ({}, before))  # the set and the copies still count them

    def test_a_copy_removed_always_lowers_the_count(self):
        """Three Hedge Fund in the old photos, all three in the deck, then one lost."""
        self.construct()
        with self.con:
            collection.write_singles(self.con, {"Hedge Fund": -1})
        self.assertEqual(self.owned()["Hedge Fund"], 2)
        self.again({})  # photographed again without the deck's cards
        self.assertEqual(self.owned()["Hedge Fund"], 2)
        with self.con, self.assertRaisesRegex(ValueError, "fewer than 0"):  # never more removed than owned
            collection.write_singles(self.con, {"Hedge Fund": -4})

    def test_a_set_checked_lower_lowers_the_count(self):
        with self.con:
            self.con.execute("DELETE FROM batches")
            collection.write_products(self.con, {"packs": {"core": 1}, "prebuilts": {}})
        self.construct()  # its Hedge Fund from the set
        before = self.owned()["Hedge Fund"]
        with self.con:
            collection.write_checks(self.con, {"core": {"Hedge Fund": [before - 1]}})
        self.assertEqual(self.owned()["Hedge Fund"], before - 1)

    def test_a_batch_read_between_two_decks_is_old_for_the_later_deck_only(self):
        with self.con:
            self.con.execute("DELETE FROM batches")
            for i, at, cards in ((201, "2026-01-01T10:00:00", BUILT), (202, "2026-01-03T10:00:00", OTHER)):
                self.con.execute("INSERT INTO assembled (deck_id, assembled_at, routed) VALUES (?, ?, 1)", (i, at))
                self.con.executemany("INSERT INTO assembled_cards (deck_id, title, copies) VALUES (?, ?, ?)",
                                     [(i, t, q) for t, q in cards.items()])
                self.con.executemany("INSERT INTO assembled_route (deck_id, batch, photo, pos, title, copies) "
                                     "VALUES (?, 'gone', 'P1', ?, ?, ?)", [(i, t, t, q) for t, q in cards.items()])
        self.photos("mid", {"Jinteki: Personal Evolution": 1, "Hedge Fund": 2, "Enigma": 3}, "2026-01-02T10:00:00")
        self.assertEqual(self.deck_parts(), {"Jinteki: Personal Evolution": [("deck", 201, 1)],
                                             "Hedge Fund": [("deck", 201, 3)], "Ice Wall": [("deck", 201, 3)]})

    def test_on_top_of_the_photos_and_the_singles(self):
        self.construct()
        self.again({"Hedge Fund": 3})
        with self.con:
            collection.write_singles(self.con, {"Hedge Fund": -1})
        cp = pool.card_pool(self.con)
        self.assertEqual(cp["Hedge Fund"]["parts"], [("binder", "", 3), ("deck", 201, 3), ("removed", "", -1)])
        self.assertEqual((cp["Hedge Fund"]["copies"], cp["Hedge Fund"]["seen"]), (5, 3))

    def test_the_photos_arent_read_as_holding_them(self):
        self.again({"Enigma": 3})
        before = suggest_sets.recognise(self.con)
        self.construct()
        self.assertEqual(suggest_sets.recognise(self.con), before)

    def test_where_the_copies_came_from_only_those_added(self):
        self.construct()
        rows = {r["title"]: r for r in pool.owned_cards(self.con)}
        self.assertEqual(rows["Hedge Fund"]["from"], [{"batch": "old", "name": "Old", "copies": 3, "hand": 0}])
        self.again({"Hedge Fund": 1})
        rows = {r["title"]: r for r in pool.owned_cards(self.con)}
        self.assertEqual(rows["Hedge Fund"]["from"], [{"batch": "new", "name": "New", "copies": 1, "hand": 0},
                                                      {"deck": 201, "name": "Built deck", "copies": 3}])
        self.assertEqual(rows["Hedge Fund"]["copies"], 4)
        self.assertEqual(rows["Ice Wall"]["from"], [{"deck": 201, "name": "Built deck", "copies": 3}])

    def test_a_deck_the_decklists_dont_have_counts_nothing(self):
        self.construct(999)
        self.again({"Enigma": 3})
        self.assertEqual(collection.assembled()["assembled"], [999])
        self.assertEqual(self.owned(), {"Enigma": 3})

    def test_the_reservation_stays_neutral(self):
        """Other decks are checked against what's left, as before the deck was built; the deck itself is complete."""
        self.construct()
        before = short(self.owned(), [BUILT], OTHER)  # its cards still in the binders' photos
        self.assertEqual((before, short(self.owned(), [BUILT], BUILT)), (3, 0))  # the identity and 2 Hedge Fund
        self.again({"Enigma": 3})  # built, then photographed again
        self.assertEqual((short(self.owned(), [BUILT], OTHER), short(self.owned(), [BUILT], BUILT)), (before, 0))
        built = decks.build(self.con, 99)
        self.assertEqual({t: built["cards"][t]["owned"] for t in BUILT}, BUILT)  # what the page reserves from
        self.assertEqual(built["cards"]["Hedge Fund"]["binders"], "")  # not in a binder

    def test_a_constructed_deck_is_in_the_deck_data_however_short(self):
        def listed():
            js = decks.build(self.con)["js"].decode()
            return {d["id"]: (d["missing"], d.get("far", False))
                    for d in json.loads(js[js.index("window.DECKS = ") + 15:js.index(";\nwindow.BINDERS = ")])}
        self.again({})
        self.assertEqual(listed(), {})
        self.construct(202)  # with none of its cards: they stay missing
        self.assertEqual(listed(), {202: (6, True)})  # more than 3 missing: there, to deconstruct, marked far
        self.assertEqual(decks.build(self.con)["sides"], {})  # and counted nowhere
        self.construct(202, on=False)
        self.assertEqual(listed(), {})


class ConstructedApiTest(unittest.TestCase):
    """The API, on the test card data's decklists: 101 is a corp deck (3 Hedge Fund among its 15 cards). No binders."""

    @classmethod
    def setUpClass(cls):
        cls.srv = support.Server()

    @classmethod
    def tearDownClass(cls):
        cls.srv.stop()

    def test_constructing_and_deconstructing(self):
        s = self.srv
        self.assertEqual(s.ok("GET", "/api/assembled"), {"assembled": [], "took": {}})
        j = s.ok("POST", "/api/assembled", {"id": 101, "on": True})
        self.assertEqual((j["ok"], j["assembled"], j["rebuilt"]), (True, [101], True))
        self.assertEqual(j["state"]["summary"], {"titles": 0, "cards": 0})  # none of its cards owned: still none
        self.assertEqual(s.ok("GET", "/api/assembled"), {"assembled": [101], "took": {"101": {}}})
        self.assertEqual(s.ok("GET", "/api/owned")["owned"], [])
        self.assertEqual(s.ok("POST", "/api/assembled", {"id": 101, "on": True})["rebuilt"], False)  # already

        j = s.ok("POST", "/api/assembled", {"id": 101, "on": False})
        self.assertEqual((j["assembled"], j["rebuilt"]), ([], True))
        self.assertEqual(s.post("/api/assembled/out-of-binders", {"deck_id": 101, "on": True})[0], 404)  # no tick
        log = [(c["action"], c["detail"]) for c in s.ok("GET", "/api/changes?limit=2")["changes"]]
        self.assertEqual(log, [("release", {"deck": 101}), ("assemble", {"deck": 101})])

    def test_an_old_list_with_an_id_twice(self):
        s = self.srv
        j = s.ok("POST", "/api/assembled", {"import": [101, 101]})
        self.assertEqual(j["assembled"], [101])
        s.ok("POST", "/api/assembled", {"id": 101, "on": False})

if __name__ == "__main__":
    unittest.main()
