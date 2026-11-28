"""Periodic incremental runs with a single-instance lock."""

from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path

from . import sync
from .client import create_client
from .config import Settings


def acquire_lock(path: str | Path) -> Path:
    lock = Path(path)
    lock.parent.mkdir(parents=True, exist_ok=True)
    try:
        descriptor = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
    except FileExistsError as error:
        raise RuntimeError(f"scheduler lock already exists: {lock}") from error
    with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
        handle.write(str(os.getpid()))
    return lock


async def run(
    settings: Settings,
    db_path: str | Path,
    interval: int = 300,
    rescan: int = 200,
    media_policy: str = "none",
    media_root: str | Path = "local/media",
    once: bool = False,
) -> None:
    lock = acquire_lock("local/scheduler.lock")
    last = None
    try:
        while True:
            client = create_client(settings)
            last = await sync.incremental(
                client, db_path, media_policy=media_policy,
                rescan=rescan, media_root=media_root,
            )
            print(json.dumps(last, sort_keys=True), flush=True)
            if once:
                return last
            await asyncio.sleep(interval)
    finally:
        lock.unlink(missing_ok=True)
