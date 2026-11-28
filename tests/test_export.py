"""Export tests."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from tgmonitor import db
from tgmonitor.export import export


class ExportTests(unittest.TestCase):
    def test_export_files(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            connection = db.connect(root / "db.sqlite3")
            db.upsert_channel(connection, "ent", 100, "alpha_demo", "Demo", "channel")
            db.insert_message(connection, {
                "entity_id": "ent", "tg_id": 100, "message_id": 7,
                "posted_at": "2026-11-29T10:00:00Z", "text": "account rent",
                "media_json": None, "forward_json": None,
                "media_sha256": "a" * 64, "media_path": "local/media/ent/7.jpg",
            })
            db.add_alert(connection, "ent", 7, "rule", {"match": "account rent"},
                         rule_id="account-rent", severity="high")
            connection.close()

            manifest = export(root / "db.sqlite3", root / "out")
            self.assertEqual(manifest["posts"], 1)
            self.assertEqual(manifest["alerts"], 1)
            self.assertEqual(manifest["media"], 1)

            posts = [json.loads(line) for line in (root / "out" / "posts.jsonl").read_text(encoding="utf-8").splitlines()]
            self.assertEqual(posts[0]["id"], "tg:100:7")
            self.assertEqual(posts[0]["sourceLabel"], "Demo")
            self.assertEqual(posts[0]["media"][0]["sha256"], "a" * 64)

            alerts = [json.loads(line) for line in (root / "out" / "alerts.jsonl").read_text(encoding="utf-8").splitlines()]
            self.assertEqual(alerts[0]["ruleId"], "account-rent")

    def test_export_is_deterministic(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            connection = db.connect(root / "db.sqlite3")
            db.upsert_channel(connection, "ent", 100, "alpha_demo", "Demo", "channel")
            db.insert_message(connection, {
                "entity_id": "ent", "tg_id": 100, "message_id": 1,
                "posted_at": "2026-11-29T10:00:00Z", "text": "one",
                "media_json": None, "forward_json": None,
            })
            connection.close()
            export(root / "db.sqlite3", root / "a")
            export(root / "db.sqlite3", root / "b")
            self.assertEqual(
                (root / "a" / "posts.jsonl").read_text(encoding="utf-8"),
                (root / "b" / "posts.jsonl").read_text(encoding="utf-8"),
            )


if __name__ == "__main__":
    unittest.main()
