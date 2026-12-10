"""A batch from upload to delete, through the real pipeline (run-binder.sh, ocr.py, validate.py, pockets.py, the
import), with a fake AI server reading a made-up photo of four cards (support.binder_photo and FakeAI): upload, cards
per pocket set before the first reading (as the upload pop-up does), read, the cards in the collection and on the Review screen, a pocket fixed, a title corrected, cards per pocket set, the
photo turned and read again, then the batch deleted. Needs Pillow (the container has it; elsewhere, a venv with it)."""
import io, time, unittest, zipfile
from pathlib import Path
from urllib.parse import quote

import support

NAME = "Flow Test"
B = f"/api/batches/{quote(NAME)}"


@unittest.skipUnless(support.has_pillow(), "needs Pillow")
class BatchFlowTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.ai = support.FakeAI()
        cls.srv = support.Server()
        cls.srv.ok("POST", "/api/settings", {"settings": {
            "base_url": cls.ai.url, "model": "test-model", "thinking_style": "none", "parallel": "2",
            "timeout": "30", "image_side": "800"}})

    @classmethod
    def tearDownClass(cls):
        cls.srv.stop()
        cls.ai.close()

    def wait_for_reading(self, timeout=120):
        """Until the batch's reading job ends; its status then."""
        end = time.time() + timeout
        while time.time() < end:
            st = self.srv.ok("GET", B + "/status")
            if not st["running"]:
                return st
            time.sleep(0.3)
        self.fail(f"still reading after {timeout} s: {st['log']}")

    def counts(self):
        """Title -> copies the batch gives (pockets read x cards per pocket, plus corrections), titles at 0 left out."""
        out = {c["title"]: c["read"] + c["change"] for c in self.srv.ok("GET", B + "/cards")["cards"]}
        return {t: n for t, n in out.items() if n}

    def test_a_batch_from_upload_to_delete(self):
        # upload: a zip of one photo, in a folder, with a file that isn't a photo
        photo = Path(self.srv.folder) / "IMG_0001.jpg"
        support.binder_photo(photo)
        z = io.BytesIO()
        with zipfile.ZipFile(z, "w") as zf:
            zf.write(photo, "binder/IMG_0001.jpg")
            zf.writestr("binder/notes.txt", "not a photo")
        status, _, j = self.srv.request("POST", f"/api/batches/upload?name={quote(NAME)}", raw=z.getvalue(),
                                        headers={"Content-Type": "application/zip"})
        self.assertEqual((status, j["photos"], j["skipped"]), (200, 1, 1), j)
        self.assertEqual(self.srv.post(f"/api/batches/upload?name={quote(NAME)}", None, raw=z.getvalue())[0], 400)

        # cards per pocket after the upload and before the reading, as the upload pop-up sends them: kept for the import
        j = self.srv.ok("POST", B + "/pocket-cards", {"cards": 2})
        self.assertEqual((j["pocket_cards"], j["processed"], j["rebuilt"]), (2, False, False))

        # read it: three reads of the page, the grid, a close-up of each pocket, the vote, the import
        self.srv.ok("POST", B + "/process", {"side": "corp", "hints": {}})
        st = self.wait_for_reading()
        self.assertTrue(st["processed"], st["log"])
        self.assertEqual(st["log"][-1], "Imported 4 cards")  # the page's line; the file keeps the full one
        self.assertEqual(st["reads"], {"low": 1, "medium": 1, "xhigh": 1})
        want = {"Hedge Fund": 1, "Ice Wall": 1, "Enigma": 1, "Wotan": 1}  # "Wotn" matched as Wotan, a corp card
        self.assertEqual(self.counts(), {t: 2 for t in want})  # the first import took the 2 per pocket set before it
        j = self.srv.ok("GET", "/api/batches")
        listed = {b["name"]: b for b in j["batches"]}
        self.assertEqual((listed[NAME]["pocket_cards"], listed[NAME]["cards"]), (2, 8))
        self.assertEqual((listed[NAME]["unchecked"], listed[NAME]["unchecked_cards"]), (0, 0))  # every pocket settled
        self.assertEqual((j["unchecked"], j["unchecked_cards"], j["unchecked_batches"], j["unchecked_names"]),
                         (0, 0, 0, []))
        self.assertEqual(self.srv.ok("GET", "/api/unchecked"), {k: j[k] for k in (
            "unchecked", "unchecked_cards", "unchecked_batches", "unchecked_names")})
        j = self.srv.ok("POST", B + "/pocket-cards", {"cards": 1})  # back to one: the counts as read
        self.assertEqual((j["was"], j["rebuilt"], j["corrections_to_review"]), (2, True, []))
        self.assertEqual(self.counts(), want)
        reads = [p for p, _ in self.ai.seen if p.endswith("/chat/completions")]
        self.assertEqual(len(reads), 3 + 4)  # three page reads, four close-ups

        # the Review screen: a 2 x 2 grid, each pocket voted and placed where its card is
        ph = self.srv.ok("GET", B + "/photos")["photos"][0]
        self.assertEqual((ph["photo"], ph["rows"], ph["cols"]), ("IMG_0001", 2, 2))
        by_pos = {x["pos"]: x for x in ph["pockets"]}
        self.assertEqual({p: x["title"] for p, x in by_pos.items()},
                         {"r1c1": "Hedge Fund", "r1c2": "Ice Wall", "r2c1": "Enigma", "r2c2": "Wotan"})
        self.assertTrue(all(x["state"] == "voted" and x["box"] for x in by_pos.values()))
        self.assertEqual(self.srv.get(f"{B}/photo/IMG_0001.jpg?w=160")[0], 200)

        # a pocket fixed by hand: the counts follow; reverted: back as read
        j = self.srv.ok("POST", B + "/pockets", {"photo": "IMG_0001", "pos": "r2c2", "title": "Snare!"})
        self.assertEqual((j["pocket"]["state"], j["rebuilt"]), ("fixed", True))
        self.assertEqual(self.counts(), {**{k: v for k, v in want.items() if k != "Wotan"}, "Snare!": 1})
        self.srv.ok("POST", B + "/pockets", {"photo": "IMG_0001", "pos": "r2c2", "revert": True})
        self.assertEqual(self.counts(), want)

        # a title correction counts on top of the photos
        self.srv.ok("POST", B + "/corrections", {"changes": {"Hedge Fund": 2}, "note": "two behind the front one"})
        self.assertEqual(self.counts()["Hedge Fund"], 3)
        cards = {c["title"]: c for c in self.srv.ok("GET", "/api/cards")["cards"]}
        self.assertEqual(cards["Hedge Fund"]["owned"], 3)

        # two cards in each pocket: twice the copies, the correction counted once and marked to check
        j = self.srv.ok("POST", B + "/pocket-cards", {"cards": 2})
        self.assertEqual((j["pocket_cards"], j["was"], j["rebuilt"], j["corrections_to_review"]),
                         (2, 1, True, ["Hedge Fund"]))
        doubled = {**{t: 2 for t in want}, "Hedge Fund": 2 + 2}
        self.assertEqual({c["title"]: c["read"] + c["change"] for c in j["cards"]}, doubled)
        self.assertEqual(self.counts(), doubled)
        self.assertEqual({c["title"]: c["pockets"] for c in j["cards"]}, want)
        cards = {c["title"]: c for c in self.srv.ok("GET", "/api/cards")["cards"]}
        self.assertEqual((cards["Hedge Fund"]["owned"], cards["Ice Wall"]["owned"]), (4, 2))
        # the Review screen's "Your earlier changes" shows the correction's own note: why it's marked
        ph = self.srv.ok("GET", B + "/photos")
        self.assertEqual(ph["pocket_cards"], 2)  # the Review header: pockets, and the cards they hold
        fixes = ph["corrections"]
        self.assertEqual(fixes["Hedge Fund"]["change"], 2)
        self.assertRegex(fixes["Hedge Fund"]["review"], r"^Copies in each pocket changed from 1 to 2 on \d{4}-\d\d-\d\d\. "
                                                         r"Your change of \+2 was made before that, so it may now count twice\.$")

        # turned a quarter and read again from the start: the same cards, the turn recorded, the cards per pocket kept
        self.srv.ok("POST", B + "/grid", {"photo": "IMG_0001", "turn": 90, "frame": None})
        self.assertTrue(self.wait_for_reading()["processed"])
        self.assertEqual(self.counts(), doubled)
        rot = (Path(self.srv.env["NETDECKER_RUNS"]) / "flow-test" / "rotations.txt").read_text()
        self.assertIn("IMG_0001 90 manual", rot)

        # every write is in the change log
        actions = {c["action"] for c in self.srv.ok("GET", "/api/changes?limit=100")["changes"]}
        self.assertTrue({"settings", "import-batch", "pocket", "corrections", "pocket-cards", "turn"} <= actions, actions)

        # deleted, cards and all
        self.assertEqual(self.srv.ok("POST", B + "/delete", {})["rebuilt"], True)
        self.assertNotIn(NAME, [b["name"] for b in self.srv.ok("GET", "/api/batches")["batches"]])
        self.assertFalse((Path(self.srv.env["NETDECKER_PHOTOS"]) / NAME).exists())
        self.assertNotIn("Hedge Fund", {c["title"] for c in self.srv.ok("GET", "/api/cards")["cards"] if c["owned"]})
        self.assertNotIn("Traceback", self.srv.log.read_text())


if __name__ == "__main__":
    unittest.main()
