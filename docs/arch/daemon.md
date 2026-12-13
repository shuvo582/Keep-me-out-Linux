# Daemon

Root service that enforces the shutdown. It starts before any user session, so
powering the machine on during an active timer shuts it down again as soon as
the system is up.

## Files

- `keepmeout/daemon.py` - the daemon and the privileged helper.
- `packaging/systemd/keepmeoutd.service` - the unit, installed as
  `/usr/lib/systemd/system/keepmeoutd.service`.
- `debian/keepmeoutd` - the entry point installed as `/usr/bin/keepmeoutd`.

## Key symbols

| Symbol | Line | Role |
| --- | --- | --- |
| `POWER_OFF_COMMAND` | `daemon.py:34` | `systemctl poweroff`. |
| `SERVICE_NAME` | `daemon.py:36` | `keepmeoutd.service`. |
| `BOOT_GRACE_SECONDS` | `daemon.py:38` | Wait after boot before acting. |
| `POLL_INTERVAL_SECONDS` | `daemon.py:40` | Poll period while a timer runs. |
| `POWER_OFF_RETRY_SECONDS` | `daemon.py:43` | Backoff between two attempts. |
| `WAKE_SIGNAL` | `daemon.py:45` | `SIGUSR1` makes the daemon re-check now. |
| `power_off()` | `daemon.py:58` | Runs `systemctl poweroff`, raises `PowerOffError`. |
| `wake_daemon()` | `daemon.py:75` | `systemctl kill -s SIGUSR1`. |
| `arm_timer()` | `daemon.py:89` | Writes the state, then wakes or powers off. |
| `cancel_timer()` | `daemon.py:126` | Clears the state. |
| `_shutdown_if_active()` | `daemon.py:136` | The shutdown decision, with backoff. |
| `_expire_if_needed()` | `daemon.py:163` | Clears a timer whose deadline passed. |
| `run_once()` | `daemon.py:176` | A single check, used by `--once`. |
| `print_status()` | `daemon.py:190` | Human readable status. |
| `run_forever()` | `daemon.py:210` | The main loop. |
| `main()` | `daemon.py:316` | CLI entry point. |

## Modes

| Command | Role |
| --- | --- |
| `keepmeoutd` | The service. Runs forever. |
| `keepmeoutd --once` | One check, then exit. |
| `keepmeoutd --status` | Print the timer state. |
| `keepmeoutd --arm SECONDS` | Arm a timer, then shut down. Privileged. |
| `keepmeoutd --cancel` | Clear the timer. Privileged. |

`--dry-run` is accepted by every mode and never powers the machine off.

## Boot behaviour

`WantedBy=multi-user.target` plus `Before=getty.target graphical.target` starts
the daemon before any login. After `BOOT_GRACE_SECONDS` it reads the state
file: an armed timer triggers `systemctl poweroff`, an expired timer is
cleared, and no timer leaves the machine alone.

## Authorization

The daemon runs as root and `systemctl poweroff` from a privileged client is
not subject to a Polkit prompt. The privileged helper is only reachable by
users who pass Polkit, which is checked by `pkexec` before the binary runs.
