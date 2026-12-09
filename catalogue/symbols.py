#!/usr/bin/env python3
"""NetrunnerDB's set symbols, a file per cycle: paths.SYMBOLS/<cycle code>.svg. refresh.sh runs this after the cards.

NetrunnerDB's website draws its icons with a font: netrunnerfont.css names each icon (.icon-<name>:before, and the
character it draws), and fonts/netrunner.svg, an SVG font, holds their shapes. A cycle's symbol is the icon named after
its code in cycles.json; the font's other icons (click, credit, the factions) are left out. Each symbol is written as
an SVG of its own, upright, drawn in the text colour (fill="currentColor").

Usage: symbols.py                       download the two files from NetrunnerDB's website (the address of NRDB_API,
                                        from /api/ on left out) and make the symbols from them
       symbols.py <css> <font> [<out>]  make them from two files already here (into <out>, else paths.SYMBOLS)
Prints how many it made and the cycles with none. Each file is replaced whole (written beside it, then moved into
place), so the server never finds one missing or half written; symbols of cycles that no longer have one go only after
all the new ones are in. On a failure it prints one line, keeps the last ones, and exits 1.

The symbols are their owners' artwork (Fantasy Flight Games; Null Signal Games, CC BY-ND 4.0): downloaded, not part of
Netdecker.
"""
import os, re, shutil, sys, urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path
from urllib.parse import urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parent))  # run with python3 -I
import nrdb, paths  # noqa: E402

FILES = ("netrunnerfont.css", "fonts/netrunner.svg")  # on NetrunnerDB's website
COMMENT = re.compile(r"/\*.*?\*/", re.S)
RULE = re.compile(r"([^{}]+)\{([^{}]*)\}")  # selectors { declarations }
SELECTOR = re.compile(r"\.icon-([a-z0-9-]+)\s*::?before\b")
CONTENT = re.compile(r"(?:^|;)\s*content\s*:\s*([\"'])\\([0-9a-fA-F]{1,6})\s*\1", re.I)  # content: "\e600"
SHAPE = re.compile(r"^[MmZzLlHhVvCcSsQqTtAa0-9eE.,+\s-]+$")  # a glyph's d: path commands and numbers, nothing else
SVG_NS = "{http://www.w3.org/2000/svg}"


def site(api):
    """The website, from the API's address, everything from /api/ on left out (with no /api/ in it, its host):
    https://netrunnerdb.com/api/2.0/public -> https://netrunnerdb.com; http://mirror.example/nrdb/api/2.0 ->
    http://mirror.example/nrdb"""
    u = urlsplit(api)
    if u.scheme not in ("http", "https") or not u.netloc:
        raise ValueError(f"can't tell the website from the API's address {api!r}")
    path = u.path + "/"
    return f"{u.scheme}://{u.netloc}{path[:path.index('/api/')] if '/api/' in path else ''}"


def download(base):
    """The CSS and the font from the website at base, as text."""
    out = []
    for f in FILES:
        req = urllib.request.Request(f"{base}/{f}", headers={"User-Agent": nrdb.USER_AGENT})
        with urllib.request.urlopen(req, timeout=60) as r:
            out.append(r.read(16 * 1024**2).decode("utf-8"))
    return out


def icons(css):
    """{icon name: the character it draws} from the CSS: each rule whose selectors include .icon-<name>:before and
    whose declarations include content: "\<hex>" (either quotes, any spacing, among other declarations)."""
    out = {}
    for selectors, declarations in RULE.findall(COMMENT.sub("", css)):
        m = CONTENT.search(declarations.strip())
        if m and int(m[2], 16) <= 0x10FFFF:
            out.update((name, chr(int(m[2], 16))) for name in SELECTOR.findall(selectors))
    return out


def font(svg):
    """The SVG font's measures and shapes: (ascent, descent, {character: (width, d)}). ValueError if it isn't one."""
    try:
        root = ET.fromstring(svg)
    except ET.ParseError as e:
        raise ValueError(f"the icon font isn't readable: {e}") from None
    f = root.find(f".//{SVG_NS}font")
    face = f.find(f"{SVG_NS}font-face") if f is not None else None
    if face is None:
        raise ValueError("the icon font has no font in it")
    try:
        em = float(face.get("units-per-em", 1000))
        ascent = float(face.get("ascent", em))
        descent = float(face.get("descent", 0))
        width = float(f.get("horiz-adv-x", em))
        glyphs = {g.get("unicode"): (float(g.get("horiz-adv-x", width)), (g.get("d") or "").strip())
                  for g in f.iter(f"{SVG_NS}glyph") if g.get("unicode")}
    except ValueError:
        raise ValueError("the icon font's measures aren't numbers") from None
    if ascent <= descent:
        raise ValueError("the icon font's measures don't make sense")
    return ascent, descent, glyphs


def num(x):
    return f"{x:g}"


def symbol_svg(width, ascent, descent, d):
    """One glyph as an SVG of its own. A font's y runs up from the baseline, an SVG's down from the top: the path is
    flipped, and moved down by the ascent, so the shape stands upright in a box as tall as the font's lines."""
    return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {num(width)} {num(ascent - descent)}" '
            f'fill="currentColor"><path transform="matrix(1 0 0 -1 0 {num(ascent)})" d="{d}"/></svg>\n')


def tidy(out):
    """Clear what an interrupted run left: half-written files in out, and the folders earlier versions of this script
    wrote into before swapping them in (.symbols-new-*, .symbols-old)."""
    for d in [*out.parent.glob(f".{out.name}-new-*"), *out.parent.glob(f".{out.name}-old*")]:
        shutil.rmtree(d, ignore_errors=True)
    for f in out.glob(".*.tmp") if out.is_dir() else ():
        f.unlink(missing_ok=True)


def split(css, svg, cycle_codes, out):
    """Write out/<code>.svg for each cycle with an icon in the CSS and a shape in the font, each file replaced whole;
    then delete the symbols of cycles that have none now. Returns (codes written, codes with none). ValueError, leaving
    out as it was, if the font can't be read or no cycle has a symbol."""
    out = Path(out)
    tidy(out)
    named = icons(css)
    ascent, descent, glyphs = font(svg)
    shapes = {}
    for code in cycle_codes:
        width, d = glyphs.get(named.get(code), (0, ""))
        if re.fullmatch(nrdb.CYCLE_CODE, code) and width > 0 and d and SHAPE.match(d):
            shapes[code] = symbol_svg(width, ascent, descent, " ".join(d.split()))
    if not shapes:
        raise ValueError("no cycle's symbol is in NetrunnerDB's icon font")
    out.mkdir(parents=True, exist_ok=True)
    # fill="currentColor" takes the text colour only where the SVG is part of the page: a page shows a symbol inline
    # (its markup in the page) or as a CSS mask over a background of the text colour; as an <img> or a CSS background
    # image it is drawn black.
    for code, text in shapes.items():
        tmp = out / f".{code}.svg.tmp"
        try:
            tmp.write_text(text)
            os.replace(tmp, out / f"{code}.svg")  # whole or not at all: never a missing or half-written file
        except BaseException:
            tmp.unlink(missing_ok=True)
            raise
    for f in out.glob("*.svg"):  # only once every new one is in place
        if f.stem not in shapes:
            f.unlink(missing_ok=True)
    return sorted(shapes), sorted(set(cycle_codes) - set(shapes))


def report(written, none):
    return f"set symbols for {len(written)} cycles" + (f"; none for {', '.join(none)}" if none else "")


def main(args):
    try:
        if args:
            css, svg = (Path(a).read_text() for a in args[:2])
        else:
            css, svg = download(site(nrdb.API))
        out = Path(args[2]) if len(args) > 2 else paths.SYMBOLS
        print(report(*split(css, svg, [c["code"] for c in nrdb.cycles()], out)))
    except Exception as e:  # noqa: BLE001  any failure: one line, the last symbols kept, the refresh goes on
        print(f"set symbols: not updated, any from an earlier refresh are kept ({e})")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
