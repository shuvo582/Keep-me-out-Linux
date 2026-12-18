# Project Notes (Keep Me Out Linux)
- **Branch:** main
- **Current Task:** YPT-only app mode — offline kiosk around Desky, seeded
  from the signed-in user's `shared_preferences.json`, with merge-back.
- **Blockers:** None in unit tests. Real-machine verification is pending.
- **Next Steps:**
  1. Build the `.deb` in CI and install it on the real machine.
  2. Verify Desky starts under `cage`/Wayland with the copied prefs, offline,
     and that `url_launcher`/the updater cannot open a browser. If a plugin
     fails under Wayland, set `x11` in `/etc/keepmeout/app-backend` and
     re-check; X11 delegates to cage's Xwayland outside bwrap.
  3. Verify the bwrap GPU path (`/dev/dri`, `SupplementaryGroups=render`);
     fall back to software rendering if needed.
  4. Verify app arm → reboot → expiry → data merge, and the getty runtime
     mask/unmask.
  5. Test package removal while an app timer is armed.
- **Architecture Index:**
  - `docs/arch/state.md` — mode/version-2 state, `MODE_APP`, validation.
  - `docs/arch/daemon.md` — early-boot gate, app target, owner sidecar.
  - `docs/arch/ui.md` — mode selector, app preflight, cancel rules.
  - `docs/arch/lock.md` — lock target, cage, PAM, recovery.
  - `docs/arch/app.md` — YPT kiosk, data bridge, bwrap sandbox.
  - `docs/arch/packaging.md` — `.deb` layout, units, maintainer scripts.
