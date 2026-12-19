# Project Notes (Keep Me Out Linux)
- **Branch:** main
- **Current Task:** Fix the study-mode black screen: the render fallback now
  switches to a lock screen that is allowed to start under an armed study
  timer; the study UI starts after keepmeoutd writes its /run drop-in, the
  countdown window counts as "rendered", and the kiosk X session disables
  screen blanking/DPMS.
- **Blockers:** None in unit tests. Rebuild the .deb; live arm test is the
  user's call (do not start kiosk targets by hand).
- **Next Steps:**
  1. Rebuild and install the `.deb`, then `systemctl daemon-reload`.
  2. Arm a short study timer; if Desky is slow, the countdown must be visible
     and Alt-Tab reachable instead of a black VT.
  3. Reboot during an armed study timer: the kiosk must start as the invoking
     user (check `/run/systemd/system/keepmeout-study-ui.service.d/10-user.conf`
     exists before the session starts).
- **Architecture Index:**
  - `docs/arch/state.md` — mode/version-2 state, `MODE_APP`/`MODE_STUDY`.
  - `docs/arch/daemon.md` — early-boot gate, kiosk targets, owner sidecar.
  - `docs/arch/ui.md` — mode selector, preflight, cancel rules.
  - `docs/arch/lock.md` — lock target, cage, PAM, recovery.
  - `docs/arch/app.md` — YPT kiosk, data bridge, bwrap sandbox.
  - `docs/arch/study.md` — YPT + LiveMCQ kiosk, third screen, safety.
  - `docs/arch/packaging.md` — `.deb` layout, units, maintainer scripts.
