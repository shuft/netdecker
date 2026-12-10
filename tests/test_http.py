"""The server's HTTP side: who it answers, what it refuses, how it reports errors, its limits, and the saved AI key.
Optional HTTPS. Each server runs on a data folder of its own (support.Server): nothing of yours is read or changed."""
import re, shutil, socket, ssl, subprocess, sys, tempfile, time, unittest
from pathlib import Path

import support
from test_store import write_reading


class ServerTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.srv = support.Server()
        cls.fakes = [support.FakeAI(), support.FakeAI()]

    @classmethod
    def tearDownClass(cls):
        cls.srv.stop()
        for f in cls.fakes:
            f.close()

    # who the server answers
    def test_answers_its_own_names(self):
        for host in (f"127.0.0.1:{self.srv.port}", f"localhost:{self.srv.port}", "netdecker.test", "netdecker.test:80",
                     "localhost:8080", "NetDecker.test:8443", f"[::1]:{self.srv.port}"):  # any port: Docker may publish on any
            self.assertEqual(self.srv.get("/api/settings", host=host)[0], 200, host)

    def test_health(self):  # Docker's health check and deploy.sh ask this
        self.assertEqual(self.srv.ok("GET", "/api/health"), {"ok": True, "version": "dev"})
        self.assertEqual(self.srv.get("/api/health", host="evil.test")[0], 403)

    def test_refuses_other_names(self):
        for method in ("GET", "HEAD", "POST"):
            status, _, _ = self.srv.request(method, "/api/settings", host="evil.test", body={} if method == "POST" else None)
            self.assertEqual(status, 403, method)
        for host in ("netdecker.test.evil.test", "evil.test:80", "localhost.evil.test:8080"):
            self.assertEqual(self.srv.get("/api/settings", host=host)[0], 403, host)
        self.assertIn("ALLOWED_HOSTS", self.srv.get("/collection.html", host="evil.test")[2])

    def test_writes_only_from_its_own_pages(self):
        p = self.srv.port
        self.assertEqual(self.srv.post("/api/settings", {}, origin="http://evil.test")[0], 403)
        self.assertEqual(self.srv.post("/api/settings", {}, origin=f"http://127.0.0.1:{p}")[0], 200)
        self.assertEqual(self.srv.post("/api/settings", {}, origin=f"https://127.0.0.1:{p}")[0], 200)  # a proxy's https
        self.assertEqual(self.srv.post("/api/settings", {})[0], 200)  # a script: no Origin

    # errors
    def test_a_bad_request_gets_400_and_a_message(self):
        status, _, j = self.srv.get("/api/changes?limit=lots")
        self.assertEqual(status, 400)
        self.assertIn("error", j)
        status, _, j = self.srv.post("/api/assembled", {})  # a field missing: the request's fault, not a bug
        self.assertEqual((status, j["error"]), (400, 'send {"id": deck, "on": true or false}, or {"import": [deck ids]}'))

    def test_what_isnt_there_gets_404(self):
        self.assertEqual(self.srv.get("/api/nothing")[0], 404)
        self.assertEqual(self.srv.post("/api/nothing", {})[0], 404)
        self.assertEqual(self.srv.get("/api/batches/Nope/photos")[2], {"error": "no processed batch named 'Nope'"})
        self.assertEqual(self.srv.get("/api/products/core/cards")[0], 404)  # not a manually added set

    def test_a_bug_gets_500_and_its_traceback_is_logged(self):
        cards = Path(self.srv.env["NETDECKER_NRDB"]) / "cards.json"
        cards.rename(cards.with_suffix(".away"))  # the card data gone: the server can't answer, through no fault of yours
        try:
            status, _, j = self.srv.get("/api/cards")
        finally:
            cards.with_suffix(".away").rename(cards)
        self.assertEqual(status, 500)
        self.assertIn("Something went wrong", j["error"])
        time.sleep(0.2)
        log = self.srv.log.read_text()
        self.assertIn("Traceback", log)
        self.assertIn("FileNotFoundError", log)

    def test_cards_per_pocket_before_a_batch_is_read(self):
        (Path(self.srv.env["NETDECKER_PHOTOS"]) / "Pocket Batch").mkdir()
        bad = Path(self.srv.env["NETDECKER_RUNS"]) / "pocket-batch" / "pocket-cards.txt"
        bad.parent.mkdir()
        bad.write_text("9\n")  # not 1 to 4: shown as 1, and written anew
        listed = {b["name"]: b for b in self.srv.ok("GET", "/api/batches")["batches"]}
        self.assertEqual(listed["Pocket Batch"]["pocket_cards"], 1)
        j = self.srv.ok("POST", "/api/batches/Pocket%20Batch/pocket-cards", {"cards": 3})
        self.assertEqual((j["name"], j["pocket_cards"], j["processed"], j["rebuilt"]), ("Pocket Batch", 3, False, False))
        listed = {b["name"]: b for b in self.srv.ok("GET", "/api/batches")["batches"]}
        self.assertEqual((listed["Pocket Batch"]["pocket_cards"], bad.read_text()), (3, "3\n"))
        status, _, j = self.srv.post("/api/batches/Pocket%20Batch/pocket-cards", {"cards": 9})
        self.assertEqual((status, j["error"]), (400, "copies in each pocket: a whole number from 1 to 4"))
        self.assertEqual(self.srv.post("/api/batches/Nope/pocket-cards", {"cards": 2})[0], 400)

    def test_one_pockets_cards(self):
        write_reading("own-cards", {"P1": {"r1c1": "Ice Wall", "r1c2": ""}}, runs=self.srv.env["NETDECKER_RUNS"])
        subprocess.run([sys.executable, "-I", str(support.CAT / "db.py"), "import-batch", "own-cards"], env=self.srv.env,
                       check=True, capture_output=True)
        B, at = "/api/batches/own-cards", {"photo": "P1", "pos": "r1c1"}
        j = self.srv.ok("POST", B + "/pockets", {**at, "cards": 3})
        self.assertEqual((j["pocket"]["cards"], j["pocket"]["state"], j["rebuilt"], j["corrections"]), (3, "voted", True, {}))
        ph = self.srv.ok("GET", B + "/photos")
        self.assertEqual((ph["pocket_cards"], [k["cards"] for k in ph["photos"][0]["pockets"]]), (1, [3, None]))
        self.assertEqual(self.srv.ok("GET", B + "/cards")["cards"][0]["read"], 3)
        self.assertEqual(self.srv.ok("POST", B + "/pockets", {**at, "cards": None})["pocket"]["cards"], None)
        for body, error in (({**at, "cards": 9}, "copies in this pocket: a whole number from 1 to 4, or null for the "
                                                 "batch's number"),
                            ({"photo": "P1", "pos": "r1c2", "cards": 2}, "There's no card in this pocket to count.")):
            status, _, j = self.srv.post(B + "/pockets", body)
            self.assertEqual((status, j["error"]), (400, error))

    def test_sets_recognised_from_the_photos(self):
        write_reading("photo-sets", {"P1": {"r1c1": "Wotan", "r1c2": "Wyrm", "r1c3": ""}},
                      runs=self.srv.env["NETDECKER_RUNS"])
        subprocess.run([sys.executable, "-I", str(support.CAT / "db.py"), "import-batch", "photo-sets"], env=self.srv.env,
                       check=True, capture_output=True)
        logged = self.srv.ok("GET", "/api/changes")["changes"]
        j = self.srv.ok("GET", "/api/sets/recognised")
        self.assertEqual(sorted(j), ["batch", "copies", "pockets", "rules", "sets", "settled", "singles", "unsettled"])
        self.assertEqual({(x["title"], x["pack"]) for x in j["singles"] if x["title"] in ("Wotan", "Wyrm")},
                         {("Wotan", "st"), ("Wyrm", "core")})  # one title of a pack: a single
        self.assertEqual(self.srv.ok("GET", "/api/changes")["changes"], logged)  # reads only

    def test_adding_missing_cards(self):
        j = self.srv.ok("POST", "/api/missing/add", {"cards": [{"title": "Wyrm", "set": "core", "copies": 2},
                                                               {"title": "Ice Wall", "set": "su21", "copies": 1}]})
        self.assertEqual((j["ok"], j["cards"], j["copies"]), (True, 2, 3))
        self.assertIn({"title": "Wyrm", "set": "core", "copies": 2, "note": "user (missing cards)"}, j["state"]["adjustments"])
        self.assertEqual(self.srv.ok("GET", "/api/changes?limit=1")["changes"][0]["action"], "missing-add")
        for body, error in (({"cards": [{"title": "Hedge Fund", "set": "st", "copies": 1}]},
                             "Hedge Fund doesn't come in that set"),
                            ({"cards": [{"title": "Wyrm", "set": "core", "copies": 98}]},
                             "Wyrm in Core Set: 99 manually added copies at most")):
            status, _, j = self.srv.post("/api/missing/add", body)
            self.assertEqual((status, j["error"]), (400, error))

    def test_saving_manually_added_cards_with_their_sets(self):
        cards = {c["title"]: c for c in self.srv.ok("GET", "/api/cards")["cards"]}
        self.assertEqual((cards["Enigma"]["sets"], cards["Gabriel Santiago: Consummate Professional"]["base"]),
                         (["core", "core2", "sc19", "su21"], 0))
        kept = [{k: r[k] for k in ("title", "set", "copies")} for r in self.srv.ok("GET", "/api/state")["adjustments"]
                if r["title"] != "Snare!"]  # the whole list is sent: the rows other tests made stay
        rows = kept + [{"title": "Snare!", "set": "", "copies": -1}, {"title": "Snare!", "set": "core2", "copies": 2}]
        j = self.srv.ok("POST", "/api/products", {"packs": {}, "prebuilts": {}, "singles": rows})
        self.assertEqual([(r["title"], r["set"], r["copies"]) for r in j["state"]["adjustments"] if r["title"] == "Snare!"],
                         [("Snare!", "", -1), ("Snare!", "core2", 2)])
        for singles, error in (([{"title": "Snare!", "set": "sg", "copies": 1}], "Snare! doesn't come in that set"),
                               ([{"title": "Snare!", "set": "core2", "copies": 100}], "copies for Snare! must be -99 to 99"),
                               (kept + [{"title": "Gabriel Santiago: Consummate Professional", "set": "", "copies": -1}],
                                "Gabriel Santiago: Consummate Professional: you'd own fewer than 0 copies."),
                               (rows + [{"title": "Snare!", "set": "core2", "copies": 1}], "Snare! is listed twice for one set")):
            status, _, j = self.srv.post("/api/products", {"packs": {}, "prebuilts": {}, "singles": singles})
            self.assertEqual((status, j["error"]), (400, error))

    # limits
    def test_a_big_body_is_refused_unread(self):
        with socket.create_connection(("127.0.0.1", self.srv.port), timeout=10) as s:
            s.sendall(f"POST /api/settings HTTP/1.1\r\nHost: 127.0.0.1:{self.srv.port}\r\n"
                      f"Content-Type: application/json\r\nContent-Length: {5 * 1024 * 1024}\r\n\r\n{{}}".encode())
            reply = b""
            while chunk := s.recv(4096):  # the answer, up to the server closing the connection
                reply += chunk
            reply = reply.decode()
        self.assertRegex(reply, r"^HTTP/1\.[01] 400")
        self.assertIn("too big", reply)

    def test_the_body_must_be_an_object(self):
        status, _, j = self.srv.post("/api/settings", None, raw=b"[1, 2]")
        self.assertEqual((status, j["error"]), (400, "send a JSON object"))

    # what every answer carries, and what isn't served
    def test_security_headers(self):
        for path in ("/api/settings", "/collection.html"):
            h = self.srv.get(path)[1]
            self.assertEqual(h["X-Content-Type-Options"], "nosniff", path)
            self.assertEqual(h["X-Frame-Options"], "DENY", path)
            self.assertEqual(h["Referrer-Policy"], "same-origin", path)
            csp = h["Content-Security-Policy"]
            for rule in ("default-src 'self'", "script-src 'self'", "style-src 'self'", "frame-ancestors 'none'"):
                self.assertIn(rule, csp, path)
            self.assertNotIn("unsafe", csp, path)

    def test_the_pages_need_nothing_the_policy_refuses(self):
        """No inline script, style element, style attribute or on…= handler in the pages or their scripts: the
        Content-Security-Policy would block it. A style worked out while drawing goes in data-style (putHTML)."""
        refused = re.compile(r"<script(?![^>]*\bsrc=)[^>]*>|<style\b|(?<![\w-])style=|\son[a-z]+=|setAttribute\(\s*[\"']style"
                             r"|javascript:")
        for f in sorted((support.CAT / "site").glob("*.html")) + sorted((support.CAT / "site").glob("*.js")):
            for n, line in enumerate(f.read_text().splitlines(), 1):
                self.assertIsNone(refused.search(line), f"{f.name}:{n}: {line.strip()[:100]}")

    def test_the_pages_work_under_any_path(self):
        """Every address a page or script asks for is relative (api/…, img/…, symbols/…, decks.html), so Netdecker works
        behind a reverse proxy that serves it under a path, such as /netdecker/, as well as at the root."""
        absolute = re.compile(r"""(?:\b(?:src|href|action)=|[("'`])/(?:api|img|symbols|[\w-]+\.(?:html|js|css))\b""")
        for f in sorted((support.CAT / "site").glob("*.html")) + sorted((support.CAT / "site").glob("*.js")):
            for n, line in enumerate(f.read_text().splitlines(), 1):
                self.assertIsNone(absolute.search(line), f"{f.name}:{n}: {line.strip()[:100]}")

    def test_each_pages_own_files_are_served_fresh(self):
        types = {".css": "text/css", ".js": "text/javascript"}
        for page in sorted((support.CAT / "site").glob("*.html")):
            status, h, html = self.srv.get("/" + page.name)
            self.assertEqual((status, h["Cache-Control"]), (200, "no-store"), page.name)
            for name in re.findall(r'<(?:script src|link rel="stylesheet" href)="(?!api/)([^"]+)"', html):  # not api/
                status, h, _ = self.srv.get("/" + name)
                self.assertEqual(status, 200, f"{page.name} loads {name}")
                self.assertEqual(h["Content-Type"].split(";")[0], types[Path(name).suffix], name)
                self.assertEqual(h["Cache-Control"], "no-store", name)  # a new version shows on the next load

    def test_card_images_but_no_folder_listings(self):
        img = Path(self.srv.env["NETDECKER_IMAGES"])
        (img / "01001.jpg").write_bytes(b"\xff\xd8not really a jpeg")
        self.assertEqual(self.srv.get("/img/01001.jpg")[0], 200)
        for path in ("/img/", "/img/..%2Ftest.db", "/img/../test.db", "/img/.hidden.jpg"):
            self.assertEqual(self.srv.get(path)[0], 404, path)

    def test_set_symbols_cached_as_card_images(self):
        img = Path(self.srv.env["NETDECKER_IMAGES"])
        (img / "01002.jpg").write_bytes(b"\xff\xd8not really a jpeg")
        sym = Path(self.srv.env["NETDECKER_NRDB"]) / "symbols"
        sym.mkdir(exist_ok=True)
        svg = '<svg xmlns="http://www.w3.org/2000/svg"/>'
        (sym / "core.svg").write_text(svg)
        status, h, body = self.srv.get("/symbols/core.svg")
        self.assertEqual((status, h["Content-Type"], body), (200, "image/svg+xml", svg))
        self.assertEqual(h.get("Cache-Control"), self.srv.get("/img/01002.jpg")[1].get("Cache-Control"))
        for path in ("/symbols/", "/symbols/Core.svg", "/symbols/..%2Fcards.json", "/symbols/../nrdb/cards.json",
                     "/symbols/.hidden.svg", "/symbols/core.svg.bak", "/symbols/core.jpg", "/symbols/spin.svg"):
            self.assertEqual(self.srv.get(path)[0], 404, path)

    # the saved AI key
    def test_the_saved_key_goes_only_to_its_own_address(self):
        a, b = self.fakes
        try:
            status, _, j = self.srv.post("/api/settings", {"settings": {"base_url": a.url}, "api_key": "secret"})
            self.assertEqual((status, j["api_key_set"]), (200, True))
            a.seen.clear(), b.seen.clear()
            self.assertEqual(self.srv.post("/api/settings/models", {"settings": {"base_url": a.url}})[0], 200)
            self.assertEqual(self.srv.post("/api/settings/models", {"settings": {"base_url": b.url}})[0], 200)
            self.assertEqual({auth for _, auth in a.seen}, {"Bearer secret"})
            self.assertEqual({auth for _, auth in b.seen}, {None})
            status, _, j = self.srv.post("/api/settings", {"settings": {"base_url": b.url}})  # a new address, no key
            self.assertEqual((status, j["key_removed"], j["api_key_set"]), (200, True, False))
        finally:
            self.srv.post("/api/settings", {"settings": {"base_url": ""}, "clear_api_key": True})


@unittest.skipUnless(shutil.which("openssl"), "needs openssl to make a certificate")
class HttpsTest(unittest.TestCase):
    """Optional HTTPS: TLS_CERT and TLS_KEY set."""

    def test_serves_https_and_takes_writes_from_https_pages(self):
        tmp = Path(tempfile.mkdtemp(dir=support.TMP))
        cert, key = tmp / "cert.pem", tmp / "key.pem"
        subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "1", "-subj",
                        "/CN=127.0.0.1", "-keyout", str(key), "-out", str(cert)], check=True, capture_output=True)
        srv = support.Server({"TLS_CERT": str(cert), "TLS_KEY": str(key)})
        try:
            ctx = ssl.create_default_context(cafile=str(cert))
            ctx.check_hostname = False
            import http.client
            c = http.client.HTTPSConnection("127.0.0.1", srv.port, context=ctx, timeout=30)
            c.request("POST", "/api/settings", body=b"{}", headers={
                "Host": f"127.0.0.1:{srv.port}", "Origin": f"https://127.0.0.1:{srv.port}",
                "Content-Type": "application/json"})
            self.assertEqual(c.getresponse().status, 200)
            c.close()
            with socket.create_connection(("127.0.0.1", srv.port), timeout=10) as s:  # plain http to it: refused
                s.sendall(b"GET / HTTP/1.0\r\n\r\n")
                try:
                    reply = s.recv(100)
                except ConnectionResetError:
                    reply = b""
                self.assertFalse(reply.startswith(b"HTTP/"))
            self.assertNotIn("Traceback", srv.log.read_text())
        finally:
            srv.stop()


if __name__ == "__main__":
    unittest.main()
