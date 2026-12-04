"""Automated tests for the v1.9.0 companion, admin and voice features."""
from __future__ import annotations

import json
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import JARVIS as assistant
import jarvis_companion as companion
import jarvis_workspace as workspace


class CharacterProfileTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.store = companion.CharacterProfileStore(Path(self.temp.name) / "profiles.json")

    def tearDown(self):
        self.temp.cleanup()

    def test_default_profiles_and_active_profile_are_available(self):
        self.assertEqual(self.store.active_name(), "J.A.R.V.I.S.")
        self.assertIn("Analyst", {item["name"] for item in self.store.list_profiles()})
        self.assertIn("practical", self.store.active_instructions())

    def test_profile_selection_is_persisted(self):
        self.store.set_active("Tutor")
        reopened = companion.CharacterProfileStore(self.store.path)
        self.assertEqual(reopened.active_name(), "Tutor")
        self.assertIn("Teach patiently", reopened.active_instructions())

    def test_custom_profile_is_validated_and_selectable(self):
        row = self.store.add_custom("Release Coach", "Focus on safe release checklists.")
        self.assertEqual(row["name"], "Release Coach")
        self.store.set_active("Release Coach")
        self.assertEqual(self.store.active_instructions(), "Focus on safe release checklists.")
        with self.assertRaises(ValueError):
            self.store.add_custom("Release Coach", "Duplicate name")
        with self.assertRaises(ValueError):
            self.store.set_active("Unknown")


class SetupWizardTests(unittest.TestCase):
    def test_completion_flag_survives_reopening(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "setup.json"
            setup = companion.SetupStore(path)
            self.assertFalse(setup.completed())
            setup.mark_completed()
            self.assertTrue(companion.SetupStore(path).completed())


class AgentJobCentreTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.manager = companion.JobManager(Path(self.temp.name) / "jobs.json")

    def tearDown(self):
        self.temp.cleanup()

    def test_job_creates_separate_workspace_folder(self):
        job = self.manager.add("Prepare v1.9.0 notes", "Review the new GUI and test output.")
        self.assertEqual(job["status"], "queued")
        self.assertTrue(Path(job["workspace"]).is_dir())
        self.assertEqual(self.manager.list()[0]["id"], job["id"])

    def test_job_requires_start_review_and_explicit_approval(self):
        job = self.manager.add("Run checks")
        identifier = job["id"]
        with self.assertRaises(ValueError):
            self.manager.submit_for_review(identifier, "Finished")
        self.manager.start(identifier)
        self.manager.update_progress(identifier, 55)
        with self.assertRaises(ValueError):
            self.manager.approve(identifier)
        self.manager.submit_for_review(identifier, "All requested checks completed.")
        completed = self.manager.approve(identifier)
        self.assertEqual(completed["status"], "completed")
        self.assertEqual(completed["progress"], 100)

    def test_progress_and_result_are_bounded(self):
        job = self.manager.add("Bounded job")
        self.manager.start(job["id"])
        with self.assertRaises(ValueError):
            self.manager.update_progress(job["id"], 100)
        with self.assertRaises(ValueError):
            self.manager.submit_for_review(job["id"], " ")

    def test_terminal_jobs_cannot_be_cancelled_or_restarted(self):
        job = self.manager.add("Finished task")
        self.manager.start(job["id"])
        self.manager.submit_for_review(job["id"], "Ready")
        self.manager.approve(job["id"])
        with self.assertRaises(ValueError):
            self.manager.cancel(job["id"])
        with self.assertRaises(ValueError):
            self.manager.start(job["id"])


class NaturalReminderTests(unittest.TestCase):
    def setUp(self):
        self.now = datetime(2026, 12, 4, 12, 0, tzinfo=timezone.utc)

    def test_relative_hours_are_interpreted_from_local_now(self):
        title, due = companion.parse_natural_reminder("Remind me to check the build in 3 hours", self.now)
        self.assertEqual(title, "check the build")
        self.assertEqual(due, self.now + timedelta(hours=3))

    def test_tomorrow_morning_uses_a_clear_default_time(self):
        title, due = companion.parse_natural_reminder("Remind me to review the release tomorrow morning", self.now)
        self.assertEqual(title, "review the release")
        self.assertEqual((due.date().isoformat(), due.hour), ("2026-12-05", 9))

    def test_clock_time_and_meridiem_are_supported(self):
        title, due = companion.parse_natural_reminder("Remind me to join the call tomorrow at 6:30pm", self.now)
        self.assertEqual(title, "join the call")
        self.assertEqual((due.day, due.hour, due.minute), (5, 18, 30))

    def test_invalid_relative_time_is_rejected(self):
        with self.assertRaises(ValueError):
            companion.parse_natural_reminder("Remind me to do something in 0 minutes", self.now)

    def test_workspace_dispatch_creates_reminder(self):
        fake_manager = SimpleNamespace(add=lambda title, due: {"title": title, "due": due})
        with patch.object(workspace, "ReminderManager", return_value=fake_manager):
            result = workspace.dispatch_command("Remind me to test natural reminders in 2 hours")
        self.assertIn("Reminder saved: test natural reminders", result)


class CursorCompanionTests(unittest.TestCase):
    def test_companion_window_stays_inside_screen_bounds(self):
        self.assertEqual(
            companion.cursor_companion_geometry(1900, 1050, 1920, 1080),
            (1490, 948),
        )
        self.assertEqual(
            companion.cursor_companion_geometry(5, 2, 1366, 768),
            (0, 20),
        )


class VisualExplainTests(unittest.TestCase):
    def test_region_is_normalised_and_clipped_to_screen(self):
        self.assertEqual(
            companion.normalise_screen_region(80, 90, -10, 10, 100, 100),
            (0, 10, 80, 90),
        )

    def test_tiny_or_empty_region_is_rejected(self):
        with self.assertRaises(ValueError):
            companion.normalise_screen_region(10, 10, 15, 40, 100, 100)

    def test_image_request_uses_selected_image_and_local_model(self):
        with tempfile.TemporaryDirectory() as folder:
            image_path = Path(folder) / "region.png"
            image_path.write_bytes(b"selected-image-bytes")
            response = SimpleNamespace(message=SimpleNamespace(content="The image shows a settings panel."))
            client = SimpleNamespace(chat=Mock(return_value=response))
            with patch.object(assistant, "create_ollama_client", return_value=client), \
                 patch.object(assistant, "speak") as speak:
                answer = assistant.process_image_request(image_path, "Explain this selected region.")
            self.assertIn("settings panel", answer)
            call = client.chat.call_args.kwargs
            self.assertEqual(call["messages"][1]["images"], [b"selected-image-bytes"])
            speak.assert_called_once_with(answer)

    def test_image_request_rejects_missing_file(self):
        with self.assertRaises(FileNotFoundError):
            assistant.process_image_request(Path("missing-jarvis-image.png"), "Explain this.")


class OnScreenHelperTests(unittest.TestCase):
    def test_window_dimensions_are_parsed_and_bounded(self):
        self.assertEqual(companion.parse_window_adjustment("resize 1280x800"), {"width": 1280, "height": 800})
        with self.assertRaises(ValueError):
            companion.parse_window_adjustment("resize 400x200")

    def test_scaling_supports_75_to_200_percent(self):
        self.assertEqual(companion.parse_window_adjustment("scale interface to 200%"), {"scale_percent": 200})
        with self.assertRaises(ValueError):
            companion.parse_window_adjustment("scale to 250%")


class VoiceStudioTests(unittest.TestCase):
    def test_voice_preferences_are_validated_and_saved(self):
        old_voice, old_rate = assistant.speech_voice_id, assistant.speech_rate
        try:
            with patch.object(assistant, "save_settings") as save:
                result = assistant.set_speech_preferences("test-local-voice", 190)
            self.assertEqual(result, ("test-local-voice", 190))
            save.assert_called_once_with(voice_id="test-local-voice", voice_rate=190)
            self.assertEqual(assistant.speech_voice_id, "test-local-voice")
            self.assertEqual(assistant.speech_rate, 190)
            with self.assertRaises(ValueError):
                assistant.set_speech_preferences("test-local-voice", 500)
        finally:
            assistant.speech_voice_id, assistant.speech_rate = old_voice, old_rate

    def test_local_text_generation_uses_configured_model(self):
        response = SimpleNamespace(message=SimpleNamespace(content="A concise local draft."))
        client = SimpleNamespace(chat=Mock(return_value=response))
        with patch.object(assistant, "create_ollama_client", return_value=client):
            answer = assistant.generate_local_text("Draft a short reply.", "You are helpful.", 200)
        self.assertEqual(answer, "A concise local draft.")
        self.assertEqual(client.chat.call_args.kwargs["model"], assistant.get_model_name())

    def test_local_text_generation_rejects_empty_prompt(self):
        with self.assertRaises(ValueError):
            assistant.generate_local_text("   ")


class ContextualReplyWriterTests(unittest.TestCase):
    def test_reply_prompt_includes_source_and_requested_tone(self):
        prompt = companion.build_reply_prompt("Can we move the meeting?", "professional", "I am free Friday.")
        self.assertIn("professional tone", prompt)
        self.assertIn("Can we move the meeting?", prompt)
        self.assertIn("I am free Friday.", prompt)
        self.assertIn("will review", prompt)

    def test_reply_prompt_rejects_empty_or_oversized_input(self):
        with self.assertRaises(ValueError):
            companion.build_reply_prompt("")
        with self.assertRaises(ValueError):
            companion.build_reply_prompt("x" * 6001)

    def test_reply_prompt_rejects_unknown_tone(self):
        with self.assertRaises(ValueError):
            companion.build_reply_prompt("Hello", "aggressive")


class MoodMusicTests(unittest.TestCase):
    def test_moods_map_to_curated_spotify_searches(self):
        self.assertIn("focus", companion.mood_search_query("focus"))
        self.assertIn("ambient", companion.mood_search_query("calm"))
        self.assertIn("cinematic", companion.mood_search_query("cinematic"))

    def test_unknown_mood_is_rejected(self):
        with self.assertRaises(ValueError):
            companion.mood_search_query("not-a-mood")


class AdminAuthenticationTests(unittest.TestCase):
    class Clock:
        value = 100.0
        def __call__(self):
            return self.value

        def advance(self, seconds):
            self.value += seconds

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.clock = self.Clock()
        self.auth = companion.AdminAuth(
            Path(self.temp.name) / "admin.json",
            clock=self.clock,
            iterations=10_000,
            session_seconds=30,
            max_attempts=5,
            lock_seconds=60,
            wall_clock=self.clock,
        )

    def tearDown(self):
        self.temp.cleanup()

    def test_password_setup_stores_hash_not_plain_text(self):
        password = "OwnerOnly-Local-Key-2026"
        self.auth.setup(password, password)
        stored = self.auth.path.read_text(encoding="utf-8")
        self.assertNotIn(password, stored)
        self.assertIn("digest", json.loads(stored))
        self.assertTrue(self.auth.is_unlocked())

    def test_password_rules_and_confirmation_are_enforced(self):
        with self.assertRaises(ValueError):
            self.auth.setup("short", "short")
        with self.assertRaises(ValueError):
            self.auth.setup("A-Strong-Password-2026", "different password")
        self.assertFalse(self.auth.is_configured())

    def test_wrong_password_lockout_and_successful_unlock(self):
        password = "OwnerOnly-Local-Key-2026"
        self.auth.setup(password, password)
        self.auth.lock()
        for _ in range(5):
            self.assertFalse(self.auth.authenticate("wrong-password"))
        self.assertFalse(self.auth.authenticate(password))
        self.clock.advance(61)
        self.assertTrue(self.auth.authenticate(password))
        self.assertTrue(self.auth.is_unlocked())

    def test_admin_session_expires_and_can_be_locked(self):
        password = "OwnerOnly-Local-Key-2026"
        self.auth.setup(password, password)
        self.assertTrue(self.auth.is_unlocked())
        self.clock.advance(31)
        self.assertFalse(self.auth.is_unlocked())
        self.assertTrue(self.auth.authenticate(password))
        self.auth.lock()
        self.assertFalse(self.auth.is_unlocked())


class AdminStatisticsTests(unittest.TestCase):
    def test_release_build_generates_and_bundles_statistics(self):
        project_root = Path(__file__).resolve().parents[1]
        build = (project_root / "build_release.bat").read_text(encoding="utf-8")
        workflow = (project_root / ".github" / "workflows" / "windows-ci.yml").read_text(encoding="utf-8")
        self.assertIn("jarvis_companion.write_build_stats()", build)
        self.assertIn('--add-data "admin_stats.json;."', build)
        self.assertIn("jarvis_companion.py", workflow)

    def test_code_lines_and_error_records_are_counted(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder) / "project"
            root.mkdir()
            (root / "sample.py").write_text(
                "# a comment\n\n def_placeholder = 1\nprint(def_placeholder)\n",
                encoding="utf-8",
            )
            (root / "build.bat").write_text("REM comment\necho built\n", encoding="utf-8")
            log = Path(folder) / "jarvis.log"
            log.write_text(
                "[2026-12-04T10:00:00+00:00] Build failed.\n"
                "Traceback (most recent call last):\n"
                "RuntimeError: failed\n"
                "[2026-12-04T10:01:00+00:00] Could not connect to local service.\n",
                encoding="utf-8",
            )
            stats = companion.collect_admin_stats(root, log)
            self.assertEqual(stats["source_files"], 2)
            self.assertEqual(stats["total_lines_of_code"], 3)
            self.assertEqual(stats["errors_found"], 2)
            self.assertEqual(len(stats["recent_errors"]), 2)

    def test_hidden_github_workflow_source_is_counted(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder) / "project"
            workflow = root / ".github" / "workflows" / "ci.yml"
            workflow.parent.mkdir(parents=True)
            workflow.write_text("name: CI\nsteps:\n  - run: echo ok\n", encoding="utf-8")
            stats = companion.collect_admin_stats(root, Path(folder) / "missing.log")
            self.assertEqual(stats["source_files"], 1)
            self.assertEqual(stats["total_lines_of_code"], 3)

    def test_build_manifest_supplies_stats_in_packaged_mode(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder) / "project"
            root.mkdir()
            (root / "a.py").write_text("pass\n", encoding="utf-8")
            manifest = companion.write_build_stats(root, Path(folder) / "admin_stats.json")
            (root / "a.py").write_text("pass\npass\n", encoding="utf-8")
            stats = companion.collect_admin_stats(root, Path(folder) / "missing.log", manifest)
            self.assertEqual(stats["total_lines_of_code"], 1)
            self.assertEqual(stats["stats_source"], "Build-time source manifest")


if __name__ == "__main__":
    unittest.main()
