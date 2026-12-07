#!/usr/bin/env bash
# Check the code before a commit or a deploy (deploy.sh runs it first):
#   the Python parses, and has no unused or undefined names (pyflakes, when installed);
#   the shell scripts parse (bash -n); the pages' scripts parse (node --check, when installed);
#   the tests pass (tests/: stdlib unittest, on a throwaway copy of the test card data: nothing of yours is touched).
# Usage: ./check.sh
#   PYTHON=<a python with Pillow> ./check.sh also runs the end-to-end test (a batch read through the real pipeline);
#   without Pillow that test is skipped, and says so.
set -uo pipefail
cd "$(dirname "$0")"
PY=${PYTHON:-python3}
failed=()

echo "== Python"
"$PY" -I - catalogue/*.py catalogue/web/*.py tests/*.py tests/fixtures/*.py <<'EOF' || failed+=("python syntax")
import ast, sys
bad = 0
for f in sys.argv[1:]:
    try:
        ast.parse(open(f).read(), f)
    except SyntaxError as e:
        print(f"{f}:{e.lineno}: {e.msg}"); bad += 1
sys.exit(bad)
EOF
FLAKES=""
for p in "$PY" python3; do "$p" -m pyflakes --version >/dev/null 2>&1 && { FLAKES=$p; break; }; done
if [ -n "$FLAKES" ]; then
  "$FLAKES" -m pyflakes catalogue/*.py catalogue/web/*.py tests/*.py tests/fixtures/*.py || failed+=("pyflakes")
else
  echo "  (pyflakes isn't installed: skipped; pip install pyflakes to have it)"
fi

echo "== shell scripts"
for f in catalogue/*.sh docker/*.sh deploy.sh check.sh; do bash -n "$f" || failed+=("$f"); done

echo "== the pages' scripts"
if command -v node >/dev/null; then
  tmp=$(mktemp -d); trap 'rm -rf "$tmp"' EXIT
  "$PY" -I - "$tmp" catalogue/site/*.html <<'EOF'
import re, sys
from pathlib import Path
out = Path(sys.argv[1])
for page in map(Path, sys.argv[2:]):   # a page's scripts share one global scope: a name declared twice fails here
    scripts = [(page.parent / src).read_text() if src else inline   # not api/decks.js: data the server makes
               for src, inline in re.findall(r"<script(?:[^>]*\bsrc=\"([^\"]+)\")?[^>]*>(.*?)</script>", page.read_text(), re.S)
               if not src.startswith("api/")]
    (out / (page.stem + ".js")).write_text("\n;\n".join(scripts))
EOF
  for f in "$tmp"/*.js; do node --check "$f" || failed+=("$(basename "$f" .js).html script"); done
else
  echo "  (node isn't installed: skipped)"
fi

echo "== tests"
out=$("$PY" -m unittest discover -s tests 2>&1); status=$?
if [ $status -eq 0 ]; then
  echo "$out" | tail -3 | sed 's/^/  /'
else
  echo "$out" | grep -v '^\.*$'; failed+=("tests")
fi
if ! "$PY" -I -c "import PIL" 2>/dev/null; then  # as the pipeline runs: isolated
  echo "  (no Pillow for $PY: the end-to-end test was skipped; set PYTHON to a python with Pillow to run it)"
fi

if [ ${#failed[@]} -gt 0 ]; then
  echo "FAILED: ${failed[*]}"; exit 1
fi
echo "all checks passed"
