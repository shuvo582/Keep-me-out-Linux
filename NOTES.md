# Project Notes (Keep Me Out Linux)
- **Branch:** main
- **Current Task:** Phase 2 — lock mode, boot-gate ordering, inhibitor handling, strict cancel rules, and the state-file/pkexec fix.
- **Blockers:** None
- **Next Steps:**
  1. Build the `.deb` in CI and install it on a real machine.
  2. Verify `cage` starts on the target GPU, the PAM session gets a seat, and the lock screen covers all outputs.
  3. Verify a reboot with an active lock returns to the lock target and a timer expiry restores the display manager.
  4. Test package removal while locked restores `graphical.target`.
- **Architecture Index:**
  - `docs/arch/state.md` — mode/version-2 state, deadline validation.
  - `docs/arch/daemon.md` — early-boot gate, inhibitor handling, mode dispatch.
  - `docs/arch/ui.md` — mode selector, strict cancel rules, lock UI.
  - `docs/arch/lock.md` — lock target, cage, PAM, recovery.
  - `docs/arch/packaging.md` — `.deb` layout, units, maintainer scripts.
