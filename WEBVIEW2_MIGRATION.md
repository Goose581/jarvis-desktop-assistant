# WebView2 interface migration (draft)

This branch introduces a Chromium-rendered desktop interface while retaining the current Python assistant services.

## Architecture

- `JARVIS_GUI.py` is still the executable entry point.
- It tries `jarvis_webview.py` first and falls back to the existing Tk interface if the WebView2 shell cannot initialize.
- `jarvis_webview.py` owns the Python-to-JavaScript bridge and delegates assistant work to the existing `JARVIS.py`, `jarvis_workspace.py`, `jarvis_memory.py` and `jarvis_companion.py` modules.
- `webui/index.html` is the bundled interface. It has no external CDN, font, icon or script dependency.
- The bridge exposes bounded methods for chat, local preferences, reminders, timers, notes, Memory Vault, Workspace, voice settings, alarm sounds, character profiles, the local job queue, Spotify mood search and the owner admin gate.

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

This is a migration branch, not a published release. The visual shell and the most frequently used local services are wired, but packaged Windows testing is still required before the migration can replace the current installed interface.
