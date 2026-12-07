#!/usr/bin/env python3
"""Where a binder-page photo's pockets are: a grid of cells, one per pocket, as fractions of the photo.

Usage: pockets.py <work-dir> [--photo <photo>[,<photo>...]] [--crops] [--draw <dir>]
  Writes <work-dir>/grid.json: {photo: {"rows", "cols", "how", "cells": {pos: [x1, y1, x2, y2]}, "empty": [pos]}},
  from the photos in <work-dir>/jpeg and the positions their reads (low, medium, xhigh) gave. "empty": the cells
  a yellow sleeve fills. --draw saves each photo with its grid.
  A frame drawn by hand on the Review screen (<work-dir>/frames.json, from serve.py) is used instead of a guess.
  --photo redoes only the photos named and keeps the rest of grid.json; their close-ups cut from an old grid go.
  --crops also cuts every cell that isn't empty out of its full-size photo, a fifth wider on each side, into
  <work-dir>/crop/jpeg/<photo>.<pos>.jpg, for ocr.py to read one card at a time (run-binder.sh's crop pass).
  A crop is cut again when its photo or its cell has changed, and its old read is deleted. With --photo, only
  those photos' crops are cut.

The model can't say where cards are, but its pocket labels ("r2c3") are right,
so the grid comes from the photo:
- **yellow:** an empty pocket holds a plain yellow sleeve, which is easy to find and is exactly one pocket. The
  sleeves give the grid's pitch and where it sits; the grid then runs across the photo, and its rows and columns
  inside the photo are numbered from the top left, as the reads number them.
- **reads:** with no yellow, pages are photographed tightly around their cards, so the photo is split evenly into
  as many rows and columns as the reads' labels reach.
A spread (two pages side by side, labels "L-r1c1" / "R-r1c1") is split as two pages, left and right halves.
Needs Pillow.
"""
import argparse, json, math, sys
from collections import deque
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))  # run with python3 -I
from paths import POS, READS as RUNS  # noqa: E402

SIDE = 480              # the long side the photo is shrunk to for finding sleeves (seams stay a few px wide)
MIN_SLEEVE = 0.012      # a sleeve covers at least this share of the photo
ASPECT = 0.74           # a sleeve's width over its height (a card is 63 x 88 mm: 0.72)
GAP = 0.05              # the gap between pockets, as a share of a pocket's width, when the photo can't show it
GROW = 0.2              # a crop takes this share of its cell's size more on every side: grids are often a bit off
CROP_QUALITY = 85         # ocr.py sends it as WebP at 80 anyway


def parse(pos):
    """'r2c3' -> (None, 2, 3); 'L-r1c1' -> ('L', 1, 1); else None."""
    m = POS.match(str(pos or "").strip())
    return (m[1], int(m[2]), int(m[3])) if m else None


def yellow_mask(im):
    """The photo shrunk, and which of its pixels are sleeve yellow: (width, height, set of (x, y))."""
    from PIL import Image, ImageOps
    im = ImageOps.exif_transpose(im).convert("RGB")
    im.thumbnail((SIDE, SIDE), Image.BILINEAR)
    w, h = im.size
    hh, ss, vv = (b.getdata() for b in im.convert("HSV").split())
    # sleeves measure hue 26-31, saturation 175+ even in dim light; beige carpet is hue ~21, saturation ~100
    on = {(i % w, i // w) for i, (a, s, v) in enumerate(zip(hh, ss, vv)) if 22 <= a <= 50 and s >= 135 and v >= 120}
    return w, h, on


def patches(pixels):
    """Connected groups of pixels (4-neighbour): [(set of pixels, (x1, y1, x2, y2))]."""
    seen, out = set(), []
    for start in pixels:
        if start in seen:
            continue
        seen.add(start)
        q, group = deque([start]), set()
        while q:
            x, y = q.popleft()
            group.add((x, y))
            for p in ((x - 1, y), (x + 1, y), (x, y - 1), (x, y + 1)):
                if p in pixels and p not in seen:
                    seen.add(p)
                    q.append(p)
        xs, ys = [p[0] for p in group], [p[1] for p in group]
        out.append((group, (min(xs), min(ys), max(xs), max(ys))))
    return out


def sleeves(w, h, on):
    """Boxes (x1, y1, x2, y2, touches_edge) of the sleeves: yellow patches big enough, and filled in.

    Sleeves next to each other join across the seam between their pockets, so every patch loses PEEL pixels
    round its edge first (a seam is about that wide at this size), and gets them back after. A patch that's still
    bigger than a sleeve (an L of four, say) is cut into sleeve-sized boxes, by the size of the single sleeves when
    there are any, else by a sleeve's shape; boxes that aren't mostly yellow are dropped."""
    PEEL = 3
    core = set(on)
    for _ in range(PEEL):
        core = {(x, y) for x, y in core if all(p in core for p in ((x - 1, y), (x + 1, y), (x, y - 1), (x, y + 1)))}
    found = []
    for group, (x1, y1, x2, y2) in patches(core):
        box = (x1 - PEEL, y1 - PEEL, x2 + PEEL + 1, y2 + PEEL + 1)
        bw, bh = box[2] - box[0], box[3] - box[1]
        if bw * bh >= MIN_SLEEVE * w * h:
            found.append((box, sum(1 for p in on if box[0] <= p[0] < box[2] and box[1] <= p[1] < box[3]) / (bw * bh)))

    def single(box, fill):
        r = (box[2] - box[0]) / (box[3] - box[1])
        return fill >= 0.8 and 0.55 <= r <= 0.95
    ones = [b for b, f in found if single(b, f)]
    if ones:
        sw = sorted(b[2] - b[0] for b in ones)[len(ones) // 2]
        sh = sorted(b[3] - b[1] for b in ones)[len(ones) // 2]
    out = []
    for box, fill in found:
        bw, bh = box[2] - box[0], box[3] - box[1]
        if single(box, fill):
            parts = [box]
        else:
            if ones:
                nx, ny = max(1, round(bw / sw)), max(1, round(bh / sh))
            else:  # the split whose pieces are closest to a sleeve's shape
                nx, ny = min(((i, j) for i in range(1, 5) for j in range(1, 5)),
                             key=lambda n: abs(math.log(bw / n[0] / (bh / n[1]) / ASPECT)))
            parts = [(box[0] + bw * i / nx, box[1] + bh * j / ny, box[0] + bw * (i + 1) / nx, box[1] + bh * (j + 1) / ny)
                     for i in range(nx) for j in range(ny)]
        for x1, y1, x2, y2 in parts:
            inside = sum(1 for p in on if x1 <= p[0] < x2 and y1 <= p[1] < y2)
            if inside >= 0.6 * (x2 - x1) * (y2 - y1):
                edge = x1 <= 2 or y1 <= 2 or x2 >= w - 2 or y2 >= h - 2
                out.append((x1, y1, x2, y2, edge))
    return out


def lines(centres, size):
    """Sleeve centres along one axis, grouped into rows (or columns): centres within 0.4 of a sleeve are one line."""
    out = []
    for c in sorted(centres):
        if out and c - out[-1][-1] < 0.4 * size:
            out[-1].append(c)
        else:
            out.append([c])
    return [sum(g) / len(g) for g in out]


def pitch(centres, size):
    """The grid's pitch along one axis, from sleeve centres and a sleeve's size: the spacing between neighbouring
    lines of sleeves, averaged over every pair a whole number of pockets apart; a sleeve plus a gap when the sleeves
    are all in one line. A pitch is never shorter than a sleeve, nor longer than one and a half."""
    ls = lines(centres, size)
    steps = [b - a for a, b in zip(ls, ls[1:])]
    whole = [s / max(1, round(s / (size * (1 + GAP)))) for s in steps]
    whole = [s for s in whole if size * 0.95 <= s <= size * 1.5]
    return sum(whole) / len(whole) if whole else size * (1 + GAP)


def axis(origin, step, length, size):
    """Cells along one axis: (start, end) of each pocket whose middle lies in the photo, from the top or left."""
    k = -int(origin // step) - 1
    out = []
    while origin + k * step - size / 2 < length:
        mid = origin + k * step
        if 0 <= mid <= length:
            out.append((mid - size / 2, mid + size / 2))
        k += 1
    return out


def page_map(corners):
    """The point of a page at u across and v down (0 to 1), given its corners [top left, top right, bottom right,
    bottom left]. A page photographed at an angle is seen in perspective: the rows and columns further from the camera
    come out narrower, and this map narrows them the same way (the projective map that takes the unit square onto the
    four corners). A page whose corners don't make a convex shape is split evenly instead. collection.html's pageMap
    is the same map, for drawing the grid."""
    (x0, y0), (x1, y1), (x2, y2), (x3, y3) = corners
    turn = lambda p, q, r: (q[0] - p[0]) * (r[1] - q[1]) - (q[1] - p[1]) * (r[0] - q[0])  # noqa: E731
    turns = [turn(corners[i], corners[(i + 1) % 4], corners[(i + 2) % 4]) for i in range(4)]
    if all(t > 0 for t in turns) or all(t < 0 for t in turns):
        dx1, dx2, dx3 = x1 - x2, x3 - x2, x0 - x1 + x2 - x3
        dy1, dy2, dy3 = y1 - y2, y3 - y2, y0 - y1 + y2 - y3
        den = dx1 * dy2 - dx2 * dy1
        g, h = (dx3 * dy2 - dx2 * dy3) / den, (dx1 * dy3 - dx3 * dy1) / den
        a, b, d, e = x1 - x0 + g * x1, x3 - x0 + h * x3, y1 - y0 + g * y1, y3 - y0 + h * y3

        def at(u, v):
            w = g * u + h * v + 1
            return (a * u + b * v + x0) / w, (d * u + e * v + y0) / w
        return at

    def even(u, v):
        tx, ty = x0 + (x1 - x0) * u, y0 + (y1 - y0) * u
        lx, ly = x3 + (x2 - x3) * u, y3 + (y2 - y3) * u
        return tx + (lx - tx) * v, ty + (ly - ty) * v
    return even


def frame_cells(frame):
    """A frame drawn by hand as cells. frame: {"pages": [{"corners": [[x, y] top left, top right, bottom right,
    bottom left], "rows", "cols"}]}, one page or two side by side (labelled L- and R-, left to right). Each page is
    split between its corners in perspective (page_map); a cell is the rectangle around its own four corners, cut to
    the photo. Corners may lie off the photo (a row cut off by its edge); a cell with less than a fifth of itself on
    the photo is left out."""
    pages = sorted(frame["pages"], key=lambda pg: sum(x for x, _ in pg["corners"]))
    out = {}
    for n, pg in enumerate(pages):
        at = page_map(pg["corners"])
        pre = ("L-", "R-")[n] if len(pages) == 2 else ""
        rs, cs = pg["rows"], pg["cols"]
        for i in range(rs):
            for j in range(cs):
                pts = [at(j / cs, i / rs), at((j + 1) / cs, i / rs), at((j + 1) / cs, (i + 1) / rs), at(j / cs, (i + 1) / rs)]
                xs, ys = [q[0] for q in pts], [q[1] for q in pts]
                box = [min(xs), min(ys), max(xs), max(ys)]
                fit = [max(0.0, box[0]), max(0.0, box[1]), min(1.0, box[2]), min(1.0, box[3])]
                area = lambda b: max(0.0, b[2] - b[0]) * max(0.0, b[3] - b[1])  # noqa: E731
                if area(fit) >= 0.2 * area(box) > 0:
                    out[f"{pre}r{i + 1}c{j + 1}"] = [round(v, 4) for v in fit]
    return out


def even(n, lo=0.0, hi=1.0):
    return [(lo + (hi - lo) * i / n, lo + (hi - lo) * (i + 1) / n) for i in range(n)]


def grid(path, positions, frame=None):
    """{"rows", "cols", "how", "cells": {pos: [x1, y1, x2, y2] as fractions of the photo}} for one photo; from its
    frame when one was drawn by hand."""
    from PIL import Image
    parsed = [p for p in map(parse, positions) if p]
    spread = any(p[0] for p in parsed)
    with Image.open(path) as im:
        w, h, on = yellow_mask(im)
    if frame:
        cells = frame_cells(frame)
        return {"rows": max(pg["rows"] for pg in frame["pages"]), "cols": sum(pg["cols"] for pg in frame["pages"]),
                "how": "hand", "cells": cells, "empty": yellow_cells(cells, w, h, on)}
    found = sleeves(w, h, on) if not spread else []
    whole = [b for b in found if not b[4]] or found
    if whole:
        sw = sorted(b[2] - b[0] for b in whole)[len(whole) // 2]
        sh = sorted(b[3] - b[1] for b in whole)[len(whole) // 2]
        px = pitch([(b[0] + b[2]) / 2 for b in found], sw)
        py = pitch([(b[1] + b[3]) / 2 for b in found], sh)
        if py == sh * (1 + GAP):  # one row of sleeves: the gaps match the columns'
            py = sh + (px - sw)
        ref = max(whole, key=lambda b: (b[2] - b[0]) * (b[3] - b[1]))
        cols = axis((ref[0] + ref[2]) / 2, px, w, sw)
        rows = axis((ref[1] + ref[3]) / 2, py, h, sh)
        if len(rows) <= 3 and len(cols) <= 3:  # a page has 3 x 3 pockets: more means the sleeves were misread
            cells = {f"r{i + 1}c{j + 1}": [x1 / w, y1 / h, x2 / w, y2 / h]
                     for i, (y1, y2) in enumerate(rows) for j, (x1, x2) in enumerate(cols)}
            return {"rows": len(rows), "cols": len(cols), "how": "yellow", "cells": cells,
                    "empty": yellow_cells(cells, w, h, on)}
    if spread:
        cells = {}
        for page, (lo, hi) in (("L", (0, 0.5)), ("R", (0.5, 1))):
            rs = max([p[1] for p in parsed if p[0] == page] or [3])
            cs = max([p[2] for p in parsed if p[0] == page] or [3])
            for i, (y1, y2) in enumerate(even(rs)):
                for j, (x1, x2) in enumerate(even(cs, lo, hi)):
                    cells[f"{page}-r{i + 1}c{j + 1}"] = [x1, y1, x2, y2]
        return {"rows": max(p[1] for p in parsed), "cols": 6, "how": "spread", "cells": cells,
                "empty": yellow_cells(cells, w, h, on)}
    rs = max([p[1] for p in parsed] or [1])
    cs = max([p[2] for p in parsed] or [1])
    cells = {f"r{i + 1}c{j + 1}": [x1, y1, x2, y2] for i, (y1, y2) in enumerate(even(rs)) for j, (x1, x2) in enumerate(even(cs))}
    return {"rows": rs, "cols": cs, "how": "reads", "cells": cells, "empty": yellow_cells(cells, w, h, on)}


def yellow_cells(cells, w, h, on):
    """The cells at least half filled with sleeve yellow."""
    out = []
    for pos, (x1, y1, x2, y2) in cells.items():
        bx = (x1 * w, y1 * h, x2 * w, y2 * h)
        area = max(1.0, (bx[2] - bx[0]) * (bx[3] - bx[1]))
        if sum(1 for x, y in on if bx[0] <= x < bx[2] and bx[1] <= y < bx[3]) >= 0.5 * area:
            out.append(pos)
    return out


def crop_box(cell, width, height):
    """A cell widened by GROW on every side, in pixels of the full photo, kept inside it."""
    x1, y1, x2, y2 = cell
    gx, gy = (x2 - x1) * GROW, (y2 - y1) * GROW
    return [max(0, round((x1 - gx) * width)), max(0, round((y1 - gy) * height)),
            min(width, round((x2 + gx) * width)), min(height, round((y2 + gy) * height))]


def cut_crops(work, grids, only=None, cut_now=True):
    """Cut the crops the grids call for; drop crops (and their reads) no longer called for or out of date.
    only: just these photos (the others' crops stay as they are). cut_now False: drop the out-of-date ones of
    those photos, cutting nothing. Returns (crops wanted, crops cut)."""
    from PIL import Image, ImageOps
    folder, reads = work / "crop" / "jpeg", work / "crop" / "read"
    if not cut_now and not folder.is_dir():
        return 0, 0
    folder.mkdir(parents=True, exist_ok=True)
    bf = work / "crop" / "boxes.json"
    had = json.loads(bf.read_text()) if bf.exists() else {}
    boxes, cut = {}, 0
    if only is not None:  # the other photos' crops are kept as they are
        boxes = {n: b for n, b in had.items() if n.rsplit(".", 1)[0] not in only and (folder / f"{n}.jpg").exists()}
    for photo, g in grids.items():
        if only is not None and photo not in only:
            continue
        src = work / "jpeg" / f"{photo}.jpg"
        wanted = [pos for pos in g["cells"] if pos not in g["empty"]]
        if not wanted:
            continue
        with Image.open(src) as im:
            im = ImageOps.exif_transpose(im).convert("RGB")
            for pos in wanted:
                name = f"{photo}.{pos}"
                box = crop_box(g["cells"][pos], *im.size)
                boxes[name] = box
                f = folder / f"{name}.jpg"
                if f.exists() and had.get(name) == box and f.stat().st_mtime >= src.stat().st_mtime:
                    continue
                for old in reads.glob(f"{name}.*") if reads.is_dir() else []:
                    old.unlink()
                if not cut_now:
                    f.unlink(missing_ok=True)
                    del boxes[name]
                    continue
                im.crop(box).save(f, "JPEG", quality=CROP_QUALITY)
                cut += 1
    for f in folder.glob("*.jpg"):
        if f.stem not in boxes:
            f.unlink()
            for old in reads.glob(f"{f.stem}.*") if reads.is_dir() else []:
                old.unlink()
    bf.write_text(json.dumps(boxes, indent=1) + "\n")
    return len(boxes), cut


def read_positions(work, photo):
    out = []
    for r in RUNS:
        f = work / r / f"{photo}.json"
        if f.exists():
            try:
                out += [s.get("pos") for s in json.loads(f.read_text()).get("slots", [])]
            except (ValueError, AttributeError):
                pass
    return out


def draw(path, g, reads, out):
    from PIL import Image, ImageDraw, ImageOps
    with Image.open(path) as im:
        im = ImageOps.exif_transpose(im).convert("RGB")
    im.thumbnail((700, 700))
    w, h = im.size
    d = ImageDraw.Draw(im)
    for pos, (x1, y1, x2, y2) in g["cells"].items():
        d.rectangle([x1 * w, y1 * h, x2 * w, y2 * h], outline=(255, 40, 40) if pos in reads else (60, 160, 255), width=3)
        d.text((x1 * w + 6, y1 * h + 4), pos, fill=(255, 255, 0))
    d.text((6, h - 14), f"{path.stem}: {g['how']} {g['rows']}x{g['cols']}; reads outside: "
           f"{sorted(set(reads) - set(g['cells']))}", fill=(255, 255, 255))
    im.save(out / f"{path.stem}.png")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("work", type=Path, help="the batch's working folder")
    ap.add_argument("--photo", help="only these photos (comma-separated); the rest of grid.json is kept")
    ap.add_argument("--crops", action="store_true", help="also cut each pocket out of its photo, to read close up")
    ap.add_argument("--draw", type=Path, metavar="DIR", help="save each photo with its grid drawn on it")
    a = ap.parse_args()
    work, crops, out = a.work, a.crops, a.draw
    only = None if a.photo is None else {x for x in a.photo.split(",") if x}
    if out:
        out.mkdir(parents=True, exist_ok=True)
    ff, gf = work / "frames.json", work / "grid.json"
    frames = json.loads(ff.read_text()) if ff.exists() else {}
    grids = json.loads(gf.read_text()) if only is not None and gf.exists() else {}
    for j in sorted((work / "jpeg").glob("*.jpg")):
        if only is not None and j.stem not in only:
            continue
        reads = read_positions(work, j.stem)
        grids[j.stem] = grid(j, reads, frames.get(j.stem))
        if out:
            draw(j, grids[j.stem], {p.strip() for p in reads if p}, out)
    missing = sorted((only or set()) - set(grids))
    if missing:
        sys.exit(f"pockets.py: no photo {', '.join(missing)} in {work / 'jpeg'}")
    gf.write_text(json.dumps(grids, indent=1) + "\n")
    shown = {k: g for k, g in grids.items() if only is None or k in only}
    hows = [g["how"] for g in shown.values()]
    print(f"grid: {len(shown)} photos ({', '.join(f'{hows.count(k)} {k}' for k in dict.fromkeys(hows))}), "
          f"{sum(len(g['empty']) for g in shown.values())} empty pockets")
    if crops:
        n, cut = cut_crops(work, grids, only)
        print(f"crops: {n} pockets to read one at a time ({cut} cut now)")
    elif only is not None:  # a grid moved by hand: its photos' close-ups were cut from the old one
        cut_crops(work, grids, only, cut_now=False)


if __name__ == "__main__":
    main()
