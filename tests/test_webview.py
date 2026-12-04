"""Regression tests for the WebView2 desktop bridge."""
from __future__ import annotations

import re
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import jarvis_webview


class WebViewValidationTests(unittest.TestCase):
    def _bridge_stub(self):
        bridge = object.__new__(jarvis_webview.JarvisWebViewBridge)
        bridge._emit = Mock()
        return bridge

    def test_safe_text_trims_and_enforces_length(self):
        self.assertEqual(jarvis_webview._safe_text("  hello  ", 5, "Value"), "hello")
        with self.assertRaises(ValueError):
            jarvis_webview._safe_text("longer", 5, "Value")

    def test_only_known_themes_are_saved(self):
        bridge = self._bridge_stub()
        with patch.object(jarvis_webview.assistant, "save_settings") as save:
            result = jarvis_webview.JarvisWebViewBridge.set_theme(bridge, "midnight")
            self.assertTrue(result["ok"])
            self.assertEqual(save.call_args.kwargs, {"theme": "midnight"})
            invalid = jarvis_webview.JarvisWebViewBridge.set_theme(bridge, "unexpected")
            self.assertFalse(invalid["ok"])
            self.assertEqual(save.call_count, 1)

    def test_model_must_be_installed_before_changing_runtime(self):
        bridge = self._bridge_stub()
        with (
            patch.object(jarvis_webview.assistant, "get_installed_ollama_models", return_value=["gemma4:e2b"]),
            patch.object(jarvis_webview.assistant, "set_runtime_preferences") as set_preferences,
        ):
            result = jarvis_webview.JarvisWebViewBridge.set_model(bridge, "not-installed", 4096)
        self.assertFalse(result["ok"])
        set_preferences.assert_not_called()

    def test_timer_rejects_invalid_duration_without_reporting_success(self):
        bridge = self._bridge_stub()
        with (
            patch.object(jarvis_webview.assistant, "set_timer", return_value="Please choose a timer between 1 second and 7 days."),
            patch.object(jarvis_webview.assistant, "get_active_timer_count", return_value=0),
        ):
            result = jarvis_webview.JarvisWebViewBridge.set_timer(bridge, 0)
        self.assertFalse(result["ok"])
        self.assertIn("Please choose", result["error"])

    def test_spotify_now_playing_bridge_returns_track_metadata(self):
        bridge = self._bridge_stub()
        expected = {"available": True, "title": "Test track", "artist": "Test artist", "album": "Test album", "status": "PLAYING"}
        with patch("jarvis_spotify.get_spotify_now_playing", return_value=expected):
            result = jarvis_webview.JarvisWebViewBridge.get_spotify_now_playing(bridge)
        self.assertTrue(result["ok"])
        self.assertEqual(result["track"], expected)

    def test_speech_voice_enumeration_is_a_separate_action(self):
        bridge = self._bridge_stub()
        with patch.object(
            jarvis_webview.assistant,
            "list_speech_voices",
            return_value=[{"id": "voice-1", "name": "Test voice"}],
        ) as enumerate_voices:
            result = jarvis_webview.JarvisWebViewBridge.get_speech_voices(bridge)
        self.assertTrue(result["ok"])
        self.assertEqual(result["voices"], [{"id": "voice-1", "name": "Test voice"}])
        enumerate_voices.assert_called_once()

    def test_voice_toggle_requires_boolean(self):
        bridge = self._bridge_stub()
        result = jarvis_webview.JarvisWebViewBridge.set_voice_enabled(bridge, "yes")
        self.assertFalse(result["ok"])

    def test_cpu_reading_is_a_percentage_or_explicitly_unavailable(self):
        value = jarvis_webview.read_cpu_percent(sample_seconds=0.05)
        self.assertTrue(value == "Unavailable" or re.fullmatch(r"\d{1,3}%", value))

    def test_frontend_is_bundled_and_has_no_remote_cdn_dependencies(self):
        html_path = Path(__file__).resolve().parents[1] / "webui" / "index.html"
        self.assertTrue(html_path.is_file())
        html = html_path.read_text(encoding="utf-8").casefold()
        self.assertIn("backdrop-filter:blur", html)
        self.assertIn("#2563eb", html)
        self.assertIn("#00d8ff", html)
        self.assertNotIn("cdn.tailwindcss.com", html)
        self.assertNotIn("fonts.googleapis.com", html)
        self.assertNotIn("unpkg.com", html)

    def test_inline_script_uses_a_per_launch_csp_nonce(self):
        html_path = Path(__file__).resolve().parents[1] / "webui" / "index.html"
        html = html_path.read_text(encoding="utf-8")
        with patch.object(jarvis_webview.secrets, "token_urlsafe", return_value="test-nonce"):
            secured = jarvis_webview._apply_script_nonce(html)
        self.assertIn("script-src 'self' 'nonce-test-nonce';", secured)
        self.assertIn('<script nonce="test-nonce">', secured)
        self.assertNotIn("script-src 'self' 'unsafe-inline';", secured)

    def test_spotify_now_playing_panel_is_part_of_the_controls(self):
        html_path = Path(__file__).resolve().parents[1] / "webui" / "index.html"
        html = html_path.read_text(encoding="utf-8")
        self.assertIn('call("get_spotify_now_playing")', html)
        self.assertIn("NOW PLAYING", html)
        self.assertIn("refreshNowPlaying", html)

    def test_initial_state_loads_when_ollama_is_offline(self):
        bridge = self._bridge_stub()
        bridge.character_store = Mock()
        bridge.character_store.active_name.return_value = "J.A.R.V.I.S."
        bridge.character_store.list_profiles.return_value = []
        bridge.setup_store = Mock()
        bridge.setup_store.completed.return_value = True
        bridge.transcript = []
        bridge.admin_auth = Mock()
        bridge.admin_auth.is_configured.return_value = False
        bridge.admin_auth.is_unlocked.return_value = False
        reminders = Mock()
        reminders.list.return_value = []
        with (
            patch.object(jarvis_webview.assistant, "load_settings", return_value={}),
            patch.object(jarvis_webview.assistant, "check_ollama_status", return_value=(False, "Ollama is offline")),
            patch.object(jarvis_webview.workspace, "system_health", return_value={}),
            patch.object(jarvis_webview.workspace, "ReminderManager", return_value=reminders),
            patch.object(jarvis_webview.assistant, "list_timer_alarm_sounds", return_value=[]),
            patch.object(jarvis_webview.assistant, "list_speech_voices") as enumerate_voices,
            patch.object(jarvis_webview.assistant, "get_installed_ollama_models", side_effect=RuntimeError("Ollama offline")),
            patch.object(jarvis_webview.assistant, "get_app_version", return_value="1.9.0"),
            patch.object(jarvis_webview.assistant, "get_model_name", return_value="gemma4:e2b"),
            patch.object(jarvis_webview.assistant, "get_num_ctx", return_value=8192),
            patch.object(jarvis_webview.assistant, "get_active_timer_count", return_value=0),
            patch.object(jarvis_webview, "read_cpu_percent", return_value="Unavailable"),
        ):
            result = jarvis_webview.JarvisWebViewBridge.get_state(bridge)
        self.assertFalse(result["online"])
        self.assertEqual(result["models"], [])
        self.assertEqual(result["connection"], "Ollama is offline")
        enumerate_voices.assert_not_called()

    def test_workspace_catalogue_exposes_all_legacy_tools(self):
        bridge = self._bridge_stub()
        rows = jarvis_webview.JarvisWebViewBridge.get_workspace_catalogue(bridge)
        self.assertEqual(len(rows), len(jarvis_webview.workspace.FEATURE_CATALOG))
        filtered = jarvis_webview.JarvisWebViewBridge.get_workspace_catalogue(bridge, "timezone")
        self.assertTrue(filtered)

    def test_reminders_accept_phrases_without_prefix(self):
        bridge = self._bridge_stub()
        manager = Mock()
        manager.add.return_value = {"id": "rem-1", "title": "Check the build"}
        with patch.object(jarvis_webview.workspace, "ReminderManager", return_value=manager):
            result = jarvis_webview.JarvisWebViewBridge.create_reminder(bridge, "Check the build in 30 minutes")
        self.assertTrue(result["ok"])
        self.assertEqual(manager.add.call_args.args[0], "Check the build")

    def test_cursor_companion_close_resets_its_window_reference(self):
        bridge = self._bridge_stub()
        bridge.cursor_window = Mock()
        bridge._cursor_visible = True
        jarvis_webview.JarvisWebViewBridge._on_cursor_window_closed(bridge)
        self.assertIsNone(bridge.cursor_window)
        self.assertFalse(bridge._cursor_visible)

    def test_cursor_companion_can_hide_and_show_again(self):
        bridge = self._bridge_stub()
        bridge.cursor_window = Mock()
        bridge.cursor_on_top = True
        bridge._cursor_visible = True
        hidden = jarvis_webview.JarvisWebViewBridge.toggle_cursor_companion(bridge)
        self.assertFalse(hidden["visible"])
        shown = jarvis_webview.JarvisWebViewBridge.toggle_cursor_companion(bridge)
        self.assertTrue(shown["visible"])
        bridge.cursor_window.hide.assert_called_once()
        bridge.cursor_window.show.assert_called_once()

    def test_visual_region_requires_a_current_capture(self):
        bridge = self._bridge_stub()
        bridge._visual_capture_bytes = None
        bridge._visual_capture_size = None
        result = jarvis_webview.JarvisWebViewBridge.process_visual_region(bridge, 0, 0, 100, 100, "Explain")
        self.assertFalse(result["ok"])
        self.assertIn("Capture the screen again", result["error"])

    def test_cursor_companion_can_show_the_main_window(self):
        bridge = self._bridge_stub()
        bridge.window = Mock()
        result = jarvis_webview.JarvisWebViewBridge.show_main_window(bridge)
        self.assertTrue(result["ok"])
        bridge.window.show.assert_called_once()
        bridge.window.restore.assert_called_once()

    def test_pinned_state_is_passed_to_memory_vault_creation(self):
        bridge = self._bridge_stub()
        vault = Mock()
        vault.add.return_value = {"id": "memory-1", "content": "A saved fact", "pinned": True}
        with (
            patch.object(jarvis_webview.assistant, "user_data_dir", return_value=Path(".")),
            patch.object(jarvis_webview.memory_store, "MemoryVault", return_value=vault),
        ):
            result = jarvis_webview.JarvisWebViewBridge.add_memory(bridge, "A saved fact", "General", True)
        self.assertTrue(result["ok"])
        self.assertEqual(vault.add.call_args.args, ("A saved fact", "General", True))


if __name__ == "__main__":
    unittest.main()

[executed on device: Goose2 (c8eb1b83-2d69-4daa-9335-2e6b52a1ed1d)]