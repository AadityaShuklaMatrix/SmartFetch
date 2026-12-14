---
description: Project guardrails, privacy boundary, git workflow, and Windows pitfalls for NextGenFileSystem
---

# NextGenFileSystem Project Rules

## 1. Git Branch Workflow
- Keep `main` always clean and passing `.\.venv\Scripts\python.exe -m pytest -v`.
- Build every new feature on its own `feat/<feature-name>` branch and merge into `main` only after tests pass.

## 2. Strict Privacy Boundary (LLMs)
- Any future LLM (local or remote) may **only** receive user instructions and safe aggregate metadata (counts, extensions, folder names) to propose folder taxonomies or sorting plans.
- **Never** send raw images, PDFs, OCR text, or personal document content to an LLM. All matching happens locally with embeddings.

## 3. Verified Windows, PySide6 & Local-AI Guardrails
- **Strict Photo vs. Document separation:** Visual Photo Search (`MobileCLIP-S0`) and Documents & OCR (`BGE-small` + FTS5 + WinRT OCR) must never mix scores or lists, and must run indexing/reconciliation on independent parallel workers with safe Pause/Resume and immediate cancel + orphan GC on folder removal.
- **Hugging Face downloads:** Keep `HF_HUB_DISABLE_XET="1"` and `HF_HUB_DISABLE_SYMLINKS_WARNING="1"` set before importing `huggingface_hub`, and always try `local_files_only=True` first so startup/search never hangs on network checks.
- **ONNX CPU & RAM hygiene:**
  - Never wrap ONNX calls inside a Python `ThreadPoolExecutor`. Load/unload vision models **once per folder run**, never per micro-batch.
  - Always set `session.intra_op.allow_spinning = "0"` and `session.inter_op.allow_spinning = "0"` on every ONNX session so idle worker threads sleep at 0% CPU instead of busy-spinning.
  - Keep AI models lazy-loaded on demand (do not preload both at startup), auto-unload after idle timeout (skipping while indexing is active), and call `release_unused_memory()` (`gc.collect()` + Windows `K32EmptyWorkingSet`) after unloading.
  - For any Windows `ctypes` API calls (`GetCurrentProcess`, `K32GetProcessMemoryInfo`, `SetConsoleCtrlHandler`), always set explicit `argtypes` and `restype` (especially `c_void_p` for handles on 64-bit Windows) and keep callback references alive.
- **Fast startup reconciliation:** Always fast-skip unchanged files with `os.stat()` (`st_mtime_ns`, `st_size`) before opening Win32 file handles, and record empty-text files (`char_count = 0`, 0 chunks) in `doc_files` so Windows OCR is never re-run on them on future launches.
- **SQLite schema & model upgrades:** Always bump `SCHEMA_VERSION` or record `vision_model_id` in `system_meta` so older `sfs.db` files auto-back up to `sfs.db.bak` cleanly instead of failing with `OperationalError`.
- **PySide6 Desktop UI guardrails:**
  - **Aggregate in SQL, never in Python:** Never call `list_files*()` just to compute `len()`, `sum()`, or `max()` — always write a `SELECT COUNT(*), MAX(...)` query instead.
  - **Keep the UI thread O(1):** Nothing on the Qt main thread (tab switches, timers, button clicks) may loop over all indexed files, run heavy SQLite writes, or wait on locks.
  - **Never block Windows Explorer Drag-IN:** Never open a modal `QMessageBox` / `QDialog` synchronously inside `dropEvent()`; defer with `QTimer.singleShot(0, ...)` and call `raise_()` + `activateWindow()` so Windows OLE `DoDragDrop` never freezes.
  - **Prevent narrow-window clipping & scroll bleed:** Place row action buttons underneath text or in a dedicated footer bar, auto-stack side-by-side result panes vertically (`QBoxLayout`) when `PreviewPane` is open, and isolate horizontal scrolling strips in their own `QScrollArea`.
  - **Clean Windows `Ctrl+C` exit:** Keep the native Win32 `SetConsoleCtrlHandler` + watchdog wired in `app.py` so terminal `Ctrl+C` always closes Qt promptly.

## 4. Regression Testing & Honest Error Reporting
- **Every bug gets a regression test:** Whenever any error, crash, UI glitch, or broken behavior is found (in manual testing or logs), you MUST add an automated test that reproduces the exact failure mode and passes only after the fix.
- **No fake or rubber-stamp tests:** Tests must exercise real production code paths and assert exact observable outcomes (never mock away the very behavior being verified, and never use loose assertions that would still pass when broken).
- **No silent exception swallowing:** Never write bare `except Exception: pass` in UI or background workers. Always log unexpected errors with `logger.exception(...)` and surface actionable error status to the user in the UI.
- **Offline Qt tests:** Run PySide6 tests with `QT_QPA_PLATFORM=offscreen` and local mock embedders (`CountingVisionEmbedder` / `MockTextEmbedder`) so tests stay fast and never depend on downloaded models.

## 5. Local Reference Skills (`skills/`)
- Local Qt/PySide6 reference skills live in [`skills/`](skills/README.md): `skills/pyqt/` (with sub-skills `core`, `widgets`, `threading`, `dialogs`, `styling`, `testing`), `skills/qt-ui-design/`, and `skills/py-side6-gui-design/`.
- Read the matching `SKILL.md` or reference guide when working on PySide6 layouts, threading/shutdown, QSS styling, accessibility, or UI audits. Project rules in `AGENTS.md` always take precedence if there is any conflict.

## 6. Token & Workflow Hygiene
- **Start with `docs/STATUS.md`:** Read [`docs/STATUS.md`](docs/STATUS.md) first on every new session instead of scanning long historical docs (`docs/HANDOFF.md`, full `plan.md`, or YAML traceability maps).
- **Fast loop vs. pre-merge:** Use `.\dev.ps1 ui` (`-q --tb=short`) while iterating and `.\dev.ps1 lint` for quick checks; run the full `.\dev.ps1 test` suite only before merging or finalizing a phase.
- **Visual self-testing before user review:** After any UI change, run `.\dev.ps1 snap` (plus `.\dev.ps1 ui` geometry checks), inspect the generated PNGs yourself with `read_file` to catch visual defects, fix any issues, and share the screenshots in a visual-check artifact before asking the user to review.
- **Evolve automations (`dev.ps1` / `scripts/`):** Whenever you run the same multi-step command or check more than twice across sessions (or see noisy output wasting tokens), add or update a clean 1-word command in `dev.ps1` (or a small helper in `scripts/`), keep `dev.ps1` documented, and note it in `docs/STATUS.md`. Never add speculative automations for one-off tasks.
- **Targeted reads & modular UI:** Read only the specific files or line ranges needed (load `skills/` on-demand only). Keep new or refactored UI modules modular (<300 lines where practical).
- **Delegate broad searches:** Offload broad codebase or web exploration to a `research` subagent so raw search dumps do not bloat the main conversation context.
