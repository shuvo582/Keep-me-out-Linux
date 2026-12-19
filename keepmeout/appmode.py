"""Helpers for running one whitelisted application under the lock target.

The YPT/Desky kiosk must start already logged in and must keep working with
no network. Desky stores its session token in ``shared_preferences.json`` and
queues study sessions offline, so the privileged helper copies that file into
a root-owned kiosk data directory before the lock starts and merges it back
afterwards.

The copy is deliberately narrow: only the app's own data directory is read.
Nothing else in the user's home is exposed to the kiosk user.
"""

from __future__ import annotations

import base64
import json
import logging
import os
import pwd
import shutil
import stat
import tempfile
import time
from typing import Any, Dict, Optional

#: Desky's application id, used as its directory name by shared_preferences.
DESKY_APP_ID = "com.desky.desky"
#: Directory below a user's home that holds the Desky data.
DESKY_DATA_SUBDIR = os.path.join(".local", "share", DESKY_APP_ID)
#: Home of the unprivileged account that runs the kiosk.
KIOSK_HOME = "/var/lib/keepmeout/ypt-home"
#: Desky data copied for the kiosk. Its parent is root-owned, so the kiosk
#: user cannot replace the directory with a symlink.
KIOSK_DATA = "/var/lib/keepmeout/ypt-data"
#: Account that runs the kiosk and owns :data:`KIOSK_HOME`.
KIOSK_USER = "yptkiosk"
#: The Desky executable the kiosk starts.
DESKY_BINARY = "/usr/lib/desky/desky"
#: Environment variable pkexec sets to the uid that invoked the helper.
PKEXEC_UID_ENV = "PKEXEC_UID"
#: Root-owned conffile that selects the kiosk display backend.
APP_BACKEND_CONFIG = "/etc/keepmeout/app-backend"
#: Supported values for :data:`APP_BACKEND_CONFIG`.
APP_BACKENDS = ("wayland", "x11")
#: X server cage starts on demand for the x11 backend.
XWAYLAND_BINARY = "/usr/bin/Xwayland"
#: Android package the study kiosk shows.
STUDY_PACKAGE = "com.livemcq.livemcq"
#: Waydroid userdata, relative to the invoking user's home.
WAYDROID_DATA_RELATIVE = ".local/share/waydroid/data"

TOKEN_KEY = "flutter.jwt_token"
LOGGED_OUT_KEY = "flutter.auth_logged_out"
PROFILE_KEY = "flutter.cached_user_profile"
SUBJECTS_KEY = "flutter.cached_subjects_data"
WINDOW_PREFIX = "flutter.window_"

#: Files copied besides shared_preferences.json.
EXTRA_FILES = ("libCachedImageData.json",)
EXTRA_DIRECTORIES = ("themes",)

LOG = logging.getLogger("keepmeoutd")


class AppModeError(RuntimeError):
    """Raised when the kiosk cannot be prepared safely."""


def invoking_uid() -> Optional[int]:
    """Return the uid that ran the helper through pkexec, if known."""
    raw = os.environ.get(PKEXEC_UID_ENV)
    if not raw:
        return None
    try:
        return int(raw)
    except (TypeError, ValueError):
        return None


def user_home(uid: int) -> str:
    """Return the home directory for *uid*."""
    return pwd.getpwuid(uid).pw_dir


def desky_data_dir(home: str) -> str:
    """Return the Desky data directory inside a user's *home*."""
    return os.path.join(home, DESKY_DATA_SUBDIR)


def kiosk_data_dir(kiosk_data: str = KIOSK_DATA) -> str:
    """Return the root-owned Desky data directory used by the kiosk."""
    return kiosk_data


def preferences_path(data_dir: str) -> str:
    """Return the shared_preferences.json path inside *data_dir*."""
    return os.path.join(data_dir, "shared_preferences.json")


def _is_within(root: str, path: str) -> bool:
    return path == root or path.startswith(root + os.sep)


def _safe_data_dir(
    home: str, uid: int, create: bool = False
) -> str:
    """Return the real Desky data directory, refusing symlink escapes.

    The privileged helper runs as root; a user-controlled symlink in the home
    must never redirect the copy or the merge outside that home.
    """
    home_real = os.path.realpath(home)
    data = desky_data_dir(home)
    if os.path.islink(data):
        raise AppModeError(
            "the Desky data directory is a symlink; refusing to follow it"
        )
    if not os.path.isdir(data):
        if not create:
            raise AppModeError(
                "Desky data was not found; open Desky once and sign in"
            )
        parent = os.path.dirname(data)
        if not os.path.isdir(parent):
            raise AppModeError("the Desky data parent directory is missing")
        if not _is_within(home_real, os.path.realpath(parent)):
            raise AppModeError(
                "the Desky data directory would be created outside the home"
            )
        os.mkdir(data)
        if os.geteuid() == 0:
            try:
                os.chown(data, uid, pwd.getpwuid(uid).pw_gid)
            except (OSError, KeyError):
                pass
    real = os.path.realpath(data)
    if not _is_within(home_real, real):
        raise AppModeError("the Desky data directory is outside the home")
    status = os.stat(real)
    if not stat.S_ISDIR(status.st_mode):
        raise AppModeError("the Desky data path is not a directory")
    if status.st_uid != uid:
        raise AppModeError(
            "the Desky data directory is not owned by the invoking user"
        )
    return real


def _safe_preferences(data_dir: str, uid: int) -> str:
    """Return a regular, user-owned shared_preferences.json, or raise."""
    path = preferences_path(data_dir)
    if os.path.islink(path):
        raise AppModeError(
            "the Desky preferences file is a symlink; refusing to follow it"
        )
    try:
        status = os.stat(path)
    except FileNotFoundError:
        raise
    if not stat.S_ISREG(status.st_mode):
        raise AppModeError("the Desky preferences path is not a regular file")
    if status.st_uid != uid:
        raise AppModeError(
            "the Desky preferences file is not owned by the invoking user"
        )
    return path


def read_preferences(path: str) -> Dict[str, Any]:
    """Load a Desky preferences file, rejecting anything but a JSON object."""
    with open(path, "r", encoding="utf-8") as handle:
        data = json.load(handle)
    if not isinstance(data, dict):
        raise ValueError("preferences must be a JSON object")
    return data


def validate_preferences(data: Dict[str, Any], now: Optional[float] = None) -> None:
    """Raise :class:`AppModeError` unless *data* has a usable YPT session."""
    if data.get(LOGGED_OUT_KEY) is True:
        raise AppModeError(
            "Desky is signed out; open Desky and sign in before using YPT-only mode"
        )
    token = data.get(TOKEN_KEY)
    if not isinstance(token, str) or not token.strip():
        raise AppModeError(
            "Desky has no saved session; open Desky and sign in before using "
            "YPT-only mode"
        )
    if _token_expired(token, now):
        raise AppModeError(
            "Desky's saved session has expired; open Desky and sign in again"
        )
    if not data.get(PROFILE_KEY):
        raise AppModeError(
            "Desky has no cached profile; open Desky once while online before "
            "using YPT-only mode"
        )


def app_backend(config: str = APP_BACKEND_CONFIG) -> str:
    """Return the kiosk display backend, validating the root-owned conffile.

    The kiosk script enforces the same rules; this copy lets the UI and the
    privileged arm path reject a bad configuration before the timer starts.
    """
    try:
        info = os.lstat(config)
    except FileNotFoundError:
        return "wayland"
    except OSError as exc:
        raise AppModeError(f"cannot read {config}: {exc}") from exc
    if stat.S_ISLNK(info.st_mode) or not stat.S_ISREG(info.st_mode):
        raise AppModeError(f"{config} must be a regular file, not a symlink")
    if info.st_uid != 0 or info.st_gid != 0:
        raise AppModeError(f"{config} must be owned by root:root")
    if info.st_mode & 0o022:
        raise AppModeError(f"{config} must not be writable by group or others")
    try:
        with open(config, "r", encoding="utf-8") as handle:
            value = handle.read().strip().lower()
    except OSError as exc:
        raise AppModeError(f"cannot read {config}: {exc}") from exc
    if value not in APP_BACKENDS:
        raise AppModeError(f"{config} must contain 'wayland' or 'x11'")
    if value == "x11" and not os.path.isfile(XWAYLAND_BINARY):
        raise AppModeError(
            "the x11 kiosk backend needs Xwayland; install the xwayland package"
        )
    return value


def study_problem(
    uid: Optional[int] = None,
    home: Optional[str] = None,
    binary: str = DESKY_BINARY,
) -> Optional[str]:
    """Return why the study kiosk cannot start, or ``None`` when it can.

    The study kiosk runs the invoking user's own Waydroid session and Desky
    data, so the checks are: Desky installed, Waydroid userdata present, and
    (when running as root) LiveMCQ installed inside that userdata.
    """
    if not os.path.isfile(binary):
        return (
            "Desky is not installed; install the Desky .deb before using "
            "the study kiosk."
        )
    target_uid = os.getuid() if uid is None else uid
    try:
        source_home = user_home(target_uid) if home is None else home
    except KeyError:
        return "The kiosk user could not be resolved."
    data_dir = os.path.join(source_home, WAYDROID_DATA_RELATIVE)
    if not os.path.isdir(data_dir):
        return (
            "Waydroid userdata was not found. Start LiveMCQ in Waydroid once "
            "before using the study kiosk."
        )
    if os.geteuid() == 0:
        package_dir = os.path.join(data_dir, "data", STUDY_PACKAGE)
        if not os.path.isdir(package_dir):
            return (
                "LiveMCQ is not installed in Waydroid; install %s first."
                % STUDY_PACKAGE
            )
    return None


def login_problem(
    uid: Optional[int] = None,
    now: Optional[float] = None,
    home: Optional[str] = None,
    binary: Optional[str] = DESKY_BINARY,
) -> Optional[str]:
    """Return a user-facing reason the kiosk cannot start logged in, or None.

    The unprivileged window calls this to fail early. The privileged helper
    validates again; this is only a friendlier message.
    """
    if binary is not None and not os.path.isfile(binary):
        return "Desky is not installed; install the Desky .deb before using YPT-only mode."
    try:
        app_backend()
    except AppModeError as exc:
        return str(exc)
    target_uid = os.getuid() if uid is None else uid
    try:
        source_home = user_home(target_uid) if home is None else home
        source = _safe_data_dir(source_home, target_uid)
        data = read_preferences(_safe_preferences(source, target_uid))
    except FileNotFoundError:
        return (
            "Desky data was not found. Open Desky once and sign in before "
            "using YPT-only mode."
        )
    except AppModeError as exc:
        return str(exc)
    except (OSError, ValueError, KeyError):
        return "Desky preferences could not be read; open Desky once and try again."
    try:
        validate_preferences(data, now)
    except AppModeError as exc:
        return str(exc)
    return None


def prepare_kiosk_home(
    uid: int,
    kiosk_data: str = KIOSK_DATA,
    home: Optional[str] = None,
    now: Optional[float] = None,
    binary: Optional[str] = DESKY_BINARY,
) -> str:
    """Copy the user's Desky data into the kiosk data directory.

    Returns the data directory. Raises :class:`AppModeError` when the source
    is missing, logged out or otherwise unusable.
    """
    if binary is not None and not os.path.isfile(binary):
        raise AppModeError(
            "Desky is not installed; install the Desky .deb before using "
            "YPT-only mode"
        )
    app_backend()
    if _kiosk_ids()[0] is None and os.geteuid() == 0:
        raise AppModeError(
            "the yptkiosk account is missing; reinstall Keep Me Out"
        )
    source_home = user_home(uid) if home is None else home
    source = _safe_data_dir(source_home, uid)
    try:
        data = read_preferences(_safe_preferences(source, uid))
    except FileNotFoundError:
        raise AppModeError(
            "Desky data was not found; open Desky once and sign in before "
            "using YPT-only mode"
        )
    except (OSError, ValueError) as exc:
        raise AppModeError("could not read the Desky preferences: %s" % exc)
    validate_preferences(data, now)

    cleaned = {
        key: value
        for key, value in data.items()
        if not key.startswith(WINDOW_PREFIX)
    }
    if os.path.islink(kiosk_data):
        raise AppModeError("the kiosk data directory is a symlink")
    if os.path.exists(kiosk_data) and not os.path.isdir(kiosk_data):
        raise AppModeError("the kiosk data path is not a directory")
    shutil.rmtree(kiosk_data, ignore_errors=True)
    os.makedirs(os.path.dirname(kiosk_data), exist_ok=True)
    os.mkdir(kiosk_data, 0o700)
    _atomic_write_json(preferences_path(kiosk_data), cleaned, mode=0o600)
    _copy_extras(source, kiosk_data)
    _chown_tree(kiosk_data, *_kiosk_ids())
    return kiosk_data


def collect_kiosk_home(
    uid: int,
    kiosk_data: str = KIOSK_DATA,
    home: Optional[str] = None,
) -> bool:
    """Merge the kiosk's Desky data back into the real user's data.

    The kiosk copy is removed after a successful merge so a second copy of the
    session token does not linger. Returns ``True`` when data was merged.
    """
    kiosk_uid = _kiosk_ids()[0]
    if kiosk_uid is None:
        kiosk_uid = os.getuid()
    if os.path.islink(kiosk_data) or not os.path.isdir(kiosk_data):
        return False
    status = os.stat(kiosk_data)
    if status.st_uid != kiosk_uid:
        LOG.debug("refusing to merge a kiosk directory with the wrong owner")
        return False
    source_prefs = preferences_path(kiosk_data)
    if not os.path.exists(source_prefs):
        return False
    try:
        kiosk_prefs = read_preferences(
            _safe_preferences(kiosk_data, kiosk_uid)
        )
    except (OSError, ValueError, AppModeError):
        return False

    target_home = user_home(uid) if home is None else home
    try:
        destination = _safe_data_dir(target_home, uid, create=True)
    except AppModeError:
        return False
    try:
        user_data = read_preferences(_safe_preferences(destination, uid))
    except (OSError, ValueError, AppModeError):
        user_data = {}

    merged = dict(user_data)
    for key, value in kiosk_prefs.items():
        if key.startswith(WINDOW_PREFIX):
            continue
        merged[key] = value

    try:
        record = pwd.getpwuid(uid)
        owner = (record.pw_uid, record.pw_gid)
    except KeyError:
        owner = (None, None)
    _atomic_write_json(
        preferences_path(destination),
        merged,
        mode=0o600,
        owner=owner,
    )
    _copy_extras(kiosk_data, destination)
    if owner[0] is not None:
        _chown_tree(destination, owner[0], owner[1])
    shutil.rmtree(kiosk_data, ignore_errors=True)
    return True


def _token_expired(token: str, now: Optional[float] = None) -> bool:
    """Return True only when a JWT-style token carries a past ``exp``."""
    parts = token.split(".")
    if len(parts) != 3:
        return False
    try:
        payload = parts[1] + "=" * (-len(parts[1]) % 4)
        decoded = json.loads(
            base64.urlsafe_b64decode(payload.encode("ascii")).decode("utf-8")
        )
    except (ValueError, UnicodeError, json.JSONDecodeError):
        return False
    expiry = decoded.get("exp")
    if not isinstance(expiry, (int, float)):
        return False
    return expiry <= (time.time() if now is None else now)


def _copy_extras(source: str, destination: str) -> None:
    source_real = os.path.realpath(source)
    destination_real = os.path.realpath(destination)
    for name in EXTRA_DIRECTORIES:
        source_path = os.path.join(source, name)
        target_path = os.path.join(destination, name)
        if os.path.islink(source_path):
            continue
        if not _is_within(source_real, os.path.realpath(source_path)):
            continue
        if os.path.islink(target_path):
            os.unlink(target_path)
        if os.path.exists(target_path) and not os.path.isdir(target_path):
            continue
        if os.path.isdir(target_path) and not _is_within(
            destination_real, os.path.realpath(target_path)
        ):
            continue
        if os.path.isdir(source_path):
            shutil.copytree(
                source_path,
                target_path,
                dirs_exist_ok=True,
                symlinks=True,
            )
    for name in EXTRA_FILES:
        source_path = os.path.join(source, name)
        target_path = os.path.join(destination, name)
        if os.path.islink(source_path) or not os.path.isfile(source_path):
            continue
        if not _is_within(source_real, os.path.realpath(source_path)):
            continue
        if os.path.islink(target_path):
            os.unlink(target_path)
        if os.path.isdir(target_path):
            continue
        if not _is_within(
            destination_real, os.path.realpath(os.path.dirname(target_path))
        ):
            continue
        shutil.copy2(source_path, target_path, follow_symlinks=False)


def _atomic_write_json(
    path: str,
    data: Dict[str, Any],
    mode: int = 0o600,
    owner: tuple = (None, None),
) -> None:
    directory = os.path.dirname(os.path.abspath(path))
    os.makedirs(directory, exist_ok=True)
    payload = json.dumps(data, indent=2, sort_keys=True) + "\n"
    handle_fd, temporary = tempfile.mkstemp(
        dir=directory, prefix=".desky-", suffix=".tmp"
    )
    try:
        with os.fdopen(handle_fd, "w", encoding="utf-8") as handle:
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        os.chmod(temporary, mode)
        if owner[0] is not None and os.geteuid() == 0:
            os.chown(temporary, owner[0], owner[1])
        os.replace(temporary, path)
        temporary = None
    finally:
        if temporary is not None:
            try:
                os.unlink(temporary)
            except OSError:
                pass
    _fsync_directory(directory)


def _fsync_directory(directory: str) -> None:
    flags = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0)
    try:
        directory_fd = os.open(directory, flags)
    except OSError:
        return
    try:
        os.fsync(directory_fd)
    except OSError:
        pass
    finally:
        os.close(directory_fd)


def _kiosk_ids() -> tuple:
    try:
        record = pwd.getpwnam(KIOSK_USER)
    except KeyError:
        return (None, None)
    return (record.pw_uid, record.pw_gid)


def _chown_tree(root: str, uid: Optional[int], gid: Optional[int]) -> None:
    if uid is None or gid is None or os.geteuid() != 0:
        return
    for current, directories, files in os.walk(root):
        for name in directories + files:
            try:
                os.chown(os.path.join(current, name), uid, gid)
            except OSError:
                continue
    try:
        os.chown(root, uid, gid)
    except OSError:
        pass
