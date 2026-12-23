"""Unit and regression tests for RoomInfo alignment, error codes 2001-2009,
official gamedata rule validation, and read-only room-list auditing.
"""

from __future__ import annotations

from pathlib import Path
import re
import threading
import unittest
from unittest.mock import MagicMock, patch

from protocol_client.amf3 import decode_apc, encode_apc
from protocol_client.room_rules import (
    DEFAULT_CONFIG_DIR,
    DEFAULT_GAMEDATA_DIR,
    OfficialRoomRules,
    audit_room_list,
)
from protocol_client.room_source_model import (
    HYPOTHESES_CATALOG,
    build_source_model,
    probe_target_reachability,
)
from protocol_client.session import (
    CREATE_ROOM_ERROR_CODES,
    DEFAULT_ROOM_NAME,
    ROOM_NAME_MAX_CHARS,
    LobbySession,
    format_create_room_error,
    normalize_room_name,
)

ROOM_INFO_AS = Path(
    r"D:\code\ssjjmeihua\_analysis\lobby_src\scripts\lobby\model\remoteobj\RoomInfo.as"
)

# Canonical 31 public fields of official lobby.model.remoteobj.RoomInfo and expected Python types.
OFFICIAL_ROOM_INFO_SCHEMA: dict[str, tuple[type, ...]] = {
    "roomId": (int, float),
    "roomDisplayId": (int, float),
    "roomName": (str,),
    "password": (str,),
    "raceType": (int,),
    "subRaceType": (int,),
    "ruleType": (int,),
    "ruleValue": (int,),
    "limitNumber": (int,),
    "sceneId": (int,),
    "status": (int,),
    "reLiveTime": (int,),
    "createCharacterId": (int, float),
    "createCharVipLv": (int,),
    "isGmCreated": (bool,),
    "onlyGMJoinObserver": (bool,),
    "createCharName": (str,),
    "accessNumber": (int,),
    "battleNumber": (int,),
    "isJoin": (bool,),
    "observerFlag": (bool,),
    "quickStartFlag": (bool,),
    "gameStatus": (int,),
    "gameLimitNumber": (int,),
    "mateBoomHurtInvalid": (bool,),
    "botLevel": (int,),
    "botWeapon": (int,),
    "bagDataWeaponSlotScore": (int,),
    "customizeWeaponIndexList": (type(None), list),
    "customizeWeaponRoundNum": (int,),
    "isUnlimitedSpeed": (bool,),
}


def _make_stub_session() -> LobbySession:
    session = LobbySession.__new__(LobbySession)
    session.lock = threading.RLock()
    session.current_channel_id = 74
    session.channel = MagicMock()
    session.joined_room = False
    session.current_room = None
    session.room_users = []
    session.pending_battle_ticket = None
    session.last_room_error = ""
    return session


class RoomAlignmentTests(unittest.TestCase):
    def test_room_info_schema_matches_decompiled_as3_bean(self) -> None:
        if not ROOM_INFO_AS.exists():
            self.skipTest("RoomInfo.as not present")
        src = ROOM_INFO_AS.read_text(encoding="utf-8")
        as3_fields = re.findall(r"public\s+var\s+(\w+)\s*:", src)
        self.assertEqual(len(as3_fields), 31)
        self.assertEqual(set(as3_fields), set(OFFICIAL_ROOM_INFO_SCHEMA.keys()))

    def test_create_room_serializes_exact_31_room_info_fields_and_roundtrips_amf3(self) -> None:
        session = _make_stub_session()
        with patch.object(session, "ensure_channel"), patch(
            "protocol_client.session._send"
        ) as send, patch(
            "protocol_client.session._await",
            return_value={"functionName": "callBackJoinRoom", "parameters": [1, {"roomId": 1001}, []]},
        ), patch.object(session, "_my_char_ids", return_value=set()):
            session.create_room(
                room_name="测试房间",
                race_type=3,
                sub_race_type=0,
                scene_id=12,
                game_limit=16,
                rule_type=1,
                rule_value=150,
            )

        self.assertEqual(send.call_args.args[1], "createRoom")
        room_obj = send.call_args.args[2][0]
        self.assertEqual(room_obj["$class"], "bean.RoomInfo")

        serialized_keys = {k for k in room_obj if k != "$class"}
        self.assertEqual(serialized_keys, set(OFFICIAL_ROOM_INFO_SCHEMA.keys()))
        for key, expected_types in OFFICIAL_ROOM_INFO_SCHEMA.items():
            val = room_obj[key]
            # In Python bool is a subclass of int; verify exact semantic type.
            if expected_types == (int,):
                self.assertIsInstance(val, int, f"{key} should be int")
                self.assertNotIsInstance(val, bool, f"{key} should not be bool")
            else:
                self.assertIsInstance(val, expected_types, f"{key}={val!r} type mismatch")

        # Verify AMF3 roundtrip preserves class alias and all 31 fields.
        wire = encode_apc("createRoom", [room_obj])
        decoded = decode_apc(wire)
        self.assertEqual(decoded["functionName"], "createRoom")
        decoded_room = decoded["parameters"][0]
        self.assertEqual(decoded_room["$class"], "bean.RoomInfo")
        self.assertEqual(
            {k for k in decoded_room if k != "$class"},
            set(OFFICIAL_ROOM_INFO_SCHEMA.keys()),
        )
        self.assertIs(decoded_room["observerFlag"], False)
        self.assertIs(decoded_room["onlyGMJoinObserver"], False)
        self.assertEqual(decoded_room["bagDataWeaponSlotScore"], 0)
        self.assertIsNone(decoded_room["customizeWeaponIndexList"])
        self.assertEqual(decoded_room["createCharacterId"], 0)
        self.assertEqual(decoded_room["createCharName"], "")

    def test_observer_flag_defaults_to_false(self) -> None:
        session = _make_stub_session()
        with patch.object(session, "ensure_channel"), patch.object(
            session, "_apply_join_reply"
        ), patch("protocol_client.session._send") as send, patch(
            "protocol_client.session._await",
            return_value={"functionName": "callBackJoinRoom", "parameters": [1]},
        ):
            session.create_room()
        room_obj = send.call_args.args[2][0]
        self.assertIs(room_obj["observerFlag"], False)

    def test_room_name_clamped_to_official_12_char_limit(self) -> None:
        self.assertEqual(ROOM_NAME_MAX_CHARS, 12)
        self.assertLessEqual(len(DEFAULT_ROOM_NAME), 12)
        self.assertEqual(normalize_room_name(""), DEFAULT_ROOM_NAME)
        self.assertEqual(normalize_room_name("   "), DEFAULT_ROOM_NAME)
        self.assertEqual(normalize_room_name("一二三四五六七八九十甲乙丙丁"), "一二三四五六七八九十甲乙")
        self.assertEqual(len(normalize_room_name("A" * 30)), 12)

        session = _make_stub_session()
        with patch.object(session, "ensure_channel"), patch.object(
            session, "_apply_join_reply"
        ), patch("protocol_client.session._send") as send, patch(
            "protocol_client.session._await",
            return_value={"functionName": "callBackJoinRoom", "parameters": [1]},
        ):
            session.create_room(room_name="  超长房间名称测试一二三四五六七八  ")
        room_obj = send.call_args.args[2][0]
        self.assertEqual(room_obj["roomName"], "超长房间名称测试一二三四")
        self.assertEqual(len(room_obj["roomName"]), 12)

    def test_can_not_create_room_error_codes_2001_to_2013(self) -> None:
        self.assertEqual(set(CREATE_ROOM_ERROR_CODES.keys()), set(range(2001, 2014)))
        session = _make_stub_session()
        for offset in range(1, 14):
            err_code = 2000 + offset
            expected_text = CREATE_ROOM_ERROR_CODES[err_code]
            with self.subTest(offset=-offset, err_code=err_code):
                session._apply_join_reply(
                    {"functionName": "callBackCanNotCreateRoom", "parameters": [-offset]},
                    fallback_room_id=0,
                )
                self.assertFalse(session.joined_room)
                self.assertIn(expected_text, session.last_room_error)
                self.assertIn(str(err_code), session.last_room_error)

                # Also accepts full positive/negative 2001..2013 codes.
                self.assertEqual(
                    format_create_room_error(err_code),
                    format_create_room_error(-offset),
                )
                self.assertEqual(
                    format_create_room_error(-err_code),
                    format_create_room_error(-offset),
                )

        # Fallback for unknown or missing error code (e.g. -14 custom weapon card reject).
        self.assertIn("14", format_create_room_error(-14))
        self.assertIn("99", format_create_room_error(-99))
        self.assertTrue(bool(format_create_room_error(None)))


class OfficialGamedataRulesAndReadOnlyAuditTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        if not DEFAULT_GAMEDATA_DIR.exists():
            raise unittest.SkipTest("official gamedata directory not present")
        cls.rules = OfficialRoomRules.from_dirs(DEFAULT_GAMEDATA_DIR, DEFAULT_CONFIG_DIR)

    def test_channel_map_sort_eliminates_914_921_false_positives(self) -> None:
        # Previously map_*.xml <type> lacked mode 3 / submode 44 for 914 and 921.
        self.assertTrue(self.rules.is_map_allowed(3, 914, channel_type=1))
        self.assertTrue(self.rules.is_map_allowed(3, 921, channel_type=1))
        self.assertTrue(self.rules.is_map_allowed(4, 921, sub_race_type=44, channel_type=1))

    def test_mode_2_rejects_mutant_and_chase_maps(self) -> None:
        for scene_id in (910, 31, 42, 88):
            with self.subTest(scene_id=scene_id):
                self.assertFalse(self.rules.is_map_allowed(2, scene_id, channel_type=1))
        # Native mode 132 allows 910 (玛雅逃亡).
        self.assertTrue(self.rules.is_map_allowed(132, 910, channel_type=1))

    def test_read_only_room_list_audit_validates_fields_without_mutating_calls(self) -> None:
        sample_online_rooms = [
            {
                "roomId": 1001,
                "roomDisplayId": 1,
                "roomName": "经典团战914",
                "channelId": 74,
                "raceType": 3,
                "subRaceType": 0,
                "sceneId": 914,
                "ruleType": 1,
                "ruleValue": 100,
                "limitNumber": 16,
                "gameLimitNumber": 16,
                "accessNumber": 8,
                "status": 1,
                "gameStatus": 1,
                "observerFlag": False,
                "isJoin": True,
            },
            {
                "roomId": 1002,
                "roomDisplayId": 2,
                "roomName": "经典团战921",
                "channelId": 74,
                "raceType": 3,
                "subRaceType": 0,
                "sceneId": 921,
                "ruleType": 1,
                "ruleValue": 100,
                "limitNumber": 12,
                "gameLimitNumber": 12,
                "accessNumber": 6,
                "status": 0,
                "gameStatus": 0,
                "observerFlag": False,
                "isJoin": True,
            },
            {
                "roomId": 1003,
                "roomDisplayId": 3,
                "roomName": "变异追逐玛雅",
                "channelId": 74,
                "raceType": 132,
                "subRaceType": 0,
                "sceneId": 910,
                "ruleType": 3,
                "ruleValue": 5,
                "limitNumber": 28,
                "gameLimitNumber": 28,
                "accessNumber": 20,
                "status": 1,
                "gameStatus": 1,
                "observerFlag": False,
                "isJoin": True,
            },
            {
                "roomId": 1004,
                "roomDisplayId": 4,
                "roomName": "异常跨图样本",
                "channelId": 74,
                "raceType": 2,
                "subRaceType": 0,
                "sceneId": 910,
                "ruleType": 3,
                "ruleValue": 9,
                "limitNumber": 16,
                "gameLimitNumber": 16,
                "accessNumber": 1,
                "status": 0,
                "gameStatus": 0,
                "observerFlag": False,
                "isJoin": True,
            },
        ]

        summary = audit_room_list(sample_online_rooms, self.rules, channel_types={74: 1})
        self.assertEqual(summary["total"], 4)
        self.assertEqual(summary["valid"], 3)
        self.assertEqual(summary["mismatch_count"], 1)

        mismatch = summary["mismatches"][0]
        self.assertEqual(mismatch.room_id, 1004)
        self.assertIn(2007, mismatch.error_codes)
        self.assertEqual(mismatch.map_name, "玛雅逃亡")
        self.assertEqual(mismatch.snapshot["raceType"], 2)
        self.assertEqual(mismatch.snapshot["sceneId"], 910)
        self.assertEqual(mismatch.snapshot["ruleType"], 3)
        self.assertEqual(mismatch.snapshot["ruleValue"], 9)
        self.assertEqual(mismatch.snapshot["limitNumber"], 16)

    def test_controlled_mode2_whitelist_create_and_leave_over_amf3_socket(self) -> None:
        """End-to-end TCP/AMF3 regression against local strict official-rule lobby:
        creates <=3 legal (mode=2, map) rooms from channel_map_sort whitelist,
        verifies 31-field roundtrip, 12-char clamping, observerFlag=False, and immediate leave.
        """
        import socket
        import struct
        import sys

        goal_dir = Path(r"D:\code\ssjjmeihua\_goal_lobbytest")
        if not (goal_dir / "run_goal.py").is_file():
            goal_dir = Path(r"D:\code\ssjjmeihua\_archive\research\_goal_lobbytest")
        if not (goal_dir / "run_goal.py").exists():
            self.skipTest("_goal_lobbytest/run_goal.py not present")
        if str(goal_dir) not in sys.path:
            sys.path.insert(0, str(goal_dir))
        import run_goal  # type: ignore[import-not-found]

        server = run_goal.SelfBuiltLobby(port=0, allow_cross=False)
        server.start()
        try:
            session = _make_stub_session()
            session.current_channel_id = 1099
            session.channel = socket.create_connection((server.host, server.port), timeout=5)
            session.channel.settimeout(5)
            session.user_info = {"characterId": 29917423}
            session.user_id = 29917423

            # Enter channel 1099 (allowedRoomTypeId=1, general channel)
            pkt = encode_apc("enterChannel", ["token", 1099])
            session.channel.sendall(struct.pack(">I", len(pkt) + 1) + b"\x00" + pkt)
            n = struct.unpack(">I", session.channel.recv(4))[0]
            ack = decode_apc(session.channel.recv(n)[1:])
            self.assertEqual(ack["functionName"], "callEnterChannelSuccess")

            # <=3 legal (mode=2, sceneId) combinations from channel_map_sort whitelist
            legal_cases = [
                (1, "常规爆破一二三四五六七八九十超长"),  # 1 沙漠Ⅱ + >12-char name clamping test
                (914, "爆破军工厂2"),                    # 914 军工厂2 (cross-theme: also mode 3/147)
                (921, "爆破沙漠2025"),                   # 921 沙漠2025 (cross-theme: also mode 3/14/119/134/147/170)
            ]
            with patch.object(session, "ensure_channel"):
                for scene_id, raw_name in legal_cases:
                    self.assertTrue(self.rules.is_map_allowed(2, scene_id, channel_type=1))
                    reply = session.create_room(
                        room_name=raw_name,
                        race_type=2,
                        sub_race_type=0,
                        scene_id=scene_id,
                        game_limit=16,
                        rule_type=3,
                        rule_value=9,
                        channel_id=1099,
                    )
                    self.assertEqual(reply["functionName"], "callBackJoinRoom")
                    self.assertEqual(reply["parameters"][0], 1)
                    room = reply["parameters"][1]
                    self.assertEqual(room["raceType"], 2)
                    self.assertEqual(room["sceneId"], scene_id)
                    self.assertEqual(room["ruleType"], 3)
                    self.assertEqual(room["ruleValue"], 9)
                    self.assertEqual(room["limitNumber"], 16)
                    self.assertIs(room["observerFlag"], False)
                    self.assertLessEqual(len(room["roomName"]), ROOM_NAME_MAX_CHARS)
                    self.assertEqual(room["roomName"], normalize_room_name(raw_name))
                    # Verify all 31 RoomInfo fields survived AMF3 roundtrip
                    for field_name in OFFICIAL_ROOM_INFO_SCHEMA:
                        self.assertIn(field_name, room)
                    # Immediately leave room
                    session.leave_room()
                    self.assertFalse(session.joined_room)

                # Negative control: 910 (玛雅逃亡) x mode=2 must be rejected with -2007
                rej = session.create_room(
                    room_name="玛雅对照",
                    race_type=2,
                    sub_race_type=0,
                    scene_id=910,
                    game_limit=16,
                    rule_type=3,
                    rule_value=9,
                    channel_id=1099,
                )
                self.assertEqual(rej["functionName"], "callBackCanNotCreateRoom")
                self.assertEqual(rej["parameters"][0], -2007)
                self.assertIn("房间游戏地图非法", session.last_room_error)
                self.assertIn("2007", session.last_room_error)
        finally:
            try:
                if session.channel:
                    session.channel.close()
            except OSError:
                pass
            server.stop()

    def test_bomb_family_round_rules_max_14_and_never_20(self) -> None:
        """Regression: official channel_roomRule allows up to 14 rounds for mode 2 on ct=1
        (7/9/10/11/13/14), and no mode in channel_roomRule allows ruleValue=20 for ruleType=3.
        """
        mode2_rules = self.rules.allowed_rules(2, channel_type=1)
        self.assertEqual(mode2_rules.get(3), {7, 9, 10, 11, 13, 14})
        self.assertNotIn(20, mode2_rules.get(3, set()))

        for bomb_mode in (2, 8, 23, 27, 61, 66):
            rt3 = self.rules.allowed_rules(bomb_mode).get(3, set())
            self.assertNotIn(20, rt3, f"mode {bomb_mode} unexpectedly allowed 20 rounds")

        # Validate 2 x 921 x 14 rounds is legal on ct=1, while 20 rounds is rejected (2009).
        ok_14 = self.rules.validate_room_entry(
            {
                "roomId": 1,
                "channelId": 74,
                "roomName": "爆破沙漠14回合",
                "raceType": 2,
                "subRaceType": 0,
                "sceneId": 921,
                "ruleType": 3,
                "ruleValue": 14,
                "limitNumber": 16,
            },
            channel_type=1,
            check_name=True,
        )
        self.assertTrue(ok_14.ok, f"expected 14 rounds legal, got {ok_14.issues}")

        bad_20 = self.rules.validate_room_entry(
            {
                "roomId": 2,
                "channelId": 74,
                "roomName": "爆破沙漠20回合",
                "raceType": 2,
                "subRaceType": 0,
                "sceneId": 921,
                "ruleType": 3,
                "ruleValue": 20,
                "limitNumber": 16,
            },
            channel_type=1,
            check_name=True,
        )
        self.assertFalse(bad_20.ok)
        self.assertIn(2009, bad_20.error_codes)

    def test_strict_self_built_lobby_request_validation_stages(self) -> None:
        """Verify createRoom (2001..2011), updateRoom, joinRoom, and fastJoinRoom
        under strict local SelfBuiltLobby(allow_cross=False).
        """
        import select
        import sys

        goal_dir = Path(r"D:\code\ssjjmeihua\_goal_lobbytest")
        if not (goal_dir / "run_goal.py").is_file():
            goal_dir = Path(r"D:\code\ssjjmeihua\_archive\research\_goal_lobbytest")
        if not (goal_dir / "run_goal.py").exists():
            self.skipTest("_goal_lobbytest/run_goal.py not present")
        if str(goal_dir) not in sys.path:
            sys.path.insert(0, str(goal_dir))
        import run_goal  # type: ignore[import-not-found]

        # 1. Stage-by-stage validate() matrix (2001..2011)
        base = {
            "roomName": "标准爆破",
            "password": "",
            "raceType": 2,
            "subRaceType": 0,
            "sceneId": 921,
            "ruleType": 3,
            "ruleValue": 9,
            "limitNumber": 16,
            "reLiveTime": 0,
            "observerFlag": False,
        }
        stage_cases = [
            ("2001 empty name", {**base, "roomName": ""}, 2001),
            ("2002 name > 12", {**base, "roomName": "一二三四五六七八九十甲乙丙"}, 2002),
            ("2003 pwd > 50", {**base, "password": "a" * 51}, 2003),
            ("2006 invalid mode", {**base, "raceType": 0}, 2006),
            ("2005 channel mode mismatch", {**base, "raceType": 2000}, 2005),
            ("2004 invalid limit", {**base, "limitNumber": 5}, 2004),
            ("2007 map mismatch", {**base, "sceneId": 910}, 2007),
            ("2008 invalid ruleType", {**base, "ruleType": 1}, 2008),
            ("2009 invalid ruleValue", {**base, "ruleValue": 20}, 2009),
            ("2010 invalid reLiveTime", {**base, "reLiveTime": 99}, 2010),
            ("2011 observer forbidden", {**base, "raceType": 25, "sceneId": 1, "ruleType": 3, "ruleValue": 7, "limitNumber": 16, "observerFlag": True}, 2011),
            ("0 valid", base, 0),
        ]
        for label, payload, expected in stage_cases:
            with self.subTest(stage=label):
                # For 2011, pick a valid scene/member/rule for mode 25 first
                if expected == 2011:
                    m25_maps = sorted(self.rules.allowed_maps(25, channel_type=1))
                    m25_mem = sorted(self.rules.allowed_members(25, channel_type=1))
                    m25_rules = self.rules.allowed_rules(25, channel_type=1)
                    if not (m25_maps and m25_mem):
                        continue
                    rt = next(iter(m25_rules)) if m25_rules else 0
                    rv = next(iter(m25_rules[rt])) if m25_rules and m25_rules[rt] else 0
                    payload = {**payload, "sceneId": m25_maps[0], "limitNumber": m25_mem[0], "ruleType": rt, "ruleValue": rv}
                self.assertEqual(run_goal.validate(payload, 1, allow_cross=False), expected)

        # 2. Wire-level tests for createRoom, updateRoom, joinRoom, fastJoinRoom
        srv = run_goal.SelfBuiltLobby(port=0, allow_cross=False)
        srv.start()
        cli = run_goal.Client(srv.host, srv.port)
        try:
            cli.rpc("enterChannel", ["token", 1099])

            # fastJoinRoom on empty channel -> callBackFastJoinRoomIsFail
            fj_fail = cli.rpc("fastJoinRoom", [2, 0, 921, 0])
            self.assertEqual(fj_fail["functionName"], "callBackFastJoinRoomIsFail")
            self.assertEqual(fj_fail["parameters"], [2, 0, 921, 0])

            # joinRoom on non-existent room -> callBackRoomNotExist
            jr_miss = cli.rpc("joinRoom", [99999999, ""])
            self.assertEqual(jr_miss["functionName"], "callBackRoomNotExist")

            # createRoom with password -> callBackJoinRoom
            created = cli.rpc("createRoom", [{**base, "$class": "bean.RoomInfo", "password": "123"}])
            self.assertEqual(created["functionName"], "callBackJoinRoom")
            room = created["parameters"][1]
            rid = int(room["roomId"])

            # joinRoom wrong password -> callBackEnterRoomPasswordFalse
            jr_badpwd = cli.rpc("joinRoom", [rid, "wrong"])
            self.assertEqual(jr_badpwd["functionName"], "callBackEnterRoomPasswordFalse")

            # joinRoom right password -> callBackJoinRoom
            jr_ok = cli.rpc("joinRoom", [rid, "123"])
            self.assertEqual(jr_ok["functionName"], "callBackJoinRoom")

            # updateRoom valid (change rounds 9 -> 13 and clear password) -> callBackRefreshCurrentRoom
            upd_ok = cli.rpc("updateRoom", [{**room, "ruleValue": 13, "password": ""}])
            self.assertEqual(upd_ok["functionName"], "callBackRefreshCurrentRoom")
            self.assertEqual(upd_ok["parameters"][0]["ruleValue"], 13)

            # updateRoom invalid (switch to illegal scene 910) -> silent ignore (no packet)
            import struct
            pkt = encode_apc("updateRoom", [{**room, "sceneId": 910}])
            cli.s.sendall(struct.pack(">I", len(pkt) + 1) + b"\x00" + pkt)
            readable, _, _ = select.select([cli.s], [], [], 0.25)
            self.assertEqual(readable, [])
            # Room list still holds sceneId=921
            rl = cli.rpc("roomList", [])
            self.assertEqual(rl["parameters"][0][0]["sceneId"], 921)

            # fastJoinRoom now matches the open room
            fj_ok = cli.rpc("fastJoinRoom", [2, 0, 921, 0])
            self.assertEqual(fj_ok["functionName"], "callBackJoinRoom")
            self.assertEqual(int(fj_ok["parameters"][1]["roomId"]), rid)
        finally:
            cli.close()
            srv.stop()

    def test_self_built_lobby_local_configurable_switches(self) -> None:
        """Verify local test switches (custom_rule_overrides & extra_allowed_scenes)
        allow targeted boundary testing while keeping strict checks on other fields.
        """
        import sys

        goal_dir = Path(r"D:\code\ssjjmeihua\_goal_lobbytest")
        if not (goal_dir / "run_goal.py").is_file():
            goal_dir = Path(r"D:\code\ssjjmeihua\_archive\research\_goal_lobbytest")
        if not (goal_dir / "run_goal.py").exists():
            self.skipTest("_goal_lobbytest/run_goal.py not present")
        if str(goal_dir) not in sys.path:
            sys.path.insert(0, str(goal_dir))
        import run_goal  # type: ignore[import-not-found]

        srv = run_goal.SelfBuiltLobby(
            port=0,
            allow_cross=False,
            custom_rule_overrides={2: {3: {20}}},
            extra_allowed_scenes={2: {910}},
        )
        srv.start()
        cli = run_goal.Client(srv.host, srv.port)
        try:
            cli.rpc("enterChannel", ["token", 1099])

            # Configured scene 910 + configured 20 rounds -> accepted locally
            ok = cli.rpc(
                "createRoom",
                [run_goal.room_obj("本地边界测试", 2, 910, 3, 20, 16)],
            )
            self.assertEqual(ok["functionName"], "callBackJoinRoom")
            self.assertEqual(ok["parameters"][1]["sceneId"], 910)
            self.assertEqual(ok["parameters"][1]["ruleValue"], 20)

            # Unconfigured cross-mode scene 31 still rejected (2007)
            rej_map = cli.rpc(
                "createRoom",
                [run_goal.room_obj("未放开地图", 2, 31, 3, 20, 16)],
            )
            self.assertEqual(rej_map["functionName"], "callBackCanNotCreateRoom")
            self.assertEqual(rej_map["parameters"][0], -2007)

            # Unconfigured rule value 99 still rejected (2009)
            rej_rule = cli.rpc(
                "createRoom",
                [run_goal.room_obj("非法回合", 2, 910, 3, 99, 16)],
            )
            self.assertEqual(rej_rule["functionName"], "callBackCanNotCreateRoom")
            self.assertEqual(rej_rule["parameters"][0], -2009)
        finally:
            cli.close()
            srv.stop()

    def test_source_model_and_read_only_reachability_probes(self) -> None:
        sources = build_source_model(self.rules)
        layers = {s.layer for s in sources}
        self.assertEqual(
            layers,
            {"lobby_table", "client_ui_cache", "lobby_server_privilege", "zone_env", "battle_layer"},
        )
        self.assertGreaterEqual(len(HYPOTHESES_CATALOG), 12)

        # Reachable: mode=2 x 921 x 14 rounds (highest legal official bomb round)
        p_ok = probe_target_reachability(
            self.rules, race_type=2, scene_id=921, rule_type=3, rule_value=14, limit_number=16
        )
        self.assertTrue(p_ok["reachable"])
        self.assertEqual(p_ok["error_codes"], [])

        # Unreachable: 20 rounds bomb on 921 -> blocked by 2009, suggests 14
        p_20r = probe_target_reachability(
            self.rules, race_type=2, scene_id=921, rule_type=3, rule_value=20, limit_number=16
        )
        self.assertFalse(p_20r["reachable"])
        self.assertEqual(p_20r["error_codes"], [2009])
        self.assertEqual(p_20r["closest_legal_suggestion"]["ruleValue"], 14)

        # Unreachable: 20 rounds bomb on 910 -> blocked by 2007 + 2009
        p_910 = probe_target_reachability(
            self.rules, race_type=2, scene_id=910, rule_type=3, rule_value=20, limit_number=16
        )
        self.assertFalse(p_910["reachable"])
        self.assertEqual(p_910["error_codes"], [2007, 2009])

        # Unreachable: 2-hour (120 min) team mode -> blocked by 2009, max is 12 min
        p_2h = probe_target_reachability(
            self.rules, race_type=3, scene_id=12, rule_type=2, rule_value=120, limit_number=16
        )
        self.assertFalse(p_2h["reachable"])
        self.assertEqual(p_2h["error_codes"], [2009])
        self.assertEqual(p_2h["closest_legal_suggestion"]["ruleValue"], 12)

    def test_local_prototype_simulates_2h_team_and_20r_bomb_boundary(self) -> None:
        import sys

        goal_dir = Path(r"D:\code\ssjjmeihua\_goal_lobbytest")
        if not (goal_dir / "run_goal.py").is_file():
            goal_dir = Path(r"D:\code\ssjjmeihua\_archive\research\_goal_lobbytest")
        if not (goal_dir / "run_goal.py").exists():
            self.skipTest("_goal_lobbytest/run_goal.py not present")
        if str(goal_dir) not in sys.path:
            sys.path.insert(0, str(goal_dir))
        import run_goal  # type: ignore[import-not-found]

        srv = run_goal.SelfBuiltLobby(
            port=0,
            allow_cross=False,
            custom_rule_overrides={2: {3: {20}}, 3: {2: {120}}},
            extra_allowed_scenes={2: {910}},
        )
        srv.start()
        cli = run_goal.Client(srv.host, srv.port)
        try:
            cli.rpc("enterChannel", ["token", 1099])
            r_2h = cli.rpc("createRoom", [run_goal.room_obj("本地2小时团战", 3, 12, 2, 120, 16)])
            self.assertEqual(r_2h["functionName"], "callBackJoinRoom")
            self.assertEqual(r_2h["parameters"][1]["ruleValue"], 120)

            r_20r = cli.rpc("createRoom", [run_goal.room_obj("本地20回合爆破", 2, 910, 3, 20, 16)])
            self.assertEqual(r_20r["functionName"], "callBackJoinRoom")
            self.assertEqual(r_20r["parameters"][1]["ruleValue"], 20)
            self.assertEqual(r_20r["parameters"][1]["sceneId"], 910)
        finally:
            cli.close()
            srv.stop()


class InputConsistencyAndBoundaryTests(unittest.TestCase):
    """5-dimension input handling consistency & boundary robustness tests
    against local protocol_client.amf3 + strict SelfBuiltLobby(allow_cross=False).
    """

    @classmethod
    def setUpClass(cls) -> None:
        import sys

        goal_dir = Path(r"D:\code\ssjjmeihua\_goal_lobbytest")
        if not (goal_dir / "run_goal.py").is_file():
            goal_dir = Path(r"D:\code\ssjjmeihua\_archive\research\_goal_lobbytest")
        if not (goal_dir / "run_goal.py").exists():
            raise unittest.SkipTest("_goal_lobbytest/run_goal.py not present")
        if str(goal_dir) not in sys.path:
            sys.path.insert(0, str(goal_dir))
        import run_goal  # type: ignore[import-not-found]

        cls.run_goal = run_goal

    def _base_room(self) -> dict:
        return {
            "$class": "bean.RoomInfo",
            "roomId": 0,
            "roomDisplayId": 0,
            "roomName": "一致性测试",
            "password": "",
            "raceType": 2,
            "subRaceType": 0,
            "ruleType": 3,
            "ruleValue": 9,
            "limitNumber": 16,
            "gameLimitNumber": 0,
            "sceneId": 921,
            "reLiveTime": 0,
            "isJoin": True,
            "observerFlag": False,
            "quickStartFlag": False,
            "mateBoomHurtInvalid": False,
            "botLevel": 1,
            "botWeapon": 7,
            "isUnlimitedSpeed": False,
        }

    def test_dim1_duplicate_keys_and_key_order_consistency(self) -> None:
        from protocol_client.amf3 import Encoder

        # Construct raw AMF3 sealed object with duplicate 'sceneId' member
        def encode_dup_scene(first_scene: int, second_scene: int) -> bytes:
            enc = Encoder()
            enc.out.append(10)
            enc.u29(0x2B)
            enc.string_body("common.net.APC")
            enc.string_body("functionName")
            enc.string_body("parameters")
            enc.value("createRoom")
            # parameters = [room_obj]
            enc.out.append(9)
            enc.u29((1 << 1) | 1)
            enc.string_body("")
            pairs = [
                ("roomName", "重复键测试"),
                ("password", ""),
                ("raceType", 2),
                ("subRaceType", 0),
                ("ruleType", 3),
                ("ruleValue", 9),
                ("limitNumber", 16),
                ("sceneId", first_scene),
                ("sceneId", second_scene),
            ]
            enc.out.append(10)
            enc.u29((len(pairs) << 4) | 0x03)
            enc.string_body("bean.RoomInfo")
            for k, _ in pairs:
                enc.string_body(k)
            for _, v in pairs:
                enc.value(v)
            enc.string_body("")
            return bytes(enc.out)

        # Last-write-wins: 921 then 910 -> decoded as 910 -> rejected (2007), never stored
        d1 = decode_apc(encode_dup_scene(921, 910))
        self.assertEqual(d1["parameters"][0]["sceneId"], 910)
        self.assertEqual(self.run_goal.validate(d1["parameters"][0], 1, False), 2007)

        # Last-write-wins: 910 then 921 -> decoded as 921 -> accepted (0) and persisted as 921
        d2 = decode_apc(encode_dup_scene(910, 921))
        self.assertEqual(d2["parameters"][0]["sceneId"], 921)
        self.assertEqual(self.run_goal.validate(d2["parameters"][0], 1, False), 0)

        # Reversed key order produces identical validation and wire persistence
        base = self._base_room()
        reversed_room = {"$class": "bean.RoomInfo"}
        for k in reversed([k for k in base if k != "$class"]):
            reversed_room[k] = base[k]
        self.assertEqual(self.run_goal.validate(reversed_room, 1, False), 0)
        decoded_rev = decode_apc(encode_apc("createRoom", [reversed_room]))["parameters"][0]
        self.assertEqual(decoded_rev["sceneId"], 921)
        self.assertEqual(decoded_rev["ruleValue"], 9)

    def test_dim2_type_boundaries_rejected_without_crash_or_mismatch(self) -> None:
        base = self._base_room()
        cases = [
            ("float exact sceneId", {"sceneId": 921.0}, 2007),
            ("float frac sceneId", {"sceneId": 921.9}, 2007),
            ("str numeric sceneId", {"sceneId": "921"}, 2007),
            ("str alpha sceneId", {"sceneId": "abc"}, 2007),
            ("bool raceType", {"raceType": True}, 2006),
            ("none raceType", {"raceType": None}, 2006),
            ("neg raceType", {"raceType": -2}, 2006),
            ("huge int sceneId", {"sceneId": 1 << 40}, 2007),
            ("float ruleValue", {"ruleValue": 9.0}, 2009),
            ("str ruleType", {"ruleType": "3"}, 2008),
            ("bool limitNumber", {"limitNumber": True}, 2004),
            ("neg limitNumber", {"limitNumber": -16}, 2004),
        ]
        for label, patch, expected_code in cases:
            with self.subTest(case=label):
                self.assertEqual(
                    self.run_goal.validate({**base, **patch}, 1, allow_cross=False),
                    expected_code,
                )

    def test_dim3_omitted_vs_explicit_zero_vs_null(self) -> None:
        base = self._base_room()
        # createRoom: omitted / 0 / None sceneId all -> 2007
        omitted_scene = {k: v for k, v in base.items() if k != "sceneId"}
        self.assertEqual(self.run_goal.validate(omitted_scene, 1, False), 2007)
        self.assertEqual(self.run_goal.validate({**base, "sceneId": 0}, 1, False), 2007)
        self.assertEqual(self.run_goal.validate({**base, "sceneId": None}, 1, False), 2007)

        # createRoom: omitted / 0 / None subRaceType all -> 0 (valid)
        omitted_sub = {k: v for k, v in base.items() if k != "subRaceType"}
        self.assertEqual(self.run_goal.validate(omitted_sub, 1, False), 0)
        self.assertEqual(self.run_goal.validate({**base, "subRaceType": 0}, 1, False), 0)
        self.assertEqual(self.run_goal.validate({**base, "subRaceType": None}, 1, False), 0)

    def test_dim4_pipelined_frames_no_toctou_inconsistency(self) -> None:
        import select
        import struct

        srv = self.run_goal.SelfBuiltLobby(port=0, allow_cross=False)
        srv.start()
        cli = self.run_goal.Client(srv.host, srv.port)
        try:
            cli.rpc("enterChannel", ["token", 1099])

            # Send createRoom(valid 921) + updateRoom(illegal 910) back-to-back in one sendall
            p1 = encode_apc("createRoom", [self._base_room()])
            p2 = encode_apc("updateRoom", [{**self._base_room(), "sceneId": 910}])
            cli.s.sendall(
                struct.pack(">I", len(p1) + 1) + b"\x00" + p1
                + struct.pack(">I", len(p2) + 1) + b"\x00" + p2
            )
            n = struct.unpack(">I", self.run_goal.read_exact(cli.s, 4))[0]
            rep1 = decode_apc(self.run_goal.read_exact(cli.s, n)[1:])
            self.assertEqual(rep1["functionName"], "callBackJoinRoom")
            rid = int(rep1["parameters"][1]["roomId"])

            # Illegal updateRoom produced no reply and did NOT mutate persisted sceneId
            readable, _, _ = select.select([cli.s], [], [], 0.25)
            self.assertEqual(readable, [])

            # Send two consecutive updateRoom frames: valid ruleValue=13 then illegal ruleValue=20
            u1 = encode_apc("updateRoom", [{**self._base_room(), "roomId": rid, "ruleValue": 13}])
            u2 = encode_apc("updateRoom", [{**self._base_room(), "roomId": rid, "ruleValue": 20}])
            cli.s.sendall(
                struct.pack(">I", len(u1) + 1) + b"\x00" + u1
                + struct.pack(">I", len(u2) + 1) + b"\x00" + u2
            )
            n2 = struct.unpack(">I", self.run_goal.read_exact(cli.s, 4))[0]
            rep2 = decode_apc(self.run_goal.read_exact(cli.s, n2)[1:])
            self.assertEqual(rep2["functionName"], "callBackRefreshCurrentRoom")
            self.assertEqual(rep2["parameters"][0]["ruleValue"], 13)

            # Verify persisted roomList state matches validated values exactly
            rl = cli.rpc("roomList", [])
            stored = next(r for r in rl["parameters"][0] if int(r["roomId"]) == rid)
            self.assertEqual(stored["sceneId"], 921)
            self.assertEqual(stored["ruleValue"], 13)
        finally:
            cli.close()
            srv.stop()

    def test_dim5_class_alias_routing_consistency(self) -> None:
        import select
        import struct

        srv = self.run_goal.SelfBuiltLobby(port=0, allow_cross=False)
        srv.start()
        cli = self.run_goal.Client(srv.host, srv.port)
        try:
            cli.rpc("enterChannel", ["token", 1099])
            for bad_cls in (
                "bean.RoomInfoEx",
                "bean.RoomInfo2",
                "groom_contract.v1.bean.GlobalRoomInfo",
                None,
            ):
                with self.subTest(alias=bad_cls):
                    obj = self._base_room()
                    if bad_cls is None:
                        obj.pop("$class", None)
                    else:
                        obj["$class"] = bad_cls
                    pkt = encode_apc("createRoom", [obj])
                    cli.s.sendall(struct.pack(">I", len(pkt) + 1) + b"\x00" + pkt)
                    readable, _, _ = select.select([cli.s], [], [], 0.2)
                    self.assertEqual(readable, [])
            # Verify nothing was persisted from rejected aliases
            rl = cli.rpc("roomList", [])
            self.assertEqual(rl["parameters"][0], [])
        finally:
            cli.close()
            srv.stop()


if __name__ == "__main__":
    unittest.main()
