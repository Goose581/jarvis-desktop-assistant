## v2.0.0 - WebView2 Command Centre and Spotify Now Playing

- The modern WebView2 Command Centre is the default interface, with the established Tk interface retained as a recovery option.
- The refreshed UI brings together chat, the 45-tool Workspace, Memory Vault, Quick Notes, conversation history, reminders, timer and alarm controls, Voice Studio, model management and Companion features.
- Timer requests are parsed and scheduled in Python before Ollama is called.
- Spotify playback controls target Spotify's own Windows media session, and the new Now Playing panel displays track, artist, album and playback status.
- Spotify-only volume controls remain isolated from Windows master volume.
- The frontend is bundled locally with no remote CDN dependencies. WebView2 security and performance guidance informed the local-only design and startup fallback.
- This is a development build until Windows packaging and hands-on checks on the target PC pass. Do not publish the release until those checks are complete.

## v1.9.1 — Local timers and targeted Spotify controls

- Route countdown requests through Python before any Ollama request; custom timer wording is handled deterministically.
- Control Spotify through its own Windows media session for Play/Pause, Next and Previous, rather than global media keys.
- Add regression coverage for timer independence and Spotify session selection.
- When verified and ready to publish, set the GitHub tag and title to `v1.9.1` and include the verified update ZIP, SHA-256 checksum and setup installer.

## v1.9.0 — Companion, automation and owner admin expansion

- **Cursor Companion:** a compact always-on-top prompt bar, toggleable with Ctrl+Shift+Space.
- **Visual Explain:** explicitly drag-select a screen region and send only that crop to the configured local Ollama model. Requires a vision-capable installed model; there is no background or continuous screen capture.
- **On-screen Helper:** local UI guidance plus bounded resize and scale controls for the J.A.R.V.I.S. window. Other applications remain guide-only; it does not click or change their controls.
- **Character Profiles:** five built-in response styles and up to eight custom profiles, selected from Voice & Audio. Active style instructions are temporary and are not added to saved chat history.
- **Local Voice Studio:** discover installed Windows text-to-speech voices, choose voice and speech rate, then test playback. No paid cloud voice API is used.
- **Contextual Reply Writer:** create a reply draft with a selected tone and optional context using local Ollama. The user reviews and copies the text; J.A.R.V.I.S. never sends it automatically.
- **Natural-language reminders:** understand relative phrases such as “Remind me to check the build in 3 hours” and “tomorrow morning”, then save them in the existing local reminder store.
- **Agent Job Centre:** create queued jobs with separate workspace folders, update progress, submit results for review, and explicitly approve completion. Jobs are tracked, not run unattended.
- **Mood-based Spotify:** choose a mood and open a matching search in the existing Spotify integration; playback still requires the user to choose content in Spotify.
- **Smart Setup Wizard:** review local model, context size, theme, character profile and voice preference in one guided setup.
- **Owner Admin Area:** first-run password setup (minimum 12 characters), salted PBKDF2 password hash, temporary lockout after five failed attempts, 15-minute session, and explicit lock/logout. The dashboard reports build-time source line counts, source files, and recent error-like records from the local application log. It deliberately excludes chat transcripts and Memory Vault contents.
- **Admin statistics:** Windows builds create and bundle `admin_stats.json` from the source tree so the packaged app can show a reliable source-code count even though Python source files are not shipped in the executable folder. The error count is based on records found in the current/rotated log, not a guarantee that every defect is detected.
- Added automated tests for profile persistence, reminder parsing, window bounds, selected-image handling, local Ollama generation, voice settings, reply prompts, Spotify moods, job approval, admin password hashing/lockout, statistics, and packaging integration.

The admin password is local to this Windows user-data folder. It is a separate app-level gate, not a Windows account identity check; anyone with access to this Windows account and its files could reset or replace the local settings file. Choose the password during first use and do not share it.

## v1.9.0 — Glass-tech interface refinement and alarm reliability

- Refined the Command Centre with a distinctive midnight-navy, blue and turquoise visual identity, layered glass-inspired panes, restrained highlights and less box-like navigation and workspace surfaces.
- Kept the interface J.A.R.V.I.S.-branded rather than imitating Apple's macOS visual language. The current Tkinter implementation uses layered colours and edge highlights; it does not claim to provide native backdrop blur or Windows acrylic.
- Fixed imported alarm IDs containing uppercase letters so names such as `custom_My_Alarm_01` can be saved and restored.
- Fixed the pygame MP3 playback fallback so it no longer calls the unsupported `pygame.mixer.music.get_length()` method before starting playback.
- Added regression coverage for imported alarm ID persistence and MP3 playback through the pygame fallback.
- Relaxed saved window geometry validation to accept smaller valid window sizes.
- Updated application, launcher, installer, build and CI artifact metadata to v1.9.0.
- When approved and after the Windows build and packaged-app checks pass, publish by setting the GitHub tag and title to `v1.9.0` with the verified update ZIP, SHA-256 checksum and setup installer.

## v1.8.0 — GUI refresh, reliability improvements and expanded alarm sounds

- Added a keyboard-first command palette on Ctrl+K for searching and launching common J.A.R.V.I.S. actions.
- Added a dedicated Quick Notes manager backed by the existing per-user snippet store; notes can be created, edited, searched by title or content, and deleted locally.
- Added a dedicated Reminders manager to create, review, dismiss and delete reminders; alerts are checked while J.A.R.V.I.S. is running.
- Added pin/unpin controls to conversation history, preserving pinned state across saves and sorting pinned sessions first.
- Expanded conversation export to portable, versioned JSON, and improved Markdown exports with headings and export timestamps; existing TXT export remains supported.
- Time/date questions are answered locally from the Windows system clock, including seconds, weekday, calendar date and local timezone abbreviation; Ollama is not asked to estimate these facts.
- Expanded deterministic date/time question recognition to cover weekday and date phrasing.
- Added CSV insights (headers, row/column counts, empty cells and duplicate rows).
- Added Markdown table generation from CSV-formatted text.
- Added HEX/RGB/HSL colour conversion.
- Added unified text comparison.
- Added integer conversion between bases 2–36.
- Added a generated blue/turquoise J.A.R.V.I.S. icon for the desktop executable, application window, installer, Start Menu and desktop shortcuts.
- Added 300 new focused tests: 50 clock/date cases and 50 cases for each of the five new tools, plus validation and integration checks.
- Updated app, launcher, installer, build and release metadata to v1.8.0.
- Added four original built-in timer alarm sounds, sound previews, and import/remove controls for WAV and MP3 files. Imported sounds and the selected alarm are saved under `%LOCALAPPDATA%\JARVIS\alarm_sounds` and survive application updates.
- Alarm previews are blocked while a countdown is active; selected timer alarms play for ten seconds. WAV imports are validated before being copied into user data.
- Recent conversations are saved locally and restored at startup; search and reopen earlier sessions from the History control or press Ctrl+H. The store is capped at 25 sessions and 2 MB.
- Assistant Settings are grouped into Appearance, AI & model, and Timer & sound tabs. The dashboard adapts at narrower window widths, and Windows high-DPI scaling is enabled at startup. Focus mode hides the hero and quick-launch rail to give the conversation more room, and can be toggled back without losing the dashboard layout.
- Retry the previous request from the chat toolbar. Text pasting verifies the clipboard and restores its previous contents only if you have not copied something else during the countdown.
- Open Diagnostics from the chat toolbar to copy a system-only troubleshooting summary or open the local log file; chat messages are deliberately excluded.
- Startup checks retry brief Ollama connection failures up to three times with a short back-off; a missing selected model is reported separately instead of being treated as an offline service.
- The system snapshot updates with the selected model, context size and live Ollama connection state, including recovery retries.
- WAV and MP3 playback stop the previous audio backend before switching, preventing overlapping previews.
- The redesigned settings, responsive dashboard behaviour and reliability tools are implemented on this branch. The broader visual overhaul and final quality pass still need work and Windows CI validation; this is not a finished v1.8.0 release.
- The existing Windows launcher automatically checks the latest GitHub Release at startup. When a newer release contains both the update ZIP and SHA-256 file, it downloads the package, verifies the checksum, stages it, swaps the app folder with rollback protection, and relaunches J.A.R.V.I.S. If checking/downloading fails, the installed version still starts. Settings and Ollama model data remain in the per-user data folders.
- To publish this release, set the GitHub tag and title to `v1.8.0` and attach the Windows update ZIP, checksum and setup executable after a successful Windows build.
## v1.7.1 — Updater safety hotfix

- Existing v1.7.0 installations must run the v1.7.1 setup installer once to replace the external launcher and migrate the updater setting. Application data and Ollama models remain in their per-user data folders.
- After v1.7.1, startup update checks show an approval prompt; choosing **Not now** leaves the installed version unchanged.

## v1.6.4 — Automatic Ollama startup and connection recovery

J.A.R.V.I.S. checks the local Ollama API during startup. If the API is unavailable and `OLLAMA_HOST` is local/default, it locates the installed `ollama.exe`, starts `ollama.exe serve` invisibly in the background, and retries for up to 12 seconds. The same readiness check runs before chat and model-manager operations so Ollama can recover if it is closed while J.A.R.V.I.S. remains open. Remote `OLLAMA_HOST` configurations are not overridden. See `OLLAMA_AUTOSTART.md` for diagnostics.

For this project release, set the GitHub tag and title to `v1.6.4`. Attach `dist\JARVIS-Windows.zip` and `dist\JARVIS-Windows.zip.sha256` for prompted updates, plus `output\JARVIS-Setup.exe` for first-time installations.

## v1.6.3 — Spotify controls and Spotify-only volume

J.A.R.V.I.S. includes a Spotify Controls panel and natural-language commands for opening Spotify, play/pause, next/previous, searching, reading Spotify's app-session volume, setting a percentage, nudging volume up/down, and muting/unmuting Spotify. The volume slider and commands target Spotify's own Windows Core Audio session through Pycaw's `SimpleAudioVolume` interface. They do **not** change Windows master volume or the volume of other applications. If Spotify has not started playback yet, Windows may not have created its audio session; start a track and refresh the panel.

Playback buttons still use Windows global multimedia keys and may be delivered to another active media session. Spotify-only volume is separate from those keys. It does not require Spotify API credentials. The app bundles the Pycaw/comtypes dependencies in the desktop build; the source build installs `pycaw` from `requirements-build.txt`.

Example commands: “set Spotify volume to 30%”, “turn Spotify volume down”, “increase Spotify volume by 10%”, “what's Spotify's volume?”, “mute Spotify”, and “unmute Spotify”.

When ready, create a GitHub Release and set the tag and title to `v1.6.3`. Attach `dist\JARVIS-Windows.zip` and `dist\JARVIS-Windows.zip.sha256` for updates, plus `output\JARVIS-Setup.exe` for first-time installs.

## v1.6.2 — User-approved startup updates

The launcher checks GitHub Releases before opening the main J.A.R.V.I.S. window. When a newer release with both required assets is available, a branded blue/turquoise startup dialog displays the version and release notes. The user must choose **Install update** before anything is downloaded or installed. **Not now** (or closing the dialog) launches the currently installed version without changing it; the update is offered again next launch. After consent, a progress window downloads the app ZIP and SHA-256 file, verifies the checksum, and hands off to the existing safe updater/rollback flow. If GitHub is offline or the prompt cannot open, the current version launches and the reason is logged. The v1.6.2 installer must be run once over an existing v1.6.1 installation to replace the older launcher; later application updates can then use the prompted in-app startup flow.
When ready, create a GitHub Release and set the tag and title to `v1.6.2`. Attach `dist\JARVIS-Windows.zip` and `dist\JARVIS-Windows.zip.sha256` for updates, plus `output\JARVIS-Setup.exe` for first-time installs and the one-time launcher upgrade.

## v1.6.1 — Custom 10-second timer alarm

Timer completion plays a distinct J.A.R.V.I.S. alarm sound for exactly ten seconds. It is a bundled WAV file, not the Windows notification sound. The alarm plays asynchronously; the spoken completion message follows after the sound finishes. Assistant Settings offers a sound toggle, **Test 10-second alarm**, and **Stop sound** controls. The WAV is bundled into the app and update ZIP, so no extra audio library or separate download is needed.

When ready, create a GitHub Release and set the tag and title to `v1.6.1`.

## v1.6.0 — All-in-One Edition and AI Model Manager

When ready, create a GitHub Release and set the tag and title to `v1.6.0`.

The first-time Windows installer is now a single `JARVIS-Setup.exe` that includes J.A.R.V.I.S. and the official Ollama Windows installer. During the build, `download_ollama.ps1` downloads `https://ollama.com/download/OllamaSetup.exe`, validates its Authenticode signature, and checks that the publisher is Ollama Inc. The Inno Setup installer then installs Ollama silently for the current user if a standard per-user Ollama installation is not already detected. Python and application libraries are bundled by PyInstaller; users do not need to separately install Python or Ollama.

Open **AI model manager** from the left navigation rail or Assistant Settings to refresh installed models, download a recommended model or enter a custom Ollama tag, watch streamed download progress, activate an installed model, or remove a model after confirmation. Model files remain in Ollama's model store and are not re-downloaded by J.A.R.V.I.S. application updates. The recommended default remains `gemma4:e2b` for the original 16 GB PC profile. Available models depend on the Ollama registry and local hardware.

**Important distribution detail:** The single installer includes the Ollama runtime but does not embed multi-gigabyte model weights. A model is selected and downloaded in the app after setup. Internet access is required for the installer to download Ollama during the build and for first-time model downloads. The resulting end-user download is one `JARVIS-Setup.exe`; no separate Python or Ollama installer is needed.

## v1.5.1 — Faster timers and completion chime

Timers use monotonic deadlines and play a bundled custom J.A.R.V.I.S. alarm WAV for exactly ten seconds when they finish. It is not the Windows notification sound. Spoken completion is announced after the alarm; the sound can be switched off, tested or stopped in Assistant Settings → Timer sound.

## v1.5.0 — Switchable themes

Six selectable colour themes are available from Assistant Settings → Appearance theme: Midnight Blue, Arctic Light, Emerald, Nebula Violet, Crimson and Solar Amber. Theme previews apply immediately and are saved with Settings. The theme applies across the main dashboard and open Workspace/dialog windows.



# J.A.R.V.I.S. — Windows Desktop Assistant

A local-first Windows desktop assistant with a Tkinter chat interface, Ollama-powered conversation, voice responses, desktop tools, and an optional GitHub Releases updater.

## v1.5.0 appearance themes

The desktop interface now supports six switchable palettes (Midnight Blue, Arctic Light, Emerald, Nebula Violet, Crimson and Solar Amber). Choose a theme in Assistant Settings → Appearance theme; the preview updates immediately, Cancel restores the previous palette, and Save remembers the choice. All palettes apply across the main dashboard, chat messages, Workspace, settings, stopwatch and ttk controls. The default is Midnight Blue. The Command Centre design includes: a branded navigation rail, local AI core status card, large hero banner, conversation panel, quick-launch tiles, system snapshot and a redesigned message composer. Chat messages use distinct user/assistant cards with avatars and context labels. Workspace, settings, menus and scrollbars share the same palette. The default window size is 1360×860 (saved user window sizes are preserved).

## What's included in v1.5.0

- Faster everyday conversation: greetings, "How are you?", thanks and identity questions are answered locally without starting an AI request.
- Ordinary chat requests omit desktop-tool schemas; action requests retain the explicit JSON tool schemas needed for tool calling.
- Model-aware Ollama thinking control: uses the model's advertised `false` or `low` setting when `/api/show` exposes one, and caches that capability for 30 minutes.
- Shorter response budgets and a smaller recent-history window to reduce unnecessary generation and prompt work on older PCs.
- The default model remains `gemma4:e2b` with an 8,192-token context; custom model and context settings are preserved.
- Deterministic BIDMAS calculator, web search, app launch/close, notes, timers, folder opening and typing tools. Timer completion plays the bundled custom ten-second alarm by default; toggle, test or stop it in Assistant Settings. Timer deadlines use `time.monotonic()` so short timers are not extended by startup bookkeeping.
- Explicit JSON schemas for Ollama tools, avoiding the Python 3.14/Pydantic callable-annotation error.
- Resilient Ollama local connection discovery through localhost/IPv4/IPv6 and proxy bypass for loopback.
- Custom midnight-blue and turquoise Command Centre GUI, settings, voice switch, conversation export, copy support and updater.
- Six selectable app-wide themes with live preview and persistent preference.
- Searchable Workspace command centre with 45 built-in features, category filters, one-click examples and Ctrl+K command palette.
- Interactive stopwatch and scheduled reminder notifications.
- Local date/time, converters, text utilities, developer helpers, tasks, bookmarks and snippets in `jarvis_workspace.py`.


## Draft v1.9.0 development

The current GUI redesign branch adds a three-panel command interface with left-side navigation, a central Ollama chat workspace and a right-side panel showing real Windows telemetry. The Knowledge Base includes a **Memory Vault**: save only the facts and preferences you choose, organise them by category, pin important items, search, edit or delete them. Pinned notes and notes relevant to a prompt can be supplied to the local model for that request. Memory context is temporary and is not copied into saved conversation history; all vault data remains in the per-user J.A.R.V.I.S. data folder. You can also say or type **“Remember that …”** to save a note, then ask **“What do you remember about me?”** to review saved entries. Nothing is extracted automatically from ordinary chats.

The redesigned interface and Memory Vault are in an open draft pull request and are not part of a published release yet.


## Repository contents

- `JARVIS.py` — assistant logic, deterministic routing, calculator, tools and Ollama connection.
- `JARVIS_GUI.py` — desktop interface and searchable Workspace command centre.
- `jarvis_workspace.py` — 45 offline-first Workspace utilities and bounded persistent stores.
- `jarvis_memory.py` — bounded, user-controlled local Memory Vault with relevance-based context retrieval.
- `jarvis_model_manager.py` — Ollama model listing, streamed downloads, activation and deletion.
- `jarvis_spotify.py` — Spotify playback/search, Spotify Now Playing metadata and Spotify-only Windows audio-session volume controls.
- `launcher.py` — GitHub Releases updater and application launcher.
- `update_config.json` — GitHub `owner/repository` setting.
- `build_release.bat` — test, build, ZIP, checksum and installer script.
- `Diagnose_Ollama.bat` — creates a text report containing Ollama CLI/model/API checks and recent app logs.
- `installer.iss` — Inno Setup installer definition.
- `requirements-build.txt` — build-time Python dependencies, including Pycaw for per-app audio volume.
- `tests/` — automated tests.
- `.github/workflows/windows-ci.yml` — Windows-hosted syntax and test checks on Python 3.13 and 3.14.
- `download_ollama.ps1` — official runtime download and Authenticode verification for the one-file installer.
- `generate_icon.py` — generates the custom Windows `.ico` and PNG branding assets during the build.
- `CHANGELOG.md`, `CODE_AUDIT.md`, `RELEASE_CHECKLIST.md`, `ONE_FILE_INSTALLER.md` — release documentation.

## Requirements

1. Windows 10 22H2 or newer, 64-bit (Windows 11 is supported).
2. Internet connection for the first-time setup and first model download.
3. At least 4 GB of free disk space for the Ollama runtime, plus additional space for whichever model(s) you choose. Model files can be several GB each.

The single `JARVIS-Setup.exe` installs the Ollama runtime automatically when it is not already present. You do not need to separately install Python or Ollama. Model weights are intentionally not embedded in the installer: open AI Model Manager after setup and download the model you want. This keeps the installer independent of a particular AI model and lets you add/switch models later.

## Build on Windows

1. Install 64-bit Python 3.10+ and Inno Setup 6.
2. Ensure `update_config.json` points to `Goose581/jarvis-desktop-assistant` (or your repository).
3. Double-click `build_release.bat`.

The script creates a virtual environment, installs build dependencies, compiles Python, runs the full test suite, downloads the official Ollama installer, verifies its Authenticode signature/publisher, builds the app and updater, verifies the release ZIP/checksum and compiles the one-file installer when Inno Setup is detected. The Ollama setup binary is stored temporarily under `vendor\` and embedded in `output\JARVIS-Setup.exe`; it is excluded from the source ZIP and Git history.

Generated files:

- `dist\JARVIS\JARVIS.exe` — desktop app.
- `dist\JARVIS-Launcher.exe` — update-aware launcher.
- `dist\JARVIS-Windows.zip` — app update package.
- `dist\JARVIS-Windows.zip.sha256` — package checksum.
- `output\JARVIS-Setup.exe` — single first-time installer containing J.A.R.V.I.S. and the verified Ollama runtime. Model weights are downloaded later from AI Model Manager.

## Workspace features

Open **Explore Workspace** in the sidebar or press **Ctrl+K**. Search by tool name, category or keyword, filter by category, then launch an example directly in chat or copy its command. The original 30 built-in features are:

1. World clock for IANA timezones.
2. Timezone converter.
3. Date difference calculator.
4. Date calculator (days, weeks and months).
5. Unit converter (length, mass, volume, speed and data).
6. Percentage calculator.
7. Bill splitter and tip calculator.
8. Text analyser (characters, words, lines, sentences and reading estimate).
9. Case converter (upper, lower, title, sentence, camel, snake, kebab and Pascal).
10. Text cleaner.
11. URL encoder/decoder.
12. JSON formatter and validator.
13. Base64 encoder/decoder.
14. Text hash generator (SHA-256, SHA-512, SHA-1 and MD5).
15. UUID generator.
16. Secure password generator.
17. Random picker.
18. Dice roller.
19. Interactive stopwatch with laps.
20. Pomodoro planner.
21. Persistent task manager.
22. Persistent reminders with in-app notifications.
23. Persistent bookmarks with search.
24. Persistent reusable text snippets.
25. System disk and memory health snapshot.
26. CSV insights (headers, row/column counts, empty cells and duplicate rows).
27. Markdown table generator from CSV-formatted text.
28. HEX/RGB/HSL colour converter.
29. Line-by-line text comparison.
30. Integer base converter (bases 2–36).
31. Personal Profile (editable local context: name, timezone, role, priorities and preferences).
32. Goals & Milestones (target dates, priorities and progress percentages).
33. Daily Brief (today's tasks, reminders, appointments, goals and unsorted captures).
34. Quick Capture Inbox (save ideas, notes, tasks and links for later review).
35. Project Spaces (named projects with descriptions).
36. Appointment Planner (save events locally and export a standard .ics calendar file).
37. Meeting Agenda Builder (store ordered topics for upcoming meetings).
38. Weekly Review (summarise completed tasks, open work, goals and inbox items).
39. Routine Builder (reusable routines with individually checked steps).
40. Activity Journal (searchable local text entries).
41. Decision Log (record project decisions and their rationale).
42. Reading Queue (save web articles and documentation for later).
43. Document Library (explicitly add folders; no whole-drive indexing).
44. Local File Search (read-only search across TXT, Markdown, CSV, JSON and LOG files in selected folders).
45. Read a Local File (explicitly supply one text-file path to bring its contents into the chat).

The tools are grouped into Time & dates, Calculators, Text & data, Developer tools, Fun & focus, Productivity, Personal library and System. Tasks, reminders, bookmarks and snippets are stored locally under `%LOCALAPPDATA%\JARVIS` (or the per-user application data fallback). Password generation uses Python's cryptographically secure `secrets` API; generated passwords are not saved by J.A.R.V.I.S.

## Speed behaviour in v1.2.8

- "How are you?", greetings, thanks and "Who are you?" use local deterministic replies.
- Regular knowledge questions are sent without the tool catalogue, reducing prompt overhead.
- When the selected model advertises thinking controls through Ollama `/api/show`, the app chooses `false` when available or `low` otherwise. If no setting is advertised, it preserves the model's default behaviour.
- The model's thinking controls are cached for 30 minutes.
- Ordinary chat allows up to 224 generated tokens; tool follow-ups use a smaller budget. History is capped at 18 messages including the system prompt.
- Gemma 4 E2B remains the default. Actual tokens/second varies by CPU, GPU, drivers, model quantisation and background load.

## Ollama troubleshooting

- Check that `http://localhost:11434/api/tags` lists the configured model.
- The app tries localhost, IPv4 and IPv6 loopback and uses the same successful endpoint for the SDK client.
- Local requests bypass machine-wide HTTP proxy variables.
- Detailed app errors are stored at `%LOCALAPPDATA%\JARVIS\jarvis.log`.
- Use `Diagnose_Ollama.bat` to generate `ollama-diagnostic.txt` when needed.

## Modern WebView2 interface (v2.0.0 development)

The v2.0.0 development branch uses a Chromium-based interface with a blue-to-cyan glass design while keeping the existing Python assistant backend and local data stores. The existing Tk interface remains available as a startup recovery path. See [WEBVIEW2_MIGRATION.md](WEBVIEW2_MIGRATION.md) for the architecture, Windows prerequisites and test checklist. This is not a released or installed update.

## GitHub Releases and updates

For the v2.0.0 development release, set the GitHub tag and title to `v2.0.0` only after the Windows package, checksum, installer and target-PC verification all pass. Attach `dist\JARVIS-Windows.zip` and `dist\JARVIS-Windows.zip.sha256` for the prompted updater, plus `output\JARVIS-Setup.exe` for first-time installs. The repository must be public for the current unauthenticated updater design.

## Safety and notes

- The calculator uses a restricted AST evaluator, not `eval`.
- App closing is limited to a supported allowlist; the AI does not run arbitrary shell commands.
- Typing pastes exact text into the focused application after a countdown.
- Timers run only while J.A.R.V.I.S. remains open.
- Ollama chooses CPU/GPU placement automatically; J.A.R.V.I.S. does not force GPU offload.
- Settings/logs are stored under `%LOCALAPPDATA%\JARVIS`.

[executed on device: Goose2 (c8eb1b83-2d69-4daa-9335-2e6b52a1ed1d)]