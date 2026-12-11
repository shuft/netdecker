"""Turning what a read says into cards: matching titles (within a batch's side, factions and sets), identities named
without their subtitle, the printing from a close-up, labels lined up with the photo's grid, and the vote placed in
pockets."""
import json, shutil, subprocess, tempfile, unittest
from collections import Counter
from pathlib import Path

import support
import validate


def slot(title, subtitle="", status="clear", pos="r1c1"):
    return {"pos": pos, "title": title, "subtitle": subtitle, "status": status}


def batch_folder(side="", hints=None):
    d = Path(tempfile.mkdtemp(dir=support.TMP))
    if side:
        (d / "side.txt").write_text(side + "\n")
    if hints is not None:
        (d / "hints.json").write_text(json.dumps(hints))
    return d


class MatcherTest(unittest.TestCase):
    def setUp(self):
        self.any = validate.Matcher()

    def title(self, m, s):
        key, label = m.read_slot(s)
        return m.title(key) if key else label

    def test_exact_and_near_titles(self):
        self.assertEqual(self.title(self.any, slot("Hedge Fund")), "Hedge Fund")
        self.assertEqual(self.title(self.any, slot("HEDGE FUND.")), "Hedge Fund")
        self.assertEqual(self.title(self.any, slot("Corroderr")), "Corroder")
        self.assertTrue(self.title(self.any, slot("Quantum Bagel")).startswith("no match"))

    def test_what_isnt_a_card_is_skipped_or_said(self):
        self.assertEqual(self.any.read_slot(slot("", status="empty")), (None, "skip"))
        self.assertEqual(self.any.read_slot(slot("Hedge Fund", status="back")), (None, "skip"))
        self.assertTrue(self.any.read_slot(slot(""))[1].startswith("unreadable"))

    def test_the_batch_side_decides_a_near_miss(self):
        # "Wyrm" is a runner program and "Wotan" corp ICE: a corp binder's misread goes to the corp card
        corp = validate.Matcher(batch_folder("corp"))
        self.assertEqual(corp.limited, "corp cards")
        self.assertEqual(self.title(corp, slot("Wotn")), "Wotan")
        self.assertTrue(self.title(corp, slot("Corroder")).startswith("no match"))  # a runner card
        runner = validate.Matcher(batch_folder("runner"))
        self.assertEqual(self.title(runner, slot("Corrodr")), "Corroder")
        self.assertTrue(self.title(runner, slot("Wotan")).startswith("no match"))  # corp ICE
        self.assertTrue(self.title(runner, slot("Wyrn")).startswith("no match"))  # short titles must be read closer

    def test_hints_narrow_only_when_asked(self):
        hints = {"factions": ["jinteki"], "sets": ["core"]}
        self.assertEqual(validate.Matcher(batch_folder("corp", hints)).limited, "corp cards")
        m = validate.Matcher(batch_folder("corp", {**hints, "narrow": True}))
        self.assertEqual(m.limited, "corp cards; factions jinteki; 1 set")
        self.assertEqual(sorted(m.title(k) for k in m.titles), ["Jinteki: Personal Evolution", "Snare!"])

    def test_identities(self):
        self.assertEqual(self.title(self.any, slot("Gabriel Santiago", "Consummate Professional")),
                         "Gabriel Santiago: Consummate Professional")
        self.assertEqual(self.title(self.any, slot("Gabriel Santiago", "Consumate Profesional")),
                         "Gabriel Santiago: Consummate Professional")
        self.assertEqual(self.title(self.any, slot("Gabriel Santiago")), "Gabriel Santiago: Consummate Professional")
        # a faction's name alone could be any of its identities
        self.assertTrue(self.title(self.any, slot("Jinteki")).startswith("identity, subtitle unread"))


class PrintingTest(unittest.TestCase):
    ix = staticmethod(validate.index)

    def test_one_printing_needs_no_close_up(self):
        self.assertEqual(validate.printing(self.ix(), validate.norm("Wotan"), None), "04030")

    def test_the_close_up_picks_the_printing(self):
        key = validate.norm("Hedge Fund")
        self.assertEqual(validate.printing(self.ix(), key, None), "")  # four printings: can't tell
        self.assertEqual(validate.printing(self.ix(), key, {"number": "146"}), "25146")  # System Core 2019
        self.assertEqual(validate.printing(self.ix(), key, {"number": "075", "bottom_line": "Kira L. Nguyen"}), "30075")
        # illustrator alone (2) is enough only when it singles one out: Mark Molnar drew two of them
        self.assertEqual(validate.printing(self.ix(), key, {"bottom_line": "Illus. Mark Molnar"}), "")
        self.assertEqual(validate.printing(self.ix(), key, {"bottom_line": "Illus. Mark Molnar © 2017 FFG"}), "20132")


class AlignTest(unittest.TestCase):
    """Reads number pockets their own way round empty (yellow) ones."""
    grid = {"cells": {f"r{r}c{c}": [0, 0, 1, 1] for r in (1, 2, 3) for c in (1, 2, 3)},
            "empty": ["r1c1", "r1c2", "r1c3", "r2c2"]}

    def test_a_read_that_skipped_the_yellow_row(self):
        # the cards are in rows 2 and 3; this read counted them as rows 1 and 2
        to = validate.align(self.grid, ["r1c1", "r1c3", "r2c1", "r2c2", "r2c3"])
        self.assertEqual(to, {"r1c1": "r2c1", "r1c3": "r2c3", "r2c1": "r3c1", "r2c2": "r3c2", "r2c3": "r3c3"})

    def test_a_read_that_counted_only_the_cards_in_a_row(self):
        # row 2 has a yellow sleeve in the middle: its two cards read as c1 and c2
        to = validate.align(self.grid, ["r2c1", "r2c2", "r3c1", "r3c2", "r3c3"])
        self.assertEqual((to["r2c1"], to["r2c2"]), ("r2c1", "r2c3"))

    def test_without_yellow_labels_stand(self):
        self.assertEqual(validate.align({"cells": self.grid["cells"], "empty": []}, ["r1c1", "r9c9"]),
                         {"r1c1": "r1c1", "r9c9": "r9c9"})


class PlaceTest(unittest.TestCase):
    """The vote placed in pockets: where most reads put a card, a close-up settling a pocket they didn't agree on."""
    grid = {"cells": {"r1c1": [0, 0, .5, 1], "r1c2": [.5, 0, 1, 1]}, "empty": [], "how": "reads"}

    def setUp(self):
        self.m = validate.Matcher(batch_folder("corp"))
        self.k = {t: validate.norm(t) for t in ("Hedge Fund", "Ice Wall", "Enigma")}

    def test_voted_cards_go_where_most_reads_put_them(self):
        hf, iw = self.k["Hedge Fund"], self.k["Ice Wall"]
        pockets, settled = validate.place(self.m, Counter({hf: 1, iw: 1}), Counter({(hf, "r1c1"): 3, (iw, "r1c2"): 2,
                                          (iw, "r1c1"): 1}), {}, {}, self.grid)
        self.assertEqual([(p["pos"], p["state"], p["title"]) for p in pockets],
                         [("r1c1", "voted", "Hedge Fund"), ("r1c2", "voted", "Ice Wall")])
        self.assertEqual(settled, Counter())

    def test_a_close_up_settles_what_the_reads_didnt_agree_on(self):
        hf = self.k["Hedge Fund"]
        at = {"r1c2": [{"run": "low", "read": "Enigma", "title": "Enigma"}, {"run": "medium", "read": "Ice Wal",
                                                                             "title": "Ice Wall"}]}
        crop = {"r1c1": {"title": "Hedge Fund"}, "r1c2": {"title": "Ice Wall"}}
        pockets, settled = validate.place(self.m, Counter({hf: 1}), Counter({(hf, "r1c1"): 3}), at, crop, self.grid)
        by = {p["pos"]: p for p in pockets}
        self.assertEqual((by["r1c2"]["state"], by["r1c2"]["title"], by["r1c2"]["flag"]),
                         ("voted", "Ice Wall", validate.SETTLED))
        self.assertEqual(settled, Counter({self.k["Ice Wall"]: 1}))
        self.assertEqual(by["r1c1"]["flag"], "")  # the close-up agreed

    def test_a_close_up_never_overrules_the_vote_but_flags_it(self):
        hf = self.k["Hedge Fund"]
        pockets, _ = validate.place(self.m, Counter({hf: 1}), Counter({(hf, "r1c1"): 3}), {},
                                    {"r1c1": {"title": "Enigma"}}, self.grid)
        self.assertEqual((pockets[0]["title"], pockets[0]["flag"]), ("Hedge Fund", "close-up read: Enigma"))

    def test_a_card_voted_in_but_not_placed(self):
        hf = self.k["Hedge Fund"]
        pockets, _ = validate.place(self.m, Counter({hf: 2}), Counter({(hf, "r1c1"): 3}), {}, {}, self.grid)
        self.assertEqual([(p["pos"], p["title"]) for p in pockets if p["title"]],
                         [("r1c1", "Hedge Fund"), ("?1", "Hedge Fund")])


@unittest.skipUnless(shutil.which("bash"), "needs bash")
class SlugTest(unittest.TestCase):
    def test_the_shell_and_python_name_a_batch_folder_the_same(self):
        import subprocess
        from paths import slug
        for name in ("Binder 1", "My Binder_2-b", "ABC xyz"):
            sh = subprocess.run(["bash", "-c", "printf '%s' \"$1\" | tr 'A-Z ' 'a-z-'", "-", name],
                                capture_output=True, text=True).stdout
            self.assertEqual(slug(name), sh, name)


@unittest.skipUnless(shutil.which("node"), "node isn't installed")
class TodoReasonTest(unittest.TestCase):
    """The collection page's To check list (collection.js todoReason), run in node: the few words for why a pocket is
    on it come from the first part of its flag that says, for the flags validate.py writes."""

    def test_the_reason_follows_the_flag(self):
        src = (support.CAT / "site" / "collection.js").read_text()
        start = src.index("function todoReason(k)")
        fn = src[start:src.index("\n}\n", start) + 2]
        cases = [
            ({"state": "review", "flag": "close-up read: Enigma"}, "unsure which card"),
            ({"state": "voted", "flag": "close-up read: no card"}, "close-up shows no card"),
            ({"state": "voted", "flag": "close-up read: Enigma"}, "close-up shows another card"),
            ({"state": "voted", "flag": "the photo shows an empty sleeve here"}, "photo shows an empty sleeve"),
            ({"state": "voted", "flag": "accepted, but which pocket it's in isn't clear"}, "not placed on the photo"),
            ({"state": "voted", "flag": validate.SETTLED + "; the photo shows an empty sleeve here"}, "photo shows an empty sleeve"),
            ({"state": "voted", "flag": "close-up read: no card; the photo shows an empty sleeve here"}, "close-up shows no card"),
            ({"state": "voted", "flag": "something new"}, "needs verification"),
        ]
        js = fn + f"\nconsole.log(JSON.stringify({json.dumps([k for k, _ in cases])}.map(todoReason)));"
        r = subprocess.run(["node", "-e", js], capture_output=True, text=True, timeout=30)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(json.loads(r.stdout), [want for _, want in cases])


if __name__ == "__main__":
    unittest.main()
