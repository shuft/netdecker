"""Where Netdecker keeps things, and how a batch's working files are named.

Each place is, in order: its environment variable, if set (the container sets all five to its /data folders); else
as saved on the Settings page, in CONFIG (used from the next start); else the repository's own layout.
  NETDECKER_DB      the collection database                                 catalogue/netdecker.db
  NETDECKER_PHOTOS  photo batches, a folder each (uploaded zips unpack here) Photos/, beside catalogue/
  NETDECKER_RUNS    each batch's working files: reads, close-ups, thumbnails catalogue/runs
  NETDECKER_NRDB    NetrunnerDB's cards, set symbols, decklists (refresh.sh) catalogue/nrdb
  NETDECKER_IMAGES  card images (fetch_images.py)                           catalogue/site/img
  NETDECKER_CONFIG  the file the Settings page saves places in              catalogue/netdecker.json
The shell scripts take the same places with: eval "$(python3 -I paths.py)"
"""
import json, os, re, shlex
from pathlib import Path

CODE = Path(__file__).resolve().parent
SITE = CODE / "site"  # the pages: part of the code, not data
CONFIG = Path(os.environ.get("NETDECKER_CONFIG", "").strip() or CODE / "netdecker.json").expanduser()

PLACES = {  # key: (environment variable, default)
    "db": ("NETDECKER_DB", CODE / "netdecker.db"),
    "photos": ("NETDECKER_PHOTOS", CODE.parent / "Photos"),
    "runs": ("NETDECKER_RUNS", CODE / "runs"),
    "nrdb": ("NETDECKER_NRDB", CODE / "nrdb"),
    "images": ("NETDECKER_IMAGES", SITE / "img"),
}


def saved():
    """The places saved on the Settings page: {key: path}. A file that isn't valid JSON stops the app with a message,
    rather than quietly using other places."""
    if not CONFIG.exists():
        return {}
    try:
        d = json.loads(CONFIG.read_text())
    except ValueError:
        raise SystemExit(f"{CONFIG} isn't valid JSON: correct it, or delete it to use the default places") from None
    places = d.get("places") if isinstance(d, dict) else None
    return {k: str(v).strip() for k, v in (places or {}).items() if k in PLACES and str(v).strip()}


def from_env(key):
    """A place's environment variable, if set."""
    return os.environ.get(PLACES[key][0], "").strip()


def where(key, file=None):
    """A place: its environment variable if set, else as saved (file: saved(), read once), else the default."""
    v = from_env(key) or (saved() if file is None else file).get(key, "")
    return Path(v).expanduser() if v else PLACES[key][1]


_file = saved()
DB, PHOTOS, RUNS, NRDB, IMAGES = (where(k, _file) for k in PLACES)
DECKLISTS = NRDB / "decklists"
SYMBOLS = NRDB / "symbols"  # a set symbol per cycle, <cycle code>.svg (symbols.py)
IN_USE = {"db": DB, "photos": PHOTOS, "runs": RUNS, "nrdb": NRDB, "images": IMAGES}


def env():
    """The places as environment variables, for a step run as its own process (run-binder.sh and its scripts)."""
    return {PLACES[k][0]: str(v) for k, v in IN_USE.items()}


def slug(name):
    """A batch's folder name in RUNS: "Binder 1" -> "binder-1" (run-binder.sh does the same with tr 'A-Z ' 'a-z-')."""
    return "".join(c.lower() if "A" <= c <= "Z" else "-" if c == " " else c for c in name)


def work(name):
    """A batch's working folder, by its name."""
    return RUNS / slug(name)


# In a batch's working folder: the three whole-photo reads, a folder each (their efforts are set on the Settings
# page). OLD_READS: folders early versions read into (empty sleeves, now found in the pixels by pockets.py), cleared
# with the rest when a photo changes.
READS = ("low", "medium", "xhigh")
OLD_READS = ("yellow",)

# A pocket on a photo: "r2c3" (row 2, column 3), or on a spread of two pages "L-r1c1" / "R-r1c1".
POS = re.compile(r"^(?:([LR])-)?r(\d+)c(\d+)$")


def pos_order(pos):
    """Sort key for pockets: page, row, column; anything else after them."""
    m = POS.match(pos)
    return (0, m[1] or "", int(m[2]), int(m[3])) if m else (1, "", 0, 0, pos)


if __name__ == "__main__":  # for the shell scripts: eval "$(python3 -I paths.py)"
    for k, v in env().items():
        print(f"export {k}={shlex.quote(v)}")
