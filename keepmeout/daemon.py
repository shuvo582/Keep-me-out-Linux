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
import re
import select
import signal
import subprocess
import sys
import tempfile
import time
from typing import Optional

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
#: Target restored when a lock timer expires or is cancelled.
DEFAULT_TARGET_FALLBACK = "graphical.target"
#: File holding the target that was active before the lock target was chosen.
PREVIOUS_TARGET_FILENAME = "previous-target"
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


def _default_target_before_lock() -> str:
    """Return the target to restore after a lock timer.

    If the current default is already the lock target (for example after a
    stale lock), restore the graphical target instead of looping.
    """
    current = get_default_target()
    if current == LOCK_TARGET:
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


def start_lock_target() -> None:
    """Start the lock target. Its Conflicts stop getty, the DM and SSH."""
    try:
        result = _run(
            ("systemctl", "--no-block", "start", LOCK_TARGET),
            timeout=SYSTEMCTL_TIMEOUT_SECONDS,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise SystemdError("could not start %s: %s" % (LOCK_TARGET, exc))
    if result.returncode != 0:
        detail = result.stderr.decode("utf-8", "replace").strip()
        raise SystemdError(
            "could not start %s (%s): %s"
            % (LOCK_TARGET, result.returncode, detail)
        )


def lock_target_active() -> bool:
    """Return whether the lock target is currently active."""
    try:
        result = _run(
            ("systemctl", "is-active", "--quiet", LOCK_TARGET),
            timeout=SYSTEMCTL_TIMEOUT_SECONDS,
        )
    except (OSError, subprocess.TimeoutExpired):
        return False
    return result.returncode == 0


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
    if target == LOCK_TARGET:
        return DEFAULT_TARGET_FALLBACK
    return target


def _clear_previous_target(state_file: str) -> None:
    target_path = _previous_target_path(state_file)
    try:
        os.unlink(target_path)
    except OSError:
        return
    state_module._fsync_directory(os.path.dirname(os.path.abspath(target_path)))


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

    if dry_run:
        LOG.info(
            "dry-run: would arm a %d second %s timer",
            seconds,
            selected_mode,
        )
        return 0

    state = state_module.create_state(seconds, mode=selected_mode)
    state_module.write_state(state, target)
    LOG.info(
        "timer armed for %d seconds in %s mode (deadline %s)",
        seconds,
        selected_mode,
        time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(state.deadline)),
    )

    if selected_mode == state_module.MODE_LOCK:
        try:
            _write_previous_target(_default_target_before_lock(), target)
        except SystemdError as exc:
            # The lock is more important than the restore hint; fall back to
            # the graphical target when the timer expires.
            LOG.error("could not save the previous target: %s", exc)
        try:
            set_default_target(LOCK_TARGET)
            start_lock_target()
        except SystemdError as exc:
            _power_off_fallback("could not start the lock screen: %s" % exc)
            return 1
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

    A lock timer cannot be cancelled while it is active: only its deadline
    may unlock the device. This keeps the lock from being a one-click escape.
    """
    target = path or state_module.state_path()
    current = state_module.read_state(target)

    if current is not None and not current.is_expired():
        if current.mode == state_module.MODE_LOCK:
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
    elif lock_target_active():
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
    if current.mode == state_module.MODE_LOCK:
        restore_default_target(path)
    return None


def run_once(path: Optional[str] = None, dry_run: bool = False) -> int:
    """Perform a single state check. Returns the process exit code."""
    target = path or state_module.state_path()
    current = state_module.read_state(target)
    current = _expire_if_needed(current, target, dry_run=dry_run)
    if current is None:
        pending_lock = os.path.exists(_previous_target_path(target))
        if not dry_run and (pending_lock or lock_target_active()):
            LOG.info("no timer, restoring the normal boot target")
            restore_default_target(target)
        LOG.info("no active timer")
        return 0
    if current.duration > MAX_DURATION_SECONDS:
        LOG.error("stored timer exceeds the maximum duration, refusing to act")
        return 1
    if current.mode == state_module.MODE_LOCK:
        _enforce_lock(current, target, dry_run=dry_run)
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
        if current.mode == state_module.MODE_LOCK:
            print("dry-run: would start '%s'" % LOCK_TARGET)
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
        os.path.exists(_previous_target_path(target)) or lock_target_active()
    ):
        LOG.info("no timer, restoring the normal boot target")
        restore_default_target(target)

    last_attempt = None
    try:
        while not stopping["flag"]:
            current = state_module.read_state(target)
            current = _expire_if_needed(current, target, dry_run=dry_run)
            if current is None:
                last_attempt = None
                if not dry_run and os.path.exists(_previous_target_path(target)):
                    LOG.info("no timer, restoring the normal boot target")
                    restore_default_target(target)
            elif current.duration <= MAX_DURATION_SECONDS:
                if current.mode == state_module.MODE_LOCK:
                    last_attempt = None
                    _enforce_lock(current, target, dry_run=dry_run)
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
        help="clear an armed shutdown timer; active lock timers cannot be cancelled",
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
