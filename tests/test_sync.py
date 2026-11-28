"""M1 resolution and backfill tests with a fake Telethon client."""

from __future__ import annotations

import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

from tgmonitor import db, sync


class FakeEntity:
    def __init__(self, title=None, username=None, broadcast=False):
        self.id = 100
        self.title = title
        self.username = username
        self.broadcast = broadcast
        self.participants_count = 42


class FakeMessage:
    def __init__(self, message_id: int, text: str, media=None, file=None):
        self.id = message_id
        self.date = datetime(2026, 11, 29, 10, message_id, tzinfo=timezone.utc)
        self.message = text
        self.media = media
        self.fwd_from = None
        self.file = file


class FakeClient:
    def __init__(self, entity, messages):
        self.entity = entity
        self.messages = messages

    async def get_entity(self, target):
        if isinstance(self.entity, Exception):
            raise self.entity
        return self.entity

    async def download_media(self, message, file=None):
        Path(file).write_bytes(b"fake-media-bytes")
        return file

    async def iter_messages(self, entity, limit=None, offset_id=0, min_id=0, reverse=False):
        count = 0
        for message in self.messages:
            if min_id and message.id <= min_id:
                continue
            if offset_id and message.id >= offset_id:
                continue
            if limit is not None and count >= limit:
                break
            count += 1
            yield message


def candidate(**overrides) -> dict:
    value = {
        "ack_no": "SYN-001",
        "raw_handle": "t.me/alpha_demo",
        "platform": "telegram",
        "canonical": "t.me/alpha_demo",
        "entity_type": "unknown",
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


class SyncTests(unittest.IsolatedAsyncioTestCase):
    async def test_resolve_and_backfill(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "db.sqlite3"
            connection = db.connect(path)
            db.import_candidates(connection, [candidate()])
            connection.close()

            entity = FakeEntity(title="Demo Channel", username="alpha_demo", broadcast=True)
            messages = [FakeMessage(3, "third"), FakeMessage(2, "second"), FakeMessage(1, "first")]
            client = FakeClient(entity, messages)

            resolved = await sync.resolve_candidates(client, path)
            self.assertEqual(resolved["resolved"], 1)

            result = await sync.backfill(client, path, limit=3)
            self.assertEqual(result["inserted"], 3)

            connection = db.connect(path)
            self.assertEqual(connection.execute("SELECT COUNT(*) FROM posts").fetchone()[0], 3)
            channel = connection.execute("SELECT last_message_id FROM channels").fetchone()
            self.assertEqual(channel["last_message_id"], 1)
            connection.close()

    async def test_incremental_uses_watermark_and_rescans_deletes(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "db.sqlite3"
            connection = db.connect(path)
            db.upsert_channel(connection, "ent", 100, "alpha_demo", "Demo", "channel")
            db.set_watermark(connection, "ent", 2)
            for message_id in (1, 2):
                db.insert_message(connection, {
                    "entity_id": "ent", "tg_id": 100, "message_id": message_id,
                    "posted_at": "2026-11-29T10:00:00Z", "text": f"post {message_id}",
                    "media_json": None, "forward_json": None, "media_sha256": None,
                })
            connection.close()

            entity = FakeEntity(title="Demo Channel", username="alpha_demo", broadcast=True)
            client = FakeClient(entity, [FakeMessage(3, "third"), FakeMessage(4, "fourth")])
            result = await sync.incremental(client, path, rescan=2)
            self.assertEqual(result["inserted"], 2)

            connection = db.connect(path)
            watermark = connection.execute("SELECT latest_message_id FROM channels").fetchone()[0]
            self.assertEqual(watermark, 4)
            connection.close()

            client = FakeClient(entity, [FakeMessage(4, "fourth")])
            result = await sync.incremental(client, path, rescan=2)
            self.assertGreaterEqual(result["deleted"], 1)

    async def test_media_archive_and_hash(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "db.sqlite3"
            connection = db.connect(path)
            db.upsert_channel(connection, "ent", 100, "alpha_demo", "Demo", "channel")
            connection.close()

            class File:
                name = "photo.jpg"
                size = 16
                mime_type = "image/jpeg"

            entity = FakeEntity(title="Demo Channel", username="alpha_demo", broadcast=True)
            message = FakeMessage(5, "photo post", media=object(), file=File())
            client = FakeClient(entity, [message])
            result = await sync.backfill(
                client, path, limit=1, media_policy="archive",
                media_root=Path(directory) / "media",
            )
            self.assertEqual(result["inserted"], 1)
            connection = db.connect(path)
            row = connection.execute("SELECT media_sha256, media_path FROM posts").fetchone()
            self.assertEqual(len(row["media_sha256"]), 64)
            self.assertTrue(Path(row["media_path"]).is_file())
            connection.close()

    async def test_user_target_is_not_monitored(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "db.sqlite3"
            connection = db.connect(path)
            db.import_candidates(connection, [candidate()])
            connection.close()

            client = FakeClient(FakeEntity(title=None), [])
            result = await sync.resolve_candidates(client, path)
            self.assertEqual(result["unsupported_target"], 1)
            connection = db.connect(path)
            row = connection.execute("SELECT resolve_status FROM candidates").fetchone()
            self.assertEqual(row["resolve_status"], "unsupported_target")
            connection.close()

    async def test_resolution_failure_is_recorded(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "db.sqlite3"
            connection = db.connect(path)
            db.import_candidates(connection, [candidate()])
            connection.close()

            client = FakeClient(ValueError("not found"), [])
            result = await sync.resolve_candidates(client, path)
            self.assertEqual(result["failed"], 1)
            connection = db.connect(path)
            row = connection.execute("SELECT resolve_status, resolve_error FROM candidates").fetchone()
            self.assertEqual(row["resolve_status"], "failed")
            self.assertEqual(row["resolve_error"], "ValueError")
            connection.close()


if __name__ == "__main__":
    unittest.main()
