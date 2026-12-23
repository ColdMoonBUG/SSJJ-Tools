# -*- coding: utf-8 -*-
"""对局发言屏蔽功能单元测试（配置持久化 + UI + C# 运行时过滤验证）。"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from xml.sax.saxutils import escape

REPO_ROOT = Path(__file__).resolve().parents[1]
TOOLBOX_DIR = REPO_ROOT / "toolbox"
if str(TOOLBOX_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLBOX_DIR))
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

import backend
import chat_mute


CS_HARNESS = r"""
using System;
using System.Collections.Generic;
using System.IO;
using System.Text;

namespace System.Configuration.Internal {
    internal static class Loader { public static void Log(string text) { } }
}

public class ChatHistroyData {
    public string SenderName;
    public string SenderBody;
    public int MsgType;
}

public static class Program {
    static void Require(bool cond, string msg) {
        if (!cond) throw new Exception("FAIL: " + msg);
    }

    public static void Main(string[] args) {
        string cfgPath = args[0];

        // 1. JSON 字符串数组与 Unicode 转义解析
        string[] arr = System.Configuration.Internal.ChatMute.ExtractJsonStringArray(
            "{\"enabled\":true,\"muted_players\":[\"\\u5f20\\u4e09\",\"[电6]喷子哥\",\"Bad\\\"Guy\"]}",
            "muted_players");
        Require(arr.Length == 3, "expected 3 parsed items, got " + arr.Length);
        Require(arr[0] == "张三", "unicode unescape mismatch: " + arr[0]);
        Require(arr[1] == "[电6]喷子哥", "chinese item mismatch: " + arr[1]);
        Require(arr[2] == "Bad\"Guy", "escaped quote mismatch: " + arr[2]);

        // 2. 名称匹配规则（区服前缀兼容）
        string[] list = new[] { "张三", "[电6]李四" };
        Require(System.Configuration.Internal.ChatMute.IsNameMuted("张三", list), "exact bare match");
        Require(System.Configuration.Internal.ChatMute.IsNameMuted("[电6]张三", list), "bare mute matches tagged sender");
        Require(System.Configuration.Internal.ChatMute.IsNameMuted("[联1]张三", list), "bare mute matches other server tag");
        Require(System.Configuration.Internal.ChatMute.IsNameMuted("[电6]李四", list), "exact tagged match");
        Require(System.Configuration.Internal.ChatMute.IsNameMuted("李四", list), "tagged mute matches bare sender");
        Require(!System.Configuration.Internal.ChatMute.IsNameMuted("[联1]李四", list), "tagged mute must not match different server");
        Require(!System.Configuration.Internal.ChatMute.IsNameMuted("路人甲", list), "unmuted player must pass");

        // 3. 配置热加载与 ShouldBlockParsedChat 行为
        File.WriteAllText(cfgPath,
            "{\"enabled\":true,\"muted_players\":[\"张三\",\"[电6]李四\"]}",
            new UTF8Encoding(false));
        System.Configuration.Internal.ChatMute.ReloadConfigFromPath(cfgPath);

        var mutedMsg = new ChatHistroyData { SenderName = "[电6]张三", SenderBody = "hello" };
        Require(System.Configuration.Internal.ChatMute.ShouldBlockParsedChat(mutedMsg, "<message/>"),
            "muted player chat should be blocked");

        var normalMsg = new ChatHistroyData { SenderName = "[电6]队友A", SenderBody = "gg" };
        Require(!System.Configuration.Internal.ChatMute.ShouldBlockParsedChat(normalMsg, "<message/>"),
            "normal player chat should not be blocked");

        var sysMsg = new ChatHistroyData { SenderName = "", SenderBody = "连杀通报" };
        Require(!System.Configuration.Internal.ChatMute.ShouldBlockParsedChat(sysMsg, "<message type=\"hononary1\"/>"),
            "system broadcast with empty SenderName must not be blocked");

        // 4. 关闭总开关后立即放行
        File.WriteAllText(cfgPath,
            "{\"enabled\":false,\"muted_players\":[\"张三\"]}",
            new UTF8Encoding(false));
        System.Configuration.Internal.ChatMute.ReloadConfigFromPath(cfgPath);
        Require(!System.Configuration.Internal.ChatMute.ShouldBlockParsedChat(mutedMsg, "<message/>"),
            "disabled chat mute must not block");

        // 5. 直播模式名称/区服映射：先记录真实名，再启用伪装并刷新，不应同时出现两个玩家
        System.Configuration.Internal.ChatMute.DisplayNameResolver = null;
        var realMsg = new ChatHistroyData { SenderName = "[电6]真实玩家", SenderBody = "hi" };
        System.Configuration.Internal.ChatMute.ShouldBlockParsedChat(realMsg, "<message/>");
        System.Configuration.Internal.ChatMute.DisplayNameResolver =
            s => (s == "[电6]真实玩家" || s == "真实玩家") ? "[双7]神秘玩家" : s;
        System.Configuration.Internal.ChatMute.ShouldBlockParsedChat(realMsg, "<message/>");
        var obsField = typeof(System.Configuration.Internal.ChatMute).GetField(
            "_observedOrder", System.Reflection.BindingFlags.NonPublic | System.Reflection.BindingFlags.Static);
        var obs = (System.Collections.Generic.List<string>)obsField.GetValue(null);
        Require(!obs.Contains("[电6]真实玩家") && !obs.Contains("真实玩家"),
            "real player name/server must not remain after streamer masking");
        Require(obs.Contains("[双7]神秘玩家"),
            "masked streamer name/server must be present");

        Console.WriteLine("chat mute runtime checks passed");
    }
}
"""


class ChatMuteConfigTest(unittest.TestCase):
    def test_load_add_remove_clear_and_recent_players(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            with patch.dict(os.environ, {"LOCALAPPDATA": tmpdir}):
                self.assertEqual(chat_mute.config_path(), Path(tmpdir) / "ssjj-toolbox" / "chat_mute.json")
                self.assertEqual(backend.chat_mute_load(), {"enabled": False, "muted_players": []})

                # 首次添加自动启用
                ok, _msg, st = backend.chat_mute_add("  [电6]张三  ")
                self.assertTrue(ok)
                self.assertTrue(st["enabled"])
                self.assertEqual(st["muted_players"], ["[电6]张三"])

                # 重复添加（忽略大小写）被拒绝
                ok_dup, _msg_dup, _st_dup = backend.chat_mute_add("[电6]张三")
                self.assertFalse(ok_dup)

                # 添加第二名玩家
                ok2, _, st2 = backend.chat_mute_add("PlayerOne")
                self.assertTrue(ok2)
                self.assertEqual(st2["muted_players"], ["[电6]张三", "PlayerOne"])

                # 暂停总开关但保留名单
                st_off = backend.chat_mute_set_enabled(False)
                self.assertFalse(st_off["enabled"])
                self.assertEqual(len(st_off["muted_players"]), 2)

                # 移除单人
                ok_rm, _, st_rm = backend.chat_mute_remove("playerone")
                self.assertTrue(ok_rm)
                self.assertEqual(st_rm["muted_players"], ["[电6]张三"])

                # 清空名单
                st_clr = backend.chat_mute_clear()
                self.assertEqual(st_clr["muted_players"], [])

                # 损坏 JSON 安全回落
                chat_mute.config_path().write_text("{broken", encoding="utf-8")
                self.assertEqual(backend.chat_mute_load(), {"enabled": False, "muted_players": []})

                # 读取对局玩家列表
                chat_mute.players_path().write_text(
                    json.dumps({"players": ["[电6]路人A", "路人B", "[电6]路人A"]}, ensure_ascii=False),
                    encoding="utf-8",
                )
                self.assertEqual(backend.chat_mute_recent_players(), ["[电6]路人A", "路人B"])


class ChatMuteUiTest(unittest.TestCase):
    def test_streamer_page_chat_mute_controls(self):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PySide6.QtWidgets import QApplication
        from ui.pages.streamer import StreamerPage

        app = QApplication.instance() or QApplication([])

        class _DummyApp:
            def run(self, fn, on_done=None, quiet=False):
                res = fn(None)
                if on_done is not None:
                    on_done(res)
                return None

            def notify(self, _msg):
                pass

        with tempfile.TemporaryDirectory() as tmpdir:
            with patch.dict(os.environ, {"LOCALAPPDATA": tmpdir}):
                chat_mute.players_path().parent.mkdir(parents=True, exist_ok=True)
                chat_mute.players_path().write_text(
                    json.dumps({"players": ["[电6]本局玩家A"]}, ensure_ascii=False),
                    encoding="utf-8",
                )
                page = StreamerPage(_DummyApp())
                page.refresh()

                self.assertEqual(page.lst_muted.count(), 0)
                self.assertEqual(page.cmb_battle_players.currentData(), "[电6]本局玩家A")

                # 手动输入屏蔽
                page.ed_mute_name.setText("喷子甲")
                page._chat_mute_add_from_input()
                self.assertEqual(page.lst_muted.count(), 1)
                self.assertTrue(page.chk_chat_mute.isChecked())

                # 从本局玩家下拉一键屏蔽
                page._chat_mute_add_from_picker()
                self.assertEqual(page.lst_muted.count(), 2)

                # 移除选中
                page.lst_muted.setCurrentRow(0)
                page._chat_mute_remove_selected()
                self.assertEqual(page.lst_muted.count(), 1)
                self.assertEqual(page.lst_muted.item(0).text(), "[电6]本局玩家A")

                # 清空
                page._chat_mute_clear()
                self.assertEqual(page.lst_muted.count(), 0)

                page.deleteLater()
                app.processEvents()


class ChatMuteRuntimeTest(unittest.TestCase):
    @unittest.skipUnless(shutil.which("dotnet"), "dotnet SDK required")
    def test_chat_mute_cs_runtime_logic(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            chat_mute_cs = escape(str(REPO_ROOT / "risk" / "payload" / "ChatMute.cs"))
            (root / "test.csproj").write_text(
                '<Project Sdk="Microsoft.NET.Sdk"><PropertyGroup>'
                '<TargetFramework>net8.0</TargetFramework><OutputType>Exe</OutputType>'
                '</PropertyGroup><ItemGroup><Compile Include="' + chat_mute_cs +
                '" Link="ChatMute.cs" /></ItemGroup></Project>',
                encoding="utf-8",
            )
            (root / "Program.cs").write_text(CS_HARNESS, encoding="utf-8")
            build = subprocess.run(
                ["dotnet", "build", "--nologo", "-v:q"],
                cwd=root,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=90,
            )
            self.assertEqual(build.returncode, 0, build.stdout + build.stderr)
            cfg_file = root / "chat_mute.json"
            run = subprocess.run(
                ["dotnet", str(root / "bin" / "Debug" / "net8.0" / "test.dll"), str(cfg_file)],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=30,
            )
            self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
            self.assertIn("chat mute runtime checks passed", run.stdout)


if __name__ == "__main__":
    unittest.main()
