"""NetrunnerDB as the Settings page sets it up: where its data comes from (saved beside the AI settings, as nrdb_*),
what of it is here, and refreshing it with refresh.sh in the background.
"""
import os, re, subprocess, threading
from datetime import datetime

import db, nrdb, paths
from web.common import reading

DEFAULTS = {"nrdb_api": nrdb.DEFAULT_API, "nrdb_images": "", "nrdb_recount_days": "60"}
ENV = {"nrdb_api": "NRDB_API", "nrdb_images": "NRDB_IMAGES", "nrdb_recount_days": "NRDB_RECOUNT_DAYS"}
WEB = re.compile(r"^https?://[^\s/]+\S*$")
REFRESH = {"job": None}  # refresh.sh's Popen while it runs, and after, for its exit status
_lock = threading.Lock()


def check(values):
    """The settings as saved: strings keyed as DEFAULTS, blank meaning the default. ValueError, naming the field,
    if one doesn't check out."""
    v = {k: str(values.get(k) if values.get(k) is not None else d).strip() or d for k, d in DEFAULTS.items()}
    if not WEB.match(v["nrdb_api"]):
        raise ValueError("NetrunnerDB address: enter a web address starting with http:// or https://")
    v["nrdb_api"] = v["nrdb_api"].rstrip("/")
    if v["nrdb_images"] and not (WEB.match(v["nrdb_images"]) and "{code}" in v["nrdb_images"]):
        raise ValueError("Card pictures: enter a web address with {code} where the card's number goes, or leave the box "
                         "empty to download card pictures from NetrunnerDB")
    try:
        days = int(v["nrdb_recount_days"])
    except ValueError:
        raise ValueError("Recent decklists: enter a whole number of days") from None
    if not 0 <= days <= 3650:
        raise ValueError("Recent decklists: enter a number of days from 0 to 3,650")
    v["nrdb_recount_days"] = str(days)
    return v


def saved(con):
    return {r["key"]: r["value"] for r in con.execute("SELECT key, value FROM settings") if r["key"] in DEFAULTS}


def current(con=None):
    if con is None:
        with reading() as con:
            return current(con)
    return {**DEFAULTS, **saved(con)}


def write(con, values):
    """Save the page's NetrunnerDB fields (only what differs from the defaults). Returns whether anything changed."""
    before = saved(con)
    keep = {k: v for k, v in check({**before, **values}).items() if v != DEFAULTS[k]}
    if keep == before:
        return False
    con.executemany("DELETE FROM settings WHERE key = ?", [(k,) for k in DEFAULTS])
    con.executemany("INSERT INTO settings (key, value) VALUES (?, ?)", sorted(keep.items()))
    db.log(con, "nrdb-settings", before=before, after=keep)
    return True


def env(con=None):
    """The settings as the scripts take them: NRDB_* variables, the defaults left out."""
    return {ENV[k]: v for k, v in current(con).items() if v and v != DEFAULTS[k]}


def _when(ts):
    return datetime.fromtimestamp(ts).isoformat(timespec="minutes")


def status():
    """What NetrunnerDB data is here, and how the last refresh went (or how this one is going)."""
    have = {"cards": 0, "updated": "", "fetched": "", "image_template": "", "decklists": 0, "first_day": "",
            "last_day": "", "symbols": 0}
    try:
        doc = nrdb.card_doc()
        have.update(cards=len(doc["data"]), updated=str(doc.get("last_updated") or "")[:10],
                    image_template=str(doc.get("imageUrlTemplate") or ""),
                    fetched=_when((paths.NRDB / "cards.json").stat().st_mtime))
    except (OSError, ValueError, KeyError):
        pass
    try:
        have["symbols"] = sum(1 for _ in paths.SYMBOLS.glob("*.svg"))  # set symbols, a cycle each
    except OSError:
        pass
    days = [f.stem for f in nrdb.decklist_files()]
    if days:
        have.update(decklists=len(days), first_day=days[0], last_day=days[-1])
    log = paths.NRDB / "refresh.log"
    lines = log.read_text(errors="replace").splitlines() if log.exists() else []
    job = REFRESH["job"]
    running = job is not None and job.poll() is None
    return {**have, "running": running, "ok": None if job is None or running else job.returncode == 0,
            "log": lines[-12:], "log_at": _when(log.stat().st_mtime) if log.exists() else ""}


def refresh():
    """Start refresh.sh with the saved settings, its output in refresh.log beside the data. One at a time."""
    with _lock:
        job = REFRESH["job"]
        if job is not None and job.poll() is None:
            raise ValueError("A NetrunnerDB refresh is already running: wait for it to finish.")
        paths.NRDB.mkdir(parents=True, exist_ok=True)
        with open(paths.NRDB / "refresh.log", "w") as log:  # the job writes to its own copy of the file
            REFRESH["job"] = subprocess.Popen(["bash", str(paths.CODE / "refresh.sh")], cwd=paths.CODE, stdout=log,
                                              stderr=subprocess.STDOUT, env={**os.environ, **paths.env(), **env()})
    return status()


def view(con=None):
    return {"settings": current(con), "defaults": DEFAULTS, "status": status()}

