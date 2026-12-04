"""Local-first personal workspace extensions for J.A.R.V.I.S.

All records are explicitly created by the user and stored in the per-user
JARVIS folder. File access is read-only and limited to common text formats.
"""
from __future__ import annotations

import json
import os
import re
import uuid
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

MAX_RECORDS = 2_000
MAX_STORE_BYTES = 2_000_000
TEXT_EXTENSIONS = {".txt", ".md", ".csv", ".json", ".log"}


def _data_path(name: str) -> Path:
    root = Path(os.environ.get("LOCALAPPDATA") or os.environ.get("APPDATA") or Path.home()) / "JARVIS"
    return root / name


def _clean(value: Any, label: str, limit: int = 500) -> str:
    if not isinstance(value, str):
        raise ValueError(f"{label} must be text.")
    value = value.strip()
    if not value:
        raise ValueError(f"{label} cannot be empty.")
    if len(value) > limit:
        raise ValueError(f"{label} must be {limit} characters or fewer.")
    return value


def _stamp() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _parse_datetime(value: str, label: str) -> datetime:
    raw = _clean(value, label, 80).replace("Z", "+00:00")
    try:
        parsed = datetime.fromisoformat(raw)
    except ValueError as exc:
        raise ValueError(f"{label} must be an ISO date/time such as 2026-12-04T18:30.") from exc
    if parsed.tzinfo is None:
        parsed = parsed.astimezone()
    return parsed


class _Store:
    def __init__(self, path: str | Path, *, object_store: bool = False) -> None:
        self.path = Path(path)
        self.object_store = object_store

    def read(self) -> list[dict[str, Any]]:
        if not self.path.exists():
            return []
        if self.path.stat().st_size > MAX_STORE_BYTES:
            raise ValueError("The local J.A.R.V.I.S. data file is larger than the safety limit.")
        payload = json.loads(self.path.read_text(encoding="utf-8"))
        if not isinstance(payload, list) or any(not isinstance(row, dict) for row in payload):
            raise ValueError("The local J.A.R.V.I.S. data file has an invalid format.")
        return payload[-MAX_RECORDS:]

    def write(self, rows: list[dict[str, Any]]) -> None:
        if len(rows) > MAX_RECORDS:
            raise ValueError("This local collection has reached its record limit.")
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temp = self.path.with_name(self.path.name + f".{os.getpid()}.tmp")
        try:
            temp.write_text(json.dumps(rows, ensure_ascii=False, indent=2), encoding="utf-8")
            if temp.stat().st_size > MAX_STORE_BYTES:
                raise ValueError("The local J.A.R.V.I.S. data file would exceed its size limit.")
            temp.replace(self.path)
        finally:
            temp.unlink(missing_ok=True)

    def add(self, values: dict[str, Any]) -> dict[str, Any]:
        rows = self.read()
        if len(rows) >= MAX_RECORDS:
            raise ValueError("This local collection is full.")
        item = {"id": uuid.uuid4().hex, "created_at": _stamp(), **values}
        rows.append(item)
        self.write(rows)
        return dict(item)

    def update(self, identifier: str, values: dict[str, Any]) -> dict[str, Any] | None:
        rows = self.read()
        row = next((item for item in rows if item.get("id", "").startswith(identifier)), None)
        if row is None or sum(1 for item in rows if item.get("id", "").startswith(identifier)) != 1:
            return None
        row.update(values)
        row["updated_at"] = _stamp()
        self.write(rows)
        return dict(row)

    def delete(self, identifier: str) -> bool:
        rows = self.read()
        remaining = [item for item in rows if not item.get("id", "").startswith(identifier)]
        if len(remaining) == len(rows) or sum(1 for item in rows if item.get("id", "").startswith(identifier)) != 1:
            return False
        self.write(remaining)
        return True


class ProfileManager:
    """A single editable profile; nothing is imported or inferred automatically."""
    def __init__(self, path: str | Path | None = None) -> None:
        self.path = Path(path or _data_path("personal_profile.json"))

    def get(self) -> dict[str, str]:
        if not self.path.exists():
            return {}
        if self.path.stat().st_size > 32_000:
            raise ValueError("The personal profile file is larger than the safety limit.")
        payload = json.loads(self.path.read_text(encoding="utf-8"))
        return payload if isinstance(payload, dict) else {}

    def update(self, **fields: str) -> dict[str, str]:
        allowed = {"name": 80, "timezone": 80, "role": 120, "about": 600, "preferences": 400, "priorities": 400}
        current = self.get()
        for key, value in fields.items():
            if key not in allowed:
                raise ValueError(f"Unsupported profile field: {key}.")
            cleaned = _clean(value, key.title(), allowed[key])
            current[key] = cleaned
        current["updated_at"] = _stamp()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temp = self.path.with_name(self.path.name + ".tmp")
        temp.write_text(json.dumps(current, ensure_ascii=False, indent=2), encoding="utf-8")
        temp.replace(self.path)
        return current


class GoalManager:
    def __init__(self, path: str | Path | None = None) -> None:
        self.store = _Store(path or _data_path("goals.json"))

    def add(self, title: str, target: str = "", priority: str = "normal", milestones: list[str] | None = None) -> dict[str, Any]:
        title = _clean(title, "Goal", 240)
        priority = priority.casefold().strip()
        if priority not in {"low", "normal", "high"}:
            raise ValueError("Goal priority must be low, normal or high.")
        target = target.strip()
        if target:
            try:
                date.fromisoformat(target)
            except ValueError as exc:
                raise ValueError("Goal target must use YYYY-MM-DD.") from exc
        steps = [_clean(item, "Milestone", 160) for item in (milestones or [])[:20]]
        return self.store.add({"title": title, "target": target, "priority": priority,
                               "progress": 0, "milestones": steps, "completed": False})

    def list(self) -> list[dict[str, Any]]:
        return self.store.read()

    def progress(self, identifier: str, percent: int) -> dict[str, Any] | None:
        if isinstance(percent, bool) or not isinstance(percent, int) or not 0 <= percent <= 100:
            raise ValueError("Goal progress must be a whole percentage from 0 to 100.")
        return self.store.update(identifier, {"progress": percent, "completed": percent == 100})


class CaptureInbox:
    def __init__(self, path: str | Path | None = None) -> None:
        self.store = _Store(path or _data_path("capture_inbox.json"))

    def add(self, content: str, kind: str = "idea") -> dict[str, Any]:
        kind = kind.casefold().strip()
        if kind not in {"idea", "note", "task", "link"}:
            raise ValueError("Capture type must be idea, note, task or link.")
        return self.store.add({"content": _clean(content, "Capture", 2_000), "kind": kind, "done": False})

    def list(self, include_done: bool = False) -> list[dict[str, Any]]:
        rows = self.store.read()
        return rows if include_done else [row for row in rows if not row.get("done")]

    def complete(self, identifier: str) -> bool:
        return self.store.update(identifier, {"done": True}) is not None


class ProjectManager:
    def __init__(self, path: str | Path | None = None) -> None:
        self.store = _Store(path or _data_path("projects.json"))

    def add(self, name: str, description: str = "") -> dict[str, Any]:
        name = _clean(name, "Project name", 100)
        description = _clean(description, "Project description", 800) if description.strip() else ""
        if any(row.get("name", "").casefold() == name.casefold() for row in self.store.read()):
            raise ValueError("A project with that name already exists.")
        return self.store.add({"name": name, "description": description, "status": "active"})

    def list(self) -> list[dict[str, Any]]:
        return self.store.read()


class AppointmentManager:
    def __init__(self, path: str | Path | None = None) -> None:
        self.store = _Store(path or _data_path("appointments.json"))

    def add(self, title: str, start: str, end: str, location: str = "") -> dict[str, Any]:
        title = _clean(title, "Appointment", 180)
        begins, finishes = _parse_datetime(start, "Start"), _parse_datetime(end, "End")
        if finishes <= begins:
            raise ValueError("The appointment end must be after its start.")
        place = location.strip()
        if len(place) > 200:
            raise ValueError("Location must be 200 characters or fewer.")
        return self.store.add({"title": title, "start": begins.isoformat(), "end": finishes.isoformat(),
                               "location": place})

    def list(self) -> list[dict[str, Any]]:
        return sorted(self.store.read(), key=lambda row: row.get("start", ""))

    def export_ics(self, path: str | Path | None = None) -> Path:
        target = Path(path or _data_path("JARVIS-calendar.ics"))
        target.parent.mkdir(parents=True, exist_ok=True)
        def escape(value: str) -> str:
            return value.replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,").replace("\n", "\\n")
        def utc(value: str) -> str:
            return _parse_datetime(value, "Appointment time").astimezone(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        lines = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//JARVIS//Local Calendar//EN"]
        for event in self.list():
            lines.extend(["BEGIN:VEVENT", f"UID:{event['id']}@jarvis.local",
                          f"DTSTAMP:{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')}",
                          f"DTSTART:{utc(event['start'])}", f"DTEND:{utc(event['end'])}",
                          f"SUMMARY:{escape(event['title'])}"])
            if event.get("location"):
                lines.append(f"LOCATION:{escape(event['location'])}")
            lines.append("END:VEVENT")
        lines.append("END:VCALENDAR")
        target.write_text("\r\n".join(lines) + "\r\n", encoding="utf-8")
        return target


class AgendaManager:
    def __init__(self, path: str | Path | None = None) -> None:
        self.store = _Store(path or _data_path("meeting_agendas.json"))

    def add(self, title: str, topics: list[str]) -> dict[str, Any]:
        name = _clean(title, "Meeting title", 180)
        clean_topics = [_clean(topic, "Agenda item", 240) for topic in topics[:20]]
        if not clean_topics:
            raise ValueError("Add at least one agenda item.")
        return self.store.add({"title": name, "topics": clean_topics})


class RoutineManager:
    def __init__(self, path: str | Path | None = None) -> None:
        self.store = _Store(path or _data_path("routines.json"))

    def add(self, title: str, steps: list[str]) -> dict[str, Any]:
        name = _clean(title, "Routine name", 120)
        clean_steps = [_clean(step, "Routine step", 180) for step in steps[:30]]
        if not clean_steps:
            raise ValueError("A routine needs at least one step.")
        return self.store.add({"title": name, "steps": [{"title": step, "done": False} for step in clean_steps]})

    def list(self) -> list[dict[str, Any]]:
        return self.store.read()

    def complete_step(self, identifier: str, step_number: int) -> bool:
        rows = self.store.read()
        found = [row for row in rows if row.get("id", "").startswith(identifier)]
        if len(found) != 1:
            return False
        steps = found[0].get("steps", [])
        if not 1 <= step_number <= len(steps):
            raise ValueError("Routine step number is outside the list.")
        steps[step_number - 1]["done"] = True
        return self.store.update(found[0]["id"], {"steps": steps}) is not None


class JournalManager:
    def __init__(self, path: str | Path | None = None) -> None:
        self.store = _Store(path or _data_path("journal.json"))

    def add(self, content: str) -> dict[str, Any]:
        return self.store.add({"content": _clean(content, "Journal entry", 4_000)})

    def search(self, query: str = "") -> list[dict[str, Any]]:
        rows = self.store.read()
        needle = query.casefold().strip()
        return [row for row in rows if not needle or needle in row.get("content", "").casefold()]


class DecisionLog:
    def __init__(self, path: str | Path | None = None) -> None:
        self.store = _Store(path or _data_path("decisions.json"))

    def add(self, project: str, decision: str, reason: str = "") -> dict[str, Any]:
        return self.store.add({"project": _clean(project, "Project", 100),
                               "decision": _clean(decision, "Decision", 600),
                               "reason": _clean(reason, "Reason", 800) if reason.strip() else ""})


class ReadingQueue:
    def __init__(self, path: str | Path | None = None) -> None:
        self.store = _Store(path or _data_path("reading_queue.json"))

    def add(self, title: str, url: str, notes: str = "") -> dict[str, Any]:
        name = _clean(title, "Reading item", 180)
        link = _clean(url, "URL", 2_048)
        parsed = urlsplit(link)
        if parsed.scheme not in {"http", "https"} or not parsed.hostname:
            raise ValueError("Reading items must use a valid HTTP or HTTPS URL.")
        return self.store.add({"title": name, "url": link,
                               "notes": notes.strip()[:500], "read": False})


class DocumentLibrary:
    """User-selected folders and read-only text-file search; no whole-drive scan."""
    def __init__(self, path: str | Path | None = None) -> None:
        self.store = _Store(path or _data_path("document_folders.json"), object_store=True)

    def add_folder(self, folder: str) -> dict[str, Any]:
        try:
            resolved = Path(_clean(folder, "Folder path", 1_000)).expanduser().resolve(strict=True)
        except (OSError, RuntimeError) as exc:
            raise ValueError("Choose an existing folder.") from exc
        if not resolved.is_dir():
            raise ValueError("The selected path is not a folder.")
        existing = self.store.read()
        if any(row.get("path", "").casefold() == str(resolved).casefold() for row in existing):
            raise ValueError("That folder is already in your Document Library.")
        return self.store.add({"path": str(resolved)})

    def folders(self) -> list[dict[str, Any]]:
        return self.store.read()

    def search(self, query: str, *, max_results: int = 12) -> list[dict[str, str]]:
        terms = [term for term in re.findall(r"[\w'-]{2,}", query.casefold()) if term]
        if not terms:
            raise ValueError("Enter one or more words to search for.")
        matches: list[dict[str, str]] = []
        inspected = 0
        for entry in self.folders():
            root = Path(entry["path"])
            if not root.is_dir():
                continue
            try:
                candidates = root.rglob("*")
                for path in candidates:
                    if inspected >= 2_000 or len(matches) >= max_results:
                        return matches
                    if not path.is_file() or path.is_symlink() or path.suffix.casefold() not in TEXT_EXTENSIONS:
                        continue
                    if any(part.startswith(".") for part in path.relative_to(root).parts):
                        continue
                    inspected += 1
                    try:
                        if path.stat().st_size > 256_000:
                            continue
                        content = path.read_text(encoding="utf-8", errors="replace")
                    except OSError:
                        continue
                    haystack = content.casefold()
                    score = sum(haystack.count(term) for term in terms)
                    if score:
                        first = min((haystack.find(term) for term in terms if term in haystack), default=0)
                        snippet = re.sub(r"\s+", " ", content[max(0, first - 90):first + 180]).strip()
                        matches.append({"path": str(path), "name": path.name, "snippet": snippet, "matches": str(score)})
            except OSError:
                continue
        matches.sort(key=lambda row: int(row["matches"]), reverse=True)
        return matches[:max_results]

    @staticmethod
    def read_file(file_path: str, *, max_chars: int = 12_000) -> str:
        try:
            candidate = Path(_clean(file_path, "File path", 1_000)).expanduser()
            if candidate.is_symlink():
                raise ValueError("Symbolic links are not accepted.")
            path = candidate.resolve(strict=True)
            if not path.is_file() or path.suffix.casefold() not in TEXT_EXTENSIONS:
                raise ValueError("For safety, J.A.R.V.I.S. can read only regular TXT, Markdown, CSV, JSON and LOG files.")
            if path.stat().st_size > 80_000:
                raise ValueError("That text file is larger than 80 KB. Select a smaller file.")
            text = path.read_text(encoding="utf-8", errors="replace")
            return f"File: {path.name}\n\n{text[:max_chars]}" + ("\n… [content truncated]" if len(text) > max_chars else "")
        except (OSError, RuntimeError) as exc:
            raise ValueError("The selected file could not be read.") from exc


def build_daily_brief(now: datetime | None = None) -> str:
    """Combine local goals, tasks, reminders and appointments into a short brief."""
    from jarvis_workspace import TaskManager, ReminderManager
    moment = now or datetime.now().astimezone()
    today = moment.date()
    tasks = TaskManager().list(include_completed=False)
    reminders = [row for row in ReminderManager().list() if not row.get("dismissed")]
    goals = GoalManager().list()
    events = AppointmentManager().list()
    captures = CaptureInbox().list()
    due_tasks = [row for row in tasks if row.get("due") and str(row["due"])[:10] <= today.isoformat()]
    due_reminders = []
    for row in reminders:
        try:
            if _parse_datetime(row["due"], "Reminder").date() <= today:
                due_reminders.append(row)
        except (KeyError, ValueError):
            continue
    today_events = [row for row in events if str(row.get("start", ""))[:10] == today.isoformat()]
    open_goals = [row for row in goals if not row.get("completed")]
    lines = [f"DAILY BRIEF · {today.isoformat()}",
             f"Open tasks: {len(tasks)} ({len(due_tasks)} due today or overdue).",
             f"Reminders awaiting attention: {len(due_reminders)}.",
             f"Active goals: {len(open_goals)}.",
             f"Unsorted captures: {len(captures)}.",
             f"Appointments today: {len(today_events)}."]
    for label, rows, key in (("Priority tasks", due_tasks[:5], "title"),
                             ("Appointments", today_events[:5], "title"),
                             ("Goals to move forward", open_goals[:4], "title"),
                             ("Inbox to review", captures[:4], "content")):
        if rows:
            lines.append(label + ":")
            lines.extend(f"• {row.get(key, 'Item')}" for row in rows)
    return "\n".join(lines)


def build_weekly_review(now: datetime | None = None) -> str:
    from jarvis_workspace import TaskManager
    moment = now or datetime.now().astimezone()
    cutoff = moment - timedelta(days=7)
    tasks = TaskManager().list(include_completed=True)
    completed = []
    for row in tasks:
        stamp = row.get("completed_at")
        if row.get("completed") and stamp:
            try:
                if _parse_datetime(stamp, "Completion time") >= cutoff:
                    completed.append(row)
            except ValueError:
                continue
    active = [row for row in tasks if not row.get("completed")]
    goals = GoalManager().list()
    finished_goals = [row for row in goals if row.get("completed")]
    captures = CaptureInbox().list()
    journal = JournalManager().store.read()
    lines = [f"WEEKLY REVIEW · {cutoff.date().isoformat()} to {moment.date().isoformat()}",
             f"Tasks completed: {len(completed)}.",
             f"Tasks still open: {len(active)}.",
             f"Goals completed: {len(finished_goals)} of {len(goals)}.",
             f"Unsorted inbox items: {len(captures)}.",
             f"Journal entries recorded: {len(journal)}."]
    if completed:
        lines.append("Completed this week:")
        lines.extend(f"• {row.get('title', 'Task')}" for row in completed[:10])
    if active:
        lines.append("Still open:")
        lines.extend(f"• {row.get('title', 'Task')}" for row in active[:8])
    return "\n".join(lines)


def dispatch_command(command: str) -> str | None:
    """Handle explicit, deterministic commands for the 15 local-first features."""
    text = command.strip()
    low = text.casefold()

    if low in {"show my profile", "display my profile", "view personal profile"}:
        profile = ProfileManager().get()
        if not profile:
            return "Your Personal Profile is empty. Use: Set profile: name=...; timezone=...; role=...; priorities=...; preferences=..."
        return "PERSONAL PROFILE\n" + "\n".join(f"• {key.replace('_', ' ').title()}: {value}" for key, value in profile.items() if key != "updated_at")

    match = re.fullmatch(r"set profile\s*:\s*(.+)", text, re.I | re.S)
    if match:
        fields: dict[str, str] = {}
        for part in match.group(1).split(";"):
            if "=" not in part:
                raise ValueError("Use profile fields like name=Alex; timezone=Europe/London; priorities=... .")
            key, value = part.split("=", 1)
            fields[key.strip().casefold()] = value.strip()
        saved = ProfileManager().update(**fields)
        return "Personal Profile updated locally: " + ", ".join(sorted(key for key in saved if key != "updated_at")) + "."

    match = re.fullmatch(r"add goal\s*:\s*(.+)", text, re.I | re.S)
    if match:
        parts = [part.strip() for part in match.group(1).split("|")]
        title = parts[0]
        options: dict[str, str] = {}
        for part in parts[1:]:
            if "=" in part:
                key, value = part.split("=", 1)
                options[key.strip().casefold()] = value.strip()
        milestones = [item.strip() for item in options.get("milestones", "").split(";") if item.strip()]
        goal = GoalManager().add(title, options.get("target", ""), options.get("priority", "normal"), milestones)
        return f"Goal added: {goal['title']} (ID {goal['id'][:8]})."
    if low in {"list goals", "show my goals"}:
        rows = GoalManager().list()
        return "\n".join(f"• {row['title']} — {row.get('progress', 0)}% complete; target {row.get('target') or 'not set'} (ID {row['id'][:8]})" for row in rows if not row.get("completed")) or "You have no active goals."
    match = re.fullmatch(r"update goal\s+([a-f0-9]{8,32})\s+to\s+(\d{1,3})%", low)
    if match:
        row = GoalManager().progress(match.group(1), int(match.group(2)))
        return f"Goal progress updated to {row['progress']}%." if row else "I couldn't find that goal ID."
    match = re.fullmatch(r"complete goal\s+([a-f0-9]{8,32})", low)
    if match:
        row = GoalManager().progress(match.group(1), 100)
        return "Goal marked complete." if row else "I couldn't find that goal ID."

    if low in {"daily brief", "create my daily brief", "show my daily brief", "morning brief"}:
        return build_daily_brief()

    match = re.fullmatch(r"capture (idea|note|task|link)\s*:\s*(.+)", text, re.I | re.S)
    if match:
        item = CaptureInbox().add(match.group(2), match.group(1).casefold())
        return f"Saved to your local Capture Inbox as {item['kind']} (ID {item['id'][:8]})."
    if low in {"show my inbox", "list inbox", "show capture inbox"}:
        rows = CaptureInbox().list()
        return "\n".join(f"• [{row['kind']}] {row['content']} (ID {row['id'][:8]})" for row in rows) or "Your Capture Inbox is empty."
    match = re.fullmatch(r"complete capture\s+([a-f0-9]{8,32})", low)
    if match:
        return "Inbox item marked complete." if CaptureInbox().complete(match.group(1)) else "I couldn't find that capture ID."

    match = re.fullmatch(r"create project\s*:\s*(.+)", text, re.I | re.S)
    if match:
        parts = match.group(1).split("|", 1)
        project = ProjectManager().add(parts[0].strip(), parts[1].strip() if len(parts) > 1 else "")
        return f"Project space created: {project['name']} (ID {project['id'][:8]})."
    if low in {"list projects", "show my projects"}:
        rows = ProjectManager().list()
        return "\n".join(f"• {row['name']} — {row.get('description') or 'No description'}" for row in rows) or "You have no project spaces."

    match = re.fullmatch(r"add appointment\s*:\s*(.+)", text, re.I | re.S)
    if match:
        parts = [part.strip() for part in match.group(1).split("|")]
        if len(parts) < 3:
            raise ValueError("Use: Add appointment: title | 2026-12-04T18:00 | 2026-12-04T19:00 | location")
        event = AppointmentManager().add(parts[0], parts[1], parts[2], parts[3] if len(parts) > 3 else "")
        return f"Appointment saved: {event['title']} ({event['start']})."
    if low in {"list appointments", "show my calendar", "list my appointments"}:
        rows = AppointmentManager().list()
        return "\n".join(f"• {row['start']} — {row['title']} {('at ' + row['location']) if row.get('location') else ''}" for row in rows[:20]) or "You have no saved appointments."
    if low in {"export calendar", "export my calendar"}:
        path = AppointmentManager().export_ics()
        return f"Calendar exported as an .ics file: {path}"

    match = re.fullmatch(r"create agenda\s*:\s*(.+)", text, re.I | re.S)
    if match:
        parts = match.group(1).split("|", 1)
        topics = [item.strip() for item in (parts[1] if len(parts) > 1 else "").split(";") if item.strip()]
        agenda = AgendaManager().add(parts[0].strip(), topics)
        return f"Meeting agenda saved for '{agenda['title']}' with {len(agenda['topics'])} item(s)."
    if low in {"list meeting agendas", "show my agendas"}:
        rows = AgendaManager().store.read()
        return "\n".join(f"• {row['title']}: " + "; ".join(row['topics']) for row in rows) or "You have no saved meeting agendas."

    if low in {"weekly review", "create weekly review", "show my weekly review"}:
        return build_weekly_review()

    match = re.fullmatch(r"create routine\s*:\s*(.+)", text, re.I | re.S)
    if match:
        parts = match.group(1).split("|", 1)
        steps = [item.strip() for item in (parts[1] if len(parts) > 1 else "").split(";") if item.strip()]
        routine = RoutineManager().add(parts[0].strip(), steps)
        return f"Routine '{routine['title']}' saved with {len(routine['steps'])} step(s). ID {routine['id'][:8]}."
    if low in {"list routines", "show my routines"}:
        rows = RoutineManager().list()
        return "\n".join(f"• {row['title']} (ID {row['id'][:8]}): " + ", ".join(("✓ " if step['done'] else "○ ") + step['title'] for step in row['steps']) for row in rows) or "You have no saved routines."
    match = re.fullmatch(r"complete routine step\s+([a-f0-9]{8,32})\s+(\d{1,2})", low)
    if match:
        ok = RoutineManager().complete_step(match.group(1), int(match.group(2)))
        return "Routine step marked complete." if ok else "I couldn't find that routine or step."

    match = re.fullmatch(r"journal\s*:\s*(.+)", text, re.I | re.S)
    if match:
        row = JournalManager().add(match.group(1))
        return f"Journal entry saved locally ({row['created_at']})."
    match = re.fullmatch(r"search journal\s*:\s*(.*)", text, re.I | re.S)
    if match:
        rows = JournalManager().search(match.group(1))
        return "\n".join(f"• {row['created_at']}: {row['content']}" for row in rows[-20:]) or "No matching journal entries."

    match = re.fullmatch(r"record decision\s*:\s*(.+)", text, re.I | re.S)
    if match:
        parts = [part.strip() for part in match.group(1).split("|", 2)]
        if len(parts) < 2:
            raise ValueError("Use: Record decision: project | decision | reason")
        row = DecisionLog().add(parts[0], parts[1], parts[2] if len(parts) > 2 else "")
        return f"Decision recorded for {row['project']}."
    if low in {"list decisions", "show decision log"}:
        rows = DecisionLog().store.read()
        return "\n".join(f"• {row['project']}: {row['decision']}" for row in rows[-20:]) or "Your Decision Log is empty."

    match = re.fullmatch(r"add to reading list\s*:\s*(.+)", text, re.I | re.S)
    if match:
        parts = [part.strip() for part in match.group(1).split("|", 1)]
        if len(parts) != 2:
            raise ValueError("Use: Add to reading list: title | https://example.com")
        row = ReadingQueue().add(parts[0], parts[1])
        return f"Added to your Reading Queue: {row['title']}."
    if low in {"show reading list", "list reading list", "list my reading"}:
        rows = ReadingQueue().store.read()
        return "\n".join(f"• {row['title']} — {row['url']}" for row in rows if not row.get("read")) or "Your Reading Queue is empty."

    match = re.fullmatch(r"add library folder\s*:\s*(.+)", text, re.I | re.S)
    if match:
        row = DocumentLibrary().add_folder(match.group(1).strip().strip('"'))
        return f"Document Library folder added: {row['path']}"
    if low in {"list library folders", "show document library"}:
        rows = DocumentLibrary().folders()
        return "\n".join(f"• {row['path']}" for row in rows) or "No folders have been added. Add one with: Add library folder: C:\\Users\\You\\Documents"
    match = re.fullmatch(r"search files\s*:\s*(.+)", text, re.I | re.S)
    if match:
        rows = DocumentLibrary().search(match.group(1))
        return "\n".join(f"• {row['name']} ({row['matches']} matches)\n  {row['path']}\n  {row['snippet']}" for row in rows) or "No matching text files found in your selected library folders."
    match = re.fullmatch(r"read file\s*:\s*(.+)", text, re.I | re.S)
    if match:
        return DocumentLibrary.read_file(match.group(1).strip().strip('"'))

    return None
