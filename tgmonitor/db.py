"""SQLite storage for approved candidates, channels, posts and sync state."""

from __future__ import annotations

import hashlib
import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

SCHEMA = """
PRAGMA journal_mode=WAL;

CREATE TABLE IF NOT EXISTS candidates (
    entity_id TEXT NOT NULL DEFAULT '',
    ack_no TEXT NOT NULL,
    raw_handle TEXT NOT NULL,
    platform TEXT NOT NULL,
    canonical TEXT NOT NULL DEFAULT '',
    entity_type TEXT NOT NULL DEFAULT 'unknown',
    role TEXT NOT NULL DEFAULT 'unknown',
    risk_score REAL,
    score_version TEXT,
    scored_at TEXT,
    risk_band TEXT,
    gate_status TEXT NOT NULL,
    gate_reason TEXT NOT NULL,
    resolve_status TEXT NOT NULL DEFAULT 'pending',
    resolve_error TEXT,
    tg_id INTEGER,
    tg_username TEXT,
    tg_title TEXT,
    tg_kind TEXT,
    participants INTEGER,
    created_at TEXT NOT NULL,
    UNIQUE (ack_no, platform, canonical, raw_handle)
);
CREATE INDEX IF NOT EXISTS idx_candidates_gate ON candidates (platform, gate_status, resolve_status);
CREATE INDEX IF NOT EXISTS idx_candidates_entity ON candidates (entity_id);

CREATE TABLE IF NOT EXISTS channels (
    entity_id TEXT PRIMARY KEY,
    tg_id INTEGER NOT NULL,
    username TEXT,
    title TEXT,
    kind TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'monitoring',
    last_message_id INTEGER NOT NULL DEFAULT 0,
    backfill_cursor INTEGER NOT NULL DEFAULT 0,
    latest_message_id INTEGER NOT NULL DEFAULT 0,
    last_sync_at TEXT,
    error TEXT
);

CREATE TABLE IF NOT EXISTS posts (
    entity_id TEXT NOT NULL,
    tg_id INTEGER NOT NULL,
    message_id INTEGER NOT NULL,
    posted_at TEXT NOT NULL,
    text TEXT NOT NULL,
    text_hash TEXT NOT NULL,
    media_json TEXT,
    forward_json TEXT,
    media_sha256 TEXT,
    media_path TEXT,
    current_version INTEGER NOT NULL DEFAULT 1,
    deleted_at TEXT,
    fetched_at TEXT NOT NULL,
    PRIMARY KEY (entity_id, message_id)
);

CREATE TABLE IF NOT EXISTS post_versions (
    entity_id TEXT NOT NULL,
    message_id INTEGER NOT NULL,
    version INTEGER NOT NULL,
    text_hash TEXT NOT NULL,
    text TEXT NOT NULL,
    media_sha256 TEXT,
    media_path TEXT,
    fetched_at TEXT NOT NULL,
    PRIMARY KEY (entity_id, message_id, version)
);

CREATE TABLE IF NOT EXISTS sync_runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    entity_id TEXT NOT NULL,
    mode TEXT NOT NULL,
    started_at TEXT NOT NULL,
    finished_at TEXT,
    inserted INTEGER NOT NULL DEFAULT 0,
    updated INTEGER NOT NULL DEFAULT 0,
    skipped INTEGER NOT NULL DEFAULT 0,
    last_message_id INTEGER,
    error TEXT
);

CREATE TABLE IF NOT EXISTS alerts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    entity_id TEXT NOT NULL,
    message_id INTEGER,
    kind TEXT NOT NULL,
    rule_id TEXT NOT NULL DEFAULT '',
    severity TEXT NOT NULL DEFAULT 'info',
    created_at TEXT NOT NULL,
    detail_json TEXT
);
"""


def _columns(connection: sqlite3.Connection, table: str) -> set[str]:
    return {row["name"] for row in connection.execute(f"PRAGMA table_info({table})")}


def _migrate(connection: sqlite3.Connection) -> None:
    channel_columns = _columns(connection, "channels")
    if "backfill_cursor" not in channel_columns:
        connection.execute("ALTER TABLE channels ADD COLUMN backfill_cursor INTEGER NOT NULL DEFAULT 0")
        connection.execute("UPDATE channels SET backfill_cursor = last_message_id")
    if "latest_message_id" not in channel_columns:
        connection.execute("ALTER TABLE channels ADD COLUMN latest_message_id INTEGER NOT NULL DEFAULT 0")
        connection.execute(
            """
            UPDATE channels SET latest_message_id = COALESCE(
                (SELECT MAX(message_id) FROM posts WHERE posts.entity_id = channels.entity_id), 0
            )
            """
        )
    post_columns = _columns(connection, "posts")
    if "media_sha256" not in post_columns:
        connection.execute("ALTER TABLE posts ADD COLUMN media_sha256 TEXT")
    if "media_path" not in post_columns:
        connection.execute("ALTER TABLE posts ADD COLUMN media_path TEXT")
    version_columns = _columns(connection, "post_versions")
    if "media_sha256" not in version_columns:
        connection.execute("ALTER TABLE post_versions ADD COLUMN media_sha256 TEXT")
    if "media_path" not in version_columns:
        connection.execute("ALTER TABLE post_versions ADD COLUMN media_path TEXT")
    alert_columns = _columns(connection, "alerts")
    if "rule_id" not in alert_columns:
        connection.execute("ALTER TABLE alerts ADD COLUMN rule_id TEXT NOT NULL DEFAULT ''")
    if "severity" not in alert_columns:
        connection.execute("ALTER TABLE alerts ADD COLUMN severity TEXT NOT NULL DEFAULT 'info'")
    connection.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS idx_alerts_dedupe ON alerts (entity_id, message_id, kind, rule_id)"
    )
    connection.commit()


def now_z() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def connect(path: str | Path) -> sqlite3.Connection:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(target)
    connection.row_factory = sqlite3.Row
    connection.executescript(SCHEMA)
    _migrate(connection)
    return connection


def _entity_id(platform: str, canonical: str) -> str:
    if not canonical:
        return ""
    return hashlib.sha256(f"{platform}|{canonical}".encode("utf-8")).hexdigest()[:16]


def import_candidates(connection: sqlite3.Connection, records: list[dict]) -> int:
    imported = 0
    for record in records:
        entity = _entity_id(record["platform"], record["canonical"])
        connection.execute(
            """
            INSERT INTO candidates (
                entity_id, ack_no, raw_handle, platform, canonical, entity_type,
                role, risk_score, score_version, scored_at, risk_band,
                gate_status, gate_reason, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT (ack_no, platform, canonical, raw_handle) DO UPDATE SET
                entity_id = excluded.entity_id,
                entity_type = excluded.entity_type,
                role = excluded.role,
                risk_score = excluded.risk_score,
                score_version = excluded.score_version,
                scored_at = excluded.scored_at,
                risk_band = excluded.risk_band,
                gate_status = excluded.gate_status,
                gate_reason = excluded.gate_reason
            """,
            (
                entity, record["ack_no"], record["raw_handle"], record["platform"],
                record["canonical"], record["entity_type"], record["role"],
                record["risk_score"], record["score_version"], record["scored_at"],
                record["risk_band"], record["gate_status"], record["gate_reason"],
                now_z(),
            ),
        )
        imported += 1
    connection.commit()
    return imported


def pending_resolution(connection: sqlite3.Connection) -> list[sqlite3.Row]:
    return connection.execute(
        """
        SELECT entity_id, platform, canonical, raw_handle
        FROM candidates
        WHERE platform = 'telegram'
          AND gate_status IN ('monitor_candidate', 'priority_candidate')
          AND resolve_status = 'pending'
          AND entity_id <> ''
        GROUP BY entity_id
        ORDER BY entity_id
        """
    ).fetchall()


def mark_resolution(
    connection: sqlite3.Connection,
    entity_id: str,
    status: str,
    *,
    error: str | None = None,
    tg_id: int | None = None,
    username: str | None = None,
    title: str | None = None,
    kind: str | None = None,
    participants: int | None = None,
) -> None:
    connection.execute(
        """
        UPDATE candidates SET
            resolve_status = ?, resolve_error = ?, tg_id = ?, tg_username = ?,
            tg_title = ?, tg_kind = ?, participants = ?
        WHERE entity_id = ?
        """,
        (status, error, tg_id, username, title, kind, participants, entity_id),
    )
    connection.commit()


def upsert_channel(
    connection: sqlite3.Connection,
    entity_id: str,
    tg_id: int,
    username: str | None,
    title: str | None,
    kind: str,
) -> None:
    connection.execute(
        """
        INSERT INTO channels (entity_id, tg_id, username, title, kind, status)
        VALUES (?, ?, ?, ?, ?, 'monitoring')
        ON CONFLICT (entity_id) DO UPDATE SET
            tg_id = excluded.tg_id,
            username = excluded.username,
            title = excluded.title,
            kind = excluded.kind
        """,
        (entity_id, tg_id, username, title, kind),
    )
    connection.commit()


def approved_channels(connection: sqlite3.Connection) -> list[sqlite3.Row]:
    return connection.execute(
        "SELECT * FROM channels WHERE status = 'monitoring' ORDER BY entity_id"
    ).fetchall()


def set_checkpoint(connection: sqlite3.Connection, entity_id: str, last_message_id: int) -> None:
    connection.execute(
        """
        UPDATE channels SET last_message_id = ?, backfill_cursor = ?, last_sync_at = ?, error = NULL
        WHERE entity_id = ?
        """,
        (last_message_id, last_message_id, now_z(), entity_id),
    )
    connection.commit()


def set_watermark(connection: sqlite3.Connection, entity_id: str, latest_message_id: int) -> None:
    connection.execute(
        """
        UPDATE channels SET latest_message_id = MAX(latest_message_id, ?), last_sync_at = ?
        WHERE entity_id = ?
        """,
        (latest_message_id, now_z(), entity_id),
    )
    connection.commit()


def record_run_start(connection: sqlite3.Connection, entity_id: str, mode: str) -> int:
    cursor = connection.execute(
        "INSERT INTO sync_runs (entity_id, mode, started_at) VALUES (?, ?, ?)",
        (entity_id, mode, now_z()),
    )
    connection.commit()
    return int(cursor.lastrowid)


def record_run_finish(
    connection: sqlite3.Connection,
    run_id: int,
    inserted: int,
    updated: int,
    skipped: int,
    last_message_id: int,
    error: str | None = None,
) -> None:
    connection.execute(
        """
        UPDATE sync_runs SET finished_at = ?, inserted = ?, updated = ?,
            skipped = ?, last_message_id = ?, error = ?
        WHERE id = ?
        """,
        (now_z(), inserted, updated, skipped, last_message_id, error, run_id),
    )
    connection.commit()


def insert_message(connection: sqlite3.Connection, record: dict) -> str:
    """Insert or version one message. Returns inserted|updated|skipped."""
    text = record["text"]
    text_hash = hashlib.sha256(text.encode("utf-8")).hexdigest()
    media_sha256 = record.get("media_sha256")
    media_path = record.get("media_path")
    existing = connection.execute(
        "SELECT text_hash, media_sha256, media_path, current_version FROM posts WHERE entity_id = ? AND message_id = ?",
        (record["entity_id"], record["message_id"]),
    ).fetchone()
    fetched_at = now_z()

    if existing is None:
        connection.execute(
            """
            INSERT INTO posts (
                entity_id, tg_id, message_id, posted_at, text, text_hash,
                media_json, forward_json, media_sha256, media_path, current_version, fetched_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?)
            """,
            (
                record["entity_id"], record["tg_id"], record["message_id"],
                record["posted_at"], text, text_hash, record.get("media_json"),
                record.get("forward_json"), media_sha256, media_path, fetched_at,
            ),
        )
        connection.execute(
            """
            INSERT INTO post_versions (
                entity_id, message_id, version, text_hash, text, media_sha256, media_path, fetched_at
            ) VALUES (?, ?, 1, ?, ?, ?, ?, ?)
            """,
            (record["entity_id"], record["message_id"], text_hash, text, media_sha256, media_path, fetched_at),
        )
        connection.commit()
        return "inserted"

    if (
        existing["text_hash"] == text_hash
        and existing["media_sha256"] == media_sha256
        and existing["media_path"] == media_path
    ):
        return "skipped"

    version = int(existing["current_version"]) + 1
    connection.execute(
        """
        UPDATE posts SET text = ?, text_hash = ?, media_json = ?, forward_json = ?,
            media_sha256 = ?, media_path = ?, current_version = ?, fetched_at = ?, deleted_at = NULL
        WHERE entity_id = ? AND message_id = ?
        """,
        (
            text, text_hash, record.get("media_json"), record.get("forward_json"),
            media_sha256, media_path, version, fetched_at, record["entity_id"], record["message_id"],
        ),
    )
    connection.execute(
        """
        INSERT INTO post_versions (
            entity_id, message_id, version, text_hash, text, media_sha256, media_path, fetched_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            record["entity_id"], record["message_id"], version, text_hash, text,
            media_sha256, media_path, fetched_at,
        ),
    )
    connection.commit()
    return "updated"


def recent_posts(connection: sqlite3.Connection, entity_id: str, limit: int) -> list[sqlite3.Row]:
    return connection.execute(
        "SELECT message_id FROM posts WHERE entity_id = ? ORDER BY message_id DESC LIMIT ?",
        (entity_id, limit),
    ).fetchall()


def mark_deleted(connection: sqlite3.Connection, entity_id: str, message_ids: list[int]) -> int:
    deleted = 0
    for message_id in message_ids:
        cursor = connection.execute(
            "UPDATE posts SET deleted_at = ? WHERE entity_id = ? AND message_id = ? AND deleted_at IS NULL",
            (now_z(), entity_id, int(message_id)),
        )
        deleted += cursor.rowcount
    connection.commit()
    return deleted


def add_alert(
    connection: sqlite3.Connection,
    entity_id: str,
    message_id: int | None,
    kind: str,
    detail: dict | None = None,
    *,
    rule_id: str = "",
    severity: str = "info",
) -> None:
    connection.execute(
        """
        INSERT OR IGNORE INTO alerts (
            entity_id, message_id, kind, rule_id, severity, created_at, detail_json
        ) VALUES (?, ?, ?, ?, ?, ?, ?)
        """,
        (
            entity_id, message_id, kind, rule_id, severity, now_z(),
            json.dumps(detail, sort_keys=True) if detail else None,
        ),
    )
    connection.commit()


def counts(connection: sqlite3.Connection) -> dict:
    result = {}
    for table in ("candidates", "channels", "posts", "sync_runs"):
        result[table] = connection.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
    result["pending_resolution"] = connection.execute(
        "SELECT COUNT(*) FROM candidates WHERE platform='telegram' AND gate_status IN ('monitor_candidate','priority_candidate') AND resolve_status='pending'"
    ).fetchone()[0]
    result["alerts"] = connection.execute("SELECT COUNT(*) FROM alerts").fetchone()[0]
    return result
