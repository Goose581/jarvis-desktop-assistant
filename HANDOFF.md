# HANDOFF.md — running log between assistants

Read `AGENTS.md` first. Newest entries go at the top of "Log". Keep entries short and factual.

## In progress

- ChatGPT · chatgpt/spotify-safety-and-reliability · Spotify playback isolation and focused reliability audit; `jarvis_spotify.py`, `tests/test_spotify.py`, `HANDOFF.md` · started 2026-12-10

## Known issues

* Two tests, `SpotifySessionControlTests` in `tests/test_jarvis.py`, fail on Linux even on untouched code. They are expected to pass on Windows; this has not been confirmed on Windows.
* `main` is behind `release/v2.0.0` (v1.8.0 versus v2.0.0). Base new work on `release/v2.0.0`.
* `RELEASE_CHECKLIST.md` and `CODE_AUDIT.md` still describe older versions and are not current v2.0.0 release checklists.
* The open v2.0.0 draft PR #8 targets `design/v1.9.0-full-gui-rebuild`, not `release/v2.0.0`; resolve its base/branch history before merging.
* Open PR #11 targets `main` and is far broader than its title suggests; review its diff and target before merging.

## Log

_No completed ChatGPT work yet._
