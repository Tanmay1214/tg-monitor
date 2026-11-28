"""Scheduler lock tests."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from tgmonitor.scheduler import acquire_lock


class SchedulerTests(unittest.TestCase):
    def test_single_instance_lock(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "scheduler.lock"
            lock = acquire_lock(path)
            self.assertTrue(lock.exists())
            with self.assertRaises(RuntimeError):
                acquire_lock(path)
            lock.unlink()
            self.assertFalse(lock.exists())


if __name__ == "__main__":
    unittest.main()
