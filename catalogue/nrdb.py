"""NetrunnerDB's data, as refresh.sh saves it in paths.NRDB: read once, and again after refresh.sh replaces a file.

cards() packs() cycles() prebuilts()  each file's "data" list
latest()                               title -> its latest printing (the one whose side, faction and type count)
image_url(code)                        where a card's image is (NetrunnerDB's own address, or NRDB_IMAGES)
decklist_files()                       the saved decklists, a file per day

The Settings page's NetrunnerDB fields reach the scripts as NRDB_API and NRDB_IMAGES (web/netrunnerdb.py).
"""
import json, os, threading

import paths

DEFAULT_API = "https://netrunnerdb.com/api/2.0/public"
VERSION = os.environ.get("NETDECKER_VERSION") or "dev"  # the image sets it from the release tag
USER_AGENT = f"Netdecker/{VERSION}"  # sent to NetrunnerDB with every request
API = (os.environ.get("NRDB_API") or DEFAULT_API).strip().rstrip("/")
FILES = ("cards", "packs", "cycles", "prebuilts")
_cache, _lock = {}, threading.Lock()


def _doc(name):
    f = paths.NRDB / f"{name}.json"
    m = f.stat().st_mtime_ns
    with _lock:
        if name not in _cache or _cache[name][0] != m:
            with open(f) as fh:
                _cache[name] = (m, json.load(fh))
        return _cache[name][1]


def card_doc():
    """cards.json whole: its "data", NetrunnerDB's "last_updated" and "imageUrlTemplate"."""
    return _doc("cards")


def cards():
    return _doc("cards")["data"]


def packs():
    return _doc("packs")["data"]


def cycles():
    return _doc("cycles")["data"]


def prebuilts():
    return _doc("prebuilts")["data"]


def latest():
    """title -> its latest printing."""
    data = cards()
    with _lock:
        if _cache.get("latest", (None,))[0] is not data:
            _cache["latest"] = (data, {c["title"]: c for c in sorted(data, key=lambda c: c["code"])})
        return _cache["latest"][1]


def image_url(code):
    template = os.environ.get("NRDB_IMAGES", "").strip() or _doc("cards")["imageUrlTemplate"]
    return template.replace("{code}", code)


def decklist_files():
    return sorted(paths.DECKLISTS.glob("*.json")) if paths.DECKLISTS.is_dir() else []


def mtimes():
    """When cards.json and packs.json last changed: the deck data is built again when they do."""
    return tuple((paths.NRDB / f"{n}.json").stat().st_mtime_ns for n in ("cards", "packs"))
