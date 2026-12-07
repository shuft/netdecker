"""What the tests share.

Importing this first points every NETDECKER_* location at a new temporary folder holding the test card data
(tests/fixtures/nrdb, a dozen real titles) and nothing else, so the app's modules, imported after it, never see your
data. start_server() runs serve.py the same way, on a folder of its own. FakeAI is an OpenAI-style server for the
settings and reading tests.
"""
import atexit, base64, http.client, io, json, os, shutil, socket, subprocess, sys, tempfile, threading, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CAT = ROOT / "catalogue"
FIXTURE = Path(__file__).resolve().parent / "fixtures" / "nrdb"


def data_folder(base):
    """A data folder in base: the test card data, and empty photos, runs and images. Returns its NETDECKER_* env."""
    base = Path(base)
    shutil.copytree(FIXTURE, base / "nrdb")
    for d in ("photos", "runs", "img"):
        (base / d).mkdir()
    return {"NETDECKER_DB": str(base / "test.db"), "NETDECKER_PHOTOS": str(base / "photos"),
            "NETDECKER_RUNS": str(base / "runs"), "NETDECKER_NRDB": str(base / "nrdb"),
            "NETDECKER_IMAGES": str(base / "img"), "NETDECKER_CONFIG": str(base / "netdecker.json")}


TMP = Path(tempfile.mkdtemp(prefix="netdecker-tests-"))
atexit.register(shutil.rmtree, TMP, True)
os.environ.update(data_folder(TMP / "data"))
sys.path.insert(0, str(CAT))


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class Server:
    """serve.py on a free port, on a data folder of its own (or the one given). Stop it with stop()."""

    def __init__(self, extra_env=None, folder=None):
        self.folder = Path(folder or tempfile.mkdtemp(prefix="netdecker-server-", dir=TMP))
        self.env = {**os.environ, **(data_folder(self.folder) if not (self.folder / "nrdb").exists() else {}),
                    "ALLOWED_HOSTS": "netdecker.test", **(extra_env or {})}
        self.env["PATH"] = f"{Path(sys.executable).parent}{os.pathsep}{self.env.get('PATH', '')}"  # run-binder's python3
        for k in ("BIND", "PORT"):
            self.env.pop(k, None)
        subprocess.run([sys.executable, "-I", str(CAT / "db.py"), "create"], env=self.env, check=True,
                       capture_output=True)
        self.port, self.log = free_port(), self.folder / f"server-{time.time_ns()}.log"
        with open(self.log, "w") as out:  # the server writes to its own copy
            self.proc = subprocess.Popen([sys.executable, "-I", str(CAT / "serve.py"), str(self.port)], env=self.env,
                                         stdout=out, stderr=subprocess.STDOUT)
        for _ in range(150):
            try:
                socket.create_connection(("127.0.0.1", self.port), timeout=0.2).close()
                return
            except OSError:
                if self.proc.poll() is not None:
                    raise RuntimeError(f"serve.py stopped: {self.log.read_text()}")
                time.sleep(0.1)
        self.stop()
        raise RuntimeError("serve.py didn't start")

    def stop(self):
        self.proc.terminate()
        self.proc.wait(10)

    def request(self, method, path, body=None, host=None, origin=None, raw=None, headers=None):
        """(status, headers, parsed JSON or text)."""
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=60)
        h = {"Host": host or f"127.0.0.1:{self.port}", **(headers or {})}
        if origin:
            h["Origin"] = origin
        data = raw if raw is not None else None if body is None else json.dumps(body).encode()
        if data is not None and "Content-Type" not in h:
            h["Content-Type"] = "application/json"
        c.request(method, path, body=data, headers=h)
        r = c.getresponse()
        text = r.read().decode(errors="replace")
        c.close()
        try:
            return r.status, r.headers, json.loads(text)
        except ValueError:
            return r.status, r.headers, text

    def get(self, path, **kw):
        return self.request("GET", path, **kw)

    def post(self, path, body, **kw):
        return self.request("POST", path, body, **kw)

    def ok(self, method, path, body=None):
        """The JSON answer of a request that must succeed."""
        status, _, j = self.request(method, path, body)
        if status != 200:
            log = "\n".join(self.log.read_text().splitlines()[-25:]) if status == 500 else ""
            raise AssertionError(f"{method} {path}: {status} {j}" + (f"\nserver log:\n{log}" if log else ""))
        return j


# --- a fake AI server -------------------------------------------------------------------------------------------------

QUARTERS = {(220, 40, 40): "Hedge Fund", (40, 180, 60): "Ice Wall", (50, 70, 220): "Enigma", (128, 128, 128): "Wotan"}
PAGE_READ = {"r1c1": "Hedge Fund", "r1c2": "Ice Wall", "r2c1": "Enigma", "r2c2": "Wotn"}  # Wotn: read a little wrong


def binder_photo(path, size=(600, 800)):
    """A photo of a made-up binder page: four pockets, each a colour the fake AI server knows as a card (QUARTERS):
    red, green, blue and grey from the top left, none of them sleeve yellow."""
    from PIL import Image, ImageDraw
    w, h = size
    im = Image.new("RGB", size, (20, 20, 20))
    d = ImageDraw.Draw(im)
    for i, colour in enumerate(QUARTERS):
        x, y = (i % 2) * w // 2, (i // 2) * h // 2
        d.rectangle([x + 10, y + 10, x + w // 2 - 10, y + h // 2 - 10], fill=colour)
    im.save(path, "JPEG", quality=90)


class FakeAI(ThreadingHTTPServer):
    """An OpenAI-style server: lists one model, and answers reads. A whole page: the four cards of binder_photo (one
    of them read a little wrong); a close-up of one pocket (the crop prompt): the card of the colour in its middle.
    Remembers each request's path and Authorization header in seen."""

    def __init__(self):
        self.seen = []
        super().__init__(("127.0.0.1", 0), FakeAIHandler)
        threading.Thread(target=self.serve_forever, daemon=True).start()

    @property
    def url(self):
        return f"http://127.0.0.1:{self.server_port}/v1"

    def close(self):
        self.shutdown()
        self.server_close()


class FakeAIHandler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def reply(self, obj):
        body = json.dumps(obj).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        self.server.seen.append((self.path, self.headers.get("Authorization")))
        self.reply({"data": [{"id": "test-model", "capabilities": ["vision"]}]})

    def do_POST(self):
        self.server.seen.append((self.path, self.headers.get("Authorization")))
        req = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)))
        content = req["messages"][0]["content"]
        prompt = next(c["text"] for c in content if c["type"] == "text")
        image = next(c["image_url"]["url"] for c in content if c["type"] == "image_url")
        if "cut from a photo" in prompt:  # ocr-crop-prompt.md: one pocket, close up
            answer = {"title": self.card_in_middle(image), "subtitle": "", "number": "", "bottom_line": ""}
        else:
            answer = {"layout": "single", "slots": [{"pos": p, "title": t, "subtitle": "", "type_line": "",
                                                     "number": "", "status": "clear"} for p, t in PAGE_READ.items()]}
        self.reply({"choices": [{"message": {"content": json.dumps(answer)}}], "usage": {"completion_tokens": 42}})

    @staticmethod
    def card_in_middle(data_url):
        from PIL import Image
        im = Image.open(io.BytesIO(base64.b64decode(data_url.split(",", 1)[1]))).convert("RGB")
        px = im.getpixel((im.width // 2, im.height // 2))
        colour = min(QUARTERS, key=lambda c: sum((a - b) ** 2 for a, b in zip(c, px)))
        return QUARTERS[colour]


def has_pillow():
    """Whether the pipeline's scripts can use Pillow: they run isolated (python3 -I), without your own packages."""
    return subprocess.run([sys.executable, "-I", "-c", "import PIL"], capture_output=True).returncode == 0
