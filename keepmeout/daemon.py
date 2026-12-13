"""Early boot daemon that keeps a machine powered off until its timer expires.

The daemon starts before any user session, watches the state file written by
the UI and shuts the machine down immediately when a timer is armed. It
re-checks on every boot, so powering the machine back on during an active
timer shuts it down again as soon as the system is up.

The daemon is intentionally conservative: it only ever *adds* a shutdown, it
never removes one, and it never blocks the boot for long.

The same binary doubles as the privileged helper the GTK front end reaches
through ``pkexec``: ``keepmeoutd --arm <seconds>`` and ``keepmeoutd --cancel``
write the state file and wake this daemon.
"""

from __future__ import annotations

import argparse
import logging
import os
import select
import signal
import subprocess
import sys
import time
from typing import Optional

from . import state as state_module
from .state import MAX_DURATION_SECONDS, TimerState

LOG = logging.getLogger("keepmeoutd")

#: Path of the binary used to power the machine off.
POWER_OFF_COMMAND = ("systemctl", "poweroff")
#: Service unit used to wake a running daemon and to power off.
SERVICE_NAME = "keepmeoutd.service"
#: How long to wait for systemd to reach a usable state before acting.
BOOT_GRACE_SECONDS = 5
#: Polling interval while a timer is running.
POLL_INTERVAL_SECONDS = 5
#: Minimum delay between two power off attempts, so a failing shutdown does
#: not turn into a tight loop.
POWER_OFF_RETRY_SECONDS = 30
#: Signal used to make a running daemon re-check the state immediately.
WAKE_SIGNAL = signal.SIGUSR1


class PowerOffError(RuntimeError):
    """Raised when the power off request could not be delivered."""


def _run(command) -> subprocess.CompletedProcess:
    return subprocess.run(
        list(command), stdout=subprocess.PIPE, stderr=subprocess.PIPE
    )


def power_off(dry_run: bool = False) -> None:
    """Request an immediate shutdown of the machine."""
    command = list(POWER_OFF_COMMAND)
    LOG.info("requesting shutdown: %s", " ".join(command))
    if dry_run:
        return
    try:
        result = _run(command)
    except FileNotFoundError as exc:
        raise PowerOffError("systemctl is not available: %s" % exc)
    if result.returncode != 0:
        detail = result.stderr.decode("utf-8", "replace").strip()
        raise PowerOffError(
            "systemctl poweroff failed (%s): %s" % (result.returncode, detail)
        )


def wake_daemon() -> bool:
    """Ask a running daemon to re-check the state immediately.

    Returns ``True`` when the signal was delivered.
    """
    try:
        result = _run(
            ("systemctl", "kill", "--signal=%s" % WAKE_SIGNAL.name, SERVICE_NAME)
        )
    except FileNotFoundError:
        return False
    return result.returncode == 0


def arm_timer(duration: int, path: Optional[str] = None, dry_run: bool = False) -> int:
    """Arm a timer of *duration* seconds and trigger the shutdown.

    This is the privileged entry point the UI reaches through Polkit.
    """
    try:
        seconds = state_module.validate_duration(duration)
    except ValueError as exc:
        LOG.error("refusing to arm timer: %s", exc)
        return 2

    target = path or state_module.state_path()
    state = state_module.create_state(seconds)
    state_module.write_state(state, target)
    LOG.info(
        "timer armed for %d seconds (deadline %s)",
        seconds,
        time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(state.deadline)),
    )

    if dry_run:
        LOG.info("dry-run: would shut the machine down now")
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


def cancel_timer(path: Optional[str] = None) -> int:
    """Clear an armed timer. Returns the process exit code."""
    target = path or state_module.state_path()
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


def _expire_if_needed(
    current: Optional[TimerState], path: str, now: Optional[float] = None
) -> Optional[TimerState]:
    """Clear an expired timer and return the remaining active state."""
    if current is None:
        return None
    if not current.is_expired(now):
        return current
    LOG.info("timer expired, clearing state")
    state_module.clear_state(path)
    return None


def run_once(path: Optional[str] = None, dry_run: bool = False) -> int:
    """Perform a single state check. Returns the process exit code."""
    target = path or state_module.state_path()
    current = state_module.read_state(target)
    current = _expire_if_needed(current, target)
    if current is None:
        LOG.info("no active timer")
        return 0
    if current.duration > MAX_DURATION_SECONDS:
        LOG.error("stored timer exceeds the maximum duration, refusing to act")
        return 1
    _shutdown_if_active(current, dry_run=dry_run)
    return 0

def print_status(dry_run: bool = False) -> int:
    """Report the current timer state without changing anything."""
    target = state_module.state_path()
    current = state_module.read_state(target)
    if current is None:
        print("no active timer (state file: %s)" % target)
        return 0
    remaining = current.remaining_seconds()
    print(
        "timer active: %d seconds remaining, deadline %s"
        % (
            remaining,
            time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(current.deadline)),
        )
    )
    if dry_run:
        print("dry-run: would run '%s'" % " ".join(POWER_OFF_COMMAND))
    return 0


def run_forever(
    path: Optional[str] = None,
    dry_run: bool = False,
    grace: float = BOOT_GRACE_SECONDS,
) -> int:
    """Watch the state file and power the machine off whenever a timer is armed."""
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
    last_attempt = None
    try:
        while not stopping["flag"]:
            current = state_module.read_state(target)
            current = _expire_if_needed(current, target)
            if current is not None:
                if current.duration <= MAX_DURATION_SECONDS:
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
        description="Keep the machine powered off until the configured timer expires.",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="report what would happen without powering the machine off",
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
        help="arm a timer of SECONDS (max %d) and shut the machine down"
        % MAX_DURATION_SECONDS,
    )
    parser.add_argument(
        "--cancel",
        action="store_true",
        help="clear an armed timer",
    )
    parser.add_argument(
        "--state-file",
        default=None,
        help="path of the state file (defaults to %s)" % state_module.state_path(),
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

    if args.arm is not None:
        return arm_timer(args.arm, args.state_file, dry_run=args.dry_run)
    if args.cancel:
        return cancel_timer(args.state_file)
    if args.status:
        return print_status(args.dry_run)
    if args.once:
        return run_once(args.state_file, dry_run=args.dry_run)
    return run_forever(
        args.state_file, dry_run=args.dry_run, grace=args.grace
    )


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
