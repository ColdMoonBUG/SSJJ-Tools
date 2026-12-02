"""method=234（GameGuard CSAuth3 心跳）解析、取证与应答策略的离线回归。

不联网、不碰凭据；只验证帧编解码与 relay 的分支动作。
"""

from __future__ import annotations

import unittest
from pathlib import Path
import tempfile
from unittest.mock import patch

from protocol_client import gameguard
from protocol_client.codec import battle_apc, field_bytes, parse_battle_frame


class FakeSock:
    def __init__(self) -> None:
        self.sent: list[bytes] = []

    def sendall(self, data: bytes) -> None:
        self.sent.append(bytes(data))


class GameGuardCodecTest(unittest.TestCase):
    def test_parse_and_build_round_trip(self):
        body = bytes(range(24))
        content = gameguard.build_content(gameguard.S2C_CHECK, body)
        self.assertEqual(content[:4], b"\x00\x00\x00\x01")
        beat = gameguard.parse_content(content)
        self.assertEqual(beat.kind, gameguard.S2C_CHECK)
        self.assertEqual(beat.payload, body)
        self.assertTrue(beat.is_server_check)
        self.assertFalse(beat.is_terminal)

    def test_protobuf_wrapped_content_still_parses(self):
        """兜底：万一某次下发被包成 `0a <len> Data`，也不能判成 malformed。"""
        body = b"\x00\x00\x00\x01" + bytes(range(8))
        beat = gameguard.parse_content(field_bytes(1, body))
        self.assertEqual(beat.kind, gameguard.S2C_CHECK)
        self.assertEqual(beat.payload, bytes(range(8)))

    def test_real_capture_layout(self):
        """18:30:50 的实抓帧：4 字节类型 + 76 字节挑战。"""
        raw = bytes.fromhex("00000001") + bytes(range(76))
        beat = gameguard.parse_content(raw)
        self.assertEqual(beat.kind, gameguard.S2C_CHECK)
        self.assertEqual(len(beat.payload), 76)
        verdict = gameguard.parse_content(bytes.fromhex("00000003"))
        self.assertTrue(verdict.is_terminal)
        self.assertEqual(verdict.payload, b"")

    def test_terminal_kinds(self):
        for kind in (gameguard.S2C_VERSION_ERROR, gameguard.S2C_AUTH_ERROR):
            beat = gameguard.parse_content(gameguard.build_content(kind))
            self.assertTrue(beat.is_terminal, kind)
            self.assertEqual(beat.payload, b"")

    def test_frame_is_apc_method_234(self):
        frame = gameguard.build_frame(gameguard.C2S_CHECK, b"abc")
        method, content = parse_battle_frame(frame)
        self.assertEqual(method, 234)
        self.assertEqual(gameguard.parse_content(content).payload, b"abc")

    def test_malformed_content_is_reported(self):
        beat = gameguard.parse_content(b"\xff\xff")
        self.assertEqual(beat.kind, -1)


class GameGuardRelayTest(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        patcher = patch.object(gameguard, "CAPTURE_DIR", Path(self.folder.name))
        patcher.start()
        self.addCleanup(patcher.stop)

    def _handle(self, content, mode):
        sock = FakeSock()
        with patch.dict("os.environ", {gameguard.MODE_ENV: mode}):
            action = gameguard.handle(sock, content)
        return sock, action

    def test_observe_never_replies(self):
        sock, action = self._handle(gameguard.build_content(gameguard.S2C_CHECK, b"x" * 8),
                                    "observe")
        self.assertEqual(sock.sent, [])
        self.assertIn("observed", action)

    def test_echo_replies_with_csuth_check(self):
        payload = b"challenge-bytes"
        sock, action = self._handle(gameguard.build_content(gameguard.S2C_CHECK, payload),
                                    "echo")
        self.assertEqual(len(sock.sent), 1)
        method, content = parse_battle_frame(sock.sent[0])
        self.assertEqual(method, 234)
        reply = gameguard.parse_content(content)
        self.assertEqual(reply.kind, gameguard.C2S_CHECK)
        self.assertEqual(reply.payload, payload)
        self.assertIn("echo", action)

    def test_heartbeat_and_check_modes(self):
        for mode, kind in (("heartbeat", gameguard.C2S_HEART_BEAT),
                           ("check", gameguard.C2S_CHECK)):
            sock, _ = self._handle(gameguard.build_content(gameguard.S2C_CHECK, b"z"), mode)
            self.assertEqual(len(sock.sent), 1, mode)
            method, content = parse_battle_frame(sock.sent[0])
            self.assertEqual(method, 234)
            self.assertEqual(gameguard.parse_content(content).kind, kind, mode)

    def test_relay_hands_payload_to_local_gameguard(self):
        payload = b"csauth3-packet"
        with patch("protocol_client.gg_host.feed_csauth", return_value="ordinal3 ok") as feed:
            sock, action = self._handle(
                gameguard.build_content(gameguard.S2C_CHECK, payload), "relay")
        feed.assert_called_once_with(payload)
        self.assertEqual(sock.sent, [])
        self.assertIn("ordinal3 ok", action)

    def test_terminal_verdict_is_never_answered(self):
        for mode in ("echo", "heartbeat", "check", "relay"):
            sock, action = self._handle(gameguard.build_content(gameguard.S2C_AUTH_ERROR),
                                        mode)
            self.assertEqual(sock.sent, [], mode)
            self.assertIn("verdict", action)

    def test_capture_writes_raw_content(self):
        content = gameguard.build_content(gameguard.S2C_CHECK, b"keep-me")
        self._handle(content, "observe")
        files = sorted(Path(self.folder.name).glob("234_*.bin"))
        self.assertEqual(len(files), 1)
        self.assertEqual(files[0].read_bytes(), content)

    def test_capture_can_be_disabled(self):
        with patch.dict("os.environ", {gameguard.CAPTURE_ENV: "0"}):
            self._handle(gameguard.build_content(gameguard.S2C_CHECK, b"x"), "observe")
        self.assertEqual(list(Path(self.folder.name).glob("234_*.bin")), [])


class BattleRelayIntegrationTest(unittest.TestCase):
    def test_relay_loop_answers_234_and_keeps_socket(self):
        """把 234 塞进 run_battle_proxy_relay，验证应答后连接不中断。"""
        import socket as socketlib
        import threading
        from protocol_client.battle_bridge import run_battle_proxy_relay

        server = socketlib.socket(socketlib.AF_INET, socketlib.SOCK_STREAM)
        server.bind(("127.0.0.1", 0))
        server.listen(1)
        self.addCleanup(server.close)
        port = server.getsockname()[1]
        client = socketlib.create_connection(("127.0.0.1", port))
        peer, _ = server.accept()
        self.addCleanup(peer.close)
        self.addCleanup(client.close)

        stop = threading.Event()
        thread = threading.Thread(target=run_battle_proxy_relay,
                                  args=(client, {}, "", stop), daemon=True)
        with patch.dict("os.environ", {gameguard.MODE_ENV: "echo"}), \
             patch.object(gameguard, "CAPTURE_DIR", Path(tempfile.mkdtemp())):
            thread.start()
            peer.sendall(gameguard.build_frame(gameguard.S2C_CHECK, b"nonce-1"))
            peer.settimeout(3.0)
            header = peer.recv(4)
            self.assertEqual(len(header), 4)
            length = int.from_bytes(header, "big")
            body = b""
            while len(body) < length:
                chunk = peer.recv(length - len(body))
                if not chunk:
                    break
                body += chunk
            method, content = parse_battle_frame(header + body)
            self.assertEqual(method, 234)
            self.assertEqual(gameguard.parse_content(content).kind, gameguard.C2S_CHECK)
            # 连接仍然活着：再发一帧普通业务包不会抛异常。
            peer.sendall(battle_apc(330, field_bytes(1, b"alive")))
            stop.set()
            thread.join(timeout=5)


class BattleFlagToggleTest(unittest.TestCase):
    """屏蔽下发用的旗标开关：默认值必须保持当前已实测可用的行为。"""

    def _cfg(self):
        from protocol_client.battle_bridge import BattleLaunchConfig
        return BattleLaunchConfig(
            resource_base="http://res/", battle_server_ip="1.2.3.4",
            battle_server_tcp_port=2000, battle_server_udp_port=2001,
            room_id=12345, user_id=678, char_id=678, timestamp="ts", sign="sign")

    def _np_open(self):
        from protocol_client.battle_bridge import build_unity_command
        cmd = build_unity_command(Path("SSJJ_BattleClient_Unity.exe"), self._cfg())
        return cmd[cmd.index("-npopen") + 1]

    def test_default_keeps_official_npopen(self):
        with patch.dict("os.environ", {}, clear=False):
            self.assertEqual(self._np_open(), "1")

    def test_npopen_can_be_disabled(self):
        with patch.dict("os.environ", {"SSJJ_NP_OPEN": "0"}):
            self.assertEqual(self._np_open(), "0")

    def test_skip_fake_login_default_off(self):
        from protocol_client.battle_bridge import skip_fake_login
        with patch.dict("os.environ", {}, clear=False):
            self.assertFalse(skip_fake_login())
        with patch.dict("os.environ", {"SSJJ_SKIP_FAKE_LOGIN": "1"}):
            self.assertTrue(skip_fake_login())

    def test_login_flags_reach_the_login_packet(self):
        """SSJJ_NP_GRAY / SSJJ_BATTLE_LOGIN_TYPE 要真的进到 #202 / #200。"""
        from protocol_client.battle_bridge import pre_handshake_battle_server
        cfg = self._cfg()
        captured = {}

        def fake_connect(*args, **kwargs):
            raise OSError("offline")

        with patch("protocol_client.battle_bridge.battle_login_data",
                   side_effect=lambda **kw: captured.update(kw) or b"\x08\x02"), \
             patch("protocol_client.battle_bridge.socket.create_connection",
                   side_effect=fake_connect), \
             patch.dict("os.environ", {"SSJJ_NP_GRAY": "1",
                                       "SSJJ_BATTLE_LOGIN_TYPE": "1"}):
            pre_handshake_battle_server(cfg, "{}")
        self.assertTrue(captured.get("np_gray"))
        self.assertEqual(captured.get("login_type"), 1)


class OfflineLoginTest(unittest.TestCase):
    """「离线登录」：进局后主动关掉 Stage-1，只留战斗端。"""

    def test_offline_after_ms_closes_the_stage1_socket(self):
        import socket as socketlib
        import threading
        import time
        from protocol_client.battle_bridge import run_battle_proxy_relay

        server = socketlib.socket(socketlib.AF_INET, socketlib.SOCK_STREAM)
        server.bind(("127.0.0.1", 0))
        server.listen(1)
        self.addCleanup(server.close)
        client = socketlib.create_connection(("127.0.0.1", server.getsockname()[1]))
        peer, _ = server.accept()
        self.addCleanup(peer.close)

        stop = threading.Event()
        thread = threading.Thread(target=run_battle_proxy_relay,
                                  args=(client, {}, "", stop), daemon=True)
        with patch.dict("os.environ", {"SSJJ_OFFLINE_AFTER_MS": "200"}):
            thread.start()
            deadline = time.time() + 3.0
            closed = False
            while time.time() < deadline:
                try:
                    if peer.recv(1) == b"":
                        closed = True
                        break
                except OSError:
                    closed = True
                    break
                time.sleep(0.05)
            self.assertTrue(closed, "Stage-1 连接应在 200ms 后被关闭")
            stop.set()
            thread.join(timeout=5)


class ReconnectHookTest(unittest.TestCase):
    """收到 S2C_CHECK 要能触发续命钩子；verdict 不能触发。"""

    def setUp(self):
        from protocol_client import gameguard
        self.gg = gameguard
        self._old = gameguard.CHECK_HOOK
        gameguard.CHECK_HOOK = None
        self.hits = []
        self.addCleanup(setattr, gameguard, "CHECK_HOOK", self._old)
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        patcher = patch.object(gameguard, "CAPTURE_DIR", Path(self.folder.name))
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_check_triggers_hook(self):
        self.gg.CHECK_HOOK = self.hits.append
        with patch.dict("os.environ", {self.gg.MODE_ENV: "observe"}):
            self.gg.handle(FakeSock(), self.gg.build_content(self.gg.S2C_CHECK, b"x" * 8))
        self.assertEqual(len(self.hits), 1)
        self.assertEqual(self.hits[0].kind, self.gg.S2C_CHECK)

    def test_verdict_does_not_trigger_hook(self):
        self.gg.CHECK_HOOK = self.hits.append
        with patch.dict("os.environ", {self.gg.MODE_ENV: "observe"}):
            self.gg.handle(FakeSock(), self.gg.build_content(self.gg.S2C_AUTH_ERROR))
        self.assertEqual(self.hits, [])

    def test_hook_exception_is_swallowed(self):
        def boom(_beat):
            raise RuntimeError("boom")
        self.gg.CHECK_HOOK = boom
        with patch.dict("os.environ", {self.gg.MODE_ENV: "observe"}):
            action = self.gg.handle(FakeSock(), self.gg.build_content(self.gg.S2C_CHECK, b"x"))
        self.assertIn("observed", action)


if __name__ == "__main__":
    unittest.main()
