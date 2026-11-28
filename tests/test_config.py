"""Settings loading and secret validation."""

from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from tgmonitor.config import ConfigError, load_settings


class ConfigTests(unittest.TestCase):
    def test_valid_env_file(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            env = Path(directory) / ".env"
            env.write_text(
                "TG_API_ID=123456\n"
                "TG_API_HASH=0123456789abcdef0123456789abcdef\n"
                "TG_PHONE=+919876543210\n",
                encoding="utf-8",
            )
            with patch.dict(os.environ, {}, clear=True):
                settings = load_settings(env)
            self.assertEqual(settings.api_id, 123456)
            self.assertEqual(settings.phone, "+919876543210")
            self.assertIn("local", str(settings.session_path))

    def test_missing_api_id(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            env = Path(directory) / ".env"
            env.write_text("TG_API_HASH=0123456789abcdef0123456789abcdef\n", encoding="utf-8")
            with patch.dict(os.environ, {}, clear=True):
                with self.assertRaises(ConfigError):
                    load_settings(env)

    def test_bad_hash(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            env = Path(directory) / ".env"
            env.write_text("TG_API_ID=123\nTG_API_HASH=nothex\n", encoding="utf-8")
            with patch.dict(os.environ, {}, clear=True):
                with self.assertRaises(ConfigError):
                    load_settings(env)

    def test_existing_environment_wins(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            env = Path(directory) / ".env"
            env.write_text("TG_API_ID=111\nTG_API_HASH=0123456789abcdef0123456789abcdef\n", encoding="utf-8")
            with patch.dict(os.environ, {"TG_API_ID": "222"}, clear=True):
                settings = load_settings(env)
            self.assertEqual(settings.api_id, 222)


if __name__ == "__main__":
    unittest.main()
