# Daemon

Root service that enforces the selected mode. It starts before any user
session; in shutdown mode it powers the machine off, in lock mode it keeps the
lock target active. Powering on during an active timer returns to the same
mode.

## Files

- `keepmeout/daemon.py` - the daemon and the privileged helper.
- `packaging/systemd/keepmeoutd.service` - the main unit.
- `packaging/systemd/keepmeout-lock.target` - the lock target.
- `debian/keepmeoutd` - the entry point installed as `/usr/bin/keepmeoutd`.

## Key symbols

| Symbol | Line | Role |
| --- | --- | --- |
| `POWER_OFF_COMMAND` | `daemon.py:38` | `systemctl --check-inhibitors=no poweroff`. |
| `LOCK_TARGET` | `daemon.py:42` | `keepmeout-lock.target`. |
| `APP_TARGET` | `daemon.py:44` | `keepmeout-app.target`. |
| `KIOSK_TARGETS` | `daemon.py:46` | Targets that must never be restored as "previous". |
| `APP_OWNER_FILENAME` | `daemon.py:52` | Uid whose Desky data the kiosk copied. |
| `POWER_OFF_RETRY_SECONDS` | `daemon.py:53` | Backoff between power-off attempts. |
| `power_off()` | `daemon.py:81` | Runs the power-off command with a timeout. |
| `wake_daemon()` | `daemon.py:111` | `systemctl kill -s SIGUSR1`. |
| `set_default_target()` | `daemon.py:159` | Persists the next boot target. |
| `isolate_target()` | `daemon.py:177` | Switches the running target. |
| `start_lock_target()` | `daemon.py:195` | Starts the lock target with `--no-block`. |
| `restore_default_target()` | `daemon.py:283` | Restores the pre-lock target and retries on failure. |
| `arm_timer()` | `daemon.py:303` | Writes the state and enforces the mode. |
| `cancel_timer()` | `daemon.py:374` | Clears a shutdown timer; refuses an active lock. |
| `_enforce_lock()` | `daemon.py:442` | Keeps the lock target active. |
| `_expire_if_needed()` | `daemon.py:475` | Clears an expired timer and restores the target. |
| `run_once()` | `daemon.py:495` | The early-boot gate used by `ExecStartPre`. |
| `run_forever()` | `daemon.py:543` | The main loop. |

## Modes

| Command | Role |
| --- | --- |
| `keepmeoutd` | The service; runs forever. |
| `keepmeoutd --once` | Early-boot gate; enforces once and exits. |
| `keepmeoutd --status` | Print mode and remaining time. |
| `keepmeoutd --arm SECONDS --mode shutdown\|lock\|app` | Arm and enforce. Privileged. |
| `keepmeoutd --cancel` | Clear a shutdown timer; active kiosks refuse. |

## App mode

`--mode app` requires `PKEXEC_UID` and a usable Desky session; the helper
calls `appmode.prepare_kiosk_home()` before writing the state, records the
uid in `app-owner`, runtime-masks the getty templates, and starts
`keepmeout-app.target`. Enforcement calls `app-enforce` on every poll, and
expiry stops the app, unmasks the gettys and merges the kiosk data back.
See `docs/arch/app.md`.

## Boot behaviour

`keepmeoutd.service` has `ExecStartPre=/usr/bin/keepmeoutd --once` and is
ordered `Before=getty.target graphical.target display-manager.service
ssh.service sshd.service ssh.socket sshd.socket`. The gate runs before a login path can open. The unit also has
`StartLimitIntervalSec=0`, so a crash loop cannot leave the machine
unprotected.

## Shutdown inhibitors

`systemctl poweroff` checks inhibitor locks by default, and an active or
inactive local user may create a block inhibitor without authentication.
`POWER_OFF_COMMAND` therefore passes `--check-inhibitors=no`; the call also has
a timeout so a stuck systemctl cannot block the daemon.

`--dry-run` is read-only; `--state-file` needs `KEEPMEOUT_ALLOW_STATE_FILE=1`.
