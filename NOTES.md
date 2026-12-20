# Project Notes (Keep Me Out Linux)
- **Branch:** main
- **Current Task:** 0.3.5 fixes the YPT-only cold-boot failure after a power
  off: kiosk UIs wait for the real DRM card to be registered with logind
  (`wait-for-drm`), `app-session` supervises cage and restarts a failed start,
  and app mode falls back to the lock countdown if YPT never renders.
- **Blockers:** None in unit tests. Live cold-boot test is the user's call
  (do not start kiosk targets by hand).
- **Next Steps:**
  1. Install the next `keepmeout_0.3.5_all.deb`, then `systemctl daemon-reload`.
  2. Arm a short YPT-only timer, power off with the power button, boot, and
     verify the journal shows `wait-for-drm` -> `app-session` ready -> Desky
     with no `app-fallback` marker.
  3. Verify timer expiry still merges the YPT data and returns to the desktop.
- **Architecture Index:**
  - `docs/arch/state.md` — mode/version-2 state, `MODE_APP`/`MODE_STUDY`.
  - `docs/arch/daemon.md` — early-boot gate, kiosk targets, owner sidecar.
  - `docs/arch/ui.md` — mode selector, preflight, cancel rules.
  - `docs/arch/lock.md` — lock target, cage, PAM, recovery.
  - `docs/arch/app.md` — YPT kiosk, data bridge, bwrap sandbox.
  - `docs/arch/study.md` — YPT + LiveMCQ kiosk, third screen, safety.
  - `docs/arch/packaging.md` — `.deb` layout, units, maintainer scripts.
