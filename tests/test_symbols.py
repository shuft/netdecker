"""Set symbols from NetrunnerDB's icon font (symbols.py), on made-up files (tests/fixtures/symbols: plain shapes in the
shape of NetrunnerDB's two files): a file per cycle, upright; the font's other icons left out; a failure keeps the last
ones. Then reading them (nrdb.symbol, symbol_for_pack) and counting them for the Settings page."""
import contextlib, io, os, re, shutil, tempfile, unittest
import xml.etree.ElementTree as ET
from pathlib import Path
from unittest import mock

import support
import nrdb, paths, symbols
from web import netrunnerdb

FIXTURE = Path(__file__).resolve().parent / "fixtures" / "symbols"
CSS = (FIXTURE / "netrunnerfont.css").read_text()
FONT = (FIXTURE / "netrunner.svg").read_text()
CYCLES = [c["code"] for c in nrdb.cycles()]  # the test card data's: core, spin, core2, sc19, system-gateway, ...


def points(svg):
    """Where a symbol's corners land in its viewBox: the path's absolute M/L points (the fixtures' triangles are drawn
    so), through its transform."""
    path = ET.fromstring(svg).find("{http://www.w3.org/2000/svg}path")
    a, b, c, d, e, f = map(float, re.fullmatch(r"matrix\(([^)]+)\)", path.get("transform"))[1].split())
    xy = [tuple(map(float, p)) for p in re.findall(r"[ML]\s*(-?[\d.]+)[ ,]+(-?[\d.]+)", path.get("d"))]
    return [(a * x + c * y + e, b * x + d * y + f) for x, y in xy]


class SplitTest(unittest.TestCase):
    def setUp(self):
        self.out = Path(tempfile.mkdtemp(dir=support.TMP)) / "symbols"

    def test_a_file_per_cycle_with_an_icon(self):
        written, none = symbols.split(CSS, FONT, CYCLES, self.out)
        self.assertEqual(written, ["core", "sc19", "system-gateway", "system-update-2021"])
        self.assertEqual(none, ["core2", "spin"])  # spin: in the CSS, but not in the font
        self.assertEqual(sorted(f.name for f in self.out.iterdir()),
                         ["core.svg", "sc19.svg", "system-gateway.svg", "system-update-2021.svg"])  # nothing else
        self.assertEqual([f.name for f in self.out.parent.iterdir()], ["symbols"])
        self.assertEqual(symbols.report(written, none), "set symbols for 4 cycles; none for core2, spin")

    def test_reading_the_css(self):
        self.assertEqual(symbols.icons(CSS), {"click": "\ue001", "core": "\ue010", "sc19": "\ue011",
                                              "system-gateway": "\ue012", "spin": "\ue013", "borealis": "\ue014",
                                              "system-update-2021": "\ue014"})  # the last two: one rule
        self.assertEqual(symbols.icons(".icon-a::before , .x, .icon-b:before{ font-weight : bold ;\n"
                                       "  content:\"\\E6A0 \" }"
                                       "/* .icon-c:before { content: '\\e601' } */"
                                       ".icon-d:after { content: '\\e602' } .icon-e:before { content: none }"),
                         {"a": "\ue6a0", "b": "\ue6a0"})  # not in a comment, not :after, not without a character

    def test_upright_in_a_box_as_tall_as_the_font(self):
        symbols.split(CSS, FONT, CYCLES, self.out)
        core = ET.fromstring((self.out / "core.svg").read_text())
        self.assertEqual(core.get("viewBox"), "0 0 800 1000")  # the glyph's width; ascent 900 - descent -100
        self.assertEqual(core.get("fill"), "currentColor")
        self.assertEqual(ET.fromstring((self.out / "system-gateway.svg").read_text()).get("viewBox"), "0 0 1200 1000")
        sc19 = ET.fromstring((self.out / "sc19.svg").read_text())
        self.assertEqual(sc19.get("viewBox"), "0 0 1000 1000")  # no width of its own: the font's
        # the triangle: drawn point up on the font's baseline, so in the SVG its base is low and its point high
        (x1, y1), (x2, y2), (x3, y3) = points((self.out / "core.svg").read_text())
        self.assertEqual((y1, y2, y3), (900, 900, 100))
        for x, y in ((x1, y1), (x2, y2), (x3, y3)):
            self.assertTrue(0 <= x <= 800 and 0 <= y <= 1000, (x, y))

    def test_only_cycles_icons(self):
        symbols.split(CSS, FONT, CYCLES, self.out)
        self.assertFalse((self.out / "click.svg").exists())  # in the CSS and the font, but no cycle's code
        self.assertEqual(symbols.icons(CSS)["click"], "\ue001")

    def test_a_failure_keeps_the_last_symbols(self):
        symbols.split(CSS, FONT, CYCLES, self.out)
        before = {f.name: f.read_bytes() for f in self.out.iterdir()}
        for css, font, says in ((CSS, FONT[:300], "isn't readable"),
                                (CSS, "<svg xmlns='http://www.w3.org/2000/svg'/>", "no font"),
                                (CSS.replace("icon-", "glyph-"), FONT, "no cycle's symbol"),
                                (CSS, FONT.replace('ascent="900"', 'ascent="high"'), "aren't numbers")):
            with self.assertRaisesRegex(ValueError, says):
                symbols.split(css, font, CYCLES, self.out)
            self.assertEqual({f.name: f.read_bytes() for f in self.out.iterdir()}, before)
        self.assertEqual([f.name for f in self.out.parent.iterdir()], ["symbols"])

    def test_a_cycle_with_no_symbol_now_loses_its_old_one(self):
        self.out.mkdir()
        (self.out / "gone.svg").write_text("<svg/>")
        symbols.split(CSS, FONT, ["core"], self.out)
        self.assertEqual([f.name for f in self.out.iterdir()], ["core.svg"])

    def test_a_failure_part_way_leaves_every_symbol_whole(self):
        """Each file is replaced on its own, whole: stopped part way, some are new and some old, none missing, and
        the old ones of cycles without a symbol now are still there (they go only once all the new ones are in)."""
        self.out.mkdir()
        for name in ("core.svg", "sc19.svg", "system-gateway.svg", "gone.svg"):
            (self.out / name).write_text("<svg>old</svg>")
        real, calls = os.replace, []

        def replace(a, b):
            calls.append(b)
            if len(calls) == 2:
                raise OSError("disk full")
            real(a, b)
        with mock.patch.object(symbols.os, "replace", replace), self.assertRaisesRegex(OSError, "disk full"):
            symbols.split(CSS, FONT, CYCLES, self.out)
        files = {f.name: f.read_text() for f in self.out.iterdir()}
        self.assertEqual(sorted(files), ["core.svg", "gone.svg", "sc19.svg", "system-gateway.svg"])  # no .tmp
        self.assertEqual(sum(t != "<svg>old</svg>" for t in files.values()), 1)  # the first new one

    def test_leftovers_of_an_interrupted_run_are_cleared(self):
        (self.out.parent / ".symbols-new-x1y2").mkdir()  # earlier versions swapped in a whole folder
        (self.out.parent / ".symbols-new-x1y2" / "core.svg").write_text("<svg/>")
        (self.out.parent / ".symbols-old").mkdir()
        self.out.mkdir()
        (self.out / ".core.svg.tmp").write_text("<svg")  # half written
        symbols.split(CSS, FONT, CYCLES, self.out)
        self.assertEqual([f.name for f in self.out.parent.iterdir()], ["symbols"])
        self.assertEqual(len(list(self.out.iterdir())), 4)

    def test_a_shape_that_isnt_only_a_path_is_left_out(self):
        font = FONT.replace('d="M100 0L700 0L400 800z"', 'd="M100 0L700 0L400 800z&quot;/&gt;&lt;script"')
        written, none = symbols.split(CSS, font, CYCLES, self.out)
        self.assertNotIn("core", written)
        self.assertIn("core", none)

    def test_the_website_from_the_api_address(self):
        self.assertEqual(symbols.site(nrdb.DEFAULT_API), "https://netrunnerdb.com")
        self.assertEqual(symbols.site("http://mirror.example:8080/nrdb/api/2.0/public"),
                         "http://mirror.example:8080/nrdb")  # a mirror under a path: its icons are under it too
        self.assertEqual(symbols.site("http://mirror.example/nrdb/api"), "http://mirror.example/nrdb")
        self.assertEqual(symbols.site("https://mirror.example/v2/public"), "https://mirror.example")  # no /api/
        with self.assertRaises(ValueError):
            symbols.site("mirror.example/api")

    def test_from_the_command_line_one_line_either_way(self):
        font = self.out.parent / "font.svg"
        font.write_text(FONT)
        args = [str(FIXTURE / "netrunnerfont.css"), str(font), str(self.out)]
        for text, code, says in ((FONT, 0, "set symbols for 4 cycles; none for core2, spin\n"),
                                 ("not a font", 1, "set symbols: not updated, any from an earlier refresh are kept")):
            font.write_text(text)
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                self.assertEqual(symbols.main(args), code)
            self.assertTrue(out.getvalue().startswith(says), out.getvalue())
            self.assertEqual(out.getvalue().count("\n"), 1)
        self.assertEqual(len(list(self.out.glob("*.svg"))), 4)


class ReadTest(unittest.TestCase):
    def setUp(self):
        symbols.split(CSS, FONT, CYCLES, paths.SYMBOLS)

    def tearDown(self):
        shutil.rmtree(paths.SYMBOLS, ignore_errors=True)

    def test_a_cycles_symbol(self):
        self.assertEqual(nrdb.symbol("core"), paths.SYMBOLS / "core.svg")
        for code in ("spin", "napd", "", None, "../cards", "Core", "core.svg", "a" * 61):
            self.assertIsNone(nrdb.symbol(code), code)

    def test_a_packs_symbol_is_its_cycles(self):
        self.assertEqual(nrdb.symbol_for_pack("sg"), paths.SYMBOLS / "system-gateway.svg")  # System Gateway
        self.assertEqual(nrdb.symbol_for_pack("core"), paths.SYMBOLS / "core.svg")
        self.assertEqual(nrdb.symbol_for_pack("su21"), paths.SYMBOLS / "system-update-2021.svg")
        self.assertIsNone(nrdb.symbol_for_pack("st"))  # Spin's: none
        self.assertIsNone(nrdb.symbol_for_pack("no-such-pack"))

    def test_counted_for_the_settings_page(self):
        self.assertEqual(netrunnerdb.status()["symbols"], 4)
        shutil.rmtree(paths.SYMBOLS)
        self.assertEqual(netrunnerdb.status()["symbols"], 0)


if __name__ == "__main__":
    unittest.main()
