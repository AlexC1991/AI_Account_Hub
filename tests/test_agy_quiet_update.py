"""agy's update check must run hidden, through the Hub, never in agy's own visible console."""
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from ai_account_hub.core import locators


class AgyQuietUpdateTests(unittest.TestCase):
    def setUp(self):
        self.home = Path(tempfile.mkdtemp())
        self.stamp = self.home / ".gemini" / "antigravity-cli" / "last_check.timestamp"
        patcher = mock.patch.object(locators.Path, "home", return_value=self.home)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_due_check_runs_hidden_and_is_marked_done(self):
        with mock.patch.object(locators, "run_capture") as run:
            self.assertTrue(locators.agy_update_quietly("agy.exe", now=time.time()))
        run.assert_called_once()
        self.assertEqual(run.call_args.args[1], ["update"])
        self.assertTrue(self.stamp.exists())

    def test_recent_check_is_left_alone(self):
        self.stamp.parent.mkdir(parents=True)
        self.stamp.touch()
        with mock.patch.object(locators, "run_capture") as run:
            self.assertFalse(locators.agy_update_quietly("agy.exe", now=time.time() + 60))
        run.assert_not_called()

    def test_stale_check_runs_again(self):
        self.stamp.parent.mkdir(parents=True)
        self.stamp.touch()
        old = time.time() - 16 * 60
        os.utime(self.stamp, (old, old))
        with mock.patch.object(locators, "run_capture") as run:
            self.assertTrue(locators.agy_update_quietly("agy.exe"))
        run.assert_called_once()
        self.assertGreater(self.stamp.stat().st_mtime, old + 60)


if __name__ == "__main__":
    unittest.main()
