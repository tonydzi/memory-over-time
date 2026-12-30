"""CLI language checks using only temporary, synthetic fact logs."""
import contextlib
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
import uuid
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "tools"), str(ROOT / "code")]
import fact_history as fh  # noqa: E402
import fact_history_cli as cli  # noqa: E402


class FactHistoryCLI(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.root = self.tmp / "log"
        # Never resolve a real vault or write the user's usage log.
        for target, value in (("default_root", None), ("_count", None)):
            p = patch.object(fh, target, return_value=value)
            p.start()
            self.addCleanup(p.stop)
        self.store = fh.Store(self.root)
        self.store.assert_fact("sample", "place", "alpha", "2020-01-01", "first", source="fixture")
        self.store.assert_fact("sample", "place", "beta", "2020-02-01", "second")
        wrong, _ = self.store.assert_fact("sample", "place", "wrong", "2020-03-01", "typo")
        self.store.retract(wrong["id"], "correction")
        self.store.assert_fact("sample", "reservation", "room", "2020-01-01", "booking", until="2020-01-02")

    def cli(self, *args, lang=None, json_mode=False, root=True, entry=cli.main):
        argv = ["--root", str(self.root)] if root else []
        if json_mode:
            argv.append("--json")
        if lang is not None:
            argv.extend(["--lang", lang])
        stdout, stderr = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            rc = entry(argv + list(args))
        return rc, stdout.getvalue(), stderr.getvalue()

    def test_default_stays_russian_and_english_history_is_readable(self):
        args = ("history", "sample", "place")
        default = self.cli(*args)
        self.assertEqual(default, self.cli(*args, lang="ru"))
        self.assertEqual(default, self.cli(*args, entry=fh.main))
        self.assertEqual(default[0], 0)
        for label in ("история sample.place: 3 версий", "почему: first", "источник: fixture",
                      "записал:", "закрыт фактом", "ОТОЗВАН", "сейчас"):
            self.assertIn(label, default[1])
        english = self.cli(*args, lang="en")
        self.assertEqual(english[0], 0)
        for label in ("history sample.place: 3 versions", "reason: first", "source: fixture",
                      "recorded by:", "closed by fact", "RETRACTED", "now"):
            self.assertIn(label, english[1])
        self.assertIn("ended without replacement", self.cli("history", "sample", "reservation", lang="en")[1])
        self.assertIn("place: ", self.cli("now", "sample", lang="en")[1])
        self.assertIn("alpha", self.cli("asof", "sample", "place", "2020-01-15", lang="en")[1])
        self.assertIn("no live fact on this date", self.cli("now", "missing", lang="en")[1])
        self.assertIn("нет живого факта", self.cli("now", "missing")[1])

    def test_read_json_and_corrupt_line_diagnostics_are_identical(self):
        (self.root / "broken.jsonl").write_text("not json\n", encoding="utf-8")
        for args in (("history", "sample", "place"), ("now", "sample"),
                     ("asof", "sample", "place", "2020-01-15"), ("subjects",)):
            with self.subTest(args=args):
                default = self.cli(*args, json_mode=True)
                self.assertEqual(default, self.cli(*args, lang="en", json_mode=True))
                self.assertEqual(default, self.cli(*args, json_mode=True, entry=fh.main))
                self.assertEqual(default[0], 0)
                self.assertIsNotNone(json.loads(default[1]))
        self.assertIn("cannot read 1 of", self.cli("subjects", lang="en")[2])

    def test_write_json_is_identical(self):
        args = ("assert", "sample", "field", "value", "--valid-at", "2020-01-01", "--reason", "fixture")
        results = []
        for index, (lang, entry) in enumerate(((None, cli.main), ("en", cli.main), (None, fh.main))):
            self.root = self.tmp / str(index)
            fixed = uuid.UUID("00000000-0000-0000-0000-000000000001")
            with patch.object(fh.uuid, "uuid4", return_value=fixed), patch.object(fh, "_now", return_value="2020-02-01T00:00:00+00:00"):
                assertion = self.cli(*args, lang=lang, json_mode=True, entry=entry)
                fact_id = json.loads(assertion[1])["fact"]["id"]
                retraction = self.cli("retract", fact_id, "--reason", "fixture", lang=lang, json_mode=True, entry=entry)
            self.assertEqual(assertion[0], 0)
            self.assertEqual(retraction[0], 0)
            results.append((assertion, retraction, next(self.root.glob("*.jsonl")).read_bytes()))
        self.assertEqual(results[0], results[1])
        self.assertEqual(results[0], results[2])

    def test_script_entry_point_keeps_payload_unchanged(self):
        # A fresh process exercises the same public entry point as the README.
        home = self.tmp / "home"
        home.mkdir()
        env = {key: value for key, value in os.environ.items() if key != "OBSIDIAN_VAULT"}
        env.update(HOME=str(home), USERPROFILE=str(home))
        args = ["--root", str(self.root), "--lang", "en", "history", "sample", "place"]
        result = subprocess.run(
            [sys.executable, str(ROOT / "tools" / "fact_history_cli.py"), *args],
            capture_output=True, text=True, encoding="utf-8", env=env, check=True,
        )
        self.assertIn("history sample.place: 3 versions", result.stdout)
        self.assertIn("alpha", result.stdout)
        self.assertEqual(result.stderr, "")

    def test_english_write_messages_and_errors(self):
        args = ("assert", "sample", "place", "gamma", "--reason", "fixture")
        rc, out, _ = self.cli(*args, "--valid-at", "2020-04-01", lang="en")
        self.assertEqual(rc, 0)
        self.assertIn("recorded ", out)
        self.assertIn("closed previous fact", out)
        self.assertIn("historical fact: valid until", self.cli(*args, "--valid-at", "2020-01-15", lang="en")[1])
        self.assertIn("known end: valid until", self.cli("assert", "sample", "lease", "room", "--reason", "fixture",
                      "--valid-at", "2020-01-01", "--until", "2020-01-02", lang="en")[1])
        fact_id = out.split()[1].rstrip(":")
        self.assertEqual(self.cli("retract", fact_id, "--reason", "fixture", lang="en"), (0, "retracted\n", ""))
        self.assertEqual(self.cli("retract", "missing", "--reason", "fixture", lang="en"), (1, "fact missing not found\n", ""))
        self.assertIn("vault not found", self.cli("subjects", lang="en", root=False)[2])
        self.assertIn("is not ISO", self.cli("asof", "sample", "place", "not-a-date", lang="en")[2])
        self.assertIn("не ISO", self.cli("asof", "sample", "place", "not-a-date")[2])


if __name__ == "__main__":
    unittest.main()
