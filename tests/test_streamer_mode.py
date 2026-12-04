# -*- coding: utf-8 -*-
"""直播模式离线单元测试（不污染真实 %LOCALAPPDATA%）。"""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

REPO_ROOT = Path(__file__).resolve().parents[1]
TOOLBOX_DIR = REPO_ROOT / "toolbox"
if str(TOOLBOX_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLBOX_DIR))
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

import backend


class StreamerConfigTest(unittest.TestCase):
    def test_native_caption_follows_streamer_switch(self):
        from risk import lobby_streamer, microclient_streamer
        with patch.object(lobby_streamer, "install", return_value={"variant": "prepared"}), \
             patch.object(microclient_streamer, "install") as native_install, \
             patch.object(microclient_streamer, "restore") as native_restore, \
             patch.object(backend, "streamer_load_config", return_value={
                 "enabled": False, "lobby_overlay": True,
                 "fake_name": "别名", "fake_server": "电信六区"}):
            backend.streamer_lobby_experiment(True)
            native_install.assert_not_called()
            native_restore.assert_called_once()

    def test_missing_lobby_cache_defers_variant_but_prepares_caption(self):
        from risk import lobby_streamer, microclient_streamer

        with tempfile.TemporaryDirectory() as directory, \
             patch.object(lobby_streamer, "install", side_effect=FileNotFoundError()), \
             patch.object(backend.P, "CACHE_DIR", directory), \
             patch.object(backend.P, "read_paras", return_value={
                 "lobbyFileName": "Lobby_missing.swf"}), \
             patch.object(backend, "streamer_load_config", return_value={
                 "enabled": True, "lobby_overlay": True,
                 "fake_name": "别名", "fake_server": "电信六区"}), \
             patch.object(microclient_streamer, "install") as caption:
            result = backend.streamer_lobby_experiment(True)
        self.assertTrue(result["pending"])
        caption.assert_called_once()

    def test_load_defaults_and_atomic_save(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            with patch.dict(os.environ, {"LOCALAPPDATA": tmpdir}):
                cfg_path = backend.streamer_config_path()
                self.assertEqual(cfg_path, Path(tmpdir) / "ssjj-toolbox" / "streamer_mode.json")
                self.assertFalse(cfg_path.exists())

                # 默认值
                defaults = backend.streamer_load_config()
                self.assertFalse(defaults["enabled"])
                self.assertEqual(defaults["fake_name"], "神秘玩家")
                self.assertTrue(defaults["lobby_overlay"])
                self.assertEqual(defaults["fake_server"], "")
                self.assertEqual(defaults["fake_team"], "")
                self.assertEqual(defaults["vip_level"], -1)
                self.assertEqual(backend.streamer_full_server("[联四]"), "联通四区")
                self.assertEqual(backend.streamer_full_server("电6"), "电信六区")

                # 原子写入 + 再次读取
                ok, saved = backend.streamer_save_config(True, "主播小号", False,
                                                         "电信一区", 17, "测试战队")
                self.assertTrue(ok)
                self.assertEqual(saved, {
                    "enabled": True,
                    "fake_name": "主播小号",
                    "fake_server": "电信一区",
                    "fake_team": "测试战队",
                    "vip_level": 17,
                    "lobby_overlay": False,
                })
                self.assertTrue(cfg_path.is_file())
                # 临时文件应已被 os.replace 替换，无残留
                self.assertFalse(cfg_path.with_suffix(".json.tmp").exists())
                # 确认 UTF-8 无 BOM 且非 ASCII 直写
                raw_bytes = cfg_path.read_bytes()
                self.assertFalse(raw_bytes.startswith(b"\xef\xbb\xbf"))
                raw_json = json.loads(raw_bytes.decode("utf-8"))
                self.assertEqual(raw_json["fake_name"], "主播小号")
                self.assertEqual(raw_json["fake_server"], "电信一区")
                self.assertEqual(raw_json["fake_team"], "测试战队")
                self.assertEqual(raw_json["vip_level"], 17)

                reloaded = backend.streamer_load_config()
                self.assertEqual(reloaded, saved)

                # 空昵称回落默认值
                ok2, saved2 = backend.streamer_save_config(False, "   ", True)
                self.assertTrue(ok2)
                self.assertEqual(saved2["fake_name"], "神秘玩家")
                self.assertFalse(saved2["enabled"])
                self.assertTrue(saved2["lobby_overlay"])
                self.assertEqual(saved2["vip_level"], -1)

                # 损坏 JSON 安全回落默认值
                cfg_path.write_text("{broken json", encoding="utf-8")
                corrupted = backend.streamer_load_config()
                self.assertEqual(corrupted, defaults)


class OneclickStreamerUiTest(unittest.TestCase):
    def test_oneclick_page_contains_streamer_controls(self):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PySide6.QtWidgets import QApplication
        from ui.pages.oneclick import OneclickPage

        app = QApplication.instance() or QApplication([])

        class _DummyApp:
            def run(self, fn, on_done=None, quiet=False):
                return None

        with tempfile.TemporaryDirectory() as tmpdir:
            with patch.dict(os.environ, {"LOCALAPPDATA": tmpdir}):
                dummy = _DummyApp()
                with patch.object(OneclickPage, "refresh", return_value=None), \
                     patch.object(OneclickPage, "_load_profile", return_value=None):
                    page = OneclickPage(dummy)

                # 验证 4 个核心控件存在
                self.assertTrue(hasattr(page, "chk_streamer_mode"))
                self.assertTrue(hasattr(page, "ed_streamer_name"))
                self.assertTrue(hasattr(page, "chk_streamer_lobby"))
                self.assertTrue(hasattr(page, "btn_streamer_apply"))
                self.assertTrue(hasattr(page, "cmb_streamer_server"))
                self.assertEqual(page.cmb_streamer_server.count(), len(__import__("quick_login").SERVERS) + 1)
                self.assertTrue(hasattr(page, "ed_streamer_team"))
                self.assertTrue(hasattr(page, "cmb_streamer_vip"))

                # 回填配置并触发保存联动
                page._sync_streamer_ui({
                    "enabled": False,
                    "fake_name": "测试昵称",
                    "fake_server": "电信六区",
                    "fake_team": "旧战队",
                    "lobby_overlay": True,
                })
                self.assertEqual(page.ed_streamer_name.text(), "测试昵称")
                self.assertEqual(page.badge_streamer.text(), "未开启")
                self.assertFalse(page.chk_streamer_mode.isChecked())

                page.cmb_streamer_server.setCurrentIndex(page.cmb_streamer_server.findData("电信六区"))

                page.ed_streamer_name.setText("实时主播ID")
                page.ed_streamer_team.setText("直播战队")
                with patch.object(page, "_streamer_lobby_experiment") as prepare_lobby:
                    page._save_streamer_config(source="auto")
                    prepare_lobby.assert_called_once_with(True)
                    page._save_streamer_config(source="apply")
                    self.assertEqual(prepare_lobby.call_count, 2)
                self.assertEqual(page.badge_streamer.text(), "已开启")

                saved = backend.streamer_load_config()
                self.assertTrue(saved["enabled"])
                self.assertEqual(saved["fake_name"], "实时主播ID")
                self.assertEqual(saved["fake_team"], "直播战队")
                self.assertEqual(saved["fake_server"], "电信六区")
                page.deleteLater()
                app.processEvents()


class StreamerPayloadSourceTest(unittest.TestCase):
    def test_streamer_mode_cs_key_symbols(self):
        cs_path = REPO_ROOT / "risk" / "payload" / "StreamerMode.cs"
        self.assertTrue(cs_path.is_file(), "缺少 C# 载荷源码: %s" % cs_path)
        src = cs_path.read_text(encoding="utf-8")
        for symbol in (
            "PostInitBasicInfo",
            "AllKillInfoDataHandler",
            "ParseChatXml",
            "Restore",
        ):
            self.assertIn(symbol, src, "StreamerMode.cs 缺少关键符号: %s" % symbol)


if __name__ == "__main__":
    unittest.main()
