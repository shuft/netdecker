"""NetrunnerDB's data, as refresh.sh saves it in paths.NRDB: read once, and again after refresh.sh replaces a file.

cards() packs() cycles() prebuilts()  each file's "data" list
latest()                               title -> its latest printing (the one whose side, faction and type count)
title_index(data)                      title -> (its packs, its card codes), for one read of cards()
set_unknown(title, printing, index)    a counted card whose set the reading missed (to pick on the Review screen)
image_url(code)                        where a card's image is (NetrunnerDB's own address, or NRDB_IMAGES)
decklist_files()                       the saved decklists, a file per day
symbol(cycle_code)                     a cycle's set symbol, an SVG file (symbols.py), or None
symbol_for_pack(pack_code)             the set symbol of the pack's cycle, or None

The Settings page's NetrunnerDB fields reach the scripts as NRDB_API and NRDB_IMAGES (web/netrunnerdb.py).
"""
import json, os, re, threading

import paths

DEFAULT_API = "https://netrunnerdb.com/api/2.0/public"
VERSION = os.environ.get("NETDECKER_VERSION") or "dev"  # the image sets it from the release tag
USER_AGENT = f"Netdecker/{VERSION}"  # sent to NetrunnerDB with every request
API = (os.environ.get("NRDB_API") or DEFAULT_API).strip().rstrip("/")
FILES = ("cards", "packs", "cycles", "prebuilts")
CYCLE_CODE = r"[a-z0-9-]{1,60}"  # a cycle's code, as its set symbol's file is named (symbols.py, serve.py)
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


def title_index(data=None):
    """title -> (its packs, its card codes), from data (one read of cards(); default: cards() now). The index of the
    latest read is kept; a caller holding an older read gets that read's own, so the two never disagree."""
    data = cards() if data is None else data
    with _lock:
        if _cache.get("title_packs", (None,))[0] is data:
            return _cache["title_packs"][1]
    idx = {}
    for c in data:
        ps, codes = idx.setdefault(c["title"], (set(), set()))
        ps.add(c["pack_code"]); codes.add(c["code"])
    if data is cards():
        with _lock:
            _cache["title_packs"] = (data, idx)
    return idx


def set_unknown(title, printing, index=None):
    """A card whose set isn't known: its title is in more than one pack, and its printing isn't one of the title's
    cards (the reading missed the collector number). A title in one pack, or not in the card data, is never one.
    index: title_index of the card data the caller decides with (default: the latest). suggest_sets.recognise lists
    such pockets as unsettled; the Review screen lists them to check."""
    packs_codes = (title_index() if index is None else index).get(title)
    return bool(packs_codes) and len(packs_codes[0]) > 1 and printing not in packs_codes[1]


def image_url(code):
    template = os.environ.get("NRDB_IMAGES", "").strip() or _doc("cards")["imageUrlTemplate"]
    return template.replace("{code}", code)


def decklist_files():
    return sorted(paths.DECKLISTS.glob("*.json")) if paths.DECKLISTS.is_dir() else []


def symbol(cycle_code):
    """A cycle's set symbol: paths.SYMBOLS/<code>.svg, if refresh.sh found one; else None."""
    if not (isinstance(cycle_code, str) and re.fullmatch(CYCLE_CODE, cycle_code)):
        return None
    f = paths.SYMBOLS / f"{cycle_code}.svg"
    return f if f.is_file() else None


def symbol_for_pack(pack_code):
    """The set symbol of a pack's cycle (a symbol marks a cycle, not a pack), or None."""
    cycle = next((p.get("cycle_code") for p in packs() if p.get("code") == pack_code), None)
    return symbol(cycle) if cycle else None


def mtimes():
    """When cards.json and packs.json last changed: the deck data is built again when they do."""
    return tuple((paths.NRDB / f"{n}.json").stat().st_mtime_ns for n in ("cards", "packs"))
