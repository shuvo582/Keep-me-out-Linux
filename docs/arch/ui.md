# GTK3 user interface

Unprivileged window that picks a preset or custom timer and shows the
remaining time. All privileged work goes through Polkit.

## Files

- `keepmeout/ui.py` - the window.
- `packaging/desktop/keepmeout-ui.desktop` - the desktop entry.
- `debian/keepmeout-ui` - the entry point installed as `/usr/bin/keepmeout-ui`.

## Key symbols

| Symbol | Line | Role |
| --- | --- | --- |
| `POLKIT_HELPER` | `ui.py:26` | `pkexec`. |
| `DAEMON_BINARY` | `ui.py:28` | `keepmeoutd`, the privileged helper. |
| `PRESETS` | `ui.py:31` | The three timers from `state.DURATION_PRESETS`. |
| `CUSTOM_MIN_MINUTES` / `CUSTOM_MAX_MINUTES` | `ui.py:36` | Custom timer range (1–240 minutes). |
| `run_privileged()` | `ui.py:40` | Runs the helper through `pkexec`. |
| `KeepMeOutWindow` | `ui.py:59` | The main window. |
| `_build()` | `ui.py:76` | Widgets: presets, custom spin button, selection/status labels, buttons. |
| `_on_preset_toggled()` | `ui.py:145` | Selects a preset and updates the spin button. |
| `_on_custom_toggled()` | `ui.py:151` | Selects the custom timer and enables its spin button. |
| `_on_custom_changed()` | `ui.py:157` | Re-reads the custom minutes while it is selected. |
| `_update_selection()` | `ui.py:165` | Shows the current selection and refreshes the Start button. |
| `_on_start()` | `ui.py:172` | Arms the timer through `pkexec`. |
| `_on_cancel()` | `ui.py:182` | Cancels the timer through `pkexec`. |
| `_refresh()` | `ui.py:201` | Reads the state and updates the countdown. |
| `main()` | `ui.py:234` | Starts `Gtk.main()`. |

## Privileged operations

The window itself runs as the user and never writes the state file. It calls

```
pkexec keepmeoutd --arm SECONDS
pkexec keepmeoutd --cancel
```

`pkexec` resolves the action by the program path and the first argument, which
is why the policy file defines one action per operation. The user is asked for
their password by the session Polkit agent.

## Polkit policy

`packaging/polkit/org.keepmeout.policy` defines two actions:

| Action id | `exec.argv1` |
| --- | --- |
| `org.keepmeout.arm` | `--arm` |
| `org.keepmeout.cancel` | `--cancel` |

Both carry `exec.path=/usr/bin/keepmeoutd`. The action ids must stay
distinct: Polkit registers actions in a table keyed by the action id, so two
actions sharing one id would overwrite each other.
