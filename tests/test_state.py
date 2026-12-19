"""Tests for the Keep Me Out state manager."""

import json
import os
import tempfile
import time
import unittest

from keepmeout import state


class DurationValidationTests(unittest.TestCase):
    def test_accepts_the_documented_presets(self):
        for seconds in (20 * 60, 60 * 60, 4 * 60 * 60):
            self.assertEqual(state.validate_duration(seconds), seconds)

    def test_mode_validation(self):
        for mode in (
            state.MODE_SHUTDOWN,
            state.MODE_LOCK,
            state.MODE_APP,
            state.MODE_STUDY,
        ):
            self.assertEqual(state.validate_mode(mode), mode)
        for mode in ("", "kiosk", None):
            with self.assertRaises(ValueError):
                state.validate_mode(mode)

    def test_kiosk_modes(self):
        self.assertEqual(
            state.LOCK_TARGET_MODES,
            (state.MODE_LOCK, state.MODE_APP, state.MODE_STUDY),
        )
        self.assertNotIn(state.MODE_SHUTDOWN, state.LOCK_TARGET_MODES)

    def test_rejects_more_than_twelve_hours(self):
        self.assertEqual(state.MAX_DURATION_SECONDS, 43200)
        with self.assertRaises(ValueError):
            state.validate_duration(43201)
        with self.assertRaises(ValueError):
            state.validate_duration(24 * 60 * 60)

    def test_rejects_non_positive_durations(self):
        for value in (0, -1, -3600):
            with self.assertRaises(ValueError):
                state.validate_duration(value)

    def test_rejects_non_numeric_durations(self):
        for value in ("soon", None, [1], float("inf")):
            with self.assertRaises(ValueError):
                state.validate_duration(value)


class StateTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.mkdtemp(prefix="keepmeout-test-")
        self.path = state.state_path(self.directory)

    def tearDown(self):
        if os.path.exists(self.path):
            os.unlink(self.path)
        os.rmdir(self.directory)

    def test_round_trip(self):
        timer = state.create_state(3600, now=1000.0)
        state.write_state(timer, self.path)
        loaded = state.read_state(self.path)
        self.assertIsNotNone(loaded)
        self.assertEqual(loaded.duration, 3600)
        self.assertEqual(loaded.deadline, 4600.0)
        self.assertEqual(loaded.started_at, 1000.0)
        self.assertEqual(loaded.mode, state.MODE_SHUTDOWN)

    def test_lock_mode_round_trip(self):
        timer = state.create_state(600, now=1000.0, mode=state.MODE_LOCK)
        state.write_state(timer, self.path)
        loaded = state.read_state(self.path)
        self.assertIsNotNone(loaded)
        self.assertEqual(loaded.mode, state.MODE_LOCK)
        self.assertEqual(loaded.duration, 600)

    def test_app_mode_round_trip(self):
        timer = state.create_state(600, now=1000.0, mode=state.MODE_APP)
        state.write_state(timer, self.path)
        loaded = state.read_state(self.path)
        self.assertIsNotNone(loaded)
        self.assertEqual(loaded.mode, state.MODE_APP)
        self.assertEqual(loaded.duration, 600)

    def test_version_one_state_defaults_to_shutdown(self):
        with open(self.path, "w", encoding="utf-8") as handle:
            json.dump(
                {
                    "version": 1,
                    "started_at": 0.0,
                    "duration": 60,
                    "deadline": 60.0,
                },
                handle,
            )
        loaded = state.read_state(self.path)
        self.assertIsNotNone(loaded)
        self.assertEqual(loaded.mode, state.MODE_SHUTDOWN)

    def test_invalid_mode_is_rejected(self):
        with open(self.path, "w", encoding="utf-8") as handle:
            json.dump(
                {
                    "version": 2,
                    "started_at": 0.0,
                    "duration": 60,
                    "deadline": 60.0,
                    "mode": "kiosk",
                },
                handle,
            )
        self.assertIsNone(state.read_state(self.path))

    def test_deadline_must_match_the_duration(self):
        with open(self.path, "w", encoding="utf-8") as handle:
            json.dump(
                {
                    "version": 2,
                    "started_at": 0.0,
                    "duration": 60,
                    "deadline": 999999.0,
                    "mode": "shutdown",
                },
                handle,
            )
        self.assertIsNone(state.read_state(self.path))

    def test_missing_file_reads_as_none(self):
        self.assertIsNone(state.read_state(self.path))

    def test_corrupt_file_reads_as_none(self):
        with open(self.path, "w", encoding="utf-8") as handle:
            handle.write("{not json")
        self.assertIsNone(state.read_state(self.path))

    def test_state_above_the_cap_is_rejected(self):
        with open(self.path, "w", encoding="utf-8") as handle:
            json.dump(
                {
                    "version": 1,
                    "started_at": 0.0,
                    "duration": 14401,
                    "deadline": 99999.0,
                },
                handle,
            )
        self.assertIsNone(state.read_state(self.path))

    def test_write_is_atomic_and_leaves_no_temporary_files(self):
        state.write_state(state.create_state(60, now=0.0), self.path)
        leftovers = [
            name
            for name in os.listdir(self.directory)
            if name != os.path.basename(self.path)
        ]
        self.assertEqual(leftovers, [])

    def test_write_replaces_the_previous_state(self):
        state.write_state(state.create_state(60, now=0.0), self.path)
        state.write_state(state.create_state(120, now=0.0), self.path)
        loaded = state.read_state(self.path)
        self.assertEqual(loaded.duration, 120)

    def test_clear_removes_the_file(self):
        state.write_state(state.create_state(60, now=0.0), self.path)
        self.assertTrue(state.clear_state(self.path))
        self.assertFalse(os.path.exists(self.path))
        self.assertFalse(state.clear_state(self.path))

    def test_remaining_counts_down(self):
        timer = state.create_state(3600, now=1000.0)
        self.assertEqual(timer.remaining_seconds(now=1000.0), 3600)
        self.assertEqual(timer.remaining_seconds(now=4600.0), 0)
        self.assertEqual(timer.remaining_seconds(now=9999.0), 0)

    def test_expiry(self):
        timer = state.create_state(3600, now=1000.0)
        self.assertFalse(timer.is_expired(now=4599.0))
        self.assertTrue(timer.is_expired(now=4600.0))

    def test_deadline_survives_a_reboot(self):
        timer = state.create_state(3600, now=1000.0)
        state.write_state(timer, self.path)
        # A reboot changes nothing but the wall clock.
        time.sleep(0.01)
        loaded = state.read_state(self.path)
        self.assertEqual(loaded.deadline, 4600.0)


class StateDirectoryTests(unittest.TestCase):
    def test_environment_override(self):
        previous = os.environ.get(state.STATE_DIR_ENV)
        os.environ[state.STATE_DIR_ENV] = "/tmp/keepmeout-example"
        try:
            self.assertEqual(state.state_dir(), "/tmp/keepmeout-example")
            self.assertEqual(
                state.state_path(), "/tmp/keepmeout-example/state.json"
            )
        finally:
            if previous is None:
                del os.environ[state.STATE_DIR_ENV]
            else:
                os.environ[state.STATE_DIR_ENV] = previous


if __name__ == "__main__":
    unittest.main()
