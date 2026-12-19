"""Tests for the pure helpers of the lock screen."""

import unittest
from unittest import mock

from keepmeout import lock_ui, state


class FormatTests(unittest.TestCase):
    def test_short_format(self):
        self.assertEqual(lock_ui.format_remaining(0), "00:00")
        self.assertEqual(lock_ui.format_remaining(59), "00:59")
        self.assertEqual(lock_ui.format_remaining(60), "01:00")

    def test_long_format(self):
        self.assertEqual(lock_ui.format_remaining(3600), "1:00:00")
        self.assertEqual(lock_ui.format_remaining(3661), "1:01:01")


class StatusTests(unittest.TestCase):
    def test_missing_state_unlocks(self):
        title, text = lock_ui.status_lines(None)
        self.assertEqual(title, "Unlocking...")
        self.assertIn("ended", text)

    def test_expired_state_unlocks(self):
        timer = state.create_state(60, now=1000.0, mode=state.MODE_LOCK)
        title, text = lock_ui.status_lines(timer, now=2000.0)
        self.assertEqual(title, "Unlocking...")

    def test_active_state_shows_countdown(self):
        timer = state.create_state(60, now=1000.0, mode=state.MODE_LOCK)
        with mock.patch.object(lock_ui.time, "strftime", return_value="12:34"):
            title, text = lock_ui.status_lines(timer, now=1000.0)
        self.assertEqual(title, "Device locked")
        self.assertIn("01:00 remaining", text)
        self.assertIn("12:34", text)


class LockIconTests(unittest.TestCase):
    class Theme:
        def __init__(self, names):
            self.names = set(names)

        def has_icon(self, name):
            return name in self.names

    def test_prefers_the_padlock(self):
        theme = self.Theme(
            {"system-lock-screen", "system-lock-screen-symbolic", "dialog-password"}
        )
        self.assertEqual(lock_ui.lock_icon_name(theme), "system-lock-screen")

    def test_symbolic_lock_is_better_than_the_key(self):
        theme = self.Theme({"system-lock-screen-symbolic", "dialog-password"})
        self.assertEqual(lock_ui.lock_icon_name(theme), "system-lock-screen-symbolic")

    def test_key_is_only_the_last_resort(self):
        self.assertEqual(
            lock_ui.lock_icon_name(self.Theme({"dialog-password"})),
            "dialog-password",
        )
        self.assertEqual(lock_ui.lock_icon_name(None), "dialog-password")


if __name__ == "__main__":
    unittest.main()
