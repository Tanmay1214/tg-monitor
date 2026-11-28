"""Deterministic JSONL/CSV export for downstream analysis and OCR handoff."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

from . import db


def _write(path: Path, rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="\n") as handle:
        for row in rows:
            handle.write(json.dumps(row, ensure_ascii=False, sort_keys=True) + "\n")


def export(db_path: str | Path, out_dir: str | Path) -> dict:
    connection = db.connect(db_path)
    out = Path(out_dir)
    posts = connection.execute(
        """
        SELECT p.*, c.title, c.username, c.kind
        FROM posts p JOIN channels c ON c.entity_id = p.entity_id
        ORDER BY p.tg_id, p.message_id
        """
    ).fetchall()
    channels = connection.execute("SELECT * FROM channels ORDER BY entity_id").fetchall()
    alerts = connection.execute("SELECT * FROM alerts ORDER BY id").fetchall()

    post_rows = []
    media_rows = []
    for post in posts:
        tg_id = int(post["tg_id"])
        message_id = int(post["message_id"])
        post_id = f"tg:{tg_id}:{message_id}"
        forward = json.loads(post["forward_json"]) if post["forward_json"] else {}
        media = []
        if post["media_path"]:
            media.append({"path": post["media_path"], "sha256": post["media_sha256"]})
        record = {
            "id": post_id,
            "sourceId": f"tg:{tg_id}",
            "sourceLabel": post["title"] or post["username"] or str(tg_id),
            "nativeId": str(message_id),
            "platform": "telegram",
            "postedAt": post["posted_at"],
            "text": post["text"],
            "sha256": post["text_hash"],
            "media": media,
            "forwardedFrom": forward.get("from_name") or forward.get("from_id"),
            "deletedAt": post["deleted_at"],
            "fetchedAt": post["fetched_at"],
            "version": int(post["current_version"]),
        }
        post_rows.append(record)
        if post["media_path"]:
            media_rows.append({
                "postId": post_id,
                "channelId": f"tg:{tg_id}",
                "mediaPath": post["media_path"],
                "mediaSha256": post["media_sha256"],
                "postedAt": post["posted_at"],
                "text": post["text"],
            })

    channel_rows = [
        {
            "entityId": row["entity_id"],
            "telegramId": int(row["tg_id"]),
            "username": row["username"],
            "title": row["title"],
            "kind": row["kind"],
            "status": row["status"],
            "backfillCursor": int(row["backfill_cursor"]),
            "latestMessageId": int(row["latest_message_id"]),
            "lastSyncAt": row["last_sync_at"],
        }
        for row in channels
    ]
    alert_rows = [
        {
            "id": int(row["id"]),
            "entityId": row["entity_id"],
            "messageId": row["message_id"],
            "kind": row["kind"],
            "ruleId": row["rule_id"],
            "severity": row["severity"],
            "createdAt": row["created_at"],
            "detail": json.loads(row["detail_json"]) if row["detail_json"] else None,
        }
        for row in alerts
    ]

    _write(out / "posts.jsonl", post_rows)
    _write(out / "channels.jsonl", channel_rows)
    _write(out / "alerts.jsonl", alert_rows)
    _write(out / "media_manifest.jsonl", media_rows)
    manifest = {
        "exportVersion": "tgmonitor-export/1",
        "generatedAt": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "posts": len(post_rows),
        "channels": len(channel_rows),
        "alerts": len(alert_rows),
        "media": len(media_rows),
    }
    (out / "manifest.json").write_text(
        json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    connection.close()
    return manifest
