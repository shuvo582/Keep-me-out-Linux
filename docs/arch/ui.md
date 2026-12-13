# GTK3 user interface

Unprivileged window that picks a preset timer and shows the remaining time.
All privileged work goes through Polkit.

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
| `run_privileged()` | `ui.py:34` | Runs the helper through `pkexec`. |
| `KeepMeOutWindow` | `ui.py:53` | The main window. |
| `_build()` | `ui.py:70` | Widgets: presets, status label, buttons. |
| `_on_start()` | `ui.py:116` | Arms the timer through `pkexec`. |
| `_on_cancel()` | `ui.py:126` | Cancels the timer through `pkexec`. |
| `_refresh()` | `ui.py:142` | Reads the state and updates the countdown. |
| `main()` | `ui.py:175` | Starts `Gtk.main()`. |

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
