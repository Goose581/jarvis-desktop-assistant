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


if __name__ == "__main__":
    unittest.main()
