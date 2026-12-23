# -*- coding: utf-8 -*-
"""v2.0.0 底层残留清理、代理基线校验与安装程序目录自动识别回归测试。"""
from __future__ import annotations

import hashlib
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "toolbox"))
sys.path.insert(0, str(ROOT / "installer"))

import cleanup
from risk import proxy_sync
import setup as installer_setup


class V2CleanupAndInstallerTest(unittest.TestCase):
    def test_baseline_binaries_match_v1_2_26(self):
        ok, detail = proxy_sync.canon_ok()
        self.assertTrue(ok, detail)
        pok, pdetail = proxy_sync.payload_canon_ok()
        self.assertTrue(pok, pdetail)
        exp_md5, exp_sz = proxy_sync.expected_hid_digest()
        self.assertEqual(len(exp_md5), 32)
        self.assertGreater(exp_sz, 0)

    def test_clean_local_abnormal_preserves_user_configs(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            # 异常旧版文件
            (root / "risk_hard.txt").write_text("on", encoding="utf-8")
            (root / "gg_mode.txt").write_text("relay", encoding="utf-8")
            (root / "drop_rejoin.txt").write_text("1", encoding="utf-8")
            (root / "risk_payload").mkdir()
            (root / "risk_payload" / "old.dll").write_bytes(b"old")
            # 正式功能与正常用户配置（必须保留：含 v2.0.1+ 驱动开关）
            (root / "driver_on.txt").write_text("on", encoding="utf-8")
            (root / "skin_swap.json").write_text('{"enabled": true, "rules": []}', encoding="utf-8")
            (root / "streamer_mode.json").write_text('{"enabled": false}', encoding="utf-8")

            before = cleanup.scan_environment(battle_dirs=[], data_dir=root)
            self.assertFalse(before["clean"])
            self.assertIn("risk_hard.txt", before["abnormal_local"])
            self.assertIn("risk_payload/", before["abnormal_local"])
            self.assertNotIn("driver_on.txt", before["abnormal_local"])

            res = cleanup.clean_local_abnormal_files(data_dir=root)
            self.assertGreaterEqual(len(res["removed_files"]), 3)
            self.assertEqual(len(res["removed_dirs"]), 1)
            self.assertTrue((root / "driver_on.txt").is_file())
            self.assertTrue((root / "skin_swap.json").is_file())
            self.assertTrue((root / "streamer_mode.json").is_file())

            after = cleanup.scan_environment(battle_dirs=[], data_dir=root)
            self.assertTrue(after["clean"])

    def test_clean_battle_leftovers_removes_conflicts_and_bad_hid(self):
        with tempfile.TemporaryDirectory() as td:
            bdir = Path(td) / "10_64"
            bdir.mkdir()
            (bdir / "version.dll").write_bytes(b"legacy")
            (bdir / ".hid.dat").write_bytes(b"leftover")
            (bdir / "hid.dll").write_bytes(b"corrupted-wrong-version")

            res = cleanup.clean_battle_leftovers(
                battle_dirs=[bdir],
                remove_mismatched_hid=True,
                remove_all_hid=False,
            )
            self.assertEqual(len(res["removed"]), 3)
            self.assertFalse((bdir / "version.dll").exists())
            self.assertFalse((bdir / ".hid.dat").exists())
            self.assertFalse((bdir / "hid.dll").exists())

            # 写入真实基线 hid.dll 后不应被误删
            canon = proxy_sync.canonical()
            (bdir / "hid.dll").write_bytes(canon.read_bytes())
            res2 = cleanup.clean_battle_leftovers(
                battle_dirs=[bdir],
                remove_mismatched_hid=True,
                remove_all_hid=False,
            )
            self.assertEqual(res2["removed"], [])
            self.assertTrue((bdir / "hid.dll").is_file())

    def test_installer_normalize_game_dir(self):
        with tempfile.TemporaryDirectory() as td:
            game = Path(td) / "SSJJ-4399"
            (game / "MicroClient64").mkdir(parents=True)
            (game / "WDlauncher.exe").write_bytes(b"MZ")
            (game / "MicroClient64" / "MicroClient.exe").write_bytes(b"MZ")
            (game / "battle" / "10_64").mkdir(parents=True)

            self.assertEqual(installer_setup.normalize_game_dir(game), game.resolve())
            self.assertEqual(
                installer_setup.normalize_game_dir(game / "WDlauncher.exe"),
                game.resolve(),
            )
            self.assertEqual(
                installer_setup.normalize_game_dir(game / "MicroClient64" / "MicroClient.exe"),
                game.resolve(),
            )
            self.assertEqual(
                installer_setup.normalize_game_dir(game / "battle" / "10_64"),
                game.resolve(),
            )

    def test_proxy_watcher_start_and_stop(self):
        t = proxy_sync.start_watcher(interval=30.0)
        self.assertIsNotNone(t)
        self.assertTrue(t.is_alive())
        proxy_sync.stop_watcher(timeout=2.0)
        self.assertFalse(t.is_alive())

    def test_proxy_sync_skips_active_battle_dir(self):
        from unittest.mock import patch
        with tempfile.TemporaryDirectory() as td:
            active_dir = Path(td) / "5_64"
            idle_dir = Path(td) / "10_64"
            active_dir.mkdir()
            idle_dir.mkdir()
            with patch("risk.proxy.battle_dirs", return_value=[str(active_dir), str(idle_dir)]), \
                 patch("risk.guard.active_battle_dirs", return_value=[str(active_dir)]):
                res = proxy_sync.sync_all(force=True)
            self.assertTrue(res["ok"])
            self.assertFalse((active_dir / "hid.dll").exists())
            self.assertTrue((idle_dir / "hid.dll").is_file())
            self.assertEqual(len(res["skipped_active"]), 1)


if __name__ == "__main__":
    unittest.main()
