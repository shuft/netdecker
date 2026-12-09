#!/usr/bin/env python3
"""NetrunnerDB's set symbols, a file per cycle: paths.SYMBOLS/<cycle code>.svg. refresh.sh runs this after the cards.

NetrunnerDB's website draws its icons with a font: netrunnerfont.css names each icon (.icon-<name>:before, and the
character it draws), and fonts/netrunner.svg, an SVG font, holds their shapes. A cycle's symbol is the icon named after
its code in cycles.json; the font's other icons (click, credit, the factions) are left out. Each symbol is written as
an SVG of its own, upright, drawn in the text colour (fill="currentColor").

Usage: symbols.py                       download the two files from NetrunnerDB's website (the address of NRDB_API,
                                        its path left out) and make the symbols from them
       symbols.py <css> <font> [<out>]  make them from two files already here (into <out>, else paths.SYMBOLS)
Prints how many it made and the cycles with none. The new symbols replace the old only when all went well: on a
failure it prints one line, keeps the last ones, and exits 1.

The symbols are their owners' artwork (Fantasy Flight Games; Null Signal Games, CC BY-ND 4.0): downloaded, not part of
Netdecker.
"""
import re, shutil, sys, tempfile, urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path
from urllib.parse import urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parent))  # run with python3 -I
import nrdb, paths  # noqa: E402

FILES = ("netrunnerfont.css", "fonts/netrunner.svg")  # on NetrunnerDB's website
ICON = re.compile(r"\.icon-([a-z0-9-]+):{1,2}before\s*\{[^}]*?\bcontent:\s*[\"']\\([0-9a-fA-F]{1,6})\s*[\"']")
SHAPE = re.compile(r"^[MmZzLlHhVvCcSsQqTtAa0-9eE.,+\s-]+$")  # a glyph's d: path commands and numbers, nothing else
NAME = re.compile(r"^[a-z0-9-]+$")  # a cycle code, and so a file name
SVG_NS = "{http://www.w3.org/2000/svg}"


def site(api):
    """The website, from the API's address: https://netrunnerdb.com/api/2.0/public -> https://netrunnerdb.com"""
    u = urlsplit(api)
    if u.scheme not in ("http", "https") or not u.netloc:
        raise ValueError(f"can't tell the website from the API's address {api!r}")
    return f"{u.scheme}://{u.netloc}"


def download(base):
    """The CSS and the font from the website at base, as text."""
    out = []
    for f in FILES:
        req = urllib.request.Request(f"{base}/{f}", headers={"User-Agent": nrdb.USER_AGENT})
        with urllib.request.urlopen(req, timeout=60) as r:
            out.append(r.read(16 * 1024**2).decode("utf-8"))
    return out


def icons(css):
    """{icon name: the character it draws} from the CSS."""
    return {name: chr(int(hexcode, 16)) for name, hexcode in ICON.findall(css) if int(hexcode, 16) <= 0x10FFFF}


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


def split(css, svg, cycle_codes, out):
    """Write out/<code>.svg for each cycle with an icon in the CSS and a shape in the font: into a new folder, which
    replaces out only once all are written. Returns (codes written, codes with none). ValueError, leaving out as it
    was, if the font can't be read or no cycle has a symbol."""
    named = icons(css)
    ascent, descent, glyphs = font(svg)
    shapes = {}
    for code in cycle_codes:
        width, d = glyphs.get(named.get(code), (0, ""))
        if NAME.match(code) and width > 0 and d and SHAPE.match(d):
            shapes[code] = symbol_svg(width, ascent, descent, " ".join(d.split()))
    if not shapes:
        raise ValueError("no cycle's symbol is in NetrunnerDB's icon font")
    out = Path(out)
    out.parent.mkdir(parents=True, exist_ok=True)
    new = Path(tempfile.mkdtemp(prefix=f".{out.name}-new-", dir=out.parent))
    old, moved = out.parent / f".{out.name}-old", False
    try:
        for code, text in shapes.items():
            (new / f"{code}.svg").write_text(text)
        new.chmod(0o755)  # mkdtemp's folder is the user's alone: the server may run as another
        shutil.rmtree(old, ignore_errors=True)
        if out.exists():
            out.rename(old)
            moved = True
        new.rename(out)
    except BaseException:
        if moved and not out.exists():
            old.rename(out)
        shutil.rmtree(new, ignore_errors=True)
        raise
    shutil.rmtree(old, ignore_errors=True)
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
