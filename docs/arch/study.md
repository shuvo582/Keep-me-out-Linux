# Study kiosk (YPT + LiveMCQ)

A kiosk sibling of app mode: one X session on tty1 with two full-screen
windows, Desky/YPT first and LiveMCQ (Waydroid) behind Alt-Tab. Offline.

## Files

- `keepmeout/state.py` - `MODE_STUDY`, part of `LOCK_TARGET_MODES`.
- `keepmeout/daemon.py` - `STUDY_TARGET`, `_enforce_study`, `_finish_study_mode`,
  `_write_study_user`, arm preflight via `appmode.study_problem`.
- `keepmeout/appmode.py` - `study_problem()` (Desky, Waydroid userdata,
  LiveMCQ package).
- `packaging/systemd/keepmeout-study.target` - boot target; conflicts with
  getty, display manager, ssh and the network managers.
- `packaging/keepmeout/study-enforce` - reaps every session whose TTY is not
  tty1, stops gettys/DM/ssh/network, runtime-masks gettys.
- `packaging/systemd/keepmeout-study-ui.service` - `xinit` + `Xorg :9 vt1`.
- `packaging/keepmeout/study-session` - xfwm4 (no panel) + cage + Desky,
  supervisors for both, re-focuses Desky while Android boots.
- `packaging/keepmeout/desky-kiosk` - bwrap wrapper using the real Desky data
  and forcing the X11 backend (`KEEPMEOUT_KIOSK_BACKEND=x11`).
- `packaging/keepmeout/ypt-kiosk` - takes `KEEPMEOUT_KIOSK_HOME/DATA` and an
  optional explicit backend; the root-owned conffile still decides app mode.
- `packaging/xorg/50-keepmeout-kiosk.conf` - `DontVTSwitch`, `DontZap`.

## Account and data

The kiosk runs as the invoking user (`PKEXEC_UID`) so Waydroid reuses
`~/.local/share/waydroid/data` (logged-in LiveMCQ) and Desky uses its real
preferences. No copy, no merge: offline study sessions stay in the real DB
and sync after unlock. `keepmeoutd` writes the account as a runtime drop-in
(`/run/systemd/system/keepmeout-study-ui.service.d/10-user.conf`) before every
arm and every boot re-arm, and removes it when the timer ends.

## Lifecycle

1. Arm writes state, the owner sidecar, the user drop-in, masks gettys, sets
   `keepmeout-study.target` as default and starts it.
2. `study-enforce` terminates other logins and cuts the network.
3. `study-session` starts xfwm4, cage (`waydroid-x11 --inside --kiosk`) and
   Desky; the focus watchdog re-raises Desky only while Android's window does
   not exist yet, then stops so Alt-Tab is not fought.
4. Expiry stops the UI unit, unmasks gettys, removes the drop-in and restores
   the previous target.

## LiveMCQ launch

`study-session` puts a `waydroid` symlink to `study-waydroid` at the front of
`PATH` before starting the configured launcher. The launcher still starts the
session and waits for Android; the shim intercepts `waydroid app launch` and:

- `am force-stop com.livemcq.livemcq`, so a Play Store update is actually
  loaded instead of bringing an older task to the front;
- enables airplane mode, disables Wi-Fi/data and sets `eth0` down, so
  `connectivity_plus` reports no network and LiveMCQ uses its downloaded
  offline UI instead of timing out against the host-cut network;
- logs `versionName` to `/tmp/keepmeout-study.log` for diagnosis.

The cached UI and offline database are not part of the APK update. After a
Play Store update, open LiveMCQ online in Waydroid once and let it refresh
before arming; otherwise the kiosk can only show the older cache.

## Verified facts

- LiveMCQ cold-starts and renders **offline** (`Displayed +53s`), so the
  kiosk keeps the network managers stopped.
- cage exits when Android's only surface closes; the session supervisor
  restarts it, and the container dies with the session.
- Waydroid must not run concurrently with a desktop session (`waydroid session
  stop` first); a stale `wayland-0` socket breaks the next session.
- Xorg :9 (not :0/:1) because cage's Xwayland takes :1.
- YPT + LiveMCQ together use ~1.1 GB free on this machine.
- The kiosk X server must run as the kiosk user: `ypt-kiosk` refuses an X
  socket owned by another uid, and Xorg refuses non-console users, so the PAM
  session plus `chvt 1` in the unit is what makes it work. `Xorg.wrap` only
  looks at fds 0-2, so the unit must also set `StandardInput=tty`;
  `TTYPath=/dev/tty1` alone leaves stdin on `/dev/null` and Xorg refuses with
  "Only console users are allowed to run the X server".
- `StandardInput=tty` makes systemd keep `CAP_WAKE_ALARM` on the service. A
  non-setuid `bwrap` refuses to run while any capability is held ("Unexpected
  capabilities but not setuid"), so the same unit empties
  `CapabilityBoundingSet=`. Keep the two settings together.
- Two X servers on one GPU: the second one takes DRM master and the first
  loses DRI3, so cage on the desktop fails until the spare Xorg is stopped.

## Third screen and window rules

- `keepmeout-lock-ui --deadline-file /run/keepmeout/study-deadline` runs as the
  third window; keepmeoutd writes that 0644 epoch file so the unprivileged
  clock never reads the root-only state. It is a normal managed window (no
  skip-taskbar/skip-pager/always-on-top hints) so xfwm4's Alt-Tab can reach
  it again after switching to YPT or LiveMCQ.
- The session loop sets `_NET_WM_STATE_FULLSCREEN` and runs `kiosk-hints` on
  every window every 2 s, so no titlebar, minimize, maximize or close button
  exists. `kiosk-hints` writes `_MOTIF_WM_HINTS` with the property type
  xfwm4 expects; `xprop -f ... 32c -set` writes CARDINAL and xfwm4 ignores it.
- The countdown forces the Yaru icon theme, so mode 4 keeps the same padlock
  as lock mode instead of falling back to the key-shaped
  `dialog-password` icon when the user's theme lacks `system-lock-screen`.
- `study-keys` grabs Alt+F4/F9/F10/Space on the root window; Alt+Tab is left to
  xfwm4.

## Safety

- Every kiosk unit has `ExecStartPre=+/usr/lib/keepmeout/require-timer MODE`;
  a screen cannot start without a matching, unexpired timer. The one
  exception is the lock screen under an armed **study** timer when the
  `study-fallback` marker exists (and under an armed **app** timer when
  `app-fallback` exists), so the fallback is visible instead of blank.
- Every kiosk unit also runs `wait-for-drm` before starting its compositor or
  X server, so a cold boot does not race the GPU driver and logind seat.
- `study-session` writes `/run/user/<uid>/keepmeout-study-ready` once the YPT
  *or* countdown window is on screen. keepmeoutd falls back to the lock
  countdown if neither exists after 90 s or the unit failed, and records
  `study-fallback` so later boots use the lock screen directly.

## Warm screen

`study-session` hardcodes `STUDY_TEMPERATURE=3140` and runs `/usr/bin/xsct` at
start and every 60 s, so the whole kiosk X server (YPT, LiveMCQ, countdown) is
warm. The same loop runs `xset s off -dpms s noblank` so the kiosk output never
blanks on its own. The standalone lock target runs cage on DRM, where xsct
cannot apply.

## Reboots

`study-started-at` stores the epoch *and* the kernel boot id. After a reboot
the id differs, so the daemon gives the kiosk a fresh 90 s instead of treating
the missing `/run/user` marker as a failure. The deadline itself never changes.
`keepmeout-study-ui.service` is ordered after `keepmeoutd.service` so the
runtime `User=` drop-in and `/run/keepmeout/study-deadline` exist before the
kiosk session starts.
