"""Assembled decks whose cards are out of the binders (assembled.out_of_binders): their cards count as unseen copies,
less those the photos from before still show, so nothing counts twice, until the deck is taken apart; where the copies
came from; the reservation on the Decks page staying neutral; and the API."""
import json, tempfile, unittest
from pathlib import Path
from unittest import mock

import support
import db, decks, paths, pool, suggest_sets
from web import collection
from web.common import Conflict

# Two corp decks sharing their identity and Hedge Fund: one to build, one to check against what's left.
BUILT = {"Jinteki: Personal Evolution": 1, "Hedge Fund": 3, "Ice Wall": 3}
OTHER = {"Jinteki: Personal Evolution": 1, "Hedge Fund": 2, "Enigma": 3}
CODES = {"Jinteki: Personal Evolution": "31050", "Hedge Fund": "30075", "Ice Wall": "31077", "Enigma": "31081"}
BEFORE, AFTER = "2000-01-01T10:00:00", "9000-01-01T10:00:00"  # photos read before any tick, and after every one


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


class OutOfBindersTest(unittest.TestCase):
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
            for n, t in enumerate(t for t, k in cards.items() for _ in range(k)):
                self.con.execute("INSERT INTO pockets (batch, photo, pos, read_state, title) "
                                 "VALUES (?, 'P1', ?, 'voted', ?)", (slug, f"r1c{n + 1}", t))
            db.count_pockets(self.con, slug)

    def again(self, cards):
        """The binders photographed again: the old batch removed, a new one read after the tick."""
        with self.con:
            self.con.execute("DELETE FROM batches WHERE slug = 'old'")
        self.photos("new", cards, AFTER)

    def owned(self):
        return {t: r["copies"] for t, r in pool.card_pool(self.con).items()}

    def deck_parts(self):
        return {t: [x for x in r["parts"] if x[0] == "deck"] for t, r in pool.card_pool(self.con).items()
                if any(x[0] == "deck" for x in r["parts"])}

    def tick(self, on, deck=201):
        return collection.set_out_of_binders({"deck_id": deck, "on": on})

    def test_ticked_while_the_photos_still_show_the_cards_nothing_counts_twice(self):
        before = self.owned()
        collection.set_assembled({"id": 201, "on": True})
        self.assertTrue(self.tick(True))
        self.assertEqual(self.owned(), before)
        self.assertEqual(self.deck_parts(), {})
        with self.con:  # its photos read again after the tick: still the same photos
            self.con.execute("UPDATE batches SET imported_at = ?", (AFTER,))
        self.assertEqual(self.owned(), before)

    def test_photographed_again_without_them_the_decks_copies_are_added(self):
        collection.set_assembled({"id": 201, "on": True})
        self.tick(True)
        self.again({"Enigma": 3})
        cp = pool.card_pool(self.con)
        self.assertEqual({t: r["copies"] for t, r in cp.items()}, {"Enigma": 3, **BUILT})
        self.assertEqual(cp["Hedge Fund"]["parts"], [("deck", 201, 3)])
        self.assertEqual(cp["Hedge Fund"]["seen"], 0)  # unseen: never counted as photographed
        self.assertEqual(pool.base_copies(self.con)["Ice Wall"], 3)  # before the singles, like a manually added set
        self.assertTrue(self.tick(False))
        self.assertEqual(self.owned(), {"Enigma": 3})  # not ticked: the deck's cards look missing

    def test_extra_copies_kept_in_the_binders_still_count(self):
        """Six Hedge Fund in the binders, three of them taken for the deck: six, before and after photographing."""
        with self.con:
            self.con.execute("DELETE FROM batches")
        self.photos("old", {"Jinteki: Personal Evolution": 1, "Hedge Fund": 6, "Ice Wall": 3})
        collection.set_assembled({"id": 201, "on": True})
        self.tick(True)
        self.assertEqual(self.owned()["Hedge Fund"], 6)
        self.again({"Hedge Fund": 3})
        self.assertEqual(self.owned(), {"Hedge Fund": 6, "Jinteki: Personal Evolution": 1, "Ice Wall": 3})
        self.assertEqual(pool.card_pool(self.con)["Hedge Fund"]["parts"], [("binder", "", 3), ("deck", 201, 3)])

    def test_only_what_the_old_photos_dont_show(self):
        with self.con:  # one Ice Wall fewer in the photos than the deck holds: one was never photographed
            self.con.execute("INSERT INTO corrections (batch, title, change) VALUES ('old', 'Ice Wall', -1)")
        collection.set_assembled({"id": 201, "on": True})
        self.tick(True)
        self.assertEqual(self.deck_parts(), {"Ice Wall": [("deck", 201, 1)]})
        self.assertEqual(self.owned()["Ice Wall"], 3)

    def test_two_decks_dont_both_take_the_same_old_copies(self):
        """Four Hedge Fund in the old photos, five in the two decks: one was never photographed."""
        with self.con:
            self.con.execute("DELETE FROM batches")
        self.photos("old", {"Jinteki: Personal Evolution": 1, "Hedge Fund": 4, "Ice Wall": 3, "Enigma": 3})
        for i in (202, 201):
            collection.set_assembled({"id": i, "on": True})
            self.tick(True, i)
        with self.con:  # the built deck's cards came out first
            self.con.execute("UPDATE assembled SET out_at = CASE deck_id WHEN 201 THEN '2026-01-01T10:00:00' "
                             "ELSE '2026-01-02T10:00:00' END")
        self.assertEqual(self.deck_parts(), {"Jinteki: Personal Evolution": [("deck", 202, 1)],
                                             "Hedge Fund": [("deck", 202, 1)]})
        self.assertEqual(self.owned(), {"Jinteki: Personal Evolution": 2, "Hedge Fund": 5, "Ice Wall": 3, "Enigma": 3})
        self.again({})  # both decks' cards out of the binders, and nothing else in them
        self.assertEqual(self.deck_parts(), {"Jinteki: Personal Evolution": [("deck", 201, 1), ("deck", 202, 1)],
                                             "Hedge Fund": [("deck", 201, 3), ("deck", 202, 2)],
                                             "Ice Wall": [("deck", 201, 3)], "Enigma": [("deck", 202, 3)]})

    def test_a_batch_read_between_the_two_ticks_is_old_for_the_later_deck_only(self):
        with self.con:
            self.con.execute("DELETE FROM batches")
        collection.set_assembled({"id": 201, "on": True})
        collection.set_assembled({"id": 202, "on": True})
        self.tick(True, 201)
        self.tick(True, 202)
        with self.con:
            self.con.execute("UPDATE assembled SET out_at = CASE deck_id WHEN 201 THEN '2026-01-01T10:00:00' "
                             "ELSE '2026-01-03T10:00:00' END")
        self.photos("mid", {"Jinteki: Personal Evolution": 1, "Hedge Fund": 2, "Enigma": 3}, "2026-01-02T10:00:00")
        self.assertEqual(self.deck_parts(), {"Jinteki: Personal Evolution": [("deck", 201, 1)],
                                             "Hedge Fund": [("deck", 201, 3)], "Ice Wall": [("deck", 201, 3)]})

    def test_on_top_of_the_photos_and_the_singles(self):
        collection.set_assembled({"id": 201, "on": True})
        self.tick(True)
        self.again({"Hedge Fund": 3})
        with self.con:
            collection.write_singles(self.con, {"Hedge Fund": -1})
        cp = pool.card_pool(self.con)
        self.assertEqual(cp["Hedge Fund"]["parts"], [("binder", "", 3), ("deck", 201, 3), ("removed", "", -1)])
        self.assertEqual((cp["Hedge Fund"]["copies"], cp["Hedge Fund"]["seen"]), (5, 3))

    def test_the_photos_arent_read_as_holding_them(self):
        collection.set_assembled({"id": 201, "on": True})
        self.again({"Enigma": 3})
        before = suggest_sets.recognise(self.con)
        self.tick(True)
        self.assertEqual(suggest_sets.recognise(self.con), before)

    def test_where_the_copies_came_from_only_those_added(self):
        collection.set_assembled({"id": 201, "on": True})
        self.tick(True)
        rows = {r["title"]: r for r in pool.owned_cards(self.con)}
        self.assertEqual(rows["Hedge Fund"]["from"], [{"batch": "old", "name": "Old", "copies": 3, "hand": 0}])
        self.again({"Hedge Fund": 1})
        rows = {r["title"]: r for r in pool.owned_cards(self.con)}
        self.assertEqual(rows["Hedge Fund"]["from"], [{"batch": "new", "name": "New", "copies": 1, "hand": 0},
                                                      {"deck": 201, "name": "Built deck", "copies": 3}])
        self.assertEqual(rows["Hedge Fund"]["copies"], 4)
        self.assertEqual(rows["Ice Wall"]["from"], [{"deck": 201, "name": "Built deck", "copies": 3}])

    def test_taking_the_deck_apart_clears_the_tick(self):
        collection.set_assembled({"id": 201, "on": True})
        self.tick(True)
        self.assertIsNotNone(self.con.execute("SELECT out_at FROM assembled").fetchone()[0])
        self.again({})
        self.assertTrue(collection.set_assembled({"id": 201, "on": False}))  # the copies owned changed
        self.assertEqual(collection.assembled(), {"assembled": [], "out_of_binders": []})
        self.assertEqual(self.owned(), {})
        collection.set_assembled({"id": 201, "on": True})  # assembled again: its cards are in the binders until ticked
        self.assertEqual(collection.assembled(), {"assembled": [201], "out_of_binders": []})
        self.assertEqual(self.con.execute("SELECT out_at FROM assembled").fetchone()[0], None)
        self.assertFalse(collection.set_assembled({"id": 201, "on": False}))  # nothing to count: no change in copies
        log = [(r["action"], json.loads(r["detail"])) for r in self.con.execute("SELECT action, detail FROM changes ORDER BY id")]
        self.assertEqual(log, [("assemble", {"deck": 201}), ("out-of-binders", {"deck": 201, "on": True}),
                               ("release", {"deck": 201, "out_of_binders": True}), ("assemble", {"deck": 201}),
                               ("release", {"deck": 201})])

    def test_the_tick_off_clears_when(self):
        collection.set_assembled({"id": 201, "on": True})
        self.tick(True)
        self.tick(False)
        self.assertEqual(db.rows(self.con, "SELECT out_of_binders, out_at FROM assembled"),
                         [{"out_of_binders": 0, "out_at": None}])

    def test_refused_unless_assembled_and_unchanged_when_already_so(self):
        with self.assertRaises(Conflict):
            self.tick(True)
        for bad in ({}, {"deck_id": 201}, {"deck_id": "201", "on": True}, {"deck_id": 201, "on": 1},
                    {"deck_id": True, "on": True}):
            with self.assertRaises(ValueError, msg=bad):
                collection.set_out_of_binders(bad)
        collection.set_assembled({"id": 201, "on": True})
        self.assertFalse(self.tick(False))
        self.assertTrue(self.tick(True))
        self.assertFalse(self.tick(True))
        self.assertEqual([r[0] for r in self.con.execute("SELECT action FROM changes ORDER BY id")],
                         ["assemble", "out-of-binders"])

    def test_a_deck_the_decklists_dont_have_counts_nothing(self):
        collection.set_assembled({"id": 999, "on": True})
        self.tick(True, 999)
        self.again({"Enigma": 3})
        self.assertEqual(collection.assembled()["out_of_binders"], [999])
        self.assertEqual(self.owned(), {"Enigma": 3})

    def test_the_reservation_stays_neutral(self):
        """Other decks are checked against what's left, as before the deck was built; the deck itself is complete."""
        collection.set_assembled({"id": 201, "on": True})
        before = short(self.owned(), [BUILT], OTHER)  # its cards still in the binders
        self.assertEqual(before, 3)  # the identity and 2 Hedge Fund are in the built deck
        self.tick(True)  # ticked before the binders are photographed again: the same
        self.assertEqual((short(self.owned(), [BUILT], OTHER), short(self.owned(), [BUILT], BUILT)), (before, 0))
        self.tick(False)
        self.again({"Enigma": 3})  # built, then photographed again
        self.assertEqual((short(self.owned(), [BUILT], OTHER), short(self.owned(), [BUILT], BUILT)), (before, 7))
        self.tick(True)
        self.assertEqual((short(self.owned(), [BUILT], OTHER), short(self.owned(), [BUILT], BUILT)), (before, 0))
        built = decks.build(self.con, 99)
        self.assertEqual({t: built["cards"][t]["owned"] for t in BUILT}, BUILT)  # what the page reserves from
        self.assertEqual(built["cards"]["Hedge Fund"]["binders"], "")  # not in a binder

    def test_an_assembled_deck_is_in_the_deck_data_however_short(self):
        self.again({})  # nothing in the binders: both decks far short

        def listed():
            js = decks.build(self.con)["js"].decode()
            return {d["id"]: d["missing"] for d in json.loads(js[js.index("window.DECKS = ") + 15:-2])}
        self.assertEqual(listed(), {})
        collection.set_assembled({"id": 202, "on": True})
        self.assertEqual(listed(), {202: 6})  # its cards look missing: still there, to tick
        self.tick(True, 202)
        self.assertEqual(listed(), {202: 0})
        self.assertEqual(sorted(decks.build(self.con)["cards"]), sorted(OTHER))


class OutOfBindersApiTest(unittest.TestCase):
    """The API, on the test card data's decklists: 101 is a corp deck (3 Hedge Fund among its 15 cards)."""

    @classmethod
    def setUpClass(cls):
        cls.srv = support.Server()

    @classmethod
    def tearDownClass(cls):
        cls.srv.stop()

    def test_marking_ticking_and_taking_apart(self):
        s = self.srv
        self.assertEqual(s.ok("GET", "/api/assembled"), {"assembled": [], "out_of_binders": []})
        status, _, j = s.post("/api/assembled/out-of-binders", {"deck_id": 101, "on": True})
        self.assertEqual((status, j["error"]), (409, "deck 101 isn't assembled: mark it as assembled first"))
        status, _, j = s.post("/api/assembled/out-of-binders", {"deck": 101})
        self.assertEqual((status, j["error"]), (400, 'send {"deck_id": deck, "on": true or false}'))

        j = s.ok("POST", "/api/assembled", {"id": 101, "on": True})
        self.assertEqual((j["assembled"], j["out_of_binders"], j["rebuilt"]), ([101], [], False))
        j = s.ok("POST", "/api/assembled/out-of-binders", {"deck_id": 101, "on": True})
        self.assertEqual((j["ok"], j["assembled"], j["out_of_binders"], j["rebuilt"]), (True, [101], [101], True))
        self.assertEqual(j["state"]["summary"], {"titles": 6, "cards": 15})
        self.assertEqual(s.ok("GET", "/api/assembled"), {"assembled": [101], "out_of_binders": [101]})
        owned = {r["title"]: r for r in s.ok("GET", "/api/owned")["owned"]}
        self.assertEqual(owned["Hedge Fund"]["from"], [{"deck": 101, "name": "Test corp deck", "copies": 3}])
        js = s.get("/api/decks.js")[2]
        cards = json.loads(js[len("window.CARDS = "):js.index(";\nwindow.DECKS = ")])
        self.assertEqual((cards["Hedge Fund"]["owned"], cards["Hedge Fund"]["binders"]), (3, ""))

        j = s.ok("POST", "/api/assembled", {"id": 101, "on": False})  # taken apart: the tick goes with it
        self.assertEqual((j["assembled"], j["out_of_binders"], j["rebuilt"]), ([], [], True))
        self.assertEqual(s.ok("GET", "/api/owned")["owned"], [])
        log = [(c["action"], c["detail"]) for c in s.ok("GET", "/api/changes?limit=3")["changes"]]
        self.assertEqual(log, [("release", {"deck": 101, "out_of_binders": True}),
                               ("out-of-binders", {"deck": 101, "on": True}), ("assemble", {"deck": 101})])


if __name__ == "__main__":
    unittest.main()
