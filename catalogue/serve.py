#!/usr/bin/env python3
"""Netdecker: collection editor + deck browser server.

Usage: python3 catalogue/serve.py [port]      (default 8765)
Then open http://127.0.0.1:8765/collection.html  (decks: /decks.html)

Serves catalogue/site/, the card images and set symbols, and a small JSON API over the collection database
(db.py): the routes are in web/routes.py, what they do in web/ by area. This file is the HTTP side: which hosts and
origins it answers, request limits, errors, caching, and the deck browser's data sent gzipped with an ETag. Every
write runs in one transaction, is recorded in the database's changes table, and is followed by a backup snapshot.

Photo batches are read by run-binder.sh with ocr.py, using the endpoint, model and prompt saved in
the settings dialog (/api/settings), the prompt filled in with each batch's hints.

Environment (the container sets these; the defaults suit running it on your own computer):
  BIND           address to listen on (default 127.0.0.1)
  PORT           port (default 8765, or the first argument)
  ALLOWED_HOSTS  comma-separated names the server answers to, beside 127.0.0.1 and localhost, on any port, e.g.
                 "netdecker.lan,192.0.2.10"
  NETDECKER_DB, NETDECKER_PHOTOS, NETDECKER_RUNS, NETDECKER_NRDB, NETDECKER_IMAGES  where the data is (paths.py)
  TLS_CERT, TLS_KEY  PEM files: serve HTTPS instead of HTTP. Optional: it's an internal app, and a proxy in front
                 can do HTTPS instead (pages reached over https:// may write either way)
  RUN_AS         when started as root (the container, to listen on port 80): the user to run as once the port is
                 open and the certificate read, before anything else (the container's: netdecker, who owns /data)

Security, for an app on a home network: no sign-in. The server answers only to the names above (stops DNS
rebinding), writes only from its own pages (Origin checked), limits request sizes, and sends the saved AI key
only to the address it was saved with.
"""
import json, os, pwd, re, ssl, sys, threading, traceback
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote, urlparse

sys.path.insert(0, str(Path(__file__).resolve().parent))  # run with python3 -I
import db, nrdb, paths  # noqa: E402
from web import collection, routes  # noqa: E402
from web.common import Conflict, NotFound, reading  # noqa: E402

PORT = int(sys.argv[1]) if len(sys.argv) > 1 else int(os.environ.get("PORT", 8765))
BIND = os.environ.get("BIND", "127.0.0.1")
TLS = (os.environ.get("TLS_CERT", ""), os.environ.get("TLS_KEY", ""))


def host_name(host):
    """A Host value without its port: "netdecker.lan:8080" -> "netdecker.lan", "[::1]:80" -> "[::1]". The port
    doesn't matter: Docker may publish the server on any port, and what stops DNS rebinding is the name."""
    return re.sub(r":\d+$", "", host.strip().lower())


ALLOWED_HOSTS = {host_name(h) for h in ["127.0.0.1", "localhost", "[::1]"] + os.environ.get("ALLOWED_HOSTS", "").split(",")
                 if h.strip()}
MAX_JSON = 1024**2                # 1 MB: any other request body
IMG_OK = re.compile(r"^[A-Za-z0-9_-]{1,40}\.jpg$")  # a card image: <code>.jpg
SYMBOL_OK = re.compile(rf"^{nrdb.CYCLE_CODE}\.svg$")  # a set symbol: <cycle code>.svg
# The pages load scripts, styles, images and data only from this server, and nothing inline: an injected <script>,
# handler or style attribute doesn't run. Styles worked out while drawing are set from the scripts (putHTML).
CSP = ("default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self'; connect-src 'self'; "
       "object-src 'none'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'")


def accepts_gzip(header):
    codings = {p.split(";")[0].strip().lower(): p for p in header.split(",")}
    return "gzip" in codings and not re.search(r";\s*q=0(\.0*)?\s*$", codings["gzip"])


class Server(ThreadingHTTPServer):
    daemon_threads = True

    def handle_error(self, request, client_address):
        if not isinstance(sys.exc_info()[1], (ssl.SSLError, ConnectionError, TimeoutError)):  # a dropped connection,
            super().handle_error(request, client_address)  # or plain http to the https port: not worth a traceback


class Handler(SimpleHTTPRequestHandler):
    timeout = 120  # seconds a connection may sit idle: a stalled client doesn't keep its thread for ever

    def __init__(self, *a, **kw):
        super().__init__(*a, directory=str(paths.SITE), **kw)

    def setup(self):
        super().setup()
        if isinstance(self.connection, ssl.SSLSocket):
            self.connection.do_handshake()  # here, in this connection's thread, not in the accepting one

    def list_directory(self, path):
        self.send_error(404)  # no folder listings

    def translate_path(self, path):
        """/img/<file>: the card images folder (paths.IMAGES), which needn't be in site/; /symbols/<file>: the set
        symbols (paths.SYMBOLS), beside NetrunnerDB's data. The rest: site/."""
        p = unquote(urlparse(path).path)
        if p.startswith("/img/"):
            name = p[len("/img/"):]
            return str(paths.IMAGES / name) if IMG_OK.match(name) else str(paths.IMAGES / ".none")
        if p.startswith("/symbols/"):
            name = p[len("/symbols/"):]
            return str(paths.SYMBOLS / name) if SYMBOL_OK.match(name) else str(paths.SYMBOLS / ".none")
        return super().translate_path(path)

    def log_message(self, fmt, *args):
        if "/api/" in getattr(self, "requestline", ""):  # not args[0]: for errors (a 404) that's the status
            sys.stderr.write("%s\n" % (fmt % args))

    def send_json(self, obj, code=200):
        body = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()  # Cache-Control: no-store, as for every /api/ answer
        self.wfile.write(body)

    def host_ok(self):
        """The Host is one the server answers to: a page on another name (DNS rebinding) can't read or write."""
        return host_name(self.headers.get("Host", "")) in ALLOWED_HOSTS

    def same_origin(self):
        """A write comes from this server's own pages: a browser's Origin matches the Host, over http or https (a
        proxy may add https in front). Scripts send no Origin."""
        host, origin = self.headers.get("Host", ""), self.headers.get("Origin")
        return origin is None or origin in (f"http://{host}", f"https://{host}")

    def refuse_host(self):
        body = (f"This server doesn't answer to {self.headers.get('Host', 'that name')!r}. To use that name, "
                "add it to the server's ALLOWED_HOSTS setting.\n").encode()
        self.send_response(403)
        self.send_header("Content-Type", "text/plain; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def answer(self, handle):
        """Run a request's handler. A ValueError is the request's fault: 400 with its message, for the page to show;
        NotFound 404, Conflict 409. Anything else is a bug: 500, and the traceback in the server's log."""
        try:
            return handle()
        except (BrokenPipeError, ConnectionResetError):
            return  # the browser went away
        except NotFound as e:
            return self.send_json({"error": str(e)}, 404)
        except Conflict as e:
            return self.send_json({"error": str(e)}, 409)
        except ValueError as e:
            return self.send_json({"error": str(e)}, 400)
        except Exception:  # noqa: BLE001
            sys.stderr.write(f"error answering {self.command} {self.path}:\n{traceback.format_exc()}")
            return self.send_json({"error": "Something went wrong on the server. Its log has the details."}, 500)

    def send_photo(self, f):
        st = f.stat()
        tag = f'"{st.st_mtime_ns:x}-{st.st_size:x}"'
        if self.headers.get("If-None-Match", "").strip() == tag:
            self.send_response(304)
            self.send_header("ETag", tag)
            return self.end_headers()
        body = f.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", "image/jpeg")
        self.send_header("ETag", tag)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def end_headers(self):
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "same-origin")
        self.send_header("X-Frame-Options", "DENY")  # no page of this app inside another site's (clickjacking)
        self.send_header("Content-Security-Policy", CSP)
        if "/photo/" in urlparse(self.path).path:
            self.send_header("Cache-Control", "no-cache")  # kept, but checked: a 304 while the photo is unchanged
        elif urlparse(self.path).path == "/api/decks.js":
            self.send_header("Cache-Control", "no-cache")  # kept, but checked on every load: a 304 if unchanged
        elif self.path.endswith((".html", ".js", ".css")) or self.path.startswith("/api/"):
            self.send_header("Cache-Control", "no-store")  # always show the latest rebuild
        super().end_headers()

    def send_decks(self, d):
        """window.CARDS and window.DECKS for decks.html (d: collection.deck_data()): gzipped when the browser takes it,
        304 when its copy is current."""
        gz = accepts_gzip(self.headers.get("Accept-Encoding", ""))
        tag = d["etag_gz"] if gz else d["etag"]
        match = self.headers.get("If-None-Match", "")
        if match.strip() == "*" or tag in {t.strip().removeprefix("W/") for t in match.split(",")}:
            self.send_response(304)
            self.send_header("ETag", tag)
            self.send_header("Vary", "Accept-Encoding")
            return self.end_headers()
        body = d["gz"] if gz else d["js"]
        self.send_response(200)
        self.send_header("Content-Type", "text/javascript; charset=utf-8")
        if gz:
            self.send_header("Content-Encoding", "gzip")
        self.send_header("Vary", "Accept-Encoding")
        self.send_header("ETag", tag)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def body(self):
        """The request's JSON object (1 MB at most)."""
        n = int(self.headers.get("Content-Length") or 0)
        if not 0 <= n <= MAX_JSON:
            raise ValueError("that request is too big")
        d = json.loads(self.rfile.read(n) or b"{}")
        if not isinstance(d, dict):
            raise ValueError("send a JSON object")
        return d

    def do_HEAD(self):
        if not self.host_ok():
            return self.refuse_host()
        return super().do_HEAD()

    def do_GET(self):
        if not self.host_ok():
            return self.refuse_host()
        return self.answer(self.get)

    def do_POST(self):
        if not self.host_ok():
            return self.refuse_host()
        if not self.same_origin():
            return self.send_json({"error": "cross-origin request refused"}, 403)
        return self.answer(self.post)

    def get(self):
        return self.dispatch("GET")

    def post(self):
        return self.dispatch("POST")

    def dispatch(self, method):
        """An API request to its route (web/routes.py); any other GET to the pages and images."""
        path = urlparse(self.path).path
        fn, match = routes.find(method, path)
        if fn:
            out = fn(routes.Request(self, match, urlparse(self.path).query))
            return None if out is routes.SENT else self.send_json(out)
        if method == "POST" or path.startswith("/api/"):
            return self.send_json({"error": "not found"}, 404)
        if path == "/":
            self.path = "/collection.html"
        return super().do_GET()


def run_as(user):
    """Started as root (only to open a port below 1024): become user, for good, with no other groups. Not root, or
    no user named: carry on as we are."""
    if not user or os.getuid() != 0:
        return
    pw = pwd.getpwnam(user)
    os.setgroups([])
    os.setgid(pw.pw_gid)
    os.setuid(pw.pw_uid)  # uid last: after it, the gid can't change any more
    os.environ.update(HOME=pw.pw_dir, USER=user, LOGNAME=user)


if __name__ == "__main__":
    if not db.DB.exists():
        sys.exit(f"no collection database at {db.DB}: create it with python3 catalogue/db.py create")
    srv = Server((BIND, PORT), Handler)
    if any(TLS):
        if not all(TLS):
            sys.exit("set both TLS_CERT and TLS_KEY to serve HTTPS, or neither")
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        ctx.load_cert_chain(*TLS)
        srv.socket = ctx.wrap_socket(srv.socket, server_side=True, do_handshake_on_connect=False)
    run_as(os.environ.get("RUN_AS", "").strip())  # the port is open and the certificate read: root isn't needed now
    with reading() as con:
        db.snapshot(con)  # a fresh backup copy on every start
    def warm():  # the decklist index takes a second or two to read: do it before the first page asks
        try:
            collection.deck_data()
        except Exception as e:  # noqa: BLE001
            sys.stderr.write(f"deck data not built at start: {e}\n")
    threading.Thread(target=warm, daemon=True).start()
    print(f"Netdecker on {'https' if all(TLS) else 'http'}://{BIND}:{PORT}: /collection.html (decks: /decks.html), "
          f"database {db.DB}. Ctrl-C to stop", flush=True)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
