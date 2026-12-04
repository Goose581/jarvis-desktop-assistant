"""WebView2 desktop shell for J.A.R.V.I.S.

The UI is rendered by Microsoft Edge WebView2 through pywebview. Python remains
the authority for local assistant actions, preferences, timers and user data.
Only explicitly exposed, validated bridge methods are callable from JavaScript.
"""
from __future__ import annotations

import base64
import datetime as dt
import io
import json
import os
import threading
import time
from pathlib import Path
from typing import Any

import JARVIS as assistant
import jarvis_companion as companion
import jarvis_memory as memory_store
import jarvis_model_manager as model_manager
import jarvis_workspace as workspace


SYSTEM_PROMPT = (
    "You are J.A.R.V.I.S., a capable, concise and polite local desktop assistant. "
    "Answer general questions clearly, accurately and in plain language. "
    "You can open supported apps and websites, search the web, check the date and time, "
    "take and read notes, paste text, open common folders, manage timers, and control Spotify. "
    "For typing requests, preserve the user's exact wording. Do not invent tool results or "
    "claim actions succeeded unless the tool confirms it. Ask one brief question if an action "
    "is ambiguous. Keep answers concise unless asked for more detail."
)
THEMES = {
    "midnight": "Midnight Blue",
    "arctic": "Arctic Light",
    "emerald": "Emerald",
    "violet": "Nebula Violet",
    "crimson": "Crimson",
    "amber": "Solar Amber",
}
MAX_TRANSCRIPT_MESSAGES = 2000
MAX_HISTORY_MESSAGES = 200
MAX_CONVERSATION_BYTES = 2 * 1024 * 1024


def _safe_text(value: Any, limit: int, label: str) -> str:
    text = str(value or "").strip()
    if len(text) > limit:
        raise ValueError(f"{label} must be no longer than {limit} characters.")
    return text


def read_cpu_percent(sample_seconds: float = 0.12) -> str:
    """Read CPU utilisation using Windows system counters; never fabricate a value."""
    if os.name != "nt":
        return "Unavailable"
    try:
        import ctypes
        from ctypes import wintypes

        class FILETIME(ctypes.Structure):
            _fields_ = [("low", wintypes.DWORD), ("high", wintypes.DWORD)]

        def value(item: FILETIME) -> int:
            return (int(item.high) << 32) | int(item.low)

        idle_a, kernel_a, user_a = FILETIME(), FILETIME(), FILETIME()
        idle_b, kernel_b, user_b = FILETIME(), FILETIME(), FILETIME()
        get_times = ctypes.windll.kernel32.GetSystemTimes
        if not get_times(ctypes.byref(idle_a), ctypes.byref(kernel_a), ctypes.byref(user_a)):
            return "Unavailable"
        time.sleep(max(0.05, min(float(sample_seconds), 0.5)))
        if not get_times(ctypes.byref(idle_b), ctypes.byref(kernel_b), ctypes.byref(user_b)):
            return "Unavailable"
        idle = value(idle_b) - value(idle_a)
        total = (value(kernel_b) - value(kernel_a)) + (value(user_b) - value(user_a))
        return f"{max(0.0, min(100.0, (1.0 - idle / total) * 100.0)):.0f}%" if total else "Unavailable"
    except Exception as error:
        assistant.log_error("Could not read CPU telemetry in the WebView2 interface.", error)
        return "Unavailable"


class JarvisWebViewBridge:
    """Validated JS bridge. Exposed methods return JSON-safe Python values."""

    def __init__(self) -> None:
        self.window = None
        self._lock = threading.RLock()
        self._request_lock = threading.Lock()
        self._busy = False
        self._loaded = False
        self._pending_events: list[tuple[str, dict[str, Any]]] = []
        self._closed = threading.Event()
        self._notified_reminders: set[str] = set()
        self.history: list[dict[str, Any]] = [{"role": "system", "content": SYSTEM_PROMPT}]
        self.transcript: list[list[str]] = []
        self.saved_conversations: list[dict[str, Any]] = []
        self.conversation_id = __import__("uuid").uuid4().hex
        data = assistant.user_data_dir()
        self.character_store = companion.CharacterProfileStore(data / "character_profiles.json")
        self.setup_store = companion.SetupStore(data / "setup_wizard.json")
        self.job_manager = companion.JobManager(data / "agent_jobs.json")
        self.stopwatch = workspace.Stopwatch()
        self._visual_capture_bytes: bytes | None = None
        self._visual_capture_size: tuple[int, int] | None = None
        self._model_pull_busy = False
        self.cursor_window = None
        self.cursor_on_top = True
        self.admin_auth = companion.AdminAuth(data / "admin_auth.json")
        self._restore_latest_conversation()
        assistant.ui_message_callback = self._on_assistant_message
        assistant.set_voice_enabled(bool(assistant.load_settings().get("voice_enabled", True)), persist=False)

    def attach_window(self, window) -> None:
        self.window = window

    def on_loaded(self) -> None:
        self._loaded = True
        self._emit("bridge_ready", {})
        with self._lock:
            queued = list(self._pending_events)
            self._pending_events.clear()
        for name, payload in queued:
            self._emit(name, payload)

    def on_closed(self) -> None:
        self._closed.set()
        assistant.ui_message_callback = None
        try:
            assistant.save_settings(voice_enabled=bool(assistant.voice_enabled))
        except Exception as error:
            assistant.log_error("Could not save WebView2 voice preferences during shutdown.", error)
        try:
            assistant.cancel_timers()
            assistant.stop_timer_sound()
        except Exception as error:
            assistant.log_error("Could not stop timer activity during WebView2 shutdown.", error)
        try:
            if self.cursor_window is not None:
                self.cursor_window.destroy()
                self.cursor_window = None
        except Exception as error:
            assistant.log_error("Could not close the Cursor Companion window.", error)
        self._visual_capture_bytes = None
        self._visual_capture_size = None

    def _emit(self, event_name: str, payload: dict[str, Any]) -> None:
        with self._lock:
            if not self.window or not self._loaded:
                self._pending_events.append((event_name, payload))
                return
            window = self.window
        try:
            encoded = json.dumps({"event": event_name, "payload": payload}, ensure_ascii=False)
            window.run_js("window.JARVIS && window.JARVIS.onPythonEvent(" + encoded + ");")
        except Exception as error:
            assistant.log_error("Could not send an event to the WebView2 interface.", error)

    def _on_assistant_message(self, message: str) -> None:
        text = str(message)[:12000]
        with self._lock:
            self.transcript.append(["assistant", text])
            self.transcript = self.transcript[-MAX_TRANSCRIPT_MESSAGES:]
            self._save_conversation_locked()
        self._emit("assistant_message", {"text": text})

    def _conversation_path(self) -> Path:
        return assistant.user_data_dir() / "conversations.json"

    def _restore_latest_conversation(self) -> None:
        path = self._conversation_path()
        try:
            if path.stat().st_size > MAX_CONVERSATION_BYTES:
                raise ValueError("Conversation history exceeds the 2 MB safety limit.")
            payload = json.loads(path.read_text(encoding="utf-8"))
            rows = payload.get("conversations", []) if isinstance(payload, dict) else []
            if not isinstance(rows, list):
                raise ValueError("Conversation history has an invalid format.")
            self.saved_conversations = [
                row for row in rows[-25:]
                if isinstance(row, dict) and isinstance(row.get("id"), str)
                and isinstance(row.get("transcript"), list)
            ]
            if not self.saved_conversations:
                return
            current = self.saved_conversations[-1]
            self.conversation_id = current["id"]
            stored = current.get("history", [])
            safe_history = [
                item for item in stored[-MAX_HISTORY_MESSAGES:]
                if isinstance(item, dict)
                and item.get("role") in {"user", "assistant", "tool"}
                and isinstance(item.get("content", ""), str)
            ] if isinstance(stored, list) else []
            self.history = [{"role": "system", "content": SYSTEM_PROMPT}, *safe_history]
            self.transcript = [
                [row[0], row[1]] for row in current.get("transcript", [])[-MAX_TRANSCRIPT_MESSAGES:]
                if isinstance(row, list) and len(row) == 2
                and row[0] in {"user", "assistant"} and isinstance(row[1], str)
            ]
        except FileNotFoundError:
            return
        except (OSError, ValueError, TypeError, json.JSONDecodeError) as error:
            assistant.log_error("Saved conversations could not be restored in WebView2.", error)
            self.saved_conversations = []
            self.transcript = []
            self.history = [{"role": "system", "content": SYSTEM_PROMPT}]

    def _save_conversation_locked(self, *, force: bool = False) -> None:
        if not self.transcript and not force:
            return
        try:
            first_user = next((row[1] for row in self.transcript if row[0] == "user"), "New conversation")
            previous = next((row for row in self.saved_conversations if row.get("id") == self.conversation_id), {})
            record = {
                "id": self.conversation_id,
                "pinned": bool(previous.get("pinned", False)),
                "title": " ".join(first_user.split())[:64] or "New conversation",
                "updated_at": dt.datetime.now().astimezone().isoformat(timespec="seconds"),
                "transcript": self.transcript[-MAX_TRANSCRIPT_MESSAGES:],
                "history": self.history[-MAX_HISTORY_MESSAGES:],
            }
            self.saved_conversations = [row for row in self.saved_conversations if row.get("id") != self.conversation_id]
            self.saved_conversations.append(record)
            self.saved_conversations = self.saved_conversations[-25:]
            encoded = json.dumps({"conversations": self.saved_conversations}, ensure_ascii=False)
            while len(encoded.encode("utf-8")) > MAX_CONVERSATION_BYTES and len(self.saved_conversations) > 1:
                self.saved_conversations.pop(0)
                encoded = json.dumps({"conversations": self.saved_conversations}, ensure_ascii=False)
            if len(encoded.encode("utf-8")) > MAX_CONVERSATION_BYTES:
                record["transcript"] = [[role, text[-3000:]] for role, text in self.transcript[-80:]]
                record["history"] = self.history[-60:]
                encoded = json.dumps({"conversations": self.saved_conversations}, ensure_ascii=False)
            if len(encoded.encode("utf-8")) > MAX_CONVERSATION_BYTES:
                raise ValueError("The current conversation is too large to save safely.")
            path = self._conversation_path()
            temporary = path.with_suffix(".json.tmp")
            temporary.write_text(encoded, encoding="utf-8")
            temporary.replace(path)
        except (OSError, TypeError, ValueError) as error:
            assistant.log_error("Conversation history could not be saved from WebView2.", error)

    def _run_request(self, user_text: str) -> None:
        working = list(self.history)
        memory_context_message = None
        character_context_message = None
        try:
            vault = memory_store.MemoryVault(assistant.user_data_dir() / "memory_vault.json")
            remember_text = memory_store.parse_remember_command(user_text)
            if remember_text is not None:
                try:
                    saved = vault.add(remember_text)
                    answer = "Saved to your local Memory Vault: " + saved["content"]
                except (OSError, ValueError) as error:
                    answer = "I couldn't save that memory: " + str(error)
                working.extend([{"role": "user", "content": user_text}, {"role": "assistant", "content": answer}])
                assistant.speak(answer)
                return
            if memory_store.is_recall_request(user_text):
                memories = vault.list()[:10]
                answer = "Your Memory Vault is empty."
                if memories:
                    answer = "Here are the things you've explicitly saved for me to remember:\n" + "\n".join(
                        "- [" + str(row.get("category", "General")) + "] " + str(row.get("content", ""))
                        for row in memories
                    )
                working.extend([{"role": "user", "content": user_text}, {"role": "assistant", "content": answer}])
                assistant.speak(answer)
                return
            memory_context = vault.context_for(user_text)
            if memory_context:
                memory_context_message = {"role": "system", "content": memory_context}
                insert_at = 1 if working and working[0].get("role") == "system" else 0
                working.insert(insert_at, memory_context_message)
            profile = self.character_store.active_instructions()
            if profile:
                character_context_message = {
                    "role": "system",
                    "content": "RESPONSE STYLE PROFILE (remain accurate and safe): " + profile,
                }
                insert_at = 1 if working and working[0].get("role") == "system" else 0
                while insert_at < len(working) and working[insert_at].get("role") == "system":
                    insert_at += 1
                working.insert(insert_at, character_context_message)
            assistant.process_user_request(user_text, working)
        except Exception as error:
            assistant.log_error("Unexpected WebView2 assistant request error.", error)
            assistant.speak("Something went wrong. Details were saved to " + str(assistant.user_data_dir() / "jarvis.log") + ".")
        finally:
            if memory_context_message is not None:
                working[:] = [item for item in working if item is not memory_context_message]
            if character_context_message is not None:
                working[:] = [item for item in working if item is not character_context_message]
            with self._lock:
                self.history = working[-(MAX_HISTORY_MESSAGES + 1):]
                self._save_conversation_locked()
            self._busy = False
            try:
                self._request_lock.release()
            except RuntimeError:
                pass
            self._emit("request_state", {"busy": False})

    def get_state(self) -> dict[str, Any]:
        settings = assistant.load_settings()
        try:
            online, connection = assistant.check_ollama_status()
        except Exception as error:
            online, connection = False, str(error)
        try:
            health = workspace.system_health()
        except Exception as error:
            assistant.log_error("Could not read system health for WebView2.", error)
            health = {}
        try:
            reminders = [row for row in workspace.ReminderManager().list() if not row.get("dismissed")]
        except Exception:
            reminders = []
        try:
            alarms = assistant.list_timer_alarm_sounds()
        except Exception:
            alarms = []
        try:
            voices = assistant.list_speech_voices()
        except Exception:
            voices = []
        return {
            "app_name": assistant.APP_NAME,
            "version": assistant.get_app_version(),
            "online": bool(online),
            "connection": str(connection)[:240],
            "model": assistant.get_model_name(),
            "num_ctx": assistant.get_num_ctx(),
            "models": assistant.get_installed_ollama_models(),
            "theme": str(settings.get("theme", "midnight")),
            "voice_enabled": bool(settings.get("voice_enabled", True)),
            "voice_id": str(settings.get("voice_id", "")),
            "voice_rate": int(settings.get("voice_rate", 205)),
            "timer_sound_enabled": bool(settings.get("timer_sound_enabled", True)),
            "timer_sound_id": str(settings.get("timer_sound_id", "classic")),
            "window_geometry": str(settings.get("window_geometry", "1360x860")),
            "ui_scale_percent": int(settings.get("ui_scale_percent", 100)),
            "profile": self.character_store.active_name(),
            "profiles": self.character_store.list_profiles(),
            "setup_completed": self.setup_store.completed(),
            "cpu": read_cpu_percent(),
            "memory_percent": health.get("memory_percent"),
            "memory_used": (
                round((health.get("memory_total", 0) - health.get("memory_available", 0)) / (1024 ** 3), 1)
                if health.get("memory_total") and health.get("memory_available") is not None else None
            ),
            "memory_total": round(health["memory_total"] / (1024 ** 3), 1) if health.get("memory_total") else None,
            "disk_percent": health.get("disk_percent"),
            "disk_free": round(health["disk_free"] / (1024 ** 3), 1) if health.get("disk_free") is not None else None,
            "active_timers": assistant.get_active_timer_count(),
            "reminders": reminders[:30],
            "alarms": alarms,
            "timer_sound_id": str(settings.get("timer_sound_id", "classic")),
            "voices": voices,
            "transcript": self.transcript[-MAX_TRANSCRIPT_MESSAGES:],
            "admin_configured": self.admin_auth.is_configured(),
            "admin_unlocked": self.admin_auth.is_unlocked(),
        }

    def get_telemetry(self) -> dict[str, Any]:
        try:
            health = workspace.system_health()
        except Exception as error:
            assistant.log_error("Could not refresh WebView2 telemetry.", error)
            health = {}
        return {
            "cpu": read_cpu_percent(),
            "memory_percent": health.get("memory_percent"),
            "memory_used": (
                round((health.get("memory_total", 0) - health.get("memory_available", 0)) / (1024 ** 3), 1)
                if health.get("memory_total") and health.get("memory_available") is not None else None
            ),
            "memory_total": round(health["memory_total"] / (1024 ** 3), 1) if health.get("memory_total") else None,
            "disk_percent": health.get("disk_percent"),
            "disk_free": round(health["disk_free"] / (1024 ** 3), 1) if health.get("disk_free") is not None else None,
            "active_timers": assistant.get_active_timer_count(),
        }

    def send_message(self, message: str) -> dict[str, Any]:
        user_text = _safe_text(message, assistant.MAX_INPUT_LENGTH, "Message")
        if not user_text:
            return {"ok": False, "error": "Type a message first."}
        if user_text.casefold() in {"exit", "quit", "shutdown", "goodbye"}:
            return {"ok": False, "error": "Close J.A.R.V.I.S. using the window close button."}
        if not self._request_lock.acquire(blocking=False):
            return {"ok": False, "error": "J.A.R.V.I.S. is already processing a request."}
        self._busy = True
        with self._lock:
            self.transcript.append(["user", user_text])
            self.transcript = self.transcript[-MAX_TRANSCRIPT_MESSAGES:]
            self._save_conversation_locked()
        self._emit("user_message", {"text": user_text})
        self._emit("request_state", {"busy": True})
        try:
            worker = threading.Thread(target=self._run_request, args=(user_text,), name="JARVIS-WebView-Request", daemon=True)
            worker.start()
            return {"ok": True}
        except RuntimeError as error:
            self._busy = False
            self._request_lock.release()
            assistant.log_error("Could not start the WebView2 assistant request.", error)
            self._emit("request_state", {"busy": False})
            return {"ok": False, "error": "The request could not be started. Please try again."}

    def clear_conversation(self) -> dict[str, Any]:
        if self._busy:
            return {"ok": False, "error": "Wait for the current response before clearing the conversation."}
        with self._lock:
            self.history = [{"role": "system", "content": SYSTEM_PROMPT}]
            self.transcript = []
            self.conversation_id = __import__("uuid").uuid4().hex
            self._save_conversation_locked(force=True)
        self._emit("conversation_cleared", {})
        return {"ok": True}

    def set_theme(self, theme: str) -> dict[str, Any]:
        key = _safe_text(theme, 24, "Theme").lower()
        if key not in THEMES:
            return {"ok": False, "error": "Choose one of the available J.A.R.V.I.S. themes."}
        assistant.save_settings(theme=key)
        self._emit("theme_changed", {"theme": key})
        return {"ok": True, "theme": key}

    def set_voice_enabled(self, enabled: bool) -> dict[str, Any]:
        if not isinstance(enabled, bool):
            return {"ok": False, "error": "Voice setting must be true or false."}
        assistant.set_voice_enabled(enabled)
        return {"ok": True, "enabled": enabled}

    def set_voice_preferences(self, voice_id: str, rate: int) -> dict[str, Any]:
        try:
            identifier = _safe_text(voice_id, 500, "Voice identifier")
            if isinstance(rate, bool):
                raise ValueError("Speech rate must be a whole number.")
            voice, actual_rate = assistant.set_speech_preferences(identifier, int(rate))
            return {"ok": True, "voice_id": voice, "rate": actual_rate}
        except (ValueError, TypeError, OSError) as error:
            return {"ok": False, "error": str(error)}

    def set_model(self, model: str, context_size: int) -> dict[str, Any]:
        try:
            selected = _safe_text(model, 100, "Model name")
            installed = assistant.get_installed_ollama_models()
            if selected not in installed:
                raise ValueError("Choose a model that is already installed in Ollama.")
            chosen, context = assistant.set_runtime_preferences(selected, int(context_size))
            return {"ok": True, "model": chosen, "num_ctx": context}
        except (ValueError, TypeError, OSError) as error:
            return {"ok": False, "error": str(error)}

    def set_timer(self, seconds: float, label: str = "Timer") -> dict[str, Any]:
        try:
            if isinstance(seconds, bool):
                raise ValueError("Enter a timer duration in seconds.")
            result = assistant.set_timer(float(seconds), _safe_text(label, 60, "Timer label"))
            failed = result.startswith(("Please ", "I couldn't", "You already have"))
            self._emit("activity", {"text": result})
            return {"ok": not failed, "message": result, "error": result if failed else None, "active_timers": assistant.get_active_timer_count()}
        except (ValueError, TypeError) as error:
            return {"ok": False, "error": str(error)}

    def cancel_timers(self) -> dict[str, Any]:
        result = assistant.cancel_timers()
        return {"ok": True, "message": result}

    def get_reminders(self, include_dismissed: bool = False) -> list[dict[str, Any]]:
        rows = workspace.ReminderManager().list()
        if not include_dismissed:
            rows = [row for row in rows if not row.get("dismissed")]
        return rows[:200]

    def create_reminder(self, command: str) -> dict[str, Any]:
        try:
            text = _safe_text(command, 300, "Reminder")
            parsed = companion.parse_natural_reminder(text)
            if parsed is None:
                raise ValueError("Try a reminder such as: Call the dentist in 2 hours.")
            title, when = parsed
            row = workspace.ReminderManager().add(title, when.isoformat())
            self._emit("activity", {"text": "Reminder saved: " + title})
            return {"ok": True, "reminder": row}
        except (ValueError, OSError) as error:
            return {"ok": False, "error": str(error)}

    def create_reminder_at(self, title: str, due: str) -> dict[str, Any]:
        try:
            label = _safe_text(title, 300, "Reminder")
            due_value = _safe_text(due, 80, "Reminder due date")
            parsed = dt.datetime.fromisoformat(due_value.replace("Z", "+00:00"))
            if parsed.tzinfo is None:
                parsed = parsed.astimezone()
            row = workspace.ReminderManager().add(label, parsed.isoformat(timespec="minutes"))
            self._emit("activity", {"text": "Reminder saved: " + label})
            return {"ok": True, "reminder": row}
        except (ValueError, OSError) as error:
            return {"ok": False, "error": str(error)}

    def dismiss_reminder(self, reminder_id: str) -> dict[str, Any]:
        ok = workspace.ReminderManager().dismiss(_safe_text(reminder_id, 64, "Reminder ID"))
        return {"ok": ok, "error": None if ok else "Reminder was not found."}

    def delete_reminder(self, reminder_id: str) -> dict[str, Any]:
        try:
            manager = workspace.ReminderManager()
            ok = manager.store.delete(_safe_text(reminder_id, 64, "Reminder ID"))
            return {"ok": ok, "error": None if ok else "Reminder was not found."}
        except (ValueError, OSError) as error:
            return {"ok": False, "error": str(error)}

    def take_note(self, note: str) -> dict[str, Any]:
        try:
            text = _safe_text(note, 4000, "Note")
            if not text:
                raise ValueError("Enter some note text.")
            result = assistant.take_note(note_text=text)
            self._emit("activity", {"text": result})
            return {"ok": True, "message": result, "notes": assistant.read_notes()}
        except (ValueError, OSError) as error:
            return {"ok": False, "error": str(error)}

    def read_notes(self) -> str:
        return assistant.read_notes()

    def get_notes(self, query: str = "") -> list[dict[str, Any]]:
        needle = _safe_text(query, 160, "Notes search").casefold()
        rows = workspace.SnippetManager().list()
        rows = [
            item for item in rows
            if not needle or needle in str(item.get("name", "")).casefold()
            or needle in str(item.get("content", "")).casefold()
        ]
        return rows[:200]

    def save_note(self, name: str, content: str) -> dict[str, Any]:
        try:
            row = workspace.SnippetManager().save(
                _safe_text(name, 80, "Note title"),
                _safe_text(content, 20000, "Note content"),
            )
            self._emit("activity", {"text": "Note saved: " + str(row.get("name", name))})
            return {"ok": True, "note": row}
        except (ValueError, OSError) as error:
            return {"ok": False, "error": str(error)}

    def delete_note(self, name: str) -> dict[str, Any]:
        try:
            ok = workspace.SnippetManager().delete(_safe_text(name, 80, "Note title"))
            return {"ok": ok, "error": None if ok else "Note was not found."}
        except (ValueError, OSError) as error:
            return {"ok": False, "error": str(error)}

    def run_workspace_command(self, command: str) -> dict[str, Any]:
        try:
            text = _safe_text(command, 2000, "Workspace command")
            result = workspace.dispatch_command(text)
            if result is None:
                raise ValueError("I couldn't match that to a Workspace utility.")
            return {"ok": True, "result": str(result)[:12000]}
        except (ValueError, OSError) as error:
            return {"ok": False, "error": str(error)}

    def get_memories(self, query: str = "") -> list[dict[str, Any]]:
        vault = memory_store.MemoryVault(assistant.user_data_dir() / "memory_vault.json")
        rows = vault.search(_safe_text(query, 160, "Memory search")) if query else vault.list()
        return rows[:100]

    def add_memory(self, content: str, category: str = "General") -> dict[str, Any]:
        try:
            row = memory_store.MemoryVault(assistant.user_data_dir() / "memory_vault.json").add(
                _safe_text(content, 1200, "Memory"), _safe_text(category, 40, "Category") or "General"
            )
            return {"ok": True, "memory": row}
        except (ValueError, OSError) as error:
            return {"ok": False, "error": str(error)}

    def update_memory(self, memory_id: str, content: str, category: str = "General", pinned: bool = False) -> dict[str, Any]:
        try:
            vault = memory_store.MemoryVault(assistant.user_data_dir() / "memory_vault.json")
            row = vault.update(
                _safe_text(memory_id, 64, "Memory ID"),
                _safe_text(content, 1200, "Memory"),
                _safe_text(category, 40, "Category") or "General",
                bool(pinned),
            )
            return {"ok": bool(row), "memory": row, "error": None if row else "Memory was not found."}
        except (ValueError, OSError) as error:
            return {"ok": False, "error": str(error)}

    def set_memory_pinned(self, memory_id: str, pinned: bool) -> dict[str, Any]:
        if not isinstance(pinned, bool):
            return {"ok": False, "error": "Pinned state must be true or false."}
        ok = memory_store.MemoryVault(assistant.user_data_dir() / "memory_vault.json").set_pinned(
            _safe_text(memory_id, 64, "Memory ID"), pinned
        )
        return {"ok": ok, "error": None if ok else "Memory was not found."}

    def delete_memory(self, memory_id: str) -> dict[str, Any]:
        ok = memory_store.MemoryVault(assistant.user_data_dir() / "memory_vault.json").delete(
            _safe_text(memory_id, 64, "Memory ID")
        )
        return {"ok": ok, "error": None if ok else "Memory was not found."}

    def get_profiles(self) -> list[dict[str, str]]:
        return self.character_store.list_profiles()

    def set_profile(self, name: str) -> dict[str, Any]:
        try:
            selected = self.character_store.set_active(_safe_text(name, 40, "Profile name"))
            return {"ok": True, "profile": selected}
        except (ValueError, OSError) as error:
            return {"ok": False, "error": str(error)}

    def add_profile(self, name: str, instructions: str, description: str = "") -> dict[str, Any]:
        try:
            return {"ok": True, "profile": self.character_store.add_custom(name, instructions, description)}
        except (ValueError, OSError) as error:
            return {"ok": False, "error": str(error)}

    def get_alarm_sounds(self) -> list[dict[str, Any]]:
        return assistant.list_timer_alarm_sounds()

    def set_timer_sound_enabled(self, enabled: bool) -> dict[str, Any]:
        try:
            assistant.set_timer_sound_enabled(enabled)
            return {"ok": True, "enabled": enabled}
        except (ValueError, OSError) as error:
            return {"ok": False, "error": str(error)}

    def test_timer_alarm(self) -> dict[str, Any]:
        if assistant.get_active_timer_count():
            return {"ok": False, "error": "The ten-second alarm test is unavailable while a countdown is active."}
        ok = assistant.test_timer_alarm_sound()
        return {"ok": bool(ok), "error": None if ok else "The alarm test could not be started."}

    def stop_timer_alarm(self) -> dict[str, Any]:
        return {"ok": bool(assistant.stop_timer_sound())}

    def remove_alarm_sound(self, sound_id: str) -> dict[str, Any]:
        try:
            removed = assistant.remove_timer_alarm_sound(_safe_text(sound_id, 48, "Alarm sound ID"))
            return {"ok": bool(removed), "sounds": self.get_alarm_sounds(), "error": None if removed else "Imported sound was not found."}
        except (ValueError, OSError) as error:
            return {"ok": False, "error": str(error)}

    def set_alarm_sound(self, sound_id: str) -> dict[str, Any]:
        try:
            selected = assistant.set_timer_alarm_sound(_safe_text(sound_id, 48, "Alarm sound ID"))
            return {"ok": True, "sound_id": selected}
        except (ValueError, OSError) as error:
            return {"ok": False, "error": str(error)}

    def preview_alarm(self, sound_id: str = "") -> dict[str, Any]:
        try:
            ok = assistant.preview_timer_alarm_sound(sound_id or None)
            return {"ok": bool(ok), "error": None if ok else "The alarm preview could not be played."}
        except Exception as error:
            return {"ok": False, "error": str(error)}

    def import_alarm_sound(self) -> dict[str, Any]:
        try:
            import webview
            if not self.window:
                raise RuntimeError("The desktop window is not ready.")
            selected = self.window.create_file_dialog(
                webview.OPEN_DIALOG, allow_multiple=False,
                file_types=("Audio files (*.wav;*.mp3)", "All files (*.*)")
            )
            if not selected:
                return {"ok": False, "cancelled": True}
            imported = assistant.import_timer_alarm_sound(selected[0])
            return {"ok": True, "sound": imported, "sounds": self.get_alarm_sounds()}
        except Exception as error:
            return {"ok": False, "error": str(error)}

    def get_jobs(self) -> list[dict[str, Any]]:
        return self.job_manager.list()

    def add_job(self, title: str, description: str = "") -> dict[str, Any]:
        try:
            return {"ok": True, "job": self.job_manager.add(title, description)}
        except (ValueError, OSError) as error:
            return {"ok": False, "error": str(error)}

    def update_job(self, job_id: str, action: str, value: Any = "") -> dict[str, Any]:
        key = _safe_text(job_id, 64, "Job ID")
        action = _safe_text(action, 32, "Job action")
        try:
            if action == "start":
                row = self.job_manager.start(key)
            elif action == "progress":
                row = self.job_manager.update_progress(key, int(value))
            elif action == "review":
                row = self.job_manager.submit_for_review(key, _safe_text(value, 4000, "Job result"))
            elif action == "approve":
                row = self.job_manager.approve(key)
            elif action == "cancel":
                row = self.job_manager.cancel(key)
            else:
                raise ValueError("Unknown job action.")
            return {"ok": bool(row), "job": row, "error": None if row else "Job was not found or could not be changed."}
        except (ValueError, TypeError, OSError) as error:
            return {"ok": False, "error": str(error)}

    def spotify_action(self, action: str, query: str = "", level: Any = None) -> dict[str, Any]:
        allowed = {"open", "previous", "play_pause", "next", "search", "get_volume", "set_volume", "volume_up", "volume_down", "mute", "unmute"}
        selected = _safe_text(action, 24, "Spotify action").casefold()
        if selected not in allowed:
            return {"ok": False, "error": "Choose a supported Spotify action."}
        try:
            result = assistant.spotify_control(action=selected, query=_safe_text(query, 300, "Spotify search") if query else "", level=level)
            return {"ok": not result.casefold().startswith(("i couldn't", "spotify action not", "choose an action")), "result": result}
        except Exception as error:
            assistant.log_error("Spotify controls failed in the WebView2 interface.", error)
            return {"ok": False, "error": str(error)[:400]}

    def get_spotify_volume_state(self) -> dict[str, Any]:
        try:
            state = assistant.spotify.get_spotify_audio_state()
            return {"ok": True, "state": state}
        except Exception as error:
            return {"ok": False, "error": str(error)}

    def open_mood_music(self, mood: str) -> dict[str, Any]:
        try:
            query = companion.mood_search_query(_safe_text(mood, 40, "Mood"))
            tool = assistant.available_tools.get("spotify_control")
            if not callable(tool):
                raise RuntimeError("Spotify controls are not available in this build.")
            result = str(tool(action="search", query=query))
            return {"ok": True, "query": query, "result": result}
        except (ValueError, RuntimeError, OSError) as error:
            return {"ok": False, "error": str(error)}

    def save_setup(self, model: str, context_size: int, theme: str, profile: str, voice_enabled: bool) -> dict[str, Any]:
        try:
            operations = (
                lambda: self.set_model(model, int(context_size)),
                lambda: self.set_theme(theme),
                lambda: self.set_profile(profile),
                lambda: self.set_voice_enabled(voice_enabled),
            )
            for apply_preference in operations:
                operation = apply_preference()
                if not operation.get("ok"):
                    raise ValueError(str(operation.get("error") or "A setup preference could not be saved."))
            self.setup_store.mark_completed()
            return {"ok": True}
        except (ValueError, TypeError, OSError) as error:
            return {"ok": False, "error": str(error)}

    def get_admin_status(self) -> dict[str, Any]:
        return {"configured": self.admin_auth.is_configured(), "unlocked": self.admin_auth.is_unlocked()}

    def setup_admin_password(self, password: str, confirmation: str) -> dict[str, Any]:
        try:
            self.admin_auth.setup(password, confirmation)
            return {"ok": True}
        except (ValueError, OSError) as error:
            return {"ok": False, "error": str(error)}

    def unlock_admin(self, password: str) -> dict[str, Any]:
        try:
            ok = self.admin_auth.authenticate(password)
            return {"ok": ok, "error": None if ok else "Password was not accepted or the login is temporarily locked."}
        except (ValueError, OSError) as error:
            return {"ok": False, "error": str(error)}

    def lock_admin(self) -> dict[str, Any]:
        self.admin_auth.lock()
        return {"ok": True}

    def get_admin_stats(self) -> dict[str, Any]:
        if not self.admin_auth.is_unlocked():
            return {"ok": False, "error": "Unlock the Owner Admin Area first."}
        try:
            root = Path(__file__).resolve().parent
            manifest = Path(assistant.resource_path("admin_stats.json"))
            stats = companion.collect_admin_stats(root, assistant.user_data_dir() / "jarvis.log", manifest)
            stats.update({
                "version": assistant.get_app_version(),
                "model": assistant.get_model_name(),
                "platform": os.name,
            })
            return {"ok": True, "stats": stats}
        except Exception as error:
            assistant.log_error("Could not load Owner Admin statistics from WebView2.", error)
            return {"ok": False, "error": "Admin statistics could not be loaded. See jarvis.log."}

    def stopwatch_action(self, action: str) -> dict[str, Any]:
        key = _safe_text(action, 16, "Stopwatch action").lower()
        try:
            if key == "start":
                changed = self.stopwatch.start()
            elif key == "stop":
                changed = self.stopwatch.stop() > 0
            elif key == "reset":
                self.stopwatch.reset()
                changed = True
            elif key == "lap":
                self.stopwatch.lap()
                changed = True
            elif key == "read":
                changed = False
            else:
                raise ValueError("Choose start, stop, reset or lap.")
            return {"ok": True, "changed": bool(changed), "elapsed": self.stopwatch.elapsed(), "laps": self.stopwatch.laps()[-20:]}
        except (ValueError, OSError) as error:
            return {"ok": False, "error": str(error)}

    def get_model_catalogue(self) -> list[dict[str, str]]:
        return [dict(item) for item in model_manager.MODEL_CATALOGUE]

    def pull_model(self, model: str) -> dict[str, Any]:
        try:
            name = model_manager.validate_model_tag(_safe_text(model, 100, "Model name"))
            if self._model_pull_busy:
                return {"ok": False, "error": "A model download is already running."}
            self._model_pull_busy = True
            def worker() -> None:
                try:
                    def report(progress: dict[str, Any]) -> None:
                        self._emit("model_pull_progress", progress)
                    installed = model_manager.pull_model(name, progress_callback=report, timeout=1800.0)
                    self._emit("model_pull_complete", {"model": installed, "ok": True})
                except Exception as error:
                    assistant.log_error("A model download from the WebView2 model manager failed.", error)
                    self._emit("model_pull_complete", {"model": name, "ok": False, "error": str(error)[:300]})
                finally:
                    self._model_pull_busy = False
            threading.Thread(target=worker, name="JARVIS-WebView-Model-Pull", daemon=True).start()
            return {"ok": True, "started": True, "model": name}
        except Exception as error:
            self._model_pull_busy = False
            assistant.log_error("A model download from the WebView2 model manager failed.", error)
            return {"ok": False, "error": str(error)[:500]}

    def delete_model(self, model: str) -> dict[str, Any]:
        try:
            name = model_manager.validate_model_tag(_safe_text(model, 100, "Model name"))
            if name.casefold() == assistant.get_model_name().casefold():
                raise ValueError("Select a different model before deleting the currently active model.")
            deleted = model_manager.delete_model(name)
            return {"ok": True, "model": deleted}
        except Exception as error:
            assistant.log_error("A model delete request from the WebView2 model manager failed.", error)
            return {"ok": False, "error": str(error)[:500]}

    def create_reply_draft(self, source_text: str, tone: str = "polite", context: str = "") -> dict[str, Any]:
        try:
            prompt = companion.build_reply_prompt(
                _safe_text(source_text, 6000, "Source text"),
                _safe_text(tone, 40, "Tone") or "polite",
                _safe_text(context, 1200, "Context"),
            )
            def worker() -> None:
                try:
                    draft = assistant.generate_local_text(
                        prompt,
                        system_prompt="You write accurate replies on behalf of the user. Never invent facts or commitments.",
                        max_output_tokens=384,
                    )
                    self._emit("reply_draft_complete", {"ok": True, "draft": draft[:12000]})
                except Exception as error:
                    assistant.log_error("Could not create a local reply draft from WebView2.", error)
                    self._emit("reply_draft_complete", {"ok": False, "error": str(error)[:500]})
            threading.Thread(target=worker, name="JARVIS-WebView-Reply-Draft", daemon=True).start()
            return {"ok": True, "started": True}
        except Exception as error:
            assistant.log_error("Could not create a local reply draft from WebView2.", error)
            return {"ok": False, "error": str(error)[:500]}

    def copy_to_clipboard(self, text: str) -> dict[str, Any]:
        try:
            import pyperclip
            pyperclip.copy(_safe_text(text, 12000, "Clipboard text"))
            return {"ok": True}
        except Exception as error:
            assistant.log_error("Could not copy WebView2 text to the Windows clipboard.", error)
            return {"ok": False, "error": "Clipboard copy failed. Select the text and use Ctrl+C instead."}

    def get_conversations(self) -> list[dict[str, Any]]:
        with self._lock:
            return [
                {"id": str(row.get("id", "")), "title": str(row.get("title", "Conversation"))[:64],
                 "updated_at": str(row.get("updated_at", "")), "pinned": bool(row.get("pinned", False))}
                for row in reversed(self.saved_conversations[-25:]) if isinstance(row, dict)
            ]

    def load_conversation(self, conversation_id: str) -> dict[str, Any]:
        if self._busy:
            return {"ok": False, "error": "Wait for the current response before restoring another conversation."}
        key = _safe_text(conversation_id, 64, "Conversation ID")
        with self._lock:
            record = next((row for row in self.saved_conversations if row.get("id") == key), None)
            if not record:
                return {"ok": False, "error": "That conversation could not be found."}
            history = record.get("history", [])
            transcript = record.get("transcript", [])
            self.history = [{"role": "system", "content": SYSTEM_PROMPT}]
            if isinstance(history, list):
                self.history.extend(
                    item for item in history[-MAX_HISTORY_MESSAGES:]
                    if isinstance(item, dict) and item.get("role") in {"user", "assistant", "tool"}
                    and isinstance(item.get("content", ""), str)
                )
            self.transcript = [
                [item[0], item[1]] for item in transcript[-MAX_TRANSCRIPT_MESSAGES:]
                if isinstance(item, list) and len(item) == 2
                and item[0] in {"user", "assistant"} and isinstance(item[1], str)
            ] if isinstance(transcript, list) else []
            self.conversation_id = key
        self._emit("conversation_loaded", {"transcript": self.transcript})
        return {"ok": True}

    def export_conversation(self) -> dict[str, Any]:
        try:
            import webview
            if not self.window:
                raise RuntimeError("The desktop window is not ready.")
            selected = self.window.create_file_dialog(
                webview.SAVE_DIALOG, save_filename="JARVIS-conversation.json",
                file_types=("JSON files (*.json)",),
            )
            if not selected:
                return {"ok": False, "cancelled": True}
            destination = Path(selected[0] if isinstance(selected, (list, tuple)) else selected)
            payload = {
                "format": "jarvis-conversation", "format_version": 1,
                "app_version": assistant.get_app_version(),
                "conversation_id": self.conversation_id,
                "exported_at": dt.datetime.now().astimezone().isoformat(timespec="seconds"),
                "messages": [
                    {"role": role, "content": text} for role, text in self.transcript
                    if role in {"user", "assistant"} and text.strip()
                ],
            }
            destination.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
            return {"ok": True, "path": str(destination)}
        except Exception as error:
            assistant.log_error("Could not export a conversation from WebView2.", error)
            return {"ok": False, "error": str(error)[:500]}

    def poll_due_reminders(self) -> None:
        while not self._closed.wait(20):
            try:
                for row in workspace.ReminderManager().due():
                    identifier = str(row.get("id", ""))
                    if identifier and identifier not in self._notified_reminders:
                        self._notified_reminders.add(identifier)
                        assistant.speak("Reminder: " + str(row.get("title", "You have a reminder")) + ".")
            except Exception as error:
                assistant.log_error("Could not poll reminders from WebView2.", error)


def main() -> None:
    """Launch only the Edge WebView2 renderer; the caller owns legacy fallback."""
    import webview

    html_path = Path(assistant.resource_path(Path("webui") / "index.html"))
    if not html_path.is_file():
        raise FileNotFoundError("The bundled WebView2 interface is missing: " + str(html_path))
    html = html_path.read_text(encoding="utf-8")
    bridge = JarvisWebViewBridge()
    settings = assistant.load_settings()
    width, height = 1360, 860
    geometry = str(settings.get("window_geometry", "1360x860")).split("+", 1)[0]
    try:
        parts = geometry.lower().split("x", 1)
        width, height = max(1024, int(parts[0])), max(640, int(parts[1]))
    except (ValueError, IndexError):
        pass
    window = webview.create_window(
        "J.A.R.V.I.S. — Desktop Assistant",
        html=html,
        js_api=bridge,
        width=width,
        height=height,
        min_size=(1024, 640),
        background_color="#030812",
        text_select=True,
    )
    bridge.attach_window(window)
    window.events.loaded += bridge.on_loaded
    window.events.closed += bridge.on_closed
    reminder_thread = threading.Thread(
        target=bridge.poll_due_reminders, name="JARVIS-WebView-Reminders", daemon=True
    )
    reminder_thread.start()
    try:
        webview.start(gui="edgechromium", debug=False)
    finally:
        bridge.on_closed()
