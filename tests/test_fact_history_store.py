"""Regression tests for fact ordering and JSONL record boundaries."""

import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch
from uuid import UUID

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "code"))
import fact_history as fh  # noqa: E402


class FactHistoryStore(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.store = fh.Store(Path(tmp.name))

    def test_same_second_writes_follow_recording_order(self):
        first = datetime(2026, 1, 1, microsecond=100, tzinfo=timezone.utc)
        second = first.replace(microsecond=200)
        # Force reverse ID order and a repeated clock tick without sleeping.
        ids = [UUID(int=n << 124) for n in (3, 2, 1)]
        with patch.object(fh, "datetime", wraps=datetime) as clock, \
                patch.object(fh.uuid, "uuid4", side_effect=ids):
            clock.now.side_effect = [first, second, second]
            for value in ("a", "b", "c"):
                self.store.assert_fact("sample", "place", value, "2025-01-01", "test")

        chain = self.store.chain("sample", "place")
        self.assertEqual([f["value"] for f in chain], ["a", "b", "c"])
        self.assertEqual([f["closed_by"] for f in chain], [chain[1]["id"], chain[2]["id"], None])
        known = self.store.chain("sample", "place", known_at=first)
        self.assertEqual([f["value"] for f in known], ["a"])

    def test_old_second_resolution_ties_keep_the_id_order(self):
        for key in ("z", "a"):
            self.store._append({
                "kind": "fact", "id": key, "subject": "sample", "attribute": "place",
                "value": key, "valid_at": "2025-01-01", "recorded_at": "2026-01-01T00:00:00+00:00",
            })
        chain = self.store.chain("sample", "place")
        self.assertEqual([f["id"] for f in chain], ["a", "z"])
        self.assertEqual(chain[0]["closed_by"], "z")

    def test_unicode_separator_stays_in_the_value(self):
        value = "left\u2028right"
        self.store.assert_fact("sample", "place", value, "2025-01-01", "test")
        self.assertEqual(self.store.rows()[0]["value"], value)
        self.assertEqual((self.store.lines, self.store.bad), (1, 0))

    def test_non_objects_are_counted_and_reading_continues(self):
        path = self.store.root / "sample.jsonl"
        path.write_bytes(b'null\r\n[]\r\n42\r\n"str"\r\n\r\n')
        self.store.assert_fact("sample", "place", "kept", "2025-01-01", "test")
        self.assertEqual([f["value"] for f in self.store.facts().values()], ["kept"])
        self.assertEqual((self.store.lines, self.store.bad), (5, 4))
