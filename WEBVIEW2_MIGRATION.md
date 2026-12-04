# WebView2 interface migration (draft)

This branch introduces a Chromium-rendered desktop interface while retaining the current Python assistant services.

## Architecture

- `JARVIS_GUI.py` is still the executable entry point.
- It tries `jarvis_webview.py` first and falls back to the existing Tk interface if the WebView2 shell cannot initialize.
- `jarvis_webview.py` owns the Python-to-JavaScript bridge and delegates assistant work to the existing `JARVIS.py`, `jarvis_workspace.py`, `jarvis_memory.py` and `jarvis_companion.py` modules.
- `webui/index.html` is the bundled interface. It has no external CDN, font, icon or script dependency.
- The bridge exposes bounded methods for chat, persistent multi-line composer drafts, conversation history, timers/reminders, notes/snippets, Memory Vault, all Workspace catalogue tools, voice settings, alarm import/preview/test/remove, character profiles, the local job queue, Spotify controls and volume, Visual Explain, Cursor Companion, On-screen Helper, model management, diagnostics and the Owner Admin gate.

## Current UI coverage

The WebView2 shell now provides the complete main-interface workflows previously available through the Tkinter screens:

- Command Centre: multi-line chat, quick actions, copy/retry, saved conversations, command palette, Focus Mode, collapsible telemetry, global voice toggle and Cursor Companion shortcut.
- Voice & Audio: installed Windows voices, voice-rate selection/testing, built-in and custom character profiles, alarm enable/disable, WAV/MP3 import, preview, ten-second test, stop and remove.
- Tasks & Automation: countdown timers, natural-language and exact-date reminders, dismiss/delete, stopwatch, mood-based Spotify and the complete reviewed Agent Job Centre.
- Knowledge Base: full searchable/editable/pinnable Memory Vault, searchable Quick Notes, the separate assistant notes file, all 45 Workspace commands with copy/use-example actions, and conversation restore/pin/delete/export.
- Tools & Companion: Cursor Companion, one-shot screen capture with explicit region selection, local On-screen Helper, Reply Writer, Job Centre, Spotify remote and Smart Setup Wizard with Save/Skip.
- Diagnostics and Settings: CPU/RAM/disk, Ollama status, model inventory and downloads, theme, context size, window dimensions and scale, diagnostics copy and log access.
- Owner Admin: first-time password configuration, lockout, session expiry, source metrics and recent error records.

These workflows call the existing Python assistant and local data stores. The UI is not a mock replacement for the existing user-data files. The original Tkinter GUI remains available as a recovery route.


## Windows requirements

The Windows renderer is `edgechromium`. It requires the Microsoft Edge WebView2 Runtime and .NET Framework 4.6.2 or newer. Current Windows 11 installations normally have the required components, but a stripped-down or older machine may not. See the [pywebview installation guide](https://pywebview.idepy.com/en/guide/installation) and [Microsoft WebView2 documentation](https://learn.microsoft.com/en-us/microsoft-edge/webview2/).

The build installs `pywebview` and collects its Python/.NET bindings, the Edge renderer and the local `webui` assets into the packaged app. It does not bundle a private Edge browser engine.

## Recovery

To run the established Tk interface explicitly, set this environment variable before launching:

```bat
set JARVIS_USE_CLASSIC_UI=1
JARVIS.exe
```

The setting affects only that process. Removing it returns startup to the WebView2-first path.

## Local verification checklist

1. Run all unit tests and the Windows packaging workflow.
2. Test first startup and the recovery path with `JARVIS_USE_CLASSIC_UI=1`.
3. Verify the new UI on a Windows 11 desktop with the Edge WebView2 Runtime present.
4. Test chat, model/context changes, speech preferences, alarm preview/import, timers, reminders, notes, memories, Workspace utilities, profile switching, jobs, Spotify search and admin authentication.
5. Confirm existing `%LOCALAPPDATA%\JARVIS` data remains readable.
6. Test the update ZIP and installer on the target PC before publishing any release.

This is a migration branch, not a published release. The legacy GUI workflows have been brought into the WebView2 interface and are backed by the existing Python services and local data stores. Passing CI verifies Python compilation, automated tests, the frontend validator and Windows packaging; it does not replace a visual/functional run on the target Windows 11 PC. Confirm the WebView2 Runtime, file dialogs, screen-region capture, Spotify session controls, voice engine and preservation of existing `%LOCALAPPDATA%\\JARVIS` data on the actual device before merging or publishing.
