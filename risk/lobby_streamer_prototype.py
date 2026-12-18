"""Build an isolated AIR lobby streamer-mode experiment.

This module does not install the result or change the running lobby.  The
generated SWF is an experiment until its AIR sandbox and refresh behaviour
have been verified in a running client.
"""
import argparse
import json
import os
import subprocess
import tempfile
from pathlib import Path


_PORTRAIT = "lobby.view.main.SubNewPlayerProtrait"
_ROOM = "lobby.view.room.TeamCellRenderer"
_MAIN = "lobby.view.main.MainMediator"
_CHAR = "lobby.view.charinfo.CharDataMediator"
_JOIN_ROOM = "lobby.controller.UserJoinRoomCommand"
_JOIN_GLOBAL_ROOM = "globalRoom.controller.room.UserJoinGRoomCommand"
_REPORT_CLASSES = (
    ("lobby.view.report.NewBattleReportItem", "_loc4_"),
    ("lobby.view.report.DeathMatchItem", "_loc3_"),
    ("globalRoom.view.report.NewBattleReportItem", "_loc3_"),
    ("globalRoom.view.report.DeathMatchItem", "_loc3_"),
)

_IMPORTS = """   import flash.events.Event;
   import flash.utils.getTimer;
"""

_HELPER = """
      private var streamerNext:int = 0;
      private function streamerName(original:String) : String
      {
         var cfg:Object = streamerDisplayConfig();
         if(cfg && cfg.enabled && cfg.lobby_overlay && cfg.fake_name) return String(cfg.fake_name);
         return original;
      }
"""

_PORTRAIT_HELPER = """
      public static var streamerSharedCfg:Object = null;
      private var streamerInfo:UserInfo;
      private var streamerOriginalRank:String = "";
      private function streamerUpdate(e:Event) : void
      {
         if(getTimer() < streamerNext || !streamerInfo || !playerNameTF) return;
         streamerNext = getTimer() + 500;
         playerNameTF.text = "Lv:" + streamerInfo.lv + " " + SensitiveWordFilter.replaceSensitiveWord(streamerName(streamerInfo.playerName));
         if(rankTf) rankTf.text = SensitiveWordFilter.replaceSensitiveWord(streamerBracketedTeam(streamerOriginalRank));
      }
"""

_ROOM_HELPER = """
      private var streamerShownVip:int = -999;
      private function streamerUpdate(e:Event) : void
      {
         if(getTimer() < streamerNext || !_data || !_data.isSelf || !playerName) return;
         streamerNext = getTimer() + 500;
         var shownVip:int = streamerVip(int(_data.vipLv));
         if(shownVip != streamerShownVip)
         {
            streamerShownVip = shownVip;
            vipIcon.removeChildren();
            if(shownVip > 0) vipIcon.addChild(new MainAssets["VIP_1_" + shownVip]());
         }
         var name:String = streamerName(_data.playerName);
         if(ProxyUtils.instance.channelsProxy.isNewGlobalChannel())
         {
            name = name.charAt(0).split("&").join("&amp;").split("<").join("&lt;").split(">").join("&gt;");
            playerName.htmlText = "<font color='#ffffff'><font color='#C53F53'>[" + _data.countryName + "]</font>" + name + "*****</font>";
         }
         else
         {
            name = name.split("&").join("&amp;").split("<").join("&lt;").split(">").join("&gt;");
            var server:String = streamerServer(_data.dName);
            var text:String = server.length ? "<font color='#00ff00'>[" + server + "]</font>" + name : name;
            playerName.htmlText = "<font color='#ffffff'>" + SensitiveWordFilter.replaceSensitiveWord(text) + "</font>";
         }
         var team:String = streamerTeam(_data.teamName);
         if(team.length)
         {
            team = team.split("&").join("&amp;").split("<").join("&lt;").split(">").join("&gt;");
            teamNameLb.htmlText = "<font color='#7FF6F2' size='10'>[" + SensitiveWordFilter.replaceSensitiveWord(team) + "]</font>";
            playerName.y = 16;
         }
         else
         {
            teamNameLb.text = "";
            playerName.y = 12;
         }
      }
"""

_DISPLAY_HELPER = """
      private static var streamerCachedCfg:Object = null;
      private static var streamerNextFetch:Number = 0;
      private static var streamerLoader:Object = null;
      private static function streamerOnLoad(e:Object) : void
      {
         try
         {
            if(streamerLoader && streamerLoader.data)
            {
               var parsed:Object = JSON.parse(String(streamerLoader.data));
               if(parsed)
               {
                  streamerCachedCfg = parsed;
                  try
                  {
                     var holder:Class = getDefinitionByName("lobby.view.main::SubNewPlayerProtrait") as Class;
                     if(holder) holder["streamerSharedCfg"] = parsed;
                  }
                  catch(ignored:Error) {}
               }
            }
         }
         catch(err:Error) {}
         streamerLoader = null;
      }
      private static function streamerOnErr(e:Object) : void
      {
         streamerLoader = null;
      }
      private function streamerDisplayConfig() : Object
      {
         try
         {
            var holder:Class = getDefinitionByName("lobby.view.main::SubNewPlayerProtrait") as Class;
            if(holder && holder["streamerSharedCfg"])
               streamerCachedCfg = holder["streamerSharedCfg"];
         }
         catch(ignored:Error) {}
         var now:Number = new Date().time;
         if(streamerLoader == null && now >= streamerNextFetch)
         {
            streamerNextFetch = now + 1500;
            try
            {
               var loaderClass:Class = getDefinitionByName("flash.net::URLLoader") as Class;
               var reqClass:Class = getDefinitionByName("flash.net::URLRequest") as Class;
               var endpoint:String = (CONFIG_PATH).split("|")[0];
               var loader:Object = new loaderClass();
               loader.addEventListener("complete",streamerOnLoad);
               loader.addEventListener("ioError",streamerOnErr);
               loader.addEventListener("securityError",streamerOnErr);
               streamerLoader = loader;
               loader.load(new reqClass(endpoint + "?t=" + now));
            }
            catch(e:Error)
            {
               streamerLoader = null;
            }
         }
         return streamerCachedCfg;
      }
      private function streamerVip(original:int) : int
      {
         var cfg:Object = streamerDisplayConfig();
         if(cfg && cfg.enabled && cfg.lobby_overlay && cfg.hasOwnProperty("vip_level"))
         {
            var level:int = int(cfg.vip_level);
            if(level >= 0 && level <= 18) return level;
         }
         return original;
      }
      private function streamerServer(original:String) : String
      {
         var cfg:Object = streamerDisplayConfig();
         if(cfg && cfg.enabled && cfg.lobby_overlay && cfg.fake_server)
         {
            var server:String = String(cfg.fake_server);
            if(server.length >= 2 && server.charAt(0) == "[" && server.charAt(server.length - 1) == "]")
               server = server.substr(1,server.length - 2);
            var prefix:String = "";
            if(server.indexOf("联通") == 0) { prefix = "联"; server = server.substr(2); }
            else if(server.indexOf("电信") == 0) { prefix = "电"; server = server.substr(2); }
            else if(server.indexOf("双线") == 0) { prefix = "双"; server = server.substr(2); }
            else if(server.length >= 2 && "联电双".indexOf(server.charAt(0)) >= 0)
            { prefix = server.charAt(0); server = server.substr(1); }
            if(server.charAt(server.length - 1) == "区") server = server.substr(0,server.length - 1);
            var number:int = int(server);
            if(server.length == 1 && "一二三四五六七八九".indexOf(server) >= 0)
               number = "一二三四五六七八九".indexOf(server) + 1;
            if(prefix.length && number >= 1 && number <= 9)
               server = prefix + String(number);
            else return original;
            return server.split("&").join("&amp;").split("<").join("&lt;").split(">").join("&gt;");
         }
         return original;
      }
      private function streamerTeam(original:String) : String
      {
         var cfg:Object = streamerDisplayConfig();
         if(cfg && cfg.enabled && cfg.lobby_overlay && cfg.fake_team)
         {
            var fake:String = String(cfg.fake_team);
            if(fake.length >= 2 && fake.charAt(0) == "[" && fake.charAt(fake.length - 1) == "]")
               fake = fake.substr(1,fake.length - 2);
            return fake;
         }
         return original == null ? "" : original;
      }
      private function streamerBracketedTeam(original:String) : String
      {
         var cfg:Object = streamerDisplayConfig();
         if(cfg && cfg.enabled && cfg.lobby_overlay && cfg.fake_team)
            return "[" + streamerTeam("") + "]";
         return original == null ? "" : original;
      }
"""

_MAIN_HELPER = """
      private var streamerNextVip:int = 0;
      private var streamerLastVip:int = -999;
      private function streamerVipUpdate(e:Event) : void
      {
         if(getTimer() < streamerNextVip || !this.userProxy || !this.userProxy.userInfo) return;
         streamerNextVip = getTimer() + 500;
         var shownVip:int = streamerVip(this.userProxy.userInfo.vipLv);
         if(shownVip != streamerLastVip)
         {
            streamerLastVip = shownVip;
            refreshVip();
         }
      }
"""


def _once(source, old, new):
    count = source.count(old)
    if count != 1:
        raise ValueError("大厅脚本与预期版本不一致：%r 出现 %d 次" % (old, count))
    return source.replace(old, new, 1)


def _config_helper(config_path, diagnostic=False):
    path_literal = json.dumps(str(config_path), ensure_ascii=True)
    return _HELPER.replace("CONFIG_PATH", path_literal)


def patch_sources(portrait, room, config_path, diagnostic=False):
    """Prepare two AS3 classes; reject unknown layouts before building."""
    helper = _config_helper(config_path, diagnostic)
    portrait = _once(portrait, "   import assets.CommonAssets;",
                     _IMPORTS + "   import flash.utils.getDefinitionByName;\n"
                     "   import assets.CommonAssets;")
    portrait = _once(portrait, "      private var rankIcon:Sprite;",
                     helper + _display_helper(config_path) + _PORTRAIT_HELPER +
                     "      private var rankIcon:Sprite;")
    portrait = _once(portrait, "         var _loc8_:Object = null;",
                     "         var _loc8_:Object = null;\n"
                     "         streamerInfo = param1;\n"
                     "         addEventListener(Event.ENTER_FRAME,streamerUpdate,false,0,true);")
    portrait = _once(portrait, "SensitiveWordFilter.replaceSensitiveWord(param1.playerName)",
                     "SensitiveWordFilter.replaceSensitiveWord(streamerName(param1.playerName))")
    portrait = _once(portrait, '         var _loc7_:ImageLoaderProxy =',
                     '         streamerOriginalRank = rankTf.text;\n'
                     '         streamerNext = 0;\n'
                     '         streamerUpdate(null);\n'
                     '         var _loc7_:ImageLoaderProxy =')
    portrait = _once(portrait, '         expBar.removeEventListener("mouseOut",onMouseHandler);',
                     "         removeEventListener(Event.ENTER_FRAME,streamerUpdate);\n"
                     "         streamerInfo = null;\n"
                     '         expBar.removeEventListener("mouseOut",onMouseHandler);')

    room = _once(room, "   import assets.MainAssets;", _IMPORTS + "   import assets.MainAssets;")
    room = _once(room, "      public var overBg:Sprite;",
                 helper + _display_helper(config_path) + _ROOM_HELPER + "      public var overBg:Sprite;")
    room = _once(room, "         _data = param1;",
                 "         _data = param1;\n"
                 "         addEventListener(Event.ENTER_FRAME,streamerUpdate,false,0,true);")
    room = _once(room,
                 '         if(param1.vipLv > 0)\n         {\n            vipIcon.addChild(new MainAssets["VIP_1_" + param1.vipLv]());\n         }',
                 '         streamerShownVip = _data.isSelf ? streamerVip(int(param1.vipLv)) : int(param1.vipLv);\n'
                 '         if(streamerShownVip > 0)\n         {\n'
                 '            vipIcon.addChild(new MainAssets["VIP_1_" + streamerShownVip]());\n         }')
    room = _once(room, '_data.dName.length ? ',
                 '(_data.isSelf ? streamerServer(_data.dName) : _data.dName).length ? ')
    room = _once(room, '_data.dName + "]</font>" + _data.playerName',
                 '(_data.isSelf ? streamerServer(_data.dName) : _data.dName) + "]</font>" + _data.playerName')
    room = _once(room, '_data.playerName.charAt(0) + "*****"',
                 '(_data.isSelf ? streamerName(_data.playerName) : _data.playerName).charAt(0) + "*****"')
    room = _once(room, '         clearTimeout(timeId);',
                 '         streamerNext = 0;\n'
                 '         streamerUpdate(null);\n'
                 '         clearTimeout(timeId);')
    room = _once(room, "         super.dispose();",
                 "         removeEventListener(Event.ENTER_FRAME,streamerUpdate);\n"
                 "         super.dispose();")
    return portrait, room


def patch_char_data_source(source, config_path):
    """Mask the local character card's name and team without changing friend cards."""
    source = _once(source, "      private var _userProxy:UserProxy;",
                   _config_helper(config_path) + _display_helper(config_path) +
                   "      private var _userProxy:UserProxy;")
    source = _once(
        source,
        '         view.charNameTF.text = SensitiveWordFilter.replaceSensitiveWord(_loc11_.playerName);\n'
        '         view.teamNameTF.text = SensitiveWordFilter.replaceSensitiveWord(param2);',
        '         view.charNameTF.text = SensitiveWordFilter.replaceSensitiveWord(streamerName(_loc11_.playerName));\n'
        '         view.teamNameTF.text = SensitiveWordFilter.replaceSensitiveWord(streamerBracketedTeam(param2));',
    )
    return source


def _display_helper(config_path):
    return _DISPLAY_HELPER.replace("CONFIG_PATH", json.dumps(str(config_path), ensure_ascii=True))


def patch_main_source(source, config_path):
    """Change the main VIP decoration only; leave account data and permissions intact."""
    source = _once(source, "      private var _btnVipEffect:MovieClip = null;",
                   _display_helper(config_path) + _MAIN_HELPER +
                   "      private var _btnVipEffect:MovieClip = null;")
    source = _once(source, "         refreshVip();\n         view.vipIcon.visible",
                   "         refreshVip();\n"
                   "         view.addEventListener(Event.ENTER_FRAME,streamerVipUpdate,false,0,true);\n"
                   "         view.vipIcon.visible")
    source = _once(source, "         super.onRemove();",
                   "         view.removeEventListener(Event.ENTER_FRAME,streamerVipUpdate);\n"
                   "         super.onRemove();")
    source = _once(source, "if(this.userProxy.userInfo.vipLv > 0)",
                   "if(streamerVip(this.userProxy.userInfo.vipLv) > 0)")
    source = _once(source, 'MainAssets["BTN_EFFECT_VIP_" + this.userProxy.userInfo.vipLv]',
                   'MainAssets["BTN_EFFECT_VIP_" + streamerVip(this.userProxy.userInfo.vipLv)]')
    return source


def patch_join_source(source, config_path, diagnostic=False):
    """Replace only the displayed name in the local player's room-entry notice."""
    helper = _config_helper(config_path, diagnostic) + _display_helper(config_path)
    helper += """
      private function streamerJoinName(original:String, characterId:Number) : String
      {
         try
         {
            var user:UserProxy = facade.retrieveProxy("UserProxy") as UserProxy;
            if(user && user.userInfo && characterId == user.userInfo.globalCharId)
               return streamerName(original);
         }
         catch(e:Error) {}
         return original;
      }
"""
    source = _once(source, "   import lobby.model.ChatProxy;",
                   "   import flash.utils.getDefinitionByName;\n"
                   "   import lobby.model.UserProxy;\n"
                   "   import lobby.model.ChatProxy;")
    source = _once(source, "      private var _socialProxy:SocialProxy;",
                   helper + "      private var _socialProxy:SocialProxy;")
    for method in ("friendJoinMessage", "userJoinMessage"):
        source = _once(source, "_loc4_.%s(_loc3_.playerName" % method,
                       "_loc4_.%s(streamerJoinName(_loc3_.playerName,_loc3_.characterId)" % method)
    return source


def patch_report_source(source, config_path, report_var):
    """Replace only the local player's displayed name in a report row."""
    if report_var not in ("_loc3_", "_loc4_"):
        raise ValueError("不支持的战报变量")
    helper = _config_helper(config_path).replace(
        "cfg.enabled && cfg.lobby_overlay && cfg.fake_name",
        "cfg.enabled && cfg.fake_name") + _display_helper(config_path)
    helper += """
      private function streamerReportName(original:String, self:Boolean) : String
      {
         if(!self) return original;
         var shown:String = streamerName(original);
         if(shown == original) return original;
         return shown.split("&").join("&amp;").split("<").join("&lt;").split(">").join("&gt;");
      }
"""
    if "   import flash.utils.getDefinitionByName;" not in source:
        source = _once(source, "   import flash.display.DisplayObject;",
                       "   import flash.utils.getDefinitionByName;\n"
                       "   import flash.display.DisplayObject;")
    server_lookup = "Common.getServerShortNameById(%s.dId)" % report_var
    if server_lookup in source:
        source = _once(source, server_lookup,
                       "(%s.isSelf ? streamerServer(%s) : %s)" %
                       (report_var, server_lookup, server_lookup))
    source = _once(source, "      private var _rankTf:TextField;",
                   helper + "      private var _rankTf:TextField;")
    old = report_var + ".playerName"
    if source.count(old) != 3 and source.count(old) != 2:
        raise ValueError("战报脚本与预期版本不一致：%r 出现 %d 次" %
                         (old, source.count(old)))
    return source.replace(old, "streamerReportName(%s.playerName,%s.isSelf)" %
                          (report_var, report_var))


def _run(args):
    result = subprocess.run(args, capture_output=True, text=True, errors="replace")
    if result.returncode:
        raise RuntimeError("大厅实验构建失败：%s" % (result.stderr or result.stdout).strip())


def build_prototype(ffdec, source, output, config_path, diagnostic=False):
    """Write a separate SWF; never modify the source or install the result."""
    ffdec, source, output = Path(ffdec), Path(source), Path(output)
    if not ffdec.is_file() or not source.is_file():
        raise FileNotFoundError("找不到 FFDec 或源大厅 SWF")
    if source.resolve() == output.resolve():
        raise ValueError("输出文件不能覆盖源大厅")
    if output.exists():
        raise FileExistsError("输出文件已存在：%s" % output)
    config_text = str(config_path)
    if not (config_text.lower().startswith(("http://", "https://"))
            or Path(config_path).is_absolute()):
        raise ValueError("直播配置路径必须为绝对路径或 http(s) 端点")
    with tempfile.TemporaryDirectory(prefix="ssjj-streamer-") as tmp:
        tmp = Path(tmp)
        classes = (_PORTRAIT, _ROOM, _MAIN, _CHAR, _JOIN_ROOM, _JOIN_GLOBAL_ROOM) + tuple(
            name for name, _ in _REPORT_CLASSES)
        _run([str(ffdec), "-selectclass", ",".join(classes),
              "-export", "script", str(tmp / "export"), str(source)])
        base = tmp / "export" / "scripts"
        portrait = (base / "lobby/view/main/SubNewPlayerProtrait.as").read_text(encoding="utf-8-sig")
        room = (base / "lobby/view/room/TeamCellRenderer.as").read_text(encoding="utf-8-sig")
        main = (base / "lobby/view/main/MainMediator.as").read_text(encoding="utf-8-sig")
        char = (base / "lobby/view/charinfo/CharDataMediator.as").read_text(encoding="utf-8-sig")
        join = (base / "lobby/controller/UserJoinRoomCommand.as").read_text(encoding="utf-8-sig")
        global_join = (base / "globalRoom/controller/room/UserJoinGRoomCommand.as").read_text(encoding="utf-8-sig")
        portrait, room = patch_sources(portrait, room, config_path, diagnostic=diagnostic)
        main = patch_main_source(main, config_path)
        char = patch_char_data_source(char, config_path)
        join = patch_join_source(join, config_path, diagnostic=diagnostic)
        global_join = patch_join_source(global_join, config_path, diagnostic=diagnostic)
        pfile, rfile, mfile = tmp / "portrait.as", tmp / "room.as", tmp / "main.as"
        cfile = tmp / "char.as"
        jfile, gfile = tmp / "join.as", tmp / "global_join.as"
        pfile.write_text(portrait, encoding="utf-8")
        rfile.write_text(room, encoding="utf-8")
        mfile.write_text(main, encoding="utf-8")
        cfile.write_text(char, encoding="utf-8")
        jfile.write_text(join, encoding="utf-8")
        gfile.write_text(global_join, encoding="utf-8")
        report_args = []
        for index, (name, report_var) in enumerate(_REPORT_CLASSES):
            script = base.joinpath(*name.split(".")).with_suffix(".as")
            result = patch_report_source(script.read_text(encoding="utf-8-sig"), config_path, report_var)
            patched = tmp / ("report-%d.as" % index)
            patched.write_text(result, encoding="utf-8")
            report_args.extend((name, str(patched)))
        built = tmp / "result.swf"
        _run([str(ffdec), "-air", "-replace", str(source), str(built),
              _PORTRAIT, str(pfile), _ROOM, str(rfile),
              _MAIN, str(mfile), _CHAR, str(cfile),
              _JOIN_ROOM, str(jfile), _JOIN_GLOBAL_ROOM, str(gfile)] + report_args)
        if not built.is_file() or built.stat().st_size == 0:
            raise RuntimeError("FFDec 未生成大厅实验副本")
        output.parent.mkdir(parents=True, exist_ok=True)
        with output.open("xb") as target:
            target.write(built.read_bytes())
    return output


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ffdec", required=True)
    parser.add_argument("--source", required=True)
    parser.add_argument("--output", required=True)
    parser.add_argument("--config", default=os.path.join(
        os.environ.get("LOCALAPPDATA") or os.path.expanduser("~"),
        "ssjj-toolbox", "streamer_mode.json"))
    args = parser.parse_args()
    print(build_prototype(args.ffdec, args.source, args.output, args.config))


if __name__ == "__main__":
    main()
