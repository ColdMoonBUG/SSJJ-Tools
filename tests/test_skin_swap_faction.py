# -*- coding: utf-8 -*-
"""单元测试：双阵营武器皮肤（RPK天神·极皇 / 屠魔等）规则规范化与冷加载兼容。"""

from __future__ import annotations

import pathlib
import sys
import unittest

_ROOT = pathlib.Path(__file__).resolve().parents[1]
for _p in (str(_ROOT), str(_ROOT / "toolbox"), str(_ROOT / "services" / "engine")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import skin_swap


class TestDualFactionSkinNormalization(unittest.TestCase):
    def test_dual_faction_skins_contains_rpk_empire_and_awm(self):
        skins = skin_swap.dual_faction_skins()
        self.assertIn("skin_rpk_legend_empire", skins)
        self.assertIn("skin_awm_legend_porcelain", skins)
        self.assertIn("skin_awm_legend_dragon", skins)

    def test_rpk_legend_single_rule_expands_to_explicit_ct_and_t(self):
        for src in ("rpk_legend", "rpk_legend_ct", "rpk_legend_t"):
            with self.subTest(src=src):
                out = skin_swap.normalize_rules([
                    {"src": src, "skin": "skin_rpk_legend_empire", "enabled": True}
                ])
                by_src = {r["src"]: r for r in out}
                self.assertEqual(set(by_src.keys()), {"rpk_legend_ct", "rpk_legend_t"})
                self.assertEqual(by_src["rpk_legend_ct"]["skin"], "skin_rpk_legend_empire_ct")
                self.assertEqual(by_src["rpk_legend_t"]["skin"], "skin_rpk_legend_empire_t")
                self.assertEqual(by_src["rpk_legend_ct"]["skin_name"], "极皇")
                self.assertEqual(by_src["rpk_legend_t"]["skin_name"], "极皇")
                self.assertEqual(by_src["rpk_legend_ct"]["src_name"], "RPK天神·警")
                self.assertEqual(by_src["rpk_legend_t"]["src_name"], "RPK天神·匪")

    def test_normalize_rules_is_idempotent(self):
        first = skin_swap.normalize_rules([
            {"src": "rpk_legend_ct", "skin": "skin_rpk_legend_empire", "enabled": True},
            {"src": "dsr_redflash1", "model": "oath_sniper", "skin": "skin_oath_sniper_vendetta", "enabled": True},
        ])
        second = skin_swap.normalize_rules(first)
        self.assertEqual(first, second)
        dsr = next(r for r in second if r["src"] == "dsr_redflash1")
        self.assertEqual(dsr["model_name"], "誓言")
        self.assertEqual(dsr["skin_name"], "血誓")

    def test_cross_weapon_model_swap_to_rpk_legend_normalizes_faction_suffix(self):
        out = skin_swap.normalize_rules([
            {"src": "rpk", "model": "rpk_legend", "skin": "skin_rpk_legend_empire", "enabled": True},
            {"src": "rpk_g", "model": "rpk_legend_t", "skin": "skin_rpk_legend_empire", "enabled": True},
        ])
        by_src = {r["src"]: r for r in out}
        self.assertEqual(by_src["rpk"]["model"], "rpk_legend_ct")
        self.assertEqual(by_src["rpk"]["skin"], "skin_rpk_legend_empire_ct")
        self.assertEqual(by_src["rpk_g"]["model"], "rpk_legend_t")
        self.assertEqual(by_src["rpk_g"]["skin"], "skin_rpk_legend_empire_t")

    def test_static_mode_rules_are_preserved_without_faction_expansion(self):
        out = skin_swap.normalize_rules([
            {"src": "rpk_legend", "skin": "skin_rpk_legend_empire", "mode": "static", "enabled": True}
        ])
        self.assertEqual(len(out), 1)
        self.assertEqual(out[0]["src"], "rpk_legend")
        self.assertEqual(out[0]["mode"], "static")

    def test_skins_page_delete_dual_faction_rule_removes_ct_and_t_pair(self):
        import os
        from unittest.mock import patch
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PySide6.QtWidgets import QApplication
        import backend
        from ui.pages.skins import SkinsPage

        app = QApplication.instance() or QApplication([])

        class FakeApp:
            def __init__(self):
                self.notices = []

            def notify(self, msg):
                self.notices.append(msg)

            def run(self, job, on_done=None, **_kw):
                res = job(None)
                if on_done:
                    on_done(res)

        fake_app = FakeApp()
        page = SkinsPage(fake_app)
        try:
            initial = [
                {"src": "rpk_legend_ct", "src_name": "RPK天神·警", "model": "", "skin": "skin_rpk_legend_empire_ct", "skin_name": "极皇", "enabled": True},
                {"src": "rpk_legend_t", "src_name": "RPK天神·匪", "model": "", "skin": "skin_rpk_legend_empire_t", "skin_name": "极皇", "enabled": True},
                {"src": "verdict_legend2", "src_name": "断罪•终焉", "model": "", "skin": "skin_verdict_legend_ikun", "skin_name": "鲲鹏", "enabled": True},
            ]
            store = {"enabled": True, "rules": list(initial)}

            def fake_load():
                return {"enabled": store["enabled"], "rules": list(store["rules"])}

            def fake_save(cfg, allow_empty=False):
                store["enabled"] = cfg.get("enabled", True)
                store["rules"] = skin_swap.normalize_rules(cfg.get("rules") or [])
                return True, "ok"

            page._skin_names = {"skin_rpk_legend_empire": "极皇", "skin_verdict_legend_ikun": "鲲鹏"}
            self.assertEqual(page._skin_label("rpk_legend_ct", "skin_rpk_legend_empire_ct"), "极皇")

            page._rules = list(initial)
            page._render_rules()
            page.tbl.selectRow(0)
            page.tbl.setCurrentCell(0, 0)
            app.processEvents()

            with patch.object(backend, "skin_load_rules", side_effect=fake_load), \
                 patch.object(backend, "skin_save_rules", side_effect=fake_save):
                page._del_rule()

            remaining_srcs = [r["src"] for r in page._rules]
            self.assertEqual(remaining_srcs, ["verdict_legend2"])
            self.assertEqual(page.tbl.rowCount(), 1)
            self.assertTrue(any("双阵营" in m for m in fake_app.notices))
        finally:
            page.deleteLater()
            app.processEvents()

    def test_worn_and_dyeing_normalization_and_rule_persistence(self):
        self.assertEqual(skin_swap.normalize_worn(None), -1)
        self.assertEqual(skin_swap.normalize_worn(-5), -1)
        self.assertEqual(skin_swap.normalize_worn(1), 1)
        self.assertEqual(skin_swap.normalize_worn(0.05), 50000)
        self.assertEqual(skin_swap.normalize_worn(2000000), 1000000)
        self.assertEqual(skin_swap.worn_tier_name(1000), "崭新出厂")
        self.assertEqual(skin_swap.worn_tier_name(80000), "略有磨损")
        self.assertEqual(skin_swap.worn_tier_name(200000), "久经沙场")
        self.assertEqual(skin_swap.worn_tier_name(400000), "战痕累累")
        self.assertEqual(skin_swap.worn_tier_name(700000), "破损不堪")

        self.assertEqual(skin_swap.normalize_dyeing(["", "", ""]), "")
        d = skin_swap.normalize_dyeing(["#FF3366", "00ccff", "bad", "#ffffff"])
        self.assertEqual(d, "#ff3366,#00ccff,,#ffffff,,,,,")
        self.assertEqual(len(skin_swap.parse_dyeing(d)), 9)

        # 允许仅配置磨损或仅配置染色，以及双阵营皮肤同时携带磨损/染色
        out = skin_swap.normalize_rules([
            {"src": "m4a1_g", "dyeing": "#162a45,#00d2ff,#7bf0ff,#ffffff,,,,,", "enabled": True},
            {"src": "awm_g", "worn": 1, "enabled": True},
            {"src": "rpk_legend", "skin": "skin_rpk_legend_empire", "worn": 5000, "dyeing": d, "enabled": True},
        ])
        by_src = {r["src"]: r for r in out}
        self.assertEqual(by_src["m4a1_g"]["dyeing"], "#162a45,#00d2ff,#7bf0ff,#ffffff,,,,,")
        self.assertEqual(by_src["awm_g"]["worn"], 1)
        self.assertEqual(by_src["rpk_legend_ct"]["worn"], 5000)
        self.assertEqual(by_src["rpk_legend_t"]["worn"], 5000)
        self.assertEqual(by_src["rpk_legend_ct"]["dyeing"], d)
        self.assertEqual(by_src["rpk_legend_t"]["dyeing"], d)

        cat = skin_swap.load_catalog(force=True)
        self.assertEqual(len(cat.get("worn_tiers") or []), 5)
        self.assertGreaterEqual(len(cat.get("dyeing_colors") or []), 300)

    def test_skins_page_worn_and_dye_roundtrip(self):
        import os
        from unittest.mock import patch
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PySide6.QtWidgets import QApplication
        import backend
        from ui.pages.skins import SkinsPage

        app = QApplication.instance() or QApplication([])

        class FakeApp:
            def __init__(self):
                self.notices = []
            def notify(self, msg):
                self.notices.append(msg)
            def run(self, job, on_done=None, **_kw):
                res = job(None)
                if on_done:
                    on_done(res)

        page = SkinsPage(FakeApp())
        try:
            cat = skin_swap.load_catalog(force=True)
            page._apply({"cat": cat, "rules_cfg": {"enabled": True, "rules": []}, "mods": []})
            idx = page.cmb_weapon.findData("m4a1_g")
            self.assertGreaterEqual(idx, 0)
            page.cmb_weapon.setCurrentIndex(idx)
            self.assertIn("官方支持染色", page.lb_dye_support.text())

            page.chk_worn.setChecked(True)
            page._set_worn_value(12345)
            page.cmb_dye_preset.setCurrentIndex(1)  # 冰蓝赛博
            self.assertTrue(page.chk_dye.isChecked())
            self.assertEqual(page._dye_slots[0], "#162a45")

            store = {"enabled": True, "rules": []}
            def fake_load():
                return {"enabled": store["enabled"], "rules": list(store["rules"])}
            def fake_save(cfg, allow_empty=False):
                store["rules"] = skin_swap.normalize_rules(cfg.get("rules") or [])
                return True, "ok"

            with patch.object(backend, "skin_load_rules", side_effect=fake_load), \
                 patch.object(backend, "skin_save_rules", side_effect=fake_save):
                page._add_rule()

            self.assertEqual(len(page._rules), 1)
            self.assertEqual(page._rules[0]["worn"], 12345)
            self.assertTrue(page._rules[0]["dyeing"].startswith("#162a45,#00d2ff"))
            self.assertEqual(page.tbl.columnCount(), 5)
            self.assertIn("崭新出厂", page.tbl.item(0, 4).text())
            self.assertIn("染色:", page.tbl.item(0, 4).text())

            # Reset controls and verify _pick_row restores both worn and dyeing
            page.chk_worn.setChecked(False)
            page._clear_dye_slots()
            page.chk_dye.setChecked(False)
            page._pick_row(0)
            self.assertTrue(page.chk_worn.isChecked())
            self.assertEqual(page.sl_worn.value(), 12345)
            self.assertTrue(page.chk_dye.isChecked())
            self.assertEqual(page._dye_slots[0], "#162a45")
        finally:
            page.deleteLater()
            app.processEvents()


if __name__ == "__main__":
    unittest.main()
