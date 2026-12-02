"""Catalog chronology and selector behavior for newly listed items."""
import os
import json
import sys
import unittest
from pathlib import Path


TOOLBOX = Path(__file__).resolve().parents[1] / "toolbox"
if str(TOOLBOX) not in sys.path:
    sys.path.insert(0, str(TOOLBOX))

from catalog_order import new_arrival_codes, ordered_catalog


class CatalogOrderTest(unittest.TestCase):
    def test_bundled_catalog_has_release_ids_and_descending_order(self):
        path = Path(__file__).resolve().parents[1] / "weapon_catalog.json"
        catalog = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual(ordered_catalog(catalog), catalog)
        self.assertTrue(all("id" in skin for skin in catalog["skins"]))
        self.assertEqual(len(new_arrival_codes(catalog)), 80)

    def test_shop_ids_sort_newest_first_and_special_ids_go_last(self):
        raw = {"weapons": [
            {"code": "old", "id": 120}, {"code": "new", "id": 300},
            {"code": "special", "id": 100061}, {"code": "middle", "id": 200},
        ], "skins": [
            {"code": "old_skin", "id": 20}, {"code": "new_skin", "id": 40},
        ]}
        sorted_catalog = ordered_catalog(raw)
        self.assertEqual([x["code"] for x in sorted_catalog["weapons"]],
                         ["new", "middle", "old", "special"])
        self.assertEqual([x["code"] for x in sorted_catalog["skins"]],
                         ["new_skin", "old_skin"])
        self.assertEqual(new_arrival_codes(sorted_catalog), {"new", "middle", "old"})

    def test_both_weapon_selectors_expose_new_arrivals(self):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PySide6.QtWidgets import QApplication
        from ui.pages.appearance import AppearancePage

        app = QApplication.instance() or QApplication([])

        class Dummy:
            pass

        page = AppearancePage(Dummy())
        page._catalog = ordered_catalog({"weapons": [
            {"code": "old", "id": 10, "cat": "步枪", "name": "旧枪"},
            {"code": "new", "id": 20, "cat": "狙击枪", "name": "新枪"},
        ], "skins": []})
        page._new_arrivals = {"new"}
        page.combo_cat.setCurrentText("新上架")
        page.combo_dst_cat.setCurrentText("新上架")
        self.assertEqual(page.combo_src.count(), 1)
        self.assertEqual(page.combo_src.currentData()["code"], "new")
        self.assertEqual(page.combo_dst.count(), 2)  # Keep-original option + new gun.
        self.assertEqual(page.combo_dst.itemData(1)["code"], "new")
        page.deleteLater()
        app.processEvents()

    def test_oneclick_selectors_follow_catalog_order(self):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PySide6.QtWidgets import QApplication
        from ui.pages.oneclick import OneclickPage

        app = QApplication.instance() or QApplication([])
        page = OneclickPage(object())
        page._apply({"cat": {"weapons": [
            {"code": "old", "id": 10, "cat": "步枪", "name": "旧枪"},
            {"code": "new", "id": 20, "cat": "狙击枪", "name": "新枪"},
        ], "skins": []}, "st": {}})
        self.assertEqual([page.cmb_weapon.itemData(i) for i in range(2)],
                         ["new", "old"])
        page._new_arrivals = {"new"}
        page.cmb_cat.setCurrentText("新上架")
        page.cmb_model_cat.setCurrentText("新上架")
        self.assertEqual(page.cmb_weapon.count(), 1)
        self.assertEqual(page.cmb_weapon.currentData(), "new")
        self.assertEqual(page.cmb_model.count(), 2)  # Keep original + new gun.
        self.assertEqual(page.cmb_model.itemData(1), "new")
        page.deleteLater()
        app.processEvents()


if __name__ == "__main__":
    unittest.main()
