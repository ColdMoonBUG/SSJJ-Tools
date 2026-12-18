# -*- coding: utf-8 -*-
"""core 基础设施层单元测试：paths / store / result / events / lifecycle。"""
from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from core import EventBus, LifecycleManager, ServiceResult, paths, store


class CoreFrameworkTest(unittest.TestCase):
    def test_paths_env_override_and_assets(self):
        with tempfile.TemporaryDirectory() as td:
            with patch.dict(os.environ, {"SSJJ_TOOLBOX_DATA": td}):
                paths.reset_cache()
                self.assertEqual(paths.data_dir(), Path(td))
                self.assertEqual(paths.data_file("demo.json"), Path(td) / "demo.json")
        paths.reset_cache()
        self.assertTrue((paths.bridge_assets_dir() / "aressoul.dll").is_file())
        self.assertTrue((paths.bridge_assets_dir() / "rpc_catalog.json").is_file())
        self.assertTrue((paths.bridge_assets_dir() / "item_names.json.gz").is_file())
        self.assertTrue(paths.weapon_catalog_path().is_file())

    def test_store_atomic_save_merge_and_corrupt_fallback(self):
        with tempfile.TemporaryDirectory() as td:
            with patch.dict(os.environ, {"SSJJ_TOOLBOX_DATA": td}):
                paths.reset_cache()
                self.assertEqual(store.load("missing.json", {"a": 1}), {"a": 1})
                saved = store.save("cfg.json", {"x": 1, "name": "中文"})
                self.assertTrue(saved.is_file())
                self.assertFalse(saved.with_suffix(".json.tmp").exists())
                self.assertEqual(store.load("cfg.json"), {"x": 1, "name": "中文"})
                merged = store.merge("cfg.json", {"y": 2})
                self.assertEqual(merged, {"x": 1, "name": "中文", "y": 2})
                saved.write_text("{broken", encoding="utf-8")
                self.assertEqual(store.load("cfg.json", {"fallback": True}), {"fallback": True})
        paths.reset_cache()

    def test_service_result_contract(self):
        ok = ServiceResult.success({"n": 3}, message="完成")
        self.assertTrue(ok)
        self.assertEqual(ok.summary, "完成")
        self.assertEqual(ok.to_dict()["code"], "OK")

        fail = ServiceResult.failure("端口被占用", code="PORT_BUSY")
        self.assertFalse(fail)
        self.assertEqual(fail.summary, "端口被占用")
        self.assertEqual(fail.to_dict()["error"], "端口被占用")

    def test_event_bus_pub_sub_and_isolation(self):
        bus = EventBus()
        seen = []

        def bad(_payload):
            raise RuntimeError("boom")

        def good(payload):
            seen.append(payload)

        bus.subscribe("topic.a", bad)
        bus.subscribe("topic.a", good)
        bus.subscribe("*", lambda p: seen.append(("star", p)))
        delivered = bus.emit("topic.a", 42)
        self.assertEqual(delivered, 2)
        self.assertEqual(seen, [42, ("star", 42)])
        bus.unsubscribe("topic.a", good)
        seen.clear()
        bus.emit("topic.a", 99)
        self.assertEqual(seen, [("star", 99)])

    def test_lifecycle_ordered_start_and_reverse_stop(self):
        lm = LifecycleManager()
        trace = []
        lm.register("a", on_start=lambda: trace.append("+a"), on_stop=lambda: trace.append("-a"), order=10)
        lm.register("b", on_start=lambda: trace.append("+b"), on_stop=lambda: (_ for _ in ()).throw(RuntimeError("x")), order=20)
        lm.register("c", on_start=lambda: trace.append("+c"), on_stop=lambda: trace.append("-c"), order=30)
        self.assertEqual(lm.registered_names(), ["a", "b", "c"])
        start_rep = lm.start_all()
        self.assertTrue(all(ok for _, ok, _ in start_rep))
        stop_rep = lm.stop_all()
        self.assertEqual([name for name, _, _ in stop_rep], ["c", "b", "a"])
        self.assertEqual(trace, ["+a", "+b", "+c", "-c", "-a"])


if __name__ == "__main__":
    unittest.main()
