# Keep Me Out

Shut the machine down immediately and keep it off until the timer you set runs
out. Powering the machine back on during an active timer shuts it down again
as soon as the system is up.

## Features

- Preset timers: 20 minutes, 1 hour, 4 hours.
- Custom timer: any whole number of minutes from 1 to 240.
- Maximum timer: 4 hours (14400 seconds), enforced in the state manager.
- The timer survives reboots: it is stored on disk with an absolute deadline.
- The daemon runs at early boot, before any user session, so the shutdown
  happens again on every boot while the timer is armed.

## How it works

| Component | Path | Role |
| --- | --- | --- |
| State manager | `keepmeout/state.py` | Atomic JSON state file, hard duration cap |
| Daemon | `keepmeout/daemon.py` | Root service, enforces the shutdown, serves the control socket |
| UI | `keepmeout/ui.py` | Unprivileged GTK3 window, talks to the daemon over a Unix socket |

The daemon runs as root and owns a local control socket in
`/run/keepmeout/control.sock`. The GTK window runs as the user and sends
requests over that socket. The daemon checks the `org.keepmeout.manage` Polkit
action **for the calling user**, so the session agent asks for the user's
password rather than trusting the daemon's own root identity.

## Development

```sh
export KEEPMEOUT_STATE_DIR=/tmp/keepmeout-state
python3 -m keepmeout.daemon --dry-run --status
python3 -m unittest discover -s tests -v
```

The daemon never powers the machine off while `--dry-run` is set.

## License

GPL-3.0-or-later.
