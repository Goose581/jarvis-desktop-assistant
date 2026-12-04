from __future__ import annotations

import queue
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import JARVIS_GUI as gui
from jarvis_memory import MemoryVault
from jarvis_companion import CharacterProfileStore


class GuiMemoryIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.data_dir = Path(self.temp.name)
        self.app = gui.JarvisApp.__new__(gui.JarvisApp)
        self.app.history = [{"role": "system", "content": gui.SYSTEM_PROMPT}]
        self.app.events = queue.Queue()
        self.app.closing = False
        self.app.character_store = CharacterProfileStore(self.data_dir / "character_profiles.json")

    def test_explicit_remember_command_saves_without_calling_ollama(self):
        with patch.object(gui.assistant, "user_data_dir", return_value=self.data_dir), \
             patch.object(gui.assistant, "speak") as speak, \
             patch.object(gui.assistant, "process_user_request") as process:
            self.app._run_request("Remember that I prefer concise answers.")

        records = MemoryVault(self.data_dir / "memory_vault.json").list()
        self.assertEqual(len(records), 1)
        self.assertEqual(records[0]["content"], "I prefer concise answers.")
        self.assertIn("Saved to your local Memory Vault", speak.call_args.args[0])
        process.assert_not_called()
        self.assertEqual(self.app.events.get_nowait(), ("done", None))

    def test_recall_command_reads_the_saved_memory_vault(self):
        MemoryVault(self.data_dir / "memory_vault.json").add(
            "J.A.R.V.I.S. is a local Ollama desktop assistant.", "Project", pinned=True,
        )
        with patch.object(gui.assistant, "user_data_dir", return_value=self.data_dir), \
             patch.object(gui.assistant, "speak") as speak, \
             patch.object(gui.assistant, "process_user_request") as process:
            self.app._run_request("What do you remember about me?")

        self.assertIn("local Ollama desktop assistant", speak.call_args.args[0])
        process.assert_not_called()
        self.assertEqual(self.app.events.get_nowait(), ("done", None))

    def test_character_profile_context_is_temporary_not_saved_chat_history(self):
        store = CharacterProfileStore(self.data_dir / "character_profiles.json")
        store.set_active("Analyst")
        self.app.character_store = store
        captured: dict[str, list[dict[str, str]]] = {}

        def fake_process(user_text, history):
            captured["history"] = list(history)
            history.extend((
                {"role": "user", "content": user_text},
                {"role": "assistant", "content": "Here is an evidence-aware answer."},
            ))

        with patch.object(gui.assistant, "user_data_dir", return_value=self.data_dir), \
             patch.object(gui.assistant, "process_user_request", side_effect=fake_process):
            self.app._run_request("Compare two approaches.")

        prompt_text = "\\n".join(item.get("content", "") for item in captured["history"])
        saved_text = "\\n".join(item.get("content", "") for item in self.app.history)
        self.assertIn("distinguish facts from assumptions", prompt_text)
        self.assertNotIn("distinguish facts from assumptions", saved_text)
        self.assertEqual(self.app.events.get_nowait(), ("done", None))

    def test_relevant_memory_is_temporary_context_not_saved_chat_history(self):
        MemoryVault(self.data_dir / "memory_vault.json").add(
            "I prefer concise answers with clear steps.", "Preferences", pinned=True,
        )
        captured: dict[str, list[dict[str, str]]] = {}

        def fake_process(user_text, history):
            captured["history"] = list(history)
            history.extend((
                {"role": "user", "content": user_text},
                {"role": "assistant", "content": "Here is a clear explanation."},
            ))

        with patch.object(gui.assistant, "user_data_dir", return_value=self.data_dir), \
             patch.object(gui.assistant, "process_user_request", side_effect=fake_process):
            self.app._run_request("Explain how local Ollama works.")

        prompt_text = "\\n".join(item.get("content", "") for item in captured["history"])
        saved_text = "\\n".join(item.get("content", "") for item in self.app.history)
        self.assertIn("I prefer concise answers", prompt_text)
        self.assertNotIn("I prefer concise answers", saved_text)
        self.assertEqual(self.app.events.get_nowait(), ("done", None))


if __name__ == "__main__":
    unittest.main()
