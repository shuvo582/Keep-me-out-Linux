# Project Notes (Keep Me Out Linux)
- **Branch:** main
- **Current Task:** Study kiosk mode shipped as 0.3.0 — YPT + LiveMCQ in one
  offline X session, dark countdown as the third Alt-Tab screen, no window
  decorations, and a hard "no kiosk without a timer" gate.
- **Blockers:** None in unit tests. Live arm test is the user's call.
- **Next Steps:**
  1. Install `~/Opencode/keepmeout_0.3.0_all.deb` (upgrade over 0.2.0; do not
     purge) and run `systemctl daemon-reload`.
  2. Open Keep Me Out; confirm Start stays disabled until a duration is picked
     and the warning dialog names mode + minutes.
  3. `systemctl start keepmeout-study.target` without a timer must fail with
     "refusing to start a kiosk with no timer armed".
  4. First armed test: 3 minutes, Desky first, Alt-Tab -> LiveMCQ -> countdown,
     no titlebars, network down. Fallback covers a failed Xorg.
  5. Never start kiosk targets or study-session by hand outside the tests.
- **Architecture Index:**
  - `docs/arch/state.md` — mode/version-2 state, `MODE_APP`/`MODE_STUDY`.
  - `docs/arch/daemon.md` — early-boot gate, kiosk targets, owner sidecar.
  - `docs/arch/ui.md` — mode selector, preflight, cancel rules.
  - `docs/arch/lock.md` — lock target, cage, PAM, recovery.
  - `docs/arch/app.md` — YPT kiosk, data bridge, bwrap sandbox.
  - `docs/arch/study.md` — YPT + LiveMCQ kiosk, third screen, safety.
  - `docs/arch/packaging.md` — `.deb` layout, units, maintainer scripts.
