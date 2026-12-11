"""Where Netdecker keeps its data, as the Settings page shows it: each place in use, the space it takes and the space
left on its disk; and the places saved for the next start (paths.CONFIG), for those the environment doesn't set.
"""
import json, os, shutil
from pathlib import Path

import db, paths

LABELS = {"db": "Collection database", "photos": "Photos", "runs": "Recognition results", "nrdb": "NetrunnerDB data",
          "images": "Card pictures"}


def _size(p):
    """Bytes in a file, or in a folder and everything in it. The database counts its journals and its backups: the
    snapshot and SQL dump beside it, and the days kept in backups/ (db.snapshot)."""
    if p == paths.DB:
        files = [*p.parent.glob(p.name + "*"), p.with_name(p.stem + "-snapshot.db"), p.with_name(p.stem + "-dump.sql"),
                 *(p.parent / "backups").glob(p.stem + "-????-??-??.db")]
        return sum(f.stat().st_size for f in files if f.is_file())
    if p.is_file():
        return p.stat().st_size
    total = 0
    for root, _, files in os.walk(p):
        for f in files:
            try:
                total += os.lstat(os.path.join(root, f)).st_size
            except OSError:
                pass
    return total


def _disk(p):
    """(total, free) bytes of the disk that holds p (or would hold it: its nearest folder that exists)."""
    for q in (p, *p.parents):
        if q.exists():
            d = shutil.disk_usage(q)
            return d.total, d.free
    return None, None


def view():
    """Each place: where it is now, how big, the disk's free space; what's saved for the next start, and whether
    the environment sets it (then the page can't change it)."""
    file = paths.saved()
    out = []
    for key, (var, default) in paths.PLACES.items():
        now = paths.IN_USE[key]
        total, free = _disk(now)
        out.append({"key": key, "label": LABELS[key], "path": str(now), "default": str(default),
                    "env": var if paths.from_env(key) else "", "saved": file.get(key, ""),
                    "next": str(paths.where(key, file)), "exists": now.exists(),
                    "size": _size(now) if now.exists() else 0, "disk": total, "free": free})
    return {"places": out, "file": str(paths.CONFIG)}


def check(values):
    """The places to save, checked: {key: absolute path, or "" for the default}. ValueError, naming the place."""
    if not isinstance(values, dict):
        raise ValueError("storage must be an object")
    out = {}
    for key, v in values.items():
        if key not in paths.PLACES:
            raise ValueError(f"unknown place {key!r}")
        v = str(v or "").strip()
        label = LABELS[key]
        if paths.from_env(key):
            if v != paths.saved().get(key, ""):
                raise ValueError(f"{label}: set by {paths.PLACES[key][0]}, so read-only here")
            continue
        if not v:
            out[key] = ""
            continue
        p = Path(v).expanduser()
        if not p.is_absolute():
            raise ValueError(f"{label}: enter a full path (starting with / or ~)")
        if p.exists() and (p.is_dir() if key == "db" else not p.is_dir()):
            raise ValueError(f"{label}: {p} is a {'folder' if p.is_dir() else 'file'}; enter "
                             + ("the database file's path" if key == "db" else "a folder"))
        parent = next((q for q in (p, *p.parents) if q.exists()), None)
        if parent is None or not os.access(parent, os.W_OK):
            raise ValueError(f"{label}: Netdecker can't write to {parent or p}")
        out[key] = str(p)
    def at_next_start(k):
        if k in out:
            return Path(out[k]) if out[k] else paths.PLACES[k][1]
        return paths.where(k)
    chosen = {k: at_next_start(k) for k in paths.PLACES if k != "db"}
    for a, pa in chosen.items():
        for b, pb in chosen.items():
            if a != b and (pa == pb or pb in pa.parents):
                raise ValueError(f"{LABELS[a]} and {LABELS[b]} need separate folders")
    return out


def write(con, values):
    """Save the places for the next start in paths.CONFIG (a place left empty: the default). Returns whether anything
    changed. The file is replaced whole, so a half-written one is never read."""
    before = paths.saved()
    after = {k: v for k, v in {**before, **check(values)}.items() if v}
    if after == before:
        return False
    doc = {}
    if paths.CONFIG.exists():
        old = json.loads(paths.CONFIG.read_text())
        doc = old if isinstance(old, dict) else {}
    doc["places"] = after
    paths.CONFIG.parent.mkdir(parents=True, exist_ok=True)
    tmp = paths.CONFIG.with_name(paths.CONFIG.name + ".new")
    tmp.write_text(json.dumps(doc, indent=1) + "\n")
    os.replace(tmp, paths.CONFIG)
    db.log(con, "storage", before=before, after=after)
    return True
