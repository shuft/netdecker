#!/usr/bin/env python3
"""The switch to photos first (schema 7): what it moves, what it drops, and putting a set back.

Before it, the sets you owned counted first, and the photos counted only for cards in none of them. Now the photos
are the source of truth (pool.py), and a manually added set is one that isn't in a binder: its copies add to the
photos'. So the switch moves every set and set check out (to products_before and set_checks_before, with moved_at),
and you put back, as manually added, the sets that really aren't in a binder.

move(con)           the switch itself, run by db.photos_first inside its transaction (db.upgrade has saved the
                    database as it was first): every set and set check moved; the cards whose copies drop (before:
                    the old count, classic; after: the new one, pool.card_pool) kept as meta.switch, and logged as
                    one switch change
view(con)           the switch as GET /api/switch gives it: {at, sets, drops, dismissed}; at None when there was none.
                    The drops' after is the count now: a card no longer below its old count isn't listed
restore(con, codes) the sets named back as manually added, with their set checks (a card already checked in that set
                    keeps its check) and no evidence note; logged. Their rows in products_before stay, for the record
dismiss(con)        the notice about the switch hidden (settings.switch_dismissed)
preview(path)       what the switch would do to a database, without writing anything: read immutable, copied into
                    memory, and switched there

Usage: switch.py --preview [<db path>] [--json]
  Reads the database (NETDECKER_DB unless given; NETDECKER_NRDB says which card data) and prints the sets the switch
  would move, with their set checks, and the cards whose copies would drop, biggest drop first. Nothing is written:
  no upgrade, no -wal or -shm file. A database with changes still in its -wal file is refused: copy the app's
  snapshot and read that instead.
"""
import json, sqlite3, sys
from collections import defaultdict
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))  # run with python3 -I
import db, nrdb, pool  # noqa: E402

DISMISSED = "switch_dismissed"  # the settings key


def classic(con, coll=None):
    """title -> copies owned by the rule before the switch: the owned sets (one box's quantities x count, or a set
    check's copies), the photos only for cards in none of them, then the singles rows. Only the switch's report uses
    it. Titles at 0 copies or fewer are left out."""
    coll = pool.collection(con) if coll is None else coll
    checks = pool.set_checks(con)
    copies = defaultdict(int)
    for code, got in pool.product_cards(con):
        for t, q in got.items():
            chk = checks.get((code, t))
            give = min(q, chk["owned"]) if chk else q
            if give:
                copies[t] += give
    for t, r in coll.items():
        if t not in copies:
            copies[t] = r["copies"]
    lat = nrdb.latest()
    for r in con.execute("SELECT title, copies FROM singles"):
        if r["title"] in lat:
            copies[r["title"]] += r["copies"]
    return {t: n for t, n in copies.items() if n > 0}


def drops(before, after):
    """The cards whose copies drop from before to after ({title: copies} each): [{title, before, after}], biggest drop
    first, then by title."""
    out = [{"title": t, "before": n, "after": after.get(t, 0)} for t, n in before.items() if after.get(t, 0) < n]
    return sorted(out, key=lambda d: (d["after"] - d["before"], d["title"]))


def move(con):
    """The switch, inside the caller's transaction (db.photos_first, which holds the write lock): with sets or set
    checks to move, the cards whose copies drop are worked out, every products and set_checks row is moved to
    products_before and set_checks_before, and the report is kept (meta.switch) and logged. The backup of the database
    as it was is db.upgrade's, made before anything changed. Returns the report, or None with nothing to move."""
    sets = db.rows(con, "SELECT code, kind, count, name, evidence FROM products ORDER BY rowid")
    checks = db.rows(con, "SELECT code, title, owned, note, updated_at FROM set_checks ORDER BY code, title")
    if not sets and not checks:
        return None
    try:
        before, why = classic(con), ""
    except (OSError, ValueError, KeyError) as e:  # no card data, or a card it doesn't have: move anyway, say why
        before, why = None, f"{type(e).__name__}: {e}"
    at = db.now()
    con.executemany("INSERT INTO products_before (code, kind, count, name, evidence, moved_at) "
                    "VALUES (:code, :kind, :count, :name, :evidence, :at)", [{**r, "at": at} for r in sets])
    con.executemany("INSERT INTO set_checks_before (code, title, owned, note, updated_at, moved_at) "
                    "VALUES (:code, :title, :owned, :note, :updated_at, :at)", [{**r, "at": at} for r in checks])
    con.execute("DELETE FROM products")
    con.execute("DELETE FROM set_checks")
    report = {"at": at, "from_version": db.schema_version(con), "drops": None}
    if before is not None:
        try:
            report["drops"] = drops(before, {t: r["copies"] for t, r in pool.card_pool(con).items()})
        except (OSError, ValueError, KeyError) as e:
            why = f"{type(e).__name__}: {e}"
    if why:
        report["drops_error"] = why
    con.execute("INSERT INTO meta (key, value) VALUES ('switch', ?) ON CONFLICT (key) DO UPDATE SET value = excluded.value",
                (json.dumps(report, ensure_ascii=False, sort_keys=True),))
    db.log(con, "switch", sets=sets, checks=checks, drops=report["drops"], **({"drops_error": why} if why else {}))
    return report


def report(con):
    """The switch's report as kept (meta.switch): {at, from_version, drops, drops_error?}, or None if there was none."""
    try:
        row = con.execute("SELECT value FROM meta WHERE key = 'switch'").fetchone()
    except sqlite3.OperationalError:
        return None
    return json.loads(row[0]) if row else None


def moved(con):
    """The sets the switch moved, the last move of each: [{code, name, kind, count, evidence, moved_at, checks:
    [{title, owned, note, updated_at}]}], in the order they were saved; and the set checks moved for no moved set."""
    sets = {}
    for r in db.rows(con, "SELECT * FROM products_before ORDER BY moved_at, rowid"):
        sets.pop(r["code"], None)
        sets[r["code"]] = {**r, "checks": []}
    stray = []
    for r in db.rows(con, "SELECT * FROM set_checks_before ORDER BY code, title"):
        s = sets.get(r["code"])
        chk = {k: r[k] for k in ("title", "owned", "note", "updated_at")}
        if s and s["moved_at"] == r["moved_at"]:
            s["checks"].append(chk)
        elif not s:
            stray.append({"code": r["code"], **chk})
    return list(sets.values()), stray


def drops_now(con, r):
    """The report's drops with after as the copies owned now (pool.card_pool): a card owned at its old count or more
    again (a set added back, copies manually added) is left out. Biggest drop first. The report's own after if the
    count can't be worked out (no card data)."""
    try:
        now = {t: x["copies"] for t, x in pool.card_pool(con).items()}
    except (OSError, ValueError, KeyError):
        return r.get("drops") or []
    return drops({d["title"]: d["before"] for d in r.get("drops") or []}, now)


def view(con):
    """GET /api/switch: {at, sets: [{code, name, kind, count, restored, checks: [{title, owned, note}]}],
    drops: [{title, before, after}], dismissed}. restored: the set is manually added now. drops: before, the old
    count; after, the copies owned now (drops_now). at is None, and the lists empty, when there was no switch;
    drops_error says why the drops weren't worked out, when they weren't."""
    r = report(con)
    if not r:
        return {"at": None, "sets": [], "drops": [], "dismissed": False}
    owned = {x["code"] for x in con.execute("SELECT code FROM products")}
    sets, _ = moved(con)
    dismissed = con.execute("SELECT value FROM settings WHERE key = ?", (DISMISSED,)).fetchone()
    return {"at": r["at"], "dismissed": bool(dismissed), "drops": drops_now(con, r),
            **({"drops_error": r["drops_error"]} if r.get("drops_error") else {}),
            "sets": [{"code": s["code"], "name": s["name"], "kind": s["kind"], "count": s["count"],
                      "restored": s["code"] in owned,
                      "checks": [{k: c[k] for k in ("title", "owned", "note")} for c in s["checks"]]} for s in sets]}


def restore(con, codes):
    """Put the sets named (codes: [code]) back as manually added, as the switch moved them, with their set checks; one
    change logged. The old evidence note (why the set counted as owned) is cleared: it's manually added now. A card
    already checked in that set (a set_checks row made since) keeps its check: the moved one isn't put over it. Refused (ValueError), changing nothing: a code the switch didn't move, one already manually added,
    one the card data doesn't have, or one named twice. Their rows in products_before stay. Returns the sets put
    back."""
    if not (isinstance(codes, list) and codes and all(isinstance(c, str) for c in codes)):
        raise ValueError("send the sets to put back: {\"codes\": [code, …]}")
    sets = {s["code"]: s for s in moved(con)[0]}
    owned = {r["code"] for r in con.execute("SELECT code FROM products")}
    known = {p["code"] for p in [*nrdb.packs(), *nrdb.prebuilts()]}
    for code in codes:
        if codes.count(code) > 1:
            raise ValueError(f"{code} is listed twice")
        if code not in sets:
            raise ValueError(f"{code!r} isn't a set to put back")
        if code in owned:
            raise ValueError(f"{sets[code]['name']} is already manually added.")
        if code not in known:
            raise ValueError(f"{sets[code]['name']} isn't in the card data")
    back, checks, kept = [], [], []
    for code in codes:
        s = sets[code]
        con.execute("INSERT INTO products (code, kind, count, name, evidence) VALUES (?, ?, ?, ?, ?)",
                    (s["code"], s["kind"], s["count"], s["name"], ""))
        back.append({**{k: s[k] for k in ("code", "kind", "count", "name")}, "evidence": ""})
        for c in s["checks"]:
            prev = con.execute("SELECT * FROM set_checks WHERE code = ? AND title = ?", (code, c["title"])).fetchone()
            if prev:
                kept.append(dict(prev))
                continue
            con.execute("INSERT INTO set_checks (code, title, owned, note, updated_at) VALUES (?, ?, ?, ?, ?)",
                        (code, c["title"], c["owned"], c["note"], c["updated_at"]))
            checks.append({"code": code, **c})
    db.log(con, "switch-restore", sets=back, checks=checks, **({"checks_kept": kept} if kept else {}))
    return back


def dismiss(con):
    """Hide the notice about the switch (settings.switch_dismissed: when). Returns False if it was already hidden.
    LookupError if there was no switch."""
    if not report(con):
        raise LookupError("there was no switch")
    if con.execute("SELECT 1 FROM settings WHERE key = ?", (DISMISSED,)).fetchone():
        return False
    con.execute("INSERT INTO settings (key, value) VALUES (?, ?)", (DISMISSED, db.now()))
    db.log(con, "switch-dismiss")
    return True


def preview(path=None):
    """What the switch does to the database at path (paths.DB unless given), worked out without writing anything:
    the file is read immutable (db.read_only), copied into memory, and brought up to date there. Returns
    {path, schema, done, moves, at, sets, drops, stray_checks}: schema its version; done: it's at schema 7 already;
    moves: the switch moves something (done: moved; at: when; the rest as it is now)."""
    path = Path(path or db.DB)
    src = db.read_only(path, older=True, immutable=True)
    try:
        version = db.schema_version(src)
        mem = sqlite3.connect(":memory:")
        src.backup(mem)
    finally:
        src.close()
    mem.row_factory = sqlite3.Row
    if version < db.SCHEMA_VERSION:
        db.upgrade(mem)
    v = view(mem)
    out = {"path": str(path), "schema": version, "done": version >= 7, "moves": v["at"] is not None,
           "at": v["at"] if version >= 7 else None,
           "sets": v["sets"], "drops": v["drops"], "stray_checks": [{k: c[k] for k in ("code", "title", "owned", "note")}
                                                                   for c in moved(mem)[1]]}
    if v.get("drops_error"):
        out["drops_error"] = v["drops_error"]
    mem.close()
    return out


def print_preview(r):
    """preview's answer as text."""
    if not r["moves"]:
        print(f"{r['path']}: schema {r['schema']}, nothing {'was' if r['done'] else 'would be'} moved.")
        return
    print(f"{r['path']}: schema {r['schema']}"
          + (f", switched to photos first on {r['at']}: it moved" if r["done"] else ". The switch to photos first would move"))
    n = sum(len(s["checks"]) for s in r["sets"]) + len(r["stray_checks"])
    print(f"{len(r['sets'])} set{'' if len(r['sets']) == 1 else 's'} and {n} set check{'' if n == 1 else 's'}:")
    for s in r["sets"]:
        print(f"  {s['name']} ({s['code']}) x{s['count']}" + (" (manually added again)" if s.get("restored") else ""))
        for c in s["checks"]:
            print(f"    set check: {c['title']}: you have {c['owned']}" + (f" ({c['note']})" if c["note"] else ""))
    for c in r["stray_checks"]:
        print(f"  set check with no set: {c['code']}, {c['title']}: you have {c['owned']}")
    if r.get("drops_error"):
        print(f"The cards whose copies drop couldn't be worked out: {r['drops_error']}")
        return
    d = r["drops"]
    print(f"Cards whose copies {'dropped' if r['done'] else 'would drop'}: {len(d)} card{'' if len(d) == 1 else 's'}, "
          f"{sum(x['before'] - x['after'] for x in d)} copies")
    for x in d:
        print(f"  {x['title']}: {x['before']} -> {x['after']}")


if __name__ == "__main__":
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    if "--preview" not in sys.argv or len(args) > 1:
        sys.exit(__doc__)
    try:
        r = preview(args[0] if args else None)
    except (OSError, RuntimeError, sqlite3.Error) as e:
        sys.exit(f"switch.py: {e}")
    if "--json" in sys.argv:
        print(json.dumps(r, indent=1, ensure_ascii=False))
    else:
        print_preview(r)
