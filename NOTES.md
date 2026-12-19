# Project Notes (Keep Me Out Linux)
- **Branch:** main
- **Current Task:** Fix the study kiosk X server. 0.3.2 adds
  `StandardInput=tty` to `keepmeout-study-ui.service`; `Xorg.wrap` refuses to
  start unless stdin is a VT (char device major 4), so with `TTYPath` alone the
  kiosk fell back to the lock screen.
- **Blockers:** None in unit tests. Live study arm test is the user's call
  (do not start kiosk targets by hand).
- **Next Steps:**
  1. Install `keepmeout_0.3.2_all.deb`, then `systemctl daemon-reload`.
  2. Arm a short study timer; YPT must render, Alt-Tab must reach LiveMCQ and
     the countdown. A fallback still shows the lock screen, never a blank VT.
  3. If Xorg starts but input/VT fails, check `~/.local/share/xorg/Xorg.9.log`
     for logind seat errors.
- **Architecture Index:**
  - `docs/arch/state.md` — mode/version-2 state, `MODE_APP`/`MODE_STUDY`.
  - `docs/arch/daemon.md` — early-boot gate, kiosk targets, owner sidecar.
  - `docs/arch/ui.md` — mode selector, preflight, cancel rules.
  - `docs/arch/lock.md` — lock target, cage, PAM, recovery.
  - `docs/arch/app.md` — YPT kiosk, data bridge, bwrap sandbox.
  - `docs/arch/study.md` — YPT + LiveMCQ kiosk, third screen, safety.
  - `docs/arch/packaging.md` — `.deb` layout, units, maintainer scripts.
