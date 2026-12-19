"""The kiosk gate must refuse a screen without a matching, live timer."""

import json
import os
import subprocess
import sys
import tempfile
import time
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPT = os.path.join(ROOT, "packaging", "keepmeout", "require-timer")


class RequireTimerTests(unittest.TestCase):
    def setUp(self):
        self.state_dir = tempfile.mkdtemp(prefix="keepmeout-gate-")
        self.env = dict(os.environ)
        self.env["KEEPMEOUT_STATE_DIR"] = self.state_dir
        self.env["PYTHONPATH"] = ROOT

    def tearDown(self):
        import shutil

        shutil.rmtree(self.state_dir, ignore_errors=True)

    def write(self, mode, deadline):
        now = time.time()
        data = {
            "version": 2,
            "mode": mode,
            "duration": int(deadline - now),
            "started_at": now,
            "deadline": deadline,
        }
        with open(os.path.join(self.state_dir, "state.json"), "w") as handle:
            json.dump(data, handle)

    def run_gate(self, mode):
        return subprocess.run(
            [sys.executable, SCRIPT, mode],
            env=self.env,
            capture_output=True,
            text=True,
        )

    def test_refuses_without_state(self):
        result = self.run_gate("lock")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("no timer armed", result.stderr)

    def test_refuses_expired(self):
        self.write("lock", time.time() - 5)
        self.assertNotEqual(self.run_gate("lock").returncode, 0)

    def test_refuses_wrong_mode(self):
        self.write("app", time.time() + 600)
        result = self.run_gate("study")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("not", result.stderr)

    def test_accepts_matching_live_timer(self):
        self.write("study", time.time() + 600)
        self.assertEqual(self.run_gate("study").returncode, 0)


if __name__ == "__main__":
    unittest.main()
