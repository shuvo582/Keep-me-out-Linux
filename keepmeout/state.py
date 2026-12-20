"""Persistent state for the Keep Me Out timer.

The state file is the single source of truth for an active timer. It has to
survive a power cycle: the tool powers the machine off or locks it while a
timer runs, and returns to the same mode on every boot until the deadline has
passed.

Writes are atomic (temp file, fsync, rename, directory fsync) so that a power
loss in the middle of a write can never leave a half written file behind.
"""

from __future__ import annotations

import json
import math
import os
import tempfile
import time
from dataclasses import dataclass
from typing import Any, Dict, Optional

STATE_VERSION = 2

#: Shortest timer that may be configured, in seconds.
MIN_DURATION_SECONDS = 60
#: Hard cap (12 hours) on every timer that may be configured, in seconds.
MAX_DURATION_SECONDS = 12 * 60 * 60

#: Power the machine off when the timer is armed.
MODE_SHUTDOWN = "shutdown"
#: Boot into the full-screen lock screen instead of powering the machine off.
MODE_LOCK = "lock"
#: Boot into a kiosk that runs only one whitelisted application.
MODE_APP = "app"
#: Boot into an offline study kiosk that runs YPT (Desky) and LiveMCQ.
MODE_STUDY = "study"
#: Modes enforced through the lock target (everything except shutdown).
LOCK_TARGET_MODES = (MODE_LOCK, MODE_APP, MODE_STUDY)
VALID_MODES = (MODE_SHUTDOWN, MODE_LOCK, MODE_APP, MODE_STUDY)
DEFAULT_MODE = MODE_SHUTDOWN

DEFAULT_STATE_DIR = "/var/lib/keepmeout"
STATE_FILENAME = "state.json"
STATE_DIR_ENV = "KEEPMEOUT_STATE_DIR"
#: Sidecar marking that the study kiosk fell back to the lock screen.
STUDY_FALLBACK_FILENAME = "study-fallback"
#: Sidecar marking that the app kiosk fell back to the lock screen.
APP_FALLBACK_FILENAME = "app-fallback"

#: Selectable presets, in seconds, matching the feature request.
DURATION_PRESETS = (
    ("20 minutes", 20 * 60),
    ("1 hour", 60 * 60),
    ("4 hours", 4 * 60 * 60),
)


def state_dir() -> str:
    """Directory holding the state file, overridable for tests and development."""
    return os.environ.get(STATE_DIR_ENV) or DEFAULT_STATE_DIR


def state_path(directory: Optional[str] = None) -> str:
    """Full path of the state file inside *directory* (default: :func:`state_dir`)."""
    return os.path.join(directory or state_dir(), STATE_FILENAME)


def _fallback_path(filename: str, state_file: Optional[str] = None) -> str:
    base = os.path.dirname(os.path.abspath(state_file or state_path()))
    return os.path.join(base, filename)


def study_fallback_path(state_file: Optional[str] = None) -> str:
    """Return the study fallback marker that sits next to the state file."""
    return _fallback_path(STUDY_FALLBACK_FILENAME, state_file)


def app_fallback_path(state_file: Optional[str] = None) -> str:
    """Return the app fallback marker that sits next to the state file."""
    return _fallback_path(APP_FALLBACK_FILENAME, state_file)


def validate_duration(seconds: Any) -> int:
    """Return *seconds* as an int, or raise ``ValueError`` if out of range."""
    try:
        value = int(seconds)
    except (TypeError, ValueError, OverflowError):
        raise ValueError("duration must be a whole number of seconds")
    if value < MIN_DURATION_SECONDS:
        raise ValueError(
            "duration must be at least %d seconds" % MIN_DURATION_SECONDS
        )
    if value > MAX_DURATION_SECONDS:
        raise ValueError(
            "duration must not exceed %d seconds (12 hours)" % MAX_DURATION_SECONDS
        )
    return value


def validate_mode(mode: Any) -> str:
    """Return *mode* when it is supported, or raise ``ValueError``."""
    if mode not in VALID_MODES:
        raise ValueError(
            "mode must be one of: %s" % ", ".join(VALID_MODES)
        )
    return mode


@dataclass(frozen=True)
class TimerState:
    """An armed timer, stored with absolute timestamps so it survives reboots."""

    started_at: float
    duration: int
    deadline: float
    mode: str = DEFAULT_MODE
    version: int = STATE_VERSION

    def remaining_seconds(self, now: Optional[float] = None) -> int:
        """Whole seconds left, never negative."""
        current = time.time() if now is None else now
        return max(0, int(math.ceil(self.deadline - current)))

    def is_expired(self, now: Optional[float] = None) -> bool:
        return self.remaining_seconds(now) <= 0

    def to_dict(self) -> Dict[str, Any]:
        return {
            "version": self.version,
            "started_at": round(self.started_at, 3),
            "duration": self.duration,
            "deadline": round(self.deadline, 3),
            "mode": self.mode,
        }

    @classmethod
    def from_dict(cls, data: Any) -> "TimerState":
        """Rebuild a state from decoded JSON, rejecting malformed input."""
        if not isinstance(data, dict):
            raise ValueError("state must be a JSON object")
        duration = validate_duration(data["duration"])
        deadline = float(data["deadline"])
        started_at = float(data["started_at"])
        if not math.isfinite(deadline) or not math.isfinite(started_at):
            raise ValueError("state contains non finite timestamps")
        if deadline < started_at:
            raise ValueError("deadline is before the start time")
        if abs(deadline - (started_at + duration)) > 1.0:
            raise ValueError("deadline does not match the duration")
        if deadline - started_at > MAX_DURATION_SECONDS + 1.0:
            raise ValueError("deadline exceeds the maximum duration")
        # Version 1 states predate the mode field and are shutdown timers.
        version = int(data.get("version", 1))
        mode = validate_mode(data.get("mode", DEFAULT_MODE))
        return cls(
            started_at=started_at,
            duration=duration,
            deadline=deadline,
            mode=mode,
            version=version,
        )


def create_state(
    duration: int,
    now: Optional[float] = None,
    mode: str = DEFAULT_MODE,
    reason: str = "",
) -> TimerState:
    """Create an armed timer of *duration* seconds starting at *now*."""
    seconds = validate_duration(duration)
    selected_mode = validate_mode(mode)
    start = time.time() if now is None else now
    return TimerState(
        started_at=start,
        duration=seconds,
        deadline=start + seconds,
        mode=selected_mode,
    )


def read_state(path: Optional[str] = None) -> Optional[TimerState]:
    """Load the stored timer, or ``None`` when absent or unusable."""
    target = path or state_path()
    try:
        with open(target, "r", encoding="utf-8") as handle:
            data = json.load(handle)
    except FileNotFoundError:
        return None
    except (OSError, ValueError):
        return None
    try:
        return TimerState.from_dict(data)
    except (KeyError, TypeError, ValueError, OverflowError):
        return None


def write_state(state: TimerState, path: Optional[str] = None) -> str:
    """Atomically persist *state* and return the path written."""
    target = path or state_path()
    directory = os.path.dirname(os.path.abspath(target))
    os.makedirs(directory, exist_ok=True)
    payload = json.dumps(state.to_dict(), indent=2, sort_keys=True) + "\n"

    handle_fd, temporary = tempfile.mkstemp(
        dir=directory, prefix=".state-", suffix=".tmp"
    )
    try:
        with os.fdopen(handle_fd, "w", encoding="utf-8") as handle:
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        os.chmod(temporary, 0o644)
        os.replace(temporary, target)
        temporary = None
    finally:
        if temporary is not None:
            try:
                os.unlink(temporary)
            except OSError:
                pass

    _fsync_directory(directory)
    return target


def clear_state(path: Optional[str] = None) -> bool:
    """Remove the stored timer. Returns ``True`` when a file was removed."""
    target = path or state_path()
    try:
        os.unlink(target)
    except FileNotFoundError:
        return False
    _fsync_directory(os.path.dirname(os.path.abspath(target)))
    return True


def _fsync_directory(directory: str) -> None:
    """Flush a directory entry so a rename survives a power loss."""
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
