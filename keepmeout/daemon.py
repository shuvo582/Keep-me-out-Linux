"""Early boot daemon that enforces the selected mode until a timer expires.

The daemon starts before any user session, watches the state file written by
the UI, and either powers the machine off or starts the full-screen lock
target. It re-checks on every boot, so powering the machine back on during an
active timer returns to the same mode as soon as the system is up.

The daemon is intentionally conservative: it only ever *adds* enforcement, it
never removes a timer early, and it never blocks the boot for long.

The same binary doubles as the privileged helper the GTK front end reaches
through ``pkexec``: ``--arm <seconds> --mode <mode>`` and ``--cancel`` write
the state file. Shutdown mode wakes this daemon; lock mode selects and starts
the lock target.
"""

from __future__ import annotations

import argparse
import logging
import os
import pwd
import re
import select
import signal
import subprocess
import sys
import tempfile
import time
from typing import Optional

from . import appmode
from . import state as state_module
from .state import MAX_DURATION_SECONDS, TimerState

LOG = logging.getLogger("keepmeoutd")

#: Path of the binary used to power the machine off. Inhibitors are ignored:
#: an unprivileged user can otherwise hold a block inhibitor forever.
POWER_OFF_COMMAND = ("systemctl", "--check-inhibitors=no", "poweroff")
#: Service unit used to wake a running daemon and to power off.
SERVICE_NAME = "keepmeoutd.service"
#: Target that shows the full-screen lock screen and blocks normal logins.
LOCK_TARGET = "keepmeout-lock.target"
#: Target that shows only the whitelisted application (app mode).
APP_TARGET = "keepmeout-app.target"
#: Target that shows the offline study kiosk (Desky + LiveMCQ).
STUDY_TARGET = "keepmeout-study.target"
#: Every target this daemon may select; none may be restored as "previous".
KIOSK_TARGETS = (LOCK_TARGET, APP_TARGET, STUDY_TARGET)
#: Target restored when a lock timer expires or is cancelled.
DEFAULT_TARGET_FALLBACK = "graphical.target"
#: File holding the target that was active before the lock target was chosen.
PREVIOUS_TARGET_FILENAME = "previous-target"
#: File holding the uid whose Desky data was copied into the app kiosk.
APP_OWNER_FILENAME = "app-owner"
#: Unit running the single-application kiosk (stopped when the timer ends).
APP_UI_UNIT = "keepmeout-app-ui.service"
#: Marker the app session writes once cage started Desky.
APP_READY_MARKER = "/run/user/%d/keepmeout-app-ready"
#: Sidecar recording when the app target was started, and on which boot.
APP_STARTED_FILENAME = "app-started-at"
#: How long the app kiosk may run without rendering before falling back.
APP_READY_TIMEOUT_SECONDS = 60
#: Helper that terminates logins while the app kiosk is active.
APP_ENFORCE_SCRIPT = "/usr/lib/keepmeout/app-enforce"
#: Helper that terminates logins while the study kiosk is active.
STUDY_ENFORCE_SCRIPT = "/usr/lib/keepmeout/study-enforce"
#: Unit running the study kiosk's X session (stopped when the timer ends).
STUDY_UI_UNIT = "keepmeout-study-ui.service"
#: Runtime drop-in that selects the invoking user for the study kiosk.
STUDY_USER_DROPIN = "/run/systemd/system/%s.d/10-user.conf" % STUDY_UI_UNIT
#: Read-only deadline file for the study kiosk's countdown window.
STUDY_DEADLINE_FILE = "/run/keepmeout/study-deadline"
#: Marker the study session writes once the first window is on screen.
STUDY_READY_MARKER = "/run/user/%d/keepmeout-study-ready"
#: How long the study kiosk may run without rendering before falling back.
STUDY_READY_TIMEOUT_SECONDS = 90
#: Sidecar recording when the study target was started.
STUDY_STARTED_FILENAME = "study-started-at"
#: Kernel boot id, so a reboot does not look like a stalled kiosk.
BOOT_ID_FILE = "/proc/sys/kernel/random/boot_id"
#: Units masked at runtime so logind cannot spawn a getty during app mode.
GETTY_UNITS = ("getty@.service", "autovt@.service", "serial-getty@.service")
#: How long to wait for systemd to reach a usable state before acting.
BOOT_GRACE_SECONDS = 5
#: Polling interval while a timer is running.
POLL_INTERVAL_SECONDS = 5
#: Minimum delay between two power off attempts, so a failing shutdown does
#: not turn into a tight loop.
POWER_OFF_RETRY_SECONDS = 30
#: Timeout for the power off command, so a stuck systemctl cannot hang the daemon.
POWER_OFF_TIMEOUT_SECONDS = 30
#: Timeout for the other systemctl calls.
SYSTEMCTL_TIMEOUT_SECONDS = 20
#: Signal used to make a running daemon re-check the state immediately.
WAKE_SIGNAL = signal.SIGUSR1
#: A valid systemd target name: no shell metacharacters, no paths.
_TARGET_PATTERN = re.compile(r"^[A-Za-z0-9_.@-]+\.target$")


class PowerOffError(RuntimeError):
    """Raised when the power off request could not be delivered."""


class SystemdError(RuntimeError):
    """Raised when a systemd target operation could not be completed."""


def _run(command, timeout=None) -> subprocess.CompletedProcess:
    return subprocess.run(
        list(command),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        timeout=timeout,
    )


def power_off(dry_run: bool = False) -> None:
    """Request an immediate shutdown of the machine."""
    command = list(POWER_OFF_COMMAND)
    LOG.info("requesting shutdown: %s", " ".join(command))
    if dry_run:
        return
    try:
        result = _run(command, timeout=POWER_OFF_TIMEOUT_SECONDS)
    except FileNotFoundError as exc:
        raise PowerOffError("systemctl is not available: %s" % exc)
    except subprocess.TimeoutExpired:
        raise PowerOffError("systemctl poweroff timed out")
    except OSError as exc:
        raise PowerOffError("could not run systemctl: %s" % exc)
    if result.returncode != 0:
        detail = result.stderr.decode("utf-8", "replace").strip()
        raise PowerOffError(
            "systemctl poweroff failed (%s): %s" % (result.returncode, detail)
        )


def _power_off_fallback(reason: str) -> None:
    """Power off when the lock target cannot be enforced."""
    LOG.error("%s; powering the machine off instead", reason)
    try:
        power_off()
    except PowerOffError as exc:
        LOG.error("could not power off: %s", exc)


def wake_daemon() -> bool:
    """Ask a running daemon to re-check the state immediately.

    Returns ``True`` when the signal was delivered.
    """
    try:
        result = _run(
            ("systemctl", "kill", "--signal=%s" % WAKE_SIGNAL.name, SERVICE_NAME),
            timeout=SYSTEMCTL_TIMEOUT_SECONDS,
        )
    except (OSError, subprocess.TimeoutExpired):
        return False
    return result.returncode == 0


def _safe_target(target: str) -> str:
    """Return a validated target name, or the graphical fallback."""
    candidate = (target or "").strip()
    if _TARGET_PATTERN.match(candidate):
        return candidate
    return DEFAULT_TARGET_FALLBACK


def _kiosk_target(mode: str) -> str:
    """Return the systemd target that enforces *mode*."""
    if mode == state_module.MODE_APP:
        return APP_TARGET
    if mode == state_module.MODE_STUDY:
        return STUDY_TARGET
    return LOCK_TARGET


def _default_target_before_lock() -> str:
    """Return the target to restore after a kiosk timer.

    If the current default is already a kiosk target (for example after a
    stale lock), restore the graphical target instead of looping.
    """
    current = get_default_target()
    if current in KIOSK_TARGETS:
        return DEFAULT_TARGET_FALLBACK
    return current


def get_default_target() -> str:
    """Return the current systemd default target, or a safe fallback."""
    try:
        result = _run(
            ("systemctl", "get-default"), timeout=SYSTEMCTL_TIMEOUT_SECONDS
        )
    except (OSError, subprocess.TimeoutExpired):
        return DEFAULT_TARGET_FALLBACK
    if result.returncode != 0:
        return DEFAULT_TARGET_FALLBACK
    return _safe_target(result.stdout.decode("utf-8", "replace"))


def set_default_target(target: str) -> None:
    """Persist *target* as the next boot target."""
    selected = _safe_target(target)
    try:
        result = _run(
            ("systemctl", "set-default", selected),
            timeout=SYSTEMCTL_TIMEOUT_SECONDS,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise SystemdError("could not set default target: %s" % exc)
    if result.returncode != 0:
        detail = result.stderr.decode("utf-8", "replace").strip()
        raise SystemdError(
            "systemctl set-default failed (%s): %s"
            % (result.returncode, detail)
        )


def isolate_target(target: str) -> None:
    """Switch the running system to *target* without blocking."""
    selected = _safe_target(target)
    try:
        result = _run(
            ("systemctl", "--no-block", "isolate", selected),
            timeout=SYSTEMCTL_TIMEOUT_SECONDS,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise SystemdError("could not isolate %s: %s" % (selected, exc))
    if result.returncode != 0:
        detail = result.stderr.decode("utf-8", "replace").strip()
        raise SystemdError(
            "systemctl isolate %s failed (%s): %s"
            % (selected, result.returncode, detail)
        )


def _target_active(target: str) -> bool:
    """Return whether *target* is currently active."""
    try:
        result = _run(
            ("systemctl", "is-active", "--quiet", target),
            timeout=SYSTEMCTL_TIMEOUT_SECONDS,
        )
    except (OSError, subprocess.TimeoutExpired):
        return False
    return result.returncode == 0


def _start_target(target: str) -> None:
    """Start *target*. Its Conflicts stop getty, the DM and SSH."""
    try:
        result = _run(
            ("systemctl", "--no-block", "start", target),
            timeout=SYSTEMCTL_TIMEOUT_SECONDS,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise SystemdError("could not start %s: %s" % (target, exc))
    if result.returncode != 0:
        detail = result.stderr.decode("utf-8", "replace").strip()
        raise SystemdError(
            "could not start %s (%s): %s"
            % (target, result.returncode, detail)
        )


def start_lock_target() -> None:
    """Start the lock target."""
    _start_target(LOCK_TARGET)


def start_app_target() -> None:
    """Start the single-application kiosk target."""
    _start_target(APP_TARGET)


def start_study_target() -> None:
    """Start the YPT + LiveMCQ study kiosk target."""
    _start_target(STUDY_TARGET)


def lock_target_active() -> bool:
    """Return whether the lock target is currently active."""
    return _target_active(LOCK_TARGET)


def app_target_active() -> bool:
    """Return whether the app kiosk target is currently active."""
    return _target_active(APP_TARGET)


def study_target_active() -> bool:
    """Return whether the study kiosk target is currently active."""
    return _target_active(STUDY_TARGET)


def _stop_app_ui() -> None:
    """Stop the kiosk application and wait for it to exit.

    Only the UI unit is stopped, not the target: the target Wants this
    daemon, so stopping the target from inside the daemon would stop the
    daemon before it can merge the data and restore the normal target.
    """
    try:
        result = _run(
            ("systemctl", "stop", APP_UI_UNIT),
            timeout=SYSTEMCTL_TIMEOUT_SECONDS,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        LOG.error("could not stop the YPT kiosk application: %s", exc)
        return
    if result.returncode != 0:
        detail = result.stderr.decode("utf-8", "replace").strip()
        LOG.error(
            "could not stop the YPT kiosk application (%s): %s",
            result.returncode,
            detail,
        )


def _mask_getty_units() -> None:
    """Mask on-demand gettys for the duration of the app kiosk."""
    try:
        result = _run(
            ("systemctl", "mask", "--runtime", *GETTY_UNITS),
            timeout=SYSTEMCTL_TIMEOUT_SECONDS,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        LOG.error("could not mask the getty units: %s", exc)
        return
    if result.returncode != 0:
        detail = result.stderr.decode("utf-8", "replace").strip()
        LOG.error("could not mask the getty units (%s): %s", result.returncode, detail)


def _unmask_getty_units() -> None:
    """Remove the runtime getty mask when the app kiosk ends."""
    try:
        _run(
            ("systemctl", "unmask", "--runtime", *GETTY_UNITS),
            timeout=SYSTEMCTL_TIMEOUT_SECONDS,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        LOG.error("could not unmask the getty units: %s", exc)


def _enforce_app_sessions(dry_run: bool = False) -> None:
    """Terminate logins that appeared after the kiosk target started."""
    if dry_run or not os.path.exists(APP_ENFORCE_SCRIPT):
        return
    try:
        result = _run((APP_ENFORCE_SCRIPT,), timeout=SYSTEMCTL_TIMEOUT_SECONDS)
    except (OSError, subprocess.TimeoutExpired) as exc:
        LOG.debug("could not enforce the app sessions: %s", exc)
        return
    if result.returncode != 0:
        detail = result.stderr.decode("utf-8", "replace").strip()
        LOG.debug("app session enforcement failed: %s", detail)


def _previous_target_path(state_file: str) -> str:
    return os.path.join(
        os.path.dirname(os.path.abspath(state_file)), PREVIOUS_TARGET_FILENAME
    )


def _write_previous_target(target: str, state_file: str) -> None:
    target_path = _previous_target_path(state_file)
    directory = os.path.dirname(target_path)
    handle_fd = None
    temporary = None
    try:
        os.makedirs(directory, exist_ok=True)
        handle_fd, temporary = tempfile.mkstemp(
            dir=directory, prefix=".previous-", suffix=".tmp"
        )
        with os.fdopen(handle_fd, "w", encoding="utf-8") as handle:
            handle_fd = None
            handle.write(_safe_target(target) + "\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, target_path)
        temporary = None
    except OSError as exc:
        raise SystemdError("could not save the previous target: %s" % exc)
    finally:
        if handle_fd is not None:
            try:
                os.close(handle_fd)
            except OSError:
                pass
        if temporary is not None:
            try:
                os.unlink(temporary)
            except OSError:
                pass
    state_module._fsync_directory(directory)


def _read_previous_target(state_file: str) -> str:
    try:
        with open(_previous_target_path(state_file), "r", encoding="utf-8") as handle:
            target = _safe_target(handle.read())
    except OSError:
        return DEFAULT_TARGET_FALLBACK
    if target in KIOSK_TARGETS:
        return DEFAULT_TARGET_FALLBACK
    return target


def _clear_previous_target(state_file: str) -> None:
    target_path = _previous_target_path(state_file)
    try:
        os.unlink(target_path)
    except OSError:
        return
    state_module._fsync_directory(os.path.dirname(os.path.abspath(target_path)))


def _app_owner_path(state_file: str) -> str:
    return os.path.join(
        os.path.dirname(os.path.abspath(state_file)), APP_OWNER_FILENAME
    )


def _write_app_owner(uid: int, state_file: str) -> None:
    """Record whose Desky data the kiosk is using, for the merge-back."""
    target_path = _app_owner_path(state_file)
    directory = os.path.dirname(target_path)
    handle_fd = None
    temporary = None
    try:
        os.makedirs(directory, exist_ok=True)
        handle_fd, temporary = tempfile.mkstemp(
            dir=directory, prefix=".owner-", suffix=".tmp"
        )
        with os.fdopen(handle_fd, "w", encoding="utf-8") as handle:
            handle_fd = None
            handle.write("%d\n" % uid)
            handle.flush()
            os.fsync(handle.fileno())
        os.chmod(temporary, 0o600)
        os.replace(temporary, target_path)
        temporary = None
    finally:
        if handle_fd is not None:
            try:
                os.close(handle_fd)
            except OSError:
                pass
        if temporary is not None:
            try:
                os.unlink(temporary)
            except OSError:
                pass
    state_module._fsync_directory(directory)


def _read_app_owner(state_file: str) -> Optional[int]:
    try:
        with open(_app_owner_path(state_file), "r", encoding="utf-8") as handle:
            raw = handle.read().strip()
    except OSError:
        return None
    try:
        return int(raw)
    except ValueError:
        return None


def _clear_app_owner(state_file: str) -> None:
    try:
        os.unlink(_app_owner_path(state_file))
    except OSError:
        return
    state_module._fsync_directory(
        os.path.dirname(os.path.abspath(_app_owner_path(state_file)))
    )


def _collect_app_data(state_file: str) -> None:
    """Merge the kiosk's Desky data back and forget the owner."""
    uid = _read_app_owner(state_file)
    if uid is None:
        return
    try:
        appmode.collect_kiosk_home(uid)
    except (OSError, appmode.AppModeError, KeyError) as exc:
        LOG.error("could not merge the YPT kiosk data back: %s", exc)
        return
    _clear_app_owner(state_file)


def _app_ready_path() -> Optional[str]:
    """Return the ready marker in the kiosk account's runtime directory."""
    try:
        uid = pwd.getpwnam(appmode.KIOSK_USER).pw_uid
    except KeyError:
        return None
    return APP_READY_MARKER % uid


def _app_ready() -> bool:
    """Return whether the app session reported a started compositor."""
    path = _app_ready_path()
    return bool(path and os.path.exists(path))


def _clear_app_ready() -> None:
    path = _app_ready_path()
    if not path:
        return
    try:
        os.unlink(path)
    except OSError:
        pass


def _app_fallback_path(state_file: str) -> str:
    return state_module.app_fallback_path(state_file)


def _app_fallback_active(state_file: str) -> bool:
    return os.path.exists(_app_fallback_path(state_file))


def _set_app_fallback(state_file: str) -> None:
    try:
        with open(_app_fallback_path(state_file), "w", encoding="utf-8") as handle:
            handle.write("lock\n")
        os.chmod(_app_fallback_path(state_file), 0o644)
    except OSError as exc:
        LOG.debug("could not record the app fallback: %s", exc)


def _clear_app_fallback(state_file: str) -> None:
    try:
        os.unlink(_app_fallback_path(state_file))
    except FileNotFoundError:
        return
    except OSError as exc:
        LOG.debug("could not clear the app fallback: %s", exc)


def _app_fall_back(state_file: str, reason: str) -> None:
    """Replace an unrendered app kiosk with the lock countdown."""
    LOG.warning("app kiosk %s; falling back to the lock countdown", reason)
    _set_app_fallback(state_file)
    _stop_app_ui()
    try:
        set_default_target(LOCK_TARGET)
        start_lock_target()
    except SystemdError as exc:
        _power_off_fallback("could not start the fallback lock screen: %s" % exc)
        return
    _clear_app_started(state_file)


def _maybe_fall_back_app(state_file: str) -> None:
    """Fall back when the app kiosk is active but never rendered."""
    started = _read_app_started(state_file)
    if started is None:
        _write_app_started(state_file)
        return
    started_at, boot_id = started
    if boot_id != current_boot_id():
        _write_app_started(state_file)
        return
    reason = study_stalled(
        started_at,
        boot_id,
        _app_ready(),
        _app_ui_failed(),
        timeout=APP_READY_TIMEOUT_SECONDS,
    )
    if reason:
        _app_fall_back(state_file, reason)


def _finish_app_mode(state_file: str) -> None:
    """Stop the app kiosk, restore gettys and merge the session data back."""
    _stop_app_ui()
    _unmask_getty_units()
    _clear_app_ready()
    _collect_app_data(state_file)
    _clear_app_started(state_file)
    _clear_app_fallback(state_file)


def _pending_app_state(state_file: str) -> bool:
    return (
        _read_app_owner(state_file) is not None
        or _app_fallback_active(state_file)
        or os.path.exists(_app_started_path(state_file))
    )


def _stop_study_ui() -> None:
    """Stop the study kiosk's X session and its applications."""
    try:
        result = _run(
            ("systemctl", "stop", STUDY_UI_UNIT),
            timeout=SYSTEMCTL_TIMEOUT_SECONDS,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        LOG.debug("could not stop the study kiosk: %s", exc)
        return
    if result.returncode != 0:
        LOG.debug("stopping the study kiosk returned %s", result.returncode)


def _write_study_user(uid: int) -> None:
    """Point the study kiosk unit at the invoking user.

    The unit ships without ``User=``; the kiosk must reuse the invoking
    account's Waydroid userdata and Desky preferences, so the name is written
    as a runtime drop-in. ``/run`` is cleared on boot, which is why the
    daemon rewrites the drop-in before every re-arm and target start.
    """
    try:
        name = pwd.getpwuid(uid).pw_name
    except KeyError:
        raise OSError("no user with uid %d" % uid)
    if not re.match(r"^[A-Za-z0-9._-]+$", name):
        raise OSError("refusing to write a suspicious user name")
    path = STUDY_USER_DROPIN
    os.makedirs(os.path.dirname(path), exist_ok=True)
    temporary = path + ".tmp"
    with open(temporary, "w", encoding="utf-8") as handle:
        handle.write("# Written by keepmeoutd; cleared on boot.\n")
        handle.write("[Service]\nUser=%s\n" % name)
    os.chmod(temporary, 0o644)
    os.replace(temporary, path)
    _run(("systemctl", "daemon-reload"), timeout=SYSTEMCTL_TIMEOUT_SECONDS)


def _remove_study_user() -> None:
    """Remove the runtime user drop-in when the kiosk ends."""
    try:
        os.unlink(STUDY_USER_DROPIN)
    except FileNotFoundError:
        return
    except OSError as exc:
        LOG.error("could not remove the study kiosk user drop-in: %s", exc)
        return
    try:
        _run(("systemctl", "daemon-reload"), timeout=SYSTEMCTL_TIMEOUT_SECONDS)
    except (OSError, subprocess.TimeoutExpired) as exc:
        LOG.debug("could not reload systemd: %s", exc)


def _enforce_study_sessions(dry_run: bool = False) -> None:
    """Terminate logins that appeared after the study kiosk started."""
    if dry_run or not os.path.exists(STUDY_ENFORCE_SCRIPT):
        return
    try:
        result = _run((STUDY_ENFORCE_SCRIPT,), timeout=SYSTEMCTL_TIMEOUT_SECONDS)
    except (OSError, subprocess.TimeoutExpired) as exc:
        LOG.debug("could not enforce the study sessions: %s", exc)
        return
    if result.returncode != 0:
        detail = result.stderr.decode("utf-8", "replace").strip()
        LOG.debug("study session enforcement failed: %s", detail)


def _started_path(state_file: str, filename: str) -> str:
    return os.path.join(
        os.path.dirname(os.path.abspath(state_file)), filename
    )


def _study_started_path(state_file: str) -> str:
    return _started_path(state_file, STUDY_STARTED_FILENAME)


def _app_started_path(state_file: str) -> str:
    return _started_path(state_file, APP_STARTED_FILENAME)


def current_boot_id() -> str:
    """Return this boot's kernel id, or an empty string when unreadable."""
    try:
        with open(BOOT_ID_FILE, "r", encoding="utf-8") as handle:
            return handle.read().strip()
    except OSError:
        return ""


def _write_started_file(path: str, now: Optional[float] = None) -> None:
    """Record when a kiosk target was started, and on which boot."""
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as handle:
            handle.write("%d\n%s\n" % (int(time.time() if now is None else now), current_boot_id()))
        os.chmod(path, 0o644)
    except OSError as exc:
        LOG.debug("could not record the kiosk start time: %s", exc)


def _read_started_file(path: str):
    """Return ``(timestamp, boot_id)`` or ``None`` when unreadable."""
    try:
        with open(path, "r", encoding="utf-8") as handle:
            lines = handle.read().split()
        return float(lines[0]), (lines[1] if len(lines) > 1 else "")
    except (OSError, ValueError, IndexError):
        return None


def _clear_started_file(path: str) -> None:
    try:
        os.unlink(path)
    except FileNotFoundError:
        return
    except OSError as exc:
        LOG.debug("could not clear the kiosk start time: %s", exc)


def _write_study_started(state_file: str, now: Optional[float] = None) -> None:
    _write_started_file(_study_started_path(state_file), now)


def _read_study_started(state_file: str):
    return _read_started_file(_study_started_path(state_file))


def _clear_study_started(state_file: str) -> None:
    _clear_started_file(_study_started_path(state_file))


def _write_app_started(state_file: str, now: Optional[float] = None) -> None:
    _write_started_file(_app_started_path(state_file), now)


def _read_app_started(state_file: str):
    return _read_started_file(_app_started_path(state_file))


def _clear_app_started(state_file: str) -> None:
    _clear_started_file(_app_started_path(state_file))


def _write_study_deadline(deadline: float) -> None:
    """Export the deadline for the unprivileged countdown window."""
    directory = os.path.dirname(STUDY_DEADLINE_FILE)
    try:
        os.makedirs(directory, exist_ok=True)
        os.chmod(directory, 0o755)
        with open(STUDY_DEADLINE_FILE, "w", encoding="utf-8") as handle:
            handle.write("%d\n" % int(deadline))
        os.chmod(STUDY_DEADLINE_FILE, 0o644)
    except OSError as exc:
        LOG.debug("could not write the study deadline: %s", exc)


def _study_ready(uid: int) -> bool:
    """Return whether the study session reported a rendered window."""
    return os.path.exists(STUDY_READY_MARKER % uid)


def _ui_failed(unit: str) -> bool:
    """Return whether *unit* is in the failed state."""
    try:
        result = _run(
            ("systemctl", "is-failed", "--quiet", unit),
            timeout=SYSTEMCTL_TIMEOUT_SECONDS,
        )
    except (OSError, subprocess.TimeoutExpired):
        return False
    return result.returncode == 0


def _study_ui_failed() -> bool:
    """Return whether the study UI unit is in the failed state."""
    return _ui_failed(STUDY_UI_UNIT)


def _app_ui_failed() -> bool:
    """Return whether the app UI unit is in the failed state."""
    return _ui_failed(APP_UI_UNIT)


def _study_fallback_path(state_file: str) -> str:
    return state_module.study_fallback_path(state_file)


def _study_fallback_active(state_file: str) -> bool:
    return os.path.exists(_study_fallback_path(state_file))


def _set_study_fallback(state_file: str) -> None:
    try:
        with open(_study_fallback_path(state_file), "w", encoding="utf-8") as handle:
            handle.write("lock\n")
        os.chmod(_study_fallback_path(state_file), 0o644)
    except OSError as exc:
        LOG.debug("could not record the study fallback: %s", exc)


def _clear_study_fallback(state_file: str) -> None:
    try:
        os.unlink(_study_fallback_path(state_file))
    except FileNotFoundError:
        return
    except OSError as exc:
        LOG.debug("could not clear the study fallback: %s", exc)


def _study_fall_back(uid: int, state_file: str, reason: str) -> None:
    """Replace an unrendered study kiosk with the lock countdown."""
    LOG.warning("study kiosk %s; falling back to the lock countdown", reason)
    _set_study_fallback(state_file)
    _stop_study_ui()
    try:
        set_default_target(LOCK_TARGET)
        start_lock_target()
    except SystemdError as exc:
        _power_off_fallback("could not start the fallback lock screen: %s" % exc)
        return
    _clear_study_started(state_file)


def study_stalled(
    started_at: float,
    boot_id: str,
    ready: bool,
    failed: bool,
    now: Optional[float] = None,
    current_boot: Optional[str] = None,
    timeout: float = STUDY_READY_TIMEOUT_SECONDS,
):
    """Return a fallback reason for the study kiosk, or ``None`` to keep it."""
    boot = current_boot_id() if current_boot is None else current_boot
    if boot_id != boot:
        return None  # first poll after a reboot: give this boot its timeout
    if ready:
        return None
    if failed:
        return "service failed"
    current = time.time() if now is None else now
    if current - started_at > timeout:
        return "did not render in time"
    return None


def _maybe_fall_back_study(uid: int, state_file: str) -> None:
    """Fall back when the study kiosk is active but never rendered."""
    started = _read_study_started(state_file)
    if started is None:
        _write_study_started(state_file)
        return
    started_at, boot_id = started
    if boot_id != current_boot_id():
        _write_study_started(state_file)
        return
    reason = study_stalled(
        started_at,
        boot_id,
        _study_ready(uid),
        _study_ui_failed(),
    )
    if reason:
        _study_fall_back(uid, state_file, reason)


def _finish_study_mode(state_file: str) -> None:
    """Stop the study kiosk, restore gettys and forget the owner.

    The kiosk runs on the invoking user's real data, so there is nothing to
    merge back; remove the runtime drop-in and the owner sidecar only.
    """
    _stop_study_ui()
    _unmask_getty_units()
    _remove_study_user()
    uid = _read_app_owner(state_file)
    if uid is not None:
        try:
            os.unlink(STUDY_READY_MARKER % uid)
        except OSError:
            pass
    _clear_study_started(state_file)
    _clear_study_fallback(state_file)
    try:
        os.unlink(STUDY_DEADLINE_FILE)
    except OSError:
        pass
    _clear_app_owner(state_file)


def restore_default_target(state_file: str) -> None:
    """Restore the target that was active before the lock target was chosen.

    The previous-target file is kept until both the persistent default and
    the running target have been restored, so the daemon can retry.
    """
    previous = _read_previous_target(state_file)
    try:
        set_default_target(previous)
    except SystemdError as exc:
        LOG.error("could not restore the default target: %s", exc)
        return
    try:
        isolate_target(previous)
    except SystemdError as exc:
        LOG.error("could not switch to %s: %s", previous, exc)
        return
    _clear_previous_target(state_file)


def arm_timer(
    duration: int,
    path: Optional[str] = None,
    dry_run: bool = False,
    mode: str = state_module.DEFAULT_MODE,
) -> int:
    """Arm a timer of *duration* seconds and enforce its *mode*.

    This is the privileged entry point the UI reaches through Polkit.
    """
    try:
        seconds = state_module.validate_duration(duration)
        selected_mode = state_module.validate_mode(mode)
    except ValueError as exc:
        LOG.error("refusing to arm timer: %s", exc)
        return 2

    target = path or state_module.state_path()
    current = state_module.read_state(target)
    if current is not None and not current.is_expired():
        LOG.error("refusing to arm: a timer is already active")
        return 4
    if current is not None and not dry_run:
        _expire_if_needed(current, target)
    if not dry_run and _read_app_owner(target) is not None:
        # A previous app arm crashed before it could merge its data; collect
        # it before a new timer (of any mode) is written.
        _finish_app_mode(target)
    if dry_run:
        LOG.info(
            "dry-run: would arm a %d second %s timer",
            seconds,
            selected_mode,
        )
        return 0

    owner_uid = None
    if selected_mode == state_module.MODE_APP:
        owner_uid = appmode.invoking_uid()
        if owner_uid is None:
            LOG.error(
                "refusing to arm app mode: arm it from the Keep Me Out window "
                "so the signed-in desktop session can be copied"
            )
            return 5
        try:
            appmode.prepare_kiosk_home(owner_uid)
        except (appmode.AppModeError, OSError, KeyError) as exc:
            LOG.error("refusing to arm app mode: %s", exc)
            return 5

    if selected_mode == state_module.MODE_STUDY:
        owner_uid = appmode.invoking_uid()
        if owner_uid is None:
            LOG.error(
                "refusing to arm study mode: arm it from the Keep Me Out "
                "window so the kiosk can use the signed-in user's data"
            )
            return 5
        problem = appmode.study_problem(owner_uid)
        if problem:
            LOG.error("refusing to arm study mode: %s", problem)
            return 5
        try:
            _write_study_user(owner_uid)
        except OSError as exc:
            LOG.error("refusing to arm study mode: %s", exc)
            return 5

    state = state_module.create_state(seconds, mode=selected_mode)
    state_module.write_state(state, target)
    if selected_mode == state_module.MODE_STUDY:
        _write_study_deadline(state.deadline)
        _clear_study_fallback(target)
    elif selected_mode == state_module.MODE_APP:
        _clear_app_fallback(target)
        _clear_app_started(target)
    LOG.info(
        "timer armed for %d seconds in %s mode (deadline %s)",
        seconds,
        selected_mode,
        time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(state.deadline)),
    )

    if selected_mode in state_module.LOCK_TARGET_MODES:
        kiosk_target = _kiosk_target(selected_mode)
        try:
            _write_previous_target(_default_target_before_lock(), target)
        except SystemdError as exc:
            # The lock is more important than the restore hint; fall back to
            # the graphical target when the timer expires.
            LOG.error("could not save the previous target: %s", exc)
        if selected_mode in (state_module.MODE_APP, state_module.MODE_STUDY):
            try:
                _write_app_owner(owner_uid, target)
            except OSError as exc:
                LOG.error("could not record the kiosk owner: %s", exc)
                state_module.clear_state(target)
                _clear_previous_target(target)
                return 5
            _mask_getty_units()
        if selected_mode == state_module.MODE_APP:
            _clear_app_ready()
            _write_app_started(target)
        try:
            set_default_target(kiosk_target)
            if selected_mode == state_module.MODE_APP:
                start_app_target()
            elif selected_mode == state_module.MODE_STUDY:
                start_study_target()
            else:
                start_lock_target()
        except SystemdError as exc:
            _power_off_fallback("could not start the kiosk: %s" % exc)
            return 1
        if selected_mode == state_module.MODE_APP:
            LOG.info("YPT kiosk armed; the machine will boot into it")
        elif selected_mode == state_module.MODE_STUDY:
            LOG.info("study kiosk armed; the machine will boot into it")
        else:
            LOG.info("lock screen armed; the machine will boot into it")
        return 0

    if wake_daemon():
        LOG.info("woke the running daemon, it will power the machine off")
        return 0

    LOG.info("no running daemon, powering off directly")
    try:
        power_off()
    except PowerOffError as exc:
        LOG.error("could not power off: %s", exc)
        return 1
    return 0


def cancel_timer(path: Optional[str] = None, dry_run: bool = False) -> int:
    """Clear an armed timer. Returns the process exit code.

    A kiosk timer (lock or app) cannot be cancelled while it is active: only
    its deadline may unlock the device. This keeps the kiosk from being a
    one-click escape.
    """
    target = path or state_module.state_path()
    current = state_module.read_state(target)

    if current is not None and not current.is_expired():
        if current.mode in state_module.LOCK_TARGET_MODES:
            LOG.error(
                "refusing to cancel: the device is locked until the timer expires"
            )
            return 3
        if dry_run:
            LOG.info("dry-run: would cancel the timer")
            return 0
        state_module.clear_state(target)
        LOG.info("timer cleared")
        return 0

    if dry_run:
        LOG.info("dry-run: no active timer")
        return 0

    if current is not None:
        _expire_if_needed(current, target)
    else:
        if _read_app_owner(target) is not None:
            _finish_app_mode(target)
        if (
            lock_target_active()
            or app_target_active()
            or os.path.exists(_previous_target_path(target))
        ):
            LOG.info("no timer, restoring the normal boot target")
            restore_default_target(target)

    if state_module.clear_state(target):
        LOG.info("timer cleared")
    else:
        LOG.info("no timer to clear")
    return 0


def _shutdown_if_active(
    current: Optional[TimerState],
    dry_run: bool = False,
    now: Optional[float] = None,
    last_attempt: Optional[float] = None,
) -> Optional[float]:
    """Shut the machine down if *current* is armed and not yet expired.

    Returns the time of the attempt, or ``None`` when nothing was done.
    """
    if current is None:
        return None
    if current.mode != state_module.MODE_SHUTDOWN:
        return None
    current_time = time.time() if now is None else now
    remaining = current.remaining_seconds(current_time)
    if remaining <= 0:
        LOG.info("timer expired, nothing to do")
        return None
    if last_attempt is not None and current_time - last_attempt < POWER_OFF_RETRY_SECONDS:
        return last_attempt
    LOG.info("timer active, %d seconds remaining, shutting down", remaining)
    try:
        power_off(dry_run=dry_run)
    except PowerOffError as exc:
        LOG.error("could not power off: %s", exc)
    return current_time


def _enforce_lock(
    current: Optional[TimerState],
    path: str,
    dry_run: bool = False,
    now: Optional[float] = None,
) -> None:
    """Make sure the lock target is active while a lock timer is armed."""
    if current is None or current.mode != state_module.MODE_LOCK:
        return
    current_time = time.time() if now is None else now
    remaining = current.remaining_seconds(current_time)
    if remaining <= 0:
        return
    if lock_target_active():
        return
    LOG.info(
        "lock timer active, %d seconds remaining, starting the lock target",
        remaining,
    )
    if dry_run:
        return
    if not os.path.exists(_previous_target_path(path)):
        try:
            _write_previous_target(_default_target_before_lock(), path)
        except SystemdError as exc:
            LOG.error("could not save the previous target: %s", exc)
    try:
        set_default_target(LOCK_TARGET)
        start_lock_target()
    except SystemdError as exc:
        _power_off_fallback("could not start the lock target: %s" % exc)


def _enforce_app(
    current: Optional[TimerState],
    path: str,
    dry_run: bool = False,
    now: Optional[float] = None,
) -> None:
    """Make sure the app kiosk is active while an app timer is armed."""
    if current is None or current.mode != state_module.MODE_APP:
        return
    current_time = time.time() if now is None else now
    remaining = current.remaining_seconds(current_time)
    if remaining <= 0:
        return
    if _app_fallback_active(path):
        # The lock screen is now the user interface; app-enforce would end
        # its keepmeout session, so only keep the fallback target alive.
        if not lock_target_active() and not dry_run:
            try:
                set_default_target(LOCK_TARGET)
                start_lock_target()
            except SystemdError as exc:
                LOG.error("could not keep the fallback lock screen: %s", exc)
        return
    _enforce_app_sessions(dry_run=dry_run)
    if app_target_active():
        if not dry_run:
            _maybe_fall_back_app(path)
        return
    LOG.info(
        "app timer active, %d seconds remaining, starting the YPT kiosk",
        remaining,
    )
    if dry_run:
        return
    if not os.path.exists(_previous_target_path(path)):
        try:
            _write_previous_target(_default_target_before_lock(), path)
        except SystemdError as exc:
            LOG.error("could not save the previous target: %s", exc)
    _clear_app_ready()
    _write_app_started(path)
    try:
        set_default_target(APP_TARGET)
        start_app_target()
    except SystemdError as exc:
        _power_off_fallback("could not start the YPT kiosk: %s" % exc)


def _enforce_kiosk(
    current: Optional[TimerState],
    path: str,
    dry_run: bool = False,
    now: Optional[float] = None,
) -> None:
    """Dispatch to the enforcement for the armed kiosk mode."""
    if current is None:
        return
    if current.mode == state_module.MODE_APP:
        _enforce_app(current, path, dry_run=dry_run, now=now)
    elif current.mode == state_module.MODE_STUDY:
        _enforce_study(current, path, dry_run=dry_run, now=now)
    elif current.mode == state_module.MODE_LOCK:
        _enforce_lock(current, path, dry_run=dry_run, now=now)


def _enforce_study(
    current: Optional[TimerState],
    path: str,
    dry_run: bool = False,
    now: Optional[float] = None,
) -> None:
    """Make sure the study kiosk is active while a study timer is armed."""
    if current is None or current.mode != state_module.MODE_STUDY:
        return
    current_time = time.time() if now is None else now
    remaining = current.remaining_seconds(current_time)
    if remaining <= 0:
        return
    _enforce_study_sessions(dry_run=dry_run)
    if _study_fallback_active(path):
        if not lock_target_active() and not dry_run:
            try:
                set_default_target(LOCK_TARGET)
                start_lock_target()
            except SystemdError as exc:
                LOG.error("could not keep the fallback lock screen: %s", exc)
        return
    uid = _read_app_owner(path)
    if uid is None:
        LOG.error("study timer is active but the kiosk owner is missing")
        return
    _write_study_deadline(current.deadline)
    if study_target_active():
        if not dry_run:
            _maybe_fall_back_study(uid, path)
        return
    LOG.info(
        "study timer active, %d seconds remaining, starting the study kiosk",
        remaining,
    )
    if dry_run:
        return
    try:
        _write_study_user(uid)
    except OSError as exc:
        _power_off_fallback("could not select the study kiosk user: %s" % exc)
        return
    if not os.path.exists(_previous_target_path(path)):
        try:
            _write_previous_target(_default_target_before_lock(), path)
        except SystemdError as exc:
            LOG.error("could not save the previous target: %s", exc)
    _write_study_started(path)
    try:
        set_default_target(STUDY_TARGET)
        start_study_target()
    except SystemdError as exc:
        _power_off_fallback("could not start the study kiosk: %s" % exc)


def _expire_if_needed(
    current: Optional[TimerState],
    path: str,
    now: Optional[float] = None,
    dry_run: bool = False,
) -> Optional[TimerState]:
    """Clear an expired timer and return the remaining active state."""
    if current is None:
        return None
    if not current.is_expired(now):
        return current
    LOG.info("timer expired, clearing state")
    if dry_run:
        return None
    state_module.clear_state(path)
    if current.mode in state_module.LOCK_TARGET_MODES:
        if current.mode == state_module.MODE_APP:
            _finish_app_mode(path)
        elif current.mode == state_module.MODE_STUDY:
            _finish_study_mode(path)
        restore_default_target(path)
    return None


def run_once(path: Optional[str] = None, dry_run: bool = False) -> int:
    """Perform a single state check. Returns the process exit code."""
    target = path or state_module.state_path()
    current = state_module.read_state(target)
    current = _expire_if_needed(current, target, dry_run=dry_run)
    if current is None:
        pending_study = (
            os.path.exists(_study_started_path(target))
            or _study_fallback_active(target)
        )
        if not dry_run and pending_study:
            _finish_study_mode(target)
        pending_app = _pending_app_state(target)
        pending_kiosk = (
            os.path.exists(_previous_target_path(target))
            or lock_target_active()
            or app_target_active()
            or study_target_active()
        )
        if not dry_run and (pending_app or pending_kiosk):
            if pending_app:
                _finish_app_mode(target)
            LOG.info("no timer, restoring the normal boot target")
            restore_default_target(target)
        LOG.info("no active timer")
        return 0
    if current.duration > MAX_DURATION_SECONDS:
        LOG.error("stored timer exceeds the maximum duration, refusing to act")
        return 1
    if current.mode in state_module.LOCK_TARGET_MODES:
        _enforce_kiosk(current, target, dry_run=dry_run)
    else:
        _shutdown_if_active(current, dry_run=dry_run)
    return 0


def print_status(
    dry_run: bool = False, path: Optional[str] = None
) -> int:
    """Report the current timer state without changing anything."""
    target = path or state_module.state_path()
    current = state_module.read_state(target)
    if current is None:
        print("no active timer (state file: %s)" % target)
        return 0
    remaining = current.remaining_seconds()
    print(
        "timer active: %d seconds remaining in %s mode, deadline %s"
        % (
            remaining,
            current.mode,
            time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(current.deadline)),
        )
    )
    if dry_run:
        if current.mode in state_module.LOCK_TARGET_MODES:
            print("dry-run: would start '%s'" % _kiosk_target(current.mode))
        else:
            print("dry-run: would run '%s'" % " ".join(POWER_OFF_COMMAND))
    return 0


def run_forever(
    path: Optional[str] = None,
    dry_run: bool = False,
    grace: float = BOOT_GRACE_SECONDS,
) -> int:
    """Watch the state file and enforce the armed timer's mode."""
    target = path or state_module.state_path()
    if grace > 0:
        LOG.info("waiting %.0fs for the system to settle", grace)
        time.sleep(grace)

    wake_read, wake_write = os.pipe()
    os.set_blocking(wake_read, False)
    stopping = {"flag": False}

    def _stop(signum, _frame):
        LOG.info("received signal %s, stopping", signum)
        stopping["flag"] = True
        try:
            os.write(wake_write, b"x")
        except OSError:
            pass

    def _wake(_signum, _frame):
        try:
            os.read(wake_read, 64)
        except OSError:
            pass

    signal.signal(signal.SIGTERM, _stop)
    signal.signal(signal.SIGINT, _stop)
    signal.signal(WAKE_SIGNAL, _wake)

    LOG.info("keepmeoutd started (state=%s)", target)
    if not dry_run and state_module.read_state(target) is None and (
        os.path.exists(_previous_target_path(target))
        or _pending_app_state(target)
        or lock_target_active()
        or app_target_active()
        or study_target_active()
    ):
        if _pending_app_state(target):
            _finish_app_mode(target)
        LOG.info("no timer, restoring the normal boot target")
        restore_default_target(target)

    last_attempt = None
    try:
        while not stopping["flag"]:
            current = state_module.read_state(target)
            current = _expire_if_needed(current, target, dry_run=dry_run)
            if current is None:
                last_attempt = None
                if not dry_run and (
                    os.path.exists(_previous_target_path(target))
                    or _pending_app_state(target)
                    or lock_target_active()
                    or app_target_active()
                ):
                    if _pending_app_state(target):
                        _finish_app_mode(target)
                    LOG.info("no timer, restoring the normal boot target")
                    restore_default_target(target)
            elif current.duration <= MAX_DURATION_SECONDS:
                if current.mode in state_module.LOCK_TARGET_MODES:
                    last_attempt = None
                    _enforce_kiosk(current, target, dry_run=dry_run)
                else:
                    last_attempt = _shutdown_if_active(
                        current, dry_run=dry_run, last_attempt=last_attempt
                    )
            else:
                LOG.error("stored timer exceeds the maximum duration, ignoring it")
            select.select([wake_read], [], [], POLL_INTERVAL_SECONDS)
    finally:
        for descriptor in (wake_read, wake_write):
            try:
                os.close(descriptor)
            except OSError:
                pass
    LOG.info("keepmeoutd stopped")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="keepmeoutd",
        description="Keep the machine powered off or locked until the timer expires.",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="report what would happen without changing state or powering off",
    )
    parser.add_argument(
        "--once",
        action="store_true",
        help="check the state a single time and exit",
    )
    parser.add_argument(
        "--status",
        action="store_true",
        help="print the current timer state and exit",
    )
    parser.add_argument(
        "--arm",
        type=int,
        metavar="SECONDS",
        help="arm a timer of SECONDS (max %d)" % MAX_DURATION_SECONDS,
    )
    parser.add_argument(
        "--mode",
        choices=state_module.VALID_MODES,
        default=state_module.DEFAULT_MODE,
        help="what to do while the timer is armed (default: %(default)s)",
    )
    parser.add_argument(
        "--cancel",
        action="store_true",
        help="clear an armed shutdown timer; active kiosk timers cannot be cancelled",
    )
    parser.add_argument(
        "--state-file",
        default=None,
        help="development only; requires KEEPMEOUT_ALLOW_STATE_FILE=1",
    )
    parser.add_argument(
        "--grace",
        type=float,
        default=BOOT_GRACE_SECONDS,
        help="seconds to wait after boot before acting (default: %(default)s)",
    )
    parser.add_argument(
        "--verbose", "-v", action="store_true", help="enable debug logging"
    )
    return parser


def main(argv: Optional[list] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )

    if (
        args.state_file is not None
        and os.environ.get("KEEPMEOUT_ALLOW_STATE_FILE") != "1"
    ):
        parser.error(
            "--state-file is development only; set KEEPMEOUT_ALLOW_STATE_FILE=1"
        )

    if args.arm is not None:
        return arm_timer(
            args.arm,
            args.state_file,
            dry_run=args.dry_run,
            mode=args.mode,
        )
    if args.cancel:
        return cancel_timer(args.state_file, dry_run=args.dry_run)
    if args.status:
        return print_status(args.dry_run, args.state_file)
    if args.once:
        return run_once(args.state_file, dry_run=args.dry_run)
    return run_forever(
        args.state_file, dry_run=args.dry_run, grace=args.grace
    )


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
