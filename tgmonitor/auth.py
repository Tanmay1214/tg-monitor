"""Interactive Telethon login and session status.

Secrets stay in .env / environment. The session file is written under local/.
This module never prints api_id, api_hash, phone, code or password.
"""

from __future__ import annotations

import asyncio
import getpass

from .client import create_client
from .config import Settings


def _client(settings: Settings):
    return create_client(settings)


async def login(settings: Settings) -> dict:
    from telethon.errors import SessionPasswordNeededError

    client = _client(settings)
    await client.connect()
    try:
        if await client.is_user_authorized():
            me = await client.get_me()
            return {"status": "already_authorized", "user_id": me.id, "username": me.username}
        phone = settings.phone or input("Telegram phone (international format): ").strip()
        sent = await client.send_code_request(phone)
        code = input("Telegram login code: ").strip()
        try:
            await client.sign_in(phone=phone, code=code, phone_code_hash=sent.phone_code_hash)
        except SessionPasswordNeededError:
            password = getpass.getpass("Telegram 2FA password: ")
            await client.sign_in(password=password)
        me = await client.get_me()
        return {"status": "authorized", "user_id": me.id, "username": me.username}
    finally:
        await client.disconnect()


async def status(settings: Settings) -> dict:
    client = _client(settings)
    await client.connect()
    try:
        if not await client.is_user_authorized():
            return {"status": "not_authorized"}
        me = await client.get_me()
        return {"status": "authorized", "user_id": me.id, "username": me.username}
    finally:
        await client.disconnect()


async def logout(settings: Settings) -> dict:
    client = _client(settings)
    await client.connect()
    try:
        if await client.is_user_authorized():
            await client.log_out()
        return {"status": "logged_out"}
    finally:
        await client.disconnect()


async def resolve(settings: Settings, target: str) -> dict:
    from telethon.tl import types

    client = _client(settings)
    await client.connect()
    try:
        if not await client.is_user_authorized():
            raise RuntimeError("not logged in; run: python -m tgmonitor auth login")
        entity = await client.get_entity(target)
        if isinstance(entity, types.Channel):
            kind = "channel"
        elif isinstance(entity, types.Chat):
            kind = "group"
        elif isinstance(entity, types.User):
            kind = "user"
        else:
            kind = type(entity).__name__
        return {
            "kind": kind,
            "id": entity.id,
            "username": getattr(entity, "username", None),
            "title": getattr(entity, "title", None),
            "participants": getattr(entity, "participants_count", None),
        }
    finally:
        await client.disconnect()


def run(coro) -> dict:
    return asyncio.run(coro)
