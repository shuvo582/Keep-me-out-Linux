# YPT-only mode

A kiosk sibling of lock mode. It boots into one application (Desky, the YPT
desktop client) inside a private, offline sandbox instead of the GTK countdown.

## Files

- `keepmeout/state.py` - `MODE_APP`, `LOCK_TARGET_MODES`.
- `keepmeout/daemon.py` - `APP_TARGET`, arm/enforce/expire/collect plumbing.
- `keepmeout/appmode.py` - session validation, kiosk data copy and merge-back.
- `packaging/systemd/keepmeout-app.target` - the kiosk boot target.
- `packaging/systemd/keepmeout-app-enforce.service` - first login sweep.
- `packaging/systemd/keepmeout-app-ui.service` - `app-session` + `cage`.
- `packaging/keepmeout/app-session` - supervises cage and waits for the ready
  marker; restarts if cage never reaches the sandbox.
- `packaging/keepmeout/app-enforce` - terminate non-kiosk sessions, mask gettys.
- `packaging/keepmeout/ypt-kiosk` - `bubblewrap` runner for Desky.
- `packaging/keepmeout/wait-for-drm` - wait for the real DRM card to be
  registered with logind before starting any kiosk compositor/X server.

## Key symbols

| Symbol | Role |
| --- | --- |
| `appmode.invoking_uid()` | Reads `PKEXEC_UID`; app mode refuses without it. |
| `appmode.prepare_kiosk_home()` | Validates the token/profile, strips window state, copies data to `/var/lib/keepmeout/ypt-data`. |
| `appmode.collect_kiosk_home()` | Merges offline sessions/caches back, removes the kiosk copy. |
| `appmode.login_problem()` | UI preflight; the daemon validates again. |
| `appmode.app_backend()` | Validates the root-owned display-backend conffile. |
| `daemon._enforce_app()` | Starts the app target and re-runs `app-enforce`. |
| `daemon._maybe_fall_back_app()` | Switches to the lock countdown if YPT never renders. |
| `daemon._finish_app_mode()` | Stops the kiosk UI, unmasks gettys, merges data. |

## Arming

`--mode app` requires `PKEXEC_UID`. The helper reads
`~/.local/share/com.desky.desky/shared_preferences.json`, requires
`flutter.jwt_token` with a future `exp` and `flutter.cached_user_profile`,
and copies the file (minus `flutter.window_*`) plus themes into
`/var/lib/keepmeout/ypt-data`. The state, `previous-target` and `app-owner`
are written, gettys are runtime-masked, the default target is set to
`keepmeout-app.target`, and the target is started. A failure before the state
is written refuses the arm; a failure to start the target powers off.

## Sandbox

`ypt-kiosk` runs Desky with `bwrap --unshare-all` (offline), a private home,
read-only `/usr`/`/etc`, an empty `/usr/bin`, no desktop handlers, no host
`/home`, `/run`, `/var` or media mounts, and only the display socket and
`/dev/dri`. The root-owned `ypt-data` directory is bind-mounted as the app's
`com.desky.desky` data dir, so the kiosk user cannot replace it with a
symlink. The app sees its own copied data only; `url_launcher`, the updater
and OAuth cannot start another program. The target also Conflicts with
NetworkManager, systemd-networkd, networking and iwd, so the host has no
remote-access route while the kiosk is armed.

## Display backend

Desky is a GTK3 application: one binary renders through either GDK backend,
so switching backends needs no rebuild. The root-owned conffile
`/etc/keepmeout/app-backend` selects it; the kiosk user cannot write it.

- `wayland` (default): bind cage's Wayland socket, set
  `GDK_BACKEND=wayland`. This is the verified path and keeps the whole
  application inside `bwrap`.
- `x11`: bind only cage's Xwayland socket (`/tmp/.X11-unix/X<n>`, checked to
  be a socket owned by `yptkiosk`), never the host's `X0` socket, and set
  `GDK_BACKEND=x11`. This restores Xrandr (`screen_retriever`) and X11 window
  positioning, at a cost: Xwayland runs outside `bwrap` as `yptkiosk`, so a
  bug in Xwayland or X11 handling is a host-level escape from the sandbox.
  Use it only if the Wayland run fails on real hardware.

A malformed, symlinked or non-root-owned config file makes the arm refuse and
the kiosk exit instead of guessing. An absent file means `wayland`.

## Cold boot and fallback

`keepmeout-app-ui.service` orders after `keepmeoutd`, `plymouth-quit` and
`systemd-logind`, and runs `wait-for-drm` before `app-session`. This avoids
the cold-boot race where cage opens `/dev/dri/cardN` before i915/udev/logind
has registered it (libseat "No such device", wlroots finds 0 GPUs). `ypt-kiosk`
writes `/run/user/<yptkiosk>/keepmeout-app-ready` once cage starts it; the
supervisor kills a cage that never gets there and systemd retries. If the
app kiosk still has no marker after 60 s or its unit failed, the daemon writes
`app-fallback`, starts `keepmeout-lock.target` (allowed by `require-timer`)
and skips the app session sweep so the countdown stays visible.

## Expiry

The daemon stops only the app UI (SIGTERM, so the app can queue), unmasks the
gettys, merges the kiosk preferences back, then restores the previous target,
which stops the now-headless app target. A missing state with an `app-owner`
or an active kiosk target takes the same recovery path. Queued sessions sync
after the user logs back in.

## Limits

A sandbox around a full application, not a security boundary: it has input
and a large app/kernel surface, so a bug can escape. The physical bypasses in
`docs/arch/lock.md` apply. The kiosk is offline: OAuth, updates, network
sync, Discord RPC, camera and audio are unavailable.
