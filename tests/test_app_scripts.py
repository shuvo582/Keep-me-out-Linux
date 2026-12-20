"""Regression guards for the YPT kiosk cold-boot startup helpers."""

import os
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PACKAGING = os.path.join(ROOT, "packaging", "keepmeout")


def read_script(name):
    with open(os.path.join(PACKAGING, name), encoding="utf-8") as handle:
        return handle.read()


class WaitForDrmTests(unittest.TestCase):
    def test_waits_for_a_real_card_registered_with_logind(self):
        script = read_script("wait-for-drm")
        self.assertIn("udevadm settle", script)
        self.assertIn("simple*", script)
        self.assertIn("loginctl seat-status seat0", script)
        self.assertIn("/dev/dri/", script)


class AppSessionTests(unittest.TestCase):
    def test_supervises_cage_until_the_ready_marker_appears(self):
        script = read_script("app-session")
        self.assertIn("KEEPMEOUT_READY_MARKER", script)
        self.assertIn("/usr/bin/cage", script)
        self.assertIn("did not start within", script)

    def test_ypt_kiosk_writes_the_ready_marker_before_bwrap(self):
        script = read_script("ypt-kiosk")
        marker = script.index("KEEPMEOUT_READY_MARKER")
        exec_index = script.index('exec bwrap "$@"')
        self.assertLess(marker, exec_index)


class EnforceMaskTests(unittest.TestCase):
    def test_does_not_remask_on_every_poll(self):
        for name in ("app-enforce", "study-enforce"):
            script = read_script(name)
            self.assertIn('[ ! -L "/run/systemd/system/$unit" ]', script)


if __name__ == "__main__":
    unittest.main()
