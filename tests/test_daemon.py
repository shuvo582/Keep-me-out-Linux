"""Tests for the Keep Me Out daemon helpers."""

import os
import shutil
import tempfile
import unittest
from unittest import mock

from keepmeout import daemon, state


class ArmTimerTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.mkdtemp(prefix="keepmeout-test-")
        self.path = state.state_path(self.directory)

    def tearDown(self):
        shutil.rmtree(self.directory, ignore_errors=True)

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

    def test_dry_run_does_not_write_the_state(self):
        with mock.patch.object(daemon, "power_off") as power:
            code = daemon.arm_timer(60, self.path, dry_run=True)
        self.assertEqual(code, 0)
        self.assertFalse(power.called)
        self.assertIsNone(state.read_state(self.path))

    def test_arming_while_active_is_refused(self):
        state.write_state(state.create_state(600), self.path)
        with mock.patch.object(daemon, "power_off") as power:
            code = daemon.arm_timer(60, self.path)
        self.assertEqual(code, 4)
        self.assertFalse(power.called)
        self.assertEqual(state.read_state(self.path).duration, 600)

    def test_arming_lock_mode_starts_the_lock_target(self):
        with mock.patch.object(
            daemon, "get_default_target", return_value="graphical.target"
        ), mock.patch.object(daemon, "set_default_target") as set_default, \
                mock.patch.object(daemon, "start_lock_target") as start_lock, \
                mock.patch.object(daemon, "power_off") as power:
            code = daemon.arm_timer(
                60, self.path, mode=state.MODE_LOCK
            )
        self.assertEqual(code, 0)
        loaded = state.read_state(self.path)
        self.assertEqual(loaded.mode, state.MODE_LOCK)
        set_default.assert_called_once_with(daemon.LOCK_TARGET)
        self.assertTrue(start_lock.called)
        self.assertFalse(power.called)
        previous = os.path.join(self.directory, daemon.PREVIOUS_TARGET_FILENAME)
        with open(previous, "r", encoding="utf-8") as handle:
            self.assertEqual(handle.read().strip(), "graphical.target")

    def test_cancel_lock_is_refused(self):
        state.write_state(
            state.create_state(600, mode=state.MODE_LOCK), self.path
        )
        self.assertEqual(daemon.cancel_timer(self.path), 3)
        self.assertIsNotNone(state.read_state(self.path))

    def test_power_off_ignores_inhibitors(self):
        self.assertIn("--check-inhibitors=no", daemon.POWER_OFF_COMMAND)

    def test_state_file_is_refused_without_the_development_variable(self):
        with mock.patch.dict(os.environ, {}, clear=True):
            with self.assertRaises(SystemExit) as caught:
                daemon.main(["--status", "--state-file", self.path])
        self.assertEqual(caught.exception.code, 2)


class ExpiryTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.mkdtemp(prefix="keepmeout-test-")
        self.path = state.state_path(self.directory)

    def tearDown(self):
        shutil.rmtree(self.directory, ignore_errors=True)

    def test_an_expired_timer_is_cleared(self):
        timer = state.create_state(60, now=time_now() - 3600)
        state.write_state(timer, self.path)
        with mock.patch.object(daemon, "power_off") as power, \
                mock.patch.object(daemon, "lock_target_active", return_value=False):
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
        with mock.patch.object(daemon, "power_off") as power, \
                mock.patch.object(daemon, "lock_target_active", return_value=False):
            code = daemon.run_once(self.path)
        self.assertEqual(code, 0)
        self.assertFalse(power.called)


    def test_an_expired_lock_restores_the_target(self):
        timer = state.create_state(
            60, now=time_now() - 3600, mode=state.MODE_LOCK
        )
        state.write_state(timer, self.path)
        with mock.patch.object(daemon, "restore_default_target") as restore, \
                mock.patch.object(daemon, "lock_target_active", return_value=False):
            daemon.run_once(self.path)
        restore.assert_called_once_with(self.path)
        self.assertIsNone(state.read_state(self.path))

    def test_an_active_lock_starts_the_lock_target(self):
        state.write_state(
            state.create_state(600, mode=state.MODE_LOCK), self.path
        )
        with mock.patch.object(daemon, "lock_target_active", return_value=False), \
                mock.patch.object(
                    daemon, "get_default_target", return_value="graphical.target"
                ), mock.patch.object(daemon, "set_default_target"), \
                mock.patch.object(daemon, "start_lock_target") as start_lock, \
                mock.patch.object(daemon, "power_off") as power:
            daemon.run_once(self.path)
        self.assertTrue(start_lock.called)
        self.assertFalse(power.called)

    def test_no_state_restores_an_active_lock_target(self):
        with mock.patch.object(daemon, "lock_target_active", return_value=True), \
                mock.patch.object(daemon, "restore_default_target") as restore:
            daemon.run_once(self.path)
        restore.assert_called_once_with(self.path)


def time_now():
    import time

    return time.time()


if __name__ == "__main__":
    unittest.main()
