## v2.0.0 — WebView2 Command Centre, local controls and Spotify Now Playing

- Promote the Chromium-rendered WebView2 Command Centre to the default interface, with the established Tk interface retained as a recovery route.
- Keep the midnight-navy, J.A.R.V.I.S. blue and turquoise glass-tech identity; retain the Python assistant backend and local user-data stores.
- Bring the 45 Workspace tools, Memory Vault, Quick Notes, conversation history, reminders, timer/alarm settings, Voice Studio, model manager and Companion workflows into the modern interface.
- Route countdown commands through deterministic Python parsing before Ollama, and control Spotify through its own Windows media session.
- Add a Spotify Now Playing panel showing the current track, artist, album and playback state, refreshed while Spotify controls are open.
- Keep Spotify-only volume separate from Windows master volume; no Spotify API credentials are required for local transport controls.
- Isolate timer sound regression tests from the real user's selected alarm so a custom MP3 preference cannot make a bundled-WAV unit test fail.
- Add regression coverage for Spotify session metadata selection, empty-session handling and the WebView bridge.
- Align application, launcher, installer, build and Windows CI artifact versions at v2.0.0.
- Make the Windows build bootstrap use the `py` launcher when the Microsoft Store `python.exe` alias is present but not a working interpreter on PATH.
- Detect per-user Inno Setup installations as well as machine-wide installs, allowing the build to create the single-file setup installer without requiring an administrator install.

## v1.9.1 — Local timers and Spotify controls

- Route timer commands through deterministic Python parsing before any Ollama processing.
- Target Spotify's own Windows media session for playback controls.
- Add tests for custom timer routing and Spotify media-session selection.

## v1.9.0 — Glass-tech interface refinement and alarm reliability
- Refine the Command Centre with layered glass-inspired surfaces, midnight-navy foundations and J.A.R.V.I.S. blue/turquoise accents, while avoiding a direct Apple/macOS imitation.
- Keep the current Tkinter rendering honest: the glass effect uses layered solid colours and edge highlights, not true backdrop blur or native acrylic.
- Accept uppercase characters in imported alarm IDs and add a persistence regression test.
- Remove the unsupported `pygame.mixer.music.get_length()` call from the MP3 playback fallback; add a regression test that exercises playback without that method.
- Accept smaller valid saved window dimensions to avoid rejecting legitimate window geometry.
- Synchronise application, launcher, installer, build and Windows CI artifact versions at v1.9.0.

## v1.8.0 — GUI redesign and quality update
- Added focused persistence tests for Quick Notes create/update/delete and reminder due/dismiss/reload behaviour.
- Added a keyboard-first command palette on Ctrl+K for searching and launching common J.A.R.V.I.S. actions.
- Added a dedicated Quick Notes manager backed by the existing per-user snippet store; notes can be created, edited, searched by title or content, and deleted locally.
- Added a dedicated Reminders manager to create, review, dismiss and delete reminders; alerts are checked while J.A.R.V.I.S. is running.
- Added pin/unpin controls to conversation history, preserving pinned state across saves and sorting pinned sessions first.
- Expanded conversation export to portable, versioned JSON, and improved Markdown exports with headings and export timestamps; existing TXT export remains supported.
- Add autosave and recovery for unsent chat drafts, stored locally in the J.A.R.V.I.S. user-data folder and restored into the composer after relaunch.
- Show a local “Draft saved” indicator after the debounced write succeeds, and clear it when the composer is empty.
- Debounce draft writes, cap saved text at the normal message limit, clear the saved draft after sending, and ignore corrupt or oversized draft files safely.
- Add regression tests for multiline/Unicode draft recovery, empty-draft cleanup, input-size limits and invalid draft files.
- Add a last-updated time to live hardware telemetry and include its timestamp in diagnostics so users can judge how fresh readings are.
- Add a one-click telemetry refresh action, prevent overlapping refresh requests and keep the automatic five-second refresh schedule.
- Compact the right-hand quick-launch and telemetry panels into a tighter layout to keep the live readings visible at common desktop window sizes.

- Add a live System Telemetry panel using Windows CPU, physical-memory and system-drive APIs, refreshing every five seconds without blocking the interface.
- Show the selected Ollama model, context window, checked connection state, voice-output setting and actual scheduled timer count.
- Display “Unavailable” when a hardware reading cannot be retrieved; never substitute sample or guessed figures.
- Include the latest hardware readings and active timer count in the privacy-conscious diagnostics summary.
- Add regression tests for telemetry fields, unavailable fallbacks and active timer counting.

- Lower the minimum window size to 1024×640 so the responsive layout can actually collapse its quick-launch rail on smaller displays; add `Ctrl+Shift+F` to toggle distraction-free Focus mode.
- Fix MP3 alarm playback on systems where SDL_mixer reports an unknown stream duration (`0` or `-1`); valid MP3s are no longer rejected solely for that decoder limitation.
- Ensure failed alarm starts and timer-scheduling errors stop any partially started audio backend and clear pending stop timers.
- Add a regression test for MP3 playback when the decoder cannot report duration.
- Make the Workspace tool catalogue reflow from two columns to one on narrow windows, with adaptive card text wrapping.
- Add a regression test for responsive Workspace card layout.

- Replace the placeholder lettermark in the GUI navigation rail with the generated J.A.R.V.I.S. brand artwork used by the Windows executable.
- Add the same generated brand artwork to the main dashboard hero so the in-app identity matches the taskbar, executable and installer.
- Keep a safe fallback mark if the optional image library or asset cannot be loaded, so a missing image never prevents the assistant from starting.
- Update application, build, installer and Windows CI artifact metadata to v1.8.0.
- Add regression tests confirming the logo asset is loaded in both GUI locations and bundled into the Windows build.
- Add four original built-in timer sounds, a persistent sound selector, three-second previews, and import/remove controls for validated PCM WAV and MP3 files. MP3 decoding is bundled through pygame-ce.
- Store imported sounds and generated built-in sound files in `%LOCALAPPDATA%\JARVIS\alarm_sounds`, outside the install folder, so updates preserve them.
- Keep timer alarms at ten seconds and block previews while a countdown is active; add regression tests for sound catalog, import validation, persistence, removal and preview safety.
- Add persistent local conversation history: restore the latest chat at startup, search and reopen up to 25 recent sessions, and save atomically in the per-user J.A.R.V.I.S. data folder with a 2 MB storage bound.
- Reorganise Assistant Settings into Appearance, AI & model, and Timer & sound tabs, with theme-aware tab styling.
- Make the dashboard responsive: the secondary quick-action rail collapses on narrower windows, and Windows DPI awareness is enabled before Tkinter starts.
- Add a distraction-free Focus mode that hides the dashboard hero and quick-launch rail to expand the conversation; toggle back to restore the normal dashboard.
- Add one-click retry for the last user request and a Ctrl+H shortcut for conversation history.
- Add a Diagnostics panel with a copyable system summary and direct access to the local log; conversation content is excluded from the summary.
- Improve startup recovery by retrying transient Ollama connection failures up to three times with a short back-off, while reporting a missing selected model separately.
- Keep the system snapshot live as the selected model, context size and Ollama connection/retry state change.
- Improve text pasting by verifying the clipboard before pasting, retrying one transient mismatch, and restoring the previous clipboard only when the user has not changed it during the countdown.
- Stop the previous audio backend before switching WAV/MP3 previews, and stop only the backend that actually owns the current playback stream.
- Add regression tests for conversation restore/storage limits, responsive layout, tabbed settings, retry controls, clipboard safety and WAV/MP3 backend switching.
- The redesigned dashboard and the remaining quality improvements are still in development; do not publish this branch as complete yet.
- The wider dashboard redesign and the ten quality improvements are being developed and tested incrementally; this entry does not claim those remaining items are complete.

## v1.7.1 — Updater safety hotfix

- Existing v1.7.0 installations migrate their updater configuration to require explicit approval before installing updates.
- The migration is saved before release checks and fails closed if the configuration cannot be written.
- New installations ship with automatic installation disabled by default.

## v1.7.0 — Accurate clock, five new Workspace tools and custom icon

- Time/date questions are answered locally from the Windows system clock, including seconds, weekday, calendar date and local timezone abbreviation; Ollama is not asked to estimate these facts.
- Expanded deterministic date/time question recognition to cover weekday and date phrasing.
- Added CSV insights (headers, row/column counts, empty cells and duplicate rows).
- Added Markdown table generation from CSV-formatted text.
- Added HEX/RGB/HSL colour conversion.
- Added unified text comparison.
- Added integer conversion between bases 2–36.
- Added a generated blue/turquoise J.A.R.V.I.S. icon for the desktop executable, application window, installer, Start Menu and desktop shortcuts.
- Added 300 new focused tests: 50 clock/date cases and 50 cases for each of the five new tools, plus validation and integration checks.
- Updated app, launcher, installer, build and release metadata to v1.7.0.
- The existing Windows launcher automatically checks the latest GitHub Release at startup. When a newer release contains both the update ZIP and SHA-256 file, it downloads the package, verifies the checksum, stages it, swaps the app folder with rollback protection, and relaunches J.A.R.V.I.S. If checking/downloading fails, the installed version still starts. Settings and Ollama model data remain in the per-user data folders.
## v1.6.4 — Automatic Ollama startup and connection recovery

- Automatically checks the local Ollama API during application startup.
- Locates installed `ollama.exe` through PATH and standard Windows install locations.
- Starts `ollama.exe serve` silently when the local API is offline.
- Retries API readiness for up to 12 seconds without blocking the GUI.
- Rechecks and recovers Ollama before chat and model-manager actions.
- Respects remote `OLLAMA_HOST` values and never starts a local daemon for remote configurations.
- Writes diagnostic server output to `%LOCALAPPDATA%\JARVIS\ollama-server.log` when possible.

## v1.6.3 — Spotify controls and Spotify-only volume

- Added direct Spotify-only volume control using Windows Core Audio audio sessions via Pycaw.
- Added a Spotify volume slider, current-volume readout, five-percent up/down buttons, mute and unmute controls, and automatic refresh in Spotify Controls.
- Added natural-language commands: set Spotify volume to a percentage, turn Spotify volume up/down, raise/lower by a chosen percentage, check Spotify volume, mute Spotify, and unmute Spotify.
- Volume operations target sessions whose process is `Spotify.exe`; they do not change Windows master volume or other applications.
- Added Pycaw to build requirements and included it in the PyInstaller bundle.
- Kept Spotify opening, search, play/pause, next and previous controls.
- Added tests for audio-session filtering, COM lifecycle, percentage validation/clamping, slider wiring, command routing, tool schema and packaging.
- Documented that a Spotify audio session may not appear until playback starts.

[executed on device: Goose2 (c8eb1b83-2d69-4daa-9335-2e6b52a1ed1d)]