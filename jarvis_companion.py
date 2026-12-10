"""Local-first companion features for J.A.R.V.I.S.

This module contains the testable data and policy layer for the floating
companion, character profiles, natural reminders, job centre, setup wizard,
reply drafting, mood-based Spotify searches and owner-gated admin dashboard.
It performs no screen capture or external action by itself.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import secrets
import time
import uuid
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

MAX_STORE_BYTES = 1_000_000
MAX_RECORDS = 500
ADMIN_ITERATIONS = 310_000
ADMIN_PASSWORD_MIN = 12
ADMIN_MAX_ATTEMPTS = 5
ADMIN_LOCK_SECONDS = 60
ADMIN_SESSION_SECONDS = 15 * 60

CHARACTER_PROFILES: dict[str, dict[str, str]] = {
    "J.A.R.V.I.S.": {
        "description": "Balanced, capable desktop assistant",
        "instructions": "Be capable, concise, polite and practical. Explain uncertainty clearly.",
    },
    "Analyst": {
        "description": "Structured, evidence-aware and analytical",
        "instructions": "Reason carefully, distinguish facts from assumptions, and organise answers into clear findings and next steps.",
    },
    "Tutor": {
        "description": "Patient explanations with small learning steps",
        "instructions": "Teach patiently. Explain unfamiliar terms, use small examples, and check understanding without talking down.",
    },
    "Creative": {
        "description": "Ideas, alternatives and creative problem solving",
        "instructions": "Offer imaginative but practical ideas. Make assumptions explicit and avoid presenting speculation as fact.",
    },
    "Concise": {
        "description": "Direct answers with minimal extra wording",
        "instructions": "Prefer brief, direct answers. Include only the essential reasoning and actionable next step.",
    },
}


def _write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    encoded = json.dumps(payload, ensure_ascii=False, indent=2)
    if len(encoded.encode("utf-8")) > MAX_STORE_BYTES:
        raise ValueError("The local J.A.R.V.I.S. data file would exceed its size limit.")
    temporary = path.with_name(path.name + f".{os.getpid()}.tmp")
    try:
        temporary.write_text(encoded, encoding="utf-8")
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


def _read_json(path: Path, default: dict[str, Any] | None = None) -> dict[str, Any]:
    try:
        if path.stat().st_size > MAX_STORE_BYTES:
            raise ValueError("The local J.A.R.V.I.S. data file is larger than the safety limit.")
        value = json.loads(path.read_text(encoding="utf-8"))
        return value if isinstance(value, dict) else dict(default or {})
    except FileNotFoundError:
        return dict(default or {})
    except (OSError, ValueError, TypeError, json.JSONDecodeError):
        return dict(default or {})


class CharacterProfileStore:
    """User-selectable response styles; profiles never inspect chat history."""

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)

    def _read(self) -> dict[str, Any]:
        payload = _read_json(self.path, {"active": "J.A.R.V.I.S.", "custom": {}})
        custom = payload.get("custom", {})
        return {
            "active": str(payload.get("active", "J.A.R.V.I.S.")),
            "custom": custom if isinstance(custom, dict) else {},
        }

    def list_profiles(self) -> list[dict[str, str]]:
        payload = self._read()
        profiles = [{"name": name, **details} for name, details in CHARACTER_PROFILES.items()]
        for name, data in payload["custom"].items():
            if isinstance(name, str) and isinstance(data, dict):
                instruction = data.get("instructions")
                if isinstance(instruction, str) and instruction.strip():
                    profiles.append({
                        "name": name[:40],
                        "description": str(data.get("description", "Custom response profile"))[:100],
                        "instructions": instruction[:800],
                    })
        return profiles

    def active_name(self) -> str:
        name = self._read()["active"]
        return name if any(item["name"] == name for item in self.list_profiles()) else "J.A.R.V.I.S."

    def active_instructions(self) -> str:
        name = self.active_name()
        return next(item["instructions"] for item in self.list_profiles() if item["name"] == name)

    def set_active(self, name: str) -> str:
        cleaned = str(name).strip()
        available = {item["name"] for item in self.list_profiles()}
        if cleaned not in available:
            raise ValueError("Choose a character profile from the available list.")
        payload = self._read()
        payload["active"] = cleaned
        _write_json(self.path, payload)
        return cleaned

    def add_custom(self, name: str, instructions: str, description: str = "Custom response profile") -> dict[str, str]:
        cleaned_name = str(name).strip()
        cleaned_instructions = str(instructions).strip()
        if not cleaned_name or len(cleaned_name) > 40:
            raise ValueError("A custom profile name must be 1–40 characters.")
        if not cleaned_instructions or len(cleaned_instructions) > 800:
            raise ValueError("Profile instructions must be 1–800 characters.")
        payload = self._read()
        if cleaned_name in CHARACTER_PROFILES or cleaned_name in payload["custom"]:
            raise ValueError("A profile with that name already exists.")
        if len(payload["custom"]) >= 8:
            raise ValueError("You can save up to eight custom character profiles.")
        item = {
            "description": str(description).strip()[:100] or "Custom response profile",
            "instructions": cleaned_instructions,
        }
        payload["custom"][cleaned_name] = item
        _write_json(self.path, payload)
        return {"name": cleaned_name, **item}


class SetupStore:
    """Explicit, dismissible setup wizard completion flag."""

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)

    def completed(self) -> bool:
        return bool(_read_json(self.path).get("completed", False))

    def mark_completed(self) -> None:
        _write_json(self.path, {"completed": True, "completed_at": datetime.now().astimezone().isoformat(timespec="seconds")})


class JobManager:
    """A local task queue with an explicit review-and-approve completion gate."""

    STATES = {"queued", "in_progress", "review", "completed", "cancelled"}

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self.workspace_root = self.path.parent / "agent_job_files"

    def _read(self) -> list[dict[str, Any]]:
        payload = _read_json(self.path, {"jobs": []})
        rows = payload.get("jobs", [])
        if not isinstance(rows, list):
            return []
        return [row for row in rows[-MAX_RECORDS:] if isinstance(row, dict)]

    def _write(self, rows: list[dict[str, Any]]) -> None:
        if len(rows) > MAX_RECORDS:
            raise ValueError("The Agent Job Centre has reached its job limit.")
        _write_json(self.path, {"format": "jarvis-agent-jobs", "version": 1, "jobs": rows})

    def list(self) -> list[dict[str, Any]]:
        return sorted(self._read(), key=lambda row: row.get("created_at", ""), reverse=True)

    def add(self, title: str, description: str = "") -> dict[str, Any]:
        label = str(title).strip()
        detail = str(description).strip()
        if not label or len(label) > 160 or len(detail) > 2000:
            raise ValueError("Enter a job title (1–160 characters) and description (up to 2,000 characters).")
        rows = self._read()
        if len(rows) >= MAX_RECORDS:
            raise ValueError("The Agent Job Centre has reached its job limit.")
        identifier = uuid.uuid4().hex
        folder = self.workspace_root / identifier
        folder.mkdir(parents=True, exist_ok=False)
        now = datetime.now().astimezone().isoformat(timespec="seconds")
        job = {
            "id": identifier, "title": label, "description": detail,
            "status": "queued", "progress": 0, "result": "",
            "workspace": str(folder), "created_at": now, "updated_at": now,
        }
        rows.append(job)
        self._write(rows)
        return dict(job)

    def _change(self, identifier: str, allowed: set[str], **changes: Any) -> dict[str, Any] | None:
        rows = self._read()
        matches = [row for row in rows if str(row.get("id", "")).startswith(str(identifier))]
        if len(matches) != 1:
            return None
        row = matches[0]
        if row.get("status") not in allowed:
            raise ValueError(f"This job cannot be changed while it is {row.get('status')}.")
        row.update(changes)
        row["updated_at"] = datetime.now().astimezone().isoformat(timespec="seconds")
        self._write(rows)
        return dict(row)

    def start(self, identifier: str) -> dict[str, Any] | None:
        return self._change(identifier, {"queued"}, status="in_progress", progress=1)

    def update_progress(self, identifier: str, progress: int) -> dict[str, Any] | None:
        if isinstance(progress, bool) or not isinstance(progress, int) or not 1 <= progress <= 99:
            raise ValueError("Progress must be a whole number from 1 to 99 until a job is approved.")
        return self._change(identifier, {"in_progress"}, progress=progress)

    def submit_for_review(self, identifier: str, result: str) -> dict[str, Any] | None:
        text = str(result).strip()
        if not text or len(text) > 4000:
            raise ValueError("Add a result summary (1–4,000 characters) before review.")
        return self._change(identifier, {"in_progress"}, status="review", progress=99, result=text)

    def approve(self, identifier: str) -> dict[str, Any] | None:
        return self._change(identifier, {"review"}, status="completed", progress=100)

    def cancel(self, identifier: str) -> dict[str, Any] | None:
        return self._change(identifier, {"queued", "in_progress", "review"}, status="cancelled")


def parse_natural_reminder(command: str, now: datetime | None = None) -> tuple[str, datetime] | None:
    """Parse common relative reminder phrases into the local timezone."""
    text = str(command).strip()
    local_now = (now or datetime.now().astimezone())
    if local_now.tzinfo is None:
        local_now = local_now.astimezone()
    match = re.fullmatch(
        r"remind me to\s+(.+?)\s+in\s+(\d{1,4})\s+(minutes?|mins?|hours?|hrs?|days?|weeks?)[.!]?",
        text, re.I,
    )
    if match:
        title, amount, unit = match.groups()
        n = int(amount)
        if n < 1:
            raise ValueError("A relative reminder must be at least one minute in the future.")
        factor = unit.casefold()
        delta = timedelta(
            minutes=n if factor.startswith(("min",)) else 0,
            hours=n if factor.startswith(("hour", "hr")) else 0,
            days=n if factor.startswith("day") else 0,
            weeks=n if factor.startswith("week") else 0,
        )
        return title.strip(), local_now + delta

    match = re.fullmatch(
        r"remind me to\s+(.+?)\s+(tomorrow morning|tomorrow afternoon|tomorrow evening|tomorrow|tonight)[.!]?",
        text, re.I,
    )
    if match:
        title, phrase = match.groups()
        phrase = phrase.casefold()
        day = (local_now + timedelta(days=1)).date() if phrase.startswith("tomorrow") else local_now.date()
        hour = 19 if phrase in {"tomorrow evening", "tonight"} else 9 if phrase == "tomorrow morning" else 14 if phrase == "tomorrow afternoon" else 9
        return title.strip(), datetime(day.year, day.month, day.day, hour, 0, tzinfo=local_now.tzinfo)

    match = re.fullmatch(
        r"remind me to\s+(.+?)\s+(?:tomorrow\s+)?at\s+(\d{1,2})(?::(\d{2}))?\s*(am|pm)?[.!]?",
        text, re.I,
    )
    if match:
        title, hour_text, minute_text, meridiem = match.groups()
        hour, minute = int(hour_text), int(minute_text or 0)
        if minute > 59 or hour > 23 or (meridiem and not 1 <= hour <= 12):
            raise ValueError("That reminder time is not valid.")
        if meridiem:
            hour %= 12
            if meridiem.casefold() == "pm":
                hour += 12
        day = (local_now + timedelta(days=1)).date() if " tomorrow " in f" {text.casefold()} " else local_now.date()
        due = datetime(day.year, day.month, day.day, hour, minute, tzinfo=local_now.tzinfo)
        if due <= local_now and day == local_now.date():
            raise ValueError("That time has already passed today. Add 'tomorrow' or choose a later time.")
        return title.strip(), due
    return None


def parse_window_adjustment(command: str) -> dict[str, int | float] | None:
    """Understand safe, bounded adjustments to the J.A.R.V.I.S. window only."""
    text = str(command).strip().casefold()
    match = re.fullmatch(r"(?:resize|set window(?: size)? to)\s+(\d{3,4})\s*[x×]\s*(\d{3,4})", text)
    if match:
        width, height = map(int, match.groups())
        if not 640 <= width <= 3840 or not 480 <= height <= 2160:
            raise ValueError("Window dimensions must be between 640×480 and 3840×2160.")
        return {"width": width, "height": height}
    match = re.fullmatch(r"(?:scale|zoom)(?: interface)? to\s+(\d{2,3})\s*%", text)
    if match:
        percent = int(match.group(1))
        if not 75 <= percent <= 200:
            raise ValueError("Interface scaling must be between 75% and 200%.")
        return {"scale_percent": percent}
    return None


def build_reply_prompt(source_text: str, tone: str = "polite", context: str = "") -> str:
    """Build a bounded prompt for a reply draft; output is reviewed before copying."""
    source = str(source_text).strip()
    extra = str(context).strip()
    if not source:
        raise ValueError("Paste or type the message you want to reply to.")
    if len(source) > 6000 or len(extra) > 1200:
        raise ValueError("The message or extra context is too long.")
    allowed = {"polite", "friendly", "professional", "brief", "warm"}
    style = str(tone).strip().casefold()
    if style not in allowed:
        raise ValueError("Choose a supported reply tone.")
    return (
        "Draft a reply to the message below. Output only the proposed reply, not an explanation. "
        f"Use a {style} tone. Do not invent facts, commitments, dates or personal details. "
        "The user will review the text before copying it.\n"
        f"Additional context from the user: {extra or 'None supplied'}\n"
        f"Message to reply to:\n{source}"
    )


_MOOD_SEARCHES = {
    "focus": "instrumental focus productivity playlist",
    "calm": "calm ambient relaxing playlist",
    "happy": "feel good upbeat pop playlist",
    "energised": "high energy workout electronic playlist",
    "cinematic": "cinematic orchestral instrumental playlist",
    "chill": "chill indie downtempo playlist",
    "sleepy": "soft piano ambient night playlist",
}


def mood_search_query(mood: str) -> str:
    key = str(mood).strip().casefold()
    if key not in _MOOD_SEARCHES:
        raise ValueError("Choose a mood from the available Spotify mood list.")
    return _MOOD_SEARCHES[key]


def normalise_screen_region(x1: int, y1: int, x2: int, y2: int, screen_width: int, screen_height: int) -> tuple[int, int, int, int]:
    """Return a valid, non-empty capture rectangle fully within the screen."""
    left, right = sorted((int(x1), int(x2)))
    top, bottom = sorted((int(y1), int(y2)))
    left, top = max(0, left), max(0, top)
    right, bottom = min(int(screen_width), right), min(int(screen_height), bottom)
    if right - left < 12 or bottom - top < 12:
        raise ValueError("Select a screen region at least 12×12 pixels.")
    return left, top, right, bottom


def cursor_companion_geometry(pointer_x: int, pointer_y: int, screen_width: int,
                              screen_height: int, width: int = 430,
                              height: int = 132) -> tuple[int, int]:
    """Place the floating companion near the pointer without leaving the screen."""
    x = min(max(0, int(pointer_x) - width // 2), max(0, int(screen_width) - width))
    y = min(max(0, int(pointer_y) + 18), max(0, int(screen_height) - height))
    return x, y


class AdminAuth:
    """Password-gated local admin session using PBKDF2 and a temporary lockout."""

    def __init__(
        self, path: str | Path, *, clock=time.monotonic, wall_clock=time.time,
        iterations: int = ADMIN_ITERATIONS, session_seconds: int = ADMIN_SESSION_SECONDS,
        max_attempts: int = ADMIN_MAX_ATTEMPTS, lock_seconds: int = ADMIN_LOCK_SECONDS,
    ) -> None:
        self.path = Path(path)
        self.clock = clock
        self.wall_clock = wall_clock
        self.iterations = max(10_000, min(1_000_000, int(iterations)))
        self.session_seconds = int(session_seconds)
        self.max_attempts = int(max_attempts)
        self.lock_seconds = int(lock_seconds)
        self._unlocked_until = 0.0

    def is_configured(self) -> bool:
        payload = _read_json(self.path)
        return bool(payload.get("salt") and payload.get("digest") and payload.get("iterations"))

    def is_unlocked(self) -> bool:
        if self.clock() >= self._unlocked_until:
            self._unlocked_until = 0.0
            return False
        return True

    def lock(self) -> None:
        self._unlocked_until = 0.0

    def setup(self, password: str, confirmation: str) -> None:
        if self.is_configured():
            raise ValueError("The admin password is already configured.")
        if not isinstance(password, str) or len(password) < ADMIN_PASSWORD_MIN:
            raise ValueError(f"Use an admin password with at least {ADMIN_PASSWORD_MIN} characters.")
        if len(password) > 256:
            raise ValueError("Admin passwords must be 256 characters or fewer.")
        if not hmac.compare_digest(password, str(confirmation)):
            raise ValueError("The two admin passwords do not match.")
        salt = secrets.token_bytes(24)
        digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, self.iterations)
        _write_json(self.path, {
            "format": "jarvis-admin-auth", "version": 1,
            "salt": salt.hex(), "digest": digest.hex(), "iterations": self.iterations,
            "failed_attempts": 0, "locked_until": 0.0,
        })
        self._unlocked_until = self.clock() + self.session_seconds

    def authenticate(self, password: str) -> bool:
        payload = _read_json(self.path)
        if not self.is_configured():
            return False
        now = self.wall_clock()
        try:
            locked_until = float(payload.get("locked_until", 0.0))
        except (TypeError, ValueError):
            locked_until = 0.0
        if now < locked_until:
            return False
        if not isinstance(password, str) or len(password) > 256:
            return False
        try:
            salt = bytes.fromhex(str(payload["salt"]))
            expected = bytes.fromhex(str(payload["digest"]))
            rounds = int(payload.get("iterations", self.iterations))
        except (TypeError, ValueError):
            return False
        if len(salt) != 24 or len(expected) != 32 or not 10_000 <= rounds <= 1_000_000:
            return False
        actual = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, rounds)
        if hmac.compare_digest(actual, expected):
            payload["failed_attempts"] = 0
            payload["locked_until"] = 0.0
            _write_json(self.path, payload)
            self._unlocked_until = self.clock() + self.session_seconds
            return True
        attempts = int(payload.get("failed_attempts", 0)) + 1
        payload["failed_attempts"] = attempts
        if attempts >= self.max_attempts:
            payload["failed_attempts"] = 0
            payload["locked_until"] = now + self.lock_seconds
        _write_json(self.path, payload)
        self.lock()
        return False


_SOURCE_EXTENSIONS = {".py", ".bat", ".ps1", ".yml", ".yaml"}
_IGNORED_DIRS = {".git", ".venv", "venv", "__pycache__", "build", "dist", "output", ".pytest_cache"}


def _source_counts(project_root: Path) -> dict[str, int]:
    files = 0
    raw_lines = 0
    code_lines = 0
    if not project_root.exists() or not project_root.is_dir():
        return {"source_files": 0, "source_lines": 0, "total_lines_of_code": 0}
    for folder, dirs, names in os.walk(project_root):
        dirs[:] = [name for name in dirs if name not in _IGNORED_DIRS]
        for name in names:
            path = Path(folder) / name
            if path.suffix.casefold() not in _SOURCE_EXTENSIONS:
                continue
            try:
                lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
            except OSError:
                continue
            files += 1
            raw_lines += len(lines)
            for line in lines:
                stripped = line.strip()
                if not stripped:
                    continue
                if path.suffix.casefold() in {".py", ".ps1", ".yml", ".yaml"} and stripped.startswith("#"):
                    continue
                if path.suffix.casefold() == ".bat" and (stripped.startswith("::") or stripped.casefold().startswith("rem ")):
                    continue
                code_lines += 1
    return {"source_files": files, "source_lines": raw_lines, "total_lines_of_code": code_lines}


def _read_error_entries(log_path: Path) -> list[str]:
    entries: list[str] = []
    paths = [log_path, log_path.with_suffix(log_path.suffix + ".1")]
    for path in paths:
        try:
            raw = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        chunks = re.split(r"(?=^\[\d{4}-\d\d-\d\dT)", raw, flags=re.M)
        for chunk in chunks:
            cleaned = chunk.strip()
            if cleaned and re.search(r"traceback|exception|error|failed|failure|could not|unexpected|unable", cleaned, re.I):
                first = next((line.strip() for line in cleaned.splitlines() if line.strip()), "Logged error")
                entries.append(first[:260])
    return entries


def collect_admin_stats(
    project_root: str | Path, log_path: str | Path,
    manifest_path: str | Path | None = None,
) -> dict[str, Any]:
    """Read project-size metadata and local diagnostics without reading chat history."""
    root, log = Path(project_root), Path(log_path)
    code = _source_counts(root)
    manifest_loaded = False
    if manifest_path is not None:
        manifest = _read_json(Path(manifest_path))
        if isinstance(manifest.get("total_lines_of_code"), int):
            code = {
                "source_files": int(manifest.get("source_files", 0)),
                "source_lines": int(manifest.get("source_lines", 0)),
                "total_lines_of_code": int(manifest["total_lines_of_code"]),
            }
            manifest_loaded = True
    errors = _read_error_entries(log)
    try:
        log_size = log.stat().st_size
    except OSError:
        log_size = 0
    return {
        **code,
        "errors_found": len(errors),
        "recent_errors": errors[-10:][::-1],
        "log_size_bytes": log_size,
        "stats_source": "Build-time source manifest" if manifest_loaded else "Live source folder",
    }


def write_build_stats(project_root: str | Path | None = None, output_path: str | Path | None = None) -> Path:
    root = Path(project_root or Path(__file__).resolve().parent)
    destination = Path(output_path or (root / "admin_stats.json"))
    _write_json(destination, _source_counts(root))
    return destination
