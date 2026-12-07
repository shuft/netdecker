"""The AI settings and a batch's hints: checked, saved (the API key kept only for its own address), and turned into
the prompt; and what a reply's JSON is."""
import tempfile, unittest
from pathlib import Path

import support
import db, ocr
from web import ai


class SettingsTest(unittest.TestCase):
    def test_settings_are_checked_with_a_reason(self):
        good = ocr.settings_from({"base_url": "http://ai.test:8080/v1/", "efforts": "a, b, c", "parallel": "3"})
        self.assertEqual((good["base_url"], good["efforts"], good["parallel"]), ("http://ai.test:8080/v1",
                                                                              ["a", "b", "c"], 3))
        for bad, says in (({"base_url": "ai.test"}, "Address"), ({"efforts": "low,high"}, "exactly three"),
                          ({"parallel": "lots"}, "whole number"), ({"parallel": "99"}, "from 1 to 16"),
                          ({"extra": "[1]"}, "braces"), ({"extra": "{"}, "isn't valid JSON"),
                          ({"thinking_style": "loud"}, "Thinking"), ({"crops": "maybe"}, "on or off")):
            with self.assertRaises(ValueError) as e:
                ocr.settings_from(bad)
            self.assertIn(says, str(e.exception), bad)

    def test_the_saved_key_stays_with_its_address(self):
        saved = {"base_url": "http://a.test/v1", "api_key": "k"}
        merged = lambda body: ai.merged_settings(saved, body)[0]  # noqa: E731
        self.assertEqual(merged({})["api_key"], "k")
        self.assertEqual(merged({"settings": {"base_url": "http://a.test/v1/"}})["api_key"], "k")  # same address
        self.assertNotIn("api_key", merged({"settings": {"base_url": "http://b.test/v1"}}))
        self.assertEqual(merged({"settings": {"base_url": "http://b.test/v1"}, "api_key": "new"})["api_key"], "new")
        self.assertNotIn("api_key", merged({"clear_api_key": True}))
        self.assertEqual(merged({"settings": {"api_key": "x"}})["api_key"], "k")  # only through api_key itself

    def test_only_what_differs_from_the_defaults_is_saved_and_the_key_never_logged(self):
        con = db.connect(Path(tempfile.mkdtemp(dir=support.TMP)) / "t.db")
        with con:
            out = ai.write_settings(con, {"settings": {"parallel": "3", "model": ocr.DEFAULTS["model"]},
                                          "api_key": "secret"})
        self.assertEqual(out, {"changed": True, "key_removed": False})
        self.assertEqual(ai.saved_settings(con), {"parallel": "3", "api_key": "secret"})
        self.assertNotIn("secret", con.execute("SELECT detail FROM changes").fetchone()[0])
        with con:
            self.assertEqual(ai.write_settings(con, {"settings": {"parallel": "3"}})["changed"], False)

    def test_an_empty_or_huge_prompt_is_refused(self):
        for prompt in ("  \n", "x" * 20001):
            with self.assertRaises(ValueError):
                ai.merged_settings({}, {"prompt": prompt})


class HintsTest(unittest.TestCase):
    def test_hints_are_checked_and_tidied(self):
        sets = [c for c, _ in ai.packs_in_order()]
        got = ai.check_hints("corp", {"factions": ["nbn", "jinteki"], "sets": sets[::-1][:2], "note": "  two\n words ",
                                      "narrow": True, "colour": ""})
        self.assertEqual(got["factions"], ["jinteki", "nbn"])  # in the pickers' order
        self.assertEqual(got["sets"], [c for c in sets if c in sets[::-1][:2]])
        self.assertEqual((got["note"], got["narrow"]), ("two words", True))
        self.assertNotIn("colour", got)  # empty: left out

    def test_bad_hints_are_refused_with_a_reason(self):
        for side, hints, says in (("both", {}, "side must be"), ("corp", [], "an object"),
                                  ("corp", {"Bad-Name": "x"}, "lowercase"), ("corp", {"factions": ["shaper"]}, "not a corp"),
                                  ("", {"sets": ["nope"]}, "unknown"), ("", {"note": "x" * 501}, "500 characters"),
                                  ("", {"narrow": "yes"}, "true or false"), ("", {"note": 5}, "text")):
            with self.assertRaises(ValueError) as e:
                ai.check_hints(side, hints)
            self.assertIn(says, str(e.exception), hints)


class PromptTest(unittest.TestCase):
    def test_a_line_with_an_empty_token_is_left_out(self):
        template = "Read the cards.\n\nThey are {side} cards.\nFrom {factions}.\nNote: {note}\n\nThanks."
        text = ocr.render(template, ocr.hint_values("corp", {"factions": ["jinteki"]}, {}))
        self.assertTrue(text.startswith("Read the cards.\n\nThey are Corp cards.\nFrom Jinteki.\n\nThanks.\n\n"))
        self.assertTrue(text.endswith(ocr.reply_format().strip("\n")))
        plain = ocr.render(template, ocr.hint_values("", {}, {}))
        self.assertTrue(plain.startswith("Read the cards.\n\nThanks.\n\n"))

    def test_tokens_in_order_of_first_use(self):
        self.assertEqual(ocr.tokens("{b} {a} {b} {Not_a_token} {c_d}"), ["b", "a", "c_d"])

    def test_sets_are_named(self):
        v = ocr.hint_values("runner", {"sets": ["core", "sc19"]}, dict(ai.packs_in_order()))
        self.assertEqual((v["side"], v["sets"]), ("Runner", "Core Set, System Core 2019"))

    def test_the_json_in_a_reply(self):
        self.assertEqual(ocr.reply_json('<think>{"no": 1}</think> Here: {"slots": []} done'), {"slots": []})
        self.assertIsNone(ocr.reply_json("no JSON here"))
        self.assertIsNone(ocr.reply_json('{"slots": [}'))
        self.assertIsNone(ocr.reply_json("[1, 2]"))


if __name__ == "__main__":
    unittest.main()
