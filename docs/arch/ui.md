# GTK3 user interface

Unprivileged window that picks a timer and a mode. All privileged work goes
through Polkit: the window never writes `/var/lib/keepmeout`.

## Files

- `keepmeout/ui.py` - the window.
- `packaging/desktop/keepmeout-ui.desktop` - the desktop entry.
- `debian/keepmeout-ui` - the entry point installed as `/usr/bin/keepmeout-ui`.
- `keepmeout/lock_ui.py` - the full-screen lock screen.

## Key symbols

| Symbol | Line | Role |
| --- | --- | --- |
| `POLKIT_HELPER` | `ui.py:26` | `pkexec`. |
| `DAEMON_BINARY` | `ui.py:28` | `keepmeoutd`, the privileged helper. |
| `PRESETS` | `ui.py:31` | The three timers from `state.DURATION_PRESETS`. |
| `MODE_OPTIONS` | `ui.py:34` | Shut-down, lock-screen and YPT-only choices. |
| `MODE_DESCRIPTIONS` | `ui.py:39` | Description text for each mode. |
| `run_privileged()` | `ui.py:58` | Runs the helper through `pkexec`. |
| `KeepMeOutWindow` | `ui.py:77` | The main window. |
| `_selected_mode()` | `ui.py:171` | Reads the mode combo box. |
| `_on_mode_changed()` | `ui.py:174` | Updates the description and status. |
| `_on_start()` | `ui.py:210` | Calls `pkexec keepmeoutd --arm N --mode MODE`. |
| `_on_cancel()` | `ui.py:227` | Calls `pkexec keepmeoutd --cancel`. |
| `_refresh()` | `ui.py:246` | Countdown, mode text and cancel sensitivity. |

## Privileged operations

The window calls:

```
pkexec keepmeoutd --arm SECONDS --mode shutdown|lock
pkexec keepmeoutd --cancel
```

`pkexec` matches the Polkit action by `/usr/bin/keepmeoutd` and the first
argument (`--arm` or `--cancel`). Extra arguments are validated by the helper;
notably `--state-file` is refused unless the development environment variable
is set.

## Cancel rules

- A shutdown timer can be cancelled from the UI or with `--cancel`.
- An active kiosk timer (lock or app) cannot be cancelled: the button is
  disabled and the helper returns exit code 3. Only the deadline unlocks the
  device.
- Re-arming is refused while any timer is active (exit code 4).
- App mode runs `appmode.login_problem()` before `pkexec`; the helper refuses
  with exit code 5 if Desky is signed out, expired or has no cached profile,
  or if `/etc/keepmeout/app-backend` is malformed.

## Lock screen

`keepmeout/lock_ui.py` is started by `keepmeout-lock-ui.service` under
`cage`. It shows a lock icon and a live countdown, has no buttons, ignores
close requests and consumes key presses. It is only a display; the lock
target and the absence of login services are the actual enforcement.

The countdown forces the Yaru icon theme before building the window. Lock mode
gets Yaru from `/etc/gtk-3.0/settings.ini`, but the study kiosk runs as the
invoking user whose theme may lack `system-lock-screen`; without the explicit
theme it fell back to the key-shaped `dialog-password` icon.

## Arming rules

- No preset is selected on open; Start stays disabled until a duration is
  picked, and the button names the mode and minutes.
- A warning dialog repeats the duration and that it cannot be cancelled.
- Every kiosk unit additionally gates on `require-timer MODE`, so a manual
  `systemctl start` cannot show a kiosk screen without a live timer.
- The countdown UI uses an explicit dark stylesheet (`KEEPMEOUT_LIGHT=1` opts
  out), so it never appears white on a light system theme.
