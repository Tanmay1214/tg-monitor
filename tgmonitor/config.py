"""Environment and local path configuration. Secrets never enter git."""

from __future__ import annotations

import os
import re
from dataclasses import dataclass
from pathlib import Path

API_HASH_RE = re.compile(r"^[0-9a-fA-F]{32}$")


class ConfigError(ValueError):
    pass


def load_env_file(path: Path) -> None:
    """Minimal .env loader; existing environment wins."""
    if not path.is_file():
        return
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        if key and key not in os.environ:
            os.environ[key] = value


@dataclass(frozen=True)
class Settings:
    api_id: int
    api_hash: str
    phone: str | None
    session_path: Path
    db_path: Path


def load_settings(env_path: Path | str = ".env") -> Settings:
    load_env_file(Path(env_path))
    api_id_raw = os.environ.get("TG_API_ID", "").strip()
    api_hash = os.environ.get("TG_API_HASH", "").strip()
    if not api_id_raw:
        raise ConfigError("TG_API_ID is missing (create .env from .env.example)")
    try:
        api_id = int(api_id_raw)
    except ValueError as error:
        raise ConfigError("TG_API_ID must be an integer") from error
    if api_id <= 0:
        raise ConfigError("TG_API_ID must be positive")
    if not API_HASH_RE.match(api_hash):
        raise ConfigError("TG_API_HASH must be 32 hex characters")

    phone = os.environ.get("TG_PHONE", "").strip() or None
    session_path = Path(os.environ.get("TG_SESSION", "local/session/tgmonitor"))
    db_path = Path(os.environ.get("TG_DB", "local/tgmonitor.sqlite3"))
    return Settings(api_id=api_id, api_hash=api_hash, phone=phone, session_path=session_path, db_path=db_path)
