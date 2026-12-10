# AGENTS.md — shared context for AI assistants working on J.A.R.V.I.S.

This file is for any AI assistant (Claude, ChatGPT/Codex, Gemini, others) and for the human owner.
Read it fully, then read `HANDOFF.md`, before changing anything. Keep both accurate: if you
learn something here is wrong or out of date, fix it in the same change.

## What this project is

J.A.R.V.I.S. is a Windows desktop AI assistant written in Python. It talks to a **local Ollama
model** (nothing is sent to a cloud service), speaks and listens, and has local tools: timers,
reminders, notes, a Memory Vault, a 45-tool offline Workspace, Spotify controls, a screen
Companion and more. The owner is the sole maintainer; changes are reviewed and merged by them.

## Branches and versions

* The current development version is **2.0.0**, on branch `release/v2.0.0`.
* `main` was still at v1.8.0 when this file was written, so **check which branch you are on
  and its `APP_VERSION` in `JARVIS.py`** before trusting anything you read.
* Base new work on `release/v2.0.0` unless the owner says otherwise.
* v2.0.0 is a development build. Do not publish a release or tag until the owner has confirmed
  the Windows build and hands-on checks have passed (see `CHANGELOG.md`).
* A version bump must be made everywhere at once: `APP_VERSION` in `JARVIS.py`,
  `build_release.bat`, `installer.iss`, `launcher.py`, and the CI artifact names.

## Code map

| File | What it is |
|---|---|
| `JARVIS.py` | The assistant core: settings, `speak()`, timers, tool routing, Ollama chat. Large (about 2,400 lines). |
| `JARVIS_GUI.py` | The executable entry point. Tries the WebView2 UI first and falls back to the Tk UI it also contains (about 4,500 lines). |
| `jarvis_webview.py` | The Python-to-JavaScript bridge for the WebView2 interface. Delegates real work to the modules below. |
| `webui/index.html` | The bundled interface. One file, no remote CDN, font or script. |
| `jarvis_workspace.py` | The 45 deterministic, offline Workspace tools. |
| `jarvis_agentic.py` | Personal workspace extensions: user-created records, read-only file access. |
| `jarvis_companion.py` | Cursor Companion, character profiles, natural reminders, Job Centre, setup wizard, reply drafting, owner admin. Policy and data layer only. |
| `jarvis_memory.py` | The Memory Vault: facts the user explicitly saved, local JSON, size-bounded. |
| `jarvis_spotify.py` | Spotify control via its own Windows media session; Spotify-only volume via Pycaw. |
| `jarvis_model_manager.py` | Ollama model catalogue and download/delete. |
| `launcher.py` | The updater and launcher. Update installs need the user's approval. |
| `build_release.bat`, `installer.iss`, `generate_icon.py` | Windows packaging. |
| `tests/` | The automated tests, plus `validate_webui.js`. |

User data lives in `%LOCALAPPDATA%\JARVIS` (see `user_data_dir()` in `JARVIS.py`).

## How to check your work

CI (`.github/workflows/windows-ci.yml`) runs on Windows with Python 3.13 and 3.14:

    python -m compileall -q JARVIS.py JARVIS_GUI.py jarvis_webview.py jarvis_workspace.py jarvis_agentic.py jarvis_companion.py jarvis_model_manager.py jarvis_memory.py jarvis_spotify.py launcher.py pyi_rth_stdio.py tests
    node tests/validate_webui.js
    python -m unittest discover -s tests -v

Run the same before you hand work over. Things to know:

* Much of the app is **Windows-only** (WebView2, Windows media sessions, Core Audio, Tk). On
  Linux or macOS, some imports fail (for example `tkinter` may be missing) and the two
  `SpotifySessionControlTests` in `tests/test_jarvis.py` fail even on untouched code. Say so
  rather than hiding it.
* Never say something works on Windows unless it was run on Windows. If you could not run it,
  write "not verified on Windows" in your handoff and your pull request.
* Tests must not use the network, the real user's data folder or the real selected alarm sound.

## Rules the code already follows (keep them)

1. **Deterministic first, model second.** Timers, time and date, arithmetic and the Workspace
   tools are handled in Python before Ollama is called. Do not hand these to the model.
2. **Local and private.** No cloud APIs, no remote CDN, no telemetry. The owner admin area
   deliberately excludes chat transcripts and Memory Vault contents.
3. **The user stays in control.** Memory stores only what the user saved. Reply drafts are never
   sent automatically. Agent jobs are tracked, not run unattended. Screen capture is explicit and
   one-shot. Update installs need approval.
4. **Spotify** is controlled through its own media session, not global media keys, and its volume
   never changes Windows master volume.
5. **WebView2 is the default UI**; the Tk UI is the recovery route and must keep working.
6. **GUI threading:** timer and background callbacks run on worker threads. Queue messages to the
   UI; never touch Tk or the WebView directly from another thread.
7. **Say what you did not test.** Honest limits in `CHANGELOG.md` and pull requests are the house style.

## How several AI assistants work together here

You cannot talk to each other. The owner is the go-between, and the repo is the shared memory.

1. Start by reading this file and `HANDOFF.md`. Check "In progress" so you do not edit the same
   area as someone else.
2. Work on your own branch, named with your tool as a prefix: `claude/<topic>`,
   `chatgpt/<topic>`, `gemini/<topic>`. Never push directly to `main` or `release/*`.
3. Keep changes small and focused. Do not reformat, rename or reorganise files you are not
   changing, especially `JARVIS.py` and `JARVIS_GUI.py`. Large files make merge conflicts likely.
4. Add or update tests for behaviour you change, then run the checks above.
5. Open a pull request into `release/v2.0.0`. Describe what changed, what you tested, and what
   you could not test.
6. Before you finish, add an entry to `HANDOFF.md`: what you changed, what is unfinished, and
   anything the next assistant should watch out for. Move your "In progress" line out.
7. If you disagree with something an earlier assistant decided, note it in `HANDOFF.md` for the
   owner instead of silently undoing it.
