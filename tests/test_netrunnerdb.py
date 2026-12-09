"""NetrunnerDB on the Settings page: its fields checked and saved beside the AI settings (neither save clears the
other), and Refresh now fetching the card data, set symbols and recent decklists from the address saved there."""
import json, shutil, tempfile, threading, time, unittest
from datetime import date, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import support
import db
from web import ai, netrunnerdb


class SettingsTest(unittest.TestCase):
    def test_fields_are_checked_with_a_reason(self):
        self.assertEqual(netrunnerdb.check({}), netrunnerdb.DEFAULTS)
        self.assertEqual(netrunnerdb.check({"nrdb_api": " https://nrdb.example/api/ ", "nrdb_recount_days": "007"}),
                         {**netrunnerdb.DEFAULTS, "nrdb_api": "https://nrdb.example/api", "nrdb_recount_days": "7"})
        for bad, says in (({"nrdb_api": "nrdb.example"}, "NetrunnerDB address"),
                          ({"nrdb_images": "https://img.example/card.jpg"}, "{code}"),
                          ({"nrdb_images": "img/{code}.jpg"}, "Card pictures"),
                          ({"nrdb_recount_days": "a week"}, "whole number"),
                          ({"nrdb_recount_days": "-1"}, "from 0 to 3,650")):
            with self.assertRaises(ValueError) as e:
                netrunnerdb.check(bad)
            self.assertIn(says, str(e.exception), bad)

    def test_saved_beside_the_ai_settings_and_neither_clears_the_other(self):
        con = db.connect(Path(tempfile.mkdtemp(dir=support.TMP)) / "t.db")
        with con:
            self.assertTrue(netrunnerdb.write(con, {"nrdb_images": "https://img.example/{code}.png"}))
            ai.write_settings(con, {"settings": {"parallel": "3"}})
        self.assertEqual(netrunnerdb.saved(con), {"nrdb_images": "https://img.example/{code}.png"})
        self.assertEqual(ai.saved_settings(con), {"parallel": "3"})
        self.assertEqual(netrunnerdb.env(con), {"NRDB_IMAGES": "https://img.example/{code}.png"})
        with con:
            self.assertFalse(netrunnerdb.write(con, {}))  # nothing new
            self.assertTrue(netrunnerdb.write(con, {"nrdb_images": ""}))  # back to NetrunnerDB's own
        self.assertEqual((netrunnerdb.saved(con), ai.saved_settings(con)), ({}, {"parallel": "3"}))
        self.assertEqual(con.execute("SELECT action FROM changes ORDER BY id DESC").fetchone()[0], "nrdb-settings")


class FakeNRDB(BaseHTTPRequestHandler):
    """NetrunnerDB's API under /api, from the test card data, with no decklists on any day; and its website's icon
    font at the root, made up (tests/fixtures/symbols), or broken if font_broken."""
    seen, agents, font_broken = [], set(), False
    ICONS = {"/netrunnerfont.css": "netrunnerfont.css", "/fonts/netrunner.svg": "netrunner.svg"}

    def do_GET(self):
        FakeNRDB.seen.append(self.path)
        FakeNRDB.agents.add(self.headers.get("User-Agent"))
        name = self.path.removeprefix("/api/")
        if name in ("cards", "packs", "cycles", "prebuilts"):
            time.sleep(0.3)  # long enough to find the refresh still running
            body = (support.FIXTURE / f"{name}.json").read_bytes()
        elif self.path in self.ICONS:
            body = (support.FIXTURE.parent / "symbols" / self.ICONS[self.path]).read_bytes()
            if FakeNRDB.font_broken and self.path.endswith(".svg"):
                body = body[:200]
        elif name.startswith("decklists/by_date/"):
            body = json.dumps({"success": True, "data": []}).encode()
        else:
            self.send_error(404)
            return
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *a):
        pass


@unittest.skipUnless(shutil.which("curl"), "refresh.sh needs curl")
class RefreshTest(unittest.TestCase):
    def setUp(self):
        self.fake = ThreadingHTTPServer(("127.0.0.1", 0), FakeNRDB)
        threading.Thread(target=self.fake.serve_forever, daemon=True).start()
        folder = Path(tempfile.mkdtemp(prefix="netdecker-nrdb-", dir=support.TMP))
        places = support.data_folder(folder)
        shutil.rmtree(folder / "nrdb" / "decklists")  # a new install: no decklists yet
        self.server = support.Server(places, folder)
        self.folder = folder

    def tearDown(self):
        self.server.stop()
        self.fake.shutdown()
        self.fake.server_close()

    def test_refresh_now_uses_the_saved_address(self):
        s = self.server
        api = f"http://127.0.0.1:{self.fake.server_port}/api"
        status, _, j = s.post("/api/settings", {"nrdb": {"nrdb_api": "not an address"}})
        self.assertEqual(status, 400)
        self.assertIn("NetrunnerDB address", j["error"])
        j = s.ok("POST", "/api/settings", {"nrdb": {"nrdb_api": api + "/", "nrdb_recount_days": "2"}})
        self.assertEqual((j["changed"], j["nrdb"]["settings"]["nrdb_api"]), (True, api))
        self.assertEqual(s.ok("GET", "/api/settings")["nrdb"]["settings"]["nrdb_recount_days"], "2")
        self.assertEqual(s.ok("POST", "/api/settings", {"settings": {"parallel": "3"}})["nrdb"]["settings"]["nrdb_api"],
                         api)  # the AI save leaves them alone

        FakeNRDB.seen.clear(), FakeNRDB.agents.clear()
        self.assertTrue(s.ok("POST", "/api/nrdb/refresh", {})["running"])
        status, _, j = s.post("/api/nrdb/refresh", {})
        self.assertEqual((status, j["error"]), (400, "A NetrunnerDB refresh is already running: wait for it to finish."))
        for _ in range(300):
            j = s.ok("GET", "/api/nrdb")
            if not j["running"]:
                break
            time.sleep(0.1)
        log = "\n".join(j["log"])
        self.assertTrue(j["ok"], log)
        days = [str(date.today() - timedelta(days=n)) for n in (2, 1, 0)]
        self.assertEqual((j["cards"], j["decklists"], j["first_day"], j["last_day"]), (36, 3, days[0], days[2]))
        self.assertIn("done:", log)
        self.assertEqual(sorted(FakeNRDB.seen), sorted(["/api/cards", "/api/packs", "/api/prebuilts", "/api/cycles"]
                                                       + [f"/api/decklists/by_date/{d}" for d in days]
                                                       + ["/netrunnerfont.css", "/fonts/netrunner.svg"]))
        self.assertTrue((self.folder / "nrdb" / "refresh.log").exists())
        # the set symbols: from the website at the API's address, without its path
        self.assertIn("set symbols for 4 cycles; none for core2, spin", log)
        self.assertEqual((j["symbols"], FakeNRDB.agents), (4, {"Netdecker/dev"}))  # every request: card data too

        FakeNRDB.font_broken = True  # a broken font: the refresh goes on, and the last symbols are kept
        try:
            j = self.refreshed()
        finally:
            FakeNRDB.font_broken = False
        log = "\n".join(j["log"])
        self.assertTrue(j["ok"], log)
        self.assertIn("set symbols: not updated, any from an earlier refresh are kept (the icon font isn't", log)
        self.assertIn("done:", log)
        self.assertEqual(j["symbols"], 4)

    def refreshed(self):
        """Refresh now, and its status once it has finished."""
        self.server.ok("POST", "/api/nrdb/refresh", {})
        for _ in range(300):
            j = self.server.ok("GET", "/api/nrdb")
            if not j["running"]:
                return j
            time.sleep(0.1)
        self.fail("the refresh didn't finish")


if __name__ == "__main__":
    unittest.main()
