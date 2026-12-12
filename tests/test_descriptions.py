"""A deck's description in the Decks page's drawer (decks.js descHTML), run in node: NetrunnerDB's HTML built again from
a few elements, so formatting shows and nothing else does. Node has no DOMParser: a small one stands in for the
browser's, enough for these well-formed snippets."""
import json, shutil, subprocess, unittest

import support

PARSER = r"""
const VOID = new Set(["br", "hr", "img", "input", "meta", "link", "wbr"]), RAW = new Set(["script", "style", "textarea", "title"]);
const decode = (s) => s.replace(/&(amp|lt|gt|quot|#39);/g, (m, e) => ({ amp: "&", lt: "<", gt: ">", quot: '"', "#39": "'" }[e]));
const el = (name, attrs) => ({ nodeType: 1, nodeName: name.toUpperCase(), childNodes: [], getAttribute: (k) => attrs[k] ?? null });
const text = (s) => ({ nodeType: 3, nodeValue: s });
globalThis.DOMParser = class {
  parseFromString(src) {
    const body = el("body", {}), open = [body];
    const re = /<!--[\s\S]*?-->|<\/([a-zA-Z][\w-]*)\s*>|<([a-zA-Z][\w-]*)((?:\s+[^\s=>\/]+(?:\s*=\s*(?:"[^"]*"|'[^']*'|[^\s>]+))?)*)\s*\/?>|[^<]+|</g;
    let m;
    while ((m = re.exec(src))) {
      const top = open[open.length - 1];
      if (m[0].startsWith("<!--")) top.childNodes.push({ nodeType: 8 });
      else if (m[1]) { const i = open.map((n) => n.nodeName).lastIndexOf(m[1].toUpperCase()); if (i > 0) open.length = i; }
      else if (m[2]) {
        const name = m[2].toLowerCase(), attrs = {};
        for (const a of (m[3] || "").matchAll(/([^\s=>\/]+)(?:\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s>]+)))?/g))
          attrs[a[1].toLowerCase()] = decode(a[2] ?? a[3] ?? a[4] ?? "");
        const n = el(name, attrs);
        top.childNodes.push(n);
        if (RAW.has(name)) {
          const end = src.toLowerCase().indexOf(`</${name}`, re.lastIndex), stop = end < 0 ? src.length : end;
          n.childNodes.push(text(src.slice(re.lastIndex, stop)));
          re.lastIndex = end < 0 ? src.length : src.indexOf(">", end) + 1;
        } else if (!VOID.has(name)) open.push(n);
      } else top.childNodes.push(text(decode(m[0])));
    }
    return { body };
  }
};
"""


@unittest.skipUnless(shutil.which("node"), "node isn't installed")
class DescriptionTest(unittest.TestCase):
    def render(self, *descs):
        src = (support.CAT / "site" / "decks.js").read_text()
        harness = PARSER + """
const src = %s;
const grab = (re) => { const m = src.match(re); if (!m) throw new Error("not found: " + re); return m[0]; };
const esc = (s) => String(s).replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
for (const re of [/const FACTION_NAMES = {[\\s\\S]+?};/, /const SYMBOLS = {[\\s\\S]+?};/, /const symbolText = [^\\n]+/,
                  /const DESC_KEEP = [^\\n]+/, /const DESC_HEAD = [^\\n]+/, /const DESC_DROP = [^\\n]+/,
                  /const DESC_LINE = [^;]+;/, /const DESC_ENDS = [^\\n]+/])
  eval(grab(re).replace(/^const /, "var "));
eval(grab(/function descIcon\\([\\s\\S]+?\\n}\\n/));
eval(grab(/function descLink\\([\\s\\S]+?\\n}\\n/));
eval(grab(/function descNodes\\([\\s\\S]+?\\n}\\n/));
eval(grab(/function descHTML\\([\\s\\S]+?\\n}\\n/));
console.log(JSON.stringify(%s.map(descHTML)));
""" % (json.dumps(src), json.dumps(descs))
        r = subprocess.run(["node", "-e", harness], capture_output=True, text=True, timeout=30)
        self.assertEqual(r.returncode, 0, r.stderr)
        out = json.loads(r.stdout)
        return out[0] if len(descs) == 1 else out

    def test_formatting_kept(self):
        self.assertEqual(self.render(
            "<h1>Plan</h1><h3>Early</h3><h6>Note</h6><p><strong>Rush</strong>, <em>then</em> <b>score</b> <i>out</i>"
            "<br>next</p><ul><li>one</li></ul><ol><li>two</li></ol><blockquote><p>quote</p></blockquote>"
            "<pre><code>a  b</code></pre><hr><p>R&amp;D &lt;3</p>"),
            "<h4>Plan</h4><h4>Early</h4><h5>Note</h5><p><strong>Rush</strong>, <em>then</em> <b>score</b> <i>out</i>"
            "<br>next</p><ul><li>one</li></ul><ol><li>two</li></ol><blockquote><p>quote</p></blockquote>"
            "<pre><code>a  b</code></pre><hr><p>R&amp;D &lt;3</p>")

    def test_script_and_style_removed(self):
        self.assertEqual(self.render('<p>Hi</p><script>alert("<p>x</p>")</script><style>p { color: red }</style>'
                                     '<iframe src="https://example.org">frame</iframe>'), "<p>Hi</p>")

    def test_other_elements_give_their_text(self):
        """A table's cells a space apart, a line break after a row or block; none after one that ends a line."""
        self.assertEqual(self.render('<center><span class="big">Big</span> <u>deck</u></center><img src="x.png" alt="x">'
                                     '<form><button>go</button></form><table><tr><th>Card</th><th>Copies</th></tr>'
                                     '<tr><td>Hedge Fund</td><td>3</td></tr></table><div><p>Para</p></div><div></div>'
                                     '<div>a<div>b</div></div>'),
                         "Big deck<br>go<br>Card Copies<br>Hedge Fund 3<br><p>Para</p>a<br>b<br>")

    def test_game_symbols(self):
        """As the card text shows them; a class not known gives nothing."""
        self.assertEqual(self.render('<p>Gain 3<span class="icon icon-credit"></span>, <span class="icon icon-click">'
                                     '</span><span class="icon icon-click"></span>: <span class="icon icon-subroutine">'
                                     '</span> End the run. <span class="icon icon-anarch"></span> '
                                     '<span class="icon icon-bogus"></span><span class="icon-credit2"></span></p>'),
                         "<p>Gain 3¢, ⏱⏱: ↳ End the run. Anarch </p>")

    def test_attributes_and_event_handlers_dropped(self):
        out = self.render('<p onclick="steal()" class="x" style="color: red">A <strong onmouseover="steal()">B</strong></p>'
                          '<img src="x" onerror="steal()"><a href="/en/card/30005" onclick="steal()" title="t">Buzzsaw</a>')
        self.assertEqual(out, '<p>A <strong>B</strong></p><a href="https://netrunnerdb.com/en/card/30005" target="_blank" '
                              'rel="noopener noreferrer">Buzzsaw</a>')

    def test_javascript_and_other_links_dropped(self):
        self.assertEqual(self.render('<a href="javascript:alert(1)">one</a> <a href=" JaVaScRiPt:alert(1)">two</a> '
                                     '<a href="java\tscript:alert(1)">three</a> <a href="data:text/html,x">four</a> '
                                     '<a href="mailto:x@example.org">five</a> <a>six</a> <a href="">seven</a>'),
                         "one two three four five six seven")

    def test_links_made_whole(self):
        link = '<a href="%s" target="_blank" rel="noopener noreferrer">x</a>'
        self.assertEqual(self.render(*[f'<a href="{h}">x</a>' for h in (
            "/en/card/30005", "en/card/36061", "33021", "https://example.org/a?b=1&amp;c=2", "http://example.org/",
            "//example.org/x")]), [link % h for h in (
            "https://netrunnerdb.com/en/card/30005", "https://netrunnerdb.com/en/card/36061",
            "https://netrunnerdb.com/en/card/33021", "https://example.org/a?b=1&amp;c=2", "http://example.org/",
            "https://example.org/x")])

    def test_cut_in_half_at_the_end(self):
        """The server keeps the first 2000 characters: a tag or entity cut there leaves nothing behind."""
        self.assertEqual(self.render('<p>Run <a href="/en/card/30005">Buzzsaw</a> and <a href="/en/ca',
                                     "<p>Fast &amp; loose</p><p>Then </str", "<p>Score 3 &l", "<p>Done <!-- a note"),
                         ['<p>Run <a href="https://netrunnerdb.com/en/card/30005" target="_blank" '
                          'rel="noopener noreferrer">Buzzsaw</a> and </p>', "<p>Fast &amp; loose</p><p>Then </p>",
                          "<p>Score 3 </p>", "<p>Done </p>"])


if __name__ == "__main__":
    unittest.main()
