"""Where a photo's pockets are: the perspective map from a page's corners, a hand-drawn grid as cells, the editor's
grid checked, the grid the editor starts from; and the page's own copy of the map (collection.js) agreeing with it."""
import json, shutil, subprocess, unittest

import support  # noqa: F401  (first: the test data folder)
import pockets
from web import review

SQUARE = [[0.1, 0.1], [0.9, 0.1], [0.9, 0.9], [0.1, 0.9]]
TILTED = [[0.2, 0.1], [0.8, 0.1], [0.95, 0.9], [0.05, 0.9]]  # shot at an angle: the far (top) edge comes out shorter


def close(a, b, places=6):
    return all(abs(x - y) < 10 ** -places for x, y in zip(a, b))


class PageMapTest(unittest.TestCase):
    def test_the_corners_map_to_the_corners(self):
        for corners in (SQUARE, TILTED):
            at = pockets.page_map(corners)
            for (u, v), want in zip(((0, 0), (1, 0), (1, 1), (0, 1)), corners):
                self.assertTrue(close(at(u, v), want), (corners, u, v))

    def test_a_square_page_splits_evenly(self):
        at = pockets.page_map(SQUARE)
        self.assertTrue(close(at(0.5, 0.5), (0.5, 0.5)))
        self.assertTrue(close(at(1 / 3, 2 / 3), (0.1 + 0.8 / 3, 0.1 + 1.6 / 3)))

    def test_in_perspective_the_middle_is_where_the_diagonals_cross(self):
        at = pockets.page_map(TILTED)
        (x0, y0), (x1, y1), (x2, y2), (x3, y3) = TILTED
        # the diagonals (0 -> 2 and 1 -> 3) cross here; an even split would put the middle at y 0.5
        t = ((x1 - x0) * (y3 - y1) - (y1 - y0) * (x3 - x1)) / ((x2 - x0) * (y3 - y1) - (y2 - y0) * (x3 - x1))
        self.assertTrue(close(at(0.5, 0.5), (x0 + t * (x2 - x0), y0 + t * (y2 - y0))))
        self.assertLess(at(0.5, 0.5)[1], 0.5)  # the far half is narrower on the photo, so it's the shorter one

    def test_corners_that_cross_split_evenly(self):
        bow = [[0.1, 0.1], [0.9, 0.9], [0.9, 0.1], [0.1, 0.9]]  # not convex: no perspective fits it
        at = pockets.page_map(bow)
        self.assertTrue(close(at(0.5, 0.5), (0.5, 0.5)))
        self.assertTrue(close(at(1, 0), (0.9, 0.9)))


class FrameCellsTest(unittest.TestCase):
    def test_a_page_in_rows_and_columns(self):
        cells = pockets.frame_cells({"pages": [{"corners": SQUARE, "rows": 3, "cols": 3}]})
        self.assertEqual(sorted(cells), [f"r{r}c{c}" for r in (1, 2, 3) for c in (1, 2, 3)])
        self.assertEqual(cells["r1c1"], [0.1, 0.1, 0.3667, 0.3667])
        self.assertEqual(cells["r3c3"], [0.6333, 0.6333, 0.9, 0.9])

    def test_two_pages_are_left_and_right_whichever_comes_first(self):
        right = [[0.55, 0.1], [0.95, 0.1], [0.95, 0.9], [0.55, 0.9]]
        left = [[0.05, 0.1], [0.45, 0.1], [0.45, 0.9], [0.05, 0.9]]
        cells = pockets.frame_cells({"pages": [{"corners": right, "rows": 1, "cols": 1},
                                               {"corners": left, "rows": 1, "cols": 1}]})
        self.assertEqual(cells, {"L-r1c1": [0.05, 0.1, 0.45, 0.9], "R-r1c1": [0.55, 0.1, 0.95, 0.9]})

    def test_a_row_mostly_off_the_photo_is_left_out(self):
        cut = [[0.1, -0.45], [0.9, -0.45], [0.9, 0.9], [0.1, 0.9]]  # top row: 0.45 above the photo, 0.0 on it
        cells = pockets.frame_cells({"pages": [{"corners": cut, "rows": 3, "cols": 1}]})
        self.assertEqual(sorted(cells), ["r2c1", "r3c1"])


class EditorGridTest(unittest.TestCase):
    def test_a_grid_is_checked_and_tidied(self):
        g = review.check_frame({"pages": [{"corners": [[0.123456, 0.1], [0.9, 0.1], [0.9, 0.9], [-2, 0.9]],
                                           "rows": "3", "cols": 3}]})
        self.assertEqual(g["pages"][0]["corners"][0], [0.1235, 0.1])
        self.assertEqual(g["pages"][0]["corners"][3], [-0.5, 0.9])  # half the photo beyond its edge at most
        self.assertEqual(g["pages"][0]["rows"], 3)

    def test_bad_grids_are_refused_with_a_reason(self):
        page = {"corners": SQUARE, "rows": 3, "cols": 3}
        for frame, says in (({"pages": []}, "one page or two"), ({"pages": [page] * 3}, "one page or two"),
                            ({"pages": [{**page, "rows": 4}]}, "1 to 3 rows"),
                            ({"pages": [{**page, "corners": SQUARE[:3]}]}, "four corners"),
                            ({"pages": [{"corners": SQUARE}]}, "rows and columns"),
                            ({"pages": [{**page, "corners": [[0.5, 0.5], [0.52, 0.5], [0.52, 0.52], [0.5, 0.52]]}]},
                             "too small")):
            with self.assertRaises(ValueError) as e:
                review.check_frame(frame)
            self.assertIn(says, str(e.exception))

    def test_the_editor_starts_from_the_pockets_boxes(self):
        ps = [{"pos": "r1c1", "box": [0.1, 0.12, 0.4, 0.5]}, {"pos": "r2c3", "box": [0.6, 0.5, 0.95, 0.9]},
              {"pos": "r1c2", "box": None}]
        self.assertEqual(review.frame_of(ps), {"pages": [{"corners": [[0.1, 0.12], [0.95, 0.12], [0.95, 0.9],
                                                                       [0.1, 0.9]], "rows": 2, "cols": 3}]})
        self.assertIsNone(review.frame_of([{"pos": "r1c1", "box": None}]))


@unittest.skipUnless(shutil.which("node"), "needs node")
class PageCopyTest(unittest.TestCase):
    """The collection page (collection.js) draws the grid with its own copy of page_map: the two must put every line
    in the same place."""

    def test_the_page_draws_the_grid_where_the_server_cuts_it(self):
        code = (support.CAT / "site" / "collection.js").read_text()
        start = code.index("function pageMap(corners)")
        end = code.index("\n}\n", start) + 2
        shapes = [SQUARE, TILTED, [[0.3, 0.2], [0.7, 0.25], [0.9, 0.85], [0.05, 0.8]],
                  [[0.1, 0.1], [0.9, 0.9], [0.9, 0.1], [0.1, 0.9]]]
        points = [(u / 3, v / 3) for u in range(4) for v in range(4)]
        js = code[start:end] + f"\nconsole.log(JSON.stringify({json.dumps(shapes)}.map((c) => " \
            f"{json.dumps(points)}.map(([u, v]) => pageMap(c)(u, v)))));"
        page = json.loads(subprocess.run(["node", "-e", js], capture_output=True, text=True, check=True).stdout)
        for corners, got in zip(shapes, page):
            at = pockets.page_map(corners)
            for (u, v), p in zip(points, got):
                self.assertTrue(close(at(u, v), p, 9), (corners, u, v, p))


if __name__ == "__main__":
    unittest.main()
