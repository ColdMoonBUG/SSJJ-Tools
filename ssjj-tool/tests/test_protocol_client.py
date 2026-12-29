"""Protocol compatibility checks without account credentials or network access."""

from __future__ import annotations

import unittest
import threading
import socket
import struct
import io
import json
import os
import tempfile
from http.server import ThreadingHTTPServer
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen
from unittest.mock import MagicMock, patch

from protocol_client.amf3 import decode_apc, encode_apc
from protocol_client.battle_bridge import (BattleLaunchConfig, build_unity_command,
                                           encode_boot_config,
                                           encode_launch_arg, encode_unity_proxy,
                                           handle_battle_proxy_frame,
                                           run_battle_proxy_relay)
from protocol_client.catalog import OfficialCatalog
from protocol_client.codec import (base62_decode, base62_encode, battle_apc,
                                   battle_login_data, decode_fields, field_bytes,
                                   field_varint, parse_battle_frame)
from protocol_client.lobby_probe import flashvars_from_page
from protocol_client.session import LobbySession, _normalize_room_user, parse_hall_config_xml
from protocol_client.ui_server import (ClientState, _acquire_account_instance,
                                       _release_account_instance, main as ui_main,
                                       make_handler,
                                       run_ui_server)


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
                         [1, 2, 3, 4, 200])
        outer = battle_apc(2, login)
        self.assertEqual(parse_battle_frame(outer), (2, login))
        unity_login = battle_login_data(1001, 2002, "123456", "signed", np_gray=True)
        self.assertEqual([f.number for f in decode_fields(unity_login)][-1], 202)

    def test_battle_room_lookup_uses_fake_lobby_proxy(self) -> None:
        self.assertEqual(encode_unity_proxy("onGetRoomInfo", "sign", [b'{"roomId":12}']),
                         battle_apc(23, bytes.fromhex(
                             "080112047369676E1A0D6F6E476574526F6F6D496E666F"
                             "220D7B22726F6F6D4964223A31327D")))
        # This is the same UnityProxyData wire layout serialized by SSJJ.Contract.dll.
        query = battle_apc(199, field_varint(1, 1) +
                           field_bytes(2, "signed") + field_bytes(3, "getRoomInfo"))
        room = {"channelName": "自由频道", "channelId": 82, "roomId": 514,
                "roomName": "测试房间", "limitNumber": 18, "battleType": 0}
        conn = MagicMock()
        self.assertTrue(handle_battle_proxy_frame(conn, query, room, "signed"))
        method, content = parse_battle_frame(conn.sendall.call_args.args[0])
        self.assertEqual(method, 23)
        fields = {f.number: f.value for f in decode_fields(content)}
        self.assertEqual(fields[3], b"onGetRoomInfo")
        self.assertEqual(json.loads(fields[4]), room)
        conn.reset_mock()
        self.assertFalse(handle_battle_proxy_frame(conn, query, room, "other-key"))
        conn.sendall.assert_not_called()

        # Tolerate forwarded UnityProxyData when BattleServer omits Key.
        keyless_query = battle_apc(199, field_varint(1, 1) + field_bytes(3, "getRoomInfo"))
        self.assertTrue(handle_battle_proxy_frame(conn, keyless_query, room, "signed"))

        conn.reset_mock()
        friend_query = battle_apc(199, field_varint(1, 1) +
                                  field_bytes(3, "getFriendlyFlag") +
                                  field_bytes(4, '{"Cid":1234,"PlayerName":"test"}'))
        self.assertTrue(handle_battle_proxy_frame(conn, friend_query, room, "signed"))
        method, content = parse_battle_frame(conn.sendall.call_args.args[0])
        self.assertEqual(method, 23)
        fields = {f.number: f.value for f in decode_fields(content)}
        self.assertEqual(fields[3], b"onGetFriendlyFlag")
        self.assertEqual(json.loads(fields[4]),
                         {"Friendly": False, "Cid": 1234, "PlayerName": "test"})


        fake, server = socket.socketpair()
        stop = threading.Event()
        def run_relay_without_disk_log():
            with patch("protocol_client.battle_bridge.trace_protocol_event"):
                run_battle_proxy_relay(fake, room, "signed", stop)
        worker = threading.Thread(target=run_relay_without_disk_log, daemon=True)
        try:
            server.settimeout(3)
            worker.start()
            server.sendall(query)
            header = server.recv(4)
            length = int.from_bytes(header, "big")
            body = bytearray()
            while len(body) < length:
                body.extend(server.recv(length - len(body)))
            method, content = parse_battle_frame(header + bytes(body))
            self.assertEqual(method, 23)
            self.assertEqual(json.loads(next(f.value for f in decode_fields(content)
                                             if f.number == 4)), room)
        finally:
            stop.set()
            fake.close()
            server.close()
            worker.join(timeout=2)

    def test_launch_config_reads_kill_icons_from_official_setting_json(self) -> None:
        session = LobbySession.__new__(LobbySession)
        session.game_start_count = 0
        session.vars = {"serverId": "5", "resurl": "http://example.invalid/s5/"}
        session.hall_config = {"platform": "4399"}
        session.user_id = 123
        session.user_info = {
            "userId": 456, "loginId": 9, "operatorId": 1,
            "settingBean": {"otherSettingString": json.dumps({
                "killIcon": ["ak47_legend_ct_default", "awm_legend_ct_headshotkill",
                             "awm_legend_t_knife", "awm_legend_ct_awakekill"]})},
        }
        cfg = session.build_battle_launch_config({
            "serverPort": 1810, "serverIp": "example.invalid", "roomId": 12345,
            "characterId": 987, "timestamp": "123456", "passwordStr": "signed"})
        self.assertEqual(cfg.self_kill_icons[0], "ak47_legend_ct_default")
        self.assertEqual(cfg.self_kill_icons[1], "awm_legend_ct_headshotkill")
        fields = {f.number: f.value for f in decode_fields(encode_boot_config(cfg))}
        self.assertEqual([fields[i].decode() for i in (33, 34, 35, 36)],
                         cfg.self_kill_icons)

        session.user_info["settingBean"] = {}
        fallback_cfg = session.build_battle_launch_config({
            "serverPort": 1810, "serverIp": "example.invalid", "roomId": 12345,
            "characterId": 987, "timestamp": "123456", "passwordStr": "signed"})
        self.assertEqual(fallback_cfg.self_kill_icons,
                         ["defaultkill", "headshot", "knifekill", "defaultkill"])
        self.assertNotIn("-force-d3d11", build_unity_command(Path("battle.exe"), fallback_cfg))

    def test_launch_config_uses_current_hall_config_fields(self) -> None:
        session = LobbySession.__new__(LobbySession)
        session.game_start_count = 0
        session.vars = {"serverId": "5", "resurl": "https://example.invalid/s5/"}
        session.hall_config = parse_hall_config_xml(
            b"<config><servers>example.invalid:2000</servers>"
            b"<externalURL>https://external.invalid/</externalURL>"
            b"<statURL>https://stat.invalid/</statURL>"
            b"<sceneTcpProxy>scene.invalid:2300</sceneTcpProxy>"
            b"<signConfigFileName>signed.json</signConfigFileName>"
            b"<direct_proxy_isp>telecom</direct_proxy_isp>"
            b"<SpeechControlClose>true</SpeechControlClose></config>"
        )
        session.user_id = 987
        session.user_info = {"userId": 456, "loginId": 9, "operatorId": 1,
                             "isp": "telecom", "isDebugAccount": True,
                             "settingBean": {"unityWindowModel": "1",
                                             "otherSettingString": '{"useD3d11":true}'}}
        cfg = session.build_battle_launch_config({
            "serverPort": 1810, "serverIp": "example.invalid", "roomId": 12345,
            "characterId": 987, "timestamp": "123456", "passwordStr": "signed"})
        fields = {f.number: f.value for f in decode_fields(encode_boot_config(cfg))}
        self.assertEqual(fields[11], b"https://external.invalid/")
        self.assertEqual(fields[14], 1)
        self.assertEqual(fields[15], 1)
        self.assertEqual(fields[16], b"https://stat.invalid/")
        self.assertEqual(fields[20], b"scene.invalid:2300")
        self.assertEqual(fields[22], b"signed.json")
        self.assertEqual(fields[26], 1)
        self.assertEqual(fields[23], b"exclusive")
        self.assertIn("-force-d3d11", build_unity_command(Path("battle.exe"), cfg))

    def test_battle_does_not_launch_without_official_token_or_stage1_login(self) -> None:
        session = LobbySession.__new__(LobbySession)
        session.lock = threading.RLock()
        session.main = None
        session.battle_pre_sock = None
        session._battle_pre_stop = None
        session.battle_bridge = None
        session.channel_rooms = {}
        session.current_room = None
        session.current_channel_id = 0
        session.channels = {}
        cfg_mock = MagicMock(
            room_id=123,
            battle_server_ip="127.0.0.1",
            battle_server_tcp_port=1810,
            battle_server_udp_port=1960,
            char_id=987,
            timestamp="123456",
            sign="signed",
        )
        ticket = {"roomId": 123}
        with patch.object(session, "build_battle_launch_config", return_value=cfg_mock), patch.object(
            session, "request_battle_token", return_value=""
        ), patch("protocol_client.seamless_proxy.pre_handshake_battle_server") as handshake, patch(
            "protocol_client.seamless_proxy.launch_unity_battle"
        ) as launch, patch("protocol_client.session.trace_protocol_event"), patch(
            "protocol_client.seamless_proxy.trace_protocol_event"
        ):
            result = session.launch_battle_from_ticket(ticket)
            self.assertFalse(result["ok"])
            handshake.assert_not_called()
            launch.assert_not_called()

        pre_socket = MagicMock()
        with patch.object(session, "build_battle_launch_config", return_value=cfg_mock), patch.object(
            session, "request_battle_token", return_value="issued-token"
        ), patch("protocol_client.seamless_proxy.pre_handshake_battle_server",
                 return_value=(pre_socket, False, "login rejected")), patch(
            "protocol_client.seamless_proxy.time.sleep"
        ), patch(
            "protocol_client.seamless_proxy.launch_unity_battle"
        ) as launch, patch("protocol_client.session.trace_protocol_event"), patch(
            "protocol_client.seamless_proxy.trace_protocol_event"
        ):
            result = session.launch_battle_from_ticket(ticket)
            self.assertFalse(result["ok"])
            self.assertFalse(result["pre_handshake_ok"])
            self.assertEqual(pre_socket.close.call_count, 3)
            launch.assert_not_called()

    def test_bomb_round_start_proactive_reconnect_and_auto_leave_room(self) -> None:
        from protocol_client.seamless_proxy import (
            SeamlessBattleBridge,
            parse_room_race_type,
        )

        # Verify RoomData (method 12) raceType parser
        room_data_bomb = field_varint(1, 2) + field_varint(2, 12)
        self.assertEqual(parse_room_race_type(room_data_bomb), 2)

        lobby = MagicMock()
        lobby.joined_room = True
        lobby.channel_rooms = {}
        lobby.current_room = {"roomId": 12345, "raceType": 2, "roomName": "爆破房"}
        lobby.current_channel_id = 82
        lobby.channels = {82: {"name": "爆破频道"}}
        cfg = BattleLaunchConfig(
            resource_base="http://cdn.4399ssjj.com/s5",
            battle_server_ip="127.0.0.1",
            battle_server_tcp_port=1810,
            battle_server_udp_port=1960,
            room_id=12345,
            user_id=100,
            char_id=200,
            timestamp="1700000000",
            sign="sig",
        )
        bridge = SeamlessBattleBridge(
            lobby,
            cfg,
            initial_race_type=2,
            auto_leave_room=True,
            proactive_bomb_reconnect=True,
        )
        self.assertTrue(bridge.is_bomb_mode)

        # 1) Auto leave room triggers once upon entering battle
        bridge._leave_lobby_room_once()
        for _ in range(20):
            if lobby.leave_room.called:
                break
            threading.Event().wait(0.02)
        lobby.leave_room.assert_called_once()
        bridge._leave_lobby_room_once()
        lobby.leave_room.assert_called_once()

        # 2) Bomb new round start (62 -> 13) triggers proactive seamless reconnect after 1s delay
        bridge.entered_map.set()
        bridge.last_connect_ts = 0.0
        called_reasons: list[str] = []

        def fake_reconnect(reason: str, headless: bool) -> bool:
            called_reasons.append(reason)
            return True

        with patch.object(bridge, "reconnect_upstream", side_effect=fake_reconnect), patch(
            "protocol_client.seamless_proxy.time.sleep"
        ) as mocked_sleep:
            bridge._trigger_proactive_round_start_reconnect(headless=True, delay_sec=1.0)
            for _ in range(20):
                if called_reasons:
                    break
                threading.Event().wait(0.03)
        mocked_sleep.assert_any_call(1.0)
        self.assertEqual(called_reasons, ["bomb_round_start_1s"])
        bridge.close()

    def test_room_start_reports_battle_preflight_failure_to_ui(self) -> None:
        session = MagicMock()
        session.main = object()
        session.lock = threading.RLock()
        session.pending_battle_ticket = None
        session.start_game.return_value = {"ok": True, "ticket": {"roomId": 123}}
        state = MagicMock()
        state.session = session
        state._trigger_battle_launch.return_value = {"ok": False, "error": "战斗服预登录失败"}
        state._room_state_dict.return_value = {"inRoom": True}
        server = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(state))
        worker = threading.Thread(target=server.serve_forever, daemon=True)
        try:
            worker.start()
            req = Request(f"http://127.0.0.1:{server.server_port}/api/room/start",
                          data=b"{}", headers={"Content-Type": "application/json"},
                          method="POST")
            with self.assertRaises(HTTPError) as caught:
                urlopen(req, timeout=3)
            self.assertEqual(caught.exception.code, 502)
            body = json.loads(caught.exception.read())
            self.assertFalse(body["ok"])
            self.assertEqual(body["error"], "战斗服预登录失败")
        finally:
            server.shutdown()
            server.server_close()
            worker.join(timeout=2)

    def test_create_room_uses_official_player_limit_even_with_observers(self) -> None:
        session = LobbySession.__new__(LobbySession)
        session.lock = threading.RLock()
        session.current_channel_id = 82
        session.channel = MagicMock()
        with patch.object(session, "ensure_channel"), patch.object(
            session, "_apply_join_reply"
        ), patch("protocol_client.session._send") as send, patch(
            "protocol_client.session._await", return_value={"functionName": "callBackJoinRoom"}
        ):
            session.create_room(game_limit=16, observer_flag=True)
        room = send.call_args.args[2][0]
        self.assertEqual(send.call_args.args[1], "createRoom")
        self.assertEqual(room["limitNumber"], 16)
        self.assertEqual(room["gameLimitNumber"], 0)
        self.assertTrue(room["observerFlag"])

    def test_room_chat_uses_official_create_message_and_battle_uses_create_battle_message(self) -> None:
        session = LobbySession.__new__(LobbySession)
        session.lock = threading.RLock()
        session.main = MagicMock()
        session.channel = None
        session.joined_room = True
        session.user_info = {"playerName": "测试玩家", "characterId": 77}
        session.user_id = 77
        session.room_chat_messages = []
        session._last_self_chat = None
        session._chat_send_times = []
        with patch("protocol_client.session._send") as send:
            result = session.send_room_chat("你好，房间")
            self.assertTrue(result["ok"])
            self.assertEqual(send.call_args.args[0], session.main)
            self.assertEqual(send.call_args.args[1], "createMessage")
            self.assertIn('type="current"', send.call_args.args[2][0])
            self.assertEqual(session.get_room_chat(limit=1)[0]["text"], "你好，房间")

            send.reset_mock()
            result2 = session.send_room_chat("包点有人", channel="battle_team", native=True)
            self.assertTrue(result2["ok"])
            self.assertEqual(send.call_args.args[1], "createBattleMessage")
            self.assertIn('type="battle_team"', send.call_args.args[2][0])

    def test_main_rpc_wait_keeps_interleaved_chat_push(self) -> None:
        session = LobbySession.__new__(LobbySession)
        session.lock = threading.RLock()
        session.user_id = 77
        session.user_info = {"characterId": 77}
        session.current_room = None
        session.room_users = []
        session.room_chat_messages = []
        session._last_self_chat = None
        client, peer = socket.socketpair()
        with client, peer:
            client.settimeout(1)
            session.main = client
            messages = [
                ("callBackAddBattleMessage", [
                    '<message from="Bob" type="battle_all"><body>hello</body></message>'
                ]),
                ("onSelectBag", [2]),
            ]
            for function, params in messages:
                frame = encode_apc(function, params)
                peer.sendall(struct.pack(">I", len(frame) + 1) + b"\x00" + frame)
            result = session.select_bag(2)
        self.assertEqual(result["selectedBagIndex"], 2)
        self.assertEqual(session.get_room_chat()[0]["text"], "hello")

    def test_main_push_drain_routes_chat_to_history(self) -> None:
        session = LobbySession.__new__(LobbySession)
        session.lock = threading.RLock()
        session.main, peer = socket.socketpair()
        session.room_chat_messages = []
        session.current_room = None
        session.room_users = []
        session.user_id = 77
        session.user_info = {"characterId": 77}
        session._last_self_chat = None
        xml = ('<message from="Bob" type="current">'
               '<body>%7B%22arr%22%3A%5B%7B%22type%22%3A3%2C%22text%22%3A%22hi%22%7D%5D%7D</body></message>')
        frame = encode_apc("callBackAddMessage", [xml])
        peer.sendall(struct.pack(">I", len(frame) + 1) + b"\x00" + frame)
        import time as _time
        _time.sleep(0.15)
        session.drain_main_pushes()
        self.assertEqual(session.get_room_chat()[0]["sender"], "Bob")
        self.assertEqual(session.get_room_chat()[0]["text"], "hi")

    def test_room_chat_push_is_normalized(self) -> None:
        session = LobbySession.__new__(LobbySession)
        session.lock = threading.RLock()
        session.user_id = 77
        session.user_info = {"characterId": 77}
        session.current_room = None
        session.room_users = []
        session.room_chat_messages = []
        session._handle_channel_push({"functionName": "callBackAddBattleMessage", "parameters": [
            '<message from="Alice" type="current"><body>%7B%22arr%22%3A%5B%7B%22type%22%3A3%2C%22text%22%3A%22hello%22%7D%5D%7D</body></message>'
        ]})
        self.assertEqual(session.get_room_chat()[0]["sender"], "Alice")
        self.assertEqual(session.get_room_chat()[0]["text"], "hello")

    def test_channel_drop_keeps_room_snapshot_for_restore(self) -> None:
        session = LobbySession.__new__(LobbySession)
        session.lock = threading.RLock()
        session.channel, peer = socket.socketpair()
        session.joined_room = True
        session.current_channel_id = 82
        session.current_room = {"roomId": 82 * (1 << 38) + 7}
        session.room_users = [{"characterId": 77}]
        session._room_password = "pw"
        session.channel_rooms = {}
        try:
            with patch("protocol_client.session.trace_protocol_event"):
                session._drop_channel("test")
            self.assertFalse(session.joined_room)
            self.assertEqual(session._room_reconnect_snapshot["room_id"], 82 * (1 << 38) + 7)
            self.assertEqual(session._room_reconnect_snapshot["password"], "pw")
        finally:
            peer.close()

    def test_room_chat_endpoint_sends_official_message(self) -> None:
        session = MagicMock()
        session.main = object()
        session.battle_bridge = None  # 明确无对局代理 → 走大厅房间聊天分支
        session.send_room_chat.return_value = {"ok": True}
        state = MagicMock()
        state.session = session
        state._room_state_dict.return_value = {"inRoom": True}
        server = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(state))
        worker = threading.Thread(target=server.serve_forever, daemon=True)
        try:
            worker.start()
            req = Request(f"http://127.0.0.1:{server.server_port}/api/room/chat",
                          data=json.dumps({"text": "gl hf"}).encode("utf-8"),
                          headers={"Content-Type": "application/json"}, method="POST")
            body = json.loads(urlopen(req, timeout=3).read())
            self.assertTrue(body["ok"])
            session.send_room_chat.assert_called_once_with("gl hf", channel="current")
        finally:
            server.shutdown()
            server.server_close()
            worker.join(timeout=2)

    def test_battle_chat_send_frame_matches_official_wire(self) -> None:
        from protocol_client.seamless_proxy import (
            SeamlessBattleBridge,
            build_send_battle_chat_frame,
            parse_packet_chat_xml,
        )

        # 上行帧：mid 23 UnityProxyData{Type=CALLMSG, Func=sendBattleChatMessage, Params[0]=JSON}
        frame = build_send_battle_chat_frame("gl hf", "battle_all", "sig")
        method, content = parse_battle_frame(frame)
        self.assertEqual(method, 23)
        fields = {f.number: f.value for f in decode_fields(content)}
        self.assertEqual(fields[1], 1)  # Type=CALLMSG
        self.assertEqual(fields[2], b"sig")  # Key=Sign
        self.assertEqual(fields[3], b"sendBattleChatMessage")
        payload = json.loads(fields[4])
        self.assertEqual(payload, [{"content": "gl hf", "type": "battle_all"}])

        # 下行 XML 解析（ChatJobSystem.cs:439-556 形状，含 XML 转义）
        info = parse_packet_chat_xml(
            '<message from="A&amp;B&lt;Sender&gt;" fromCid="111" to="" type="battle_all">'
            '<body>&lt;&amp; &quot;hello&quot;&gt;</body></message>')
        self.assertEqual(info["sender"], "A&B<Sender>")
        self.assertEqual(info["fromCid"], "111")
        self.assertEqual(info["type"], "battle_all")
        self.assertEqual(info["text"], '<& "hello">')

        # bridge.send_battle_chat 走 up_tcp 并带 sign
        lobby = MagicMock()
        cfg = BattleLaunchConfig(
            resource_base="http://cdn.invalid/s5",
            battle_server_ip="127.0.0.1", battle_server_tcp_port=1810,
            battle_server_udp_port=1960, room_id=1, user_id=1, char_id=1,
            timestamp="1", sign="sig",
        )
        bridge = SeamlessBattleBridge(lobby, cfg, initial_race_type=2)
        bridge.up_tcp = MagicMock()
        bridge.send_battle_chat("gg", "battle_team")
        sent = bridge.up_tcp.sendall.call_args.args[0]
        method, content = parse_battle_frame(sent)
        self.assertEqual(method, 23)
        fields = {f.number: f.value for f in decode_fields(content)}
        self.assertEqual(json.loads(fields[4]), [{"content": "gg", "type": "battle_team"}])

    def test_s2c_battle_chat_199_mirrors_to_lobby_and_queue(self) -> None:
        from protocol_client.seamless_proxy import mirror_chat_queue

        session = LobbySession.__new__(LobbySession)
        session.lock = threading.RLock()
        session.user_id = 77
        session.user_info = {"characterId": 77}
        session.current_room = None
        session.room_users = []
        session.room_chat_messages = []
        session._last_self_chat = None
        from protocol_client.seamless_proxy import SeamlessBattleBridge
        cfg = BattleLaunchConfig(
            resource_base="http://cdn.invalid/s5",
            battle_server_ip="127.0.0.1", battle_server_tcp_port=1810,
            battle_server_udp_port=1960, room_id=1, user_id=1, char_id=1,
            timestamp="1", sign="sig",
        )
        bridge = SeamlessBattleBridge(session, cfg, initial_race_type=2)
        bridge._record_battle_chat(
            '<message from="队友甲" fromCid="999" to="" type="battle_team"><body>包点</body></message>')
        mirror = mirror_chat_queue()
        self.assertEqual(mirror[-1]["sender"], "队友甲")
        self.assertEqual(mirror[-1]["text"], "包点")
        self.assertEqual(mirror[-1]["type"], "battle_team")
        decoded = session.get_room_chat()
        self.assertEqual(decoded[-1]["sender"], "队友甲")
        self.assertEqual(decoded[-1]["text"], "包点")
        self.assertEqual(decoded[-1]["source"], "battle-method-199")

    def test_battle_chat_http_reads_both_sources_without_polling_lobby(self) -> None:
        state = MagicMock()
        sess = state.session
        sess.joined_room = True
        sess.battle_bridge.up_tcp = object()
        sess.get_room_chat.return_value = [
            {"source": "lobby", "text": "大厅回调"},
            {"source": "battle-method-199", "text": "战斗回调"},
        ]
        with ThreadingHTTPServer(("127.0.0.1", 0), make_handler(state)) as server:
            worker = threading.Thread(target=server.serve_forever, daemon=True)
            worker.start()
            try:
                url = f"http://127.0.0.1:{server.server_port}/api/battle/chat"
                with urlopen(url, timeout=3) as response:
                    payload = json.load(response)
                self.assertTrue(payload["chatCaptureActive"])
                self.assertEqual(payload["chatMessages"], sess.get_room_chat.return_value)
                sess.poll_channel_events.assert_not_called()
                sess.maintain_channel.assert_not_called()

                state.session = None
                with urlopen(url, timeout=3) as response:
                    self.assertEqual(json.load(response), {
                        "chatMessages": [], "chatCaptureActive": False,
                    })
            finally:
                server.shutdown()
                worker.join(timeout=2)

    def test_battle_chat_relay_builds_client_xml(self) -> None:
        from protocol_client.seamless_proxy import SeamlessBattleBridge

        # The genuine lobby push reaches Unity even without a Stage-1 connection.
        cfg = BattleLaunchConfig(
            resource_base="http://cdn.invalid/s5",
            battle_server_ip="127.0.0.1", battle_server_tcp_port=1810,
            battle_server_udp_port=1960, room_id=1, user_id=1, char_id=1,
            timestamp="1", sign="sig",
        )
        session = LobbySession.__new__(LobbySession)
        session.lock = threading.RLock()
        session.user_id = 77
        session.user_info = {"characterId": 77}
        session.current_room = None
        session.room_users = []
        session.room_chat_messages = []
        session._last_self_chat = None
        bridge = SeamlessBattleBridge(session, cfg, initial_race_type=2)
        bridge.down_tcp = MagicMock()
        bridge.entered_map.set()
        bridge.up_tcp = MagicMock()
        lobby_xml = ('<message from="%E6%B5%8B%E8%AF%95%E7%8E%A9%E5%AE%B6" fromCid="88" to="" type="current">'
                     '<body>%7B%22arr%22%3A%5B%7B%22type%22%3A3%2C%22text%22%3A%22%E4%BD%A0%E5%A5%BD%22%7D%5D%7D</body></message>')
        res = bridge.relay_chat_to_client(lobby_xml)
        self.assertTrue(res["ok"])
        bridge.up_tcp.sendall.assert_not_called()
        sent = bridge.down_tcp.sendall.call_args.args[0]
        method, content = parse_battle_frame(sent)
        self.assertEqual(method, 199)
        fields = {f.number: f.value for f in decode_fields(content)}
        self.assertEqual(fields[3], b"packetBattleChatMessage")
        xml = fields[4].decode("utf-8")
        self.assertIn('from="测试玩家"', xml)
        self.assertIn('<body>你好</body>', xml)
        self.assertIn('type="battle_all"', xml)  # current → battle_all

        bridge.down_tcp.reset_mock()
        self_xml = ('<message from="%E6%B5%8B%E8%AF%95%E7%8E%A9%E5%AE%B6" fromCid="77" to="" type="battle_team">'
                    '<body>%7B%22arr%22%3A%5B%7B%22type%22%3A3%2C%22text%22%3A%221%22%7D%5D%7D</body></message>')
        self.assertTrue(bridge.relay_chat_to_client(self_xml)["ok"])
        self_sent = bridge.down_tcp.sendall.call_args.args[0]
        _, self_content = parse_battle_frame(self_sent)
        self_fields = {f.number: f.value for f in decode_fields(self_content)}
        self.assertIn('from="我"', self_fields[4].decode("utf-8"))

    def test_native_chat_submits_lobby_rpc_without_self_echo(self) -> None:
        session = LobbySession.__new__(LobbySession)
        session.lock = threading.RLock()
        session.main = MagicMock()
        session.joined_room = True
        session.user_info = {"playerName": "Alice", "characterId": 77}
        session.room_chat_messages = []
        payload = json.dumps([{"content": "hello", "type": "battle_team",
                               "to": "", "toCid": ""}]).encode()
        with patch("protocol_client.session._send") as send, patch(
            "protocol_client.session.trace_protocol_event"
        ):
            session.submit_native_battle_chat(payload)
        conn, rpc, params = send.call_args.args
        self.assertIs(conn, session.main)
        self.assertEqual(rpc, "createBattleMessage")
        self.assertIn('type="battle_team"', params[0])
        self.assertEqual(session.room_chat_messages, [])

    def test_channel_push_relays_chat_to_battle_bridge(self) -> None:
        session = LobbySession.__new__(LobbySession)
        session.lock = threading.RLock()
        session.user_id = 77
        session.user_info = {"characterId": 77}
        session.current_room = None
        session.room_users = []
        session.room_chat_messages = []
        session._last_self_chat = None
        bridge = MagicMock()
        bridge.relay_chat_to_client.return_value = {"ok": True}
        session.battle_bridge = bridge
        session._handle_channel_push({"functionName": "callBackAddBattleMessage", "parameters": [
            '<message from="Bob" type="battle_all"><body>hi</body></message>']})
        bridge.relay_chat_to_client.assert_called_once()
        self.assertIn("Bob", session.get_room_chat()[-1]["sender"])

    def test_auto_leave_room_defaults_on_and_rpg2_chat_relays_after_leave(self) -> None:
        session = LobbySession.__new__(LobbySession)
        session.lock = threading.RLock()
        session.user_id = 77
        session.user_info = {"characterId": 77, "globalCharId": 1000900000077}
        session.current_room = None
        session.room_chat_messages = []
        session._last_self_chat = None
        session._rpg2_battle_room_id = 22655027722199
        session._rpg2_seen_ids = set()
        with patch.dict(os.environ, {"SSJJ_AUTO_LEAVE_ROOM": ""}, clear=False):
            self.assertTrue(session._auto_leave_room_enabled())
        with patch.dict(os.environ, {"SSJJ_AUTO_LEAVE_ROOM": "0"}, clear=False):
            self.assertFalse(session._auto_leave_room_enabled())

        bridge = MagicMock()
        bridge.relay_chat_to_client.return_value = {"ok": True}
        session.battle_bridge = bridge
        session._handle_rpg2_chat_packet({
            "functionName": "onSyncNewMessage",
            "parameters": [[{
                "$class": "bean.ChatMessage",
                "id": 9001,
                "windowId": "roomBattleCamp-22655027722199-2",
                "fromCid": 1000900000888,
                "fromName": "队友乙",
                "content": "A包已下",
                "extraData": {"VIP_LV": 4},
            }]],
        })
        bridge.relay_chat_to_client.assert_called_once()
        forwarded_xml = bridge.relay_chat_to_client.call_args.args[0]
        self.assertIn('type="battle_team"', forwarded_xml)
        self.assertIn("队友乙", forwarded_xml)
        self.assertIn("A包已下", forwarded_xml)
        self.assertEqual(session.get_room_chat()[-1]["text"], "A包已下")

    def test_closed_channel_is_forgotten_before_next_room_request(self) -> None:
        session = LobbySession.__new__(LobbySession)
        session.lock = threading.RLock()
        session.channel, peer = socket.socketpair()
        session.current_channel_id = 82
        session.joined_room = True
        session.current_room = {"roomId": 1001}
        session.room_users = [{"characterId": 1}]
        session.pending_battle_ticket = {"roomId": 1001}
        session.channel_rooms = {1001: {"roomId": 1001}}
        try:
            peer.close()
            with patch("protocol_client.session.trace_protocol_event"):
                self.assertEqual(session.poll_channel_events(timeout=0.1), [])
            self.assertIsNone(session.channel)
            self.assertIsNone(session.current_channel_id)
            self.assertFalse(session.joined_room)
            self.assertEqual(session.channel_rooms, {})
            self.assertEqual(session.pending_battle_ticket, {"roomId": 1001})
        finally:
            if session.channel:
                session.channel.close()

    def test_own_room_team_push_updates_lobby_profile(self) -> None:
        session = LobbySession.__new__(LobbySession)
        session.user_id = 77
        session.user_info = {"characterId": 77, "clientTeam": 1}
        session.current_room = {"createCharacterId": 77}
        session.room_users = [{"characterId": 77, "team": 1, "observerFlag": False}]
        session._handle_channel_push({"functionName": "callBackChangeTeam",
                                      "parameters": [77, 2, False]})
        self.assertEqual(session.user_info["clientTeam"], 2)
        self.assertEqual(session.room_users[0]["team"], 2)

    def test_room_list_reconnects_after_stale_channel_send(self) -> None:
        session = LobbySession.__new__(LobbySession)
        session.lock = threading.RLock()
        session.channel, peer = socket.socketpair()
        session.current_channel_id = 82
        session.channel_rooms = {}
        session.joined_room = False
        session.current_room = None
        session.room_users = []
        session.pending_battle_ticket = None
        replacement, replacement_peer = socket.socketpair()
        def reconnect(_channel_id):
            if session.channel is None:
                session.channel = replacement
                session.current_channel_id = 82
        try:
            with patch.object(session, "ensure_channel", side_effect=reconnect), patch(
                "protocol_client.session._send", side_effect=[OSError("closed"), None]
            ) as send, patch(
                "protocol_client.session._await", return_value={"parameters": [[]]}
            ), patch("protocol_client.session.trace_protocol_event"):
                self.assertEqual(session.list_channel_rooms(82), [])
            self.assertEqual(send.call_count, 2)
            self.assertIs(session.channel, replacement)
        finally:
            if session.channel:
                session.channel.close()
            peer.close()
            replacement_peer.close()

    @unittest.skipUnless(os.name == "nt", "Windows named mutex")
    def test_local_client_rejects_second_session_for_same_account(self) -> None:
        first = _acquire_account_instance("test-only-instance-lock")
        try:
            with self.assertRaisesRegex(RuntimeError, "已经在运行"):
                _acquire_account_instance("test-only-instance-lock")
        finally:
            _release_account_instance(first)
        second = _acquire_account_instance("test-only-instance-lock")
        _release_account_instance(second)

    def test_account_switch_releases_old_instance_lock(self) -> None:
        state = ClientState(replay_capture=False)
        first = MagicMock(main=None)
        second = MagicMock(main=None)
        try:
            with patch("protocol_client.ui_server._acquire_account_instance",
                       side_effect=[101, 202]) as acquire, patch(
                "protocol_client.ui_server._release_account_instance"
            ) as release, patch("protocol_client.ui_server.fetch_lobby_page",
                                return_value=b"lobby"), patch(
                "protocol_client.ui_server.LobbySession", side_effect=[first, second]
            ), patch.object(state, "get_bootstrap_payload", return_value={"connected": True}):
                state.login("first-account", "test-password", 5)
                state.login("second-account", "test-password", 5)
                first.close.assert_called_once()
                state.logout()
                self.assertEqual(acquire.call_count, 2)
                self.assertIn(101, [call.args[0] for call in release.call_args_list])
                self.assertIn(202, [call.args[0] for call in release.call_args_list])
        finally:
            state.close()

    def test_old_session_ticket_cannot_launch_after_account_switch(self) -> None:
        state = ClientState(replay_capture=False)
        active = MagicMock(main=None)
        old = MagicMock(main=None)
        try:
            state.session = active
            result = state._trigger_battle_launch(old, {"roomId": 123})
            self.assertFalse(result["ok"])
            old.launch_battle_from_ticket.assert_not_called()
        finally:
            state.close()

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
            b"<sceneTcpProxy>1.2.3.4:9000</sceneTcpProxy>"
            b"<direct_proxy_isp>telecom|unicom</direct_proxy_isp>"
            b"<SpeechControlClose>true</SpeechControlClose></config>"
        )
        parsed = parse_hall_config_xml(xml)
        self.assertEqual(parsed["endpoints"][0], ("tc-gz.4399ssjj3.com", 2000))
        self.assertEqual(parsed["sceneTcpProxy"], "1.2.3.4:9000")
        self.assertEqual(parsed["directProxyIsp"], ["telecom", "unicom"])
        self.assertTrue(parsed["speechControlClose"])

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
