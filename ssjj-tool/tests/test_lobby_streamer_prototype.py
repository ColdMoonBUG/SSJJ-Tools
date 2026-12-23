import unittest

from risk.lobby_streamer_prototype import (patch_sources, patch_join_source,
    patch_report_source, patch_main_source, patch_char_data_source)


PORTRAIT = """   import assets.CommonAssets;
      private var rankIcon:Sprite;
         var _loc8_:Object = null;
         playerNameTF.text = SensitiveWordFilter.replaceSensitiveWord(param1.playerName);
         var _loc7_:ImageLoaderProxy = null;
         expBar.removeEventListener("mouseOut",onMouseHandler);
"""
ROOM = """   import assets.MainAssets;
   import flash.utils.getDefinitionByName;
      public var overBg:Sprite;
         _data = param1;
         if(param1.vipLv > 0)
         {
            vipIcon.addChild(new MainAssets["VIP_1_" + param1.vipLv]());
         }
         _loc2_ = _data.playerName.charAt(0) + "*****";
         _loc3_ = _data.dName.length ? "<font color=''><font>[" + _data.dName + "]</font>" + _data.playerName : _data.playerName;
         teamNameLb.text = "";
         if(_data.teamName != null && _data.teamName != "")
         {
            teamNameLb.htmlText = _data.teamName;
            playerName.y = 16;
         }
         else
         {
            playerName.y = 12;
         }
         clearTimeout(timeId);
         super.dispose();
"""
MAIN = """      private var _btnVipEffect:MovieClip = null;
         refreshVip();
         view.vipIcon.visible = true;
         super.onRemove();
             if(this.userProxy.userInfo.vipLv > 0)
                _btnVipEffect = new MainAssets["BTN_EFFECT_VIP_" + this.userProxy.userInfo.vipLv]();
"""
JOIN = """   import lobby.model.ChatProxy;
      private var _socialProxy:SocialProxy;
         _loc2_.userJoin(_loc3_);
         _loc4_.friendJoinMessage(_loc3_.playerName,_loc3_.vipLv);
         _loc4_.userJoinMessage(_loc3_.playerName,0,_loc3_.vipLv);
"""


class LobbyStreamerPrototypeTest(unittest.TestCase):
    def test_display_uses_config_and_only_room_self(self):
        portrait, room = patch_sources(PORTRAIT, ROOM, r"C:\测试\streamer_mode.json")
        self.assertIn(r"C:\\\u6d4b\u8bd5\\streamer_mode.json", portrait)
        self.assertIn('cfg.enabled && cfg.lobby_overlay', portrait)
        self.assertIn("streamerName(param1.playerName)", portrait)
        self.assertIn("streamerBracketedTeam(streamerOriginalRank)", portrait)
        self.assertIn("streamerOriginalRank = rankTf.text", portrait)
        for source in (portrait, room):
            self.assertEqual(source.count("import flash.utils.getDefinitionByName;"), 1)
            self.assertIn('getDefinitionByName("flash.net::URLLoader")', source)
            self.assertIn('getDefinitionByName("flash.net::URLRequest")', source)
            self.assertNotIn("flash.utils.getDefinitionByName(", source)
        self.assertIn("!_data.isSelf", room)
        self.assertIn('_data.isSelf ? streamerName(_data.playerName) : _data.playerName', room)
        self.assertIn('removeEventListener(Event.ENTER_FRAME,streamerUpdate)', room)
        self.assertIn('streamerVip(int(param1.vipLv))', room)
        self.assertIn('streamerServer(_data.dName)', room)
        self.assertIn('streamerTeam(_data.teamName)', room)
        self.assertLess(room.index('teamNameLb.htmlText = _data.teamName'),
                        room.index('streamerUpdate(null);'))
        self.assertNotIn("_data.playerName = ", room)

    def test_character_card_changes_self_only(self):
        source = '''      private var _userProxy:UserProxy;
         view.charNameTF.text = SensitiveWordFilter.replaceSensitiveWord(_loc11_.characterName);
         view.teamNameTF.text = SensitiveWordFilter.replaceSensitiveWord(param2);
         view.charNameTF.text = SensitiveWordFilter.replaceSensitiveWord(_loc11_.playerName);
         view.teamNameTF.text = SensitiveWordFilter.replaceSensitiveWord(param2);
'''
        patched = patch_char_data_source(source, r"C:\cfg.json")
        self.assertIn('streamerName(_loc11_.playerName)', patched)
        self.assertIn('streamerBracketedTeam(param2)', patched)
        self.assertIn('_loc11_.characterName', patched)

    def test_main_vip_decoration_uses_display_level(self):
        patched = patch_main_source(MAIN, r"C:\cfg.json")
        self.assertIn('MainAssets["BTN_EFFECT_VIP_" + streamerVip(', patched)
        self.assertIn('view.addEventListener(Event.ENTER_FRAME,streamerVipUpdate', patched)
        self.assertIn('view.removeEventListener(Event.ENTER_FRAME,streamerVipUpdate)', patched)
        self.assertNotIn('userInfo.vipLv =', patched)

    def test_unknown_or_duplicated_layout_is_rejected(self):
        with self.assertRaises(ValueError):
            patch_sources(PORTRAIT.replace("rankIcon", "unknown"), ROOM, r"C:\cfg.json")
        with self.assertRaises(ValueError):
            patch_sources(PORTRAIT, ROOM + '         _data = param1;', r"C:\cfg.json")

    def test_diagnostic_build_displays_config_read_failures(self):
        portrait, room = patch_sources(PORTRAIT, ROOM, r"C:\cfg.json", diagnostic=True)
        for source in (portrait, room):
            self.assertIn('getDefinitionByName("flash.net::URLLoader")', source)
            self.assertIn("streamerDisplayConfig()", source)
            self.assertIn("cfg.enabled && cfg.lobby_overlay", source)

    def test_join_notice_rewrites_only_name_for_matching_character(self):
        source = patch_join_source(JOIN, r"C:\cfg.json")
        self.assertIn("characterId == user.userInfo.globalCharId", source)
        self.assertIn("_loc2_.userJoin(_loc3_);", source)
        self.assertIn("friendJoinMessage(streamerJoinName(_loc3_.playerName,_loc3_.characterId)", source)
        self.assertIn("userJoinMessage(streamerJoinName(_loc3_.playerName,_loc3_.characterId)", source)
        self.assertNotIn("_loc3_.playerName =", source)
        self.assertIn("return original;", source)
        with self.assertRaises(ValueError):
            patch_join_source(JOIN.replace("userJoinMessage", "unknown"), r"C:\cfg.json")

    def test_report_masks_only_self_and_preserves_report_data(self):
        source = """   import flash.display.DisplayObject;
      private var _rankTf:TextField;
      _name.htmlText = _loc4_.playerName;
      _name.text = _loc4_.playerName;
      _alias = _loc4_.playerName.charAt(0);
"""
        patched = patch_report_source(source, r"C:\cfg.json", "_loc4_")
        self.assertIn("if(!self) return original;", patched)
        self.assertIn("cfg.enabled && cfg.fake_name", patched)
        self.assertIn("if(cfg && cfg.enabled && cfg.fake_name) return String(cfg.fake_name);", patched)
        self.assertEqual(patched.count("streamerReportName(_loc4_.playerName,_loc4_.isSelf)"), 3)
        self.assertNotIn("_loc4_.playerName =", patched)
        self.assertIn('split("<").join("&lt;")', patched)
        with self.assertRaises(ValueError):
            patch_report_source(source.replace("_loc4_.playerName", "other", 2),
                                r"C:\cfg.json", "_loc4_")

    def test_report_server_changes_only_for_self(self):
        source = """   import flash.display.DisplayObject;
      private var _rankTf:TextField;
      _name.htmlText = _loc3_.playerName;
      _name.text = _loc3_.playerName;
      _alias = _loc3_.playerName.charAt(0);
      _server = Common.getServerShortNameById(_loc3_.dId);
"""
        patched = patch_report_source(source, r"C:\cfg.json", "_loc3_")
        self.assertIn("_loc3_.isSelf ? streamerServer(Common.getServerShortNameById(_loc3_.dId))", patched)
        self.assertIn("cfg.fake_server", patched)


if __name__ == "__main__":
    unittest.main()
