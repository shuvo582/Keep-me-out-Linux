# State manager

Single source of truth for an armed timer. The timer must survive a power
cycle, so the state is stored on disk with an absolute deadline and a mode.

## Files

- `keepmeout/state.py` - the whole module.
- Runtime state: `/var/lib/keepmeout/state.json` (root only, `StateDirectory=`).

## Key symbols

| Symbol | Line | Role |
| --- | --- | --- |
| `STATE_VERSION` | `state.py:22` | Current schema version, 2. |
| `MIN_DURATION_SECONDS` | `state.py:25` | Shortest allowed timer, 60. |
| `MAX_DURATION_SECONDS` | `state.py:27` | Hard cap, 43200 (12 hours). |
| `MODE_SHUTDOWN` / `MODE_LOCK` / `MODE_APP` | `state.py:30` | Supported enforcement modes. |
| `LOCK_TARGET_MODES` | `state.py:36` | Modes enforced through a kiosk target. |
| `validate_duration()` | `state.py:58` | Raises `ValueError` outside 60..43200. |
| `validate_mode()` | `state.py:75` | Raises `ValueError` for an unknown mode. |
| `TimerState` | `state.py:85` | Frozen dataclass: timestamps, mode, duration. |
| `TimerState.remaining_seconds()` | `state.py:94` | Whole seconds left, never negative. |
| `TimerState.from_dict()` | `state.py:112` | Rebuilds and re-validates a state. |
| `create_state()` | `state.py:139` | Builds an armed timer in a mode. |
| `read_state()` | `state.py:157` | `None` when missing, corrupt or out of range. |
| `write_state()` | `state.py:173` | Atomic write, version 2. |
| `clear_state()` | `state.py:202` | Removes the state file. |

## Schema

Version 1 states have no `mode` and are read as `shutdown`. Version 2 stores
`version`, `started_at`, `duration`, `deadline` and `mode`.

## Validation

`from_dict()` rejects a state when:

- `duration` is outside 60..43200;
- the timestamps are not finite or the deadline precedes the start;
- `deadline - started_at` does not match `duration` within one second;
- the interval exceeds the four-hour cap;
- `mode` is not `shutdown`, `lock` or `app`.

This stops a hand-edited deadline from producing a timer interval longer than
the cap.
`read_state()` treats any rejected state as "no timer" (fail-open); see the
lock documentation for the recovery path.

## Durability

`write_state()` writes to a temporary file in the same directory, `fsync`s it,
renames it over the target and then `fsync`s the directory. A power loss can
therefore never leave a half written file behind.
