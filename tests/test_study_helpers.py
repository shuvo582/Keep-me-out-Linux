"""Fallback and colour helpers: kiosk readiness and the inverted countdown."""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from keepmeout import daemon, lock_ui


class StudyStalledTests(unittest.TestCase):
    def test_new_boot_is_not_a_failure(self):
        self.assertIsNone(
            daemon.study_stalled(
                0.0, "old-boot", ready=False, failed=False,
                now=10_000, current_boot="new-boot",
            )
        )

    def test_same_boot_waits_inside_the_window(self):
        self.assertIsNone(
            daemon.study_stalled(
                1000.0, "boot", ready=False, failed=False,
                now=1030, current_boot="boot",
            )
        )

    def test_same_boot_falls_back_after_the_window(self):
        self.assertEqual(
            daemon.study_stalled(
                1000.0, "boot", ready=False, failed=False,
                now=1100, current_boot="boot",
            ),
            "did not render in time",
        )

    def test_ready_window_never_falls_back(self):
        self.assertIsNone(
            daemon.study_stalled(
                1000.0, "boot", ready=True, failed=False,
                now=99_999, current_boot="boot",
            )
        )

    def test_failed_unit_falls_back_immediately(self):
        self.assertEqual(
            daemon.study_stalled(
                1000.0, "boot", ready=False, failed=True,
                now=1001, current_boot="boot",
            ),
            "service failed",
        )


class CountdownColourTests(unittest.TestCase):
    def test_inverts_each_channel(self):
        self.assertEqual(lock_ui.invert_colour((245, 245, 245)), (10, 10, 10))
        self.assertEqual(lock_ui.invert_colour((31, 32, 33)), (224, 223, 222))

    def test_css_uses_the_inverted_pair(self):
        css = lock_ui.build_css((10, 10, 10), (230, 230, 230)).decode()
        self.assertIn("background-color: #0a0a0a", css)
        self.assertIn("color: #e6e6e6", css)

    def test_fallback_pair_is_not_pure(self):
        self.assertNotIn(0, lock_ui.FALLBACK_BG)
        self.assertNotIn(255, lock_ui.FALLBACK_FG)


if __name__ == "__main__":
    unittest.main()
