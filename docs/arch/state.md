# State manager

Single source of truth for an armed timer. The timer must survive a power
cycle, so the state is stored on disk with an absolute deadline.

## Files

- `keepmeout/state.py` - the whole module.
- Runtime state: `/var/lib/keepmeout/state.json` (root only, `StateDirectory=`).

## Key symbols

| Symbol | Line | Role |
| --- | --- | --- |
| `MAX_DURATION_SECONDS` | `state.py:27` | Hard cap, 14400 (4 hours). |
| `MIN_DURATION_SECONDS` | `state.py:25` | Shortest allowed timer, 60. |
| `STATE_DIR_ENV` | `state.py:31` | `KEEPMEOUT_STATE_DIR` overrides the directory. |
| `state_dir()` | `state.py:41` | Resolves the state directory. |
| `state_path()` | `state.py:46` | Resolves the state file path. |
| `validate_duration()` | `state.py:51` | Raises `ValueError` outside 60..14400. |
| `TimerState` | `state.py:69` | Frozen dataclass: `started_at`, `duration`, `deadline`. |
| `TimerState.remaining_seconds()` | `state.py:77` | Whole seconds left, never negative. |
| `TimerState.is_expired()` | `state.py:82` | Deadline reached. |
| `TimerState.from_dict()` | `state.py:94` | Rebuilds and re-validates a state. |
| `create_state()` | `state.py:112` | Builds an armed timer. |
| `read_state()` | `state.py:125` | `None` when missing, corrupt or out of range. |
| `write_state()` | `state.py:141` | Atomic write. |
| `clear_state()` | `state.py:170` | Removes the state file. |
| `_fsync_directory()` | `state.py:181` | Makes the rename durable. |

## Durability

`write_state()` writes to a temporary file in the same directory, `fsync`s it,
renames it over the target and then `fsync`s the directory. A power loss can
therefore never leave a half written file behind.

## The 14400 second cap

The cap is enforced twice:

1. `validate_duration()` refuses anything outside 60..14400, so the UI and the
   CLI can never arm a longer timer.
2. `TimerState.from_dict()` re-validates on read, so a hand edited state file
   is treated as "no timer" instead of being obeyed.

## Providers and state

- Provider: the JSON file on disk. There is no other state store.
- The deadline is an absolute timestamp, so a reboot does not restart the timer.
