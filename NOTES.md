# Project Notes (Keep Me Out Linux)
- **Branch:** main
- **Current Task:** 0.3.3 fixes the study kiosk: `CapabilityBoundingSet=` so
  bwrap can start Desky/YPT, `study-keys` uses the Display for keysyms, and the
  countdown is a normal managed window so xfwm4 Alt-Tab reaches it.
- **Blockers:** None in unit tests. Live study arm test is the user's call
  (do not start kiosk targets by hand).
- **Next Steps:**
  1. Install `keepmeout_0.3.3_all.deb`, then `systemctl daemon-reload`.
  2. Arm a short study timer: YPT must render, Alt-Tab must cycle YPT ->
     LiveMCQ -> countdown, and hotkeys must not close windows.
  3. Check LiveMCQ offline loading after YPT works; decide later whether study
     mode keeps the network cut.
- **Architecture Index:**
  - `docs/arch/state.md` — mode/version-2 state, `MODE_APP`/`MODE_STUDY`.
  - `docs/arch/daemon.md` — early-boot gate, kiosk targets, owner sidecar.
  - `docs/arch/ui.md` — mode selector, preflight, cancel rules.
  - `docs/arch/lock.md` — lock target, cage, PAM, recovery.
  - `docs/arch/app.md` — YPT kiosk, data bridge, bwrap sandbox.
  - `docs/arch/study.md` — YPT + LiveMCQ kiosk, third screen, safety.
  - `docs/arch/packaging.md` — `.deb` layout, units, maintainer scripts.
