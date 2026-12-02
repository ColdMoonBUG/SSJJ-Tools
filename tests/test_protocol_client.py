"""Protocol compatibility checks without account credentials or network access."""

from __future__ import annotations

import unittest
import threading
import io
import json
import tempfile
from pathlib import Path
from unittest.mock import MagicMock, patch

from protocol_client.amf3 import decode_apc, encode_apc
from protocol_client.battle_bridge import (BattleLaunchConfig, encode_boot_config,
                                           encode_launch_arg)
from protocol_client.catalog import OfficialCatalog
from protocol_client.codec import (base62_decode, base62_encode, battle_apc,
                                   battle_login_data, decode_fields, parse_battle_frame)
from protocol_client.lobby_probe import flashvars_from_page
from protocol_client.session import LobbySession, _normalize_room_user, parse_hall_config_xml
from protocol_client.ui_server import ClientState, main as ui_main, run_ui_server


class ProtocolClientTests(unittest.TestCase):
    def test_base62_escaped_roundtrip(self) -> None:
        for raw in (b"\x00", b"\xff\xff\xff", bytes(range(256))):
            self.assertEqual(base62_decode(base62_encode(raw)), raw)
        self.assertEqual(base62_encode(b"\xff\xff\xff"), "9C9C9C9C")

    def test_battle_frame_matches_recorded_wire_sample(self) -> None:
        frame = bytes.fromhex(
            "00000018 0842 1214 0837 1033 18d00f 20d00f 505a 581e 600a 683a 703c")
        method, content = parse_battle_frame(frame)
        self.assertEqual(method, 66)
        self.assertEqual([(f.number, f.value) for f in decode_fields(content)][:2],
                         [(1, 55), (2, 51)])

    def test_battle_login_tag_numbers(self) -> None:
        login = battle_login_data(1001, 2002, "123456", "signed")
        self.assertEqual([f.number for f in decode_fields(login)],
                         [1, 2, 3, 4, 200, 202])
        outer = battle_apc(2, login)
        self.assertEqual(parse_battle_frame(outer), (2, login))

    def test_lobby_apc_and_duplicate_flashvars(self) -> None:
        payload = encode_apc("loginV3", ["hero", 1, "123", "sign", 1,
                                         {"clientIp": ""}, ""])
        decoded = decode_apc(payload)
        self.assertEqual(decoded["$class"], "common.net.APC")
        self.assertEqual(decoded["functionName"], "loginV3")
        self.assertEqual(decoded["parameters"][5], {"clientIp": ""})
        page = (b"flashvars.extParams='%7B%22clientIp%22%3A%22%22%7D';"
                b"flashvars.extParams='{\\\"clientIp\\\":\\\"\\\"}';"
                b"flashvars.username='hero';flashvars.timestamp='123';"
                b"flashvars.sign='sign';flashvars.isadult='1';"
                b"flashvars.resurl='https://example.com/s5/';")
        vars = flashvars_from_page(page)
        self.assertEqual(vars["extParams"], "%7B%22clientIp%22%3A%22%22%7D")

    def test_boot_config_protobuf_and_base62_roundtrip(self) -> None:
        cfg = BattleLaunchConfig(
            resource_base="http://cdn.4399ssjj.com/s5",
            battle_server_ip="jh3042.ssjj.abd007.com",
            battle_server_tcp_port=1811,
            battle_server_udp_port=1961,
            room_id=22654851490443,
            user_id=14101836,
            char_id=1000921282987,
            timestamp="1700000000000",
            sign="deadbeefdeadbeefdeadbeefdeadbeef",
            server_id=5,
            login_id=9,
            generate_id=1,
            window_mode="borderless",
            is_new_player="false",
        )
        raw = encode_boot_config(cfg)
        token = encode_launch_arg(cfg)
        self.assertEqual(base62_decode(token), raw)
        fields = {f.number: f for f in decode_fields(raw)}
        for required_tag in (1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 12, 17, 18, 23, 25, 26, 27, 28, 37):
            self.assertIn(required_tag, fields)
        # Critical wire-type checks that caused ProtoException earlier:
        self.assertEqual(fields[17].wire_type, 0)  # LoginId MUST be Int32 varint
        self.assertEqual(fields[23].wire_type, 2)  # WindowMode MUST be String
        self.assertEqual(fields[25].wire_type, 2)  # IsNewPlayer MUST be String
        self.assertNotIn(24, fields)               # GameEngine omitted like official 5_64

    def test_hall_config_xml_and_warehouse_hydration(self) -> None:
        xml = (
            b"<config><servers>tc-gz.4399ssjj3.com:2000|tc-sh.4399ssjj3.com:2000</servers>"
            b"<externalURL>https://ext.example</externalURL>"
            b"<statURL>https://stat.example</statURL>"
            b"<sceneTcpProxy>1.2.3.4:9000</sceneTcpProxy></config>"
        )
        parsed = parse_hall_config_xml(xml)
        self.assertEqual(parsed["endpoints"][0], ("tc-gz.4399ssjj3.com", 2000))
        self.assertEqual(parsed["sceneTcpProxy"], "1.2.3.4:9000")

        catalog = OfficialCatalog()
        hydrated = catalog.hydrate_user_state({
            "playerName": "测试战士",
            "lv": 88,
            "vipLv": 5,
            "gp": 123456,
            "gold": 789,
            "characterId": 556677,
            "selectedBagIndex": 1,
            "storageMap": {
                "1001": {"id": "1001", "tid": 101, "type": 1, "expiredTime": 0},
                "1002": {"id": "1002", "tid": 202, "type": 2, "expiredTime": 0},
            },
            "bagArray": [
                {"masterWeapon": "1001", "secondaryWeapon": "1002"},
            ],
        }, server_name="联通二区")
        self.assertEqual(hydrated["profile"]["playerName"], "测试战士")
        self.assertEqual(len(hydrated["warehouse"]), 2)
        self.assertEqual(len(hydrated["bags"]), 5)
        self.assertIn(0, hydrated["warehouse"][0]["equippedBags"])

    def test_weapon_slots_follow_battle_table_and_bag_fallback(self) -> None:
        catalog = OfficialCatalog()
        self.assertEqual(catalog.lookup_item(15100, 1)["slotLabel"], "近战武器")
        self.assertEqual(catalog.lookup_item(15532, 1)["slotLabel"], "投掷武器")
        self.assertEqual(catalog.lookup_item(15950, 1)["slotLabel"], "投掷武器")
        hydrated = catalog.hydrate_user_state({
            "storageMap": {
                "11": {"id": "11", "tid": 15100, "type": 1},
                "12": {"id": "12", "tid": 15532, "type": 1},
                "13": {"id": "13", "tid": 99999999, "type": 1},
            },
            "bagArray": [{"closedWeapon": "11", "bom1": "12", "bom2": "13"}],
        })
        by_id = {item["tid"]: item for item in hydrated["warehouse"]}
        self.assertEqual(by_id[15100]["slotLabel"], "近战武器")
        self.assertEqual(by_id[15532]["slotLabel"], "投掷武器")
        self.assertEqual(by_id[99999999]["slotLabel"], "投掷武器")
        self.assertEqual(len(hydrated["bags"][0]["slots"]), 7)

    def test_weapon_quality_matches_official_storage_filter(self) -> None:
        catalog = OfficialCatalog()
        self.assertEqual(len(catalog.weapon_speciality), 2056)
        expected = {
            16430: "传说品质",  # weaponType 8
            12420: "黄金（NEW）",  # weaponType 6
            12320: "黄金品质",  # weaponType 2
            12290: "英雄品质",  # weaponType 1
            16390: "卓越品质",  # weaponType 3
            1970182: "其它品质",  # weaponType 9
        }
        for item_id, quality in expected.items():
            with self.subTest(item_id=item_id):
                self.assertEqual(catalog.lookup_item(item_id, 1)["quality"], quality)
        hydrated = catalog.hydrate_user_state({
            "storageMap": {
                "41": {"id": "41", "tid": 16430, "type": 1,
                       "extBean": {"store": True}},
                "42": {"id": "42", "tid": 12420, "type": 1},
            }
        })
        favorites = {item["tid"] for item in hydrated["warehouse"] if item["favorite"]}
        self.assertEqual(favorites, {16430})

    def test_selected_avatar_comes_from_official_avatar_bag(self) -> None:
        catalog = OfficialCatalog()
        self.assertEqual(catalog.lookup_item(8, 2)["faction"], "雷霆战警")
        self.assertEqual(catalog.lookup_item(29, 2)["faction"], "风暴联盟")
        profile = catalog.hydrate_user_state({
            "selectAvatarBagIndex": 1,
            "avatarBagData": [
                {"rootAvatarCTID": 8, "rootAvatarTID": 29},
                {"rootAvatarCTID": 30, "rootAvatarTID": 261},
            ],
            "rootAvatarDataCT": {"rootAvatarId": 8},
            "rootAvatarDataT": {"rootAvatarId": 29},
        })["profile"]
        self.assertEqual(profile["selectedAvatarCTId"], 30)
        self.assertEqual(profile["selectedAvatarTId"], 261)
        self.assertEqual(profile["avatarBagCount"], 2)

    def test_avatar_rpc_uses_official_parameters_and_reply(self) -> None:
        session = LobbySession.__new__(LobbySession)
        session.lock = threading.RLock()
        session.main = object()
        session.user_info = {
            "avatarBagData": [{"rootAvatarCTID": 8, "rootAvatarTID": 29}],
            "rootAvatarDataHashMap": {"8": {}, "30": {}},
            "selectAvatarBagIndex": 0,
        }
        with patch("protocol_client.session._send") as send, patch(
            "protocol_client.session._await",
            return_value={"parameters": [1, [{"rootAvatarCTID": 30, "rootAvatarTID": 29}], 30]},
        ):
            result = session.equip_avatar(0, 30)
            self.assertTrue(result["ok"])
            send.assert_called_once_with(session.main, "equipRootAvatar", [0, 30])
        self.assertEqual(session.user_info["avatarBagData"][0]["rootAvatarCTID"], 30)
        with patch("protocol_client.session._send") as send, patch(
            "protocol_client.session._await", return_value={"parameters": [1, 0, 30]},
        ):
            result = session.select_avatar_bag(0)
            self.assertTrue(result["ok"])
            send.assert_called_once_with(session.main, "selectAvatarBag", [0])

    def test_ui_client_state_bootstrap(self) -> None:
        state = ClientState(replay_capture=False)
        try:
            payload = state.get_bootstrap_payload()
            self.assertFalse(payload["connected"])
            self.assertGreaterEqual(len(payload["servers"]), 10)
            self.assertGreaterEqual(len(payload["raceTypes"]), 5)
        finally:
            state.close()

    def test_windowed_exe_can_start_without_stdout(self) -> None:
        server = MagicMock()
        server.server_address = ("127.0.0.1", 63981)
        with patch("protocol_client.ui_server.ClientState"), patch(
            "protocol_client.ui_server.ThreadingHTTPServer", return_value=server
        ), patch("protocol_client.ui_server.print", side_effect=OSError(22, "Invalid argument"), create=True):
            self.assertEqual(run_ui_server(open_window=False), 0)
        server.serve_forever.assert_called_once()
        server.server_close.assert_called_once()

    def test_toolbox_login_finishes_before_local_window_opens(self) -> None:
        events = []
        state = MagicMock()
        state.login.side_effect = lambda *args: events.append(("login", args))
        server = MagicMock()
        server.server_address = ("127.0.0.1", 63981)
        with tempfile.TemporaryDirectory() as folder, patch(
            "protocol_client.ui_server.ClientState", return_value=state
        ), patch("protocol_client.ui_server.ThreadingHTTPServer", return_value=server), patch(
            "protocol_client.ui_server.open_desktop_window",
            side_effect=lambda url: events.append(("window", url)),
        ):
            status = str(Path(folder) / "startup.json")
            result = run_ui_server(initial_login={
                "username": "demo", "password": "secret", "sid": 11,
                "serverName": "电信六区",
            }, status_file=status)
            self.assertEqual(result, 0)
            self.assertEqual([event[0] for event in events], ["login", "window"])
            self.assertEqual(events[0][1][2:], (11, "电信六区"))
            self.assertTrue(json.loads(Path(status).read_text(encoding="utf-8"))["ok"])

    def test_toolbox_login_failure_does_not_open_local_window(self) -> None:
        state = MagicMock()
        state.login.side_effect = RuntimeError("official login rejected")
        with tempfile.TemporaryDirectory() as folder, patch(
            "protocol_client.ui_server.ClientState", return_value=state
        ), patch("protocol_client.ui_server.open_desktop_window") as open_window:
            status = str(Path(folder) / "startup.json")
            self.assertEqual(run_ui_server(
                initial_login={"username": "demo", "password": "secret", "sid": 11},
                status_file=status,
            ), 1)
            self.assertFalse(json.loads(Path(status).read_text(encoding="utf-8"))["ok"])
            open_window.assert_not_called()

    def test_stdin_login_preserves_selected_chinese_server(self) -> None:
        login = {"username": "demo", "password": "secret", "sid": 11,
                 "serverName": "电信六区"}
        stdin = MagicMock()
        stdin.buffer = io.BytesIO((json.dumps(login, ensure_ascii=False) + "\n").encode("utf-8"))
        with patch("protocol_client.ui_server.sys.stdin", stdin), patch(
            "protocol_client.ui_server.run_ui_server", return_value=0
        ) as serve:
            self.assertEqual(ui_main(["--login-stdin", "--sid", "11"]), 0)
        self.assertEqual(serve.call_args.kwargs["initial_login"], login)

    def test_official_room_16p_observer_and_mode_map_mapping(self) -> None:
        catalog = OfficialCatalog()
        self.assertEqual(catalog.lookup_mode_name(2), "爆破战")
        self.assertIn("团", catalog.lookup_mode_name(3))
        self.assertIn("刀战", catalog.lookup_mode_name(4, 41))
        self.assertEqual(catalog.lookup_map(12)["name"], "冰雪堡垒")
        self.assertIn("沙漠", catalog.lookup_map(1)["name"])

        room = catalog.format_room_row({
            "roomId": (79 << 38) + 8888,
            "roomDisplayId": 15,
            "roomName": "8v8爆破来人",
            "raceType": 2,
            "sceneId": 1,
            "battleNumber": 14,
            "accessNumber": 15,
            "gameLimitNumber": 16,
            "limitNumber": 18,
            "observerFlag": True,
            "status": 0,
            "gameStatus": 0,
            "createCharacterId": 10001,
        })
        self.assertEqual(room["roomDisplayId"], 15)
        self.assertEqual(room["gameLimitNumber"], 16)
        self.assertEqual(room["battleNumber"], 14)
        self.assertEqual(room["observerLimit"], 2)
        self.assertEqual(room["observerNumber"], 1)
        self.assertEqual(room["statusLabel"], "等待中")

        # Ensure clan teamId does NOT corrupt match camp `team` (1=CT, 2=T)
        u = _normalize_room_user(
            {"characterId": 10001, "playerName": "房主", "team": 2, "teamId": 888888,
             "observerFlag": False, "readyGame": 1, "inGameServer": False, "lv": 100, "vipLv": 6},
            owner_id=10001,
            my_ids={10001},
        )
        self.assertEqual(u["team"], 2)
        self.assertTrue(u["isOwner"])
        self.assertTrue(u["isSelf"])
        self.assertTrue(u["ready"])

        # Typed AMF3 bean.RoomInfo roundtrip for createRoom
        pkt = encode_apc("createRoom", [{"$class": "bean.RoomInfo", "roomName": "测试房", "gameLimitNumber": 16, "limitNumber": 18}])
        dec = decode_apc(pkt)
        self.assertEqual(dec["parameters"][0]["$class"], "bean.RoomInfo")
        self.assertEqual(dec["parameters"][0]["gameLimitNumber"], 16)


if __name__ == "__main__":
    unittest.main()
