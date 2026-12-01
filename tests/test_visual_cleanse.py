import os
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
from ui.pages.cleanse import CleansePage


class VisualCleanseTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_switches_persist_independently_and_default_off(self):
        with tempfile.TemporaryDirectory() as folder, \
             patch.object(visual_cleanse, "CONFIG_PATH", Path(folder) / "visual_cleanse.json"):
            self.assertEqual(visual_cleanse.load(), dict.fromkeys(visual_cleanse.OPTIONS, False))
            page = CleansePage(None)
            self.assertEqual(set(page.switches), set(visual_cleanse.OPTIONS))
            page.switches["bomb_sites"].setChecked(True)
            page.switches["teammate_names"].setChecked(True)
            page.switches["bomb_sites"].setChecked(False)
            self.assertEqual(visual_cleanse.load(), {
                "bomb_sites": False,
                "teammate_names": True,
                "battle_loading_background": False,
            })
            page.refresh()
            self.assertFalse(page.switches["bomb_sites"].isChecked())
            self.assertTrue(page.switches["teammate_names"].isChecked())


if __name__ == "__main__":
    unittest.main()
