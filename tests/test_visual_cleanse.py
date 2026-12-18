import os
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "toolbox"), str(ROOT)]

from PySide6.QtWidgets import QApplication
import visual_cleanse
from ui.pages.streamer import StreamerPage


class VisualCleanseTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_switches_persist_independently_and_default_off(self):
        class _DummyApp:
            def notify(self, _msg):
                pass

        with tempfile.TemporaryDirectory() as folder, \
             patch.object(visual_cleanse, "CONFIG_PATH", Path(folder) / "visual_cleanse.json"):
            self.assertEqual(visual_cleanse.load(), dict.fromkeys(visual_cleanse.OPTIONS, False))
            page = StreamerPage(_DummyApp())
            self.assertEqual(set(page.switches), set(visual_cleanse.OPTIONS))
            page.switches["bomb_sites"].setChecked(True)
            page.switches["teammate_names"].setChecked(True)
            page.switches["bomb_sites"].setChecked(False)
            self.assertEqual(visual_cleanse.load(), {
                "bomb_sites": False,
                "teammate_names": True,
            })
            page.refresh()
            self.assertFalse(page.switches["bomb_sites"].isChecked())
            self.assertTrue(page.switches["teammate_names"].isChecked())
            page.deleteLater()
            self.app.processEvents()

    def test_removed_loading_option_is_ignored_and_not_written_back(self):
        with tempfile.TemporaryDirectory() as folder, \
             patch.object(visual_cleanse, "CONFIG_PATH", Path(folder) / "visual_cleanse.json"):
            visual_cleanse.CONFIG_PATH.write_text(json.dumps({
                "bomb_sites": True,
                "teammate_names": False,
                "battle_loading_background": True,
            }), encoding="utf-8")
            self.assertEqual(visual_cleanse.load(), {
                "bomb_sites": True, "teammate_names": False,
            })
            self.assertNotIn("battle_loading_background",
                             visual_cleanse.CONFIG_PATH.read_text(encoding="utf-8"))
            with self.assertRaises(ValueError):
                visual_cleanse.save_option("battle_loading_background", False)
            visual_cleanse.save_option("teammate_names", True)
            self.assertNotIn("battle_loading_background",
                             visual_cleanse.CONFIG_PATH.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
