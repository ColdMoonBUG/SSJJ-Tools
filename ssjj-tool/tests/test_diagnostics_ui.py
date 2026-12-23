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
import backend
import updater
from ui.pages.settings import SettingsPage
from ui.pages.skins import SkinsPage


class _DummyApp:
    def run(self, fn, on_done=None, quiet=False):
        res = fn(None)
        if on_done is not None:
            on_done(res)
        return None

    def notify(self, _msg):
        pass


class SettingsPageTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_settings_export_uses_selected_destination(self):
        with tempfile.TemporaryDirectory() as folder:
            dest = str(Path(folder) / "chosen.txt")
            with patch("ui.pages.settings.choose_diagnostic_path", return_value=dest), \
                 patch("backend.export_diagnostics") as export:
                def write_file(path):
                    Path(path).write_text("diagnostic data", encoding="utf-8")
                    return path
                export.side_effect = write_file
                page = SettingsPage(_DummyApp())
                page.btn_export.click()
                self.app.processEvents()
                export.assert_called_once_with(dest)
                self.assertEqual(Path(dest).read_text(encoding="utf-8"), "diagnostic data")
                self.assertIn(dest, page.lb_upd_msg.text())
                page.deleteLater()
                self.app.processEvents()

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

    def test_skins_page_has_v2_switches_and_custom_mods_card(self):
        page = SkinsPage(_DummyApp())
        self.assertTrue(hasattr(page, "chk_self_only"))
        self.assertTrue(hasattr(page, "chk_killfeed_sim"))
        self.assertTrue(hasattr(page, "chk_killfeed_badge"))
        self.assertTrue(hasattr(page, "chk_killfeed_triple"))
        self.assertTrue(page.chk_self_only.isChecked())
        self.assertTrue(page.chk_killfeed_sim.isChecked())
        self.assertTrue(page.chk_killfeed_badge.isChecked())
        self.assertTrue(page.chk_killfeed_triple.isChecked())
        self.assertTrue(hasattr(page, "btn_export_uv"))
        self.assertTrue(hasattr(page, "btn_import_mod"))
        self.assertTrue(hasattr(page, "tbl_mods"))
        page.deleteLater()
        self.app.processEvents()

    def test_skin_killfeed_switches_independent_persistence(self):
        import json, tempfile
        from pathlib import Path
        from unittest.mock import patch
        import skin_swap as SS

        with tempfile.TemporaryDirectory() as td:
            cfg_path = Path(td) / "skin_swap.json"
            with patch.object(SS, "SWAP_DIR", Path(td)), patch.object(SS, "SWAP_CONFIG", cfg_path):
                # 兼容旧配置（仅含 killfeed_sim=False）
                cfg_path.write_text(json.dumps({"enabled": True, "rules": [], "killfeed_sim": False}), encoding="utf-8")
                loaded = backend.skin_load_rules()
                self.assertFalse(loaded["killfeed_sim"])
                self.assertFalse(loaded["killfeed_badge"])
                self.assertFalse(loaded["killfeed_triple"])

                # 三个开关各自独立切换互不影响
                ok, _ = backend.skin_set_options(killfeed_sim=True)
                self.assertTrue(ok)
                loaded = backend.skin_load_rules()
                self.assertTrue(loaded["killfeed_sim"])
                self.assertFalse(loaded["killfeed_badge"])
                self.assertFalse(loaded["killfeed_triple"])

                ok, _ = backend.skin_set_options(killfeed_badge=True)
                self.assertTrue(ok)
                loaded = backend.skin_load_rules()
                self.assertTrue(loaded["killfeed_sim"])
                self.assertTrue(loaded["killfeed_badge"])
                self.assertFalse(loaded["killfeed_triple"])

                ok, _ = backend.skin_set_options(killfeed_triple=True)
                self.assertTrue(ok)
                ok, _ = backend.skin_set_options(killfeed_sim=False)
                self.assertTrue(ok)
                loaded = backend.skin_load_rules()
                self.assertFalse(loaded["killfeed_sim"])
                self.assertTrue(loaded["killfeed_badge"])
                self.assertTrue(loaded["killfeed_triple"])

    def test_settings_page_has_hot_update_and_backup_actions(self):
        page = SettingsPage(_DummyApp())
        self.assertEqual(page.btn_check_upd.text(), "检查更新")
        self.assertEqual(page.btn_hot_upd.text(), "立即热更新")
        self.assertIn("蓝奏云", page.btn_open_upd.text())
        self.assertIn("GitHub", page.lb_upd_msg.text())
        page.apply_update_info(None)
        self.assertEqual(page.badge_upd.text(), "检查失败")
        self.assertFalse(page.btn_hot_upd.isEnabled())
        self.assertTrue(page.btn_open_upd.isEnabled())
        page.apply_update_info({
            "ok": True,
            "has_update": True,
            "latest": "2.9.9",
            "download_url": "https://github.com/ColdMoonBUG/SSJJ-Tools/releases/download/v2.9.9/SSJJ-Toolbox-Portable-v2.9.9.exe",
            "source": "api",
        })
        self.assertTrue(page.btn_hot_upd.isEnabled())
        page.deleteLater()
        self.app.processEvents()

    def test_autostart_permanently_disabled(self):
        ok, _msg = backend.autostart(True)
        self.assertFalse(ok)
        self.assertFalse(backend.load_app_settings().get("accel_autostart"))


if __name__ == "__main__":
    unittest.main()
