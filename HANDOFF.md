# HANDOFF.md — running log between assistants

Read `AGENTS.md` first. Newest entries go at the top of "Log". Keep entries short and factual.
If you are working on something right now, put a line under "In progress" so others avoid it,
and remove it when you finish.

## In progress

_Nothing claimed yet._

Format: `- <tool> · <branch> · <what and which files> · started <date>`

## Known issues

* Two tests, `SpotifySessionControlTests` in `tests/test_jarvis.py`, fail on Linux even on
  untouched code. They are expected to pass on Windows; this has not been confirmed on Windows.
* `main` is behind `release/v2.0.0` (v1.8.0 versus v2.0.0). Decide which branch is the base for new work.
* `RELEASE_CHECKLIST.md` and `CODE_AUDIT.md` still describe older versions (v1.7.0 and v1.6.x
  entries at the top), so they are not a current checklist for v2.0.0.

## Log

### 2026-12-10 · Claude

* Diagnosed a bug seen in the v2.0.0 chat: "Your Timer has finished." appeared several times
  for one timer. Cause: in `set_timer()`, `finished()` posts the message to the UI itself, then
  the delayed `announce_finished()` called `speak()`, which posts to the UI again.
* Fix on branch `fix/duplicate-timer-message`, one commit based on `release/v2.0.0`: `speak()`
  gets a `show_in_ui` option; the delayed announcement passes `show_in_ui=False`. Three timer
  tests were updated and one regression test added that counts UI messages per timer.
* Tested on Linux only (with `tkinter` stubbed). The timer tests pass. **Not verified on Windows**
  and not run through the real WebView2 UI.
* Pull request not opened yet; the owner decides when to merge.
* Added `GEMINI.md` (imports `AGENTS.md`, like `CLAUDE.md`) and listed `gemini/<topic>` as a
  branch-name prefix in `AGENTS.md`. Not checked against a real Gemini tool; the `@AGENTS.md`
  import line may need adjusting depending on which Gemini tool is used.
* Separately, Claude built a throwaway experiment, "jarvis-spike" (a small agent loop with one
  event stream). It is **not in this repo** and nothing here depends on it.
