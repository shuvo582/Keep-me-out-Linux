"""Tests for the Keep Me Out daemon helpers."""

import os
import tempfile
import unittest
from unittest import mock

from keepmeout import daemon, state


class ArmTimerTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.mkdtemp(prefix="keepmeout-test-")
        self.path = state.state_path(self.directory)

    def tearDown(self):
        if os.path.exists(self.path):
            os.unlink(self.path)
        os.rmdir(self.directory)

    def test_arming_writes_the_state(self):
        with mock.patch.object(daemon, "wake_daemon", return_value=True):
            code = daemon.arm_timer(3600, self.path)
        self.assertEqual(code, 0)
        loaded = state.read_state(self.path)
        self.assertEqual(loaded.duration, 3600)

    def test_arming_above_the_cap_is_refused(self):
        with mock.patch.object(daemon, "power_off") as power:
            code = daemon.arm_timer(14401, self.path)
        self.assertEqual(code, 2)
        self.assertFalse(power.called)
        self.assertIsNone(state.read_state(self.path))

    def test_arming_powers_off_when_no_daemon_is_running(self):
        with mock.patch.object(daemon, "wake_daemon", return_value=False):
            with mock.patch.object(daemon, "power_off") as power:
                code = daemon.arm_timer(60, self.path)
        self.assertEqual(code, 0)
        self.assertTrue(power.called)

    def test_dry_run_does_not_power_off(self):
        with mock.patch.object(daemon, "wake_daemon", return_value=False):
            with mock.patch.object(daemon, "power_off") as power:
                daemon.arm_timer(60, self.path, dry_run=True)
        self.assertFalse(power.called)

    def test_cancel_clears_the_state(self):
        state.write_state(state.create_state(60), self.path)
        self.assertEqual(daemon.cancel_timer(self.path), 0)
        self.assertIsNone(state.read_state(self.path))


class ExpiryTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.mkdtemp(prefix="keepmeout-test-")
        self.path = state.state_path(self.directory)

    def tearDown(self):
        if os.path.exists(self.path):
            os.unlink(self.path)
        os.rmdir(self.directory)

    def test_an_expired_timer_is_cleared(self):
        timer = state.create_state(60, now=time_now() - 3600)
        state.write_state(timer, self.path)
        with mock.patch.object(daemon, "power_off") as power:
            daemon.run_once(self.path)
        self.assertFalse(power.called)
        self.assertIsNone(state.read_state(self.path))

    def test_an_active_timer_triggers_a_shutdown(self):
        state.write_state(state.create_state(3600), self.path)
        with mock.patch.object(daemon, "power_off") as power:
            daemon.run_once(self.path)
        self.assertTrue(power.called)

    def test_a_timer_longer_than_the_cap_is_ignored(self):
        # The state manager rejects an out of range duration on read, so a
        # tampered file is treated as "no timer" and never triggers a
        # shutdown. The daemon keeps its own check as a second layer.
        timer = state.create_state(3600)
        timer = state.TimerState(
            started_at=timer.started_at,
            duration=20000,
            deadline=timer.deadline,
        )
        state.write_state(timer, self.path)
        self.assertIsNone(state.read_state(self.path))
        with mock.patch.object(daemon, "power_off") as power:
            code = daemon.run_once(self.path)
        self.assertEqual(code, 0)
        self.assertFalse(power.called)


def time_now():
    import time

    return time.time()


if __name__ == "__main__":
    unittest.main()
