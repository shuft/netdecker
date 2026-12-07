"""Where the data is: each place moved by its environment variable, else the repository's own layout."""
import json, os, subprocess, sys, tempfile, unittest
from pathlib import Path

import support

SHOW = "import json, paths; print(json.dumps({k: str(getattr(paths, k)) for k in ('DB', 'PHOTOS', 'RUNS', 'NRDB', " \
       "'IMAGES', 'DECKLISTS')}))"


def run(env, code=SHOW):
    """paths.py's answer in a process of its own, with only these NETDECKER_* variables (and no saved places unless
    NETDECKER_CONFIG names a file)."""
    clean = {k: v for k, v in os.environ.items() if not k.startswith("NETDECKER_")}
    none = str(Path(tempfile.mkdtemp(dir=support.TMP)) / "none.json")
    return subprocess.run([sys.executable, "-I", "-c", f"import sys; sys.path.insert(0, {str(support.CAT)!r}); {code}"],
                          env={**clean, "NETDECKER_CONFIG": none, **env}, capture_output=True, text=True)


def places(env):
    r = run(env)
    if r.returncode:
        raise AssertionError(r.stderr)
    return json.loads(r.stdout)


def config(places):
    f = Path(tempfile.mkdtemp(dir=support.TMP)) / "netdecker.json"
    f.write_text(json.dumps(places))
    return str(f)


class PathsTest(unittest.TestCase):
    def test_the_defaults_are_the_repository_layout(self):
        p = places({})
        self.assertEqual(p["DB"], str(support.CAT / "netdecker.db"))
        self.assertEqual(p["PHOTOS"], str(support.ROOT / "Photos"))
        self.assertEqual(p["IMAGES"], str(support.CAT / "site" / "img"))

    def test_each_place_moves_with_its_variable(self):
        p = places({"NETDECKER_DB": "/d/x.db", "NETDECKER_PHOTOS": "/p", "NETDECKER_RUNS": "/r",
                    "NETDECKER_NRDB": "/n", "NETDECKER_IMAGES": "/i", })
        self.assertEqual(p, {"DB": "/d/x.db", "PHOTOS": "/p", "RUNS": "/r", "NRDB": "/n", "IMAGES": "/i",
                             "DECKLISTS": "/n/decklists"})

    def test_a_blank_variable_is_the_default(self):
        self.assertEqual(places({"NETDECKER_RUNS": "  "})["RUNS"], str(support.CAT / "runs"))

    def test_places_saved_on_the_settings_page_come_after_the_variables(self):
        f = config({"places": {"runs": "/saved/runs", "images": "~/pics", "nonsense": "/x"}, "other": 1})
        p = places({"NETDECKER_CONFIG": f, "NETDECKER_IMAGES": "/from/env"})
        self.assertEqual((p["RUNS"], p["IMAGES"], p["NRDB"]), ("/saved/runs", "/from/env", str(support.CAT / "nrdb")))
        self.assertEqual(places({"NETDECKER_CONFIG": f})["IMAGES"], str(Path("~/pics").expanduser()))

    def test_a_broken_file_stops_with_a_message(self):
        f = config({})
        Path(f).write_text("{not json")
        r = run({"NETDECKER_CONFIG": f})
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("isn't valid JSON", r.stderr)

    def test_the_shell_scripts_get_the_same_places(self):
        f = config({"places": {"photos": "/saved/my photos"}})
        r = subprocess.run(["bash", "-c", f'eval "$("{sys.executable}" -I "{support.CAT}/paths.py")"; '
                            'printf "%s|%s" "$NETDECKER_PHOTOS" "$NETDECKER_RUNS"'],
                           env={**{k: v for k, v in os.environ.items() if not k.startswith("NETDECKER_")},
                                "NETDECKER_CONFIG": f, "NETDECKER_RUNS": "/env/runs"},
                           capture_output=True, text=True, check=True)
        self.assertEqual(r.stdout, "/saved/my photos|/env/runs")


if __name__ == "__main__":
    unittest.main()
