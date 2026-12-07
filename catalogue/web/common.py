"""What the server's areas share: database connections (reads on their own, writes one at a time, each in one
transaction and followed by a backup snapshot), batch and photo names, and which batch is being read.

Errors a route raises become its answer (serve.py): ValueError is the request's fault (400, its message shown on the
page), NotFound 404, Conflict 409; anything else is a bug (500, logged).
"""
import re, threading
from contextlib import contextmanager

import db, paths
from paths import slug


class NotFound(LookupError):
    """What the request names doesn't exist (404)."""


class Conflict(Exception):
    """The request can't be done in the state things are in (409)."""


LOCK = threading.RLock()          # one write at a time
NAME_OK = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 _-]{0,60}$")    # a batch's name: its photo folder's
PHOTO_OK = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 ._-]{0,99}$")  # a photo's name, without .jpg
IMAGE_EXT = {".heic", ".jpg", ".jpeg", ".png"}
JOBS = {}                         # batch name -> Popen of run-binder.sh
BUSY = set()                      # batches being read or imported: "processing" until the import is done
AGAIN = {}                        # batch name -> {photo, whole}: the one photo being read again, while it's BUSY


@contextmanager
def reading():
    """A connection for reading, closed after."""
    con = db.connect()
    try:
        yield con
    finally:
        con.close()


@contextmanager
def writing():
    """One write: under the lock, in one transaction (rolled back on any error), then a backup snapshot."""
    with LOCK:
        con = db.connect()
        try:
            with con:
                yield con
            db.snapshot(con)
        finally:
            con.close()


def photo_count(folder):
    return sum(1 for f in folder.iterdir() if f.suffix.lower() in IMAGE_EXT) if folder.is_dir() else 0


def running_batch():
    return next(iter(BUSY), None)


def side_file(s):
    f = paths.RUNS / s / "side.txt"
    return f.read_text().strip() if f.exists() else ""


def processed_batch(con, name):
    """The batch's slug, if it has been read; else NotFound."""
    s = slug(name)
    row = con.execute("SELECT imported_at FROM batches WHERE slug = ?", (s,)).fetchone()
    if not NAME_OK.match(name) or not (row and row["imported_at"]):
        raise NotFound(f"no processed batch named {name!r}")
    return s
