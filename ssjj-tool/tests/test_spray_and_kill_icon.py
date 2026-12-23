# -*- coding: utf-8 -*-
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
for p in (ROOT, ROOT / "toolbox", ROOT / "services" / "engine"):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

import kill_icon_mod as KM
import spray_mod as SM


class SprayModTest(unittest.TestCase):
    def test_import_and_rerender_options(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            src = root / "sample.jpg"
            Image.new("RGB", (400, 200), (20, 140, 250)).save(src, format="JPEG")

            with patch.object(SM, "STATE_DIR", root), \
                 patch.object(SM, "CONFIG_PATH", root / "custom_spray.json"), \
                 patch.object(SM, "IMAGE_PATH", root / "custom_spray.png"), \
                 patch.object(SM, "SOURCE_BACKUP_PATH", root / "custom_spray_src.png"):
                ok, _msg, st = SM.import_image(src, resolution=512, opacity=80, keep_aspect=True)
                self.assertTrue(ok)
                self.assertTrue(st["enabled"])
                self.assertTrue(st["has_image"])
                with Image.open(SM.IMAGE_PATH) as out:
                    self.assertEqual(out.size, (512, 512))
                    self.assertEqual(out.mode, "RGBA")
                    self.assertEqual(out.getpixel((0, 0))[3], 0)
                    ca = out.getpixel((256, 256))[3]
                    self.assertTrue(190 <= ca <= 215, f"unexpected center alpha: {ca}")

                ok2, _m2, st2 = SM.update_options(resolution=256, hide_name=True, self_only=False)
                self.assertTrue(ok2)
                self.assertTrue(st2["hide_name"])
                self.assertFalse(st2["self_only"])
                with Image.open(SM.IMAGE_PATH) as out2:
                    self.assertEqual(out2.size, (256, 256))

                ok3, _m3, st3 = SM.clear()
                self.assertTrue(ok3)
                self.assertFalse(st3["enabled"])
                self.assertFalse(st3["has_image"])
                self.assertFalse(SM.IMAGE_PATH.exists())


class KillIconModTest(unittest.TestCase):
    def test_unified_gallery_custom_and_official_per_slot(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            src = root / "my_headshot.png"
            Image.new("RGBA", (300, 150), (255, 80, 40, 220)).save(src, format="PNG")

            with patch.object(KM, "STATE_DIR", root), \
                 patch.object(KM, "CONFIG_PATH", root / "kill_icon_mod.json"), \
                 patch.object(KM, "CUSTOM_DIR", root / "custom_kill_icons"), \
                 patch.object(KM, "CUSTOM_LIST_PATH", root / "custom_kill_icons.json"):
                ok, _m, st, item = KM.import_custom_image(src, slot="headshot")
                self.assertTrue(ok)
                self.assertIsNotNone(item)
                code = item["code"]
                self.assertTrue(KM.is_custom_code(code))
                self.assertEqual(st["headshot"], code)
                self.assertTrue(st["enabled"])
                self.assertIn(code, st["custom_paths"])

                # 统一图库置顶出现该自定义图标 + 全部官方图标
                cat = KM.load_catalog()
                self.assertEqual(cat["custom_count"], 1)
                self.assertGreater(cat["official_count"], 200)
                self.assertEqual(cat["items"][0]["code"], code)
                self.assertTrue(cat["items"][0]["is_custom"])

                # 混搭：普通用官方，爆头保留自定义
                ok2, _m2, st2 = KM.save_options(normal="aa12_hero_default")
                self.assertTrue(ok2)
                self.assertEqual(st2["normal"], "aa12_hero_default")
                self.assertEqual(st2["headshot"], code)

                # 删除自定义图标会自动清空引用它的槽位
                ok3, _m3, st3 = KM.delete_custom_image(code)
                self.assertTrue(ok3)
                self.assertEqual(st3["headshot"], "")
                self.assertEqual(st3["normal"], "aa12_hero_default")
                self.assertEqual(KM.load_custom_items(), [])


class SprayAndKillIconUITest(unittest.TestCase):
    def test_skins_page_exposes_spray_and_unified_kill_icon_controls(self):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PySide6.QtWidgets import QApplication
        from ui.pages.skins import SkinsPage

        class _DummyApp:
            def run(self, fn, on_done=None, quiet=False):
                return None

            def notify(self, msg):
                return None

        app = QApplication.instance() or QApplication([])
        page = SkinsPage(_DummyApp())
        for attr in (
            "chk_spray_enable", "chk_spray_self", "chk_spray_hide_name",
            "chk_spray_aspect", "sld_spray_opacity", "cmb_spray_res",
            "btn_spray_pick", "btn_spray_clear", "lb_spray_preview",
            "chk_ki_enable", "btn_ki_sync", "btn_ki_load_imgs",
            "lst_ki_gallery", "btn_ki_custom_pick", "btn_ki_custom_del",
            "cmb_ki_kind", "ed_ki_search",
        ):
            self.assertTrue(hasattr(page, attr), f"missing {attr}")
        self.assertFalse(hasattr(page, "cmb_ki_mode"))
        page.deleteLater()
        app.processEvents()


if __name__ == "__main__":
    unittest.main()
