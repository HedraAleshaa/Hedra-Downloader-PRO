# PROJECT_HANDOFF.md — Hedra Downloader PRO (`v3.0`)

> **Target Market & Scope:** Windows 10/11 desktop product for Egypt (local payments, offline licensing). macOS/Linux support has been removed.

---

## 1. Current Architecture & File Map

Core application modules in `a:\Downloader\V19\`:
- **`Hedra Downloader PRO.pyw`** — Main CustomTkinter UI, theme registry & live recolor engine, `JobQueue` worker/watchdog, tab layouts, and `app.mainloop()` entry point.
- **`config.py`** — App constants (`APP_VERSION = "2.2"`), `FFMPEG_DIR` / `YTDLP_BIN_PATH` resolution, persistent user data paths, quality/audio/subtitle/cookie/tab dictionaries, `PALETTES`, and formatting/parsing helpers.
- **`engine.py`** — Standalone `yt-dlp.exe` binary manager (`ensure_ytdlp_binary`, `download_ytdlp_release`), process-tree killer (`_terminate_proc_tree`, `kill_active_job_children`), CLI builder (`build_ytdlp_cmd`), JSON runner (`run_ytdlp_json`), URL normalizer/cleaner, and metadata/size estimators.
- **`storage.py`** — History JSON persistence (`load_history`, `save_history_entry`), settings reader (`load_settings`), Windows Explorer/media launchers (`open_folder`, `open_file_direct`, `show_in_explorer`), `ffprobe` duration helper, and fallback file locator.

*(Note: `patch.py`, `patch_script.py`, and `patch_script2.py` in the root are legacy scratch/patch scripts ignored by `.gitignore`, not part of the runtime app.)*

---

## 2. Completed Work (Session Log)

- **Standalone `yt-dlp.exe` Architecture & Updater:**
  - Removed frozen `import yt_dlp` Python library usage completely; all analysis, playlist fetching, downloads, and updates now execute standalone `yt-dlp.exe` stored persistently in `%LOCALAPPDATA%\HedraDownloader\bin\yt-dlp.exe` (extracted on first launch from `_MEIPASS`/app dir or downloaded from GitHub releases).
  - Updated `act_update_cli()` ("Update yt-dlp" button) to run `yt-dlp.exe -U` with GitHub release binary fallback and live UI status feedback.
  - Fixed Windows `stdout` pipe deadlock in `run_ytdlp_json()` by replacing `while proc.poll() is None:` with a `proc.communicate(timeout=0.15)` loop.
- **Windows-Only Cleanup & Feature Removals:**
  - Deleted `run_mac.command`, removed `safari` from `COOKIE_BROWSERS`, stripped `Darwin`/`xdg-open`/`/opt/homebrew` branches, and updated `README.md` to Windows-only.
  - **Removed** Volume Boost (`+3` to `+12 dB`) and `✂ Trim Silence` UI controls and FFmpeg DSP postprocessing (`F-10` marked `REMOVED` in `PHASE1_QA_CHECKLIST.xlsx`).
- **Phase 1 Bug Fixes:**
  - Fixed indentation bug in `JobQueue._worker` that skipped `save_history_entry()` and sidecar cleanup when `fpath` was found directly; skipped `EmbedThumbnail` on `.wav` files (`F-07`, `F-08`).
  - Added `[Clip]` suffix to clip `outtmpl` filenames and added post-download FFmpeg `-c copy -t <clip_dur>` container duration header fix when muxing inherits full source duration.
  - Fixed progress bar blinking/jumping by removing `refresh_queue_tab()` from `_watchdog_loop`, making single-file progress monotonic, and transitioning `"Fetching subtitles/thumbnails..."` to `"Downloading media..."` on finish (`F-06`).
  - Fixed `extract_size_from_info()` so audio bitrate changes update estimated size (`F-08`), added quality fallback notes (`F-03`), cleaned up subtitle warnings (removed `aa, ab, af, ak` dump & `"MKV Only"` false check), and pinned Playlist Studio's `Est. total size` above the list with duration-based size estimates + debounced `attach_auto_check` / `_playlist_gen` to stop playlist duplication (`F-12`).
  - Updated `recolor_ui_live()` to theme `app`, `tabview`, and recursively recolor `CTkOptionMenu`, `CTkCheckBox`, `CTkSlider`, `CTkEntry`, and `CTkScrollableFrame` (`F-18`), and guarded `ctk.set_appearance_mode()` to prevent `PyEval_RestoreThread` crashes.
- **Modularization & Git Release:**
  - Split `Hedra Downloader PRO.pyw` into `config.py`, `storage.py`, `engine.py`, and `Hedra Downloader PRO.pyw`.
  - Updated `Hedra Downloader PRO.spec` (`pathex=['.']`, bundled `yt-dlp.exe`, `ffmpeg.exe`, `ffprobe.exe`).
  - Committed and pushed all changes to `origin/product` (`26b0daf`) under git tag **`v3.0`**.

---

## 3. Full Release Plan & Exact Current Status

**EXACT CURRENT STEP:** **Phase 1 — Re-test the remaining `Pending` items (`F-06`, `F-07`, `F-08`, `F-12`, `F-14`, `F-18`) and all `2_Websites_Checklist` items (`W-01`–`W-13`) in [`PHASE1_QA_CHECKLIST.xlsx`](PHASE1_QA_CHECKLIST.xlsx), then fix any failures before starting Phase 2.**

- **Phase 1 (Cleanup, Hardening & Feature/Site Testing):** `[IN PROGRESS]`
  - `[DONE]` Create `PHASE1_QA_CHECKLIST.xlsx`, remove macOS/Volume Boost/Trim Silence, switch to standalone `yt-dlp.exe`, modularize into `config.py`/`storage.py`/`engine.py`, push `v3.0`.
  - `[IN PROGRESS]` User re-testing blue `Pending` rows (`F-06`, `F-07`, `F-08`, `F-12`) + `F-14`, `F-18` and website matrix (`W-01`–`W-13`) in `PHASE1_QA_CHECKLIST.xlsx`.
  - `[TODO]` Decide on `3_Cleanup_Decisions` items (`SponsorBlock` and Windows Chrome/Edge cookie DB locking note).
- **Phase 2 (Licensing — HWID + Offline RSA Key + Trial):** `[TODO]`
  - Implement HWID generator, RSA signature verification, "Copy Machine ID" activation UI, and 3-day / 3-download trial flow (planned as a separate module e.g. `licensing.py`).
- **Phase 3 (Clean PC / Sandbox Testing):** `[TODO]`
  - Test compiled build on a fresh Windows 10/11 VM/PC without Python, checking SmartScreen, AV behavior, and first-launch `yt-dlp.exe` extraction.
- **Phase 4 (Packaging & Marketing):** `[TODO]`
  - Consider PyInstaller `--onedir` + Inno Setup installer (`Hedra-Downloader-PRO-Setup.exe`) for instant startup vs `--onefile`, finalize store copy, and launch sales in Egypt.

---

## 4. Known Issues & Technical Notes for Next Agent

- **Pending QA Re-Tests:** `F-06`, `F-07`, `F-08`, `F-12`, `F-14`, `F-18`, and all of `2_Websites_Checklist` (`W-01`–`W-13`) in `PHASE1_QA_CHECKLIST.xlsx` are awaiting user verification after the latest fixes and modularization.
- **Important Rule on `PHASE1_QA_CHECKLIST.xlsx`:** Never overwrite rows the user already marked `PASS` (`F-01`–`F-05`, `F-09`, `F-11`, `F-13`, `F-15`–`F-17`, `F-19`).
- **PyInstaller & Binary Paths:**
  - `Hedra Downloader PRO.spec` has `pathex=['.']` and `binaries = [('ffmpeg.exe', '.'), ('ffprobe.exe', '.'), ('yt-dlp.exe', '.')]`.
  - `ffmpeg.exe` and `ffprobe.exe` are resolved via `config.get_ffmpeg_path()` (checks `sys._MEIPASS`, executable dir, repo root, and `PATH`).
  - `yt-dlp.exe` is **never** executed from `_MEIPASS` directly; `engine.ensure_ytdlp_binary()` copies it to `%LOCALAPPDATA%\HedraDownloader\bin\yt-dlp.exe` (or downloads from GitHub if missing) so `yt-dlp.exe -U` works on clean PCs without Python.
- **Subtitles Container Constraint:** Subtitles are disabled when `mp4` is selected (`MKV Only` shown in UI) and enabled for `mkv` / `Default`.
- **Build Policy:** Do **not** build a new `.exe` or push to GitHub unless the user explicitly asks.
