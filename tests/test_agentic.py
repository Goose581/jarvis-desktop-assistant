from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import jarvis_agentic as agentic
import jarvis_workspace as workspace


class AgenticFeatureTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.data = self.root / "data"
        self.library = self.root / "library"
        self.library.mkdir()
        self.env = patch.dict(os.environ, {"LOCALAPPDATA": str(self.data)}, clear=False)
        self.env.start()
        self.addCleanup(self.env.stop)

    def test_profile_and_goal_lifecycle(self):
        profile = agentic.ProfileManager()
        saved = profile.update(name="Alex", timezone="Europe/London", priorities="Finish the project")
        self.assertEqual(profile.get()["name"], "Alex")
        goal = agentic.GoalManager().add("Finish project", "2026-12-20", "high", ["Plan", "Build"])
        changed = agentic.GoalManager().progress(goal["id"][:8], 60)
        self.assertEqual(changed["progress"], 60)
        complete = agentic.GoalManager().progress(goal["id"][:8], 100)
        self.assertTrue(complete["completed"])
        with self.assertRaises(ValueError):
            agentic.GoalManager().progress(goal["id"][:8], 101)

    def test_capture_project_and_agenda(self):
        inbox = agentic.CaptureInbox()
        item = inbox.add("Review the GUI", "task")
        self.assertEqual(inbox.list()[0]["content"], "Review the GUI")
        self.assertTrue(inbox.complete(item["id"][:8]))
        self.assertEqual(inbox.list(), [])
        projects = agentic.ProjectManager()
        projects.add("JARVIS", "Desktop assistant")
        with self.assertRaises(ValueError):
            projects.add("jarvis", "Duplicate")
        agenda = agentic.AgendaManager().add("Review", ["Progress", "Blockers"])
        self.assertEqual(agenda["topics"], ["Progress", "Blockers"])

    def test_appointments_export_valid_ics(self):
        events = agentic.AppointmentManager()
        events.add("Project review", "2026-12-05T18:00", "2026-12-05T18:30", "Desk")
        path = events.export_ics(self.root / "calendar.ics")
        content = path.read_text(encoding="utf-8")
        self.assertIn("BEGIN:VCALENDAR", content)
        self.assertIn("SUMMARY:Project review", content)
        self.assertIn("END:VCALENDAR", content)
        with self.assertRaises(ValueError):
            events.add("Bad event", "2026-12-05T19:00", "2026-12-05T18:00")

    def test_routine_journal_decision_and_reading_queue(self):
        routines = agentic.RoutineManager()
        routine = routines.add("Start work", ["Review priorities", "Start timer"])
        self.assertTrue(routines.complete_step(routine["id"][:8], 1))
        self.assertTrue(routines.list()[0]["steps"][0]["done"])
        journal = agentic.JournalManager()
        journal.add("Finished the GUI tests")
        self.assertEqual(len(journal.search("GUI")), 1)
        decision = agentic.DecisionLog().add("JARVIS", "Keep inference local", "Avoid cloud requirements")
        self.assertEqual(decision["project"], "JARVIS")
        queue = agentic.ReadingQueue()
        queue.add("Python docs", "https://docs.python.org/3/")
        with self.assertRaises(ValueError):
            queue.add("Bad link", "file:///etc/passwd")

    def test_document_library_search_read_and_limits(self):
        note = self.library / "release-notes.md"
        note.write_text("The JARVIS release checklist needs a checksum and installer.", encoding="utf-8")
        secret = self.library / ".env"
        secret.write_text("not indexed", encoding="utf-8")
        binary = self.library / "photo.png"
        binary.write_bytes(b"not text")
        docs = agentic.DocumentLibrary()
        docs.add_folder(str(self.library))
        results = docs.search("release installer")
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0]["name"], "release-notes.md")
        self.assertIn("checksum", docs.read_file(str(note)))
        with self.assertRaises(ValueError):
            docs.read_file(str(binary))
        link = self.library / "linked-notes.md"
        try:
            link.symlink_to(note)
        except (OSError, NotImplementedError):
            pass
        else:
            with self.assertRaises(ValueError):
                docs.read_file(str(link))
        with self.assertRaises(ValueError):
            docs.add_folder(str(note))

    def test_command_dispatch_covers_agentic_features(self):
        commands = [
            ("Set profile: name=Alex; timezone=Europe/London", "Personal Profile updated"),
            ("Add goal: Finish tests | target=2026-12-20 | priority=high | milestones=Run CI;Check UI", "Goal added"),
            ("Capture idea: Better telemetry", "Capture Inbox"),
            ("Create project: Test project | A local project", "Project space created"),
            ("Add appointment: Review | 2026-12-05T18:00 | 2026-12-05T18:30", "Appointment saved"),
            ("Create agenda: Review | Progress;Next steps", "Meeting agenda saved"),
            ("Create routine: Start | Review tasks;Start timer", "Routine 'Start' saved"),
            ("Journal: Finished the test run", "Journal entry saved"),
            ("Record decision: Test project | Keep it local | Simpler deployment", "Decision recorded"),
            ("Add to reading list: Python docs | https://docs.python.org/3/", "Reading Queue"),
            ("Create my daily brief", "DAILY BRIEF"),
            ("Create weekly review", "WEEKLY REVIEW"),
        ]
        for command, expected in commands:
            with self.subTest(command=command):
                result = workspace.dispatch_command(command)
                self.assertIn(expected, result)

    def test_file_commands_use_explicit_user_selected_folder(self):
        note = self.library / "jarvis.md"
        note.write_text("Memory vault and local model project notes", encoding="utf-8")
        result = workspace.dispatch_command(f'Add library folder: "{self.library}"')
        self.assertIn("Document Library folder added", result)
        found = workspace.dispatch_command("Search files: memory vault")
        self.assertIn("jarvis.md", found)
        read = workspace.dispatch_command(f'Read file: "{note}"')
        self.assertIn("local model project notes", read)


    def test_agentic_module_is_in_release_build_and_ci_compile_steps(self):
        project_root = Path(__file__).resolve().parents[1]
        build = (project_root / "build_release.bat").read_text(encoding="utf-8")
        workflow = (project_root / ".github" / "workflows" / "windows-ci.yml").read_text(encoding="utf-8")
        self.assertIn("jarvis_agentic.py", build)
        self.assertIn("jarvis_agentic.py", workflow)


if __name__ == "__main__":
    unittest.main()
