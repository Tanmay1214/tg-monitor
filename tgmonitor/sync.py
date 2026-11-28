"""M1-M3: resolve, backfill, incremental sync, rescan, live events, media."""

from __future__ import annotations

import asyncio
import hashlib
import json
import tempfile
from datetime import timezone
from pathlib import Path

from . import alerts, db

MEDIA_LIMIT_BYTES = 25 * 1024 * 1024


def _posted_at(message) -> str:
    value = message.date
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _media_json(message) -> str | None:
    media = getattr(message, "media", None)
    if media is None:
        return None
    file = getattr(message, "file", None)
    data = {"kind": type(media).__name__}
    if file is not None:
        for key in ("name", "size", "mime_type"):
            value = getattr(file, key, None)
            if value is not None:
                data[key] = value
    return json.dumps(data, sort_keys=True)


def _forward_json(message) -> str | None:
    forward = getattr(message, "fwd_from", None)
    if forward is None:
        return None
    data = {}
    for key in ("date", "channel_post", "post_author", "from_name"):
        value = getattr(forward, key, None)
        if value is not None:
            data[key] = value.isoformat() if hasattr(value, "isoformat") else value
    from_id = getattr(forward, "from_id", None)
    if from_id is not None:
        data["from_id"] = str(from_id)
    return json.dumps(data, sort_keys=True) if data else None


def _safe_suffix(message) -> str:
    file = getattr(message, "file", None)
    name = getattr(file, "name", None) if file is not None else None
    suffix = Path(name).suffix.lower() if name else ".bin"
    return suffix if suffix and suffix[1:].isalnum() else ".bin"


async def _media_info(client, message, policy: str, entity_id: str, message_id: int, media_root: str | Path):
    """Return (sha256, stored path) under the selected policy."""
    if policy == "none" or getattr(message, "media", None) is None:
        return None, None
    file = getattr(message, "file", None)
    size = getattr(file, "size", None) if file is not None else None
    if size is not None and size > MEDIA_LIMIT_BYTES:
        return None, None
    downloader = getattr(client, "download_media", None)
    if downloader is None:
        return None, None

    if policy == "archive":
        directory = Path(media_root) / entity_id
        directory.mkdir(parents=True, exist_ok=True)
        target = directory / f"{message_id}{_safe_suffix(message)}"
        temporary = None
    else:
        handle = tempfile.NamedTemporaryFile(delete=False, prefix="tgmonitor-media-", suffix=".bin")
        temporary = Path(handle.name)
        handle.close()
        target = temporary

    try:
        downloaded = await downloader(message, file=str(target))
        actual = Path(downloaded) if downloaded else target
        if not actual.is_file():
            return None, None
        digest = hashlib.sha256(actual.read_bytes()).hexdigest()
        if policy == "archive":
            return digest, str(actual.relative_to(Path.cwd())) if actual.is_relative_to(Path.cwd()) else str(actual)
        return digest, None
    except Exception:  # noqa: BLE001 - media is optional enrichment
        return None, None
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


async def _message_record(
    client, entity_id: str, tg_id: int, message,
    media_policy: str, media_root: str | Path,
) -> dict:
    media_sha256, media_path = await _media_info(
        client, message, media_policy, entity_id, int(message.id), media_root
    )
    return {
        "entity_id": entity_id,
        "tg_id": tg_id,
        "message_id": int(message.id),
        "posted_at": _posted_at(message),
        "text": getattr(message, "message", None) or "",
        "media_json": _media_json(message),
        "forward_json": _forward_json(message),
        "media_sha256": media_sha256,
        "media_path": media_path,
    }


async def _prepare(client) -> None:
    connect = getattr(client, "connect", None)
    if connect is not None:
        await connect()
    authorized = getattr(client, "is_user_authorized", None)
    if authorized is not None and not await authorized():
        raise RuntimeError("not logged in; run: python -m tgmonitor auth login")


async def _close(client) -> None:
    disconnect = getattr(client, "disconnect", None)
    if disconnect is not None:
        await disconnect()


def _apply_alerts(connection, entity_id: str, message_id: int, text: str, rules) -> None:
    for match in alerts.evaluate(text, rules):
        db.add_alert(
            connection, entity_id, message_id, "rule",
            {"match": match["match"]},
            rule_id=match["rule_id"], severity=match["severity"],
        )


async def resolve_candidates(client, db_path) -> dict:
    await _prepare(client)
    connection = db.connect(db_path)
    pending = db.pending_resolution(connection)
    result = {"pending": len(pending), "resolved": 0, "unsupported_target": 0, "failed": 0}
    try:
        for row in pending:
            target = row["canonical"] or row["raw_handle"]
            entity_id = row["entity_id"]
            try:
                entity = await client.get_entity(target)
            except Exception as error:  # noqa: BLE001 - class name is enough for audit
                db.mark_resolution(connection, entity_id, "failed", error=type(error).__name__)
                result["failed"] += 1
                continue

            title = getattr(entity, "title", None)
            if title is None:
                db.mark_resolution(
                    connection, entity_id, "unsupported_target",
                    error="user_target_without_public_channel",
                    tg_id=getattr(entity, "id", None),
                    username=getattr(entity, "username", None),
                )
                result["unsupported_target"] += 1
                continue

            kind = "channel" if getattr(entity, "broadcast", False) else "group"
            db.mark_resolution(
                connection, entity_id, "resolved",
                tg_id=entity.id,
                username=getattr(entity, "username", None),
                title=title,
                kind=kind,
                participants=getattr(entity, "participants_count", None),
            )
            db.upsert_channel(
                connection, entity_id, entity.id,
                getattr(entity, "username", None), title, kind,
            )
            result["resolved"] += 1
    finally:
        connection.close()
        await _close(client)
    return result


async def _sync_channel(
    client, connection, channel, mode: str, limit: int | None,
    media_policy: str, media_root: str | Path, rules,
    older_than: int, newer_than: int | None,
) -> dict:
    entity_id = channel["entity_id"]
    run_id = db.record_run_start(connection, entity_id, mode)
    inserted = updated = skipped = 0
    oldest = int(channel["backfill_cursor"] or 0)
    newest = int(channel["latest_message_id"] or 0)
    try:
        entity = await client.get_entity(channel["username"] or channel["tg_id"])
        kwargs = {"limit": limit, "offset_id": older_than}
        if newer_than is not None:
            kwargs["min_id"] = newer_than
            kwargs["reverse"] = True
        async for message in client.iter_messages(entity, **kwargs):
            record = await _message_record(
                client, entity_id, channel["tg_id"], message, media_policy, media_root
            )
            outcome = db.insert_message(connection, record)
            if outcome == "inserted":
                inserted += 1
            elif outcome == "updated":
                updated += 1
            else:
                skipped += 1
            if mode == "incremental" and outcome != "skipped":
                _apply_alerts(connection, entity_id, int(message.id), record["text"], rules)
            message_id = int(message.id)
            oldest = min(oldest, message_id) if oldest else message_id
            newest = max(newest, message_id)
        if newer_than is None:
            db.set_checkpoint(connection, entity_id, oldest)
        if newest:
            db.set_watermark(connection, entity_id, newest)
        db.record_run_finish(connection, run_id, inserted, updated, skipped, oldest)
    except Exception as error:  # noqa: BLE001 - class name is enough for audit
        db.record_run_finish(connection, run_id, inserted, updated, skipped, oldest, type(error).__name__)
        return {"inserted": inserted, "updated": updated, "skipped": skipped, "failed": 1}
    return {"inserted": inserted, "updated": updated, "skipped": skipped, "failed": 0}


async def backfill(
    client, db_path, limit: int | None = None, media_policy: str = "none",
    media_root: str | Path = "local/media",
) -> dict:
    await _prepare(client)
    connection = db.connect(db_path)
    channels = db.approved_channels(connection)
    result = {"channels": len(channels), "inserted": 0, "updated": 0, "skipped": 0, "failed": 0}
    try:
        for channel in channels:
            outcome = await _sync_channel(
                client, connection, channel, "backfill", limit,
                media_policy, media_root, None,
                int(channel["backfill_cursor"] or 0), None,
            )
            for key in ("inserted", "updated", "skipped", "failed"):
                result[key] += outcome[key]
    finally:
        connection.close()
        await _close(client)
    return result


async def incremental(
    client, db_path, limit: int | None = None, media_policy: str = "none",
    rescan: int = 0, media_root: str | Path = "local/media", rules=None,
) -> dict:
    await _prepare(client)
    connection = db.connect(db_path)
    channels = db.approved_channels(connection)
    result = {"channels": len(channels), "inserted": 0, "updated": 0, "skipped": 0, "failed": 0, "deleted": 0}
    try:
        for channel in channels:
            watermark = int(channel["latest_message_id"] or 0)
            outcome = await _sync_channel(
                client, connection, channel, "incremental", limit,
                media_policy, media_root, rules,
                0, watermark if watermark else None,
            )
            for key in ("inserted", "updated", "skipped", "failed"):
                result[key] += outcome[key]
            if rescan:
                result["deleted"] += await _rescan_channel(
                    client, connection, channel, rescan, media_policy, media_root, rules
                )
    finally:
        connection.close()
        await _close(client)
    return result


async def _rescan_channel(client, connection, channel, rescan, media_policy, media_root, rules) -> int:
    entity_id = channel["entity_id"]
    entity = await client.get_entity(channel["username"] or channel["tg_id"])
    seen: set[int] = set()
    async for message in client.iter_messages(entity, limit=rescan, offset_id=0):
        message_id = int(message.id)
        seen.add(message_id)
        record = await _message_record(
            client, entity_id, channel["tg_id"], message, media_policy, media_root
        )
        outcome = db.insert_message(connection, record)
        if outcome == "updated":
            _apply_alerts(connection, entity_id, message_id, record["text"], rules)
    known = {int(row["message_id"]) for row in db.recent_posts(connection, entity_id, rescan)}
    missing = sorted(known - seen)
    if not missing:
        return 0
    deleted = db.mark_deleted(connection, entity_id, missing)
    if deleted:
        db.add_alert(connection, entity_id, None, "deleted", {"message_ids": missing})
    return deleted


async def watch(
    client, db_path, media_policy: str = "none",
    media_root: str | Path = "local/media", rules=None,
) -> None:
    """Live new/edit/delete handler; blocks until the client disconnects."""
    from telethon import events

    await _prepare(client)
    connection = db.connect(db_path)
    channels = db.approved_channels(connection)
    if not channels:
        connection.close()
        await _close(client)
        return
    entities = []
    by_tg_id: dict[int, dict] = {}
    for channel in channels:
        entity = await client.get_entity(channel["username"] or channel["tg_id"])
        entities.append(entity)
        by_tg_id[int(entity.id)] = dict(channel)
    queue: asyncio.Queue = asyncio.Queue()

    async def writer() -> None:
        while True:
            kind, tg_id, payload = await queue.get()
            channel = by_tg_id.get(tg_id)
            if channel is None:
                continue
            if kind == "deleted":
                ids = [int(item) for item in payload]
                if db.mark_deleted(connection, channel["entity_id"], ids):
                    db.add_alert(connection, channel["entity_id"], None, "deleted", {"message_ids": ids})
                continue
            message = payload
            record = await _message_record(
                client, channel["entity_id"], tg_id, message, media_policy, media_root
            )
            outcome = db.insert_message(connection, record)
            if outcome != "skipped":
                _apply_alerts(connection, channel["entity_id"], int(message.id), record["text"], rules)

    task = asyncio.create_task(writer())

    @client.on(events.NewMessage(chats=entities))
    async def on_new(event) -> None:
        chat = await event.get_chat()
        await queue.put(("new", int(chat.id), event.message))

    @client.on(events.MessageEdited(chats=entities))
    async def on_edited(event) -> None:
        chat = await event.get_chat()
        await queue.put(("edited", int(chat.id), event.message))

    @client.on(events.MessageDeleted(chats=entities))
    async def on_deleted(event) -> None:
        chat = await event.get_chat()
        await queue.put(("deleted", int(chat.id), list(event.deleted_ids)))

    try:
        await client.run_until_disconnected()
    finally:
        task.cancel()
        connection.close()
        await _close(client)
