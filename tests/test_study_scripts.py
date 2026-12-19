"""Regression guards for the study kiosk launch and window helpers."""

import os
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PACKAGING = os.path.join(ROOT, "packaging", "keepmeout")


def read_script(name):
    with open(os.path.join(PACKAGING, name), encoding="utf-8") as handle:
        return handle.read()


class StudySessionTests(unittest.TestCase):
    def test_installs_the_waydroid_pre_launch_hook(self):
        script = read_script("study-session")
        self.assertIn("keepmeout-study-bin", script)
        self.assertIn("study-waydroid", script)
        self.assertIn('PATH="$shim_dir:', script)

    def test_uses_the_typed_motif_helper_instead_of_xprop(self):
        script = read_script("study-session")
        self.assertIn("kiosk-hints", script)
        # xprop writes _MOTIF_WM_HINTS as CARDINAL, which xfwm4 ignores.
        self.assertNotIn("xprop -id", script)


class StudyWaydroidTests(unittest.TestCase):
    def test_prepares_a_fresh_offline_app(self):
        script = read_script("study-waydroid")
        self.assertIn("am force-stop", script)
        self.assertIn("airplane-mode enable", script)
        self.assertIn("for iface in eth0 wlan0", script)
        self.assertIn('ip link set "$iface" down', script)
        self.assertIn('exec "$REAL_WAYDROID" "$@"', script)

    def test_logs_the_installed_version(self):
        script = read_script("study-waydroid")
        self.assertIn("dumpsys package", script)
        self.assertIn("installed version", script)


class KioskHintsTests(unittest.TestCase):
    def test_writes_the_motif_type_not_cardinal(self):
        script = read_script("kiosk-hints")
        self.assertIn("intern_atom(\"_MOTIF_WM_HINTS\")", script)
        self.assertIn("change_property(motif, motif, 32", script)


if __name__ == "__main__":
    unittest.main()
