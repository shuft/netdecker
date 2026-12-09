#!/usr/bin/env python3
"""Validate and combine OCR'd binder pages against NetrunnerDB card data.

Usage: validate.py <out-prefix> [--crops <crop-read-dir>] <run-dir> [<run-dir> ...]

Each run dir holds one <photo>.json per photo (from ocr.py). Cards are
counted by TITLE (printings from different sets add up, as deck limits do), and
by POCKET: a pocket may hold several stacked copies, but only the front card is
visible, so pockets are counted here; the copies come later, from the batch's
cards per pocket (the database: pockets x cards per pocket).

With several runs, a card on a photo is accepted as many times as a majority
of runs agree on (2 runs: both; 3 runs: any 2); the rest goes to review.

Pockets: each accepted card is placed in the pocket where most runs put it, on the photo's grid (grid.json in the
out-prefix's folder, from pockets.py). A pocket whose reads didn't agree is to review. With --crops, each pocket's
close-up read (the crop pass: <photo>.<pos>.json) settles a pocket the reads didn't agree on: one card on its own,
read close up, is far more reliable than the whole page (63 of 63 right in testing). It flags a voted pocket it
disagrees with (never changing it), and picks the card's printing by its collector number, illustrator and
copyright year. On a grid drawn by hand (frames.json, the Review screen) whose
pockets were read on their own, labels the reads gave outside the grid are dropped as their mistakes.

Titles are matched only among the batch's side (side.txt in the out-prefix's folder) and, when its hints.json asks
for it ("narrow": true), the factions and sets it names (a title counts as in a set if any printing of it is).

Writes:
  <out-prefix>-collection.csv  title, count, side, faction, type
  <out-prefix>-review.csv      photo, what each run read that didn't agree
  <out-prefix>-photos.csv      per-photo layout flags (spread / cut off / missing run)
  <out-prefix>-pockets.json    per photo: its grid, and per pocket what each read said and the outcome
"""
import argparse, csv, difflib, json, re, sys, unicodedata
from collections import Counter, defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))  # run with python3 -I
import nrdb  # noqa: E402
from paths import pos_order  # noqa: E402

FACTION_NAMES = {"nbn", "jinteki", "haas bioroid", "weyland consortium", "weyland",
                 "anarch", "criminal", "shaper", "adam", "apex", "sunny lebeau"}
MATCH = 0.85
SETTLED = "settled by the close-up read"  # the flag on a pocket a close-up decided: not a problem to look at


def norm(s):
    s = unicodedata.normalize("NFKD", s or "").encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", " ", s.lower()).strip()


class Index:
    """NetrunnerDB's cards by normalised title: latest printing, every printing, every pack it's in; and when each
    pack came out."""

    def __init__(self, cards, packs):
        self.data = cards
        self.latest, self.packs_of, self.printings = {}, defaultdict(set), defaultdict(list)
        for c in sorted(cards, key=lambda c: c["code"]):
            k = norm(c["title"])
            self.latest[k] = c
            self.packs_of[k].add(c["pack_code"])
            self.printings[k].append(c)
        self.released = {p["code"]: p.get("date_release") or "" for p in packs}


_index = []


def index():
    """The Index of the card data as it is now (made again after refresh.sh replaces it)."""
    data = nrdb.cards()
    if not _index or _index[0].data is not data:
        _index[:] = [Index(data, nrdb.packs())]
    return _index[0]


class Matcher:
    """Matches what a read says to a card title, among the cards a batch can hold: its side (side.txt in its working
    folder) and, when its hints.json asks for it ("narrow": true), the factions and sets it names (a title counts as
    in a set if any printing of it is). No folder: every card.

    Binders hold one side, so this stops near-misses like Corp ICE 'Wotan' read as 'Wyrm' from matching a Runner
    program, and lets the right card win instead. limited says what matching is limited to ("" for every card)."""

    def __init__(self, work_dir=None):
        self.index = ix = index()
        f, h = (Path(work_dir) / "side.txt", Path(work_dir) / "hints.json") if work_dir else (None, None)
        side = f.read_text().strip() if f and f.exists() else ""
        hints = json.loads(h.read_text()) if h and h.exists() else {}
        factions, sets = set(hints.get("factions") or []), set(hints.get("sets") or [])
        if not hints.get("narrow"):  # hints alone only go into the prompt
            factions, sets = set(), set()
        self.titles = [k for k, c in ix.latest.items() if (not side or c["side_code"] == side)
                       and (not factions or c["faction_code"] in factions) and (not sets or ix.packs_of[k] & sets)]
        self.found = {k: (k, 1.0) for k in self.titles}  # read text -> best(): the three reads mostly say the same
        self.id_names = {}  # norm identity name (before ":") -> norm full titles
        for k in self.titles:
            c = ix.latest[k]
            if c["type_code"] == "identity" and ":" in c["title"]:
                self.id_names.setdefault(norm(c["title"].split(":")[0]), set()).add(k)
        limits = [f"{side} cards" if side else "", "factions " + ", ".join(sorted(factions)) if factions else "",
                  f"{len(sets)} set{'s' if len(sets) > 1 else ''}" if sets else ""]
        self.limited = "; ".join(x for x in limits if x)

    def title(self, key):
        """A matched key's card title, as NetrunnerDB spells it."""
        return self.index.latest[key]["title"]

    def best(self, t):
        if not t:
            return None, 0.0
        if t not in self.found:
            m = difflib.get_close_matches(t, self.titles, n=1, cutoff=0.0)
            self.found[t] = (m[0], difflib.SequenceMatcher(None, t, m[0]).ratio()) if m else (None, 0.0)
        return self.found[t]

    def best_id_name(self, t):
        """Match an identity by its name alone, when that name belongs to one identity."""
        m = difflib.get_close_matches(t, list(self.id_names), n=1, cutoff=MATCH)
        if m and len(self.id_names[m[0]]) == 1:
            return next(iter(self.id_names[m[0]])), difflib.SequenceMatcher(None, t, m[0]).ratio()
        return None, 0.0

    def read_slot(self, s):
        """Return (key, label): key is a matched norm title, or None with a reason label."""
        st = s.get("status", "")
        if st in ("empty", "back", "missing"):
            return None, "skip"
        title, sub = s.get("title", ""), s.get("subtitle", "")
        raw = " : ".join(x for x in (title, sub) if x)
        if not title:
            return None, f"unreadable ({s.get('type_line','') or '?'})"
        if norm(title) in FACTION_NAMES and not sub:
            return None, f"identity, subtitle unread: {raw}"
        key, score = self.best(norm(raw))
        if sub:  # subtitle often garbled: also try the name alone
            k2, s2 = self.best(norm(title))
            if s2 > score:
                key, score = k2, s2
        if not (key and score >= MATCH):
            key, score = self.best_id_name(norm(title))
        if key and score >= MATCH:
            return key, raw
        return None, f"no match: {raw}"


def load_json(f):
    with open(f) as fh:
        return json.load(fh)


def load(run_dir):
    return {f.stem: load_json(f) for f in sorted(Path(run_dir).glob("*.json"))}


def load_crops(crop_dir):
    """photo -> pos -> the close-up read (<photo>.<pos>.json)."""
    out = defaultdict(dict)
    for f in sorted(Path(crop_dir).glob("*.json")) if crop_dir else []:
        photo, _, pos = f.stem.rpartition(".")
        if photo:
            out[photo][pos] = load_json(f)
    return out


def printing(ix, key, crop):
    """The NetrunnerDB code of a card's printing, when that's clear: its only printing, else the one its close-up
    read's collector number (3), illustrator (2) and copyright (1 each for the year and the publisher's era) fit
    best, with 2 at least and ahead of the rest. "" when it isn't clear. ix: the Index."""
    ps = ix.printings[key]
    if len(ps) == 1:
        return ps[0]["code"]
    if not crop:
        return ""
    number = re.sub(r"\D", "", str(crop.get("number") or "")).lstrip("0")
    line = str(crop.get("bottom_line") or "")
    bottom, years = norm(line), set(re.findall(r"\b(?:19|20)\d\d\b", line))
    nsg, ffg = bool(re.search(r"nisei|nsg|null signal", bottom)), bool(re.search(r"wizards|ffg|fantasy flight", bottom))

    def score(c):
        s = 3 * (bool(number) and str(c["position"]) == number)
        s += 2 * any(w in bottom for w in norm(c.get("illustrator")).split() if len(w) >= 4)
        year = ix.released.get(c["pack_code"], "")[:4]
        s += bool(year) and year in years
        s += bool(year) and ((nsg and year >= "2019") or (ffg and year < "2019"))
        return s
    ranked = sorted(((score(c), c["code"]) for c in ps), reverse=True)
    return ranked[0][1] if ranked[0][0] >= 2 and ranked[0][0] > ranked[1][0] else ""


def align(grid, positions):
    """{label: grid cell} for one read's labels. Reads number pockets their own way round empty ones, and not the
    same way each time: some count an all-yellow row, some skip it, and within a
    row some count the cards only ("r2c1" for the one card in a row of two yellow sleeves). So: the rows are taken
    with or without the all-yellow ones, whichever puts more labels on cards (ties: with); then, in a row where a
    label lands on a yellow cell or off the grid, its labels go in order onto that row's cards."""
    cells = (grid or {}).get("cells", {})
    empty = set((grid or {}).get("empty", []))
    rc = {}
    for c in cells:
        m = re.match(r"^r(\d+)c(\d+)$", c)
        if m:
            rc[(int(m[1]), int(m[2]))] = c
    labels = {}
    for p in positions:
        m = re.match(r"^r(\d+)c(\d+)$", p)
        if m:
            labels[p] = (int(m[1]), int(m[2]))
    out = {p: p for p in positions}
    if not rc or not empty or not labels:
        return out
    rows, cols = sorted({r for r, _ in rc}), sorted({c for _, c in rc})
    full = [r for r in rows if not all(rc.get((r, c)) in empty for c in cols)]
    best = None
    for rs in (rows, full):
        m = {}
        for r in range(1, len(rs) + 1):
            mine = sorted((c, p) for p, (lr, c) in labels.items() if lr == r)
            if not mine:
                continue
            row = [rc[(rs[r - 1], c)] for c in cols if (rs[r - 1], c) in rc]
            cards = [x for x in row if x not in empty]
            as_is = {p: rc.get((rs[r - 1], cols[c - 1])) if c <= len(cols) else None for c, p in mine}
            if all(x and x not in empty for x in as_is.values()) or len(mine) > len(cards):
                m.update({p: x or p for p, x in as_is.items()})
            else:
                m.update({p: cards[i] for i, (_, p) in enumerate(mine)})
        score = sum(1 for x in m.values() if x in cells and x not in empty)
        if best is None or score > best[0]:
            best = (score, m)
    out.update(best[1])
    return out


def place(m, agreed, cands, at, crop, grid):
    """A photo's pockets: [{pos, box, state, title, printing, flag, reads}], and the cards the close-up reads
    settled (a Counter, on top of the vote). m: the batch's Matcher; agreed: the vote; cands: (key, pos) -> runs that read it there;
    at: pos -> what each run read there; crop: pos -> close-up read; grid: the photo's grid.json entry, or None.
    A grid drawn by hand whose pockets were read on their own: those are the pockets; a label the reads gave outside
    it is their mistake, so it holds nothing (a card voted there is placed by the close-ups, or not placed)."""
    cells, empty = (grid or {}).get("cells", {}), set((grid or {}).get("empty", []))
    hand = bool(grid) and grid.get("how") == "hand" and bool(crop)
    left, taken = Counter(agreed), {}
    for (key, pos), _ in sorted(cands.items(), key=lambda kv: (-kv[1], pos_order(kv[0][1]))):
        if left[key] > 0 and pos not in taken and pos_order(pos)[0] == 0 and (not hand or pos in cells):
            taken[pos] = key
            left[key] -= 1
    out, settled = [], Counter()
    for pos in sorted(set(cells) | set(taken) if hand else set(cells) | set(at) | set(crop) | set(taken), key=pos_order):
        reads, c = list(at.get(pos, [])), crop.get(pos)
        ck = None
        if c is not None:
            ck, _ = m.read_slot({"title": c.get("title", ""), "subtitle": c.get("subtitle", ""), "status": "clear"})
            reads.append({"run": "crop", "read": " : ".join(x for x in (c.get("title", ""), c.get("subtitle", "")) if x),
                          "title": m.title(ck) if ck else ""})
        key, flag = taken.get(pos), ""
        if key:
            state = "voted"
            if c is not None and ck != key:
                flag = f"close-up read: {reads[-1]['read'] or 'no card'}"
        elif ck:  # the reads didn't agree here: the close-up decides
            key, state, flag = ck, "voted", SETTLED
            if left[ck] > 0:  # the vote took this card but couldn't tell its pocket: this is it, not one more
                left[ck] -= 1
            else:
                settled[ck] += 1
        elif any(r["read"] or r["title"] for r in reads) or at.get(pos):
            state = "review"
        else:
            state = "empty"
        if key and pos in empty:
            flag = (flag + "; " if flag else "") + "the photo shows an empty sleeve here"
        out.append({"pos": pos, "box": cells.get(pos), "state": state, "title": m.title(key) if key else "",
                    "printing": printing(m.index, key, c if ck == key else None) if key else "", "flag": flag,
                    "reads": reads})
    n = 0
    for key, k in sorted(left.items()):
        for _ in range(k):
            n += 1
            out.append({"pos": f"?{n}", "box": None, "state": "voted", "title": m.title(key),
                        "printing": printing(m.index, key, None), "flag": "accepted, but which pocket it's in isn't clear",
                        "reads": []})
    return out, settled


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("prefix", help="where the results go: <work-dir>/<slug>")
    ap.add_argument("run_dirs", nargs="+", help="the reads' folders (low, medium, xhigh)")
    ap.add_argument("--crops", metavar="DIR", help="the close-up reads' folder (crop/read)")
    a = ap.parse_args()
    prefix, run_dirs, crop_dir = a.prefix, a.run_dirs, a.crops
    work = Path(prefix).parent
    m = Matcher(work)
    latest = m.index.latest
    if m.limited:
        print(f"matching only {m.limited} ({len(m.titles)} titles)")
    grids = json.loads((work / "grid.json").read_text()) if (work / "grid.json").exists() else {}
    crops = load_crops(crop_dir)
    runs = [load(d) for d in run_dirs]
    photos = sorted(set().union(*runs))
    collection, review, photo_rows, pocket_out = Counter(), [], [], {}
    settled_all = Counter()

    for p in photos:
        per_run = []
        flags = []
        at, cands = defaultdict(list), Counter()
        for i, r in enumerate(runs):
            d = r.get(p)
            if d is None:
                flags.append(f"run{i+1} missing")
                continue
            if d.get("layout") not in (None, "single"):
                flags.append(f"run{i+1} layout={d.get('layout')}")
            got, notes = Counter(), []
            to = align(grids.get(p), [str(s.get("pos") or "").strip() or "?" for s in d.get("slots", [])])
            for s in d.get("slots", []):
                key, label = m.read_slot(s)
                pos = to[str(s.get("pos") or "").strip() or "?"]
                n = 1  # count pockets: stacked copies behind the front card are not visible
                if key:
                    got[key] += n
                    cands[(key, pos)] += 1
                elif label != "skip":
                    notes.append(f'{s.get("pos")}: {label}')
                if label != "skip":
                    at[pos].append({"run": Path(run_dirs[i]).name, "title": latest[key]["title"] if key else "",
                                    "read": " : ".join(x for x in (s.get("title", ""), s.get("subtitle", "")) if x)})
            per_run.append((got, notes))
        if not per_run:
            photo_rows.append({"photo": p, "accepted": 0, "flags": "; ".join(flags)})
            continue
        # majority vote per title: with 2 runs both must agree, with 3 runs any 2
        need = len(per_run) // 2 + 1
        agreed = Counter()
        for k in set().union(*(g for g, _ in per_run)):
            counts = sorted((g[k] for g, _ in per_run), reverse=True)
            if counts[need - 1]:
                agreed[k] = counts[need - 1]
        pockets, settled = place(m, agreed, cands, at, crops.get(p, {}), grids.get(p))
        collection.update(agreed)
        collection.update(settled)
        settled_all.update(settled)
        g = grids.get(p) or {}
        pocket_out[p] = {"rows": g.get("rows"), "cols": g.get("cols"), "how": g.get("how", ""),
                         "empty": g.get("empty", []), "pockets": pockets}
        for i, (got, notes) in enumerate(per_run):
            extra = got - agreed
            items = [f"{latest[k]['title']} x{n}" for k, n in extra.items()] + notes
            if items:
                review.append({"photo": p, "run": Path(run_dirs[i]).name, "unconfirmed": " | ".join(items)})
        photo_rows.append({"photo": p, "accepted": sum(agreed.values()) + sum(settled.values()),
                           "flags": "; ".join(flags)})

    with open(f"{prefix}-collection.csv", "w", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["title", "pockets", "side", "faction", "type", "check"])
        for k, n in sorted(collection.items(), key=lambda kv: (latest[kv[0]]["side_code"], latest[kv[0]]["faction_code"], latest[kv[0]]["title"])):
            c = latest[k]
            # the model tends to fill identity subtitles from memory, so agreement isn't proof
            check = "confirm identity" if c["type_code"] == "identity" else ""
            w.writerow([c["title"], n, c["side_code"], c["faction_code"], c["type_code"], check])
    for name, rows, fields in (("review", review, ["photo", "run", "unconfirmed"]),
                               ("photos", photo_rows, ["photo", "accepted", "flags"])):
        with open(f"{prefix}-{name}.csv", "w", newline="") as fh:
            w = csv.DictWriter(fh, fieldnames=fields)
            w.writeheader(); w.writerows(rows)

    with open(f"{prefix}-pockets.json", "w") as fh:
        json.dump({"photos": pocket_out}, fh, indent=1)
        fh.write("\n")

    flagged = sum(1 for r in photo_rows if r["flags"])
    states = Counter(x["state"] for v in pocket_out.values() for x in v["pockets"])
    print(f"photos {len(photos)}  accepted cards {sum(collection.values())} "
          f"({len(collection)} titles)  review lines {len(review)}  flagged photos {flagged}")
    print(f"pockets: {states['voted']} voted ({sum(settled_all.values())} settled by close-up reads), "
          f"{states['review']} to review, {states['empty']} empty; "
          f"{sum(1 for v in pocket_out.values() for x in v['pockets'] if x['flag'] and x['state'] == 'voted' and x['flag'] != SETTLED)} flagged")


if __name__ == "__main__":
    main()
