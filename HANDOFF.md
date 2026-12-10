# HANDOFF.md — running log between assistants

Read `AGENTS.md` first. Newest entries go at the top of "Log". Keep entries short and factual.

## In progress

_Nothing currently in progress; implementation committed to this branch._

## Known issues

* Two tests, `SpotifySessionControlTests` in `tests/test_jarvis.py`, fail on Linux even on untouched code. They are expected to pass on Windows; this has not been confirmed on Windows.
* `main` is behind `release/v2.0.0` (v1.8.0 versus v2.0.0). Base new work on `release/v2.0.0`.
* `RELEASE_CHECKLIST.md` and `CODE_AUDIT.md` still describe older versions and are not current v2.0.0 release checklists.
* The open v2.0.0 draft PR #8 targets `design/v1.9.0-full-gui-rebuild`, not `release/v2.0.0`; resolve its base/branch history before merging.
* Open PR #11 targets `main` and is far broader than its title suggests; review its diff and target before merging.

## Log

### 2026-12-10 · ChatGPT

* Created `chatgpt/spotify-safety-and-reliability` from `release/v2.0.0`.
* Removed the Spotify playback fallback that sent global Windows media keys when WinRT was unavailable. This fallback could control another media player while J.A.R.V.I.S. claimed it was controlling Spotify. The code now returns an explicit unavailable message instead.
* Added a regression test ensuring the global media-key helper is not called when Spotify's own Windows media-session integration is unavailable.
* GitHub Actions run [#672](https://github.com/Goose581/jarvis-desktop-assistant/actions/runs/48646799667) passed on Windows with Python 3.13 and 3.14: compileall, WebView2 validation and automated tests passed; the Python 3.13 job also built and uploaded the Windows package artifact. **Spotify playback was not manually verified on the owner's PC.**
