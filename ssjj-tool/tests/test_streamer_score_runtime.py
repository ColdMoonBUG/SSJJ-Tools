"""Exercise the actual streamer scoreboard logic against a late-loaded fake game assembly."""
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from xml.sax.saxutils import escape


ROOT = Path(__file__).resolve().parents[1]
GAME = r"""
using System.Collections.Generic;
public class Row {
    public int Id { get; set; }
    public string PlayerName { get; set; }
    public bool PlayerNameSpecified { get; set; }
    public string TeamName { get; set; }
    public bool TeamNameSpecified { get; set; }
}
public class Packet { public List<Row> List { get; set; } = new List<Row>(); }
public class Kill {
    public int KillPlayerId { get; set; }
    public int BeKillPlayerId { get; set; }
    public string KillPlayerName { get; set; }
    public string BeKillPlayerName { get; set; }
    public string ConnectPlayerName { get; set; }
}
public class LastMvpData {
    public string KillPlayerName { get; set; }
    public string DamagePlayerName { get; set; }
    public string RelivePlayerName { get; set; }
}
public class GroupBestKillData {
    public string Ace1 { get; set; }
    public string Ace2 { get; set; }
    public string Ace3 { get; set; }
    public string BestKill { get; set; }
}
public class Info {
    public List<Row> All = new List<Row>();
    public Dictionary<string, int> VipLevels = new Dictionary<string, int>();
}
public class BasicData { public string PlayerName { get; set; } public string DName { get; set; } }
public class Basic { public BasicData Current = new BasicData(); }
public class Player { public bool isMyPlayer { get; set; } public Basic basicInfo { get; set; } = new Basic(); }
public class PlayerCtx { public Player myPlayerEntity { get; set; } = new Player(); }
public class BattleCtx { public Info playerInfo { get; set; } = new Info(); }
public class Contexts {
    public static Contexts sharedInstance { get; set; } = new Contexts();
    public PlayerCtx player { get; set; } = new PlayerCtx();
    public BattleCtx battleRoom { get; set; } = new BattleCtx();
}
"""

HARNESS = r"""
using System;
using System.Collections;
using System.Reflection;
namespace System.Configuration.Internal {
    internal static class Loader { public static void Log(string text) { } }
    internal static class RoleMod { public static void ApplyToPlayerBasicInfo(object current, bool isMyPlayer) { } }
    internal static class WeaponSwapper {
        public static int LocalId;
        public static int GetLocalPlayerId() { return LocalId; }
    }
}
public static class Program {
    static readonly Type Mode = typeof(System.Configuration.Internal.StreamerMode);
    const BindingFlags Private = BindingFlags.Static | BindingFlags.NonPublic;
    static object Call(string method, params object[] args) => Mode.GetMethod(method, Private).Invoke(null, args);
    static void Set(string field, object value) => Mode.GetField(field, Private).SetValue(null, value);
    static object Field(string field) => Mode.GetField(field, Private).GetValue(null);
    static object Prop(object obj, string property) => obj.GetType().GetProperty(property).GetValue(obj);
    static object Make(Type type, int id, string name, bool specified) {
        object row = Activator.CreateInstance(type);
        type.GetProperty("Id").SetValue(row, id);
        type.GetProperty("PlayerName").SetValue(row, name);
        type.GetProperty("PlayerNameSpecified").SetValue(row, specified);
        type.GetProperty("TeamName").SetValue(row, id == 42 ? "real team" : "other team");
        type.GetProperty("TeamNameSpecified").SetValue(row, specified);
        return row;
    }
    static void Require(bool condition, string message) { if (!condition) throw new Exception(message); }
    public static void Main(string[] args) {
        string[,] regions = {
            {"双线一区", "双1"}, {"电信一区", "电1"}, {"联通一区", "联1"},
            {"电信二区", "电2"}, {"联通二区", "联2"}, {"电信三区", "电3"},
            {"电信四区", "电4"}, {"联通三区", "联3"}, {"电信五区", "电5"},
            {"联通四区", "联4"}, {"电信六区", "电6"}, {"双线二区", "双2"},
            {"电信七区", "电7"}, {"联通五区", "联5"}, {"电信八区", "电8"},
            {"联通六区", "联6"}, {"双线三区", "双3"}, {"双线四区", "双4"},
            {"双线五区", "双5"}, {"双线七区", "双7"},
        };
        for (int i = 0; i < regions.GetLength(0); i++)
            Require((string)Call("ShortServerName", regions[i, 0]) == regions[i, 1],
                    "login region shorthand mismatch: " + regions[i, 0]);
        Call("EnsureContextsReflection");
        Require(!(bool)Field("_contextsResolved"), "missing game assembly was cached as resolved");
        Assembly game = Assembly.LoadFrom(args[0]);
        Call("EnsureContextsReflection");
        Require((bool)Field("_contextsResolved"), "late-loaded game context was not resolved");

        Type contextType = game.GetType("Contexts"), rowType = game.GetType("Row");
        object ctx = contextType.GetProperty("sharedInstance").GetValue(null);
        object info = Prop(Prop(ctx, "battleRoom"), "playerInfo");
        IList all = (IList)info.GetType().GetField("All").GetValue(info);
        var vips = (System.Collections.Generic.Dictionary<string, int>)info.GetType().GetField("VipLevels").GetValue(info);
        vips["actual"] = 4;
        object mine = Make(rowType, 42, "actual", true);
        object other = Make(rowType, 43, "other", true);
        all.Add(mine); all.Add(other);
        Set("_enabled", true); Set("_fakeName", "alias"); Set("_fakeVipLevel", 17);
        Set("_fakeServer", "电1"); Set("_fakeTeam", "stream team");
        Set("_lastCheckTick", Environment.TickCount);

        object player = Prop(Prop(ctx, "player"), "myPlayerEntity");
        player.GetType().GetProperty("isMyPlayer").SetValue(player, true);
        object current = Prop(player, "basicInfo").GetType().GetField("Current").GetValue(Prop(player, "basicInfo"));
        current.GetType().GetProperty("PlayerName").SetValue(current, "actual");
        current.GetType().GetProperty("DName").SetValue(current, "[联一]");
        Call("ResolvePlayerMembers", player.GetType());
        System.Configuration.Internal.WeaponSwapper.LocalId = 0;
        Call("ProcessLocalPlayerEntity", player);
        Require((string)Prop(current, "DName") == "[电1]", "battle server abbreviation did not update");
        Require((string)Prop(current, "PlayerName") == "[电1]alias", "entity player name lost server prefix");
        Require((string)Prop(mine, "PlayerName") == "actual", "unknown ID modified a scoreboard row");
        System.Configuration.Internal.WeaponSwapper.LocalId = 42;
        Set("_scoreSyncAttempted", false);
        Call("ProcessLocalPlayerEntity", player);
        Require((string)Prop(mine, "PlayerName") == "[电1]alias", "late ID did not add server prefix");
        Require((string)Prop(current, "PlayerName") == (string)Prop(mine, "PlayerName"), "Tab self highlight name mismatch");
        Require((string)Prop(other, "PlayerName") == "other", "another player's name was modified");
        Require((string)Prop(mine, "TeamName") == "stream team", "local team was not updated");
        Require((string)Prop(other, "TeamName") == "other team", "another player's team was modified");
        Set("_fakeServer", "[双一]"); Set("_fakeTeam", "new team");
        Call("ProcessLocalPlayerEntity", player);
        Call("UpdateBattleRoomScoreName", "alias");
        Require((string)Prop(current, "DName") == "[双1]", "server did not hot update");
        Require((string)Prop(current, "PlayerName") == "[双1]alias", "entity player name did not hot update");
        Require((string)Prop(mine, "PlayerName") == "[双1]alias", "score prefix did not hot update");
        Require((string)Prop(mine, "TeamName") == "new team", "team did not hot update");
        Require(vips["[双1]alias"] == 17 && vips["actual"] == 4, "VIP icon level did not update locally");
        Set("_fakeVipLevel", 18);
        Call("EnsureVipLevelSynced", "alias");
        Require(vips["[双1]alias"] == 18, "VIP icon level did not hot update");
        Call("CleanupSyncedVipLevel");
        Require(!vips.ContainsKey("[双1]alias") && vips["actual"] == 4, "VIP icon level was not restored");

        rowType.GetProperty("PlayerName").SetValue(mine, "actual");
        Type packetType = game.GetType("Packet");
        object packet = Activator.CreateInstance(packetType);
        ((IList)Prop(packet, "List")).Add(Make(rowType, 42, "", false));
        Call("ResolveAllKillMembers", packetType);
        Set("_lastCheckTick", Environment.TickCount);
        Call("ProcessAllKillInfoData", packet);
        Require((string)Prop(mine, "PlayerName") == "[双1]alias", "incremental packet retained old real name");
        Require((string)Prop(other, "PlayerName") == "other", "incremental packet modified another player");
        object specifiedPacket = Activator.CreateInstance(packetType);
        object incoming = Make(rowType, 42, "actual", true);
        ((IList)Prop(specifiedPacket, "List")).Add(incoming);
        Call("ProcessAllKillInfoData", specifiedPacket);
        Require((string)Prop(incoming, "PlayerName") == "[双1]alias", "new score packet lost server prefix");
        Require((string)Prop(incoming, "TeamName") == "new team", "new score packet retained real team");
        Type killType = game.GetType("Kill");
        object kill = Activator.CreateInstance(killType);
        killType.GetProperty("KillPlayerId").SetValue(kill, 42);
        killType.GetProperty("BeKillPlayerId").SetValue(kill, 43);
        killType.GetProperty("KillPlayerName").SetValue(kill, "actual");
        killType.GetProperty("BeKillPlayerName").SetValue(kill, "other");
        killType.GetProperty("ConnectPlayerName").SetValue(kill, "actual");
        var applyKill = Mode.GetMethod("ApplyToKillData", BindingFlags.Public | BindingFlags.Static);
        applyKill.Invoke(null, new object[] {kill, 42});
        Require((string)Prop(kill, "KillPlayerName") == "[双1]alias", "kill feed killer lost server prefix");
        Require((string)Prop(kill, "BeKillPlayerName") == "other", "kill feed changed another player");
        Require((string)Prop(kill, "ConnectPlayerName") == "[双1]alias", "kill feed assist lost server prefix");
        applyKill.Invoke(null, new object[] {kill, 42});
        Require((string)Prop(kill, "KillPlayerName") == "[双1]alias", "kill feed duplicated server prefix");
        killType.GetProperty("KillPlayerId").SetValue(kill, 43);
        killType.GetProperty("BeKillPlayerId").SetValue(kill, 42);
        killType.GetProperty("KillPlayerName").SetValue(kill, "other");
        killType.GetProperty("BeKillPlayerName").SetValue(kill, "actual");
        Set("_fakeServer", "电信六区");
        applyKill.Invoke(null, new object[] {kill, 42});
        Require((string)Prop(kill, "KillPlayerName") == "other", "victim feed changed another player");
        Require((string)Prop(kill, "BeKillPlayerName") == "[电6]alias", "victim feed lost server prefix");
        Require((string)Prop(current, "PlayerName") == (string)Prop(kill, "BeKillPlayerName"),
                "StrokeAnalysisModel Get_uiMyPlayer_PlayerName mismatch (causes Robot9527)");
        var resolveName = Mode.GetMethod("ResolveDisplayName", BindingFlags.Public | BindingFlags.Static);
        Require((string)resolveName.Invoke(null, new object[] {"actual"}) == "[电6]alias", "streak notice lost server prefix");
        Require((string)resolveName.Invoke(null, new object[] {"[电6]alias"}) == "[电6]alias", "streak notice duplicated server prefix");
        Type mvpType = game.GetType("LastMvpData");
        object mvp = Activator.CreateInstance(mvpType);
        mvpType.GetProperty("KillPlayerName").SetValue(mvp, "actual");
        mvpType.GetProperty("DamagePlayerName").SetValue(mvp, "other");
        Call("RewriteBestKillData", mvp, 0);
        Require((string)Prop(mvp, "KillPlayerName") == "[电6]alias", "best kill retained real name");
        Require((string)Prop(mvp, "DamagePlayerName") == "other", "best kill changed another player");
        Type groupType = game.GetType("GroupBestKillData");
        object group = Activator.CreateInstance(groupType);
        groupType.GetProperty("Ace1").SetValue(group, "other");
        groupType.GetProperty("BestKill").SetValue(group, "actual");
        Call("RewriteBestKillData", group, 1);
        Require((string)Prop(group, "BestKill") == "[电6]alias", "group best kill retained real name");
        Require((string)Prop(group, "Ace1") == "other", "group best kill changed another player");
        Set("_enabled", false);
        Call("RestoreInMemoryNames");
        Require((string)Prop(current, "PlayerName") == "actual", "entity player name did not restore");
        Require((string)Prop(current, "DName") == "[联一]", "server did not restore");
        Require((string)Prop(mine, "TeamName") == "real team", "team did not restore");
        Require((string)Prop(other, "TeamName") == "other team", "restore modified another player");

        // Cross-server room with empty _fakeServer and empty DName inherits [区服] tag from _realLocalName.
        Set("_realLocalName", ""); Set("_realLocalServer", ""); Set("_realLocalServerCaptured", false);
        Set("_fakeServer", ""); Set("_enabled", true); Set("_fakeName", "alias");
        current.GetType().GetProperty("PlayerName").SetValue(current, "[联2]actual");
        current.GetType().GetProperty("DName").SetValue(current, "");
        Call("ProcessLocalPlayerEntity", player);
        Require((string)Prop(current, "PlayerName") == "[联2]alias", "cross-server empty fake_server lost leading tag");
        killType.GetProperty("BeKillPlayerName").SetValue(kill, "[联2]actual");
        applyKill.Invoke(null, new object[] {kill, 42});
        Require((string)Prop(kill, "BeKillPlayerName") == "[联2]alias", "cross-server victim feed lost leading tag");
        Require((string)Prop(current, "PlayerName") == (string)Prop(kill, "BeKillPlayerName"),
                "cross-server StrokeAnalysisModel name mismatch");
        Console.WriteLine("streamer scoreboard runtime checks passed");
    }
}
"""


class StreamerScoreRuntimeTest(unittest.TestCase):
    @unittest.skipUnless(shutil.which("dotnet"), "dotnet SDK required")
    def test_late_context_and_delayed_local_id(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            fake = root / "fake"
            main = root / "main"
            fake.mkdir()
            main.mkdir()
            (fake / "fake.csproj").write_text(
                '<Project Sdk="Microsoft.NET.Sdk"><PropertyGroup>'
                '<TargetFramework>net8.0</TargetFramework></PropertyGroup></Project>', encoding="utf-8")
            (fake / "Game.cs").write_text(GAME, encoding="utf-8")
            streamer = escape(str(ROOT / "risk" / "payload" / "StreamerMode.cs"))
            chat_mute = escape(str(ROOT / "risk" / "payload" / "ChatMute.cs"))
            (main / "main.csproj").write_text(
                '<Project Sdk="Microsoft.NET.Sdk"><PropertyGroup>'
                '<TargetFramework>net8.0</TargetFramework><OutputType>Exe</OutputType>'
                '</PropertyGroup><ItemGroup><Compile Include="' + streamer +
                '" Link="StreamerMode.cs" /><Compile Include="' + chat_mute +
                '" Link="ChatMute.cs" /></ItemGroup></Project>', encoding="utf-8")
            (main / "Program.cs").write_text(HARNESS, encoding="utf-8")
            for project in (fake, main):
                result = subprocess.run(["dotnet", "build", "--nologo", "-v:q"], cwd=project,
                                        capture_output=True, text=True, encoding="utf-8",
                                        errors="replace", timeout=90)
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            result = subprocess.run(
                ["dotnet", str(main / "bin" / "Debug" / "net8.0" / "main.dll"),
                 str(fake / "bin" / "Debug" / "net8.0" / "fake.dll")],
                capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertIn("runtime checks passed", result.stdout)
