# Project Notes (Keep Me Out Linux)
- **Branch:** main
- **Current Task:** 0.3.4 fixes the study kiosk display and LiveMCQ launch:
  the countdown forces the Yaru padlock, `kiosk-hints` removes xfwm4
  decorations with the correct `_MOTIF_WM_HINTS` type, and `study-waydroid`
  force-stops LiveMCQ and puts Android offline before launch so a Play Store
  update is loaded and the offline UI is used.
- **Blockers:** None in unit tests. Live study arm test is the user's call
  (do not start kiosk targets by hand).
- **Next Steps:**
  1. Install the next `keepmeout_0.3.4_all.deb`, then `systemctl daemon-reload`.
  2. Refresh LiveMCQ online in Waydroid once, then arm a short study timer.
  3. Verify: padlock (not key), no titlebar buttons, LiveMCQ process starts
     after the APK update, and the offline pages load without timeouts.
- **Architecture Index:**
  - `docs/arch/state.md` — mode/version-2 state, `MODE_APP`/`MODE_STUDY`.
  - `docs/arch/daemon.md` — early-boot gate, kiosk targets, owner sidecar.
  - `docs/arch/ui.md` — mode selector, preflight, cancel rules.
  - `docs/arch/lock.md` — lock target, cage, PAM, recovery.
  - `docs/arch/app.md` — YPT kiosk, data bridge, bwrap sandbox.
  - `docs/arch/study.md` — YPT + LiveMCQ kiosk, third screen, safety.
  - `docs/arch/packaging.md` — `.deb` layout, units, maintainer scripts.
