# Universal Agent Rules

## 1. Two-Tier Memory System (Token & Cache Hygiene)
- **Read `NOTES.md` first** (if it exists; keep strictly under **50 lines**). It holds only: active branch, current task, blockers, next steps, and an index of `docs/arch/*.md`.
- **Permanent feature maps live in `docs/arch/<feature>.md`** (max **60 lines** per file). Record file paths, key function signatures with line numbers, and state/providers here.
- **On-demand loading only:** Read only the specific `docs/arch/<feature>.md` file relevant to the current task. Never read all files in `docs/arch/`.
- **After each task:** Update `NOTES.md` (current status/next) and the touched `docs/arch/<feature>.md`. Never bloat `NOTES.md` with old history.

## 2. Code Exploration & Minimal Edits
- **Never read whole directories or full large files.** Use `rg` / `grep` (or `@explore`) to locate symbols, then read only the exact line ranges needed.
- **Minimal, literal edits.** Match the project's existing language, framework, and architecture. No unrequested refactors, renames, reformatting, or extra dependencies.
- **Reply format:** List changed files with one concise line each. No long prose explanations.

## 3. Project Mode (Scratch vs. Fork)
- **If `UPSTREAM.md` exists or an `upstream` git remote is configured:** Treat as a fork. Isolate custom code in dedicated modules/folders (e.g., `custom/`) and avoid modifying core upstream files unless required to prevent merge conflicts.
- **Otherwise:** Treat as a greenfield/scratch project. Follow clean, modular structure from day one and create `docs/arch/<feature>.md` as each core module is built.

## 4. Build, Test & CI/CD Rules (Weak CPU / Cloud CI)
- **NEVER compile or run heavy builds locally** (no `flutter build`, `cargo build`, `npm run build`, `gradle`, etc.) unless the user explicitly asks for a quick single-file syntax check.
- **Offload builds to GitHub Actions.** Target lean production artifacts (e.g., native `.deb` on Linux with `strip --strip-unneeded` where applicable) and cache dependencies/build artifacts in `.github/workflows/`.
- **Stop immediately after `git push`:** Do NOT run `sleep`, `gh run watch`, or `gh run list` to poll CI builds. Report the pushed branch/commit and wait for the user's feedback or pasted error logs.

