"""SQLite import and idempotency tests."""

from __future__ import annotations

import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

from tgmonitor import db


def record(**overrides) -> dict:
    value = {
        "ack_no": "SYN-001",
        "raw_handle": "t.me/alpha_demo",
        "platform": "telegram",
        "canonical": "t.me/alpha_demo",
        "entity_type": "channel",
        "role": "suspect",
        "risk_score": 72.0,
        "score_version": "risk/1",
        "scored_at": "2026-11-29T10:00:00Z",
        "risk_band": "review_only",
        "gate_status": "monitor_candidate",
        "gate_reason": "score_at_or_above_monitor",
    }
    value.update(overrides)
    return value


class DbTests(unittest.TestCase):
    def test_import_and_counts(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            connection = db.connect(Path(directory) / "db.sqlite3")
            db.import_candidates(connection, [record()])
            self.assertEqual(db.counts(connection)["candidates"], 1)
            self.assertEqual(len(db.pending_resolution(connection)), 1)
            self.assertEqual(db.pending_resolution(connection)[0]["canonical"], "t.me/alpha_demo")
            connection.close()

    def test_reimport_updates_without_duplicate(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            connection = db.connect(Path(directory) / "db.sqlite3")
            db.import_candidates(connection, [record()])
            db.import_candidates(connection, [record(gate_status="review", gate_reason="score_in_review_band")])
            self.assertEqual(db.counts(connection)["candidates"], 1)
            row = connection.execute("SELECT gate_status FROM candidates").fetchone()
            self.assertEqual(row["gate_status"], "review")
            connection.close()

    def test_message_insert_and_version(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            connection = db.connect(Path(directory) / "db.sqlite3")
            base = {
                "entity_id": "ent", "tg_id": 1, "message_id": 10,
                "posted_at": "2026-11-29T10:00:00Z", "text": "hello",
                "media_json": None, "forward_json": None,
            }
            self.assertEqual(db.insert_message(connection, base), "inserted")
            self.assertEqual(db.insert_message(connection, base), "skipped")
            changed = dict(base, text="hello edited")
            self.assertEqual(db.insert_message(connection, changed), "updated")
            self.assertEqual(connection.execute("SELECT COUNT(*) FROM posts").fetchone()[0], 1)
            self.assertEqual(connection.execute("SELECT COUNT(*) FROM post_versions").fetchone()[0], 2)
            connection.close()


if __name__ == "__main__":
    unittest.main()
