"""J.A.R.V.I.S. desktop chat application (Tkinter, no console window)."""

from __future__ import annotations

import datetime
import json
import os
import re
import platform
import queue
import shutil
import time
import sys
import threading
import uuid
import tkinter as tk
from tkinter import filedialog, messagebox, simpledialog, ttk
from pathlib import Path
from typing import Any

try:
    from PIL import Image, ImageTk, ImageGrab
except ImportError:  # Keep source-mode startup resilient if Pillow is unavailable.
    Image = ImageTk = ImageGrab = None

import JARVIS as assistant
import jarvis_workspace as workspace
import jarvis_model_manager as model_manager
import jarvis_memory as memory_store
import jarvis_companion as companion


# Dark navy interface with a teal accent.
# Custom midnight-blue / turquoise Command Centre theme.
BG = "#071426"
SIDEBAR = "#091B31"
PANEL = "#0D223B"
PANEL_LIGHT = "#143451"
BORDER = "#1D4665"
TEXT = "#EAF7FF"
MUTED = "#8EADC4"
ACCENT = "#38E0D0"
ACCENT_DARK = "#103E4A"
BLUE = "#398BFF"
BLUE_DARK = "#123B68"
USER_BUBBLE = "#10375B"
ERROR = "#FF8797"
SUCCESS = "#55E0A2"
MAX_DISPLAY_MESSAGES = 120
MAX_TRANSCRIPT_MESSAGES = 2000
MAX_EVENTS_PER_TICK = 100

MAX_SAVED_DRAFT_BYTES = 24 * 1024


def _load_composer_draft(path: Path, *, max_length: int = 5000) -> str:
    """Load a bounded local unsent draft; malformed or oversized files are ignored."""
    try:
        if path.stat().st_size > MAX_SAVED_DRAFT_BYTES:
            raise ValueError("Saved draft exceeds the allowed size.")
        payload = json.loads(path.read_text(encoding="utf-8"))
        draft = payload.get("draft", "") if isinstance(payload, dict) else ""
        return draft[:max_length] if isinstance(draft, str) else ""
    except FileNotFoundError:
        return ""
    except (OSError, ValueError, TypeError, json.JSONDecodeError) as error:
        assistant.log_error("A saved chat draft could not be restored.", error)
        return ""


def _store_composer_draft(path: Path, draft: str, *, max_length: int = 5000) -> bool:
    """Atomically persist a bounded unsent draft in the per-user data directory."""
    try:
        cleaned = str(draft)[:max_length]
        if not cleaned.strip():
            path.unlink(missing_ok=True)
            return True
        encoded = json.dumps({"draft": cleaned}, ensure_ascii=False)
        if len(encoded.encode("utf-8")) > MAX_SAVED_DRAFT_BYTES:
            raise ValueError("Chat draft exceeds the allowed storage size.")
        temporary = path.with_name(path.name + ".tmp")
        temporary.write_text(encoded, encoding="utf-8")
        temporary.replace(path)
        return True
    except (OSError, TypeError, ValueError) as error:
        assistant.log_error("The unsent chat draft could not be saved.", error)
        return False


def _filter_command_palette(commands: list[tuple[str, Any]], query: str) -> list[tuple[str, Any]]:
    """Return palette commands matching a case-insensitive query."""
    needle = str(query).strip().casefold()
    if not needle:
        return list(commands)
    return [item for item in commands if needle in str(item[0]).casefold()]


def _conversation_export_payload(conversation_id: str, transcript: list[tuple[str, str]]) -> dict[str, Any]:
    """Build a portable, versioned JSON export without internal prompts or tool state."""
    messages = [
        {"role": role, "content": str(content)}
        for role, content in transcript
        if role in {"user", "assistant"} and str(content).strip()
    ]
    return {
        "format": "jarvis-conversation",
        "format_version": 1,
        "app_version": assistant.APP_VERSION,
        "conversation_id": str(conversation_id),
        "exported_at": datetime.datetime.now().astimezone().isoformat(timespec="seconds"),
        "messages": messages,
    }


def _read_windows_system_telemetry() -> dict[str, str]:
    """Read live CPU, memory and disk figures; unavailable data stays explicit."""
    result = {"cpu": "Unavailable", "memory": "Unavailable", "disk": "Unavailable"}
    if os.name != "nt":
        return result
    try:
        import ctypes
        from ctypes import wintypes

        class FILETIME(ctypes.Structure):
            _fields_ = [("dwLowDateTime", wintypes.DWORD), ("dwHighDateTime", wintypes.DWORD)]

        def filetime_value(value: FILETIME) -> int:
            return (value.dwHighDateTime << 32) | value.dwLowDateTime

        idle_a, kernel_a, user_a = FILETIME(), FILETIME(), FILETIME()
        idle_b, kernel_b, user_b = FILETIME(), FILETIME(), FILETIME()
        get_times = ctypes.windll.kernel32.GetSystemTimes
        if get_times(ctypes.byref(idle_a), ctypes.byref(kernel_a), ctypes.byref(user_a)):
            time.sleep(0.25)
            if get_times(ctypes.byref(idle_b), ctypes.byref(kernel_b), ctypes.byref(user_b)):
                idle_delta = filetime_value(idle_b) - filetime_value(idle_a)
                total_delta = (
                    filetime_value(kernel_b) - filetime_value(kernel_a)
                    + filetime_value(user_b) - filetime_value(user_a)
                )
                if total_delta > 0:
                    percent = max(0.0, min(100.0, (1 - idle_delta / total_delta) * 100))
                    result["cpu"] = f"{percent:.0f}%"

        class MEMORYSTATUSEX(ctypes.Structure):
            _fields_ = [
                ("dwLength", wintypes.DWORD), ("dwMemoryLoad", wintypes.DWORD),
                ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
                ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
                ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong),
                ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
            ]

        memory = MEMORYSTATUSEX()
        memory.dwLength = ctypes.sizeof(MEMORYSTATUSEX)
        if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(memory)) and memory.ullTotalPhys:
            used = memory.ullTotalPhys - memory.ullAvailPhys
            gib = 1024 ** 3
            result["memory"] = f"{used / gib:.1f} / {memory.ullTotalPhys / gib:.1f} GB ({memory.dwMemoryLoad}%)"

        drive = Path.home().anchor or "C:\\"
        disk = shutil.disk_usage(drive)
        gib = 1024 ** 3
        result["disk"] = f"{disk.free / gib:.0f} GB free / {disk.total / gib:.0f} GB"
    except Exception as error:
        assistant.log_error("Could not read live Windows system telemetry.", error)
    return result




# Built-in palettes share semantic colour roles so the entire desktop app,
# settings dialogs, chat bubbles and Workspace can be recoloured consistently.
THEME_NAMES = {
    "midnight": "Midnight Blue",
    "arctic": "Arctic Light",
    "emerald": "Emerald",
    "violet": "Nebula Violet",
    "crimson": "Crimson",
    "amber": "Solar Amber",
}
THEME_LABEL_TO_KEY = {label: key for key, label in THEME_NAMES.items()}

# The original v1.4.0 palette is the source palette used by widgets built with
# fixed colour literals. This map translates those colours into semantic roles.
_BASE_COLOR_TO_ROLE = {
    "#071426": "BG", "#091B31": "SIDEBAR", "#0D223B": "PANEL",
    "#143451": "PANEL_LIGHT", "#1D4665": "BORDER", "#EAF7FF": "TEXT",
    "#8EADC4": "MUTED", "#38E0D0": "ACCENT", "#103E4A": "ACCENT_DARK",
    "#398BFF": "BLUE", "#123B68": "BLUE_DARK", "#10375B": "USER_BUBBLE",
    "#FF8797": "ERROR", "#55E0A2": "SUCCESS", "#06202C": "INK",
    "#07151B": "INK", "#0A1D32": "CHAT_PANEL", "#0C2947": "HERO",
    "#0C2C42": "STATUS_PILL", "#0D233A": "QUICK_TILE", "#0D2943": "COMPOSER",
    "#0D2945": "CORE", "#0E2B43": "ASSISTANT_BUBBLE", "#10334F": "QUICK_HOVER",
    "#103A58": "SIDEBAR_ACTIVE", "#103C4A": "TILE_TEAL", "#103D49": "STATUS_GOOD_BG",
    "#103D4A": "ACCENT_DARK", "#103E59": "LOGO_INNER", "#10485A": "ASSISTANT_AVATAR",
    "#12314D": "SIDEBAR_BORDER", "#143A57": "SCROLLBAR", "#153A56": "QUICK_HOVER",
    "#153D50": "TILE_CYAN", "#163C67": "TILE_BLUE", "#164968": "SIDEBAR_HOVER",
    "#173A57": "TILE_LAVENDER", "#174A76": "USER_AVATAR", "#17647B": "ASSISTANT_EDGE",
    "#183A54": "CHAT_DIVIDER", "#1A3A55": "DIVIDER", "#1A3F5B": "QUICK_TILE_BORDER",
    "#1A5274": "HERO_BORDER", "#1B3D59": "CHAT_BORDER", "#1B4D68": "CORE_BORDER",
    "#1B5974": "SIDEBAR_ACTIVE_BORDER", "#24617D": "COMPOSER_BORDER",
    "#2679B8": "USER_EDGE", "#412638": "STATUS_BAD_BG", "#58717A": "DISABLED_TEXT",
    "#64E6D9": "TILE_CYAN_FG", "#6589A7": "SECTION_TEXT", "#66E5D7": "ACCENT_HOVER",
    "#69B6FF": "TILE_BLUE_FG", "#6F93AC": "SUBTLE", "#72EFE3": "ACCENT_HOVER",
    "#73F3E7": "ACCENT_HOVER", "#87C7F6": "TILE_LAVENDER_FG", "#8ACBFF": "USER_AVATAR_FG",
    "#8BC8F3": "PROCESSING_FG", "#A9C7DC": "HERO_MUTED", "#B8E1FF": "USER_TEXT",
    # New glass-tech shell surfaces map back to semantic roles for live theme switching.
    "#050F1D": "BG", "#071525": "BG", "#08192A": "SIDEBAR",
    "#0B2034": "HERO", "#0C2439": "COMPOSER", "#0B2032": "USER_BUBBLE",
    "#091D2D": "ASSISTANT_BUBBLE", "#10283D": "PANEL_LIGHT",
    "#173B54": "PANEL_LIGHT", "#18374B": "DIVIDER", "#1B5267": "COMPOSER_BORDER",
    "#1A5267": "HERO_BORDER", "#16435B": "QUICK_HOVER", "#28648A": "USER_EDGE",
    "#04202A": "INK", "#75F1E6": "ACCENT_HOVER", "#65B9FF": "BLUE",
    "#D7EDFF": "USER_TEXT", "#9AB7CB": "HERO_MUTED", "#7897AD": "SUBTLE",
    "#0D263A": "PANEL", "#B8D6E8": "USER_TEXT", "#15516A": "BLUE_DARK",
    "#0A1F32": "BG", "#0B2639": "SIDEBAR_BORDER",
    # Three-panel reference surfaces and clean text accents.
    "#030812": "BG", "#071124": "SIDEBAR", "#08192A": "PANEL",
    "#0B1933": "PANEL_LIGHT", "#0B1D31": "HERO",
    "#102B43": "SIDEBAR_ACTIVE", "#0C344A": "STATUS_PILL",
    "#18364F": "BORDER", "#193C55": "DIVIDER", "#1B405A": "SIDEBAR_BORDER",
    "#F4FAFF": "TEXT", "#F0F7FC": "TEXT", "#F0F8FC": "TEXT",
    "#F1F8FC": "TEXT", "#F2F8FC": "TEXT", "#D7E7F2": "TEXT",
    "#D5E6F0": "TEXT", "#D9E8F2": "TEXT", "#C2D7E6": "USER_TEXT",
    "#B5C8D8": "USER_TEXT", "#C6D9E7": "USER_TEXT", "#D8EAF5": "USER_TEXT",
    "#42D8EB": "ACCENT", "#43D8E8": "ACCENT", "#45D8E8": "ACCENT",
    "#55DDE9": "ACCENT", "#56E2EC": "ACCENT", "#75E7F3": "ACCENT_HOVER",
    "#7796B0": "SECTION_TEXT", "#7E9DB5": "MUTED", "#86A5BC": "MUTED",
    "#88A5BC": "MUTED", "#91AFC3": "MUTED", "#9DB6C9": "MUTED",
    "#A2B9CA": "HERO_MUTED", "#AFC7D8": "USER_TEXT", "#8EAFC4": "MUTED",
    "#8FAFC3": "MUTED", "#8AA8BD": "MUTED", "#7896AC": "SUBTLE",
    "#849FB5": "MUTED", "#123A55": "LOGO_INNER", "#35D99A": "SUCCESS",
    "#75DDA9": "SUCCESS", "#2563EB": "BLUE", "#00BBDD": "ACCENT",
    "#154A63": "QUICK_HOVER", "#153D59": "SIDEBAR_HOVER",
    "#173D59": "SIDEBAR_HOVER", "#174A68": "BLUE_DARK",
    "#00D8FF": "ACCENT", "#38BDF8": "BLUE", "#E7FBFF": "TEXT",
    "#43C9DF": "ACCENT", "#153651": "QUICK_HOVER", "#20506A": "SIDEBAR_ACTIVE_BORDER",
    "#10263A": "STATUS_PILL", "#45DCEB": "ACCENT", "#1A6782": "CORE_BORDER",
    "#2678A4": "CORE_BORDER", "#2ED7E8": "ACCENT", "#F1FCFF": "TEXT",
    "#19445E": "BORDER", "#102B40": "PANEL_LIGHT", "#24566D": "COMPOSER_BORDER",
    "#FFFFFF": "TEXT", "#7F9BB2": "MUTED", "#9EB7C8": "USER_TEXT",
    "#A1B8C9": "MUTED", "#BFD2DF": "USER_TEXT",
    "#4F46E5": "BLUE_DARK",
}


def _mix_color(first: str, second: str, amount: float) -> str:
    """Blend two #RRGGBB colours; amount is the share of the second colour."""
    a = tuple(int(first[i:i + 2], 16) for i in (1, 3, 5))
    b = tuple(int(second[i:i + 2], 16) for i in (1, 3, 5))
    values = tuple(round(x * (1 - amount) + y * amount) for x, y in zip(a, b))
    return "#" + "".join(f"{value:02X}" for value in values)


def _make_theme(*, bg: str, sidebar: str, panel: str, panel_light: str,
                border: str, text: str, muted: str, accent: str, blue: str,
                error: str, success: str, user_bubble: str, assistant_bubble: str,
                hero: str | None = None, ink: str = "#06131D") -> dict[str, str]:
    """Build a complete coherent palette from a small set of design anchors."""
    blue_dark = _mix_color(blue, bg, 0.67)
    hero = hero or _mix_color(panel, blue, 0.20)
    accent_dark = _mix_color(panel, accent, 0.16)
    result = {
        "BG": bg, "SIDEBAR": sidebar, "PANEL": panel, "PANEL_LIGHT": panel_light,
        "BORDER": border, "TEXT": text, "MUTED": muted, "ACCENT": accent,
        "ACCENT_DARK": accent_dark, "BLUE": blue, "BLUE_DARK": blue_dark,
        "USER_BUBBLE": user_bubble, "ERROR": error, "SUCCESS": success, "INK": ink,
        "HERO": hero, "HERO_BORDER": _mix_color(hero, blue, .38),
        "CORE": _mix_color(sidebar, blue, .15), "CORE_BORDER": _mix_color(border, blue, .4),
        "DIVIDER": _mix_color(bg, border, .58), "CHAT_PANEL": _mix_color(bg, panel, .58),
        "CHAT_DIVIDER": _mix_color(panel, border, .55), "STATUS_PILL": _mix_color(panel, accent, .15),
        "QUICK_TILE": _mix_color(sidebar, panel, .55), "QUICK_TILE_BORDER": _mix_color(border, sidebar, .25),
        "QUICK_HOVER": _mix_color(sidebar, accent, .22), "TILE_BLUE": _mix_color(panel, blue, .34),
        "TILE_BLUE_FG": _mix_color(text, blue, .4), "TILE_TEAL": _mix_color(panel, accent, .2),
        "TILE_LAVENDER": _mix_color(panel, blue, .18), "TILE_CYAN": _mix_color(panel, accent, .14),
        "TILE_CYAN_FG": _mix_color(text, accent, .42), "COMPOSER": _mix_color(bg, panel, .72),
        "COMPOSER_BORDER": _mix_color(border, accent, .42), "SECTION_TEXT": _mix_color(muted, accent, .25),
        "SUBTLE": _mix_color(muted, bg, .16), "ASSISTANT_BUBBLE": assistant_bubble,
        "ASSISTANT_EDGE": _mix_color(border, accent, .38),
        "ASSISTANT_AVATAR": _mix_color(sidebar, accent, .34),
        "USER_AVATAR": _mix_color(blue, blue_dark, .25),
        "USER_EDGE": _mix_color(blue, border, .4), "USER_AVATAR_FG": _mix_color(text, blue, .3),
        "USER_TEXT": _mix_color(text, blue, .2), "DISABLED_TEXT": _mix_color(muted, bg, .35),
        "STATUS_GOOD_BG": _mix_color(panel, success, .16), "STATUS_BAD_BG": _mix_color(panel, error, .18),
        "ACCENT_HOVER": _mix_color(accent, text, .22), "PROCESSING_FG": _mix_color(muted, blue, .48),
        "HERO_MUTED": _mix_color(text, muted, .42), "SIDEBAR_BORDER": _mix_color(sidebar, border, .55),
        "SIDEBAR_ACTIVE": _mix_color(sidebar, accent, .18),
        "SIDEBAR_HOVER": _mix_color(sidebar, accent, .27), "SIDEBAR_ACTIVE_BORDER": _mix_color(border, accent, .52),
        "LOGO_INNER": _mix_color(sidebar, blue, .30), "SCROLLBAR": _mix_color(panel_light, bg, .35),
    }
    return result


THEMES: dict[str, dict[str, str]] = {
    "midnight": {
        "BG": "#071426", "SIDEBAR": "#091B31", "PANEL": "#0D223B",
        "PANEL_LIGHT": "#143451", "BORDER": "#1D4665", "TEXT": "#EAF7FF",
        "MUTED": "#8EADC4", "ACCENT": "#38E0D0", "ACCENT_DARK": "#103E4A",
        "BLUE": "#398BFF", "BLUE_DARK": "#123B68", "USER_BUBBLE": "#10375B",
        "ERROR": "#FF8797", "SUCCESS": "#55E0A2", "INK": "#06202C",
        "HERO": "#0C2947", "HERO_BORDER": "#1A5274", "CORE": "#0D2945",
        "CORE_BORDER": "#1B4D68", "DIVIDER": "#1A3A55", "CHAT_PANEL": "#0A1D32",
        "CHAT_DIVIDER": "#183A54", "STATUS_PILL": "#0C2C42", "QUICK_TILE": "#0D233A",
        "QUICK_TILE_BORDER": "#1A3F5B", "QUICK_HOVER": "#10334F", "TILE_BLUE": "#163C67",
        "TILE_BLUE_FG": "#69B6FF", "TILE_TEAL": "#103C4A", "TILE_LAVENDER": "#173A57",
        "TILE_CYAN": "#153D50", "TILE_CYAN_FG": "#64E6D9", "COMPOSER": "#0D2943",
        "COMPOSER_BORDER": "#24617D", "SECTION_TEXT": "#6589A7", "SUBTLE": "#6F93AC",
        "ASSISTANT_BUBBLE": "#0E2B43", "ASSISTANT_EDGE": "#17647B", "ASSISTANT_AVATAR": "#10485A",
        "USER_AVATAR": "#174A76", "USER_EDGE": "#2679B8", "USER_AVATAR_FG": "#8ACBFF",
        "USER_TEXT": "#B8E1FF", "DISABLED_TEXT": "#58717A", "STATUS_GOOD_BG": "#103D49",
        "STATUS_BAD_BG": "#412638", "ACCENT_HOVER": "#73F3E7", "PROCESSING_FG": "#8BC8F3",
        "HERO_MUTED": "#A9C7DC", "SIDEBAR_BORDER": "#12314D", "SIDEBAR_ACTIVE": "#103A58",
        "SIDEBAR_HOVER": "#164968", "SIDEBAR_ACTIVE_BORDER": "#1B5974", "LOGO_INNER": "#103E59",
        "SCROLLBAR": "#143A57",
    },
    "arctic": _make_theme(bg="#F1F6FB", sidebar="#E1EBF4", panel="#FFFFFF", panel_light="#E5EEF6",
        border="#C4D4E2", text="#172D42", muted="#587187", accent="#008F91", blue="#2878C7",
        error="#C3425C", success="#16845C", user_bubble="#DDEBFA", assistant_bubble="#EAF2F8",
        hero="#DDEDF8", ink="#10263A"),
    "emerald": _make_theme(bg="#071A18", sidebar="#0A2420", panel="#10312C", panel_light="#19443C",
        border="#286458", text="#E7FFF8", muted="#91B9AA", accent="#4BE0A8", blue="#37B8AA",
        error="#FF8295", success="#58E3A5", user_bubble="#123E39", assistant_bubble="#102A28",
        ink="#052019"),
    "violet": _make_theme(bg="#100D20", sidebar="#19132D", panel="#241C3D", panel_light="#33284F",
        border="#4C3B70", text="#F4EDFF", muted="#B3A4CC", accent="#C49AFF", blue="#7C8CFF",
        error="#FF8EAB", success="#66DDB5", user_bubble="#30234F", assistant_bubble="#211A37",
        ink="#1A1030"),
    "crimson": _make_theme(bg="#1B0D16", sidebar="#28121F", panel="#361B2A", panel_light="#492337",
        border="#6A344A", text="#FFF0F4", muted="#C7A0AE", accent="#FF789E", blue="#E47CBA",
        error="#FF9BAA", success="#72D7A9", user_bubble="#4A2035", assistant_bubble="#2D1725",
        ink="#300D20"),
    "amber": _make_theme(bg="#171309", sidebar="#241D0C", panel="#33280F", panel_light="#493817",
        border="#6B5120", text="#FFF7E5", muted="#C5B38A", accent="#FFC857", blue="#E5A63A",
        error="#FF8B83", success="#80D6A1", user_bubble="#493516", assistant_bubble="#2B220F",
        ink="#2B1B00"),
}

_GLOBAL_THEME_BINDINGS = {
    "BG": "BG", "SIDEBAR": "SIDEBAR", "PANEL": "PANEL", "PANEL_LIGHT": "PANEL_LIGHT",
    "BORDER": "BORDER", "TEXT": "TEXT", "MUTED": "MUTED", "ACCENT": "ACCENT",
    "ACCENT_DARK": "ACCENT_DARK", "BLUE": "BLUE", "BLUE_DARK": "BLUE_DARK",
    "USER_BUBBLE": "USER_BUBBLE", "ERROR": "ERROR", "SUCCESS": "SUCCESS",
}
_THEME_COLOR_OPTIONS = (
    "background", "foreground", "activebackground", "activeforeground", "highlightbackground",
    "highlightcolor", "selectbackground", "selectforeground", "insertbackground",
    "disabledforeground", "troughcolor",
)

SYSTEM_PROMPT = (
    "You are J.A.R.V.I.S., a capable, concise and polite local desktop assistant. "
    "Answer general questions clearly, accurately and in plain language. "
    "You can open supported apps and websites, search the web, check the date and time, "
    "take and read notes, paste text, open common folders, manage timers, and control Spotify playback, search and Spotify-only app volume. Spotify volume must never change Windows master volume or other apps. "
    "For typing requests, preserve the user's exact wording and pass the complete text in the text argument. "
    "For web searches, pass only the user's complete search phrase in the query argument; never pass tool metadata. "
    "Arithmetic and common time/timer commands are handled locally before you are called; do not call unrelated tools for them. "
    "When a tool is needed, choose the single most relevant tool and provide all required arguments. "
    "Do not invent tool results, claim actions succeeded unless the tool confirms it, or repeat a tool call that already failed. "
    "Ask one brief clarifying question if an action is ambiguous. "
    "Keep answers concise unless the user asks for more detail."
)


class JarvisApp:
    def __init__(self, root: tk.Tk) -> None:
        self.root = root
        self.events: queue.Queue[tuple[str, Any]] = queue.Queue()
        self.busy = False
        self.closing = False
        self._quick_rail_collapsed = False
        self.focus_mode = False
        self.last_user_message = ""
        self.history: list[dict[str, Any]] = [{"role": "system", "content": SYSTEM_PROMPT}]
        self.transcript: list[tuple[str, str]] = []
        self.conversation_id = uuid.uuid4().hex
        self.saved_conversations: list[dict[str, Any]] = []
        self._loading_conversation = False
        self.message_body_labels: list[tk.Label] = []
        self.workspace_window: tk.Toplevel | None = None
        self._notified_reminder_ids: set[str] = set()
        self._draft_save_job: str | None = None
        self._telemetry_refreshing = False
        self._rounded_surfaces: list[tuple[tk.Widget, tk.Canvas, int]] = []
        settings = assistant.load_settings()
        user_data = assistant.user_data_dir()
        self.character_store = companion.CharacterProfileStore(user_data / "character_profiles.json")
        self.setup_store = companion.SetupStore(user_data / "setup_wizard.json")
        self.job_manager = companion.JobManager(user_data / "agent_jobs.json")
        self.admin_auth = companion.AdminAuth(user_data / "admin_auth.json")
        self._cursor_companion_window: tk.Toplevel | None = None
        self._base_tk_scaling = float(self.root.tk.call("tk", "scaling"))

        self.root.title(f"{assistant.APP_NAME} — Desktop Assistant")
        try:
            self.root.iconbitmap(str(assistant.resource_path(Path("assets") / "jarvis.ico")))
        except (OSError, tk.TclError):
            pass
        self.root.geometry(settings.get("window_geometry", "1360x860"))
        self.root.minsize(1024, 640)
        self.root.configure(bg=BG)
        self.root.protocol("WM_DELETE_WINDOW", self.close)
        self.root.report_callback_exception = self._report_tk_exception

        self.voice_var = tk.BooleanVar(value=bool(settings.get("voice_enabled", True)))
        self.theme_name = settings.get("theme", "midnight")
        if self.theme_name not in THEMES:
            self.theme_name = "midnight"
        self._build_styles()
        self._build_layout()
        self.apply_theme(self.theme_name)
        assistant.set_voice_enabled(self.voice_var.get(), persist=False)
        assistant.ui_message_callback = self.queue_assistant_message

        self._restore_latest_conversation()
        self._restore_composer_draft()
        if not self.transcript:
            self.add_message(
                "assistant",
                "I'm online and ready. Ask me anything, or use one of the quick actions to get started.\n\n"
                "I can reason with Gemma, calculate using BIDMAS, search the web, open apps, "
                "manage your notes and reminders, and launch Workspace tools.",
            )
        self.root.after(100, self._drain_events)
        self.root.after(250, self._start_connection_check)
        self.root.after(4000, self._poll_reminders)
        self.root.after(900, self._refresh_system_telemetry)
        self.root.after(30_000, self._start_connection_check)
        self.input.focus_set()

    def _walk_widgets(self, parent: tk.Misc):
        """Yield a widget and all descendants, including child Toplevels."""
        yield parent
        try:
            children = parent.winfo_children()
        except tk.TclError:
            return
        for child in children:
            yield from self._walk_widgets(child)

    def _apply_theme_tree(self, parent: tk.Misc, palette: dict[str, str]) -> None:
        """Recolour existing Tk widgets while remembering each option's semantic role."""
        inverse_current = {value.lower(): role for role, value in palette.items()}
        for widget in self._walk_widgets(parent):
            try:
                role_cache = getattr(widget, "_jarvis_theme_roles", None)
                if role_cache is None:
                    role_cache = {}
                    setattr(widget, "_jarvis_theme_roles", role_cache)
                changes: dict[str, str] = {}
                supported = set(widget.keys())
                for option in _THEME_COLOR_OPTIONS:
                    if option not in supported:
                        continue
                    try:
                        current = str(widget.cget(option)).lower()
                    except tk.TclError:
                        continue
                    role = role_cache.get(option)
                    if role is None:
                        role = _BASE_COLOR_TO_ROLE.get(current)
                        if role is None:
                            role = inverse_current.get(current)
                        if role:
                            role_cache[option] = role
                    if role and role in palette:
                        changes[option] = palette[role]
                if changes:
                    widget.configure(**changes)
            except (tk.TclError, AttributeError):
                continue

    def apply_theme(self, theme_name: str, *, persist: bool = False) -> None:
        """Apply a palette immediately to all open windows; optionally persist it."""
        if theme_name not in THEMES:
            raise ValueError(f"Unknown theme: {theme_name}")
        self.theme_name = theme_name
        palette = THEMES[theme_name]
        if persist:
            assistant.save_settings(theme=theme_name)
        # Keep the legacy module constants in step so widgets created later use
        # the selected core colours rather than reverting to Midnight Blue.
        for constant, role in _GLOBAL_THEME_BINDINGS.items():
            globals()[constant] = palette[role]
        self._apply_theme_tree(self.root, palette)
        try:
            self.root.configure(bg=palette["BG"])
            style = ttk.Style(self.root)
            style.configure("Jarvis.TNotebook", background=palette["BG"], borderwidth=0)
            style.configure(
                "Jarvis.TNotebook.Tab", padding=(14, 9), background=palette["PANEL_LIGHT"],
                foreground=palette["TEXT"], borderwidth=0, font=("Segoe UI", 9, "bold"),
            )
            style.map(
                "Jarvis.TNotebook.Tab",
                background=[("selected", palette["PANEL"])],
                foreground=[("selected", palette["ACCENT"])],
            )
            style.configure(
                "Jarvis.TCombobox", fieldbackground=palette["PANEL_LIGHT"],
                background=palette["PANEL_LIGHT"], foreground=palette["TEXT"],
                arrowcolor=palette["ACCENT"], bordercolor=palette["BORDER"],
                lightcolor=palette["BORDER"], darkcolor=palette["BORDER"], padding=7,
            )
            style.map(
                "Jarvis.TCombobox",
                fieldbackground=[("readonly", palette["PANEL_LIGHT"])],
                foreground=[("readonly", palette["TEXT"])],
                selectbackground=[("readonly", palette["BLUE_DARK"])],
                selectforeground=[("readonly", palette["TEXT"])],
            )
            style.configure(
                "Jarvis.Vertical.TScrollbar", background=palette["PANEL_LIGHT"],
                troughcolor=palette["BG"], bordercolor=palette["BG"],
                arrowcolor=palette["MUTED"], relief="flat",
            )
        except tk.TclError:
            pass
        self._refresh_rounded_surfaces()
        self._paint_ambient_background()
        self._paint_gradient_strips()

    # ----------------------------- UI construction -----------------------------

    def _build_styles(self) -> None:
        style = ttk.Style(self.root)
        try:
            style.theme_use("clam")
        except tk.TclError:
            pass
        style.configure(
            "Jarvis.Vertical.TScrollbar",
            background=PANEL_LIGHT,
            troughcolor=BG,
            bordercolor=BG,
            arrowcolor=MUTED,
            relief="flat",
        )
        style.configure("Jarvis.TNotebook", background=BG, borderwidth=0)
        style.configure(
            "Jarvis.TNotebook.Tab", padding=(14, 9), background=PANEL_LIGHT,
            foreground=TEXT, borderwidth=0, font=("Segoe UI", 9, "bold"),
        )
        style.map(
            "Jarvis.TNotebook.Tab",
            background=[("selected", PANEL)],
            foreground=[("selected", ACCENT)],
        )
        style.configure(
            "Jarvis.TCombobox",
            fieldbackground=PANEL_LIGHT,
            background=PANEL_LIGHT,
            foreground=TEXT,
            arrowcolor=ACCENT,
            bordercolor=BORDER,
            lightcolor=BORDER,
            darkcolor=BORDER,
            padding=7,
        )
        style.map(
            "Jarvis.TCombobox",
            fieldbackground=[("readonly", PANEL_LIGHT)],
            foreground=[("readonly", TEXT)],
            selectbackground=[("readonly", BLUE_DARK)],
            selectforeground=[("readonly", TEXT)],
        )

    def _build_layout(self) -> None:
        """Build the three-panel glass-tech command interface from the supplied reference."""
        self.root.grid_rowconfigure(0, weight=1)
        self.root.grid_columnconfigure(0, weight=1)
        self.root.configure(bg="#030812")
        self._telemetry_open = True
        self.current_view = "command"
        self.nav_buttons: dict[str, tk.Button] = {}

        shell = tk.Frame(self.root, bg="#030812")
        shell.grid(row=0, column=0, sticky="nsew", padx=12, pady=12)
        self.ambient_canvas = tk.Canvas(
            shell, bg="#030812", highlightthickness=0, bd=0, takefocus=0,
        )
        self.ambient_canvas.place(relx=0, rely=0, relwidth=1, relheight=1)
        self.ambient_canvas.lower()
        self.ambient_canvas.bind("<Configure>", self._paint_ambient_background, add="+")
        shell.grid_rowconfigure(0, weight=1)
        shell.grid_columnconfigure(0, minsize=224, weight=0)
        shell.grid_columnconfigure(1, weight=1)
        shell.grid_columnconfigure(2, minsize=258, weight=0)
        self.body = shell

        # Left navigation rail: compact, clean surfaces with no bitmap textures.
        self.left_sidebar = tk.Frame(shell, bg="#071124", width=224,
                                     highlightthickness=1, highlightbackground="#18364F")
        self.left_sidebar.grid(row=0, column=0, sticky="nsew", padx=(0, 10))
        self.left_sidebar.grid_propagate(False)
        self.left_sidebar.grid_columnconfigure(0, weight=1)
        self.left_sidebar.grid_rowconfigure(1, weight=1)
        brand = tk.Frame(self.left_sidebar, bg="#071124")
        brand.grid(row=0, column=0, sticky="ew", padx=17, pady=(17, 20))
        brand_mark = tk.Canvas(brand, width=38, height=38, bg="#071124",
                               highlightthickness=0, bd=0)
        brand_mark.pack(side="left", padx=(0, 10))
        brand_mark.create_oval(3, 3, 35, 35, outline="#00D8FF", width=2)
        brand_mark.create_oval(10, 10, 28, 28, fill="#0B1933", outline="#38BDF8", width=1)
        brand_mark.create_oval(16, 16, 22, 22, fill="#E7FBFF", outline="")
        brand_words = tk.Frame(brand, bg="#071124")
        brand_words.pack(side="left", fill="x", expand=True)
        tk.Label(brand_words, text="J.A.R.V.I.S.", bg="#071124", fg="#F4FAFF",
                 font=("Segoe UI", 13, "bold")).pack(anchor="w")
        tk.Label(brand_words, text=f"DESKTOP INTELLIGENCE  ·  {assistant.APP_VERSION}",
                 bg="#071124", fg="#43C9DF", font=("Segoe UI", 6, "bold")).pack(anchor="w", pady=(2, 0))
        tk.Frame(self.left_sidebar, bg="#18364F", height=1).grid(row=0, column=0, sticky="ew", pady=(76, 0))

        nav_area = tk.Frame(self.left_sidebar, bg="#071124")
        nav_area.grid(row=1, column=0, sticky="nsew", padx=10, pady=(12, 8))
        nav_area.grid_columnconfigure(0, weight=1)

        def nav_section(label: str, pady: tuple[int, int] = (8, 6)) -> None:
            tk.Label(nav_area, text=label.upper(), bg="#071124", fg="#7796B0",
                     font=("Segoe UI", 7, "bold")).pack(anchor="w", padx=10, pady=pady)

        def nav_button(key: str, label: str, glyph: str) -> None:
            button = tk.Button(
                nav_area, text=f"{glyph}   {label}", anchor="w",
                command=lambda view=key: self._show_view(view),
                bg="#102B43" if key == "command" else "#071124",
                fg="#42D8EB" if key == "command" else "#B5C8D8",
                activebackground="#153651", activeforeground="#F4FAFF",
                relief="flat", bd=0, font=("Segoe UI", 9, "bold" if key == "command" else "normal"),
                padx=12, pady=10, cursor="hand2", highlightthickness=1,
                highlightbackground="#20506A" if key == "command" else "#071124",
            )
            button.pack(fill="x", pady=2)
            self.nav_buttons[key] = button

        nav_section("Core interfaces", (4, 7))
        nav_button("command", "Command Centre", "⌘")
        nav_button("voice", "Voice & Audio", "♫")
        nav_button("tasks", "Tasks & Automation", "◷")
        nav_button("knowledge", "Knowledge Base", "▤")
        nav_section("Infrastructure", (18, 7))
        nav_button("diagnostics", "System Diagnostics", "⌁")
        nav_button("settings", "Settings", "⚙")
        nav_button("admin", "Admin Area", "▣")

        profile = tk.Frame(self.left_sidebar, bg="#0B1D31",
                           highlightthickness=1, highlightbackground="#1B405A")
        self.profile_panel = profile
        profile.grid(row=2, column=0, sticky="ew", padx=12, pady=13)
        profile.grid_columnconfigure(1, weight=1)
        avatar = tk.Label(profile, text="J", bg="#123A55", fg="#75E7F3",
                          font=("Segoe UI", 11, "bold"), width=3, pady=7)
        avatar.grid(row=0, column=0, rowspan=2, padx=(9, 8), pady=8)
        tk.Label(profile, text="LOCAL PROFILE", bg="#0B1D31", fg="#EAF7FF",
                 font=("Segoe UI", 8, "bold")).grid(row=0, column=1, sticky="sw", pady=(9, 0))
        tk.Label(profile, text="Personal desktop session", bg="#0B1D31", fg="#86A5BC",
                 font=("Segoe UI", 7)).grid(row=1, column=1, sticky="nw", pady=(1, 9))

        # Centre workspace and top status header.
        self.center_shell = tk.Frame(shell, bg="#030812")
        self.center_shell.grid(row=0, column=1, sticky="nsew")
        self.center_shell.grid_rowconfigure(1, weight=1)
        self.center_shell.grid_columnconfigure(0, weight=1)

        header = tk.Frame(self.center_shell, bg="#071124",
                          highlightthickness=1, highlightbackground="#18364F")
        self.header_panel = header
        header.grid(row=0, column=0, sticky="ew", pady=(0, 10))
        header.grid_columnconfigure(0, weight=1)
        title_stack = tk.Frame(header, bg="#071124")
        title_stack.grid(row=0, column=0, sticky="w", padx=17, pady=12)
        self.header_title = tk.Label(title_stack, text="Command Centre", bg="#071124",
                                     fg="#F4FAFF", font=("Segoe UI", 12, "bold"))
        self.header_title.pack(anchor="w")
        self.header_subtitle = tk.Label(title_stack, text="Local intelligence and desktop controls",
                                        bg="#071124", fg="#88A5BC", font=("Segoe UI", 8))
        self.header_subtitle.pack(anchor="w", pady=(2, 0))
        controls = tk.Frame(header, bg="#071124")
        controls.grid(row=0, column=1, sticky="e", padx=12)
        self.connection_label = tk.Label(
            controls, text="◌  CHECKING OLLAMA", bg="#10263A", fg="#9DB6C9",
            font=("Segoe UI", 7, "bold"), padx=9, pady=7,
        )
        self.connection_label.pack(side="left", padx=(0, 8))
        self.header_clock = tk.Label(controls, text="--:--:--", bg="#071124", fg="#AFC7D8",
                                     font=("Consolas", 8))
        self.header_clock.pack(side="left", padx=(0, 8))
        self.voice_toggle = tk.Checkbutton(
            controls, text="Voice", variable=self.voice_var, command=self.toggle_voice,
            bg="#071124", fg="#D7E7F2", activebackground="#071124",
            activeforeground="#45DCEB", selectcolor="#10263A",
            font=("Segoe UI", 8, "bold"), bd=0, highlightthickness=0, cursor="hand2",
        )
        self.voice_toggle.pack(side="left", padx=(0, 5))
        self.focus_button = tk.Button(
            controls, text="Focus mode", command=self.toggle_focus_mode,
            bg="#102B43", fg="#D8EAF5", activebackground="#173D59",
            activeforeground="#45DCEB", relief="flat", bd=0,
            font=("Segoe UI", 8, "bold"), padx=10, pady=7, cursor="hand2",
        )
        self.focus_button.pack(side="left", padx=(0, 5))
        self.telemetry_toggle_button = tk.Button(
            controls, text="Telemetry", command=self.toggle_telemetry_panel,
            bg="#0C344A", fg="#43D8E8", activebackground="#154A63",
            activeforeground="#F4FAFF", relief="flat", bd=0,
            font=("Segoe UI", 8, "bold"), padx=10, pady=7, cursor="hand2",
        )
        self.telemetry_toggle_button.pack(side="left")
        self.header_gradient = tk.Canvas(
            header, height=3, bg="#071124", highlightthickness=0, bd=0, takefocus=0,
        )
        self.header_gradient.grid(row=1, column=0, columnspan=2, sticky="ew")
        self.header_gradient.bind("<Configure>", self._paint_gradient_strips, add="+")

        # Stage keeps the primary conversation mounted so history and draft state
        # remain intact while the secondary navigation pages are displayed.
        self.content_stage = tk.Frame(self.center_shell, bg="#030812")
        self.content_stage.grid(row=1, column=0, sticky="nsew")
        self.content_stage.grid_rowconfigure(0, weight=1)
        self.content_stage.grid_columnconfigure(0, weight=1)
        self.command_view = tk.Frame(self.content_stage, bg="#030812")
        self.command_view.grid(row=0, column=0, sticky="nsew")
        self.command_view.grid_rowconfigure(1, weight=1)
        self.command_view.grid_columnconfigure(0, weight=1)

        # Hero strip with a lightweight vector core, not a static textured image.
        self.hero_panel = tk.Frame(self.command_view, bg="#071124",
                                   highlightthickness=1, highlightbackground="#18364F")
        self.hero_panel.grid(row=0, column=0, sticky="ew", pady=(0, 9))
        self.hero_panel.grid_columnconfigure(1, weight=1)
        self.core_canvas = tk.Canvas(self.hero_panel, width=74, height=74,
                                     bg="#071124", highlightthickness=0, bd=0)
        self.core_canvas.grid(row=0, column=0, padx=(17, 13), pady=10)
        self.core_canvas.create_oval(6, 6, 68, 68, outline="#1A6782", width=1)
        self.core_canvas.create_arc(11, 11, 63, 63, start=25, extent=265,
                                    style="arc", outline="#00D8FF", width=2)
        self.core_canvas.create_oval(19, 19, 55, 55, outline="#2678A4", width=2)
        self.core_canvas.create_oval(28, 28, 46, 46, fill="#2ED7E8", outline="")
        self.core_canvas.create_oval(33, 33, 41, 41, fill="#F1FCFF", outline="")
        hero_text = tk.Frame(self.hero_panel, bg="#071124")
        hero_text.grid(row=0, column=1, sticky="ew", pady=12)
        self.core_status_label = tk.Label(hero_text, text="CORE STANDBY  ·  READY",
                                          bg="#071124", fg="#43D8E8",
                                          font=("Segoe UI", 8, "bold"))
        self.core_status_label.pack(anchor="w")
        tk.Label(hero_text, text="How may I assist you today?", bg="#071124",
                 fg="#F0F7FC", font=("Segoe UI", 11, "bold")).pack(anchor="w", pady=(4, 3))
        tk.Label(hero_text, text="Connected to your local J.A.R.V.I.S. assistant and Ollama model",
                 bg="#071124", fg="#91AFC3", font=("Segoe UI", 8)).pack(anchor="w")
        engine = tk.Frame(self.hero_panel, bg="#071124")
        engine.grid(row=0, column=2, sticky="e", padx=17)
        tk.Label(engine, text="LOCAL INFERENCE", bg="#071124", fg="#7E9DB5",
                 font=("Segoe UI", 7, "bold")).pack(anchor="e")
        self.hero_model_label = tk.Label(engine, text=assistant.get_model_name(),
                                         bg="#071124", fg="#56E2EC",
                                         font=("Segoe UI", 8, "bold"))
        self.hero_model_label.pack(anchor="e", pady=(4, 0))
        self.hero_context_label = tk.Label(engine, text=f"{assistant.get_num_ctx():,} context",
                                           bg="#071124", fg="#A2B9CA",
                                           font=("Segoe UI", 7))
        self.hero_context_label.pack(anchor="e", pady=(2, 0))
        self.hero_gradient = tk.Canvas(
            self.hero_panel, height=4, bg="#071124", highlightthickness=0, bd=0, takefocus=0,
        )
        self.hero_gradient.grid(row=1, column=0, columnspan=3, sticky="ew")
        self.hero_gradient.bind("<Configure>", self._paint_gradient_strips, add="+")

        # Chat panel: all messages continue to use the existing assistant pipeline.
        self.chat_card = tk.Frame(self.command_view, bg="#08192A",
                                  highlightthickness=1, highlightbackground="#19445E")
        self.chat_card.grid(row=1, column=0, sticky="nsew")
        self.chat_card.grid_rowconfigure(1, weight=1)
        self.chat_card.grid_columnconfigure(0, weight=1)
        chat_header = tk.Frame(self.chat_card, bg="#08192A")
        chat_header.grid(row=0, column=0, sticky="ew", padx=15, pady=(11, 8))
        chat_header.grid_columnconfigure(0, weight=1)
        title_block = tk.Frame(chat_header, bg="#08192A")
        title_block.grid(row=0, column=0, sticky="w")
        tk.Label(title_block, text="CONVERSATION", bg="#08192A", fg="#EAF7FF",
                 font=("Segoe UI", 9, "bold")).pack(anchor="w")
        self.message_count_label = tk.Label(title_block, text="0 messages", bg="#08192A",
                                            fg="#8EAFC4", font=("Segoe UI", 7))
        self.message_count_label.pack(anchor="w", pady=(1, 0))
        toolbar = tk.Frame(chat_header, bg="#08192A")
        toolbar.grid(row=0, column=1, sticky="e")
        self.chat_tools_menu = tk.Menu(self.root, tearoff=False, bg="#10283D", fg="#EAF7FF",
                                       activebackground="#16435B", activeforeground="#38E0D0")
        self.chat_tools_menu.add_command(label="Export conversation", command=self.export_chat)
        self.chat_tools_menu.add_command(label="New conversation", command=self.clear_chat)
        self.chat_tools_menu.add_command(label="Diagnostics", command=self.open_diagnostics)
        self.chat_tools_menu.add_command(label="Retry last request", command=self.retry_last_request)
        self.chat_tools_menu.add_command(label="Conversation history", command=self.open_conversation_history)
        self.compact_chat_buttons = [
            self._toolbar_button(toolbar, "Export", self.export_chat),
            self._toolbar_button(toolbar, "New", self.clear_chat, accent=True),
            self._toolbar_button(toolbar, "Diagnostics", self.open_diagnostics),
            self._toolbar_button(toolbar, "Retry", self.retry_last_request),
            self._toolbar_button(toolbar, "History", self.open_conversation_history),
        ]
        self.chat_tools_more_button = tk.Menubutton(
            toolbar, text="More  ⋯", menu=self.chat_tools_menu,
            bg="#08192A", fg="#43D8E8", activebackground="#102B40",
            activeforeground="#F4FAFF", relief="flat", bd=0,
            font=("Segoe UI", 7, "bold"), padx=8, pady=5, cursor="hand2",
            highlightthickness=0,
        )
        self.chat_tools_more_button.pack(side="left", padx=(0, 3))
        self.chat_tools_more_button.pack_forget()

        transcript_shell = tk.Frame(self.chat_card, bg="#08192A")
        transcript_shell.grid(row=1, column=0, sticky="nsew", padx=(12, 8), pady=(0, 8))
        transcript_shell.grid_rowconfigure(0, weight=1)
        transcript_shell.grid_columnconfigure(0, weight=1)
        self.chat_canvas = tk.Canvas(transcript_shell, bg="#08192A", bd=0,
                                     highlightthickness=0, relief="flat")
        scrollbar = ttk.Scrollbar(transcript_shell, orient="vertical",
                                  command=self.chat_canvas.yview,
                                  style="Jarvis.Vertical.TScrollbar")
        self.chat_canvas.configure(yscrollcommand=scrollbar.set)
        self.chat_canvas.grid(row=0, column=0, sticky="nsew")
        scrollbar.grid(row=0, column=1, sticky="ns", padx=(4, 0))
        self.message_frame = tk.Frame(self.chat_canvas, bg="#08192A")
        self.message_window = self.chat_canvas.create_window((0, 0), window=self.message_frame, anchor="nw")
        self.message_frame.bind("<Configure>", self._update_scroll_region)
        self.chat_canvas.bind("<Configure>", self._resize_message_frame)
        self.chat_canvas.bind_all("<MouseWheel>", self._on_mousewheel)

        composer_shell = tk.Frame(self.command_view, bg="#030812")
        composer_shell.grid(row=2, column=0, sticky="ew", pady=(8, 0))
        composer_shell.grid_columnconfigure(0, weight=1)
        self.quick_actions_panel = tk.Frame(composer_shell, bg="#030812")
        self.quick_actions_panel.pack(fill="x", pady=(0, 7))
        quick = self.quick_actions_panel
        self._quick_chip(quick, "∑  Calculator", lambda: self.use_quick_action("calculate 12 + 2"))
        self._quick_chip(quick, "⌕  Web search", lambda: self.use_quick_action("search the web for "))
        self._quick_chip(quick, "▤  Notes", self.open_notes_manager)
        self._quick_chip(quick, "◴  1-minute timer", lambda: self.use_quick_action("set a 1 minute timer"))
        self._quick_chip(quick, "◷  Time", lambda: self.use_quick_action("what time is it"))
        self._quick_chip(quick, "♫  Spotify", self.open_spotify_controls)
        composer = tk.Frame(composer_shell, bg="#0B1933",
                            highlightthickness=1, highlightbackground="#24566D")
        self.composer = composer
        composer.pack(fill="x")
        composer.grid_columnconfigure(0, weight=1)
        self.input = tk.Text(
            composer, height=2, wrap="word", undo=True,
            bg="#0B1933", fg="#EAF7FF", insertbackground="#00D8FF",
            selectbackground="#174A68", relief="flat", bd=0,
            font=("Segoe UI", 10), padx=14, pady=11, highlightthickness=0,
        )
        self.input.grid(row=0, column=0, sticky="ew", padx=(5, 0), pady=3)
        self.input.bind("<Return>", self._on_enter)
        self.input.bind("<KeyRelease>", self._resize_input)
        self.input.bind("<FocusIn>", self._remove_placeholder)
        self.tools_button = tk.Button(
            composer, text="Tools", command=self.open_workspace,
            bg="#102B43", fg="#C2D7E6", activebackground="#173D59",
            activeforeground="#42D8EB", relief="flat", bd=0,
            font=("Segoe UI", 8, "bold"), padx=10, pady=9, cursor="hand2",
        )
        self.tools_button.grid(row=0, column=1, padx=(3, 3), pady=5)
        self.voice_shortcut_button = tk.Button(
            composer, text="Voice", command=lambda: self.voice_var.set(not self.voice_var.get()) or self.toggle_voice(),
            bg="#102B43", fg="#C2D7E6", activebackground="#173D59",
            activeforeground="#42D8EB", relief="flat", bd=0,
            font=("Segoe UI", 8, "bold"), padx=10, pady=9, cursor="hand2",
        )
        self.voice_shortcut_button.grid(row=0, column=2, padx=3, pady=5)
        self.send_button = tk.Button(
            composer, text="Execute  ➤", command=self.send_message,
            bg="#2563EB", fg="#FFFFFF", activebackground="#00BBDD",
            activeforeground="#FFFFFF", relief="flat", bd=0,
            font=("Segoe UI", 9, "bold"), padx=15, pady=9, cursor="hand2",
        )
        self.send_button.grid(row=0, column=3, padx=(3, 7), pady=5)
        self.composer_gradient = tk.Canvas(
            composer, height=3, bg="#0B1933", highlightthickness=0, bd=0, takefocus=0,
        )
        self.composer_gradient.grid(row=1, column=0, columnspan=4, sticky="ew")
        self.composer_gradient.bind("<Configure>", self._paint_gradient_strips, add="+")
        self.status_label = tk.Label(
            composer_shell, text="ENTER TO SEND   ·   SHIFT + ENTER FOR A NEW LINE",
            bg="#030812", fg="#849FB5", font=("Segoe UI", 7, "bold"),
        )
        self.status_label.pack(anchor="w", pady=(6, 0))

        # Right telemetry rail shows only real readings and local app state.
        self.telemetry_panel = tk.Frame(shell, bg="#071124", width=258,
                                        highlightthickness=1, highlightbackground="#18364F")
        self.telemetry_panel.grid(row=0, column=2, sticky="nsew", padx=(10, 0))
        self.telemetry_panel.grid_propagate(False)
        self.telemetry_panel.grid_columnconfigure(0, weight=1)
        telemetry_head = tk.Frame(self.telemetry_panel, bg="#071124")
        telemetry_head.grid(row=0, column=0, sticky="ew", padx=14, pady=(17, 14))
        tk.Label(telemetry_head, text="SYSTEM TELEMETRY", bg="#071124", fg="#F0F8FC",
                 font=("Segoe UI", 8, "bold")).pack(side="left")
        self.telemetry_refresh_button = tk.Button(
            telemetry_head, text="↻",
            command=lambda: self._refresh_system_telemetry(schedule_next=False),
            bg="#102B43", fg="#42D8EB", activebackground="#173D59",
            activeforeground="#F4FAFF", relief="flat", bd=0,
            font=("Segoe UI", 9, "bold"), padx=7, pady=3, cursor="hand2",
        )
        self.telemetry_refresh_button.pack(side="right")
        tk.Frame(self.telemetry_panel, bg="#193C55", height=1).grid(row=1, column=0, sticky="ew", padx=14)
        telemetry_body = tk.Frame(self.telemetry_panel, bg="#071124")
        telemetry_body.grid(row=2, column=0, sticky="new", padx=12, pady=(10, 0))
        self.snapshot_cpu_value = self._snapshot_line(telemetry_body, "CPU USAGE", "Checking…", "#45D8E8")
        self.snapshot_memory_value = self._snapshot_line(telemetry_body, "MEMORY", "Checking…", "#EAF7FF")
        self.snapshot_disk_value = self._snapshot_line(telemetry_body, "SYSTEM DRIVE", "Checking…", "#C6D9E7")
        self.snapshot_timers_value = self._snapshot_line(
            telemetry_body, "ACTIVE TIMERS", str(assistant.get_active_timer_count()), "#45D8E8")
        self.snapshot_ollama_value = self._snapshot_line(telemetry_body, "OLLAMA", "Checking…", "#45D8E8")
        self.snapshot_updated_value = self._snapshot_line(telemetry_body, "UPDATED", "—", "#8FAFC3")
        tk.Frame(self.telemetry_panel, bg="#193C55", height=1).grid(row=3, column=0, sticky="ew", padx=14, pady=(13, 8))
        model_block = tk.Frame(self.telemetry_panel, bg="#0B1D31",
                               highlightthickness=1, highlightbackground="#1B405A")
        self.model_block = model_block
        model_block.grid(row=4, column=0, sticky="ew", padx=12, pady=(0, 8))
        tk.Label(model_block, text="LOCAL MODEL", bg="#0B1D31", fg="#7F9BB2",
                 font=("Segoe UI", 7, "bold")).pack(anchor="w", padx=10, pady=(9, 2))
        self.snapshot_model_value = tk.Label(
            model_block, text=assistant.get_model_name(), bg="#0B1D31", fg="#55DDE9",
            font=("Segoe UI", 9, "bold"), wraplength=220, justify="left",
        )
        self.snapshot_model_value.pack(anchor="w", padx=10)
        self.model_label = tk.Label(
            model_block, text=f"{assistant.get_num_ctx():,} context tokens",
            bg="#0B1D31", fg="#9EB7C8", font=("Segoe UI", 7),
        )
        self.model_label.pack(anchor="w", padx=10, pady=(3, 2))
        self.snapshot_context_value = self.model_label
        self.snapshot_voice_value = tk.Label(
            model_block, text="Voice output enabled" if self.voice_var.get() else "Voice output disabled",
            bg="#0B1D31", fg="#75DDA9" if self.voice_var.get() else "#8FAFC3",
            font=("Segoe UI", 7, "bold"),
        )
        self.snapshot_voice_value.pack(anchor="w", padx=10, pady=(3, 9))
        tk.Frame(self.telemetry_panel, bg="#193C55", height=1).grid(row=5, column=0, sticky="ew", padx=14, pady=(5, 8))
        module_title = tk.Label(self.telemetry_panel, text="LOCAL MODULES", bg="#071124",
                                fg="#8AA8BD", font=("Segoe UI", 7, "bold"))
        module_title.grid(row=6, column=0, sticky="w", padx=16, pady=(2, 4))
        modules = tk.Frame(self.telemetry_panel, bg="#071124")
        modules.grid(row=7, column=0, sticky="ew", padx=12)
        for label, detail in (
            ("Ollama runtime", "Local model connection"),
            ("Workspace tools", f"{len(workspace.FEATURE_CATALOG)} available"),
            ("Notes & reminders", "Stored on this PC"),
        ):
            line = tk.Frame(modules, bg="#071124")
            line.pack(fill="x", pady=4)
            tk.Label(line, text="●", bg="#071124", fg="#35D99A",
                     font=("Segoe UI", 7)).pack(side="left", padx=(1, 7))
            text_column = tk.Frame(line, bg="#071124")
            text_column.pack(side="left", fill="x", expand=True)
            tk.Label(text_column, text=label, bg="#071124", fg="#D7E7F2",
                     font=("Segoe UI", 8, "bold")).pack(anchor="w")
            tk.Label(text_column, text=detail, bg="#071124", fg="#7896AC",
                     font=("Segoe UI", 7)).pack(anchor="w")

        quick_links = tk.Frame(self.telemetry_panel, bg="#071124")
        quick_links.grid(row=8, column=0, sticky="ew", padx=12, pady=(14, 10))
        tk.Button(quick_links, text="Open Workspace", command=self.open_workspace,
                  bg="#102B43", fg="#D5E6F0", relief="flat", bd=0,
                  font=("Segoe UI", 8, "bold"), padx=9, pady=7).pack(fill="x", pady=3)
        tk.Button(quick_links, text="Manage Models", command=self.open_model_manager,
                  bg="#102B43", fg="#D5E6F0", relief="flat", bd=0,
                  font=("Segoe UI", 8, "bold"), padx=9, pady=7).pack(fill="x", pady=3)
        self.secondary_view = tk.Frame(self.content_stage, bg="#030812")
        self.secondary_view.grid(row=0, column=0, sticky="nsew")
        self.secondary_view.grid_remove()

        self._quick_rail_collapsed = False
        self.input.focus_set()
        self.root.bind("<Configure>", self._adapt_layout, add="+")
        self.root.bind("<Control-k>", lambda _event: self.open_command_palette())
        self.root.bind("<Control-K>", lambda _event: self.open_command_palette())
        self.root.bind("<Control-n>", lambda _event: self.clear_chat())
        self.root.bind("<Control-h>", lambda _event: self.open_conversation_history())
        self.root.bind("<Control-Shift-f>", lambda _event: self.toggle_focus_mode())
        self.root.bind("<Control-Shift-space>", lambda _event: self.toggle_cursor_companion())
        self.root.bind("<Escape>", lambda _event: self.toggle_focus_mode() if self.focus_mode else None)

        # Round main containers and visible controls to match the supplied HTML.
        for surface, radius in (
            (self.left_sidebar, 16), (self.header_panel, 14), (self.hero_panel, 16),
            (self.chat_card, 16), (self.composer, 14), (self.telemetry_panel, 16),
            (self.profile_panel, 12), (self.model_block, 12),
        ):
            self._add_rounded_surface(surface, radius)
        rounded_controls = [
            *self.nav_buttons.values(), *self.compact_chat_buttons,
            self.chat_tools_more_button, self.focus_button, self.telemetry_toggle_button,
            self.telemetry_refresh_button, self.tools_button, self.voice_shortcut_button,
            self.send_button, *self.quick_actions_panel.winfo_children(),
        ]
        for control in rounded_controls:
            self._add_rounded_surface(control, 9)
        self._paint_ambient_background()
        self._paint_gradient_strips()

        def update_clock() -> None:
            try:
                if not self.root.winfo_exists():
                    return
                self.header_clock.configure(
                    text=datetime.datetime.now().astimezone().strftime("%H:%M:%S %Z")
                )
                self.root.after(1000, update_clock)
            except tk.TclError:
                return
        update_clock()

        def maybe_launch_setup() -> None:
            try:
                if not self.closing and self.root.winfo_exists() and not self.setup_store.completed():
                    self.open_smart_setup_wizard()
            except tk.TclError:
                return
        self.root.after(900, maybe_launch_setup)

    def _show_view(self, view_name: str) -> None:
        """Switch navigation pages without discarding the live conversation."""
        if view_name == "admin":
            self.open_admin_area()
            self._show_view("command")
            return
        titles = {
            "command": ("Command Centre", "Local intelligence and desktop controls"),
            "voice": ("Voice & Audio", "Voice response preference and audio configuration"),
            "tasks": ("Tasks & Automation", "Timers and reminders stored on this PC"),
            "knowledge": ("Knowledge Base", "Your local notes, workspace tools and conversations"),
            "diagnostics": ("System Diagnostics", "Live Windows telemetry and runtime status"),
            "settings": ("Settings", "Appearance, Ollama model and timer preferences"),
        }
        if view_name not in titles:
            view_name = "command"
        self.current_view = view_name
        title, subtitle = titles[view_name]
        self.header_title.configure(text=title)
        self.header_subtitle.configure(text=subtitle)
        for key, button in self.nav_buttons.items():
            selected = key == view_name
            button.configure(
                bg="#102B43" if selected else "#071124",
                fg="#42D8EB" if selected else "#B5C8D8",
                highlightbackground="#20506A" if selected else "#071124",
                font=("Segoe UI", 9, "bold" if selected else "normal"),
            )
        if view_name == "command":
            self.secondary_view.grid_remove()
            self.command_view.grid()
            self.input.focus_set()
            return
        self.command_view.grid_remove()
        self.secondary_view.grid()
        self._render_secondary_view(view_name)

    def _render_secondary_view(self, view_name: str) -> None:
        """Render honest, actionable secondary pages using existing local app data."""
        for child in self.secondary_view.winfo_children():
            child.destroy()
        canvas = tk.Canvas(self.secondary_view, bg="#030812", highlightthickness=0, bd=0)
        scrollbar = ttk.Scrollbar(self.secondary_view, orient="vertical", command=canvas.yview,
                                  style="Jarvis.Vertical.TScrollbar")
        inner = tk.Frame(canvas, bg="#030812")
        window_id = canvas.create_window((0, 0), window=inner, anchor="nw")
        inner.bind("<Configure>", lambda _event: canvas.configure(scrollregion=canvas.bbox("all")))
        canvas.bind("<Configure>", lambda event: canvas.itemconfigure(window_id, width=event.width))
        canvas.configure(yscrollcommand=scrollbar.set)
        canvas.pack(side="left", fill="both", expand=True)
        scrollbar.pack(side="right", fill="y")
        page = tk.Frame(inner, bg="#030812")
        page.pack(fill="both", expand=True, padx=22, pady=22)

        def heading(title: str, description: str) -> None:
            tk.Label(page, text=title, bg="#030812", fg="#F2F8FC",
                     font=("Segoe UI", 18, "bold")).pack(anchor="w")
            tk.Label(page, text=description, bg="#030812", fg="#8EAFC4",
                     font=("Segoe UI", 9), wraplength=720, justify="left").pack(anchor="w", pady=(5, 18))

        def card(title: str, description: str) -> tk.Frame:
            frame = tk.Frame(page, bg="#0B1933", highlightthickness=1,
                             highlightbackground="#1B405A", padx=16, pady=14)
            frame.pack(fill="x", pady=(0, 12))
            self._add_rounded_surface(frame, 14)
            tk.Label(frame, text=title, bg="#0B1933", fg="#F1F8FC",
                     font=("Segoe UI", 10, "bold")).pack(anchor="w")
            tk.Label(frame, text=description, bg="#0B1933", fg="#A1B8C9",
                     font=("Segoe UI", 8), wraplength=680, justify="left").pack(anchor="w", pady=(5, 0))
            return frame

        def action(parent: tk.Widget, label: str, command, accent: bool = False) -> None:
            tk.Button(
                parent, text=label, command=command,
                bg="#2563EB" if accent else "#102B43",
                fg="#FFFFFF" if accent else "#D9E8F2",
                activebackground="#00BBDD", activeforeground="#FFFFFF",
                relief="flat", bd=0, font=("Segoe UI", 8, "bold"),
                padx=12, pady=8, cursor="hand2",
            ).pack(side="left", padx=(0, 8), pady=(10, 0))

        if view_name == "voice":
            heading("Voice & Audio", "Choose a character style and one of the speech voices installed on this PC. Speech stays local; no cloud voice service is required.")
            panel = card("Voice responses", "When enabled, J.A.R.V.I.S. can speak its replies using the selected Windows text-to-speech voice.")
            row = tk.Frame(panel, bg="#0B1933")
            row.pack(fill="x", pady=(10, 0))
            tk.Checkbutton(
                row, text="Enable spoken responses", variable=self.voice_var,
                command=self.toggle_voice, bg="#0B1933", fg="#EAF7FF",
                activebackground="#0B1933", activeforeground="#42D8EB",
                selectcolor="#102B43", font=("Segoe UI", 9), bd=0,
            ).pack(side="left")

            character_names = [item["name"] for item in self.character_store.list_profiles()]
            character_var = tk.StringVar(value=self.character_store.active_name())
            tk.Label(panel, text="CHARACTER PROFILE", bg="#0B1933", fg="#8EAFC4",
                     font=("Segoe UI", 8, "bold")).pack(anchor="w", pady=(12, 3))
            character_combo = ttk.Combobox(
                panel, textvariable=character_var, values=character_names,
                state="readonly", style="Jarvis.TCombobox",
            )
            character_combo.pack(fill="x", pady=(0, 5))

            def save_character(_event=None) -> None:
                try:
                    self.character_store.set_active(character_var.get())
                    self.status_label.configure(text=f"Character profile: {character_var.get()}", fg=SUCCESS)
                except (ValueError, OSError) as error:
                    messagebox.showerror("Profile not saved", str(error), parent=self.root)

            character_combo.bind("<<ComboboxSelected>>", save_character)
            profile_actions = tk.Frame(panel, bg="#0B1933")
            profile_actions.pack(fill="x")
            action(profile_actions, "Create custom character", self.open_character_profile_creator)
            action(profile_actions, "Refresh profile list", lambda: self._show_view("voice"))

            voice_var = tk.StringVar(value="Windows default")
            voice_choices: dict[str, str] = {"Windows default": ""}
            current_voice = getattr(assistant, "speech_voice_id", "")
            current_rate = getattr(assistant, "speech_rate", 205)
            tk.Label(panel, text="LOCAL WINDOWS VOICE", bg="#0B1933", fg="#8EAFC4",
                     font=("Segoe UI", 8, "bold")).pack(anchor="w", pady=(14, 3))
            voice_combo = ttk.Combobox(panel, textvariable=voice_var, values=("Windows default",),
                                       state="readonly", style="Jarvis.TCombobox")
            voice_combo.pack(fill="x", pady=(0, 6))
            if current_voice:
                voice_var.set(current_voice)

            rate_var = tk.IntVar(value=current_rate)
            tk.Label(panel, text="SPEECH RATE", bg="#0B1933", fg="#8EAFC4",
                     font=("Segoe UI", 8, "bold")).pack(anchor="w", pady=(7, 2))
            tk.Scale(panel, from_=100, to=260, orient="horizontal", variable=rate_var,
                     bg="#0B1933", fg="#EAF7FF", troughcolor="#102B43",
                     highlightthickness=0, activebackground="#42D8EB").pack(fill="x")

            def load_voice_list() -> None:
                voice_combo.configure(state="disabled")
                voice_combo.set("Loading installed voices…")
                def worker() -> None:
                    voices = assistant.list_speech_voices()
                    def apply() -> None:
                        if not voice_combo.winfo_exists():
                            return
                        voice_choices.clear()
                        voice_choices["Windows default"] = ""
                        for item in voices:
                            label = str(item.get("name") or item.get("id") or "Windows voice")[:120]
                            if label in voice_choices:
                                label = f"{label} ({len(voice_choices)})"
                            voice_choices[label] = str(item.get("id", ""))
                        voice_combo.configure(values=tuple(voice_choices), state="readonly")
                        selected = next((label for label, value in voice_choices.items() if value == current_voice), "Windows default")
                        voice_var.set(selected)
                    try:
                        self.root.after(0, apply)
                    except tk.TclError:
                        return
                threading.Thread(target=worker, name="JARVIS-Voice-Discovery", daemon=True).start()

            def save_voice() -> None:
                try:
                    assistant.set_speech_preferences(voice_choices.get(voice_var.get(), ""), int(rate_var.get()))
                    self.status_label.configure(text="Local speech preferences saved.", fg=SUCCESS)
                except (ValueError, OSError) as error:
                    messagebox.showerror("Voice settings", str(error), parent=self.root)

            voice_actions = tk.Frame(panel, bg="#0B1933")
            voice_actions.pack(fill="x")
            action(voice_actions, "Find installed voices", load_voice_list, True)
            action(voice_actions, "Save voice settings", save_voice)
            action(voice_actions, "Test voice", lambda: assistant.speak("Voice Studio test. J.A.R.V.I.S. is ready."))
            action(panel, "Open voice and timer settings", self.open_settings, True)
        elif view_name == "tasks":
            heading("Tasks & Automation", "A live view of timers and reminders created in J.A.R.V.I.S. No fictional background jobs are shown here.")
            active_timers = assistant.get_active_timer_count()
            try:
                reminders = workspace.ReminderManager().list()
            except Exception as error:
                assistant.log_error("Could not list reminders for the Tasks page.", error)
                reminders = []
            pending = [item for item in reminders if isinstance(item, dict) and not item.get("dismissed")]
            panel = card("Active timers", f"{active_timers} timer(s) currently running in the J.A.R.V.I.S. timer service.")
            action(panel, "Create a timer", lambda: self.use_quick_action("set a 1 minute timer"), True)
            panel = card("Pending reminders", f"{len(pending)} reminder(s) are currently pending.")
            for item in pending[:6]:
                title = str(item.get("title", "Reminder"))
                due = str(item.get("due", "Time not set")).replace("T", " ")[:16]
                tk.Label(panel, text=f"•  {title}   ·   {due}", bg="#0B1933", fg="#BFD2DF",
                         font=("Segoe UI", 8), anchor="w", wraplength=680).pack(anchor="w", pady=(7, 0))
            action(panel, "Manage reminders", self.open_reminders_manager, True)
            panel = card("Agent Job Centre", "Queue local work, track progress, attach results and require your approval before closing a job.")
            action(panel, "Open Job Centre", self.open_job_centre, True)
            panel = card("Mood-based Spotify", "Choose a mood and J.A.R.V.I.S. will open a matching search in your existing Spotify app.")
            action(panel, "Choose a music mood", self.open_mood_music, True)
        elif view_name == "knowledge":
            heading("Knowledge Base", "Your local reference points: user-approved long-term memory, Quick Notes, saved conversations and Workspace tools.")
            try:
                notes = workspace.SnippetManager().list()
            except Exception as error:
                assistant.log_error("Could not list Quick Notes for the Knowledge page.", error)
                notes = []
            try:
                memories = memory_store.MemoryVault(assistant.user_data_dir() / "memory_vault.json").list()
            except Exception as error:
                assistant.log_error("Could not list Memory Vault entries for the Knowledge page.", error)
                memories = []
            panel = card("Memory Vault", f"{len(memories)} saved memory item(s) · {sum(1 for item in memories if item.get('pinned'))} pinned. Relevant memories can be used in future conversations.")
            action(panel, "Manage Memory Vault", self.open_memory_vault, True)
            panel = card("Quick Notes", f"{len(notes)} note(s) stored locally on this PC.")
            for item in notes[:5]:
                name = str(item.get("name", "Untitled note")) if isinstance(item, dict) else str(item)
                tk.Label(panel, text=f"•  {name}", bg="#0B1933", fg="#BFD2DF",
                         font=("Segoe UI", 8)).pack(anchor="w", pady=(6, 0))
            action(panel, "Open Quick Notes", self.open_notes_manager, True)
            panel = card("Workspace tools", f"{len(workspace.FEATURE_CATALOG)} available local tools and actions, searchable by name or category.")
            action(panel, "Explore Workspace", self.open_workspace, True)
            panel = card("Conversation history", f"{len(self.saved_conversations)} saved conversation(s) available.")
            action(panel, "Browse history", self.open_conversation_history, True)
            panel = card("Cursor Companion", "Open a small floating prompt bar with a keyboard shortcut. It can stay above other windows.")
            action(panel, "Open floating companion", self.toggle_cursor_companion, True)
            panel = card("Visual Explain", "Select a screen region manually and ask a vision-capable local Ollama model to explain it. Nothing is captured in the background.")
            action(panel, "Select screen region", self.open_visual_explain, True)
            panel = card("On-screen Helper", "Get local step-by-step guidance. It can resize or scale the J.A.R.V.I.S. window; it will not click controls in other apps.")
            action(panel, "Open On-screen Helper", self.open_on_screen_helper, True)
            panel = card("Contextual Reply Writer", "Draft a reply from text you choose, review it, then copy it yourself.")
            action(panel, "Open Reply Writer", self.open_reply_writer, True)
        elif view_name == "diagnostics":
            heading("System Diagnostics", "Live readings from Windows and the current local runtime. Unsupported GPU or neural metrics are intentionally omitted.")
            values = getattr(self, "system_telemetry", {})
            for label, key in (("CPU usage", "cpu"), ("Memory usage", "memory"), ("System drive", "disk")):
                card(label, str(values.get(key, "Checking…")))
            card("Ollama connection", self.connection_label.cget("text"))
            card("Selected model", f"{assistant.get_model_name()}  ·  {assistant.get_num_ctx():,} context tokens")
            card("Active timers", f"{assistant.get_active_timer_count()} timer(s)")
            card("Application", f"J.A.R.V.I.S. {assistant.APP_VERSION}  ·  {platform.platform()}")
            actions = tk.Frame(page, bg="#030812")
            actions.pack(anchor="w")
            action(actions, "Refresh telemetry", lambda: self._refresh_system_telemetry(schedule_next=False), True)
            action(actions, "Open full diagnostics", self.open_diagnostics)
        elif view_name == "settings":
            heading("Settings", "Open the existing preferences panel to change themes, Ollama model, context size and timer sounds.")
            panel = card("Appearance", f"Current theme: {THEME_NAMES.get(self.theme_name, self.theme_name)}")
            panel = card("AI model", f"{assistant.get_model_name()}  ·  {assistant.get_num_ctx():,} context tokens")
            panel = card("Timer & sound", "Choose built-in alarms or import your own WAV / MP3 sound in the timer settings.")
            action(panel, "Open preferences", self.open_settings, True)
            action(panel, "Launch Smart Setup Wizard", self.open_smart_setup_wizard, True)

        self._apply_theme_tree(self.secondary_view, THEMES[self.theme_name])

    def toggle_telemetry_panel(self) -> None:
        """Show or hide the right-hand live system panel."""
        self._telemetry_open = not getattr(self, "_telemetry_open", True)
        if self._telemetry_open:
            self.telemetry_panel.grid()
            self.center_shell.grid_columnconfigure(0, weight=1)
            self.body.grid_columnconfigure(2, minsize=258)
            self.telemetry_toggle_button.configure(text="Hide telemetry")
        else:
            self.telemetry_panel.grid_remove()
            self.body.grid_columnconfigure(2, minsize=0)
            self.telemetry_toggle_button.configure(text="Telemetry")
        self._adapt_layout()

    @staticmethod
    def _toolbar_button(parent: tk.Widget, text: str, command, accent: bool = False) -> tk.Button:
        """Create a compact, theme-consistent action in the conversation toolbar."""
        button = tk.Button(
            parent, text=text, command=command,
            bg="#0C344A" if accent else "#10283D",
            fg="#43D8E8" if accent else "#B8D6E8",
            activebackground="#16435B", activeforeground="#F4FAFF",
            relief="flat", bd=0,
            font=("Segoe UI", 7, "bold" if accent else "normal"),
            padx=8, pady=5, cursor="hand2",
            highlightthickness=1, highlightbackground="#19445E",
            highlightcolor="#00BBDD",
        )
        button.pack(side="left", padx=(0, 3))
        return button

    def _add_rounded_surface(self, widget: tk.Widget, radius: int = 12) -> None:
        """Mask square frame corners with parent-coloured quarter-circle cut-outs."""
        try:
            surface_colour = str(widget.cget("bg"))
            outside_colour = str(widget.master.cget("bg"))
            border_colour = (
                str(widget.cget("highlightbackground"))
                if int(widget.cget("highlightthickness")) > 0
                else surface_colour
            )
        except (tk.TclError, ValueError, TypeError):
            return
        radius = max(6, min(18, int(radius)))
        corners = (
            ((0, 0, radius * 2, radius * 2), {"x": 0, "y": 0}),
            ((-radius, 0, radius, radius * 2), {"relx": 1.0, "x": -radius, "y": 0}),
            ((0, -radius, radius * 2, radius), {"x": 0, "rely": 1.0, "y": -radius}),
            ((-radius, -radius, radius, radius), {"relx": 1.0, "x": -radius, "rely": 1.0, "y": -radius}),
        )
        for oval_coords, placement in corners:
            mask = tk.Canvas(
                widget, width=radius, height=radius, bg=outside_colour,
                highlightthickness=0, bd=0, takefocus=0,
            )
            oval = mask.create_oval(
                *oval_coords, fill=surface_colour, outline=border_colour, width=1,
            )
            mask.place(width=radius, height=radius, **placement)
            mask.lift()
            self._rounded_surfaces.append((widget, mask, oval))

    def _refresh_rounded_surfaces(self) -> None:
        """Keep the rounded-corner masks aligned when a user changes app theme."""
        for widget, mask, oval in getattr(self, "_rounded_surfaces", []):
            try:
                outside_colour = str(widget.master.cget("bg"))
                surface_colour = str(widget.cget("bg"))
                border_colour = (
                    str(widget.cget("highlightbackground"))
                    if int(widget.cget("highlightthickness")) > 0
                    else surface_colour
                )
                mask.configure(bg=outside_colour)
                mask.itemconfigure(oval, fill=surface_colour, outline=border_colour)
                mask.lift()
            except tk.TclError:
                continue

    def _paint_ambient_background(self, event=None) -> None:
        """Draw the reference's restrained blue/cyan ambient glow and 36px grid."""
        canvas = event.widget if event is not None else getattr(self, "ambient_canvas", None)
        if canvas is None:
            return
        try:
            width = max(1, canvas.winfo_width())
            height = max(1, canvas.winfo_height())
            base = THEMES.get(getattr(self, "theme_name", "midnight"), THEMES["midnight"])["BG"]
            canvas.delete("jarvis-ambient")
            # Layer very subtle opaque blends; Tk has no per-widget alpha/blur.
            glows = (
                (width * 0.08, height * 0.04, min(width, height) * 0.46, "#2563EB"),
                (width * 0.52, height * 0.34, min(width, height) * 0.48, "#00D8FF"),
                (width * 0.96, height * 0.98, min(width, height) * 0.44, "#4F46E5"),
            )
            for cx, cy, radius, tint in glows:
                for step in range(11):
                    blend = 0.012 + (step / 10) * 0.105
                    r = radius * (1.0 - step * 0.075)
                    colour = _mix_color(base, tint, blend)
                    canvas.create_oval(
                        cx - r, cy - r, cx + r, cy + r,
                        fill=colour, outline="", tags=("jarvis-ambient",),
                    )
            grid_colour = _mix_color(base, "#38BDF8", 0.075)
            grid_size = 36
            for x in range(0, width + 1, grid_size):
                canvas.create_line(x, 0, x, height, fill=grid_colour,
                                   width=1, tags=("jarvis-ambient",))
            for y in range(0, height + 1, grid_size):
                canvas.create_line(0, y, width, y, fill=grid_colour,
                                   width=1, tags=("jarvis-ambient",))
            canvas.lower()
        except tk.TclError:
            return

    def _paint_gradient_strips(self, event=None) -> None:
        """Paint the exact electric-blue → cyan → sky-blue accents from the HTML reference."""
        if event is not None:
            canvases = [event.widget]
        else:
            canvases = [
                getattr(self, "header_gradient", None),
                getattr(self, "hero_gradient", None),
                getattr(self, "composer_gradient", None),
            ]
        first, middle, last = "#2563EB", "#00D8FF", "#38BDF8"
        for canvas in canvases:
            if canvas is None:
                continue
            try:
                if not canvas.winfo_exists():
                    continue
                width = max(1, canvas.winfo_width())
                height = max(2, canvas.winfo_height())
                segments = max(16, min(120, width // 6))
                canvas.delete("jarvis-gradient")
                for index in range(segments):
                    position = index / max(1, segments - 1)
                    colour = (
                        _mix_color(first, middle, position * 2)
                        if position <= 0.5
                        else _mix_color(middle, last, (position - 0.5) * 2)
                    )
                    x1 = round(width * index / segments)
                    x2 = round(width * (index + 1) / segments) + 1
                    canvas.create_rectangle(
                        x1, 0, x2, height, fill=colour, outline="",
                        tags=("jarvis-gradient",),
                    )
            except tk.TclError:
                continue

    @staticmethod
    def _topnav_button(parent: tk.Widget, text: str, command, active: bool = False) -> tk.Button:
        button = tk.Button(parent, text=text, command=command,
            bg="#10283D" if active else "#071525", fg=ACCENT if active else MUTED,
            activebackground="#173B54", activeforeground=TEXT,
            relief="flat", bd=0, font=("Segoe UI", 8, "bold" if active else "normal"),
            padx=9, pady=9, cursor="hand2", highlightthickness=0)
        button.pack(side="left", padx=(0, 2))
        return button

    @staticmethod
    def _quick_chip(parent: tk.Widget, text: str, command) -> tk.Button:
        button = tk.Button(parent, text=text, command=command,
            bg="#0D263A", fg="#B8D6E8", activebackground="#16435B",
            activeforeground=ACCENT, relief="flat", bd=0,
            font=("Segoe UI", 8), padx=10, pady=7, cursor="hand2",
            highlightthickness=0)
        button.pack(side="left", padx=(0, 5))
        return button

    @staticmethod
    def _stat_pair(parent: tk.Widget, label: str, value: str,
                   value_colour: str = TEXT) -> tk.Label:
        block = tk.Frame(parent, bg="#08192A")
        block.pack(side="left", padx=(0, 8))
        tk.Label(block, text=label, bg="#08192A", fg=MUTED,
                 font=("Segoe UI", 6, "bold")).pack(anchor="w")
        result = tk.Label(block, text=value, bg="#08192A", fg=value_colour,
                          font=("Segoe UI", 7, "bold"))
        result.pack(anchor="w", pady=(1, 0))
        return result

    def _adapt_layout(self, event: tk.Event | None = None) -> None:
        """Collapse the telemetry rail on narrow windows and retain readable chat controls."""
        if event is not None and event.widget is not self.root:
            return
        if not hasattr(self, "chat_tools_more_button") or not hasattr(self, "compact_chat_buttons"):
            return
        try:
            width = self.root.winfo_width()
            if hasattr(self, "telemetry_panel"):
                if width < 1120:
                    self.telemetry_panel.grid_remove()
                    self.body.grid_columnconfigure(2, minsize=0)
                elif getattr(self, "_telemetry_open", True):
                    self.telemetry_panel.grid()
                    self.body.grid_columnconfigure(2, minsize=258)
            if getattr(self, "focus_mode", False):
                self.hero_panel.grid_remove()
                self.quick_actions_panel.pack_forget()
                for button in self.compact_chat_buttons:
                    button.pack_forget()
                if not self.chat_tools_more_button.winfo_manager():
                    self.chat_tools_more_button.pack(side="left", padx=(0, 3))
            else:
                self.hero_panel.grid()
                if not self.quick_actions_panel.winfo_manager():
                    self.composer.pack_forget()
                    self.quick_actions_panel.pack(fill="x", pady=(0, 7))
                    self.composer.pack(fill="x")
                compact_toolbar = width < 1180
                if compact_toolbar:
                    for button in self.compact_chat_buttons:
                        button.pack_forget()
                    if not self.chat_tools_more_button.winfo_manager():
                        self.chat_tools_more_button.pack(side="left", padx=(0, 3))
                else:
                    self.chat_tools_more_button.pack_forget()
                    for button in self.compact_chat_buttons:
                        if not button.winfo_manager():
                            button.pack(side="left", padx=(0, 3))
        except (tk.TclError, IndexError):
            return

    def toggle_focus_mode(self) -> None:
        """Give the conversation more room by hiding the hero and quick actions."""
        self.focus_mode = not self.focus_mode
        try:
            self.focus_button.configure(
                text="Exit focus" if self.focus_mode else "Focus mode",
                fg=ACCENT if self.focus_mode else TEXT,
            )
            self._adapt_layout()
        except tk.TclError:
            self.focus_mode = False

    def open_spotify_controls(self) -> None:
        """Open a compact Spotify remote using the app's current theme."""
        window = tk.Toplevel(self.root)
        window.title("J.A.R.V.I.S. — Spotify Controls")
        window.geometry("520x570")
        window.minsize(460, 500)
        window.configure(bg=BG)
        window.transient(self.root)

        outer = tk.Frame(window, bg=BG, padx=24, pady=22)
        outer.pack(fill="both", expand=True)
        tk.Label(outer, text="SPOTIFY  /  MEDIA", bg=BG, fg=ACCENT,
                 font=("Segoe UI", 8, "bold")).pack(anchor="w")
        tk.Label(outer, text="Music controls", bg=BG, fg=TEXT,
                 font=("Segoe UI", 21, "bold")).pack(anchor="w", pady=(2, 3))
        tk.Label(outer, text="Control Spotify without leaving J.A.R.V.I.S.", bg=BG, fg=MUTED,
                 font=("Segoe UI", 9)).pack(anchor="w", pady=(0, 18))

        status = tk.Label(outer, text="Ready. Open Spotify or control its current playback.",
                          bg=PANEL, fg=MUTED, font=("Segoe UI", 9), wraplength=410,
                          justify="left", padx=12, pady=11)
        status.pack(fill="x", pady=(0, 16))

        controls = tk.Frame(outer, bg=BG)
        controls.pack(fill="x")
        actions = (("Open Spotify", "open"), ("Previous", "previous"),
                   ("Play / Pause", "play_pause"), ("Next track", "next"))
        for index, (label, action) in enumerate(actions):
            button = tk.Button(
                controls, text=label,
                command=lambda chosen=action: self._spotify_panel_action(chosen, "", status),
                bg=ACCENT_DARK if action == "play_pause" else PANEL_LIGHT,
                fg=ACCENT if action == "play_pause" else TEXT,
                activebackground=PANEL, activeforeground=ACCENT,
                font=("Segoe UI", 9, "bold"), relief="flat", bd=0,
                padx=10, pady=11, cursor="hand2",
            )
            button.grid(row=index // 2, column=index % 2, sticky="ew", padx=4, pady=4)
        controls.grid_columnconfigure(0, weight=1)
        controls.grid_columnconfigure(1, weight=1)

        # Spotify-only volume uses the Windows audio session for Spotify.exe.
        # It does not touch the Windows master volume or other applications.
        tk.Label(outer, text="SPOTIFY APP VOLUME", bg=BG, fg=ACCENT,
                 font=("Segoe UI", 8, "bold")).pack(anchor="w", pady=(18, 7))
        volume_header = tk.Frame(outer, bg=BG)
        volume_header.pack(fill="x")
        volume_value = tk.IntVar(value=50)
        volume_readout = tk.Label(volume_header, text="Checking Spotify…", bg=BG, fg=TEXT,
                                  font=("Segoe UI", 10, "bold"))
        volume_readout.pack(side="left")
        volume_hint = tk.Label(volume_header, text="Only changes Spotify", bg=BG, fg=MUTED,
                               font=("Segoe UI", 8))
        volume_hint.pack(side="right")
        volume_scale = tk.Scale(
            outer, from_=0, to=100, orient="horizontal", variable=volume_value,
            showvalue=False, resolution=1, length=420, bg=BG, fg=TEXT,
            troughcolor=PANEL_LIGHT, activebackground=ACCENT,
            highlightthickness=0, bd=0, sliderrelief="flat",
            command=lambda raw: volume_readout.configure(text=f"Spotify volume · {int(float(raw))}%"),
        )
        volume_scale.pack(fill="x", pady=(0, 5))

        volume_buttons = tk.Frame(outer, bg=BG)
        volume_buttons.pack(fill="x")
        tk.Button(
            volume_buttons, text="− 5%", command=lambda: self._spotify_volume_adjust("volume_down", status, volume_value, volume_readout),
            bg=PANEL_LIGHT, fg=TEXT, activebackground=PANEL, activeforeground=ACCENT,
            font=("Segoe UI", 8, "bold"), relief="flat", bd=0, padx=12, pady=7, cursor="hand2",
        ).pack(side="left", padx=(0, 6))
        tk.Button(
            volume_buttons, text="+ 5%", command=lambda: self._spotify_volume_adjust("volume_up", status, volume_value, volume_readout),
            bg=PANEL_LIGHT, fg=TEXT, activebackground=PANEL, activeforeground=ACCENT,
            font=("Segoe UI", 8, "bold"), relief="flat", bd=0, padx=12, pady=7, cursor="hand2",
        ).pack(side="left", padx=6)
        mute_button = tk.Button(
            volume_buttons, text="Mute Spotify", bg=ACCENT_DARK, fg=ACCENT,
            activebackground=PANEL, activeforeground=ACCENT,
            font=("Segoe UI", 8, "bold"), relief="flat", bd=0, padx=12, pady=7, cursor="hand2",
        )
        mute_button.pack(side="right")

        audio_state = {"muted": False}

        def refresh_volume() -> None:
            try:
                state = assistant.spotify.get_spotify_audio_state()
                if state is None:
                    volume_readout.configure(text="Play something in Spotify to control its volume")
                    mute_button.configure(text="Mute Spotify", state="disabled")
                    return
                audio_state["muted"] = bool(state["muted"])
                volume_value.set(int(state["volume"]))
                volume_readout.configure(text=f"Spotify volume · {int(state['volume'])}%")
                mute_button.configure(
                    text="Unmute Spotify" if audio_state["muted"] else "Mute Spotify",
                    state="normal",
                )
                mute_button.configure(command=lambda: self._spotify_volume_mute(
                    "unmute" if audio_state["muted"] else "mute", status, window.after, refresh_volume
                ))
            except Exception as error:
                volume_readout.configure(text="Spotify volume unavailable")
                mute_button.configure(state="disabled")
                status.configure(text=f"Spotify volume check failed: {error}", fg=ERROR)

        def apply_volume(_event=None) -> None:
            result = assistant.spotify_control(action="set_volume", level=volume_value.get())
            status.configure(text=result, fg=SUCCESS if "Set Spotify's own volume" in result else ERROR)
            self.status_label.configure(text=result, fg=ACCENT)
            refresh_volume()

        def poll_volume() -> None:
            try:
                if not window.winfo_exists():
                    return
                refresh_volume()
                window.after(2500, poll_volume)
            except tk.TclError:
                return

        volume_scale.bind("<ButtonRelease-1>", apply_volume)
        volume_scale.bind("<KeyRelease>", apply_volume)
        mute_button.configure(command=lambda: self._spotify_volume_mute("mute", status, window.after, refresh_volume))
        window.after(250, poll_volume)

        tk.Label(outer, text="SEARCH SPOTIFY", bg=BG, fg=ACCENT,
                 font=("Segoe UI", 8, "bold")).pack(anchor="w", pady=(18, 7))
        search_row = tk.Frame(outer, bg=BG)
        search_row.pack(fill="x")
        query = tk.StringVar()
        entry = tk.Entry(search_row, textvariable=query, bg=PANEL, fg=TEXT,
                         insertbackground=ACCENT, relief="flat", font=("Segoe UI", 10))
        entry.pack(side="left", fill="x", expand=True, ipady=9, padx=(0, 8))
        search_button = tk.Button(
            search_row, text="Search", command=lambda: self._spotify_panel_action("search", query.get(), status),
            bg=ACCENT, fg="#06202C", activebackground="#72EFE3", activeforeground="#06202C",
            font=("Segoe UI", 9, "bold"), relief="flat", bd=0, padx=14, pady=8, cursor="hand2",
        )
        search_button.pack(side="right")
        entry.bind("<Return>", lambda _event: self._spotify_panel_action("search", query.get(), status))
        tk.Label(
            outer,
            text="The volume slider changes Spotify only, not Windows master volume. Playback buttons use global Windows media keys and may reach another active media app.",
            bg=BG, fg=MUTED, font=("Segoe UI", 8), wraplength=420, justify="left",
        ).pack(anchor="w", pady=(12, 0))
        entry.focus_set()

    def _spotify_panel_action(self, action: str, query: str, status: tk.Label) -> None:
        """Run one Spotify action and show the tool's actual result."""
        result = assistant.spotify_control(action=action, query=query)
        try:
            status.configure(text=result, fg=SUCCESS if not result.lower().startswith(("i couldn't", "spotify action not")) else ERROR)
            self.status_label.configure(text=result, fg=ACCENT)
        except tk.TclError:
            pass

    def _spotify_volume_adjust(self, action: str, status: tk.Label, volume_value, volume_readout) -> None:
        """Adjust Spotify's own Windows audio-session volume by five percent."""
        result = assistant.spotify_control(action=action)
        try:
            status.configure(text=result, fg=SUCCESS if "Spotify's own volume" in result else ERROR)
            self.status_label.configure(text=result, fg=ACCENT)
            state = assistant.spotify.get_spotify_audio_state()
            if state is not None:
                volume_value.set(int(state["volume"]))
                volume_readout.configure(text=f"Spotify volume · {int(state['volume'])}%")
        except Exception as error:
            try:
                status.configure(text=f"Spotify volume update failed: {error}", fg=ERROR)
            except tk.TclError:
                pass

    def _spotify_volume_mute(self, action: str, status: tk.Label, after, refresh) -> None:
        """Mute/unmute Spotify only, then refresh the panel state."""
        result = assistant.spotify_control(action=action)
        try:
            status.configure(text=result, fg=SUCCESS if result.startswith(("Muted Spotify", "Unmuted Spotify")) else ERROR)
            self.status_label.configure(text=result, fg=ACCENT)
            after(150, refresh)
        except tk.TclError:
            pass

    def _section_label(self, parent: tk.Widget, text: str, top: int = 0) -> None:
        surface_bg = parent.cget("bg")
        tk.Label(parent, text=text, bg=surface_bg, fg="#8FA9C2", font=("Segoe UI", 7, "bold")).pack(
            anchor="w", padx=22, pady=(top, 7)
        )

    def _quick_action_button(self, parent: tk.Widget, icon: str, label: str, command) -> None:
        row = tk.Frame(parent, bg=BG)
        row.pack(fill="x", padx=14, pady=1)
        tk.Label(row, text=icon, bg=BG, fg=ACCENT, width=3,
                 font=("Segoe UI", 10, "bold")).pack(side="left")
        button = tk.Button(row, text=label, command=command, anchor="w", bg=BG, fg=MUTED,
                           activebackground=PANEL, activeforeground=TEXT,
                           font=("Segoe UI", 9), relief="flat", bd=0, highlightthickness=0,
                           padx=3, pady=7, cursor="hand2")
        button.pack(side="left", fill="x", expand=True)

    def _pill_button(self, parent: tk.Widget, text: str, command, fill: str = ACCENT, ink: str = "#06202C") -> tk.Button:
        button = tk.Button(
            parent, text=text, command=command, bg=fill, fg=ink,
            activebackground="#72EFE3", activeforeground="#06202C",
            font=("Segoe UI", 9, "bold"), relief="flat", bd=0,
            highlightthickness=0, padx=13, pady=8, cursor="hand2",
        )
        button.pack(side="left")
        return button

    @staticmethod
    def _snapshot_line(parent: tk.Widget, label: str, value: str, value_color: str) -> tk.Label:
        """Render telemetry as a compact, open row instead of a stack of mini-cards."""
        surface_bg = parent.cget("bg")
        row = tk.Frame(parent, bg=surface_bg)
        row.pack(fill="x", padx=8, pady=4)
        tk.Label(
            row, text=label, bg=surface_bg, fg="#8FA9C2",
            font=("Segoe UI", 7, "bold"), anchor="w",
        ).pack(side="left", fill="x", expand=True)
        value_label = tk.Label(
            row, text=value, bg=surface_bg, fg=value_color,
            font=("Segoe UI", 8, "bold"), wraplength=132,
            justify="right", anchor="e",
        )
        value_label.pack(side="right", padx=(5, 0))
        return value_label

    def _sidebar_button(self, parent: tk.Widget, text: str, command, primary: bool = False, compact: bool = False) -> None:
        button = tk.Button(
            parent, text=text, command=command, anchor="w",
            bg="#14384B" if primary else parent.cget("bg"),
            fg=ACCENT if primary else MUTED,
            activebackground=PANEL, activeforeground=TEXT,
            font=("Segoe UI", 9, "bold" if primary else "normal"),
            relief="flat", bd=0, padx=12, pady=8 if compact else 10,
            cursor="hand2", highlightthickness=0,
            highlightbackground=SIDEBAR,
        )
        button.pack(fill="x", padx=12 if compact else 14, pady=3 if compact else 2)

    # ----------------------------- Events / messages -----------------------------

    def _report_tk_exception(self, exc_type, exc_value, exc_traceback) -> None:
        error = exc_value if isinstance(exc_value, BaseException) else RuntimeError(str(exc_value))
        assistant.log_error("Unhandled Tkinter callback exception.", error)
        try:
            self.status_label.configure(text="A display error occurred. Details saved to the J.A.R.V.I.S. log.", fg=ERROR)
        except tk.TclError:
            pass

    def _remove_placeholder(self, _event=None) -> None:
        if self.input.get("1.0", "end-1c") == "Ask J.A.R.V.I.S. anything…":
            self.input.delete("1.0", "end")
            self.input.configure(fg=TEXT)

    def _resize_input(self, _event=None) -> None:
        try:
            lines = int(self.input.index("end-1c").split(".")[0])
            self.input.configure(height=max(2, min(6, lines)))
        except (tk.TclError, ValueError):
            pass
        self._schedule_composer_draft_save()

    def _composer_draft_path(self) -> Path:
        return assistant.user_data_dir() / "chat_draft.json"

    def _restore_composer_draft(self) -> None:
        """Restore text that was being composed but never sent."""
        draft = _load_composer_draft(self._composer_draft_path(), max_length=assistant.MAX_INPUT_LENGTH)
        if not draft:
            return
        try:
            self.input.delete("1.0", "end")
            self.input.insert("1.0", draft)
            self.input.configure(fg=TEXT, height=max(2, min(6, draft.count("\n") + 1)))
            self.status_label.configure(text="Recovered your unsent draft · review it before sending", fg=ACCENT)
        except tk.TclError as error:
            assistant.log_error("The saved chat draft could not be placed in the composer.", error)

    def _schedule_composer_draft_save(self) -> None:
        """Debounce local draft writes while the user types."""
        if self.closing:
            return
        try:
            if self._draft_save_job is not None:
                self.root.after_cancel(self._draft_save_job)
            self._draft_save_job = self.root.after(650, self._save_composer_draft)
        except tk.TclError:
            self._draft_save_job = None

    def _save_composer_draft(self) -> None:
        self._draft_save_job = None
        if self.closing or not hasattr(self, "input"):
            return
        try:
            draft = self.input.get("1.0", "end-1c")
            if draft == "Ask J.A.R.V.I.S. anything…":
                draft = ""
            saved = _store_composer_draft(
                self._composer_draft_path(), draft, max_length=assistant.MAX_INPUT_LENGTH,
            )
            if saved and not self.busy and hasattr(self, "status_label"):
                self.status_label.configure(
                    text="Draft saved locally · not sent" if draft.strip()
                    else "ENTER TO SEND   ·   SHIFT + ENTER FOR A NEW LINE",
                    fg=ACCENT if draft.strip() else MUTED,
                )
        except tk.TclError as error:
            assistant.log_error("The current chat draft could not be read for saving.", error)

    def _on_enter(self, event: tk.Event):
        if event.state & 0x0001:  # Shift+Enter inserts a newline.
            return None
        self.send_message()
        return "break"

    def _on_mousewheel(self, event: tk.Event) -> None:
        try:
            units = int(-event.delta / 120)
            if units == 0 and event.delta:
                units = -1 if event.delta > 0 else 1
            if units:
                self.chat_canvas.yview_scroll(units, "units")
        except (AttributeError, tk.TclError, TypeError, ValueError):
            pass

    def _scroll_to_bottom(self) -> None:
        """Scroll safely even if a queued callback runs during window shutdown."""
        if self.closing:
            return
        try:
            self.chat_canvas.yview_moveto(1.0)
        except tk.TclError:
            self.closing = True

    def _update_scroll_region(self, _event=None) -> None:
        try:
            self.chat_canvas.configure(scrollregion=self.chat_canvas.bbox("all"))
            if not self.closing:
                self.root.after_idle(self._scroll_to_bottom)
        except tk.TclError:
            self.closing = True

    def _resize_message_frame(self, event: tk.Event) -> None:
        try:
            self.chat_canvas.itemconfigure(self.message_window, width=max(1, event.width))
        except tk.TclError:
            self.closing = True
            return
        wrap = max(300, min(760, event.width - 170))
        for label in self.message_body_labels:
            try:
                label.configure(wraplength=wrap)
            except tk.TclError:
                pass

    def _copy_message(self, message: str) -> None:
        try:
            self.root.clipboard_clear()
            self.root.clipboard_append(message)
            self.status_label.configure(text="Message copied to clipboard.", fg=ACCENT)
        except tk.TclError as error:
            assistant.log_error("Could not copy message to clipboard.", error)

    def add_message(self, role: str, message: str) -> None:
        """Add a lightweight floating transcript row to the redesigned chat canvas."""
        text = str(message)
        self.transcript.append((role, text))
        if role == "user":
            self.last_user_message = text
        if hasattr(self, "message_count_label"):
            try:
                self.message_count_label.configure(text=f"{len(self.transcript)} messages")
            except tk.TclError:
                pass
        if len(self.transcript) > MAX_TRANSCRIPT_MESSAGES:
            del self.transcript[:len(self.transcript) - MAX_TRANSCRIPT_MESSAGES]

        is_user = role == "user"
        row = tk.Frame(self.message_frame, bg="#08192A")
        row.pack(fill="x", padx=20, pady=(10, 12))
        if is_user:
            lane = tk.Frame(row, bg="#08192A")
            lane.pack(anchor="e", padx=(90, 0))
            accent = "#65B9FF"
            heading = "YOU"
            text_colour = "#D7EDFF"
            edge_colour = "#28648A"
            align = "e"
        else:
            lane = tk.Frame(row, bg="#08192A")
            lane.pack(anchor="w", padx=(0, 65))
            accent = ACCENT
            heading = "J.A.R.V.I.S.  /  LOCAL INTELLIGENCE"
            text_colour = TEXT
            edge_colour = "#1B6470"
            align = "w"

        marker = tk.Frame(lane, bg=accent, width=2)
        marker.pack(side="left", fill="y", padx=(0, 11))
        content = tk.Frame(lane, bg="#0B2032" if is_user else "#091D2D")
        content.pack(side="left", fill="x")
        tk.Label(content, text=heading, bg=content.cget("bg"), fg=accent,
                 font=("Segoe UI", 7, "bold")).pack(anchor="w", padx=13, pady=(8, 2))
        body = tk.Label(content, text=text, bg=content.cget("bg"), fg=text_colour,
            justify="left", anchor="w", wraplength=max(300, min(780, self.chat_canvas.winfo_width() - 220)),
            font=("Segoe UI", 9), padx=13, pady=(0, 10))
        body.pack(anchor="w", fill="x")
        self.message_body_labels.append(body)
        self._add_rounded_surface(content, 14)
        while len(self.message_body_labels) > MAX_DISPLAY_MESSAGES:
            oldest = self.message_body_labels.pop(0)
            try:
                oldest.master.master.destroy()
            except tk.TclError:
                pass

        menu = tk.Menu(self.root, tearoff=False, bg="#10283D", fg=TEXT,
                       activebackground="#16435B", activeforeground=ACCENT)
        menu.add_command(label="Copy message", command=lambda value=text: self._copy_message(value))
        for widget in (lane, content, body):
            widget.bind("<Button-3>", lambda event, popup=menu: popup.tk_popup(event.x_root, event.y_root))
        self._apply_theme_tree(row, THEMES[self.theme_name])
        if not self.closing:
            try:
                self.root.after_idle(self._scroll_to_bottom)
            except tk.TclError:
                self.closing = True
        self._save_conversation()

    def queue_assistant_message(self, message: str) -> None:
        if not self.closing:
            self.events.put(("message", str(message)))

    def _drain_events(self) -> None:
        processed = 0
        while processed < MAX_EVENTS_PER_TICK and not self.closing:
            try:
                kind, payload = self.events.get_nowait()
            except queue.Empty:
                break
            processed += 1
            try:
                if kind == "message":
                    self.add_message("assistant", str(payload))
                elif kind == "done":
                    self.busy = False
                    self.send_button.configure(state="normal", text="Send  ➤")
                    self.status_label.configure(text="Enter to send  •  Shift + Enter for a new line", fg=MUTED)
                    self._save_conversation()
                elif kind == "system_telemetry":
                    self._telemetry_refreshing = False
                    try:
                        self.telemetry_refresh_button.configure(state="normal", text="↻")
                    except tk.TclError:
                        pass
                    values = payload if isinstance(payload, dict) else {}
                    self.system_telemetry = {
                        "cpu": str(values.get("cpu", "Unavailable")),
                        "memory": str(values.get("memory", "Unavailable")),
                        "disk": str(values.get("disk", "Unavailable")),
                    }
                    self.snapshot_cpu_value.configure(text=self.system_telemetry["cpu"])
                    self.snapshot_memory_value.configure(text=self.system_telemetry["memory"])
                    self.snapshot_disk_value.configure(text=self.system_telemetry["disk"])
                    self.system_telemetry_updated_at = datetime.datetime.now().astimezone().strftime("%Y-%m-%d %H:%M:%S %Z")
                    self.snapshot_updated_value.configure(
                        text=self.system_telemetry_updated_at.split(" ")[1],
                    )
                    self.snapshot_timers_value.configure(
                        text=f"{assistant.get_active_timer_count()} scheduled",
                    )
                elif kind == "connection_retry":
                    self.connection_label.configure(text=f"Retrying Ollama connection ({payload}/3)…", fg=MUTED)
                    self.snapshot_ollama_value.configure(text=f"Retrying ({payload}/3)…", fg=MUTED)
                elif kind == "status":
                    ok, status_text = payload
                    palette = THEMES[self.theme_name]
                    self.connection_label.configure(
                        text=status_text,
                        fg=palette["SUCCESS"] if ok else palette["ERROR"],
                        bg=palette["STATUS_GOOD_BG"] if ok else palette["STATUS_BAD_BG"],
                    )
                    self.snapshot_ollama_value.configure(
                        text="Connected · model ready" if ok else ("Model needs attention" if "Ollama online" in status_text else "Offline · see diagnostics"),
                        fg=palette["SUCCESS"] if ok else palette["ERROR"],
                    )
                elif kind == "model_list":
                    combo, hint, models, error_text = payload
                    try:
                        if combo.winfo_exists():
                            suggestions = list(assistant.MODEL_SUGGESTIONS)
                            combo.configure(values=sorted(set(suggestions + models), key=str.casefold))
                        if hint.winfo_exists():
                            if models:
                                hint.configure(text="Installed: " + ", ".join(models))
                            else:
                                hint.configure(text=error_text or "No models found. Check that Ollama is running.")
                    except tk.TclError:
                        pass
                elif kind == "model_manager_list":
                    listbox, status_label, models, error_text = payload
                    try:
                        if listbox.winfo_exists():
                            listbox.delete(0, "end")
                            for item in models:
                                details = " · ".join(part for part in (
                                    item.get("parameter_size", ""),
                                    model_manager.format_bytes(item.get("size", 0)),
                                    item.get("quantization", ""),
                                ) if part)
                                listbox.insert("end", f"{item['name']}  —  {details}" if details else item["name"])
                            listbox.model_names = [item["name"] for item in models]
                        if status_label.winfo_exists():
                            status_label.configure(text=f"{len(models)} installed model(s) found." if models else (error_text or "No models installed yet."))
                    except tk.TclError:
                        pass
                elif kind == "model_manager_progress":
                    dialog, progressbar, status_label, percent, message = payload
                    try:
                        if dialog.winfo_exists():
                            progressbar.stop()
                            progressbar.configure(mode="determinate", maximum=100, value=max(0, min(100, percent)))
                            status_label.configure(text=message)
                    except tk.TclError:
                        pass
                elif kind == "model_manager_done":
                    dialog, progressbar, progress_status, listbox, list_status, download_button, model_tag, error_text = payload
                    try:
                        if dialog.winfo_exists():
                            progressbar.stop()
                            progressbar.configure(mode="determinate", maximum=100, value=100 if not error_text else 0)
                            download_button.configure(state="normal")
                            progress_status.configure(text=(f"Installed {model_tag}. Select it and choose Use model." if not error_text else f"Download failed: {error_text}"))
                            self._refresh_model_manager(listbox, list_status)
                    except tk.TclError:
                        pass
                elif kind == "model_manager_delete_done":
                    listbox, status_label, model_tag, error_text = payload
                    try:
                        if listbox.winfo_exists():
                            status_label.configure(text=(f"Deleted {model_tag}." if not error_text else f"Delete failed: {error_text}"))
                            self._refresh_model_manager(listbox, status_label)
                    except tk.TclError:
                        pass
                else:
                    assistant.log_error(f"Ignored unknown GUI event: {kind!r}")
            except Exception as error:
                assistant.log_error(f"Could not process GUI event {kind!r}.", error)
        if not self.closing:
            try:
                self.root.after(100, self._drain_events)
            except tk.TclError:
                self.closing = True

    # ----------------------------- Assistant actions -----------------------------

    def send_message(self) -> None:
        if self.busy or self.closing:
            return
        user_text = self.input.get("1.0", "end-1c").strip()
        if user_text == "Ask J.A.R.V.I.S. anything…" or not user_text:
            return
        if len(user_text) > assistant.MAX_INPUT_LENGTH:
            messagebox.showwarning("Message too long", f"Please keep messages under {assistant.MAX_INPUT_LENGTH} characters.")
            return

        self.last_user_message = user_text
        self.input.delete("1.0", "end")
        self.input.configure(fg=TEXT, height=3)
        if self._draft_save_job is not None:
            try:
                self.root.after_cancel(self._draft_save_job)
            except tk.TclError:
                pass
            self._draft_save_job = None
        _store_composer_draft(
            self._composer_draft_path(), "", max_length=assistant.MAX_INPUT_LENGTH,
        )
        self.add_message("user", user_text)
        if user_text.lower() in {"exit", "quit", "shutdown", "goodbye"}:
            self.add_message("assistant", "Shutting down. Goodbye.")
            self.root.after(500, self.close)
            return

        self.busy = True
        self.send_button.configure(state="disabled", text="Thinking…")
        self.status_label.configure(text="J.A.R.V.I.S. is thinking…", fg=ACCENT)
        worker = threading.Thread(
            target=self._run_request, args=(user_text,),
            name="JARVIS-Request", daemon=True,
        )
        try:
            worker.start()
        except RuntimeError as error:
            assistant.log_error("Could not start the assistant request thread.", error)
            self.busy = False
            self.send_button.configure(state="normal", text="Send  ➤")
            self.status_label.configure(text="J.A.R.V.I.S. could not start the request. Please try again.", fg=ERROR)

    def _run_request(self, user_text: str) -> None:
        """Run a request with short-lived memory and character context."""
        working_history = list(self.history)
        memory_context_message: dict[str, str] | None = None
        character_context_message: dict[str, str] | None = None
        try:
            try:
                vault = memory_store.MemoryVault(assistant.user_data_dir() / "memory_vault.json")
                remember_text = memory_store.parse_remember_command(user_text)
                if remember_text is not None:
                    try:
                        saved = vault.add(remember_text)
                        direct_reply = f"Saved to your local Memory Vault: {saved['content']}"
                    except (OSError, ValueError) as memory_error:
                        direct_reply = f"I couldn't save that memory: {memory_error}"
                    working_history.extend((
                        {"role": "user", "content": user_text},
                        {"role": "assistant", "content": direct_reply},
                    ))
                    assistant.speak(direct_reply)
                    return
                if memory_store.is_recall_request(user_text):
                    memories = vault.list()[:10]
                    if memories:
                        summary = "\n".join(
                            f"• [{item['category']}] {item['content']}" for item in memories
                        )
                        direct_reply = "Here are the things you've explicitly saved for me to remember:\n" + summary
                    else:
                        direct_reply = "Your Memory Vault is empty. Save something with 'Remember that …' or open Knowledge Base → Memory Vault."
                    working_history.extend((
                        {"role": "user", "content": user_text},
                        {"role": "assistant", "content": direct_reply},
                    ))
                    assistant.speak(direct_reply)
                    return
                memory_context = vault.context_for(user_text)
            except Exception as memory_error:
                assistant.log_error("Could not load the local Memory Vault context.", memory_error)
                memory_context = ""
            if memory_context:
                memory_context_message = {"role": "system", "content": memory_context}
                insert_at = 1 if working_history and working_history[0].get("role") == "system" else 0
                working_history.insert(insert_at, memory_context_message)
            try:
                character_instructions = self.character_store.active_instructions()
            except Exception as profile_error:
                assistant.log_error("Could not load the selected character profile.", profile_error)
                character_instructions = ""
            if character_instructions:
                character_context_message = {
                    "role": "system",
                    "content": "RESPONSE STYLE PROFILE (follow this style while remaining accurate and safe): " + character_instructions,
                }
                insert_at = 1 if working_history and working_history[0].get("role") == "system" else 0
                while insert_at < len(working_history) and working_history[insert_at].get("role") == "system":
                    insert_at += 1
                working_history.insert(insert_at, character_context_message)
            assistant.process_user_request(user_text, working_history)
        except Exception as error:
            assistant.log_error("Unexpected assistant request error.", error)
            self.queue_assistant_message(f"Something went wrong. Details were saved to {assistant.user_data_dir() / 'jarvis.log'}.")
        finally:
            # Memory context is injected only for this request, not copied into
            # saved chat transcripts or future Ollama history.
            if memory_context_message is not None:
                working_history[:] = [item for item in working_history if item is not memory_context_message]
            if character_context_message is not None:
                working_history[:] = [item for item in working_history if item is not character_context_message]
            self.history[:] = working_history
            self.events.put(("done", None))

    def _diagnostics_text(self) -> str:
        settings = assistant.load_settings()
        log_path = assistant.user_data_dir() / "jarvis.log"
        return "\n".join((
            f"J.A.R.V.I.S. version: {assistant.APP_VERSION}",
            f"Operating system: {platform.platform()}",
            f"Python: {sys.version.split()[0]}",
            f"Selected Ollama model: {assistant.get_model_name()}",
            f"Context window: {assistant.get_num_ctx():,}",
            f"Theme: {self.theme_name}",
            f"Timer alarm enabled: {bool(settings.get('timer_sound_enabled', True))}",
            f"Timer alarm selection: {settings.get('timer_sound_id', 'classic')}",
            f"Connection status: {self.connection_label.cget('text')}",
            f"CPU usage: {getattr(self, 'system_telemetry', {}).get('cpu', 'Unavailable')}",
            f"Memory usage: {getattr(self, 'system_telemetry', {}).get('memory', 'Unavailable')}",
            f"System drive: {getattr(self, 'system_telemetry', {}).get('disk', 'Unavailable')}",
            f"Active timers: {assistant.get_active_timer_count()}",
            f"Saved Memory Vault entries: {len(memory_store.MemoryVault(assistant.user_data_dir() / 'memory_vault.json').list())}",
            f"Voice output setting: {'Enabled' if assistant.voice_enabled else 'Disabled'}",
            f"Telemetry last updated: {getattr(self, 'system_telemetry_updated_at', 'Not yet updated')}",
            f"Log file: {log_path}",
        ))

    def open_diagnostics(self) -> None:
        dialog = tk.Toplevel(self.root)
        dialog.title("J.A.R.V.I.S. diagnostics")
        dialog.configure(bg=BG)
        dialog.geometry("680x500")
        dialog.minsize(540, 380)
        dialog.transient(self.root)
        tk.Label(dialog, text="System diagnostics", bg=BG, fg=TEXT,
                 font=("Segoe UI", 16, "bold")).pack(anchor="w", padx=18, pady=(18, 4))
        tk.Label(dialog, text="Useful system details for troubleshooting. This summary does not include chat messages.",
                 bg=BG, fg=MUTED, font=("Segoe UI", 9), wraplength=620, justify="left").pack(anchor="w", padx=18, pady=(0, 12))
        details = tk.Text(dialog, bg=PANEL, fg=TEXT, insertbackground=TEXT, relief="flat",
                          wrap="word", font=("Consolas", 9), padx=12, pady=12, height=15)
        details.pack(fill="both", expand=True, padx=18, pady=(0, 12))
        details.insert("1.0", self._diagnostics_text())
        details.configure(state="disabled")
        actions = tk.Frame(dialog, bg=BG)
        actions.pack(fill="x", padx=18, pady=(0, 18))

        def copy_summary() -> None:
            try:
                self.root.clipboard_clear()
                self.root.clipboard_append(self._diagnostics_text())
                self.status_label.configure(text="Diagnostics summary copied. It contains system details, not chat messages.", fg=SUCCESS)
            except tk.TclError as error:
                assistant.log_error("Could not copy the diagnostics summary.", error)
                messagebox.showerror("Copy failed", "Could not access the clipboard.", parent=dialog)

        def open_log() -> None:
            log_path = assistant.user_data_dir() / "jarvis.log"
            try:
                if not log_path.exists():
                    log_path.write_text("J.A.R.V.I.S. log created for diagnostics.\\n", encoding="utf-8")
                os.startfile(str(log_path))
            except (OSError, AttributeError) as error:
                assistant.log_error("Could not open the J.A.R.V.I.S. log file.", error)
                messagebox.showerror("Could not open log", f"Open this file manually:\\n{log_path}", parent=dialog)

        tk.Button(actions, text="Copy diagnostics", command=copy_summary, bg=ACCENT, fg="#07151B",
                  relief="flat", padx=12, pady=7).pack(side="left")
        tk.Button(actions, text="Open log file", command=open_log, bg=PANEL_LIGHT, fg=TEXT,
                  relief="flat", padx=12, pady=7).pack(side="left", padx=(8, 0))
        tk.Button(actions, text="Close", command=dialog.destroy, bg=PANEL_LIGHT, fg=TEXT,
                  relief="flat", padx=12, pady=7).pack(side="right")
        self._apply_theme_tree(dialog, THEMES[self.theme_name])

    def retry_last_request(self) -> None:
        """Put the previous user request back into the composer and resubmit it."""
        if self.busy:
            self.status_label.configure(text="Wait for the current response before retrying.", fg=MUTED)
            return
        if not self.last_user_message:
            self.status_label.configure(text="There is no previous message to retry yet.", fg=MUTED)
            return
        self.input.delete("1.0", "end")
        self.input.insert("1.0", self.last_user_message)
        self.input.configure(fg=TEXT, height=3)
        self.send_message()

    def use_quick_action(self, command: str) -> None:
        if self.busy:
            return
        self.input.delete("1.0", "end")
        self.input.configure(fg=TEXT)
        self.input.insert("1.0", command)
        self.send_message()

    def toggle_voice(self) -> None:
        assistant.set_voice_enabled(self.voice_var.get())
        if hasattr(self, "snapshot_voice_value"):
            self.snapshot_voice_value.configure(
                text="Voice output enabled" if self.voice_var.get() else "Voice output disabled",
                fg=SUCCESS if self.voice_var.get() else MUTED,
            )
        state = "on" if self.voice_var.get() else "off"
        self.status_label.configure(text=f"Voice responses turned {state}.", fg=ACCENT)

    def _conversation_store_path(self) -> Path:
        return assistant.user_data_dir() / "conversations.json"

    def _restore_latest_conversation(self) -> None:
        """Restore the most recently used local chat without blocking startup on failures."""
        path = self._conversation_store_path()
        try:
            if path.stat().st_size > 2 * 1024 * 1024:
                raise ValueError("Conversation history file is larger than the 2 MB safety limit.")
            payload = json.loads(path.read_text(encoding="utf-8"))
            records = payload.get("conversations", []) if isinstance(payload, dict) else []
            if not isinstance(records, list):
                raise ValueError("Conversation history has an invalid format.")
            self.saved_conversations = [
                item for item in records[-25:]
                if isinstance(item, dict)
                and isinstance(item.get("id"), str)
                and isinstance(item.get("transcript"), list)
            ]
            if not self.saved_conversations:
                return
            record = self.saved_conversations[-1]
            self.conversation_id = record["id"]
            stored_history = record.get("history", [])
            safe_history = [
                item for item in stored_history[-200:]
                if isinstance(item, dict)
                and item.get("role") in {"user", "assistant", "tool"}
                and isinstance(item.get("content", ""), str)
            ] if isinstance(stored_history, list) else []
            self.history = [{"role": "system", "content": SYSTEM_PROMPT}, *safe_history]
            transcript = [
                (item[0], item[1]) for item in record["transcript"][-MAX_TRANSCRIPT_MESSAGES:]
                if isinstance(item, list) and len(item) == 2
                and item[0] in {"user", "assistant"} and isinstance(item[1], str)
            ]
            self._loading_conversation = True
            for role, message in transcript:
                self.add_message(role, message)
        except FileNotFoundError:
            return
        except (OSError, ValueError, TypeError, json.JSONDecodeError) as error:
            assistant.log_error("Saved conversations could not be restored; starting a fresh chat.", error)
            self.saved_conversations = []
        finally:
            self._loading_conversation = False

    def _save_conversation(self) -> None:
        """Persist a bounded set of recent chats atomically in the user-data folder."""
        if self._loading_conversation or not self.transcript:
            return
        try:
            first_user = next((message for role, message in self.transcript if role == "user"), "New conversation")
            title = " ".join(first_user.split())[:64] or "New conversation"
            previous = next((item for item in self.saved_conversations if item.get("id") == self.conversation_id), {})
            record = {
                "id": self.conversation_id,
                "pinned": bool(previous.get("pinned", False)),
                "title": title,
                "updated_at": datetime.datetime.now().astimezone().isoformat(timespec="seconds"),
                "transcript": [[role, message] for role, message in self.transcript[-MAX_TRANSCRIPT_MESSAGES:]],
                "history": self.history[-200:],
            }
            self.saved_conversations = [item for item in self.saved_conversations if item.get("id") != self.conversation_id]
            self.saved_conversations.append(record)
            self.saved_conversations = self.saved_conversations[-25:]
            # Keep the history file within the same 2 MB limit enforced on load.
            # Prune oldest sessions first; if one very large session remains,
            # retain its newest messages and context rather than losing history.
            encoded = json.dumps({"conversations": self.saved_conversations}, ensure_ascii=False)
            while len(encoded.encode("utf-8")) > 2 * 1024 * 1024 and len(self.saved_conversations) > 1:
                self.saved_conversations.pop(0)
                encoded = json.dumps({"conversations": self.saved_conversations}, ensure_ascii=False)
            if len(encoded.encode("utf-8")) > 2 * 1024 * 1024:
                record["transcript"] = [[role, message[-3000:]] for role, message in self.transcript[-80:]]
                record["history"] = self.history[-60:]
                encoded = json.dumps({"conversations": self.saved_conversations}, ensure_ascii=False)
            if len(encoded.encode("utf-8")) > 2 * 1024 * 1024:
                raise ValueError("The current conversation is too large to save safely.")
            path = self._conversation_store_path()
            temporary = path.with_suffix(".json.tmp")
            temporary.write_text(encoded, encoding="utf-8")
            temporary.replace(path)
        except (OSError, TypeError, ValueError) as error:
            assistant.log_error("Conversation history could not be saved.", error)

    def open_conversation_history(self) -> None:
        """Search and reopen recent saved conversations."""
        self._save_conversation()
        window = tk.Toplevel(self.root)
        window.title("Conversation history — J.A.R.V.I.S.")
        window.geometry("600x480")
        window.minsize(460, 340)
        window.configure(bg=BG)
        window.transient(self.root)
        tk.Label(window, text="RECENT CONVERSATIONS", bg=BG, fg=ACCENT,
                 font=("Segoe UI", 9, "bold")).pack(anchor="w", padx=18, pady=(18, 8))
        search_var = tk.StringVar()
        search_entry = tk.Entry(window, textvariable=search_var, bg=PANEL_LIGHT, fg=TEXT, insertbackground=TEXT, relief="flat", font=("Segoe UI", 10))
        search_entry.pack(fill="x", padx=18, pady=(0, 10), ipady=5)
        search_entry.insert(0, "")
        listing = tk.Listbox(window, bg=PANEL, fg=TEXT, selectbackground=BLUE_DARK,
                             selectforeground=TEXT, relief="flat", highlightthickness=1,
                             highlightbackground=BORDER, font=("Segoe UI", 10), activestyle="none")
        listing.pack(fill="both", expand=True, padx=18, pady=(0, 12))
        pinned_records = [item for item in reversed(self.saved_conversations) if item.get("pinned")]
        recent_records = [item for item in reversed(self.saved_conversations) if not item.get("pinned")]
        records = pinned_records + recent_records
        visible_records: list[dict[str, Any]] = []

        def render_history(*_args) -> None:
            query = search_var.get().strip().casefold()
            records[:] = (
                [item for item in reversed(self.saved_conversations) if item.get("pinned")]
                + [item for item in reversed(self.saved_conversations) if not item.get("pinned")]
            )
            visible_records.clear()
            listing.delete(0, "end")
            for item in records:
                title = str(item.get("title", "Conversation"))
                transcript_items = item.get("transcript", [])
                preview_parts = [
                    entry[1] for entry in transcript_items
                    if isinstance(entry, list) and len(entry) == 2
                    and entry[0] in {"user", "assistant"} and isinstance(entry[1], str)
                ] if isinstance(transcript_items, list) else []
                preview = " ".join(preview_parts)
                if query and query not in title.casefold() and query not in preview.casefold():
                    continue
                visible_records.append(item)
                stamp = str(item.get("updated_at", "")).replace("T", " ")[:16]
                marker = "★ " if item.get("pinned") else ""
                listing.insert("end", f"{marker}{title}   ·   {stamp}")
            if visible_records:
                listing.selection_set(0)
            else:
                listing.insert("end", "No matching conversations")

        render_history()
        search_var.trace_add("write", render_history)

        def toggle_pin() -> None:
            selection = listing.curselection()
            if not selection or not visible_records:
                return
            record = visible_records[selection[0]]
            record["pinned"] = not bool(record.get("pinned"))
            try:
                path = self._conversation_store_path()
                encoded = json.dumps({"conversations": self.saved_conversations}, ensure_ascii=False)
                temporary = path.with_suffix(".json.tmp")
                temporary.write_text(encoded, encoding="utf-8")
                temporary.replace(path)
                self.status_label.configure(
                    text=("Conversation pinned." if record["pinned"] else "Conversation unpinned."),
                    fg=ACCENT,
                )
                render_history()
            except (OSError, TypeError, ValueError) as error:
                assistant.log_error("Could not update the pinned conversation.", error)
                messagebox.showerror("History update failed", str(error), parent=window)

        def restore_selected(_event=None) -> None:
            selection = listing.curselection()
            if not selection or not visible_records:
                return
            record = visible_records[selection[0]]
            self.conversation_id = record["id"]
            self.history = [{"role": "system", "content": SYSTEM_PROMPT}]
            stored_history = record.get("history", [])
            if isinstance(stored_history, list):
                self.history.extend(item for item in stored_history[-200:] if isinstance(item, dict) and item.get("role") in {"user", "assistant", "tool"} and isinstance(item.get("content", ""), str))
            for child in self.message_frame.winfo_children():
                child.destroy()
            self.message_body_labels.clear()
            self.transcript.clear()
            self.last_user_message = ""
            self._loading_conversation = True
            try:
                for item in record.get("transcript", [])[-MAX_TRANSCRIPT_MESSAGES:]:
                    if isinstance(item, list) and len(item) == 2 and item[0] in {"user", "assistant"} and isinstance(item[1], str):
                        self.add_message(item[0], item[1])
            finally:
                self._loading_conversation = False
            self.status_label.configure(text="Conversation restored.", fg=SUCCESS)
            window.destroy()

        listing.bind("<Double-Button-1>", restore_selected)
        actions = tk.Frame(window, bg=BG)
        actions.pack(fill="x", padx=18, pady=(0, 16))
        tk.Button(actions, text="Pin / Unpin", command=toggle_pin, bg=PANEL_LIGHT, fg=TEXT,
                  activebackground=BLUE_DARK, relief="flat", bd=0, padx=12, pady=8,
                  font=("Segoe UI", 9, "bold"), cursor="hand2").pack(side="left")
        tk.Button(actions, text="Open conversation", command=restore_selected, bg=ACCENT, fg="#06202C",
                  activebackground="#73F3E7", relief="flat", bd=0, padx=14, pady=8,
                  font=("Segoe UI", 9, "bold"), cursor="hand2").pack(side="right")
        tk.Button(actions, text="Close", command=window.destroy, bg=PANEL_LIGHT, fg=TEXT,
                  activebackground=BLUE_DARK, relief="flat", bd=0, padx=14, pady=8,
                  font=("Segoe UI", 9, "bold"), cursor="hand2").pack(side="right", padx=(0, 8))
        self._apply_theme_tree(window, THEMES[self.theme_name])
        search_entry.focus_set()

    def clear_chat(self) -> None:
        if self.busy:
            self.status_label.configure(text="Wait for the current response before starting a new conversation.", fg=MUTED)
            return
        self._save_conversation()
        for child in self.message_frame.winfo_children():
            child.destroy()
        self.message_body_labels.clear()
        self.transcript.clear()
        self.last_user_message = ""
        if hasattr(self, "message_count_label"):
            self.message_count_label.configure(text="0 messages")
        self.conversation_id = uuid.uuid4().hex
        self.history = [{"role": "system", "content": SYSTEM_PROMPT}]
        self.add_message("assistant", "New conversation started. How can I help?")

    def open_command_palette(self) -> None:
        """Show searchable keyboard-first shortcuts for the main app actions."""
        window = tk.Toplevel(self.root)
        window.title("J.A.R.V.I.S. — Command palette")
        window.geometry("540x470")
        window.minsize(420, 320)
        window.configure(bg=BG)
        window.transient(self.root)
        window.grab_set()
        tk.Label(window, text="COMMAND PALETTE", bg=BG, fg=ACCENT,
                 font=("Segoe UI", 9, "bold")).pack(anchor="w", padx=18, pady=(18, 8))
        query = tk.StringVar()
        entry = tk.Entry(window, textvariable=query, bg=PANEL_LIGHT, fg=TEXT,
                         insertbackground=TEXT, relief="flat", font=("Segoe UI", 11))
        entry.pack(fill="x", padx=18, pady=(0, 12), ipady=8)
        listing = tk.Listbox(window, bg=PANEL, fg=TEXT, selectbackground=BLUE_DARK,
                             selectforeground=TEXT, relief="flat", highlightthickness=1,
                             highlightbackground=BORDER, font=("Segoe UI", 10), activestyle="none")
        listing.pack(fill="both", expand=True, padx=18, pady=(0, 16))
        commands = [
            ("New conversation", self.clear_chat),
            ("Conversation history", self.open_conversation_history),
            ("Quick Notes", self.open_notes_manager),
            ("Memory Vault", self.open_memory_vault),
            ("Reminders", self.open_reminders_manager),
            ("Explore Workspace", lambda: self.open_workspace(focus_search=True)),
            ("System diagnostics", self.open_diagnostics),
            ("AI model manager", self.open_model_manager),
            ("Assistant settings", self.open_settings),
            ("Export conversation", self.export_chat),
            ("Toggle Focus mode", self.toggle_focus_mode),
            ("Cursor Companion", self.toggle_cursor_companion),
            ("Visual Explain", self.open_visual_explain),
            ("On-screen Helper", self.open_on_screen_helper),
            ("Contextual Reply Writer", self.open_reply_writer),
            ("Agent Job Centre", self.open_job_centre),
            ("Mood-based Spotify", self.open_mood_music),
            ("Smart Setup Wizard", self.open_smart_setup_wizard),
            ("Admin area", self.open_admin_area),
        ]
        visible: list[tuple[str, Any]] = []

        def render(*_args) -> None:
            visible[:] = _filter_command_palette(commands, query.get())
            listing.delete(0, "end")
            for label, _action in visible:
                listing.insert("end", label)
            if visible:
                listing.selection_set(0)

        def run_selected(_event=None) -> None:
            selection = listing.curselection()
            if not selection or not visible:
                return
            action = visible[selection[0]][1]
            window.destroy()
            action()

        query.trace_add("write", render)
        window.bind("<Escape>", lambda _event: window.destroy())
        listing.bind("<Double-Button-1>", run_selected)
        listing.bind("<Return>", run_selected)
        entry.bind("<Return>", lambda _event: (run_selected() or "break"))
        entry.bind("<Down>", lambda _event: (listing.focus_set(), listing.selection_set(0), "break"))
        render()
        self._apply_theme_tree(window, THEMES[self.theme_name])
        entry.focus_set()

    def open_memory_vault(self) -> None:
        """Manage explicit long-term memories that stay local and can be edited or removed."""
        vault = memory_store.MemoryVault(assistant.user_data_dir() / "memory_vault.json")
        window = tk.Toplevel(self.root)
        window.title("J.A.R.V.I.S. — Memory Vault")
        window.geometry("900x620")
        window.minsize(700, 480)
        window.configure(bg=BG)
        window.transient(self.root)
        window.grid_columnconfigure(0, weight=1)
        window.grid_rowconfigure(2, weight=1)

        tk.Label(window, text="MEMORY VAULT  ·  STORED LOCALLY", bg=BG, fg=ACCENT,
                 font=("Segoe UI", 9, "bold")).grid(row=0, column=0, sticky="w", padx=18, pady=(16, 4))
        tk.Label(
            window,
            text="Only items you save here are remembered. Pinned items are always included; other items are added to future chats when relevant.",
            bg=BG, fg=MUTED, font=("Segoe UI", 8), wraplength=820, justify="left",
        ).grid(row=1, column=0, sticky="w", padx=18, pady=(2, 10))

        body = tk.Frame(window, bg=BG)
        body.grid(row=2, column=0, sticky="nsew", padx=18, pady=(0, 10))
        body.grid_columnconfigure(0, weight=1, minsize=235)
        body.grid_columnconfigure(1, weight=2)
        body.grid_rowconfigure(1, weight=1)

        search_var = tk.StringVar()
        search_entry = tk.Entry(
            body, textvariable=search_var, bg=PANEL_LIGHT, fg=TEXT,
            insertbackground=ACCENT, relief="flat", font=("Segoe UI", 9),
        )
        search_entry.grid(row=0, column=0, sticky="ew", padx=(0, 12), pady=(0, 8), ipady=7)

        listing = tk.Listbox(
            body, bg=PANEL, fg=TEXT, selectbackground=BLUE_DARK, selectforeground=TEXT,
            relief="flat", highlightthickness=1, highlightbackground=BORDER,
            font=("Segoe UI", 9), activestyle="none",
        )
        listing.grid(row=1, column=0, sticky="nsew", padx=(0, 12))
        editor_panel = tk.Frame(body, bg=BG)
        editor_panel.grid(row=0, column=1, rowspan=2, sticky="nsew")
        editor_panel.grid_columnconfigure(0, weight=1)
        tk.Label(editor_panel, text="CATEGORY", bg=BG, fg=MUTED,
                 font=("Segoe UI", 7, "bold")).grid(row=0, column=0, sticky="w", pady=(0, 4))
        category_var = tk.StringVar(value="General")
        category_entry = tk.Entry(
            editor_panel, textvariable=category_var, bg=PANEL_LIGHT, fg=TEXT,
            insertbackground=ACCENT, relief="flat", font=("Segoe UI", 9),
        )
        category_entry.grid(row=1, column=0, sticky="ew", pady=(0, 10), ipady=6)
        tk.Label(editor_panel, text="MEMORY", bg=BG, fg=MUTED,
                 font=("Segoe UI", 7, "bold")).grid(row=2, column=0, sticky="w", pady=(0, 4))
        editor = tk.Text(
            editor_panel, bg=PANEL_LIGHT, fg=TEXT, insertbackground=ACCENT,
            wrap="word", relief="flat", font=("Segoe UI", 10), padx=10, pady=10,
            height=12,
        )
        editor.grid(row=3, column=0, sticky="nsew")
        editor_panel.grid_rowconfigure(3, weight=1)
        pinned_var = tk.BooleanVar(value=False)
        tk.Checkbutton(
            editor_panel, text="Pin this memory (always include it)",
            variable=pinned_var, bg=BG, fg=TEXT, activebackground=BG,
            activeforeground=ACCENT, selectcolor=PANEL, font=("Segoe UI", 8),
            bd=0, highlightthickness=0,
        ).grid(row=4, column=0, sticky="w", pady=(8, 0))

        records: list[dict[str, Any]] = []
        selected_id: str | None = None

        def refresh(select_id: str | None = None) -> None:
            nonlocal selected_id
            query = search_var.get().strip()
            records[:] = vault.search(query, limit=MAX_DISPLAY_MESSAGES) if query else vault.list()
            listing.delete(0, "end")
            for item in records:
                marker = "★ " if item.get("pinned") else ""
                preview = " ".join(str(item.get("content", "")).split())
                listing.insert("end", f"{marker}[{item.get('category', 'General')}] {preview[:42]}")
            if select_id:
                for index, item in enumerate(records):
                    if item["id"] == select_id:
                        listing.selection_set(index)
                        listing.activate(index)
                        load_selected()
                        return
            selected_id = None

        def load_selected(_event=None) -> None:
            nonlocal selected_id
            selection = listing.curselection()
            if not selection or selection[0] >= len(records):
                return
            item = records[selection[0]]
            selected_id = str(item["id"])
            category_var.set(str(item.get("category", "General")))
            editor.delete("1.0", "end")
            editor.insert("1.0", str(item.get("content", "")))
            pinned_var.set(bool(item.get("pinned", False)))
            status.configure(text="Memory selected. Edit it and save changes.", fg=MUTED)

        def new_memory() -> None:
            nonlocal selected_id
            selected_id = None
            listing.selection_clear(0, "end")
            category_var.set("General")
            editor.delete("1.0", "end")
            pinned_var.set(False)
            editor.focus_set()
            status.configure(text="New memory · nothing is stored until you save it.", fg=ACCENT)

        def save_memory() -> None:
            nonlocal selected_id
            content = editor.get("1.0", "end-1c").strip()
            try:
                if selected_id:
                    saved = vault.update(
                        selected_id, content, category_var.get() or "General", pinned_var.get(),
                    )
                    if saved is None:
                        saved = vault.add(content, category_var.get() or "General", pinned_var.get())
                else:
                    saved = vault.add(content, category_var.get() or "General", pinned_var.get())
                selected_id = str(saved["id"])
                refresh(selected_id)
                status.configure(text="Memory saved on this PC. Relevant chats can now use it.", fg=SUCCESS)
            except (OSError, ValueError) as error:
                messagebox.showerror("Could not save memory", str(error), parent=window)

        def delete_memory() -> None:
            nonlocal selected_id
            if not selected_id:
                status.configure(text="Select a saved memory to delete.", fg=MUTED)
                return
            if not messagebox.askyesno("Delete memory", "Delete this saved memory from this PC?", parent=window):
                return
            if vault.delete(selected_id):
                new_memory()
                refresh()
                status.configure(text="Memory deleted from this PC.", fg=SUCCESS)

        listing.bind("<<ListboxSelect>>", load_selected)
        search_var.trace_add("write", lambda *_args: refresh())
        buttons = tk.Frame(window, bg=BG)
        buttons.grid(row=3, column=0, sticky="ew", padx=18, pady=(0, 8))
        tk.Button(buttons, text="New", command=new_memory, bg=PANEL_LIGHT, fg=TEXT,
                  relief="flat", bd=0, padx=12, pady=8).pack(side="left")
        tk.Button(buttons, text="Delete", command=delete_memory, bg=PANEL_LIGHT, fg=TEXT,
                  relief="flat", bd=0, padx=12, pady=8).pack(side="left", padx=(7, 0))
        tk.Button(buttons, text="Save memory", command=save_memory, bg=ACCENT, fg="#06202C",
                  relief="flat", bd=0, padx=14, pady=8).pack(side="right")
        status = tk.Label(
            window, text="Memory stays local. Nothing is saved automatically from your conversations.",
            bg=BG, fg=MUTED, font=("Segoe UI", 8),
        )
        status.grid(row=4, column=0, sticky="w", padx=18, pady=(0, 14))
        refresh()
        self._apply_theme_tree(window, THEMES[self.theme_name])
        search_entry.focus_set()

    def open_notes_manager(self) -> None:
        """Manage persistent local text notes using the existing snippet store."""
        manager = workspace.SnippetManager()
        window = tk.Toplevel(self.root)
        window.title("J.A.R.V.I.S. — Quick Notes")
        window.geometry("760x540")
        window.minsize(560, 400)
        window.configure(bg=BG)
        window.transient(self.root)
        tk.Label(window, text="QUICK NOTES  ·  STORED LOCALLY", bg=BG, fg=ACCENT,
                 font=("Segoe UI", 9, "bold")).pack(anchor="w", padx=18, pady=(16, 8))
        search_var = tk.StringVar()
        search_entry = tk.Entry(window, textvariable=search_var, bg=PANEL_LIGHT, fg=TEXT,
                                insertbackground=TEXT, relief="flat", font=("Segoe UI", 9))
        search_entry.pack(fill="x", padx=18, pady=(0, 10), ipady=5)
        search_entry.insert(0, "")
        body = tk.Frame(window, bg=BG)
        body.pack(fill="both", expand=True, padx=18, pady=(0, 12))
        body.grid_columnconfigure(1, weight=1)
        body.grid_rowconfigure(0, weight=1)
        listing = tk.Listbox(body, width=24, bg=PANEL, fg=TEXT, selectbackground=BLUE_DARK,
                             relief="flat", highlightthickness=1, highlightbackground=BORDER)
        listing.grid(row=0, column=0, sticky="nsew", padx=(0, 12))
        editor = tk.Text(body, bg=PANEL_LIGHT, fg=TEXT, insertbackground=TEXT,
                         wrap="word", relief="flat", font=("Segoe UI", 10), padx=10, pady=10)
        editor.grid(row=0, column=1, sticky="nsew")
        name_var = tk.StringVar()
        tk.Label(window, text="NOTE TITLE", bg=BG, fg=MUTED, font=("Segoe UI", 8, "bold")).pack(anchor="w", padx=18, pady=(0, 4))
        name_entry = tk.Entry(window, textvariable=name_var, bg=PANEL_LIGHT, fg=TEXT,
                              insertbackground=TEXT, relief="flat", font=("Segoe UI", 10))
        name_entry.pack(fill="x", padx=18, pady=(0, 10), ipady=5)
        records: list[dict[str, Any]] = []

        def load_selected(_event=None) -> None:
            selection = listing.curselection()
            if not selection or selection[0] >= len(records):
                return
            item = records[selection[0]]
            name_var.set(str(item.get("name", "")))
            editor.delete("1.0", "end")
            editor.insert("1.0", str(item.get("content", "")))

        def refresh(select_name: str | None = None) -> None:
            needle = search_var.get().strip().casefold()
            all_records = sorted(manager.list(), key=lambda item: str(item.get("name", "")).casefold())
            records[:] = [item for item in all_records if not needle or needle in str(item.get("name", "")).casefold() or needle in str(item.get("content", "")).casefold()]
            listing.delete(0, "end")
            for item in records:
                listing.insert("end", str(item.get("name", "Untitled")))
            if select_name:
                for index, item in enumerate(records):
                    if item.get("name") == select_name.casefold():
                        listing.selection_set(index)
                        load_selected()
                        break

        def save_note() -> None:
            try:
                saved = manager.save(name_var.get(), editor.get("1.0", "end-1c"))
                refresh(saved.get("name"))
                status.configure(text="Note saved locally.", fg=SUCCESS)
            except (OSError, ValueError) as error:
                messagebox.showerror("Could not save note", str(error), parent=window)

        def delete_note() -> None:
            name = name_var.get().strip()
            if name and manager.delete(name):
                name_var.set("")
                editor.delete("1.0", "end")
                refresh()
                status.configure(text="Note deleted.", fg=ACCENT)

        listing.bind("<<ListboxSelect>>", load_selected)
        search_var.trace_add("write", lambda *_args: refresh())
        actions = tk.Frame(window, bg=BG)
        actions.pack(fill="x", padx=18, pady=(0, 6))
        tk.Button(actions, text="New note", command=lambda: (name_var.set(""), editor.delete("1.0", "end"), name_entry.focus_set()),
                  bg=PANEL_LIGHT, fg=TEXT, relief="flat", bd=0, padx=12, pady=8).pack(side="left")
        tk.Button(actions, text="Delete", command=delete_note, bg=PANEL_LIGHT, fg=TEXT,
                  relief="flat", bd=0, padx=12, pady=8).pack(side="left", padx=6)
        tk.Button(actions, text="Save note", command=save_note, bg=ACCENT, fg="#06202C",
                  relief="flat", bd=0, padx=14, pady=8).pack(side="right")
        status = tk.Label(window, text="Notes stay on this PC and survive app updates.",
                          bg=BG, fg=MUTED, font=("Segoe UI", 8))
        status.pack(anchor="w", padx=18, pady=(0, 14))
        refresh()
        self._apply_theme_tree(window, THEMES[self.theme_name])

    def open_reminders_manager(self) -> None:
        """Create, review and dismiss local reminders from a dedicated screen."""
        manager = workspace.ReminderManager()
        window = tk.Toplevel(self.root)
        window.title("J.A.R.V.I.S. — Reminders")
        window.geometry("650x480")
        window.minsize(480, 360)
        window.configure(bg=BG)
        window.transient(self.root)
        tk.Label(window, text="REMINDERS  ·  LOCAL TO THIS PC", bg=BG, fg=ACCENT,
                 font=("Segoe UI", 9, "bold")).pack(anchor="w", padx=18, pady=(16, 8))
        title_var = tk.StringVar()
        tk.Label(window, text="REMINDER", bg=BG, fg=MUTED, font=("Segoe UI", 8, "bold")).pack(anchor="w", padx=18, pady=(0, 4))
        due_var = tk.StringVar(value=(datetime.datetime.now().astimezone() + datetime.timedelta(hours=1)).strftime("%Y-%m-%d %H:%M"))
        tk.Entry(window, textvariable=title_var, bg=PANEL_LIGHT, fg=TEXT,
                 insertbackground=TEXT, relief="flat", font=("Segoe UI", 10)).pack(fill="x", padx=18, pady=(0, 8), ipady=6)
        tk.Label(window, text="DUE DATE / TIME (LOCAL)", bg=BG, fg=MUTED, font=("Segoe UI", 8, "bold")).pack(anchor="w", padx=18, pady=(0, 4))
        tk.Entry(window, textvariable=due_var, bg=PANEL_LIGHT, fg=TEXT,
                 insertbackground=TEXT, relief="flat", font=("Segoe UI", 10)).pack(fill="x", padx=18, pady=(0, 8), ipady=6)
        tk.Label(window, text="Due date/time (local): YYYY-MM-DD HH:MM", bg=BG, fg=MUTED,
                 font=("Segoe UI", 8)).pack(anchor="w", padx=18, pady=(0, 8))
        listing = tk.Listbox(window, bg=PANEL, fg=TEXT, selectbackground=BLUE_DARK,
                             relief="flat", highlightthickness=1, highlightbackground=BORDER)
        listing.pack(fill="both", expand=True, padx=18, pady=(0, 10))
        rows: list[dict[str, Any]] = []

        def refresh() -> None:
            rows[:] = sorted(manager.list(), key=lambda item: str(item.get("due", "")))
            listing.delete(0, "end")
            for item in rows:
                state = "Done" if item.get("dismissed") else "Pending"
                listing.insert("end", f"{state}  ·  {item.get('due', '')[:16]}  ·  {item.get('title', '')}")

        def add_reminder() -> None:
            try:
                parsed = datetime.datetime.strptime(due_var.get().strip(), "%Y-%m-%d %H:%M")
                local_due = parsed.astimezone().isoformat(timespec="minutes")
                manager.add(title_var.get(), local_due)
                title_var.set("")
                refresh()
                status.configure(text="Reminder saved. It will alert while J.A.R.V.I.S. is running.", fg=SUCCESS)
            except (ValueError, OSError) as error:
                messagebox.showerror("Invalid reminder", "Enter reminder text and a valid local date/time in YYYY-MM-DD HH:MM format.", parent=window)

        def dismiss_selected() -> None:
            selection = listing.curselection()
            if selection and selection[0] < len(rows):
                item = rows[selection[0]]
                if not item.get("dismissed"):
                    manager.dismiss(str(item["id"]))
                    refresh()
                    status.configure(text="Reminder dismissed.", fg=ACCENT)

        def delete_selected() -> None:
            selection = listing.curselection()
            if selection and selection[0] < len(rows):
                manager.store.delete(str(rows[selection[0]]["id"]))
                refresh()
                status.configure(text="Reminder deleted.", fg=ACCENT)

        actions = tk.Frame(window, bg=BG)
        actions.pack(fill="x", padx=18, pady=(0, 8))
        tk.Button(actions, text="Add reminder", command=add_reminder, bg=ACCENT, fg="#06202C",
                  relief="flat", bd=0, padx=14, pady=8).pack(side="left")
        tk.Button(actions, text="Dismiss selected", command=dismiss_selected, bg=PANEL_LIGHT, fg=TEXT,
                  relief="flat", bd=0, padx=12, pady=8).pack(side="left", padx=6)
        tk.Button(actions, text="Delete selected", command=delete_selected, bg=PANEL_LIGHT, fg=TEXT,
                  relief="flat", bd=0, padx=12, pady=8).pack(side="left")
        status = tk.Label(window, text="Reminders are checked every 30 seconds while J.A.R.V.I.S. is open.",
                          bg=BG, fg=MUTED, font=("Segoe UI", 8))
        status.pack(anchor="w", padx=18, pady=(0, 12))
        refresh()
        self._apply_theme_tree(window, THEMES[self.theme_name])

    def export_chat(self) -> None:
        if not self.history:
            return
        destination = filedialog.asksaveasfilename(
            title="Export J.A.R.V.I.S. conversation",
            defaultextension=".md",
            filetypes=[("Markdown files", "*.md"), ("Text files", "*.txt"), ("JSON conversation", "*.json")],
            initialfile="jarvis_conversation.md",
        )
        if not destination:
            return
        suffix = Path(destination).suffix.casefold()
        if suffix == ".json":
            export_text = json.dumps(
                _conversation_export_payload(self.conversation_id, self.transcript),
                ensure_ascii=False, indent=2,
            )
        else:
            markdown = suffix == ".md"
            lines = ["# J.A.R.V.I.S. Conversation" if markdown else "J.A.R.V.I.S. Conversation",
                     f"Exported: {datetime.datetime.now().astimezone().isoformat(timespec='seconds')}", ""]
            for role, raw_content in list(self.transcript):
                if role not in {"user", "assistant"}:
                    continue
                content = str(raw_content).strip()
                if content:
                    heading = "You" if role == "user" else "J.A.R.V.I.S."
                    lines.extend([f"## {heading}" if markdown else heading, content, ""])
            export_text = "\n".join(lines)
        try:
            Path(destination).write_text(export_text, encoding="utf-8")
            self.status_label.configure(text=f"Conversation exported to {destination}", fg=ACCENT)
        except OSError as error:
            assistant.log_error("Conversation export failed.", error)
            messagebox.showerror("Export failed", str(error))

    def _refresh_model_manager(self, listbox: tk.Listbox, status_label: tk.Label) -> None:
        """Refresh the model-manager list without blocking the Tk event loop."""
        def worker() -> None:
            try:
                models = model_manager.list_models()
                error_text = ""
            except Exception as error:
                models = []
                error_text = str(error)
            self.events.put(("model_manager_list", (listbox, status_label, models, error_text)))

        threading.Thread(target=worker, name="JARVIS-Model-Refresh", daemon=True).start()

    def open_model_manager(self, parent: tk.Misc | None = None, on_model_selected=None) -> None:
        """Open the built-in Ollama model manager for downloading and managing models."""
        if self.closing:
            return
        existing = getattr(self, "model_manager_window", None)
        try:
            if existing is not None and existing.winfo_exists():
                existing.lift()
                existing.focus_force()
                return
        except tk.TclError:
            pass

        owner = parent or self.root
        palette = THEMES[self.theme_name]
        window = tk.Toplevel(owner)
        self.model_manager_window = window
        window.title("J.A.R.V.I.S. · AI Model Manager")
        window.geometry("760x610")
        window.minsize(660, 540)
        window.configure(bg=BG)
        window.transient(owner)
        try:
            window.grab_set()
        except tk.TclError:
            pass

        header = tk.Frame(window, bg=SIDEBAR, highlightbackground=BORDER, highlightthickness=1)
        header.pack(fill="x", padx=18, pady=(18, 12))
        tk.Label(header, text="AI MODEL MANAGER", bg=SIDEBAR, fg=ACCENT,
                 font=("Segoe UI", 9, "bold")).pack(anchor="w", padx=16, pady=(13, 3))
        tk.Label(header, text="Choose, download and manage your local Ollama models.",
                 bg=SIDEBAR, fg=TEXT, font=("Segoe UI", 12, "bold")).pack(anchor="w", padx=16, pady=(0, 12))

        body = tk.Frame(window, bg=BG)
        body.pack(fill="both", expand=True, padx=18, pady=(0, 10))
        left = tk.Frame(body, bg=PANEL, highlightbackground=BORDER, highlightthickness=1)
        left.pack(side="left", fill="both", expand=True, padx=(0, 10))
        right = tk.Frame(body, bg=PANEL, highlightbackground=BORDER, highlightthickness=1, width=270)
        right.pack(side="right", fill="y")
        right.pack_propagate(False)

        tk.Label(left, text="INSTALLED MODELS", bg=PANEL, fg=ACCENT,
                 font=("Segoe UI", 9, "bold")).pack(anchor="w", padx=14, pady=(14, 7))
        list_frame = tk.Frame(left, bg=PANEL)
        list_frame.pack(fill="both", expand=True, padx=12, pady=(0, 8))
        model_list = tk.Listbox(
            list_frame, bg=PANEL_LIGHT, fg=TEXT, selectbackground=BLUE_DARK,
            selectforeground=TEXT, highlightthickness=1, highlightbackground=BORDER,
            relief="flat", activestyle="none", font=("Segoe UI", 9),
            exportselection=False,
        )
        model_list.pack(side="left", fill="both", expand=True)
        model_scroll = ttk.Scrollbar(list_frame, orient="vertical", command=model_list.yview)
        model_scroll.pack(side="right", fill="y")
        model_list.configure(yscrollcommand=model_scroll.set)
        model_list.model_names = []
        model_status = tk.Label(left, text="Connecting to Ollama…", bg=PANEL, fg=MUTED,
                                 font=("Segoe UI", 8), wraplength=410, justify="left")
        model_status.pack(anchor="w", padx=14, pady=(0, 12))
        tk.Button(left, text="Refresh installed models", command=lambda: self._refresh_model_manager(model_list, model_status),
                  bg=PANEL_LIGHT, fg=TEXT, activebackground=BORDER, relief="flat",
                  padx=12, pady=8, cursor="hand2").pack(anchor="w", padx=14, pady=(0, 14))

        tk.Label(right, text="ADD A MODEL", bg=PANEL, fg=ACCENT,
                 font=("Segoe UI", 9, "bold")).pack(anchor="w", padx=14, pady=(14, 8))
        tk.Label(right, text="Popular choices", bg=PANEL, fg=TEXT,
                 font=("Segoe UI", 9, "bold")).pack(anchor="w", padx=14)
        catalogue_labels = [f"{item['label']}  ·  {item['name']}" for item in model_manager.MODEL_CATALOGUE]
        catalogue_var = tk.StringVar(value=catalogue_labels[0])
        catalogue_combo = ttk.Combobox(
            right, textvariable=catalogue_var, values=catalogue_labels,
            state="readonly", style="Jarvis.TCombobox", width=29,
        )
        catalogue_combo.pack(fill="x", padx=14, pady=(5, 10))
        tk.Label(right, text="Or enter any Ollama model tag", bg=PANEL, fg=TEXT,
                 font=("Segoe UI", 9, "bold")).pack(anchor="w", padx=14)
        custom_var = tk.StringVar()
        custom_entry = tk.Entry(right, textvariable=custom_var, bg=PANEL_LIGHT, fg=TEXT,
                                insertbackground=ACCENT, relief="flat", font=("Segoe UI", 9))
        custom_entry.pack(fill="x", padx=14, pady=(5, 10), ipady=7)
        tk.Label(right, text="Model downloads can be several GB. They are stored by Ollama and are kept when J.A.R.V.I.S. updates.",
                 bg=PANEL, fg=MUTED, font=("Segoe UI", 8), wraplength=230,
                 justify="left").pack(anchor="w", padx=14, pady=(0, 10))
        progress = ttk.Progressbar(right, mode="determinate", maximum=100, value=0,
                                   style="Jarvis.Horizontal.TProgressbar")
        progress.pack(fill="x", padx=14, pady=(3, 5))
        progress_status = tk.Label(right, text="Ready", bg=PANEL, fg=MUTED,
                                   font=("Segoe UI", 8), wraplength=230, justify="left")
        progress_status.pack(anchor="w", padx=14, pady=(0, 8))

        def selected_tag() -> str | None:
            selection = model_list.curselection()
            if not selection:
                return None
            index = int(selection[0])
            names = getattr(model_list, "model_names", [])
            return names[index] if 0 <= index < len(names) else None

        def start_pull() -> None:
            typed = custom_var.get().strip()
            if typed:
                tag = typed
            else:
                label = catalogue_var.get()
                tag = next((item["name"] for item, display in zip(model_manager.MODEL_CATALOGUE, catalogue_labels) if display == label), "")
            try:
                tag = model_manager.validate_model_tag(tag)
            except ValueError as error:
                messagebox.showwarning("Invalid model tag", str(error), parent=window)
                return
            download_button.configure(state="disabled")
            progress.configure(mode="indeterminate")
            progress.start(12)
            progress_status.configure(text=f"Preparing download: {tag}")

            def worker() -> None:
                error_text = ""
                try:
                    model_manager.pull_model(
                        tag,
                        progress_callback=lambda info: self.events.put((
                            "model_manager_progress", (
                                window, progress, progress_status,
                                info.get("percent", 0),
                                f"{info.get('status', 'Downloading')} · {model_manager.format_bytes(info.get('completed', 0))} / {model_manager.format_bytes(info.get('total', 0))}",
                            )
                        )),
                    )
                except Exception as error:
                    error_text = str(error)
                self.events.put(("model_manager_done", (window, progress, progress_status, model_list, model_status, download_button, tag, error_text)))

            try:
                threading.Thread(target=worker, name="JARVIS-Model-Download", daemon=True).start()
            except RuntimeError as error:
                progress.stop()
                download_button.configure(state="normal")
                progress_status.configure(text=f"Could not start download: {error}")

        def use_selected() -> None:
            tag = selected_tag()
            if not tag:
                messagebox.showinfo("Select a model", "Select an installed model first.", parent=window)
                return
            try:
                if callable(on_model_selected):
                    # When opened from Settings, defer persistence until the
                    # parent Settings dialog's Save button is pressed.
                    on_model_selected(tag)
                    progress_status.configure(text=f"{tag} selected. Press Save in Assistant Settings to apply it.")
                else:
                    assistant.set_model_name(tag)
                    self.snapshot_model_value.configure(text=tag)
                    self.snapshot_context_value.configure(text=f"{assistant.get_num_ctx():,} context tokens · On-device")
                    self.hero_model_label.configure(text=tag)
                    self.hero_context_label.configure(text=f"{assistant.get_num_ctx():,} context")
                    progress_status.configure(text=f"{tag} is now the active assistant model.")
            except Exception as error:
                messagebox.showerror("Could not select model", str(error), parent=window)

        def remove_selected() -> None:
            tag = selected_tag()
            if not tag:
                messagebox.showinfo("Select a model", "Select an installed model first.", parent=window)
                return
            if tag.casefold() == assistant.get_model_name().casefold():
                messagebox.showwarning("Model is in use", "Choose a different active model before deleting this one.", parent=window)
                return
            if not messagebox.askyesno("Delete model", f"Delete {tag} from Ollama? This removes its local model files.", parent=window):
                return
            progress_status.configure(text=f"Deleting {tag}…")

            def worker() -> None:
                error_text = ""
                try:
                    model_manager.delete_model(tag)
                except Exception as error:
                    error_text = str(error)
                self.events.put(("model_manager_delete_done", (model_list, progress_status, tag, error_text)))
            threading.Thread(target=worker, name="JARVIS-Model-Delete", daemon=True).start()

        actions = tk.Frame(right, bg=PANEL)
        actions.pack(fill="x", padx=14, pady=(4, 14))
        download_button = tk.Button(actions, text="Download model", command=start_pull,
                                    bg=ACCENT, fg="#07151B", activebackground=ACCENT,
                                    relief="flat", padx=12, pady=9, cursor="hand2")
        download_button.pack(fill="x", pady=(0, 7))
        tk.Button(actions, text="Use selected model", command=use_selected,
                  bg=BLUE_DARK, fg=TEXT, activebackground=BLUE,
                  relief="flat", padx=12, pady=8, cursor="hand2").pack(fill="x", pady=(0, 7))
        tk.Button(actions, text="Delete selected model", command=remove_selected,
                  bg=PANEL_LIGHT, fg=TEXT, activebackground=BORDER,
                  relief="flat", padx=12, pady=8, cursor="hand2").pack(fill="x")

        def close_manager() -> None:
            try:
                window.grab_release()
                window.destroy()
            except tk.TclError:
                pass
            self.model_manager_window = None
            if parent is not None:
                try:
                    parent.grab_set()
                except tk.TclError:
                    pass

        window.protocol("WM_DELETE_WINDOW", close_manager)
        window.bind("<Escape>", lambda _event: close_manager())
        self._apply_theme_tree(window, THEMES[self.theme_name])
        self._refresh_model_manager(model_list, model_status)

    def open_settings(self) -> None:
        if self.busy:
            messagebox.showinfo("Assistant busy", "Wait until the current response has finished before changing settings.")
            return
        dialog = tk.Toplevel(self.root)
        dialog.title("J.A.R.V.I.S. settings")
        dialog.configure(bg=BG)
        dialog.geometry("580x720")
        dialog.minsize(520, 620)
        dialog.resizable(True, True)
        dialog.transient(self.root)
        dialog.grab_set()
        settings_tabs = ttk.Notebook(dialog, style="Jarvis.TNotebook")
        settings_tabs.pack(fill="both", expand=True, padx=14, pady=(14, 8))
        appearance_tab = tk.Frame(settings_tabs, bg=BG)
        ai_tab = tk.Frame(settings_tabs, bg=BG)
        timer_tab = tk.Frame(settings_tabs, bg=BG)
        settings_tabs.add(appearance_tab, text="Appearance")
        settings_tabs.add(ai_tab, text="AI & model")
        settings_tabs.add(timer_tab, text="Timer & sound")
        original_theme = self.theme_name
        theme_var = tk.StringVar(value=THEME_NAMES.get(self.theme_name, THEME_NAMES["midnight"]))
        tk.Label(appearance_tab, text="Appearance theme", bg=BG, fg=TEXT, font=("Segoe UI", 10, "bold")).pack(anchor="w", padx=18, pady=(18, 5))
        theme_combo = ttk.Combobox(
            appearance_tab, textvariable=theme_var, values=tuple(THEME_NAMES.values()),
            state="readonly", width=36, style="Jarvis.TCombobox",
        )
        theme_combo.pack(fill="x", padx=18, pady=(0, 4), ipady=4)
        theme_hint = tk.Label(
            appearance_tab, text="Preview themes instantly. Save to keep your choice next time.",
            bg=BG, fg=MUTED, font=("Segoe UI", 8), wraplength=360, justify="left",
        )
        theme_hint.pack(anchor="w", padx=18, pady=(0, 13))

        def preview_theme(_event=None) -> None:
            selected = THEME_LABEL_TO_KEY.get(theme_var.get(), original_theme)
            self.apply_theme(selected)

        theme_combo.bind("<<ComboboxSelected>>", preview_theme)
        tk.Label(ai_tab, text="Ollama model", bg=BG, fg=TEXT, font=("Segoe UI", 10, "bold")).pack(anchor="w", padx=18, pady=(0, 5))
        model_var = tk.StringVar(value=assistant.get_model_name())
        model_combo = ttk.Combobox(
            ai_tab,
            textvariable=model_var,
            values=assistant.MODEL_SUGGESTIONS,
            width=36,
            style="Jarvis.TCombobox",
        )
        model_combo.pack(fill="x", padx=18, pady=(0, 6), ipady=4)
        tk.Label(
            ai_tab,
            text="Recommended for this PC: gemma4:e2b. Choose a model already installed in Ollama; you can also type another exact model tag.",
            bg=BG, fg=MUTED, font=("Segoe UI", 8), wraplength=360, justify="left",
        ).pack(anchor="w", padx=18, pady=(0, 7))

        model_hint = tk.Label(ai_tab, text="Installed model list has not been refreshed yet.", bg=BG, fg=MUTED, font=("Segoe UI", 8), wraplength=360, justify="left")
        model_hint.pack(anchor="w", padx=18, pady=(0, 8))

        def refresh_models() -> None:
            model_hint.configure(text="Checking installed Ollama models…")

            def worker() -> None:
                try:
                    models = assistant.ensure_ollama_available(timeout=12.0)
                    error_text = ""
                except Exception as error:
                    models = []
                    error_text = f"Could not read Ollama models: {error}"
                self.events.put(("model_list", (model_combo, model_hint, models, error_text)))

            model_worker = threading.Thread(target=worker, name="JARVIS-Model-List", daemon=True)
            try:
                model_worker.start()
            except RuntimeError as error:
                assistant.log_error("Could not start installed-model discovery.", error)
                model_hint.configure(text="Could not start model discovery. Check jarvis.log for details.")

        model_actions = tk.Frame(ai_tab, bg=BG)
        model_actions.pack(fill="x", padx=18, pady=(0, 14))
        tk.Button(
            model_actions, text="Refresh installed models", command=refresh_models,
            bg=PANEL_LIGHT, fg=TEXT, relief="flat", padx=10, pady=5,
        ).pack(side="left")
        tk.Button(
            model_actions, text="Manage / download models…",
            command=lambda: self.open_model_manager(parent=dialog, on_model_selected=model_var.set),
            bg=BLUE_DARK, fg=TEXT, activebackground=BLUE,
            relief="flat", padx=10, pady=5, cursor="hand2",
        ).pack(side="left", padx=(8, 0))

        tk.Label(ai_tab, text="Context window", bg=BG, fg=TEXT, font=("Segoe UI", 10, "bold")).pack(anchor="w", padx=18, pady=(0, 5))
        context_var = tk.StringVar(value=str(assistant.get_num_ctx()))
        context_combo = ttk.Combobox(
            ai_tab, textvariable=context_var,
            values=tuple(str(value) for value in assistant.SUPPORTED_CONTEXT_SIZES),
            state="readonly", width=14, style="Jarvis.TCombobox",
        )
        context_combo.pack(anchor="w", padx=18, pady=(0, 6))
        tk.Label(
            ai_tab,
            text="8,192 is the recommended balance for 16 GB RAM. Lower values can reduce memory use; higher values allow longer conversations but need more memory.",
            bg=BG, fg=MUTED, font=("Segoe UI", 8), wraplength=360, justify="left",
        ).pack(anchor="w", padx=18, pady=(0, 14))

        timer_sound_var = tk.BooleanVar(value=bool(assistant.load_settings().get("timer_sound_enabled", True)))
        alarm_sounds = assistant.list_timer_alarm_sounds()
        selected_alarm = assistant.load_settings().get("timer_sound_id", "classic")
        alarm_labels = {item["id"]: item["name"] + " · " + item["kind"] for item in alarm_sounds}
        alarm_label_to_id = {value: key for key, value in alarm_labels.items()}
        alarm_var = tk.StringVar(value=alarm_labels.get(selected_alarm, alarm_labels.get("classic", "Classic J.A.R.V.I.S. · Built-in")))
        timer_sound_row = tk.Frame(timer_tab, bg=BG)
        timer_sound_row.pack(fill="x", padx=18, pady=(0, 14))
        tk.Checkbutton(
            timer_sound_row, text="Play a custom 10-second alarm when a timer finishes",
            variable=timer_sound_var, bg=BG, fg=TEXT, activebackground=BG,
            activeforeground=TEXT, selectcolor=PANEL, font=("Segoe UI", 9),
            relief="flat", highlightthickness=0,
        ).pack(side="left", anchor="w")
        tk.Label(timer_tab, text="Timer alarm sound", bg=BG, fg=TEXT, font=("Segoe UI", 10, "bold")).pack(anchor="w", padx=18, pady=(0, 5))
        alarm_combo = ttk.Combobox(timer_tab, textvariable=alarm_var, values=tuple(alarm_labels.values()), state="readonly", width=36, style="Jarvis.TCombobox")
        alarm_combo.pack(fill="x", padx=18, pady=(0, 7), ipady=4)

        def refresh_alarm_choices(choose_id: str | None = None) -> None:
            nonlocal alarm_sounds, alarm_labels, alarm_label_to_id
            alarm_sounds = assistant.list_timer_alarm_sounds()
            alarm_labels = {item["id"]: item["name"] + " · " + item["kind"] for item in alarm_sounds}
            alarm_label_to_id = {value: key for key, value in alarm_labels.items()}
            alarm_combo.configure(values=tuple(alarm_labels.values()))
            if choose_id in alarm_labels:
                alarm_var.set(alarm_labels[choose_id])
            elif alarm_var.get() not in alarm_label_to_id:
                alarm_var.set(alarm_labels.get("classic", "Classic J.A.R.V.I.S. · Built-in"))

        def preview_selected_alarm() -> None:
            sound_id = alarm_label_to_id.get(alarm_var.get())
            if not sound_id:
                messagebox.showwarning("Choose an alarm", "Select an alarm sound first.", parent=dialog)
            elif assistant.get_active_timer_count():
                messagebox.showinfo("Preview unavailable", "Previews are paused while a timer is counting down or an alarm is playing.", parent=dialog)
            elif not assistant.preview_timer_alarm_sound(sound_id):
                messagebox.showerror("Preview failed", "J.A.R.V.I.S. could not start this audio file. Check the MP3 and see the application log for playback details.", parent=dialog)

        def import_alarm() -> None:
            filename = filedialog.askopenfilename(parent=dialog, title="Import a timer alarm", filetypes=[("Audio files", "*.wav *.mp3"), ("WAV audio", "*.wav"), ("MP3 audio", "*.mp3")])
            if not filename:
                return
            try:
                item = assistant.import_timer_alarm_sound(filename)
                refresh_alarm_choices(item["id"])
            except (OSError, ValueError) as error:
                messagebox.showerror("Could not import alarm", str(error), parent=dialog)

        def remove_alarm() -> None:
            sound_id = alarm_label_to_id.get(alarm_var.get())
            if not sound_id or not sound_id.startswith("custom_"):
                messagebox.showinfo("Built-in alarm", "Built-in sounds cannot be removed. Select an imported sound to remove it.", parent=dialog)
                return
            if not messagebox.askyesno("Remove imported alarm", "Remove this imported sound from this PC?", parent=dialog):
                return
            try:
                assistant.remove_timer_alarm_sound(sound_id)
                refresh_alarm_choices("classic")
            except (OSError, ValueError) as error:
                messagebox.showerror("Could not remove alarm", str(error), parent=dialog)

        alarm_actions = tk.Frame(timer_tab, bg=BG)
        alarm_actions.pack(fill="x", padx=18, pady=(0, 8))
        tk.Button(alarm_actions, text="Preview", command=preview_selected_alarm, bg=PANEL_LIGHT, fg=TEXT, relief="flat", padx=10, pady=5).pack(side="left")
        tk.Button(alarm_actions, text="Import WAV / MP3…", command=import_alarm, bg=BLUE_DARK, fg=TEXT, relief="flat", padx=10, pady=5).pack(side="left", padx=(7, 0))
        tk.Button(alarm_actions, text="Remove imported", command=remove_alarm, bg=PANEL_LIGHT, fg=TEXT, relief="flat", padx=10, pady=5).pack(side="left", padx=(7, 0))
        tk.Label(timer_tab, text="Four built-in sounds are included. Import WAV or MP3 files; imported sounds are stored in your Windows user-data folder, so app updates keep them. Previews are disabled while timers are active. Timer alarms play for ten seconds.", bg=BG, fg=MUTED, font=("Segoe UI", 8), wraplength=360, justify="left").pack(anchor="w", padx=18, pady=(0, 10))

        timer_sound_actions = tk.Frame(timer_tab, bg=BG)
        timer_sound_actions.pack(fill="x", padx=18, pady=(0, 14))
        tk.Button(timer_sound_actions, text="Test 10-second alarm", command=lambda: assistant.test_timer_alarm_sound(), bg=PANEL_LIGHT, fg=TEXT, activebackground=BORDER, relief="flat", padx=10, pady=5, cursor="hand2").pack(side="left")
        tk.Button(timer_sound_actions, text="Stop sound", command=assistant.stop_timer_sound, bg=PANEL_LIGHT, fg=TEXT, activebackground=BORDER, relief="flat", padx=10, pady=5, cursor="hand2").pack(side="left", padx=(8, 0))

        def save_and_close() -> None:
            try:
                chosen, context_size = assistant.set_runtime_preferences(model_var.get(), int(context_var.get()))
            except (ValueError, OSError) as error:
                messagebox.showerror("Could not save settings", str(error), parent=dialog)
                return
            try:
                assistant.save_settings(
                    theme=self.theme_name,
                    timer_sound_enabled=timer_sound_var.get(),
                    timer_sound_id=alarm_label_to_id.get(alarm_var.get(), "classic"),
                )
                assistant.set_timer_sound_enabled(timer_sound_var.get(), persist=False)
                assistant.set_timer_alarm_sound(alarm_label_to_id.get(alarm_var.get(), "classic"), persist=False)
            except (ValueError, OSError) as error:
                messagebox.showerror("Could not save settings", str(error), parent=dialog)
                return
            self.snapshot_model_value.configure(text=chosen)
            self.snapshot_context_value.configure(text=f"{context_size:,} context tokens · On-device")
            self.hero_model_label.configure(text=chosen)
            self.hero_context_label.configure(text=f"{context_size:,} context")
            dialog.destroy()
            self._start_connection_check()

        def cancel_and_restore() -> None:
            self.apply_theme(original_theme)
            try:
                dialog.destroy()
            except tk.TclError:
                pass

        buttons = tk.Frame(dialog, bg=BG)
        buttons.pack(fill="x", padx=18, pady=(0, 18))
        tk.Button(buttons, text="Cancel", command=cancel_and_restore, bg=PANEL_LIGHT, fg=TEXT, relief="flat", padx=14, pady=7).pack(side="right", padx=(6, 0))
        tk.Button(buttons, text="Save", command=save_and_close, bg=ACCENT, fg="#07151B", relief="flat", padx=16, pady=7).pack(side="right")
        dialog.protocol("WM_DELETE_WINDOW", cancel_and_restore)
        self._apply_theme_tree(dialog, THEMES[self.theme_name])
        model_combo.focus_set()
        refresh_models()
        dialog.bind("<Return>", lambda _event: save_and_close())

    def _refresh_system_telemetry(self, *, schedule_next: bool = True) -> None:
        """Refresh live hardware figures on a worker so the UI remains responsive."""
        if self.closing:
            return
        if schedule_next:
            try:
                self.root.after(5000, self._refresh_system_telemetry)
            except tk.TclError:
                self.closing = True
                return
        if self._telemetry_refreshing:
            return
        self._telemetry_refreshing = True
        try:
            self.telemetry_refresh_button.configure(state="disabled", text="…")
        except tk.TclError:
            pass

        def worker() -> None:
            values = _read_windows_system_telemetry()
            self.events.put(("system_telemetry", values))

        thread = threading.Thread(target=worker, name="JARVIS-System-Telemetry", daemon=True)
        try:
            thread.start()
        except RuntimeError as error:
            assistant.log_error("Could not start system telemetry refresh.", error)
            self.events.put(("system_telemetry", {
                "cpu": "Unavailable", "memory": "Unavailable", "disk": "Unavailable",
            }))

    def _start_connection_check(self) -> None:
        if self.closing:
            return
        self.connection_label.configure(text="Checking Ollama…", fg=MUTED)
        self.snapshot_ollama_value.configure(text="Checking…", fg=MUTED)
        worker = threading.Thread(
            target=self._connection_check_worker,
            name="JARVIS-Ollama-Check",
            daemon=True,
        )
        try:
            worker.start()
        except RuntimeError as error:
            assistant.log_error("Could not start the Ollama status check.", error)
            self.events.put(("status", (False, "Ollama status unavailable")))

    def _connection_check_worker(self) -> None:
        status = (False, "Ollama status unavailable · see jarvis.log")
        for attempt in range(3):
            try:
                status = assistant.check_ollama_status()
            except Exception as error:
                assistant.log_error("Ollama status check failed unexpectedly.", error)
                status = (False, "Ollama status unavailable · see jarvis.log")
            # A missing selected model is actionable but does not mean Ollama
            # is offline. Retry only transport/startup failures, not that case.
            if status[0] or "Ollama offline" not in status[1] or attempt == 2:
                break
            self.events.put(("connection_retry", attempt + 2))
            threading.Event().wait(0.75 * (attempt + 1))
        self.events.put(("status", status))

    def open_workspace(self, focus_search: bool = False) -> None:
        """Open the searchable 25-tool workspace / command centre."""
        if self.workspace_window is not None:
            try:
                if self.workspace_window.winfo_exists():
                    self.workspace_window.deiconify()
                    self.workspace_window.lift()
                    if focus_search:
                        self.workspace_search.focus_set()
                    return
            except tk.TclError:
                self.workspace_window = None

        window = tk.Toplevel(self.root)
        self.workspace_window = window
        window.title("J.A.R.V.I.S. — Workspace")
        window.configure(bg=BG)
        window.geometry("1040x760")
        window.minsize(760, 560)
        window.transient(self.root)
        window.protocol("WM_DELETE_WINDOW", lambda: self._close_workspace_window())

        header = tk.Frame(window, bg=BG)
        header.pack(fill="x", padx=28, pady=(24, 16))
        top = tk.Frame(header, bg=BG)
        top.pack(fill="x")
        tk.Label(top, text="Command Centre", bg=BG, fg=TEXT,
                 font=("Segoe UI", 23, "bold")).pack(side="left")
        tk.Label(top, text="30 LOCAL TOOLS", bg=ACCENT_DARK, fg=ACCENT,
                 font=("Segoe UI", 8, "bold"), padx=10, pady=6).pack(side="right")
        tk.Label(header, text="Find a tool, filter by category, then launch an example directly in chat.",
                 bg=BG, fg=MUTED, font=("Segoe UI", 10)).pack(anchor="w", pady=(5, 14))

        controls = tk.Frame(header, bg=BG)
        controls.pack(fill="x")
        self.workspace_search = tk.StringVar()
        search = tk.Entry(controls, textvariable=self.workspace_search, bg=PANEL,
                          fg=TEXT, insertbackground=ACCENT, relief="flat",
                          font=("Segoe UI", 11), highlightthickness=1,
                          highlightbackground=BORDER, highlightcolor=ACCENT)
        search.pack(side="left", fill="x", expand=True, ipady=10, padx=(0, 10))
        search.insert(0, "Search tools, categories or keywords…")
        search.configure(fg=MUTED)
        search.bind("<FocusIn>", lambda _e: self._workspace_search_placeholder(search, True))
        search.bind("<FocusOut>", lambda _e: self._workspace_search_placeholder(search, False))
        category_var = tk.StringVar(value="All categories")
        categories = ["All categories"] + sorted({item["category"] for item in workspace.FEATURE_CATALOG})
        category = ttk.Combobox(controls, textvariable=category_var, values=categories,
                                state="readonly", width=22, style="Jarvis.TCombobox")
        category.pack(side="right", ipady=5)

        content = tk.Frame(window, bg=BG)
        content.pack(fill="both", expand=True, padx=24, pady=(0, 18))
        content.grid_rowconfigure(1, weight=1)
        content.grid_columnconfigure(0, weight=1)
        count_label = tk.Label(content, text=f"{len(workspace.FEATURE_CATALOG)} tools available", bg=BG, fg=MUTED,
                               font=("Segoe UI", 9, "bold"))
        count_label.grid(row=0, column=0, sticky="w", pady=(0, 10))
        grid_shell = tk.Frame(content, bg=BG)
        grid_shell.grid(row=1, column=0, sticky="nsew")
        grid_shell.grid_rowconfigure(0, weight=1)
        grid_shell.grid_columnconfigure(0, weight=1)
        canvas = tk.Canvas(grid_shell, bg=BG, highlightthickness=0, borderwidth=0)
        bar = tk.Scrollbar(
            grid_shell, orient="vertical", command=canvas.yview,
            bg="#143A57", troughcolor=BG, activebackground=ACCENT,
            highlightthickness=0, relief="flat", bd=0, width=9,
        )
        canvas.configure(yscrollcommand=bar.set)
        canvas.grid(row=0, column=0, sticky="nsew")
        bar.grid(row=0, column=1, sticky="ns")
        cards_frame = tk.Frame(canvas, bg=BG)
        card_window = canvas.create_window((0, 0), window=cards_frame, anchor="nw")
        cards_frame.bind("<Configure>", lambda _e: canvas.configure(scrollregion=canvas.bbox("all")))
        canvas.bind_all("<MouseWheel>", self._on_mousewheel)

        def draw_cards(*_args) -> None:
            query = self.workspace_search.get().strip().casefold()
            if query == "search tools, categories or keywords…":
                query = ""
            selected_category = category_var.get()
            matches = [item for item in workspace.FEATURE_CATALOG
                       if (selected_category == "All categories" or item["category"] == selected_category)
                       and (not query or query in " ".join((item["title"], item["description"], item["category"], item["keywords"])).casefold())]
            for child in cards_frame.winfo_children():
                child.destroy()
            count_label.configure(text=f"{len(matches)} of {len(workspace.FEATURE_CATALOG)} tools shown")
            if not matches:
                tk.Label(cards_frame, text="No tools match that search. Try another phrase.",
                         bg=BG, fg=MUTED, font=("Segoe UI", 11)).pack(pady=40)
                self._apply_theme_tree(cards_frame, THEMES[self.theme_name])
                return
            available_width = max(360, canvas.winfo_width())
            columns = 1 if available_width < 820 else 2
            card_wrap = max(240, (available_width // columns) - 64)
            for index, item in enumerate(matches):
                row, col = divmod(index, columns)
                card = tk.Frame(cards_frame, bg=PANEL, highlightbackground=BORDER,
                                highlightthickness=1, padx=16, pady=14)
                card.grid(row=row, column=col, sticky="nsew", padx=7, pady=7)
                cards_frame.grid_columnconfigure(col, weight=1, uniform="workspace")
                title_row = tk.Frame(card, bg=PANEL)
                title_row.pack(fill="x")
                tk.Label(title_row, text=item["title"], bg=PANEL, fg=TEXT,
                         font=("Segoe UI", 11, "bold")).pack(side="left")
                tk.Label(title_row, text=item["category"].upper(), bg=ACCENT_DARK,
                         fg=ACCENT, font=("Segoe UI", 7, "bold"), padx=6, pady=3).pack(side="right")
                tk.Label(card, text=item["description"], bg=PANEL, fg=MUTED,
                         font=("Segoe UI", 9), justify="left", anchor="w",
                         wraplength=card_wrap, height=2).pack(fill="x", pady=(9, 12))
                action_row = tk.Frame(card, bg=PANEL)
                action_row.pack(fill="x")
                tk.Button(action_row, text="Use example  →",
                          command=lambda data=item: self._launch_workspace_feature(data),
                          bg=ACCENT, fg="#07151B", activebackground="#66E5D7",
                          relief="flat", bd=0, font=("Segoe UI", 9, "bold"),
                          padx=12, pady=7, cursor="hand2").pack(side="left")
                tk.Button(action_row, text="Copy command",
                          command=lambda value=item["command"]: self._copy_message(value),
                          bg=PANEL_LIGHT, fg=TEXT, activebackground=BORDER,
                          relief="flat", bd=0, font=("Segoe UI", 9),
                          padx=10, pady=7, cursor="hand2").pack(side="left", padx=(8, 0))
            self._apply_theme_tree(cards_frame, THEMES[self.theme_name])

        def resize_workspace(event: tk.Event) -> None:
            canvas.itemconfigure(card_window, width=event.width)
            draw_cards()

        canvas.bind("<Configure>", resize_workspace)
        self.workspace_search.trace_add("write", draw_cards)
        category_var.trace_add("write", draw_cards)
        draw_cards()
        search.bind("<Return>", lambda _e: "break")
        if focus_search:
            search.focus_set()
        window.bind("<Escape>", lambda _e: self._close_workspace_window())
        window.bind("<Control-k>", lambda _e: search.focus_set())
        self._apply_theme_tree(window, THEMES[self.theme_name])

    @staticmethod
    def _workspace_search_placeholder(entry: tk.Entry, focused: bool) -> None:
        placeholder = "Search tools, categories or keywords…"
        try:
            if focused and entry.get() == placeholder:
                entry.delete(0, "end")
                entry.configure(fg=TEXT)
            elif not focused and not entry.get().strip():
                entry.insert(0, placeholder)
                entry.configure(fg=MUTED)
        except tk.TclError:
            pass

    def _close_workspace_window(self) -> None:
        window = self.workspace_window
        self.workspace_window = None
        if window is not None:
            try:
                window.destroy()
            except tk.TclError:
                pass

    def _launch_workspace_feature(self, feature: dict[str, str]) -> None:
        if feature["id"] == "stopwatch":
            self.open_stopwatch()
            return
        command = feature["command"]
        self.use_quick_action(command)
        self.status_label.configure(text=f"Workspace · {feature['title']}", fg=ACCENT)


    # ----------------------------- Companion features -----------------------------

    def open_character_profile_creator(self) -> None:
        """Create a user-defined response style without changing saved conversations."""
        window = tk.Toplevel(self.root)
        window.title("Create character profile")
        window.configure(bg=BG)
        window.geometry("520x390")
        window.transient(self.root)
        name_var = tk.StringVar()
        tk.Label(window, text="PROFILE NAME", bg=BG, fg=MUTED,
                 font=("Segoe UI", 8, "bold")).pack(anchor="w", padx=18, pady=(18, 4))
        tk.Entry(window, textvariable=name_var, bg=PANEL_LIGHT, fg=TEXT,
                 insertbackground=TEXT, relief="flat").pack(fill="x", padx=18, ipady=7)
        tk.Label(window, text="RESPONSE STYLE INSTRUCTIONS", bg=BG, fg=MUTED,
                 font=("Segoe UI", 8, "bold")).pack(anchor="w", padx=18, pady=(14, 4))
        instructions = tk.Text(window, height=7, bg=PANEL, fg=TEXT, insertbackground=TEXT,
                               relief="flat", wrap="word", padx=10, pady=8)
        instructions.pack(fill="both", expand=True, padx=18)
        instructions.insert("1.0", "Use clear explanations, ask before making assumptions, and keep answers practical.")
        status = tk.Label(window, text="Profiles are stored locally and can be changed at any time.",
                          bg=BG, fg=MUTED, font=("Segoe UI", 8))
        status.pack(anchor="w", padx=18, pady=8)

        def save() -> None:
            try:
                item = self.character_store.add_custom(name_var.get(), instructions.get("1.0", "end-1c"))
                self.character_store.set_active(item["name"])
                status.configure(text=f"Saved and selected: {item['name']}", fg=SUCCESS)
                window.after(500, window.destroy)
                if self.current_view == "voice":
                    self.root.after(600, lambda: self._show_view("voice"))
            except (ValueError, OSError) as error:
                messagebox.showerror("Profile not saved", str(error), parent=window)

        tk.Button(window, text="Save character profile", command=save, bg=ACCENT, fg="#06202C",
                  relief="flat", padx=14, pady=8).pack(anchor="e", padx=18, pady=(0, 16))
        self._apply_theme_tree(window, THEMES[self.theme_name])

    def toggle_cursor_companion(self) -> None:
        """Show or hide a compact, floating prompt bar near the current pointer."""
        existing = self._cursor_companion_window
        if existing is not None:
            try:
                if existing.winfo_exists():
                    if existing.state() == "withdrawn":
                        existing.deiconify()
                        existing.lift()
                        existing.focus_force()
                    else:
                        existing.withdraw()
                    return
            except tk.TclError:
                self._cursor_companion_window = None

        window = tk.Toplevel(self.root)
        self._cursor_companion_window = window
        window.title("J.A.R.V.I.S. · Cursor Companion")
        window.configure(bg=BG)
        window.resizable(False, False)
        window.attributes("-topmost", True)
        pointer_x, pointer_y = self.root.winfo_pointerxy()
        screen_w, screen_h = self.root.winfo_screenwidth(), self.root.winfo_screenheight()
        x, y = companion.cursor_companion_geometry(pointer_x, pointer_y, screen_w, screen_h)
        window.geometry(f"430x132+{x}+{y}")
        window.transient(self.root)

        top = tk.Frame(window, bg=BG)
        top.pack(fill="x", padx=12, pady=(10, 4))
        tk.Label(top, text="J.A.R.V.I.S.  /  QUICK COMPANION", bg=BG, fg=ACCENT,
                 font=("Segoe UI", 8, "bold")).pack(side="left")
        topmost_var = tk.BooleanVar(value=True)

        def set_topmost() -> None:
            try:
                window.attributes("-topmost", bool(topmost_var.get()))
            except tk.TclError:
                pass

        tk.Checkbutton(top, text="Always on top", variable=topmost_var, command=set_topmost,
                       bg=BG, fg=MUTED, activebackground=BG, activeforeground=TEXT,
                       selectcolor=PANEL, font=("Segoe UI", 7), bd=0).pack(side="right")
        prompt_var = tk.StringVar()
        entry = tk.Entry(window, textvariable=prompt_var, bg=PANEL, fg=TEXT,
                         insertbackground=TEXT, relief="flat", font=("Segoe UI", 10))
        entry.pack(fill="x", padx=12, pady=(3, 8), ipady=9)

        def submit(_event=None) -> str:
            text = prompt_var.get().strip()
            if not text:
                return "break"
            if self.busy:
                self.status_label.configure(text="J.A.R.V.I.S. is already working on a request.", fg=MUTED)
                return "break"
            window.withdraw()
            self.input.delete("1.0", "end")
            self.input.insert("1.0", text)
            self.send_message()
            return "break"

        buttons = tk.Frame(window, bg=BG)
        buttons.pack(fill="x", padx=12, pady=(0, 9))
        tk.Button(buttons, text="Send", command=submit, bg=ACCENT, fg="#06202C",
                  relief="flat", padx=14, pady=5).pack(side="left")
        tk.Button(buttons, text="Open full app", command=self.root.deiconify, bg=PANEL_LIGHT,
                  fg=TEXT, relief="flat", padx=10, pady=5).pack(side="left", padx=7)
        tk.Button(buttons, text="Hide", command=window.withdraw, bg=PANEL_LIGHT,
                  fg=TEXT, relief="flat", padx=10, pady=5).pack(side="right")
        entry.bind("<Return>", submit)
        window.bind("<Escape>", lambda _event: window.withdraw())
        window.protocol("WM_DELETE_WINDOW", lambda: (setattr(self, "_cursor_companion_window", None), window.destroy()))
        self._apply_theme_tree(window, THEMES[self.theme_name])
        entry.focus_set()

    def open_visual_explain(self) -> None:
        """Capture one mouse-selected screen region and send it to local Ollama."""
        if ImageGrab is None:
            messagebox.showerror("Visual Explain unavailable", "The screen-capture component is not installed in this build.")
            return
        question = simpledialog.askstring(
            "Visual Explain", "What would you like J.A.R.V.I.S. to explain about the selected screen region?",
            parent=self.root,
        )
        if not question or not question.strip():
            return
        screen_w, screen_h = self.root.winfo_screenwidth(), self.root.winfo_screenheight()
        overlay = tk.Toplevel(self.root)
        overlay.overrideredirect(True)
        overlay.geometry(f"{screen_w}x{screen_h}+0+0")
        overlay.configure(bg="#071426")
        try:
            overlay.attributes("-alpha", 0.22)
            overlay.attributes("-topmost", True)
        except tk.TclError:
            pass
        canvas = tk.Canvas(overlay, bg="#071426", cursor="crosshair",
                           highlightthickness=0, bd=0)
        canvas.pack(fill="both", expand=True)
        canvas.create_text(
            30, 28, anchor="nw", fill="#FFFFFF",
            text="DRAG TO SELECT A REGION  ·  ESC TO CANCEL",
            font=("Segoe UI", 13, "bold"),
        )
        state: dict[str, Any] = {"start": None, "rectangle": None}

        def begin(event) -> None:
            state["start"] = (event.x_root, event.y_root)
            state["rectangle"] = canvas.create_rectangle(
                event.x, event.y, event.x, event.y,
                outline="#42D8EB", width=3,
            )

        def drag(event) -> None:
            if state["start"] is None:
                return
            sx, sy = state["start"]
            canvas.coords(state["rectangle"], sx, sy, event.x_root, event.y_root)

        def finish(event) -> None:
            if state["start"] is None:
                return
            sx, sy = state["start"]
            try:
                region = companion.normalise_screen_region(
                    sx, sy, event.x_root, event.y_root, screen_w, screen_h,
                )
            except ValueError as error:
                overlay.destroy()
                messagebox.showinfo("Select a larger region", str(error), parent=self.root)
                return
            overlay.withdraw()
            self.root.update_idletasks()
            try:
                image = ImageGrab.grab(bbox=region)
                capture_path = assistant.user_data_dir() / f"visual_capture_{uuid.uuid4().hex}.png"
                image.save(capture_path, format="PNG")
            except Exception as error:
                overlay.destroy()
                assistant.log_error("Could not capture the selected screen region.", error)
                messagebox.showerror("Capture failed", "J.A.R.V.I.S. could not capture that screen region.", parent=self.root)
                return
            overlay.destroy()
            self.status_label.configure(text="Visual Explain · sending the selected crop to local Ollama…", fg=ACCENT)

            def worker() -> None:
                try:
                    assistant.process_image_request(capture_path, question.strip())
                except Exception as error:
                    assistant.log_error("Visual Explain could not process the selected region.", error)
                    assistant.speak(
                        "I couldn't interpret that image with the current Ollama model. "
                        "Check that your selected local model supports images, then try again."
                    )
                finally:
                    capture_path.unlink(missing_ok=True)

            threading.Thread(target=worker, name="JARVIS-Visual-Explain", daemon=True).start()

        canvas.bind("<ButtonPress-1>", begin)
        canvas.bind("<B1-Motion>", drag)
        canvas.bind("<ButtonRelease-1>", finish)
        overlay.bind("<Escape>", lambda _event: overlay.destroy())
        canvas.focus_set()

    def open_on_screen_helper(self) -> None:
        """Offer local UI guidance and bounded adjustments to the J.A.R.V.I.S. window."""
        window = tk.Toplevel(self.root)
        window.title("J.A.R.V.I.S. — On-screen Helper")
        window.configure(bg=BG)
        window.geometry("680x500")
        window.minsize(540, 400)
        window.transient(self.root)
        tk.Label(window, text="ON-SCREEN HELPER", bg=BG, fg=ACCENT,
                 font=("Segoe UI", 10, "bold")).pack(anchor="w", padx=18, pady=(16, 4))
        tk.Label(
            window,
            text="Ask for guidance about a visible control, or adjust this J.A.R.V.I.S. window. "
                 "Other applications are guide-only: this helper will not click or change their controls.",
            bg=BG, fg=MUTED, wraplength=620, justify="left", font=("Segoe UI", 8),
        ).pack(anchor="w", padx=18, pady=(0, 10))
        prompt_var = tk.StringVar()
        prompt = tk.Entry(window, textvariable=prompt_var, bg=PANEL_LIGHT, fg=TEXT,
                          insertbackground=TEXT, relief="flat", font=("Segoe UI", 10))
        prompt.pack(fill="x", padx=18, ipady=8)
        output = tk.Text(window, bg=PANEL, fg=TEXT, insertbackground=TEXT, relief="flat",
                         wrap="word", font=("Segoe UI", 9), padx=12, pady=10)
        output.pack(fill="both", expand=True, padx=18, pady=12)
        output.insert("1.0", "Examples: “resize 1280x800” or “scale interface to 125%”.\n"
                             "For another app, describe the control you need help with.")
        output.configure(state="disabled")

        def show_result(value: str) -> None:
            try:
                if not window.winfo_exists():
                    return
                output.configure(state="normal")
                output.delete("1.0", "end")
                output.insert("1.0", value)
                output.configure(state="disabled")
            except tk.TclError:
                return

        def ask() -> None:
            request = prompt_var.get().strip()
            if not request:
                return
            try:
                adjustment = companion.parse_window_adjustment(request)
            except ValueError as error:
                show_result(str(error))
                return
            if adjustment is not None:
                if "width" in adjustment:
                    width, height = int(adjustment["width"]), int(adjustment["height"])
                    if width < 1024 or height < 640:
                        show_result("This app's minimum supported window size is 1024×640. Choose a larger size.")
                        return
                    self.root.geometry(f"{width}x{height}")
                    show_result(f"J.A.R.V.I.S. window resized to {width}×{height}.")
                else:
                    percent = int(adjustment["scale_percent"])
                    self.root.tk.call("tk", "scaling", self._base_tk_scaling * percent / 100.0)
                    self.root.update_idletasks()
                    show_result(f"J.A.R.V.I.S. interface scaling set to {percent}%. You can restore 100% at any time.")
                return
            show_result("J.A.R.V.I.S. is preparing local guidance…")
            def worker() -> None:
                try:
                    answer = assistant.generate_local_text(
                        request,
                        system_prompt=(
                            "You are J.A.R.V.I.S. On-screen Helper. Provide step-by-step UI guidance "
                            "for the user's described screen or control. Be precise and honest. "
                            "You may explain actions but must not claim to control another application."
                        ),
                        max_output_tokens=384,
                    )
                except Exception as error:
                    assistant.log_error("On-screen Helper text generation failed.", error)
                    answer = "I couldn't generate local guidance. Check the Ollama connection and selected model."
                try:
                    window.after(0, lambda: show_result(answer))
                except tk.TclError:
                    return
            threading.Thread(target=worker, name="JARVIS-Onscreen-Helper", daemon=True).start()

        actions = tk.Frame(window, bg=BG)
        actions.pack(fill="x", padx=18, pady=(0, 16))
        tk.Button(actions, text="Get guidance / apply", command=ask, bg=ACCENT, fg="#06202C",
                  relief="flat", padx=14, pady=7).pack(side="left")
        tk.Button(actions, text="100% scale", command=lambda: (self.root.tk.call("tk", "scaling", self._base_tk_scaling), show_result("J.A.R.V.I.S. interface scaling restored to 100%.")),
                  bg=PANEL_LIGHT, fg=TEXT, relief="flat", padx=12, pady=7).pack(side="left", padx=7)
        window.bind("<Return>", lambda _event: ask())
        self._apply_theme_tree(window, THEMES[self.theme_name])
        prompt.focus_set()

    def open_reply_writer(self) -> None:
        """Draft a contextual reply with the local model; copy only after review."""
        window = tk.Toplevel(self.root)
        window.title("J.A.R.V.I.S. — Contextual Reply Writer")
        window.configure(bg=BG)
        window.geometry("760x680")
        window.minsize(620, 500)
        window.transient(self.root)
        tk.Label(window, text="CONTEXTUAL REPLY WRITER", bg=BG, fg=ACCENT,
                 font=("Segoe UI", 10, "bold")).pack(anchor="w", padx=18, pady=(16, 4))
        tk.Label(window, text="Paste the message you want to answer. The draft is generated locally and is never sent automatically.",
                 bg=BG, fg=MUTED, wraplength=700, justify="left").pack(anchor="w", padx=18, pady=(0, 8))
        source = tk.Text(window, height=8, bg=PANEL, fg=TEXT, insertbackground=TEXT,
                         relief="flat", wrap="word", padx=10, pady=8)
        source.pack(fill="both", expand=True, padx=18, pady=(0, 10))
        controls = tk.Frame(window, bg=BG)
        controls.pack(fill="x", padx=18)
        tone_var = tk.StringVar(value="polite")
        tk.Label(controls, text="TONE", bg=BG, fg=MUTED, font=("Segoe UI", 8, "bold")).pack(side="left")
        tone = ttk.Combobox(controls, textvariable=tone_var,
                            values=("polite", "friendly", "professional", "brief", "warm"),
                            state="readonly", width=17, style="Jarvis.TCombobox")
        tone.pack(side="left", padx=8)
        context_var = tk.StringVar()
        tk.Entry(controls, textvariable=context_var, bg=PANEL_LIGHT, fg=TEXT,
                 insertbackground=TEXT, relief="flat").pack(side="left", fill="x", expand=True, ipady=5)
        tk.Label(window, text="OPTIONAL CONTEXT", bg=BG, fg=MUTED,
                 font=("Segoe UI", 8, "bold")).pack(anchor="w", padx=18, pady=(8, 3))
        output = tk.Text(window, height=8, bg=PANEL, fg=TEXT, insertbackground=TEXT,
                         relief="flat", wrap="word", padx=10, pady=8)
        output.pack(fill="both", expand=True, padx=18, pady=(0, 10))
        status = tk.Label(window, text="Review the generated reply before copying it.", bg=BG, fg=MUTED,
                          font=("Segoe UI", 8))
        status.pack(anchor="w", padx=18, pady=(0, 8))

        def generate() -> None:
            try:
                prompt_text = companion.build_reply_prompt(
                    source.get("1.0", "end-1c"), tone_var.get(), context_var.get(),
                )
            except ValueError as error:
                messagebox.showwarning("Reply details needed", str(error), parent=window)
                return
            status.configure(text="Generating with your local Ollama model…", fg=ACCENT)
            def worker() -> None:
                try:
                    answer = assistant.generate_local_text(
                        prompt_text,
                        system_prompt="You write accurate replies on behalf of the user. Never invent facts or commitments.",
                        max_output_tokens=384,
                    )
                    error_text = ""
                except Exception as error:
                    assistant.log_error("Contextual Reply Writer failed.", error)
                    answer, error_text = "", "Local reply generation failed. Check Ollama and try again."
                def apply() -> None:
                    try:
                        if not window.winfo_exists():
                            return
                        output.delete("1.0", "end")
                        if answer:
                            output.insert("1.0", answer)
                            status.configure(text="Draft ready. Review it, then choose Copy reply.", fg=SUCCESS)
                        else:
                            status.configure(text=error_text, fg=ERROR)
                    except tk.TclError:
                        return
                try:
                    window.after(0, apply)
                except tk.TclError:
                    return
            threading.Thread(target=worker, name="JARVIS-Reply-Draft", daemon=True).start()

        def copy_reply() -> None:
            value = output.get("1.0", "end-1c").strip()
            if not value:
                messagebox.showinfo("No draft yet", "Generate and review a reply first.", parent=window)
                return
            try:
                self.root.clipboard_clear()
                self.root.clipboard_append(value)
                status.configure(text="Reply copied to clipboard. It has not been sent.", fg=SUCCESS)
            except tk.TclError:
                messagebox.showerror("Clipboard unavailable", "Could not copy the reply.", parent=window)

        actions = tk.Frame(window, bg=BG)
        actions.pack(fill="x", padx=18, pady=(0, 16))
        tk.Button(actions, text="Generate reply", command=generate, bg=ACCENT, fg="#06202C",
                  relief="flat", padx=14, pady=8).pack(side="left")
        tk.Button(actions, text="Copy reply", command=copy_reply, bg=PANEL_LIGHT, fg=TEXT,
                  relief="flat", padx=14, pady=8).pack(side="left", padx=8)
        self._apply_theme_tree(window, THEMES[self.theme_name])

    def open_job_centre(self) -> None:
        """Manage queued local jobs and require review before completion."""
        window = tk.Toplevel(self.root)
        window.title("J.A.R.V.I.S. — Agent Job Centre")
        window.configure(bg=BG)
        window.geometry("820x620")
        window.minsize(680, 500)
        window.transient(self.root)
        tk.Label(window, text="AGENT JOB CENTRE", bg=BG, fg=ACCENT,
                 font=("Segoe UI", 10, "bold")).pack(anchor="w", padx=18, pady=(16, 4))
        tk.Label(window, text="Local job queue and progress tracking. Jobs do not run unattended: you start, update and approve each item.",
                 bg=BG, fg=MUTED, wraplength=780, justify="left").pack(anchor="w", padx=18, pady=(0, 10))
        content = tk.Frame(window, bg=BG)
        content.pack(fill="both", expand=True, padx=18)
        listing = tk.Listbox(content, bg=PANEL, fg=TEXT, selectbackground=BLUE_DARK,
                             relief="flat", highlightthickness=1, highlightbackground=BORDER,
                             font=("Segoe UI", 9), activestyle="none")
        listing.pack(fill="both", expand=True)
        rows: list[dict[str, Any]] = []
        tk.Label(window, text="NEW JOB TITLE", bg=BG, fg=MUTED,
                 font=("Segoe UI", 8, "bold")).pack(anchor="w", padx=18, pady=(10, 3))
        title_var = tk.StringVar()
        tk.Entry(window, textvariable=title_var, bg=PANEL_LIGHT, fg=TEXT,
                 insertbackground=TEXT, relief="flat").pack(fill="x", padx=18, ipady=6)
        tk.Label(window, text="DESCRIPTION", bg=BG, fg=MUTED,
                 font=("Segoe UI", 8, "bold")).pack(anchor="w", padx=18, pady=(8, 3))
        description = tk.Text(window, height=3, bg=PANEL, fg=TEXT, insertbackground=TEXT,
                              relief="flat", wrap="word", padx=8, pady=6)
        description.pack(fill="x", padx=18)
        result_var = tk.StringVar()
        tk.Label(window, text="RESULT SUMMARY (REQUIRED BEFORE REVIEW)", bg=BG, fg=MUTED,
                 font=("Segoe UI", 8, "bold")).pack(anchor="w", padx=18, pady=(8, 3))
        tk.Entry(window, textvariable=result_var, bg=PANEL_LIGHT, fg=TEXT,
                 insertbackground=TEXT, relief="flat").pack(fill="x", padx=18, ipady=6)
        status = tk.Label(window, text="Job folders are kept under your local JARVIS data directory.",
                          bg=BG, fg=MUTED, font=("Segoe UI", 8))
        status.pack(anchor="w", padx=18, pady=8)

        def refresh() -> None:
            rows[:] = self.job_manager.list()
            listing.delete(0, "end")
            for item in rows:
                listing.insert("end", f"{item.get('status', 'queued').upper():12}  {int(item.get('progress', 0)):3}%  {item.get('title', 'Untitled')}")
            if not rows:
                listing.insert("end", "No jobs yet. Add a job using the fields below.")

        def selected() -> dict[str, Any] | None:
            selection = listing.curselection()
            return rows[selection[0]] if selection and selection[0] < len(rows) else None

        def add_job() -> None:
            try:
                item = self.job_manager.add(title_var.get(), description.get("1.0", "end-1c"))
                title_var.set("")
                description.delete("1.0", "end")
                refresh()
                status.configure(text=f"Job queued · workspace folder created for {item['id'][:8]}.", fg=SUCCESS)
            except (ValueError, OSError) as error:
                messagebox.showerror("Could not add job", str(error), parent=window)

        def update_job(operation: str) -> None:
            item = selected()
            if item is None:
                messagebox.showinfo("Choose a job", "Select a job in the list first.", parent=window)
                return
            try:
                identifier = str(item["id"])
                if operation == "start":
                    self.job_manager.start(identifier)
                elif operation == "progress":
                    value = simpledialog.askinteger("Update progress", "Enter progress (1–99%):",
                                                    minvalue=1, maxvalue=99, parent=window)
                    if value is None:
                        return
                    self.job_manager.update_progress(identifier, value)
                elif operation == "review":
                    self.job_manager.submit_for_review(identifier, result_var.get())
                    result_var.set("")
                elif operation == "approve":
                    if not messagebox.askyesno("Approve job", "Mark this reviewed job as completed?", parent=window):
                        return
                    self.job_manager.approve(identifier)
                elif operation == "cancel":
                    self.job_manager.cancel(identifier)
                elif operation == "folder":
                    folder = str(item.get("workspace", ""))
                    if folder and Path(folder).is_dir() and hasattr(os, "startfile"):
                        os.startfile(folder)
                    else:
                        status.configure(text=f"Job folder: {folder}", fg=ACCENT)
                refresh()
                status.configure(text="Job state updated.", fg=SUCCESS)
            except (ValueError, OSError) as error:
                messagebox.showerror("Job action unavailable", str(error), parent=window)

        buttons = tk.Frame(window, bg=BG)
        buttons.pack(fill="x", padx=18, pady=(0, 16))
        for label, operation in (
            ("Add job", "add"), ("Start", "start"), ("Progress", "progress"),
            ("Send to review", "review"), ("Approve", "approve"),
            ("Cancel", "cancel"), ("Open folder", "folder"),
        ):
            action = add_job if operation == "add" else lambda op=operation: update_job(op)
            tk.Button(buttons, text=label, command=action,
                      bg=ACCENT if operation == "add" else PANEL_LIGHT,
                      fg="#06202C" if operation == "add" else TEXT,
                      relief="flat", padx=9, pady=7).pack(side="left", padx=(0, 5))
        refresh()
        self._apply_theme_tree(window, THEMES[self.theme_name])

    def open_mood_music(self) -> None:
        """Turn a chosen mood into a Spotify search using the installed integration."""
        window = tk.Toplevel(self.root)
        window.title("J.A.R.V.I.S. — Mood Music")
        window.configure(bg=BG)
        window.geometry("430x270")
        window.resizable(False, False)
        window.transient(self.root)
        tk.Label(window, text="MOOD-BASED SPOTIFY", bg=BG, fg=ACCENT,
                 font=("Segoe UI", 10, "bold")).pack(anchor="w", padx=18, pady=(18, 7))
        tk.Label(window, text="Choose how you want the music to feel. Spotify opens a matching search and you choose what to play.",
                 bg=BG, fg=MUTED, wraplength=390, justify="left").pack(anchor="w", padx=18, pady=(0, 14))
        mood_var = tk.StringVar(value="focus")
        combo = ttk.Combobox(window, textvariable=mood_var,
                             values=("focus", "calm", "happy", "energised", "cinematic", "chill", "sleepy"),
                             state="readonly", style="Jarvis.TCombobox")
        combo.pack(fill="x", padx=18, ipady=5)

        def search() -> None:
            try:
                query = companion.mood_search_query(mood_var.get())
                result = assistant.spotify_control(action="search", query=query)
                status.configure(text=result, fg=SUCCESS if result.startswith("Opened") else ERROR)
            except (ValueError, OSError) as error:
                status.configure(text=str(error), fg=ERROR)

        status = tk.Label(window, text="Spotify is not controlled until you choose a mood.",
                          bg=BG, fg=MUTED, wraplength=390, justify="left")
        status.pack(anchor="w", padx=18, pady=15)
        tk.Button(window, text="Find music on Spotify", command=search, bg=ACCENT, fg="#06202C",
                  relief="flat", padx=14, pady=8).pack(anchor="e", padx=18)
        self._apply_theme_tree(window, THEMES[self.theme_name])

    def open_smart_setup_wizard(self) -> None:
        """Run a user-invoked setup review for model, appearance, voice and character."""
        window = tk.Toplevel(self.root)
        window.title("J.A.R.V.I.S. — Smart Setup")
        window.configure(bg=BG)
        window.geometry("600x660")
        window.minsize(520, 480)
        window.transient(self.root)
        window.grab_set()
        tk.Label(window, text="SMART SETUP WIZARD", bg=BG, fg=ACCENT,
                 font=("Segoe UI", 11, "bold")).pack(anchor="w", padx=20, pady=(18, 5))
        tk.Label(window, text="Review your local setup. No account, cloud API or additional model download is required here.",
                 bg=BG, fg=MUTED, wraplength=550, justify="left").pack(anchor="w", padx=20, pady=(0, 15))

        def field(label: str, variable: tk.StringVar, values: tuple[str, ...] | list[str],
                  *, editable: bool = False) -> None:
            tk.Label(window, text=label.upper(), bg=BG, fg=MUTED,
                     font=("Segoe UI", 8, "bold")).pack(anchor="w", padx=20, pady=(8, 3))
            combo = ttk.Combobox(window, textvariable=variable, values=values,
                                 state="normal" if editable else "readonly",
                                 style="Jarvis.TCombobox")
            combo.pack(fill="x", padx=20, ipady=4)

        model_var = tk.StringVar(value=assistant.get_model_name())
        context_var = tk.StringVar(value=str(assistant.get_num_ctx()))
        theme_var = tk.StringVar(value=THEME_NAMES.get(self.theme_name, "Midnight Blue"))
        character_var = tk.StringVar(value=self.character_store.active_name())
        geometry_var = tk.StringVar(value=self.root.geometry().split("+")[0])
        field("Local Ollama model (must already be installed)", model_var,
              tuple(dict.fromkeys((*assistant.MODEL_SUGGESTIONS, assistant.get_model_name()))),
              editable=True)
        field("Context window", context_var, tuple(str(value) for value in assistant.SUPPORTED_CONTEXT_SIZES))
        field("Window size", geometry_var, ("1280x800", "1360x860", "1440x900", "1600x900"))
        field("Appearance theme", theme_var, tuple(THEME_NAMES.values()))
        field("Character profile", character_var, tuple(item["name"] for item in self.character_store.list_profiles()))
        voice_var = tk.BooleanVar(value=self.voice_var.get())
        tk.Checkbutton(window, text="Enable local spoken responses", variable=voice_var,
                       bg=BG, fg=TEXT, activebackground=BG, activeforeground=ACCENT,
                       selectcolor=PANEL, font=("Segoe UI", 9), bd=0).pack(anchor="w", padx=20, pady=15)
        status = tk.Label(window, text="Choose your preferences and save when ready.",
                          bg=BG, fg=MUTED, font=("Segoe UI", 8))
        status.pack(anchor="w", padx=20, pady=7)

        def save() -> None:
            try:
                chosen, context = assistant.set_runtime_preferences(model_var.get(), int(context_var.get()))
                selected_theme = THEME_LABEL_TO_KEY.get(theme_var.get(), self.theme_name)
                self.character_store.set_active(character_var.get())
                if not re.fullmatch(r"\d{3,4}x\d{3,4}", geometry_var.get()):
                    raise ValueError("Choose a valid window size.")
                assistant.save_settings(theme=selected_theme, window_geometry=geometry_var.get())
                self.root.geometry(geometry_var.get())
                self.apply_theme(selected_theme)
                self.voice_var.set(bool(voice_var.get()))
                assistant.set_voice_enabled(self.voice_var.get())
                self.setup_store.mark_completed()
                self.snapshot_model_value.configure(text=chosen)
                self.snapshot_context_value.configure(text=f"{context:,} context tokens")
                self.hero_model_label.configure(text=chosen)
                self.hero_context_label.configure(text=f"{context:,} context")
                status.configure(text="Setup saved on this PC.", fg=SUCCESS)
                window.after(550, window.destroy)
                self._start_connection_check()
            except (ValueError, OSError) as error:
                messagebox.showerror("Setup could not be saved", str(error), parent=window)

        def skip_setup() -> None:
            try:
                self.setup_store.mark_completed()
                window.destroy()
            except OSError as error:
                messagebox.showerror("Setup preference could not be saved", str(error), parent=window)

        actions = tk.Frame(window, bg=BG)
        actions.pack(fill="x", padx=20, pady=(8, 18))
        tk.Button(actions, text="Save setup", command=save, bg=ACCENT, fg="#06202C",
                  relief="flat", padx=15, pady=8).pack(side="right")
        tk.Button(actions, text="Skip setup", command=skip_setup, bg=PANEL_LIGHT, fg=TEXT,
                  relief="flat", padx=15, pady=8).pack(side="right", padx=7)
        tk.Button(actions, text="Close", command=window.destroy, bg=PANEL_LIGHT, fg=TEXT,
                  relief="flat", padx=15, pady=8).pack(side="right", padx=7)
        self._apply_theme_tree(window, THEMES[self.theme_name])

    def open_admin_area(self) -> None:
        """Require the locally configured owner password before showing admin stats."""
        if self.admin_auth.is_unlocked():
            self._open_admin_dashboard()
            return
        window = tk.Toplevel(self.root)
        window.title("J.A.R.V.I.S. — Admin Login")
        window.configure(bg=BG)
        window.geometry("440x360" if not self.admin_auth.is_configured() else "440x280")
        window.resizable(False, False)
        window.transient(self.root)
        window.grab_set()
        configured = self.admin_auth.is_configured()
        tk.Label(window, text="OWNER ADMIN AREA", bg=BG, fg=ACCENT,
                 font=("Segoe UI", 11, "bold")).pack(anchor="w", padx=20, pady=(20, 5))
        description = (
            "Create a private local admin password. It is stored as a salted PBKDF2 hash, never as plain text. "
            "Use a password you do not use elsewhere."
            if not configured else
            "Enter your local admin password. Five incorrect attempts trigger a temporary lockout."
        )
        tk.Label(window, text=description, bg=BG, fg=MUTED, wraplength=395,
                 justify="left", font=("Segoe UI", 8)).pack(anchor="w", padx=20, pady=(0, 14))
        password_var = tk.StringVar()
        confirm_var = tk.StringVar()
        tk.Label(window, text="ADMIN PASSWORD", bg=BG, fg=MUTED,
                 font=("Segoe UI", 8, "bold")).pack(anchor="w", padx=20, pady=(0, 3))
        password_entry = tk.Entry(window, textvariable=password_var, show="•",
                                  bg=PANEL, fg=TEXT, insertbackground=TEXT, relief="flat")
        password_entry.pack(fill="x", padx=20, ipady=8)
        if not configured:
            tk.Label(window, text="CONFIRM PASSWORD", bg=BG, fg=MUTED,
                     font=("Segoe UI", 8, "bold")).pack(anchor="w", padx=20, pady=(10, 3))
            tk.Entry(window, textvariable=confirm_var, show="•", bg=PANEL, fg=TEXT,
                     insertbackground=TEXT, relief="flat").pack(fill="x", padx=20, ipady=8)
        status = tk.Label(window, text=f"Password must be at least {companion.ADMIN_PASSWORD_MIN} characters." if not configured else "This password protects the local admin dashboard.",
                          bg=BG, fg=MUTED, wraplength=395, justify="left",
                          font=("Segoe UI", 8))
        status.pack(anchor="w", padx=20, pady=12)

        def authenticate() -> None:
            try:
                if configured:
                    success = self.admin_auth.authenticate(password_var.get())
                    if not success:
                        status.configure(
                            text="Password not accepted. Check it and try again; repeated attempts are temporarily locked.",
                            fg=ERROR,
                        )
                        password_var.set("")
                        return
                else:
                    self.admin_auth.setup(password_var.get(), confirm_var.get())
                window.destroy()
                self._open_admin_dashboard()
            except (ValueError, OSError) as error:
                status.configure(text=str(error), fg=ERROR)

        tk.Button(window, text="Unlock admin area" if configured else "Create admin password",
                  command=authenticate, bg=ACCENT, fg="#06202C", relief="flat",
                  padx=14, pady=8).pack(anchor="e", padx=20, pady=(0, 18))
        window.bind("<Return>", lambda _event: authenticate())
        window.bind("<Escape>", lambda _event: window.destroy())
        self._apply_theme_tree(window, THEMES[self.theme_name])
        password_entry.focus_set()

    def _open_admin_dashboard(self) -> None:
        """Display build metadata and local error records inside the authenticated session."""
        if not self.admin_auth.is_unlocked():
            self.open_admin_area()
            return
        window = tk.Toplevel(self.root)
        window.title("J.A.R.V.I.S. — Owner Admin")
        window.configure(bg=BG)
        window.geometry("850x620")
        window.minsize(680, 500)
        window.transient(self.root)
        tk.Label(window, text="OWNER ADMIN DASHBOARD", bg=BG, fg=ACCENT,
                 font=("Segoe UI", 11, "bold")).pack(anchor="w", padx=20, pady=(18, 3))
        tk.Label(window, text="Local diagnostics and source statistics. Chat history and Memory Vault contents are not read here.",
                 bg=BG, fg=MUTED, font=("Segoe UI", 8)).pack(anchor="w", padx=20, pady=(0, 14))
        stats_panel = tk.Frame(window, bg=PANEL, highlightthickness=1, highlightbackground=BORDER)
        stats_panel.pack(fill="x", padx=20, pady=(0, 12))
        metrics = tk.Label(stats_panel, text="Loading statistics…", bg=PANEL, fg=TEXT,
                           justify="left", anchor="w", font=("Segoe UI", 10),
                           padx=14, pady=12)
        metrics.pack(fill="x")
        tk.Label(window, text="RECENT LOGGED ERRORS", bg=BG, fg=MUTED,
                 font=("Segoe UI", 8, "bold")).pack(anchor="w", padx=20, pady=(3, 5))
        errors = tk.Listbox(window, bg=PANEL, fg=TEXT, selectbackground=BLUE_DARK,
                            relief="flat", highlightthickness=1, highlightbackground=BORDER,
                            font=("Consolas", 8), activestyle="none")
        errors.pack(fill="both", expand=True, padx=20, pady=(0, 10))
        status = tk.Label(window, text="Admin session expires 15 minutes after you unlock it.",
                          bg=BG, fg=MUTED, font=("Segoe UI", 8))
        status.pack(anchor="w", padx=20, pady=(0, 8))
        root_path = Path(__file__).resolve().parent
        log_path = assistant.user_data_dir() / "jarvis.log"
        manifest_path = assistant.resource_path("admin_stats.json")

        def close_and_lock() -> None:
            self.admin_auth.lock()
            try:
                window.destroy()
            except tk.TclError:
                pass

        def refresh() -> None:
            if not self.admin_auth.is_unlocked():
                close_and_lock()
                return
            data = companion.collect_admin_stats(root_path, log_path, manifest_path)
            metrics.configure(text=(
                f"Lines of code:       {data['total_lines_of_code']:,}\n"
                f"Source files:        {data['source_files']:,}\n"
                f"Source lines:        {data['source_lines']:,}\n"
                f"Logged errors:       {data['errors_found']:,}\n"
                f"Log size:            {data['log_size_bytes']:,} bytes\n"
                f"Statistics source:   {data['stats_source']}\n"
                f"J.A.R.V.I.S. version: {assistant.APP_VERSION}\n"
                f"Selected model:      {assistant.get_model_name()}"
            ))
            errors.delete(0, "end")
            if data["recent_errors"]:
                for item in data["recent_errors"]:
                    errors.insert("end", item)
            else:
                errors.insert("end", "No matching error records found in the current or rotated log.")
            try:
                window.after(15_000, refresh)
            except tk.TclError:
                return

        def open_log() -> None:
            try:
                if not log_path.exists():
                    messagebox.showinfo("No log yet", "No application log has been created.", parent=window)
                elif hasattr(os, "startfile"):
                    os.startfile(str(log_path))
                else:
                    messagebox.showinfo("Log location", str(log_path), parent=window)
            except OSError as error:
                messagebox.showerror("Could not open log", str(error), parent=window)

        buttons = tk.Frame(window, bg=BG)
        buttons.pack(fill="x", padx=20, pady=(0, 18))
        tk.Button(buttons, text="Refresh now", command=refresh, bg=ACCENT, fg="#06202C",
                  relief="flat", padx=13, pady=7).pack(side="left")
        tk.Button(buttons, text="Open log file", command=open_log, bg=PANEL_LIGHT, fg=TEXT,
                  relief="flat", padx=13, pady=7).pack(side="left", padx=7)
        tk.Button(buttons, text="Lock admin area", command=close_and_lock, bg=PANEL_LIGHT,
                  fg=TEXT, relief="flat", padx=13, pady=7).pack(side="right")
        window.protocol("WM_DELETE_WINDOW", close_and_lock)
        refresh()
        self._apply_theme_tree(window, THEMES[self.theme_name])

    def open_stopwatch(self) -> None:
        dialog = tk.Toplevel(self.root)
        dialog.title("J.A.R.V.I.S. — Stopwatch")
        dialog.configure(bg=BG)
        dialog.geometry("390x300")
        dialog.resizable(False, False)
        dialog.transient(self.root)
        watch = workspace.Stopwatch()
        running = {"value": False}
        destroyed = {"value": False}
        display = tk.Label(dialog, text="00:00.00", bg=BG, fg=ACCENT,
                           font=("Segoe UI", 34, "bold"))
        display.pack(pady=(35, 18))
        lap_label = tk.Label(dialog, text="No laps yet", bg=BG, fg=MUTED,
                             font=("Segoe UI", 9))
        lap_label.pack(pady=(0, 12))
        buttons = tk.Frame(dialog, bg=BG)
        buttons.pack(pady=12)

        def render() -> None:
            if destroyed["value"]:
                return
            elapsed = watch.elapsed()
            minutes, rest = divmod(elapsed, 60)
            seconds = int(rest)
            hundredths = int((rest - seconds) * 100)
            display.configure(text=f"{int(minutes):02d}:{seconds:02d}.{hundredths:02d}")
            if running["value"]:
                dialog.after(50, render)

        def toggle() -> None:
            if running["value"]:
                watch.stop(); running["value"] = False
                start_button.configure(text="Start")
            else:
                watch.start(); running["value"] = True
                start_button.configure(text="Pause")
                render()

        def lap() -> None:
            value = watch.lap()
            lap_label.configure(text=f"Lap {len(watch.laps())}: {value:.2f}s")

        def reset() -> None:
            watch.reset(); running["value"] = False
            start_button.configure(text="Start")
            display.configure(text="00:00.00")
            lap_label.configure(text="No laps yet")

        start_button = tk.Button(buttons, text="Start", command=toggle, bg=ACCENT,
                                 fg="#07151B", relief="flat", padx=18, pady=8)
        start_button.pack(side="left", padx=5)
        tk.Button(buttons, text="Lap", command=lap, bg=PANEL_LIGHT, fg=TEXT,
                  relief="flat", padx=18, pady=8).pack(side="left", padx=5)
        tk.Button(buttons, text="Reset", command=reset, bg=PANEL_LIGHT, fg=TEXT,
                  relief="flat", padx=18, pady=8).pack(side="left", padx=5)

        def close_watch() -> None:
            destroyed["value"] = True
            try:
                dialog.destroy()
            except tk.TclError:
                pass
        dialog.protocol("WM_DELETE_WINDOW", close_watch)
        self._apply_theme_tree(dialog, THEMES[self.theme_name])

    def _poll_reminders(self) -> None:
        if self.closing:
            return
        try:
            reminders = workspace.ReminderManager().due()
            for reminder in reminders:
                identifier = str(reminder.get("id", ""))
                if identifier and identifier not in self._notified_reminder_ids:
                    self._notified_reminder_ids.add(identifier)
                    assistant.speak(f"Reminder: {reminder.get('title', 'You have a reminder')}.")
        except Exception as error:
            assistant.log_error("Could not check saved reminders.", error)
        try:
            self.root.after(30_000, self._poll_reminders)
        except tk.TclError:
            self.closing = True

    def close(self) -> None:
        if self.closing:
            return
        try:
            assistant.save_settings(window_geometry=self.root.geometry())
        except Exception as error:
            # A settings or Tk geometry failure must never prevent the window
            # from closing. Preserve the detail in the diagnostic log.
            assistant.log_error("Could not save the desktop window size.", error)
        if hasattr(self, "transcript"):
            self._save_conversation()
        if hasattr(self, "input"):
            self._save_composer_draft()
        draft_save_job = getattr(self, "_draft_save_job", None)
        if draft_save_job is not None:
            try:
                self.root.after_cancel(draft_save_job)
            except (tk.TclError, AttributeError):
                pass
            self._draft_save_job = None
        self.closing = True
        assistant.ui_message_callback = None
        try:
            assistant.cancel_timers()
            assistant.stop_timer_sound()
        except Exception as error:
            assistant.log_error("Could not stop timer activity during shutdown.", error)
        try:
            self.root.unbind_all("<MouseWheel>")
            self.root.destroy()
        except tk.TclError:
            pass


def _enable_windows_dpi_awareness() -> None:
    """Ask Windows for sharper Tk scaling; safely fall back on older systems."""
    try:
        import ctypes
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(2)
        except (AttributeError, OSError):
            ctypes.windll.user32.SetProcessDPIAware()
    except Exception:
        # DPI APIs are Windows-only and must never block source-mode startup.
        return


def main() -> None:
    """Prefer the modern WebView2 shell and retain Tkinter as a recovery path."""
    _enable_windows_dpi_awareness()

    # Set JARVIS_USE_CLASSIC_UI=1 to launch the legacy interface for diagnosis.
    use_classic_ui = os.environ.get("JARVIS_USE_CLASSIC_UI", "").strip() == "1"
    if not use_classic_ui:
        try:
            import jarvis_webview
            jarvis_webview.main()
            return
        except Exception as error:
            assistant.log_error(
                "The WebView2 desktop interface could not start; falling back to the classic Tk interface.",
                error,
            )
            try:
                import ctypes
                if os.name == "nt":
                    ctypes.windll.user32.MessageBoxW(
                        None,
                        "The modern J.A.R.V.I.S. interface could not start, so the classic interface will open instead.\\n\\n"
                        "Check that Microsoft Edge WebView2 Runtime is installed. Details are in jarvis.log.",
                        "J.A.R.V.I.S. — Interface fallback",
                        0x30,
                    )
            except Exception:
                pass

    try:
        root = tk.Tk()
        JarvisApp(root)
        root.mainloop()
    except Exception as error:
        assistant.log_error("J.A.R.V.I.S. desktop application failed to start.", error)
        try:
            messagebox.showerror(
                "J.A.R.V.I.S. could not start",
                "The desktop app encountered a startup error.\\n\\n"
                f"Details were saved to:\\n{assistant.user_data_dir() / 'jarvis.log'}\\n\\n{error}",
            )
        except Exception:
            pass


if __name__ == "__main__":
    main()
