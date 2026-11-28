"""Telethon client factory. Imported lazily so M0 tests need no Telethon."""

from __future__ import annotations

from .config import Settings


def create_client(settings: Settings):
    try:
        from telethon import TelegramClient
    except ModuleNotFoundError as error:
        raise RuntimeError("Telethon is not installed; run pip install -r requirements.txt") from error
    settings.session_path.parent.mkdir(parents=True, exist_ok=True)
    return TelegramClient(
        str(settings.session_path),
        settings.api_id,
        settings.api_hash,
        flood_sleep_threshold=60,
    )
