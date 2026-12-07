"""Storage on the Settings page: each place shown with its size and free space, places the environment sets left
alone, other places checked and saved for the next start, and the next start using them."""
import json, os, tempfile, unittest
from pathlib import Path
from unittest import mock

import support
import db, paths
from web import storage

PLACE_VARS = [var for var, _ in paths.PLACES.values()]


def folder_with_saved_places():
    """A data folder whose places come from a saved file, not the environment: (folder, env for the server)."""
    folder = Path(tempfile.mkdtemp(prefix="netdecker-storage-", dir=support.TMP))
    places = support.data_folder(folder)
    keys = {var: key for key, (var, _) in paths.PLACES.items()}
    (folder / "netdecker.json").write_text(json.dumps({"places": {keys[v]: places[v] for v in PLACE_VARS}}))
    return folder, {**{v: "" for v in PLACE_VARS}, "NETDECKER_CONFIG": str(folder / "netdecker.json")}


class CheckTest(unittest.TestCase):
    """storage.check and write in this process: the environment's places patched away, a file of our own."""

    def setUp(self):
        self.folder, env = folder_with_saved_places()
        self.env = mock.patch.dict(os.environ, env)
        self.env.start()
        self.config = mock.patch.object(paths, "CONFIG", self.folder / "netdecker.json")
        self.config.start()

    def tearDown(self):
        self.config.stop()
        self.env.stop()

    def test_places_are_checked_with_a_reason(self):
        (self.folder / "a-file").write_text("x")
        for values, says in (({"photos": "photos"}, "full path"), ({"photos": str(self.folder / "a-file")}, "is a file"),
                             ({"db": str(self.folder)}, "is a folder"), ({"bin": "/x"}, "unknown place"),
                             ({"images": str(self.folder / "nrdb" / "img")}, "separate folders"),
                             ({"photos": "/no/such/place/at/all"}, "can't write")):
            with self.assertRaises(ValueError) as e:
                storage.check(values)
            self.assertIn(says, str(e.exception), values)
        self.assertEqual(storage.check({"images": str(self.folder / "new" / "img"), "runs": ""}),
                         {"images": str(self.folder / "new" / "img"), "runs": ""})

    def test_a_place_the_environment_sets_cant_be_changed_here(self):
        with mock.patch.dict(os.environ, {"NETDECKER_PHOTOS": "/from/env"}):
            with self.assertRaises(ValueError) as e:
                storage.check({"photos": str(self.folder / "elsewhere")})
        self.assertIn("NETDECKER_PHOTOS", str(e.exception))

    def test_saved_whole_with_the_rest_of_the_file_kept(self):
        doc = json.loads(paths.CONFIG.read_text())
        paths.CONFIG.write_text(json.dumps({**doc, "later": {"kept": True}}))
        con = db.connect(self.folder / "t.db")
        new = str(self.folder / "pictures")
        with con:
            self.assertTrue(storage.write(con, {"images": new, "runs": ""}))
            self.assertFalse(storage.write(con, {"images": new}))  # nothing new
        saved = json.loads(paths.CONFIG.read_text())
        self.assertEqual((saved["places"]["images"], "runs" in saved["places"], saved["later"]), (new, False, {"kept": True}))
        self.assertFalse(paths.CONFIG.with_name("netdecker.json.new").exists())
        self.assertEqual(con.execute("SELECT action FROM changes ORDER BY id DESC").fetchone()[0], "storage")


class ViewTest(unittest.TestCase):
    def test_each_place_with_its_size_and_where_it_comes_from(self):
        v = {p["key"]: p for p in storage.view()["places"]}
        self.assertEqual(list(v), list(paths.PLACES))
        self.assertEqual(v["nrdb"]["env"], "NETDECKER_NRDB")  # the tests set every place by the environment
        fixture = sum(f.stat().st_size for f in support.FIXTURE.rglob("*") if f.is_file())
        self.assertEqual(v["nrdb"]["size"], fixture)  # the test card data, copied there
        self.assertTrue(0 < v["nrdb"]["free"] < v["nrdb"]["disk"])
        self.assertEqual(v["photos"]["path"], str(paths.PHOTOS))


class SavedForTheNextStartTest(unittest.TestCase):
    def test_a_new_place_is_used_from_the_next_start(self):
        folder, env = folder_with_saved_places()
        s = support.Server(env, folder)
        try:
            places = {p["key"]: p for p in s.ok("GET", "/api/storage")["places"]}
            self.assertEqual((places["images"]["path"], places["images"]["env"]), (str(folder / "img"), ""))
            new = folder / "pictures"
            status, _, j = s.post("/api/settings", {"storage": {"images": "pictures"}})
            self.assertEqual(status, 400)
            self.assertIn("Card pictures: enter a full path", j["error"])
            j = s.ok("POST", "/api/settings", {"storage": {"images": str(new)}})
            self.assertTrue(j["moved"])
            images = {p["key"]: p for p in s.ok("GET", "/api/storage")["places"]}["images"]
            self.assertEqual((images["path"], images["next"]), (str(folder / "img"), str(new)))  # not until a restart
        finally:
            s.stop()
        s = support.Server(env, folder)
        try:
            images = {p["key"]: p for p in s.ok("GET", "/api/storage")["places"]}["images"]
            self.assertEqual((images["path"], images["saved"]), (str(new), str(new)))
        finally:
            s.stop()

    def test_the_containers_places_are_refused(self):
        s = support.Server()  # every place set by the environment, as in the container
        try:
            status, _, j = s.post("/api/settings", {"storage": {"photos": "/elsewhere"}})
            self.assertEqual(status, 400)
            self.assertIn("set by NETDECKER_PHOTOS", j["error"])
        finally:
            s.stop()


if __name__ == "__main__":
    unittest.main()
