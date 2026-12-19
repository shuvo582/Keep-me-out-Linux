"""Tests for the YPT kiosk data bridge."""

import base64
import json
import os
import tempfile
import time
import unittest
from unittest import mock

from keepmeout import appmode


def jwt(expiry):
    payload = base64.urlsafe_b64encode(
        json.dumps({"exp": expiry}).encode("utf-8")
    ).decode("ascii").rstrip("=")
    return "header.%s.signature" % payload


def prefs(**overrides):
    data = {
        appmode.TOKEN_KEY: jwt(time.time() + 3600),
        appmode.LOGGED_OUT_KEY: False,
        appmode.PROFILE_KEY: json.dumps({"name": "study"}),
        "flutter.window_left": 10,
        "flutter.window_top": 20,
        appmode.SUBJECTS_KEY: json.dumps([{"id": 1, "title": "Math"}]),
    }
    data.update(overrides)
    return data


class AppModeTests(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp(prefix="keepmeout-appmode-")
        self.home = os.path.join(self.root, "home")
        self.kiosk = os.path.join(self.root, "kiosk")
        os.makedirs(self.home)
        # The suite may run as root on the real machine; pretend the test
        # account is the kiosk account so ownership checks match the fixtures.
        patched = mock.patch.object(
            appmode, "_kiosk_ids", return_value=(os.getuid(), os.getgid())
        )
        patched.start()
        self.addCleanup(patched.stop)

    def tearDown(self):
        import shutil

        shutil.rmtree(self.root, ignore_errors=True)

    def write_source(self, data):
        source = appmode.desky_data_dir(self.home)
        os.makedirs(source, exist_ok=True)
        path = appmode.preferences_path(source)
        with open(path, "w", encoding="utf-8") as handle:
            json.dump(data, handle)
        themes = os.path.join(source, "themes")
        os.makedirs(themes, exist_ok=True)
        with open(os.path.join(themes, "theme.json"), "w", encoding="utf-8") as handle:
            handle.write("{}\n")
        return source

    def read_kiosk(self):
        with open(
            appmode.preferences_path(self.kiosk),
            "r",
            encoding="utf-8",
        ) as handle:
            return json.load(handle)

    def test_prepare_copies_the_session_and_strips_window_state(self):
        source_data = prefs()
        self.write_source(source_data)
        appmode.prepare_kiosk_home(
            os.getuid(), kiosk_data=self.kiosk, home=self.home, binary=None
        )
        copied = self.read_kiosk()
        self.assertEqual(copied[appmode.TOKEN_KEY], source_data[appmode.TOKEN_KEY])
        self.assertNotIn("flutter.window_left", copied)
        self.assertNotIn("flutter.window_top", copied)
        self.assertTrue(
            os.path.isfile(
                os.path.join(
                    appmode.kiosk_data_dir(self.kiosk), "themes", "theme.json"
                )
            )
        )

    def test_prepare_refuses_a_signed_out_session(self):
        self.write_source(prefs(**{appmode.LOGGED_OUT_KEY: True}))
        with self.assertRaises(appmode.AppModeError):
            appmode.prepare_kiosk_home(
                os.getuid(), kiosk_data=self.kiosk, home=self.home, binary=None
            )
        self.assertFalse(os.path.exists(appmode.kiosk_data_dir(self.kiosk)))

    def test_prepare_refuses_a_missing_token(self):
        self.write_source(prefs(**{appmode.TOKEN_KEY: ""}))
        with self.assertRaises(appmode.AppModeError):
            appmode.prepare_kiosk_home(
                os.getuid(), kiosk_data=self.kiosk, home=self.home, binary=None
            )

    def test_prepare_refuses_an_expired_token(self):
        self.write_source(prefs(**{appmode.TOKEN_KEY: jwt(time.time() - 60)}))
        with self.assertRaises(appmode.AppModeError) as caught:
            appmode.prepare_kiosk_home(
                os.getuid(), kiosk_data=self.kiosk, home=self.home, binary=None
            )
        self.assertIn("expired", str(caught.exception))

    def test_prepare_refuses_a_missing_profile(self):
        self.write_source(prefs(**{appmode.PROFILE_KEY: ""}))
        with self.assertRaises(appmode.AppModeError):
            appmode.prepare_kiosk_home(
                os.getuid(), kiosk_data=self.kiosk, home=self.home, binary=None
            )

    def test_prepare_refuses_missing_desky_data(self):
        with self.assertRaises(appmode.AppModeError):
            appmode.prepare_kiosk_home(
                os.getuid(), kiosk_data=self.kiosk, home=self.home, binary=None
            )

    def test_collect_merges_offline_sessions_and_keeps_user_window_state(self):
        source = self.write_source(prefs())
        appmode.prepare_kiosk_home(
            os.getuid(), kiosk_data=self.kiosk, home=self.home, binary=None
        )
        kiosk_prefs = self.read_kiosk()
        kiosk_prefs["flutter.window_left"] = 999
        kiosk_prefs["flutter.desky_offline_study_sessions"] = ['{"id": "queued"}']
        with open(
            appmode.preferences_path(self.kiosk),
            "w",
            encoding="utf-8",
        ) as handle:
            json.dump(kiosk_prefs, handle)

        collected = appmode.collect_kiosk_home(
            os.getuid(), kiosk_data=self.kiosk, home=self.home
        )
        self.assertTrue(collected)
        with open(
            appmode.preferences_path(source), "r", encoding="utf-8"
        ) as handle:
            merged = json.load(handle)
        self.assertEqual(merged["flutter.window_left"], 10)
        self.assertEqual(
            merged["flutter.desky_offline_study_sessions"], ['{"id": "queued"}']
        )
        self.assertFalse(os.path.exists(self.kiosk))

    def test_prepare_refuses_a_symlinked_preferences_file(self):
        source = self.write_source(prefs())
        prefs_path = appmode.preferences_path(source)
        target = os.path.join(self.root, "other.json")
        with open(target, "w", encoding="utf-8") as handle:
            json.dump(prefs(), handle)
        os.unlink(prefs_path)
        os.symlink(target, prefs_path)
        with self.assertRaises(appmode.AppModeError):
            appmode.prepare_kiosk_home(
                os.getuid(), kiosk_data=self.kiosk, home=self.home, binary=None
            )

    def test_prepare_refuses_a_symlinked_data_directory(self):
        source = self.write_source(prefs())
        real = os.path.join(self.root, "real-desky")
        os.rename(source, real)
        os.symlink(real, source)
        with self.assertRaises(appmode.AppModeError):
            appmode.prepare_kiosk_home(
                os.getuid(), kiosk_data=self.kiosk, home=self.home, binary=None
            )

    def test_collect_refuses_a_symlinked_kiosk_preferences(self):
        self.write_source(prefs())
        appmode.prepare_kiosk_home(
            os.getuid(), kiosk_data=self.kiosk, home=self.home, binary=None
        )
        target = os.path.join(self.root, "kiosk-other.json")
        with open(target, "w", encoding="utf-8") as handle:
            json.dump(prefs(), handle)
        kiosk_prefs = appmode.preferences_path(self.kiosk)
        os.unlink(kiosk_prefs)
        os.symlink(target, kiosk_prefs)
        self.assertFalse(
            appmode.collect_kiosk_home(
                os.getuid(), kiosk_data=self.kiosk, home=self.home
            )
        )

    def test_login_problem_mentions_missing_desky_data(self):
        self.assertIn(
            "open Desky",
            appmode.login_problem(uid=os.getuid(), home=self.home, binary=None),
        )

    def test_login_problem_is_none_for_a_usable_session(self):
        self.write_source(prefs())
        self.assertIsNone(
            appmode.login_problem(uid=os.getuid(), home=self.home, binary=None)
        )

    def test_app_backend_defaults_to_wayland_without_a_config(self):
        self.assertEqual(
            appmode.app_backend(os.path.join(self.root, "missing")), "wayland"
        )

    def test_app_backend_rejects_a_symlink(self):
        target = os.path.join(self.root, "backend-target")
        with open(target, "w", encoding="utf-8") as handle:
            handle.write("wayland\n")
        link = os.path.join(self.root, "backend-link")
        os.symlink(target, link)
        with self.assertRaises(appmode.AppModeError):
            appmode.app_backend(link)

    def test_app_backend_rejects_a_directory(self):
        with self.assertRaises(appmode.AppModeError):
            appmode.app_backend(self.root)

    def test_app_backend_reads_a_root_owned_wayland_file(self):
        path = os.path.join(self.root, "backend")
        with open(path, "w", encoding="utf-8") as handle:
            handle.write("wayland\n")
        fake = os.stat_result((0o100644, 0, 0, 1, 0, 0, 8, 0, 0, 0))
        with mock.patch.object(appmode.os, "lstat", return_value=fake):
            self.assertEqual(appmode.app_backend(path), "wayland")

    def test_app_backend_rejects_an_unknown_value(self):
        path = os.path.join(self.root, "backend")
        with open(path, "w", encoding="utf-8") as handle:
            handle.write("xvfb\n")
        fake = os.stat_result((0o100644, 0, 0, 1, 0, 0, 5, 0, 0, 0))
        with mock.patch.object(appmode.os, "lstat", return_value=fake):
            with self.assertRaises(appmode.AppModeError):
                appmode.app_backend(path)

    def test_app_backend_rejects_a_writable_file(self):
        path = os.path.join(self.root, "backend")
        with open(path, "w", encoding="utf-8") as handle:
            handle.write("wayland\n")
        fake = os.stat_result((0o100666, 0, 0, 1, 0, 0, 8, 0, 0, 0))
        with mock.patch.object(appmode.os, "lstat", return_value=fake):
            with self.assertRaises(appmode.AppModeError):
                appmode.app_backend(path)


if __name__ == "__main__":
    unittest.main()
