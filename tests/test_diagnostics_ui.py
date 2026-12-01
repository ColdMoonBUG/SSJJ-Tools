import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "toolbox"), str(ROOT)]

from PySide6.QtWidgets import QApplication
import backend
import updater
from ui.pages.tools import ToolsPage


class SettingsPageTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_settings_export_uses_selected_destination(self):
        with tempfile.TemporaryDirectory() as folder:
            dest = str(Path(folder) / "chosen.txt")
            with patch("ui.pages.tools.choose_diagnostic_path", return_value=dest), \
                 patch("backend.export_diagnostics") as export:
                def write_file(path):
                    Path(path).write_text("diagnostic data", encoding="utf-8")
                    return path
                export.side_effect = write_file
                page = ToolsPage(None)
                page.btn_export.click()
                deadline = time.monotonic() + 3
                while time.monotonic() < deadline and (
                        not export.called or not page.btn_export.isEnabled()):
                    self.app.processEvents()
                    time.sleep(0.01)
                self.app.processEvents()
                export.assert_called_once_with(dest)
                self.assertEqual(Path(dest).read_text(encoding="utf-8"), "diagnostic data")
                self.assertTrue(page.btn_export.isEnabled())
                self.assertIn(dest, page.lb_export_msg.text())

    def test_updater_version_and_exe_asset(self):
        self.assertTrue(updater.is_newer("v1.2.2", "1.2.1"))
        self.assertFalse(updater.is_newer("1.2.1", "1.2.1"))
        self.assertFalse(updater.is_newer("1.2.0", "1.2.1"))
        picked = updater._pick_exe_asset([
            {"name": "notes.zip", "size": 99999999, "browser_download_url": "https://x/a.zip"},
            {"name": "生死狙击工具箱-1.2.2.exe", "size": 54000000, "browser_download_url": "https://x/a.exe"},
        ])
        self.assertIsNotNone(picked)
        self.assertEqual(picked["name"], "生死狙击工具箱-1.2.2.exe")

    def test_oneclick_page_has_v120_switches_and_custom_mods_card(self):
        from ui.pages.oneclick import OneclickPage
        with patch.object(OneclickPage, "refresh", lambda self: None), \
             patch.object(OneclickPage, "_load_profile", lambda self: None):
            page = OneclickPage(None)
        self.assertTrue(hasattr(page, "chk_self_only"))
        self.assertTrue(hasattr(page, "chk_killfeed_sim"))
        self.assertTrue(page.chk_self_only.isChecked())
        self.assertTrue(page.chk_killfeed_sim.isChecked())
        self.assertTrue(hasattr(page, "btn_export_uv"))
        self.assertTrue(hasattr(page, "btn_import_mod"))
        self.assertTrue(hasattr(page, "tbl_mods"))
        self.assertIn("hid.dll", page.cmb_method.itemText(0))

    def test_tools_page_has_only_two_update_actions(self):
        from PySide6.QtCore import Qt
        page = ToolsPage(None)
        self.assertEqual(page.btn_check_upd.text(), "检查更新")
        self.assertEqual(page.btn_open_upd.text(), "打开更新")
        self.assertFalse(hasattr(page, "btn_pull_upd"))
        self.assertFalse(hasattr(page, "btn_cancel_upd"))
        self.assertFalse(hasattr(page, "prog_upd"))
        self.assertTrue(bool(page.lb_upd_msg.textInteractionFlags() & Qt.TextSelectableByMouse))
        self.assertIn("蓝奏云", page.lb_upd_msg.text())
        page.apply_update_info(None)
        self.assertEqual(page.badge_upd.text(), "检查失败")
        self.assertTrue(page.btn_open_upd.isEnabled())

    def test_autostart_permanently_disabled(self):
        ok, _msg = backend.autostart(True)
        self.assertFalse(ok)
        self.assertFalse(backend.load_app_settings().get("accel_autostart"))


if __name__ == "__main__":
    unittest.main()
