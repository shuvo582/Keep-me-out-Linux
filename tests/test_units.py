"""Regression guards for the shipped systemd units."""

import os
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
UNITS = os.path.join(ROOT, "packaging", "systemd")


def read_unit(name):
    with open(os.path.join(UNITS, name), encoding="utf-8") as handle:
        return handle.read()


class StudyUnitTests(unittest.TestCase):
    def test_stdin_is_the_virtual_console(self):
        # Xorg.wrap checks fds 0-2 for a character device with major 4 and
        # otherwise refuses with "Only console users are allowed to run the
        # X server". TTYPath alone leaves stdin on /dev/null.
        unit = read_unit("keepmeout-study-ui.service")
        self.assertIn("TTYPath=/dev/tty1", unit)
        self.assertIn("StandardInput=tty", unit)

    def test_no_capabilities_survive_into_bubblewrap(self):
        # A tty stdin makes systemd keep CAP_WAKE_ALARM on the session, and
        # bubblewrap then refuses to run Desky/YPT.
        unit = read_unit("keepmeout-study-ui.service")
        self.assertIn("CapabilityBoundingSet=\n", unit)

    def test_starts_after_the_daemon_wrote_its_run_files(self):
        # The User= drop-in and study-deadline live in /run and are recreated
        # by keepmeoutd on every boot.
        unit = read_unit("keepmeout-study-ui.service")
        self.assertIn("After=", unit)
        after = [line for line in unit.splitlines() if line.startswith("After=")]
        self.assertTrue(any("keepmeoutd.service" in line for line in after))

    def test_waits_for_the_drm_card_before_starting_xorg(self):
        unit = read_unit("keepmeout-study-ui.service")
        self.assertIn("/usr/lib/keepmeout/wait-for-drm", unit)


class AppUnitTests(unittest.TestCase):
    def test_waits_for_drm_and_uses_the_supervisor(self):
        unit = read_unit("keepmeout-app-ui.service")
        self.assertIn("/usr/lib/keepmeout/wait-for-drm", unit)
        self.assertIn("ExecStart=/usr/lib/keepmeout/app-session", unit)

    def test_starts_after_daemon_logind_and_plymouth(self):
        unit = read_unit("keepmeout-app-ui.service")
        after = [line for line in unit.splitlines() if line.startswith("After=")]
        self.assertTrue(any("keepmeoutd.service" in line for line in after))
        self.assertTrue(any("systemd-logind.service" in line for line in after))
        self.assertTrue(any("plymouth-quit.service" in line for line in after))

    def test_lock_kiosk_also_waits_for_drm(self):
        unit = read_unit("keepmeout-lock-ui.service")
        self.assertIn("/usr/lib/keepmeout/wait-for-drm", unit)


if __name__ == "__main__":
    unittest.main()
