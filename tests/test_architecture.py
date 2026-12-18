# -*- coding: utf-8 -*-
"""架构边界与项目整洁度守卫测试。"""
from __future__ import annotations

import ast
import unittest
from pathlib import Path

from features.registry import default_registry

ROOT = Path(__file__).resolve().parents[1]


class ArchitectureGuardTest(unittest.TestCase):
    def test_core_has_no_upward_imports(self):
        forbidden = {"ui", "features", "services", "risk", "protocol_client", "backend", "PySide6"}
        for py in (ROOT / "core").glob("*.py"):
            tree = ast.parse(py.read_text(encoding="utf-8"), filename=str(py))
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    for alias in node.names:
                        top = alias.name.split(".")[0]
                        self.assertNotIn(top, forbidden, "%s 禁止反向依赖 %s" % (py.name, top))
                elif isinstance(node, ast.ImportFrom) and node.module:
                    top = node.module.split(".")[0]
                    self.assertNotIn(top, forbidden, "%s 禁止反向依赖 %s" % (py.name, top))

    def test_feature_registry_matches_active_pages_with_zero_orphans(self):
        reg = default_registry()
        specs = reg.all_specs()
        self.assertGreaterEqual(len(specs), 10)
        keys = [s.key for s in specs]
        self.assertEqual(len(keys), len(set(keys)), "注册表 key 存在重复")
        self.assertIn("adventure", keys)
        self.assertIn("dashboard", keys)

        registered_modules = {s.page_module.rsplit(".", 1)[-1] for s in specs}
        actual_pages = {
            p.stem for p in (ROOT / "toolbox" / "ui" / "pages").glob("*.py")
            if p.name != "__init__.py"
        }
        self.assertEqual(
            actual_pages,
            registered_modules,
            "UI 页面目录与 FeatureRegistry 不一致（存在孤儿或缺失页面）",
        )

    def test_no_production_dependency_on_external_goal_battle_dir(self):
        prod_dirs = ("core", "services", "features", "protocol_client", "toolbox", "risk")
        offenders = []
        for folder in prod_dirs:
            for py in (ROOT / folder).rglob("*.py"):
                if "__pycache__" in py.parts:
                    continue
                txt = py.read_text(encoding="utf-8", errors="ignore")
                if "_goal_battle" in txt:
                    offenders.append(str(py.relative_to(ROOT)))
        build_txt = (ROOT / "build_exe.py").read_text(encoding="utf-8", errors="ignore")
        if "_goal_battle" in build_txt:
            offenders.append("build_exe.py")
        self.assertEqual(offenders, [], "生产代码不应引用外部 _goal_battle: %s" % offenders)

    def test_ssjj_boost_not_shadowed_by_core_package(self):
        import backend
        import ssjj_boost

        self.assertTrue(hasattr(ssjj_boost.core, "http_get"))
        self.assertTrue(hasattr(ssjj_boost.core, "default_preload_dir"))
        self.assertTrue(hasattr(backend.core, "DEFAULT_BASE"))
        self.assertTrue(hasattr(backend.core, "select_items"))

    def test_root_directory_has_no_loose_engine_scripts(self):
        loose = [
            p.name for p in ROOT.glob("*.py")
            if p.name != "build_exe.py"
        ]
        self.assertEqual(loose, [], "工程根目录不应散落业务脚本: %s" % loose)
        self.assertTrue((ROOT / "pyproject.toml").is_file())
        self.assertTrue((ROOT / "services" / "engine" / "ssjj_paths.py").is_file())

    def test_bridge_assets_are_self_contained(self):
        bridge_dir = ROOT / "assets" / "bridge"
        self.assertTrue((bridge_dir / "aressoul.dll").is_file())
        self.assertTrue((bridge_dir / "rpc_catalog.json").is_file())
        self.assertTrue((bridge_dir / "item_names.json.gz").is_file())


if __name__ == "__main__":
    unittest.main()
