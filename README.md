# Keep Me Out

Shut the machine down or lock it until the timer you set runs out. The timer
survives reboots, so powering the machine back on during an active timer
returns to the same state.

## Modes

- **Shut down**: the machine powers off immediately and powers off again on
  every boot until the timer expires.
- **Lock screen**: the machine switches to a full-screen lock screen with no
  getty, display manager, SSH or user session. A reboot boots straight back
  into the lock screen. Only the timer unlocks it.

## Features

- Preset timers: 20 minutes, 1 hour, 4 hours.
- Custom timer: any whole number of minutes from 1 to 720.
- Maximum timer: 12 hours (43200 seconds), enforced in the state manager.
- The timer survives reboots: it is stored on disk with an absolute deadline.
- The daemon runs at early boot, before any user session, so the selected
  mode is enforced again on every boot.
- Lock mode has no cancel path; an active lock can only end at its deadline.

## How it works

| Component | Path | Role |
| --- | --- | --- |
| State manager | `keepmeout/state.py` | Atomic JSON state, mode, hard duration cap |
| Daemon | `keepmeout/daemon.py` | Root service, early-boot gate, mode enforcement |
| UI | `keepmeout/ui.py` | Unprivileged GTK3 window, talks through Polkit |
| Lock UI | `keepmeout/lock_ui.py` | Full-screen countdown run by `cage` |

The daemon runs as root and writes the timer state under
`/var/lib/keepmeout`. The GTK window runs as the user and calls
`pkexec keepmeoutd --arm SECONDS --mode MODE`. Polkit asks for the user's
password before the helper runs.

## Lock mode

`keepmeoutd --arm SECONDS --mode lock` writes the timer, saves the current
systemd default target, and switches to `keepmeout-lock.target`. That target
conflicts with `getty.target`, `display-manager.service`, `ssh.service` and
`ssh.socket`; a one-shot helper terminates existing logins first. The
`keepmeout-lock-ui.service` unit runs `cage` plus the GTK countdown as the
unprivileged `keepmeout` user.

When the timer expires the daemon clears the state, restores the previous
default target and isolates it, which stops the lock target and starts the
normal session again.

## Limits

This is a self-discipline tool, not a security boundary:

- An administrator can stop, mask, disable or remove the service.
- Physical access can bypass it: GRUB editing, rescue mode, a live USB, disk
  removal, a hard power cut, or changing the BIOS clock.
- The timer uses wall-clock time, so changing the clock can expire or extend
  it.
- Prevented in lock mode: the shutdown-inhibitor loophole, the 5-second login
  window, and cancelling or re-arming an active lock timer.

## Development

```sh
export KEEPMEOUT_STATE_DIR=/tmp/keepmeout-state
python3 -m keepmeout.daemon --dry-run --status
python3 -m unittest discover -s tests -v
```

`--dry-run` is read-only: it does not write the state or change the running
system. `--state-file` is for development only and is refused unless
`KEEPMEOUT_ALLOW_STATE_FILE=1` is set; Polkit clears the environment, so the
privileged helper cannot use it.

## License

GPL-3.0-or-later.
