from __future__ import annotations

import queue
import re
import tempfile
import unittest
import wave
from pathlib import Path
from unittest.mock import Mock, patch

import JARVIS as jarvis
import JARVIS_GUI as jarvis_gui
import launcher as jarvis_launcher
from JARVIS_GUI import JarvisApp

PROJECT_ROOT = Path(__file__).resolve().parents[1]


class UpdaterApprovalMigrationTests(unittest.TestCase):
    def test_legacy_auto_install_setting_is_migrated_to_prompt_and_persisted(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            config_path = root / "update_config.json"
            config_path.write_text(
                '{"github_repo":"Goose581/jarvis-desktop-assistant","auto_install":true}',
                encoding="utf-8",
            )
            config = jarvis_launcher.load_config(root)
            self.assertFalse(config["auto_install"])
            self.assertTrue(config["approval_prompt_migrated"])
            saved = __import__("json").loads(config_path.read_text(encoding="utf-8"))
            self.assertFalse(saved["auto_install"])
            self.assertTrue(saved["approval_prompt_migrated"])
            self.assertFalse(jarvis_launcher.auto_install_enabled(config))

    def test_migration_runs_once_and_preserves_later_user_choice(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            config_path = root / "update_config.json"
            config_path.write_text(
                '{"github_repo":"Goose581/jarvis-desktop-assistant",'
                '"auto_install":true,"approval_prompt_migrated":true}',
                encoding="utf-8",
            )
            config = jarvis_launcher.load_config(root)
            self.assertTrue(config["auto_install"])
            self.assertTrue(jarvis_launcher.auto_install_enabled(config))


    def test_migration_write_failure_disables_auto_install_in_memory(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            config_path = root / "update_config.json"
            config_path.write_text(
                '{"github_repo":"Goose581/jarvis-desktop-assistant","auto_install":true}',
                encoding="utf-8",
            )
            with patch("launcher.os.replace", side_effect=OSError("read-only")):
                config = jarvis_launcher.load_config(root)
            self.assertFalse(config["auto_install"])
            self.assertTrue(config["approval_prompt_migrated"])
            self.assertFalse(jarvis_launcher.auto_install_enabled(config))


class ReleaseMetadataTests(unittest.TestCase):
    def test_release_versions_stay_in_sync(self):
        version = jarvis.APP_VERSION
        files_and_patterns = {
            "build_release.bat": rf'^set "APP_VERSION={re.escape(version)}"$',
            "launcher.py": rf'^USER_AGENT = "JARVIS-Windows-Updater/{re.escape(version)}"$',
            "installer.iss": rf'^  #define MyAppVersion "{re.escape(version)}"$',
            "README.md": rf"tag and title to `v{re.escape(version)}`",
            "CHANGELOG.md": rf"^## v{re.escape(version)} — ",
        }
        for filename, pattern in files_and_patterns.items():
            with self.subTest(filename=filename):
                contents = (PROJECT_ROOT / filename).read_text(encoding="utf-8")
                self.assertIsNotNone(re.search(pattern, contents, flags=re.MULTILINE), f"{filename} does not match the version {version}")

    def test_build_script_uses_the_python_launcher_when_python_is_not_on_path(self):
        build_script = (PROJECT_ROOT / "build_release.bat").read_text(encoding="utf-8")
        self.assertIn("EnableDelayedExpansion", build_script)
        self.assertIn('python -c "import sys"', build_script)
        self.assertIn('py -3 -c "import sys; print(sys.executable)"', build_script)
        self.assertIn('"!PYTHON_BOOTSTRAP!" -m venv .venv', build_script)
        self.assertIn('"%LOCALAPPDATA%\\Programs\\Inno Setup 6\\ISCC.exe"', build_script)

    def test_installer_uses_current_x64_compatible_architecture_identifiers(self):
        installer = (PROJECT_ROOT / "installer.iss").read_text(encoding="utf-8")
        self.assertIn("ArchitecturesAllowed=x64compatible", installer)
        self.assertIn("ArchitecturesInstallIn64BitMode=x64compatible", installer)
        self.assertNotIn("ArchitecturesInstallIn64BitMode=x64\n", installer)

    def test_windows_ci_workflow_runs_on_windows_and_executes_tests(self):
        workflow = (PROJECT_ROOT / ".github" / "workflows" / "windows-ci.yml").read_text(encoding="utf-8")
        self.assertIn("runs-on: windows-latest", workflow)
        self.assertIn("actions/checkout@v7", workflow)
        self.assertIn("actions/setup-python@v7", workflow)
        self.assertIn("python -m unittest discover -s tests -v", workflow)

    def test_v170_icon_is_generated_and_used_by_app_and_installer(self):
        build = (PROJECT_ROOT / "build_release.bat").read_text(encoding="utf-8")
        installer = (PROJECT_ROOT / "installer.iss").read_text(encoding="utf-8")
        gui = (PROJECT_ROOT / "JARVIS_GUI.py").read_text(encoding="utf-8")
        self.assertIn("generate_icon.py", build)
        self.assertIn("--icon assets\\jarvis.ico", build)
        self.assertIn("SetupIconFile=assets\\jarvis.ico", installer)
        self.assertIn("iconbitmap", gui)

    def test_update_config_contains_repository_owner_and_name(self):
        import json

        config = json.loads((PROJECT_ROOT / "update_config.json").read_text(encoding="utf-8"))
        self.assertRegex(config.get("github_repo", ""), r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")


class ComposerDraftTests(unittest.TestCase):
    def test_draft_round_trips_unicode_and_newlines(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "chat_draft.json"
            expected = "Please summarise this project\\nKeep the headings and emojis ✓"
            self.assertTrue(jarvis_gui._store_composer_draft(path, expected))
            self.assertEqual(jarvis_gui._load_composer_draft(path), expected)

    def test_empty_draft_removes_saved_file(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "chat_draft.json"
            self.assertTrue(jarvis_gui._store_composer_draft(path, "unsent text"))
            self.assertTrue(path.exists())
            self.assertTrue(jarvis_gui._store_composer_draft(path, "  \n"))
            self.assertFalse(path.exists())
            self.assertEqual(jarvis_gui._load_composer_draft(path), "")

    def test_draft_is_bounded_to_assistant_input_limit(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "chat_draft.json"
            long_text = "x" * (jarvis.MAX_INPUT_LENGTH + 100)
            self.assertTrue(jarvis_gui._store_composer_draft(path, long_text))
            self.assertEqual(len(jarvis_gui._load_composer_draft(path)), jarvis.MAX_INPUT_LENGTH)

    def test_corrupt_or_oversized_draft_is_ignored(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "chat_draft.json"
            path.write_text("{not valid json", encoding="utf-8")
            self.assertEqual(jarvis_gui._load_composer_draft(path), "")
            path.write_text('{"draft":"' + ("x" * 30000) + '"}', encoding="utf-8")
            self.assertEqual(jarvis_gui._load_composer_draft(path), "")

    def test_composer_draft_is_debounced_restored_and_cleared_after_send(self):
        source = (PROJECT_ROOT / "JARVIS_GUI.py").read_text(encoding="utf-8")
        self.assertIn("self.root.after(650, self._save_composer_draft)", source)
        self.assertIn("self._restore_composer_draft()", source)
        self.assertIn('draft.count("\\n")', source)
        self.assertIn("Draft saved locally · not sent", source)
        self.assertIn('self._composer_draft_path(), "", max_length=assistant.MAX_INPUT_LENGTH', source)
        self.assertIn("self._save_composer_draft()", source)


class SystemTelemetryTests(unittest.TestCase):
    def test_telemetry_returns_explicit_fields_without_inventing_values(self):
        values = jarvis_gui._read_windows_system_telemetry()
        self.assertEqual(set(values), {"cpu", "memory", "disk"})
        self.assertTrue(all(isinstance(value, str) and value for value in values.values()))

    def test_active_timer_count_reports_current_scheduler_state(self):
        import threading

        with jarvis._timer_lock:
            original = set(jarvis._active_timers)
            jarvis._active_timers.clear()
        timer = threading.Timer(60, lambda: None)
        try:
            self.assertEqual(jarvis.get_active_timer_count(), 0)
            with jarvis._timer_lock:
                jarvis._active_timers.add(timer)
            self.assertEqual(jarvis.get_active_timer_count(), 0)
            timer.start()
            self.assertEqual(jarvis.get_active_timer_count(), 1)
        finally:
            timer.cancel()
            if timer.is_alive():
                timer.join(timeout=1)
            with jarvis._timer_lock:
                jarvis._active_timers.discard(timer)
                jarvis._active_timers.update(original)

    def test_command_centre_displays_live_telemetry_and_unavailable_fallback(self):
        source = (PROJECT_ROOT / "JARVIS_GUI.py").read_text(encoding="utf-8")
        self.assertIn('self.snapshot_cpu_value = self._snapshot_line(telemetry_body, "CPU USAGE"', source)
        self.assertIn('self.snapshot_memory_value = self._snapshot_line(telemetry_body, "MEMORY"', source)
        self.assertIn('self.snapshot_disk_value = self._snapshot_line(telemetry_body, "SYSTEM DRIVE"', source)
        self.assertIn('"cpu": "Unavailable"', source)
        self.assertIn('values.get("memory", "Unavailable")', source)
        self.assertIn('values.get("disk", "Unavailable")', source)
        self.assertIn('self.root.after(5000, self._refresh_system_telemetry)', source)
        self.assertIn("GlobalMemoryStatusEx", source)
        self.assertIn("GetSystemTimes", source)
        self.assertIn("shutil.disk_usage", source)
        self.assertIn('self.snapshot_updated_value = self._snapshot_line(telemetry_body, "UPDATED"', source)
        self.assertIn('self.telemetry_refresh_button = tk.Button(', source)
        self.assertIn('self._quick_chip(quick, "∑  Calculator"', source)
        self.assertIn('self._quick_chip(quick, "♫  Spotify"', source)
        self.assertIn("_refresh_system_telemetry(schedule_next=False)", source)
        self.assertIn("if self._telemetry_refreshing:", source)
        self.assertIn("self.system_telemetry_updated_at", source)
        self.assertIn('self.snapshot_ollama_value = self._snapshot_line(telemetry_body, "OLLAMA"', source)


class GuiShutdownTests(unittest.TestCase):
    class FakeRoot:
        def __init__(self, geometry_error: Exception | None = None):
            self.geometry_error = geometry_error
            self.unbound = False
            self.destroyed = False

        def geometry(self):
            if self.geometry_error:
                raise self.geometry_error
            return "1180x790+0+0"

        def unbind_all(self, _sequence):
            self.unbound = True

        def destroy(self):
            self.destroyed = True

    def _new_app(self, root):
        app = JarvisApp.__new__(JarvisApp)
        app.root = root
        app.closing = False
        return app

    def test_close_still_destroys_window_when_settings_save_fails(self):
        root = self.FakeRoot()
        app = self._new_app(root)
        callback_before = jarvis.ui_message_callback
        try:
            with patch("JARVIS_GUI.assistant.save_settings", side_effect=RuntimeError("simulated settings failure")), \
                 patch("JARVIS_GUI.assistant.log_error") as log_error:
                app.close()
                self.assertTrue(app.closing)
                self.assertTrue(root.unbound)
                self.assertTrue(root.destroyed)
                log_error.assert_called_once()
        finally:
            jarvis.ui_message_callback = callback_before

    def test_close_still_destroys_window_when_geometry_lookup_fails(self):
        root = self.FakeRoot(geometry_error=RuntimeError("simulated Tk geometry failure"))
        app = self._new_app(root)
        callback_before = jarvis.ui_message_callback
        try:
            with patch("JARVIS_GUI.assistant.log_error") as log_error:
                app.close()
                self.assertTrue(app.closing)
                self.assertTrue(root.unbound)
                self.assertTrue(root.destroyed)
                log_error.assert_called_once()
        finally:
            jarvis.ui_message_callback = callback_before

    def test_close_stops_timer_audio_and_cancels_active_countdowns(self):
        root = self.FakeRoot()
        app = self._new_app(root)
        callback_before = jarvis.ui_message_callback
        try:
            with patch("JARVIS_GUI.assistant.cancel_timers") as cancel_timers, \
                 patch("JARVIS_GUI.assistant.stop_timer_sound") as stop_sound:
                app.close()
                cancel_timers.assert_called_once_with()
                stop_sound.assert_called_once_with()
                self.assertTrue(root.destroyed)
        finally:
            jarvis.ui_message_callback = callback_before

    def test_close_is_idempotent(self):
        root = self.FakeRoot()
        app = self._new_app(root)
        app.closing = True
        with patch("JARVIS_GUI.assistant.save_settings") as save_settings:
            app.close()
            save_settings.assert_not_called()
            self.assertFalse(root.destroyed)


class GuiVisualDesignTests(unittest.TestCase):
    def test_blue_turquoise_theme_palette_is_defined(self):
        import JARVIS_GUI as gui

        self.assertEqual(gui.BG, "#071426")
        self.assertEqual(gui.ACCENT, "#38E0D0")
        self.assertEqual(gui.BLUE, "#398BFF")
        self.assertEqual(gui.SIDEBAR, "#091B31")

    def test_command_centre_dashboard_sections_are_present(self):
        source = (PROJECT_ROOT / "JARVIS_GUI.py").read_text(encoding="utf-8")
        for marker in (
            "Command Centre", "J.A.R.V.I.S.", "LOCAL INFERENCE",
            "CONVERSATION", "SYSTEM TELEMETRY", "Workspace",
        ):
            with self.subTest(marker=marker):
                self.assertIn(marker, source)

    def test_quick_launch_is_consolidated_into_the_right_rail(self):
        source = (PROJECT_ROOT / "JARVIS_GUI.py").read_text(encoding="utf-8")
        self.assertIn('self._quick_chip(quick, "◷  Time"', source)
        self.assertIn('self._quick_chip(quick, "♫  Spotify", self.open_spotify_controls)', source)
        self.assertIn("self.open_spotify_controls", source)
        self.assertNotIn('self._section_label(sidebar, "QUICK LAUNCH"', source)

    def test_system_snapshot_exposes_live_model_context_and_ollama_state(self):
        source = (PROJECT_ROOT / "JARVIS_GUI.py").read_text(encoding="utf-8")
        self.assertIn('self.snapshot_model_value = tk.Label(', source)
        self.assertIn('text=f"{assistant.get_num_ctx():,} context tokens"', source)
        self.assertIn('self.snapshot_ollama_value = self._snapshot_line(telemetry_body, "OLLAMA"', source)
        self.assertIn('self.snapshot_cpu_value = self._snapshot_line(telemetry_body, "CPU USAGE"', source)
        self.assertIn('self.snapshot_voice_value = tk.Label(', source)
        self.assertIn('"Connected · model ready" if ok', source)
        self.assertIn('self.snapshot_model_value.configure(text=chosen)', source)
        self.assertIn('_read_windows_system_telemetry()', source)
        self.assertIn('assistant.get_active_timer_count()', source)

    def test_ollama_worker_retries_transient_offline_state_three_times(self):
        app = JarvisApp.__new__(JarvisApp)
        app.events = queue.Queue()
        app.closing = False
        with patch.object(jarvis, "check_ollama_status", side_effect=[
            (False, "Ollama offline · connection refused"),
            (False, "Ollama offline · connection refused"),
            (True, "Ollama online · gemma4:e2b ready"),
        ]) as check_status, patch("JARVIS_GUI.threading.Event") as event_factory:
            event_factory.return_value.wait = Mock()
            app._connection_check_worker()
        self.assertEqual(check_status.call_count, 3)
        self.assertEqual(app.events.get_nowait(), ("connection_retry", 2))
        self.assertEqual(app.events.get_nowait(), ("connection_retry", 3))
        self.assertEqual(app.events.get_nowait(), ("status", (True, "Ollama online · gemma4:e2b ready")))

    def test_ollama_worker_does_not_retry_missing_model(self):
        app = JarvisApp.__new__(JarvisApp)
        app.events = queue.Queue()
        app.closing = False
        missing_model = (False, "Ollama online · gemma4:e2b missing · installed: llama3.2:1b")
        with patch.object(jarvis, "check_ollama_status", return_value=missing_model) as check_status:
            app._connection_check_worker()
        check_status.assert_called_once_with()
        self.assertEqual(app.events.get_nowait(), ("status", missing_model))

    def test_ollama_startup_retries_only_transient_offline_states(self):
        source = (PROJECT_ROOT / "JARVIS_GUI.py").read_text(encoding="utf-8")
        worker_start = source.index("def _connection_check_worker")
        worker = source[worker_start:source.index("\n    def ", worker_start + 5)]
        self.assertIn("for attempt in range(3)", worker)
        self.assertIn('"Ollama offline" not in status[1]', worker)
        self.assertIn('("connection_retry", attempt + 2)', worker)
        self.assertIn('text=f"Retrying Ollama connection ({payload}/3)…"', source)

    def test_dashboard_collapses_quick_rail_on_narrow_windows(self):
        source = (PROJECT_ROOT / "JARVIS_GUI.py").read_text(encoding="utf-8")
        self.assertIn("def _adapt_layout", source)
        self.assertIn("width < 1120", source)
        self.assertIn("self.telemetry_panel.grid_remove()", source)
        self.assertIn("self.hero_panel.grid_remove()", source)
        self.assertIn("self.quick_actions_panel.pack_forget()", source)
        self.assertIn("self.composer.pack_forget()", source)

    def test_compact_chat_toolbar_moves_secondary_actions_into_more_menu(self):
        source = (PROJECT_ROOT / "JARVIS_GUI.py").read_text(encoding="utf-8")
        self.assertIn('self.chat_tools_more_button = tk.Menubutton(', source)
        self.assertIn('self.chat_tools_menu.add_command(label="Diagnostics"', source)
        self.assertIn('self.chat_tools_menu.add_command(label="Retry last request"', source)
        self.assertIn('self.chat_tools_menu.add_command(label="Conversation history"', source)
        self.assertIn('self.chat_tools_more_button.pack(side="left"', source)
        self.assertIn('self.chat_tools_more_button.pack_forget()', source)
        self.assertIn('self.compact_chat_buttons', source)

    def test_toolbar_button_factory_exists_before_chat_layout_builds(self):
        source = (PROJECT_ROOT / "JARVIS_GUI.py").read_text(encoding="utf-8")
        self.assertIn("def _toolbar_button(", source)
        self.assertIn('self._toolbar_button(toolbar, "Export"', source)
        self.assertIn('self._toolbar_button(toolbar, "New"', source)

    def test_command_centre_uses_rounded_surfaces_and_blue_cyan_gradient_accents(self):
        source = (PROJECT_ROOT / "JARVIS_GUI.py").read_text(encoding="utf-8")
        self.assertIn("def _add_rounded_surface(", source)
        self.assertIn("def _refresh_rounded_surfaces(", source)
        self.assertIn("(self.chat_card, 16)", source)
        self.assertIn("self.header_gradient = tk.Canvas(", source)
        self.assertIn("self.hero_gradient = tk.Canvas(", source)
        self.assertIn("self.ambient_canvas = tk.Canvas(", source)
        self.assertIn("def _paint_ambient_background(", source)
        self.assertIn("0.08, height * 0.04", source)
        self.assertIn('first, middle, last = "#2563EB", "#00D8FF", "#38BDF8"', source)
        self.assertIn("self.composer_gradient = tk.Canvas(", source)
        self.assertIn('tags=("jarvis-gradient",)', source)
        self.assertIn("self._add_rounded_surface(content, 14)", source)

    def test_workspace_cards_reflow_for_narrow_windows(self):
        source = (PROJECT_ROOT / "JARVIS_GUI.py").read_text(encoding="utf-8")
        workspace_source = source[source.index("def open_workspace"):source.index("def _workspace_search_placeholder")]
        self.assertIn("columns = 1 if available_width < 820 else 2", workspace_source)
        self.assertIn("wraplength=card_wrap", workspace_source)
        self.assertIn("canvas.bind(\"<Configure>\", resize_workspace)", workspace_source)

    def test_focus_mode_expands_chat_and_hides_dashboard_panels(self):
        source = (PROJECT_ROOT / "JARVIS_GUI.py").read_text(encoding="utf-8")
        self.assertIn('command=self.toggle_focus_mode', source)
        self.assertIn('self.root.bind("<Control-Shift-f>", lambda _event: self.toggle_focus_mode())', source)
        self.assertIn('self.hero_panel.grid_remove()', source)
        self.assertIn("compact_toolbar = width < 1180", source)
        self.assertIn("if getattr(self, \"focus_mode\", False):", source)
        self.assertIn("self.quick_actions_panel.pack_forget()", source)
        self.assertIn("for button in self.compact_chat_buttons", source)
        self.assertIn("self.chat_tools_more_button.pack(side=\"left\"", source)
        self.assertIn('text="Exit focus" if self.focus_mode else "Focus mode"', source)

    def test_focus_mode_toggle_updates_state_and_layout(self):
        app = JarvisApp.__new__(JarvisApp)
        app.focus_mode = False
        app.focus_button = Mock()
        app._adapt_layout = Mock()
        app.toggle_focus_mode()
        self.assertTrue(app.focus_mode)
        app.focus_button.configure.assert_called_with(text="Exit focus", fg=jarvis_gui.ACCENT)
        app._adapt_layout.assert_called_once_with()
        app.toggle_focus_mode()
        self.assertFalse(app.focus_mode)
        self.assertEqual(app.focus_button.configure.call_args.kwargs["text"], "Focus mode")
        self.assertEqual(app._adapt_layout.call_count, 2)

    def test_windows_dpi_awareness_is_requested_before_tk_root_creation(self):
        source = (PROJECT_ROOT / "JARVIS_GUI.py").read_text(encoding="utf-8")
        self.assertIn("def _enable_windows_dpi_awareness", source)
        main = source[source.index("def main() -> None:"):]
        self.assertLess(main.index("_enable_windows_dpi_awareness()"), main.index("root = tk.Tk()"))

    def test_chat_messages_use_distinct_user_and_assistant_identity_styles(self):
        source = (PROJECT_ROOT / "JARVIS_GUI.py").read_text(encoding="utf-8")
        self.assertIn('heading = "YOU"', source)
        self.assertIn('heading = "J.A.R.V.I.S.  /  LOCAL INTELLIGENCE"', source)
        self.assertIn('"#0B2032"', source)
        self.assertIn('"#091D2D"', source)

    def test_window_default_is_large_enough_for_dashboard(self):
        gui_source = (PROJECT_ROOT / "JARVIS_GUI.py").read_text(encoding="utf-8")
        assistant_source = (PROJECT_ROOT / "JARVIS.py").read_text(encoding="utf-8")
        self.assertIn('settings.get("window_geometry", "1360x860")', gui_source)
        self.assertIn('"window_geometry": "1360x860"', assistant_source)
        self.assertIn("self.root.minsize(1024, 640)", gui_source)
        self.assertIn('font=("Segoe UI", 12, "bold")', gui_source)


    def test_reference_layout_has_left_navigation_central_chat_and_right_telemetry(self):
        source = (PROJECT_ROOT / "JARVIS_GUI.py").read_text(encoding="utf-8")
        self.assertIn("self.left_sidebar.grid(row=0, column=0", source)
        self.assertIn("self.center_shell.grid(row=0, column=1", source)
        self.assertIn("self.telemetry_panel.grid(row=0, column=2", source)
        self.assertIn("def _show_view", source)
        self.assertIn("def toggle_telemetry_panel", source)

    def test_all_new_command_interface_colours_participate_in_theme_switching(self):
        source = (PROJECT_ROOT / "JARVIS_GUI.py").read_text(encoding="utf-8")
        start = source.index("    def _build_layout")
        end = source.index("    @staticmethod\n    def _topnav_button", start)
        interface_source = source[start:end]
        colours = {value.lower() for value in re.findall(r"#[0-9A-Fa-f]{6}", interface_source)}
        mapped = {value.lower() for value in jarvis_gui._BASE_COLOR_TO_ROLE}
        self.assertFalse(colours - mapped, f"Unmapped interface colours: {sorted(colours - mapped)}")

    def test_telemetry_avoids_fictional_hardware_and_network_claims(self):
        source = (PROJECT_ROOT / "JARVIS_GUI.py").read_text(encoding="utf-8")
        for fictional_value in ("12 ms LATENCY", "Satellite Uplink", "42.8 GB", "36.2°C", "128 tensor cores"):
            with self.subTest(fictional_value=fictional_value):
                self.assertNotIn(fictional_value, source)
        self.assertIn("_read_windows_system_telemetry()", source)
        self.assertIn("assistant.get_active_timer_count()", source)



class GuiThemeTests(unittest.TestCase):
    def test_six_named_palettes_are_available(self):
        import JARVIS_GUI as gui

        self.assertEqual(set(gui.THEMES), set(jarvis.SUPPORTED_THEMES))
        self.assertEqual(len(gui.THEME_NAMES), 6)
        self.assertEqual(len(set(gui.THEME_NAMES.values())), 6)

    def test_all_palettes_define_the_same_semantic_roles(self):
        import JARVIS_GUI as gui

        roles = set(gui.THEMES["midnight"])
        self.assertGreaterEqual(len(roles), 50)
        for name, palette in gui.THEMES.items():
            with self.subTest(theme=name):
                self.assertEqual(set(palette), roles)
                for colour in palette.values():
                    self.assertRegex(colour, r"^#[0-9A-Fa-f]{6}$")
                self.assertEqual(len(set(palette.values())), len(palette), "Palette colours must be unique so semantic recolouring stays stable")

    def test_original_gui_literals_are_all_theme_mapped(self):
        import JARVIS_GUI as gui

        source = (PROJECT_ROOT / "JARVIS_GUI.py").read_text(encoding="utf-8")
        colours = {value.lower() for value in re.findall(r"#[0-9A-Fa-f]{6}", source)}
        known = {value.lower() for value in gui._BASE_COLOR_TO_ROLE}
        self.assertTrue(colours.intersection(known))
        self.assertTrue({"#071426", "#0d233a", "#38e0d0", "#eaf7ff"}.issubset(known))

    def test_theme_selector_is_inside_assistant_settings(self):
        source = (PROJECT_ROOT / "JARVIS_GUI.py").read_text(encoding="utf-8")
        self.assertIn('text="Appearance theme"', source)
        self.assertIn('theme_combo.bind("<<ComboboxSelected>>", preview_theme)', source)
        self.assertIn("assistant.save_settings(", source)
        self.assertIn("theme=self.theme_name", source)

    def test_theme_preview_cancel_restores_previous_theme(self):
        source = (PROJECT_ROOT / "JARVIS_GUI.py").read_text(encoding="utf-8")
        self.assertIn("original_theme = self.theme_name", source)
        self.assertIn("self.apply_theme(original_theme)", source)

    def test_theme_applies_to_workspace_and_new_chat_messages(self):
        source = (PROJECT_ROOT / "JARVIS_GUI.py").read_text(encoding="utf-8")
        self.assertIn('self._apply_theme_tree(window, THEMES[self.theme_name])', source)
        self.assertIn('self._apply_theme_tree(row, THEMES[self.theme_name])', source)
        self.assertIn('self._apply_theme_tree(cards_frame, THEMES[self.theme_name])', source)

    def test_theme_tree_recolours_nested_fake_widgets_and_remembers_roles(self):
        import JARVIS_GUI as gui

        class FakeWidget:
            def __init__(self, **options):
                self.options = options
                self.children = []
            def winfo_children(self):
                return self.children
            def keys(self):
                return tuple(self.options)
            def cget(self, key):
                return self.options[key]
            def configure(self, **changes):
                self.options.update(changes)

        child = FakeWidget(background="#0D223B", foreground="#EAF7FF")
        root = FakeWidget(background="#071426", foreground="#38E0D0")
        root.children.append(child)
        app = JarvisApp.__new__(JarvisApp)
        app._apply_theme_tree(root, gui.THEMES["midnight"])
        app._apply_theme_tree(root, gui.THEMES["violet"])
        self.assertEqual(root.options["background"], gui.THEMES["violet"]["BG"])
        self.assertEqual(root.options["foreground"], gui.THEMES["violet"]["ACCENT"])
        self.assertEqual(child.options["background"], gui.THEMES["violet"]["PANEL"])
        self.assertEqual(child.options["foreground"], gui.THEMES["violet"]["TEXT"])
        app._apply_theme_tree(root, gui.THEMES["arctic"])
        self.assertEqual(root.options["background"], gui.THEMES["arctic"]["BG"])
        self.assertEqual(child.options["foreground"], gui.THEMES["arctic"]["TEXT"])



class TimerSoundGuiTests(unittest.TestCase):
    def test_settings_include_timer_sound_toggle_and_test_button(self):
        source = (PROJECT_ROOT / "JARVIS_GUI.py").read_text(encoding="utf-8")
        self.assertIn('text="Play a custom 10-second alarm when a timer finishes"', source)
        self.assertIn('text="Test 10-second alarm"', source)
        self.assertIn('text="Stop sound"', source)
        self.assertIn('command=assistant.stop_timer_sound', source)
        self.assertIn('timer_sound_enabled=timer_sound_var.get()', source)
        self.assertIn("assistant.test_timer_alarm_sound()", source)

    def test_build_bundles_the_custom_ten_second_alarm_asset(self):
        build = (PROJECT_ROOT / "build_release.bat").read_text(encoding="utf-8")
        asset = PROJECT_ROOT / "assets" / "jarvis_timer_alarm.wav"
        self.assertTrue(asset.is_file())
        self.assertIn('--add-data "assets\\jarvis_timer_alarm.wav;assets"', build)
        self.assertIn("--hidden-import winsound", build)


class MemoryVaultBuildIntegrationTests(unittest.TestCase):
    def test_memory_vault_module_is_compiled_in_release_and_ci(self):
        build = (PROJECT_ROOT / "build_release.bat").read_text(encoding="utf-8")
        workflow = (PROJECT_ROOT / ".github" / "workflows" / "windows-ci.yml").read_text(encoding="utf-8")
        gui = (PROJECT_ROOT / "JARVIS_GUI.py").read_text(encoding="utf-8")
        self.assertIn("jarvis_memory.py", build)
        self.assertIn("jarvis_memory.py", workflow)
        self.assertIn("import jarvis_memory as memory_store", gui)
        self.assertIn("def open_memory_vault", gui)
        self.assertIn("User-approved Memory Vault notes stored locally", (PROJECT_ROOT / "jarvis_memory.py").read_text(encoding="utf-8"))


class AllInOneInstallerTests(unittest.TestCase):
    def test_build_downloads_and_signature_checks_ollama_before_packaging(self):
        build = (PROJECT_ROOT / "build_release.bat").read_text(encoding="utf-8")
        script = (PROJECT_ROOT / "download_ollama.ps1").read_text(encoding="utf-8")
        self.assertIn("download_ollama.ps1", build)
        self.assertIn("https://ollama.com/download/OllamaSetup.exe", script)
        self.assertIn("Get-AuthenticodeSignature", script)
        self.assertIn("Ollama Inc", script)

    def test_inno_installer_embeds_ollama_setup(self):
        installer = (PROJECT_ROOT / "installer.iss").read_text(encoding="utf-8")
        self.assertIn('Source: "vendor\\OllamaSetup.exe"', installer)
        self.assertIn('DestDir: "{tmp}"', installer)

    def test_inno_installer_silently_installs_runtime_when_missing(self):
        installer = (PROJECT_ROOT / "installer.iss").read_text(encoding="utf-8")
        self.assertIn('/VERYSILENT /NORESTART /SUPPRESSMSGBOXES', installer)
        self.assertIn('Check: not IsOllamaInstalled', installer)
        self.assertIn('function IsOllamaInstalled(): Boolean;', installer)

    def test_existing_standard_ollama_installation_is_detected(self):
        installer = (PROJECT_ROOT / "installer.iss").read_text(encoding="utf-8")
        self.assertIn("{localappdata}\\Programs\\Ollama\\ollama.exe", installer)
        self.assertIn("where.exe", installer)

    def test_ollama_models_are_downloaded_in_app_not_embedded_in_setup(self):
        readme = (PROJECT_ROOT / "README.md").read_text(encoding="utf-8")
        self.assertIn("does not embed multi-gigabyte model weights", readme)
        self.assertIn("downloaded in the app", readme)

    def test_ai_model_manager_is_exposed_from_sidebar_and_settings(self):
        source = (PROJECT_ROOT / "JARVIS_GUI.py").read_text(encoding="utf-8")
        self.assertIn('text="Manage Models"', source)
        self.assertIn('def open_model_manager', source)
        self.assertIn('text="Manage / download models…"', source)

    def test_model_manager_supports_pull_select_and_delete(self):
        source = (PROJECT_ROOT / "JARVIS_GUI.py").read_text(encoding="utf-8")
        for marker in ("model_manager.pull_model(", "assistant.set_model_name(tag)", "model_manager.delete_model(tag)"):
            with self.subTest(marker=marker):
                self.assertIn(marker, source)

    def test_model_manager_download_progress_is_streamed(self):
        source = (PROJECT_ROOT / "jarvis_model_manager.py").read_text(encoding="utf-8")
        self.assertIn('host + "/api/pull"', source)
        self.assertIn('"completed": completed_value', source)
        self.assertIn('"total": total_value', source)

    def test_model_manager_delete_uses_ollama_delete_endpoint(self):
        source = (PROJECT_ROOT / "jarvis_model_manager.py").read_text(encoding="utf-8")
        self.assertIn('host + "/api/delete"', source)
        self.assertIn('method="DELETE"', source)

    def test_new_model_manager_module_is_compiled_and_in_ci(self):
        build = (PROJECT_ROOT / "build_release.bat").read_text(encoding="utf-8")
        workflow = (PROJECT_ROOT / ".github" / "workflows" / "windows-ci.yml").read_text(encoding="utf-8")
        self.assertIn("jarvis_model_manager.py", build)
        self.assertIn("jarvis_model_manager.py", workflow)



if __name__ == "__main__":
    unittest.main()


class SpotifyGuiTests(unittest.TestCase):
    def test_sidebar_exposes_spotify_controls(self):
        source = (PROJECT_ROOT / "JARVIS_GUI.py").read_text(encoding="utf-8")
        self.assertIn('"♫  Spotify", self.open_spotify_controls', source)
        self.assertIn("self.open_spotify_controls", source)

    def test_spotify_panel_exposes_transport_and_search_controls(self):
        source = (PROJECT_ROOT / "JARVIS_GUI.py").read_text(encoding="utf-8")
        for label in ("Open Spotify", "Previous", "Play / Pause", "Next track", "SEARCH SPOTIFY", "Search"):
            with self.subTest(label=label):
                self.assertIn(label, source)

    def test_system_prompt_mentions_spotify_controls(self):
        import JARVIS_GUI as gui
        self.assertIn("control Spotify playback", gui.SYSTEM_PROMPT)


class ConversationHistoryTests(unittest.TestCase):
    def _app(self):
        app = JarvisApp.__new__(JarvisApp)
        app.conversation_id = "session-one"
        app.saved_conversations = []
        app._loading_conversation = False
        app.transcript = [("assistant", "Welcome"), ("user", "Hello JARVIS")]
        app.history = [
            {"role": "system", "content": "system prompt"},
            {"role": "user", "content": "Hello JARVIS"},
            {"role": "assistant", "content": "Hello there"},
        ]
        return app

    def test_conversation_is_saved_under_user_data_and_restored(self):
        import json
        with tempfile.TemporaryDirectory() as directory:
            app = self._app()
            with patch.object(jarvis, "user_data_dir", return_value=Path(directory)):
                app._save_conversation()
                stored = json.loads((Path(directory) / "conversations.json").read_text(encoding="utf-8"))
                self.assertEqual(stored["conversations"][0]["title"], "Hello JARVIS")
                restored = JarvisApp.__new__(JarvisApp)
                restored.saved_conversations = []
                restored.transcript = []
                restored.history = [{"role": "system", "content": "system prompt"}]
                restored._loading_conversation = False
                restored.add_message = Mock(side_effect=lambda role, message: restored.transcript.append((role, message)))
                restored._restore_latest_conversation()
                self.assertEqual(restored.conversation_id, "session-one")
                self.assertEqual(restored.transcript, app.transcript)
                self.assertEqual(restored.history[-1]["content"], "Hello there")

    def test_conversation_store_is_bounded_to_25_sessions(self):
        import json
        with tempfile.TemporaryDirectory() as directory:
            app = self._app()
            app.saved_conversations = [{"id": str(index), "transcript": [], "history": []} for index in range(25)]
            with patch.object(jarvis, "user_data_dir", return_value=Path(directory)):
                app._save_conversation()
                stored = json.loads((Path(directory) / "conversations.json").read_text(encoding="utf-8"))
            self.assertEqual(len(stored["conversations"]), 25)
            self.assertEqual(stored["conversations"][-1]["id"], "session-one")

    def test_restore_does_not_rewrite_history_while_rendering(self):
        with tempfile.TemporaryDirectory() as directory:
            app = self._app()
            app._loading_conversation = True
            with patch.object(jarvis, "user_data_dir", return_value=Path(directory)):
                app._save_conversation()
            self.assertFalse((Path(directory) / "conversations.json").exists())

    def test_settings_are_grouped_into_three_clear_tabs(self):
        source = (PROJECT_ROOT / "JARVIS_GUI.py").read_text(encoding="utf-8")
        self.assertIn('ttk.Notebook(dialog, style="Jarvis.TNotebook")', source)
        for label in ('text="Appearance"', 'text="AI & model"', 'text="Timer & sound"'):
            with self.subTest(label=label):
                self.assertIn(label, source)
        self.assertIn('"Jarvis.TNotebook.Tab"', source)

    def test_diagnostics_panel_excludes_chat_content_and_exposes_log_actions(self):
        source = (PROJECT_ROOT / "JARVIS_GUI.py").read_text(encoding="utf-8")
        self.assertIn('self._toolbar_button(toolbar, "Diagnostics", self.open_diagnostics)', source)
        self.assertIn('self.chat_tools_menu.add_command(label="Diagnostics", command=self.open_diagnostics)', source)
        self.assertIn("def _diagnostics_text", source)
        self.assertIn("def open_diagnostics", source)
        self.assertIn("Open log file", source)
        self.assertIn("Copy diagnostics", source)
        self.assertIn("does not include chat messages", source)
        self.assertNotIn("self.transcript", source[source.index("def _diagnostics_text"):source.index("def open_diagnostics")])

    def test_retry_last_request_is_available_in_chat_toolbar(self):
        source = (PROJECT_ROOT / "JARVIS_GUI.py").read_text(encoding="utf-8")
        self.assertIn('self._toolbar_button(toolbar, "Retry", self.retry_last_request)', source)
        self.assertIn('self.chat_tools_menu.add_command(label="Retry last request", command=self.retry_last_request)', source)
        self.assertIn("def retry_last_request", source)
        self.assertIn('if role == "user":\n            self.last_user_message = text', source)
        self.assertIn("self.send_message()", source)

    def test_saved_conversation_history_has_keyboard_shortcut(self):
        source = (PROJECT_ROOT / "JARVIS_GUI.py").read_text(encoding="utf-8")
        self.assertIn('self.root.bind("<Control-h>", lambda _event: self.open_conversation_history())', source)

    def test_conversation_history_supports_live_search(self):
        source = (PROJECT_ROOT / "JARVIS_GUI.py").read_text(encoding="utf-8")
        history_start = source.index("def open_conversation_history")
        history = source[history_start:source.index("def clear_chat", history_start)]
        self.assertIn("search_var = tk.StringVar()", history)
        self.assertIn("search_var.trace_add(\"write\", render_history)", history)
        self.assertIn("query not in preview.casefold()", history)
        self.assertIn("visible_records", history)

    def test_history_browser_is_exposed_in_navigation_and_chat_toolbar(self):
        source = (PROJECT_ROOT / "JARVIS_GUI.py").read_text(encoding="utf-8")
        self.assertIn("def open_conversation_history", source)
        self.assertIn('self._toolbar_button(toolbar, "History", self.open_conversation_history)', source)
        self.assertIn('self.chat_tools_menu.add_command(label="Conversation history", command=self.open_conversation_history)', source)
        self.assertIn('self.chat_tools_menu.add_command(label="Conversation history", command=self.open_conversation_history)', source)
        self.assertIn('"conversations.json"', source)


class V180BrandingRegressionTests(unittest.TestCase):
    def test_main_gui_uses_vector_drawn_jarvis_core(self):
        source = (PROJECT_ROOT / "JARVIS_GUI.py").read_text(encoding="utf-8")
        self.assertIn('brand_mark.create_oval(3, 3, 35, 35, outline="#00D8FF", width=2)', source)
        self.assertIn('self.core_canvas.create_oval(33, 33, 41, 41, fill="#F1FCFF", outline="")', source)
        self.assertIn('nav_button("settings", "Settings", "⚙")', source)
        self.assertIn('self._show_view', source)

    def test_build_bundles_the_brand_logo_for_the_main_gui(self):
        build = (PROJECT_ROOT / "build_release.bat").read_text(encoding="utf-8")
        self.assertIn('--add-data "assets\\jarvis.png;assets"', build)
        generator = (PROJECT_ROOT / "generate_icon.py").read_text(encoding="utf-8")
        self.assertIn('ASSETS / "jarvis.png"', generator)


class V180AlarmSoundTests(unittest.TestCase):
    def _write_test_wav(self, path: Path) -> None:
        with wave.open(str(path), "wb") as wav:
            wav.setnchannels(1)
            wav.setsampwidth(2)
            wav.setframerate(22050)
            wav.writeframes(b"\\x00\\x00" * 22050)

    def test_four_original_builtin_alarm_choices_are_available(self):
        choices = jarvis.list_timer_alarm_sounds()
        self.assertEqual({item["id"] for item in choices if item["kind"] == "Built-in"},
                         {"classic", "soft_chime", "digital_pulse", "rising_alert"})

    def test_imported_wav_is_copied_to_user_data_and_can_be_removed(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "my_alarm.wav"
            self._write_test_wav(source)
            with patch.object(jarvis, "user_data_dir", return_value=root / "JARVIS"):
                item = jarvis.import_timer_alarm_sound(source)
                stored = root / "JARVIS" / "alarm_sounds" / (item["id"] + ".wav")
                self.assertTrue(stored.is_file())
                self.assertEqual(item["kind"], "Imported")
                self.assertTrue(jarvis.remove_timer_alarm_sound(item["id"]))
                self.assertFalse(stored.exists())

    def test_invalid_wav_is_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "not_audio.wav"
            source.write_bytes(b"not a wav")
            with patch.object(jarvis, "user_data_dir", return_value=Path(directory) / "JARVIS"):
                with self.assertRaises(ValueError):
                    jarvis.import_timer_alarm_sound(source)

    def test_imported_mp3_is_saved_in_user_data_and_can_be_removed(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "my_alarm.mp3"
            source.write_bytes(b"ID3" + b"\\x04\\x00\\x00\\x00\\x00\\x00\\x00" + b"audio-data" * 200)
            with patch.object(jarvis, "user_data_dir", return_value=root / "JARVIS"):
                item = jarvis.import_timer_alarm_sound(source)
                stored = root / "JARVIS" / "alarm_sounds" / (item["id"] + ".mp3")
                self.assertTrue(stored.is_file())
                self.assertEqual(item["kind"], "Imported")
                self.assertTrue(jarvis.remove_timer_alarm_sound(item["id"]))
                self.assertFalse(stored.exists())

    def test_mp3_alarm_uses_bundled_pygame_backend(self):
        import sys
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "alarm.mp3"
            path.write_bytes(b"fake")
            music = Mock()
            music.get_length.return_value = 2.0
            mixer = Mock()
            mixer.get_init.return_value = True
            mixer.music = music
            fake_pygame = Mock()
            fake_pygame.mixer = mixer
            with patch.dict(sys.modules, {"pygame": fake_pygame}), patch.object(jarvis.threading, "Timer") as timer:
                self.assertTrue(jarvis._play_alarm_file(path, 10.0, "preview"))
                music.load.assert_called_once_with(str(path))
                music.play.assert_called_once_with(loops=-1)
                timer.return_value.start.assert_called_once()
                jarvis.stop_timer_sound()

    def test_mp3_alarm_accepts_unknown_decoder_duration(self):
        import sys
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "alarm.mp3"
            path.write_bytes(b"fake")
            music = Mock()
            music.get_length.return_value = -1.0
            mixer = Mock()
            mixer.get_init.return_value = True
            mixer.music = music
            fake_pygame = Mock()
            fake_pygame.mixer = mixer
            with patch.dict(sys.modules, {"pygame": fake_pygame}), patch.object(jarvis.threading, "Timer") as timer:
                self.assertTrue(jarvis._play_alarm_file(path, 10.0, "preview"))
                music.load.assert_called_once_with(str(path))
                music.play.assert_called_once_with(loops=-1)
                timer.return_value.start.assert_called_once()
                jarvis.stop_timer_sound()

    def test_switching_from_wav_to_mp3_stops_previous_audio_backend(self):
        import sys
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "alarm.mp3"
            path.write_bytes(b"fake")
            fake_winsound = Mock()
            fake_winsound.PlaySound = Mock()
            music = Mock()
            music.get_length.return_value = 2.0
            mixer = Mock()
            mixer.get_init.return_value = True
            mixer.music = music
            fake_pygame = Mock()
            fake_pygame.mixer = mixer
            with patch.dict(sys.modules, {"winsound": fake_winsound, "pygame": fake_pygame}), \
                 patch.object(jarvis, "_sound_playback_backend", "winsound"), \
                 patch.object(jarvis, "_sound_playback_kind", "preview"), \
                 patch.object(jarvis, "_sound_stop_timer", None), \
                 patch.object(jarvis.threading, "Timer") as timer:
                self.assertTrue(jarvis._play_alarm_file(path, 3.0, "preview"))
                fake_winsound.PlaySound.assert_called_once_with(None, 0)
                music.load.assert_called_once_with(str(path))
                music.play.assert_called_once_with(loops=-1)
                timer.return_value.start.assert_called_once()

    def test_builtin_sounds_cannot_be_removed(self):
        with self.assertRaises(ValueError):
            jarvis.remove_timer_alarm_sound("classic")

    def test_selected_alarm_preference_is_persisted(self):
        with tempfile.TemporaryDirectory() as directory:
            with patch.object(jarvis, "user_data_dir", return_value=Path(directory) / "JARVIS"):
                jarvis.set_timer_alarm_sound("soft_chime")
                self.assertEqual(jarvis.load_settings()["timer_sound_id"], "soft_chime")
                jarvis.set_timer_alarm_sound("classic")

    def test_preview_is_blocked_while_a_timer_is_counting_down(self):
        with patch.object(jarvis, "_active_timers", {object()}):
            self.assertFalse(jarvis.preview_timer_alarm_sound("classic"))

    def test_full_alarm_test_is_blocked_while_a_timer_is_counting_down(self):
        with patch.object(jarvis, "_active_timers", {object()}):
            self.assertFalse(jarvis.test_timer_alarm_sound())

    def test_settings_expose_import_preview_and_remove_controls(self):
        source = (PROJECT_ROOT / "JARVIS_GUI.py").read_text(encoding="utf-8")
        for marker in ("Import WAV / MP3…", "*.mp3", "Remove imported", "Preview", "preview_timer_alarm_sound", "import_timer_alarm_sound"):
            with self.subTest(marker=marker):
                self.assertIn(marker, source)


class ProductivityFeatureTests(unittest.TestCase):
    def test_command_palette_filters_case_insensitively(self):
        commands = [("Quick Notes", object()), ("Reminders", object()), ("Explore Workspace", object())]
        self.assertEqual(
            [name for name, _action in jarvis_gui._filter_command_palette(commands, "NOTE")],
            ["Quick Notes"],
        )
        self.assertEqual(len(jarvis_gui._filter_command_palette(commands, "")), 3)

    def test_json_conversation_export_is_versioned_and_excludes_internal_messages(self):
        payload = jarvis_gui._conversation_export_payload(
            "session-123",
            [("user", "Hello"), ("assistant", "Hi there"), ("system", "hidden prompt"), ("tool", "internal result")],
        )
        self.assertEqual(payload["format"], "jarvis-conversation")
        self.assertEqual(payload["format_version"], 1)
        self.assertEqual(payload["conversation_id"], "session-123")
        self.assertEqual(
            payload["messages"],
            [{"role": "user", "content": "Hello"}, {"role": "assistant", "content": "Hi there"}],
        )
        self.assertTrue(payload["exported_at"])

    def test_productivity_screens_and_shortcut_are_wired_into_gui(self):
        source = (PROJECT_ROOT / "JARVIS_GUI.py").read_text(encoding="utf-8")
        for marker in (
            'self.root.bind("<Control-k>", lambda _event: self.open_command_palette())',
            "def open_command_palette",
            "def open_notes_manager",
            "workspace.SnippetManager()",
            "def open_reminders_manager",
            "workspace.ReminderManager()",
            "Pin / Unpin",
            '("JSON conversation", "*.json")',
        ):
            with self.subTest(marker=marker):
                self.assertIn(marker, source)

    def test_pinned_conversation_state_is_preserved_when_saving(self):
        source = (PROJECT_ROOT / "JARVIS_GUI.py").read_text(encoding="utf-8")
        self.assertIn('bool(previous.get("pinned", False))', source)
        self.assertIn('item.get("pinned")', source)
        history = source[source.index("def open_conversation_history"):source.index("def clear_chat", source.index("def open_conversation_history"))]
        self.assertIn("records[:] = (", history)
        self.assertIn("if item.get(\"pinned\")", history)

[executed on device: Goose2 (c8eb1b83-2d69-4daa-9335-2e6b52a1ed1d)]