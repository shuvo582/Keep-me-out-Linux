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
- **YPT only (offline)**: the machine boots into a private kiosk that runs
  only the signed-in Desky/YPT application. The kiosk has no network, no
  host home, no terminal and no browser; study sessions queue offline and are
  merged back when the timer ends.
- **YPT + LiveMCQ (offline)**: the machine boots into an offline kiosk with two
  full-screen windows: Desky/YPT first, Alt-Tab to LiveMCQ running in
  Waydroid. Desky stays inside the bubblewrap sandbox and uses its real data;
  Waydroid cannot be sandboxed the same way, so this mode is weaker than the
  lock screen. After updating LiveMCQ in Play Store, open it once online in
  Waydroid so it can refresh its cached UI and offline database before you arm.

## Features

- Preset timers: 20 minutes, 1 hour, 4 hours.
- Custom timer: any whole number of minutes from 1 to 720.
- Maximum timer: 12 hours (43200 seconds), enforced in the state manager.
- The timer survives reboots: it is stored on disk with an absolute deadline.
- The daemon runs at early boot, before any user session, so the selected
  mode is enforced again on every boot.
- Lock and app modes have no cancel path; an active kiosk can only end at its
  deadline.

## How it works

| Component | Path | Role |
| --- | --- | --- |
| State manager | `keepmeout/state.py` | Atomic JSON state, mode, hard duration cap |
| Daemon | `keepmeout/daemon.py` | Root service, early-boot gate, mode enforcement |
| UI | `keepmeout/ui.py` | Unprivileged GTK3 window, talks through Polkit |
| Lock UI | `keepmeout/lock_ui.py` | Full-screen countdown run by `cage` |
| App mode | `keepmeout/appmode.py` | Copies the signed-in Desky data into the kiosk home and merges it back |
| Kiosk sandbox | `packaging/keepmeout/ypt-kiosk` | Offline `bubblewrap` sandbox around Desky |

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

## YPT-only mode

`keepmeoutd --arm SECONDS --mode app` copies the requesting user's Desky
`shared_preferences.json` into `/var/lib/keepmeout/ypt-data`, then switches
to `keepmeout-app.target`. It refuses to arm if Desky is signed out, the saved
token is expired, or no cached profile exists, so the kiosk never opens on a
login screen.

`keepmeout-app-ui.service` runs `cage` as the unprivileged `yptkiosk` user.
`/usr/lib/keepmeout/ypt-kiosk` starts Desky inside `bubblewrap` with a private
home, no network, no session bus, no host `/home`, and an empty `/usr/bin`;
the application's URL launcher, updater and OAuth browser cannot start
anything. The kiosk's display backend comes from the root-owned conffile
`/etc/keepmeout/app-backend`: `wayland` (default, fully inside the sandbox) or
`x11` (cage's Xwayland, a compatibility fallback that adds a host-level X
process). The target also stops the common network managers
(NetworkManager, systemd-networkd, networking, iwd), so a pre-existing remote
desktop service has no route in. `app-enforce` terminates every non-kiosk login and runtime-masks
`getty@.service`, `autovt@.service` and `serial-getty@.service`; the daemon
re-runs it on every poll.

Study sessions started offline are stored in the kiosk preferences. When the
timer expires the daemon stops the kiosk, unmasks the gettys, merges the
kiosk preferences back into the user's Desky data, and restores the normal
target. The queued sessions then sync normally after unlock.

## Limits

This is a self-discipline tool, not a security boundary:

- An administrator can stop, mask, disable or remove the service.
- Physical access can bypass it: GRUB editing, rescue mode, a live USB, disk
  removal, a hard power cut, or changing the BIOS clock.
- The timer uses wall-clock time, so changing the clock can expire or extend
  it.
- Prevented in kiosk modes: the shutdown-inhibitor loophole, the 5-second
  login window, late logins, and cancelling or re-arming an active timer.
- App mode is weaker than the lock screen by design: it runs a full
  application with keyboard and pointer input. The `bubblewrap` sandbox
  closes the app's own file, browser and updater paths, but a bug in Desky,
  Flutter, the kernel or `bubblewrap` could still escape. With
  `/etc/keepmeout/app-backend` set to `x11`, cage's Xwayland also runs outside
  the sandbox, widening that surface. Use the lock screen
  when the strongest mode is required.
- App mode is offline: Google OAuth, in-app updates, network sync, Discord
  RPC, camera/live study and audio are unavailable. Sessions recorded in the
  kiosk are merged back and sync after unlock. The common network managers
  are stopped; the one enabled in systemd starts again with the normal
  target, otherwise reconnect manually.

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
