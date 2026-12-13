# Project Notes (Keep Me Out Linux)
- **Branch:** main
- **Current Task:** Phase 1 — Core state manager, early-boot `keepmeoutd` systemd daemon, GTK3 UI, and `.deb` CI workflow.
- **Blockers:** None
- **Next Steps:**
  1. Install the built `.deb` on a real machine and verify the early-boot shutdown.
  2. Verify the Polkit prompt appears for the unprivileged UI.
  3. Add a `docs/arch/` page for any further feature.
- **Architecture Index:**
  - `docs/arch/state.md` — atomic JSON state, 14400s hard cap.
  - `docs/arch/daemon.md` — early-boot `keepmeoutd`, `--dry-run`, `systemctl poweroff`.
  - `docs/arch/ui.md` — GTK3 window, Polkit via `pkexec`.
  - `docs/arch/packaging.md` — `debian/` layout and the `.deb` CI workflow.
