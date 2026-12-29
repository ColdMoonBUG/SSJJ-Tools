import http.client
import json
import socket
import struct
from threading import RLock
from types import SimpleNamespace
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import pytest

from protocol_client.amf3 import decode_apc, encode_apc
from protocol_client.lobby_probe import read_packet
from protocol_client.room_chat_relay import parse_members, start_chat_relay
from protocol_client.session import LobbySession


TOKEN = "f" * 32


def chat(channel, text, extra="", kind="chat"):
    return {
        "type": kind,
        "time": 10,
        "raw": f'<message from="Alice" fromCid="42" type="{channel}" {extra}><body>{text}</body></message>',
    }


@pytest.fixture
def relay():
    submitted = []
    session = SimpleNamespace(
        lock=RLock(),
        main=True,
        channel=True,
        joined_room=True,
        current_room={"roomId": 9007199254740993},
        room_chat_messages=[
            chat("current", "你好"),
            chat("battle_all", "对局"),
            chat("battle_observer_all", "观战"),
            chat("battle_team", "队内"),
            chat("current", "私聊", 'toCid="43"'),
            chat("current", "等待区", kind="self"),
        ],
        _decode_chat_xml=LobbySession._decode_chat_xml,
        send_room_chat=lambda message, **options: submitted.append((message, options)),
    )
    server = start_chat_relay(lambda: session, 0, parse_members(json.dumps({TOKEN: "队友甲"})))
    base = f"http://127.0.0.1:{server.server_port}"

    def request(path="/chat", data=None, token=TOKEN):
        headers = {"Authorization": f"Bearer {token}"}
        body = None
        if data is not None:
            headers["Content-Type"] = "application/json"
            body = json.dumps(data).encode()
        with urlopen(Request(base + path, data=body, headers=headers), timeout=3) as response:
            return response.read()

    try:
        yield session, submitted, request
    finally:
        server.shutdown()
        server.server_close()


def test_only_public_server_messages_are_shared(relay):
    session, _, request = relay
    assert b"<!doctype html>" in request("/")
    with pytest.raises(HTTPError) as error:
        request(token="wrong")
    assert error.value.code == 401

    snapshot = json.loads(request())
    assert snapshot["roomId"] == "9007199254740993"
    assert [row["display"] for row in snapshot["messages"]] == [
        "Alice(42)：你好", "Alice(42)：对局", "Alice(42)：观战", "Alice(42)：队内",
    ]
    session.joined_room = False
    assert json.loads(request()) == {"roomId": None, "messages": []}


def test_post_binds_identity_and_requires_current_room(relay):
    session, submitted, request = relay
    data = {"roomId": "9007199254740993", "text": "123", "gameId": "spoofed"}
    assert json.loads(request(data=data)) == {"submitted": True}
    assert submitted == [("队友甲说：123", {"channel": "current", "native": True, "local_echo": False})]
    assert any(row["text"] == "队友甲说：123" for row in json.loads(request())["messages"])

    with pytest.raises(HTTPError) as private:
        request(data={**data, "channel": "battle_team"})
    assert private.value.code == 400

    session.current_room = {"roomId": 7}
    with pytest.raises(HTTPError) as stale:
        request(data=data)
    assert stale.value.code == 409
    assert len(submitted) == 1


def test_lobby_only_wire_relay_without_battle_client():
    session = LobbySession.__new__(LobbySession)
    session.lock = RLock()
    session.user_id = 77
    session.user_info = {"characterId": 77, "playerName": "观战号"}
    session.joined_room = True
    session.current_room = {"roomId": 9123}
    session.room_users = [{"characterId": 77, "observerFlag": False}]
    session.room_chat_messages = []
    session.in_game_server = False
    session._last_self_chat = None
    session.battle_bridge = None

    channel, channel_peer = socket.socketpair()
    main, main_peer = socket.socketpair()
    with channel, channel_peer, main, main_peer:
        session.channel = channel
        session.main = main
        main_peer.settimeout(2)
        server = start_chat_relay(lambda: session, 0, parse_members(json.dumps({TOKEN: "队友甲"})))
        try:
            events = [
                ("callBackChangeGameToObserver", [77, True]),
                ("callBackAddMessage", [chat("current", "等待区")["raw"]]),
                ("callBackAddBattleMessage", [chat("battle_all", "对局")["raw"]]),
                ("callBackAddBattleMessage", [chat("battle_observer_all", "观战")["raw"]]),
            ]
            for name, params in events:
                frame = encode_apc(name, params)
                channel_peer.sendall(struct.pack(">I", len(frame) + 1) + b"\x00" + frame)

            assert session.poll_channel_events() == [name for name, _ in events]
            assert session.room_users[0]["observerFlag"] is True
            url = f"http://127.0.0.1:{server.server_port}/chat"
            headers = {"Authorization": f"Bearer {TOKEN}", "Content-Type": "application/json"}
            with urlopen(Request(url, headers=headers), timeout=3) as response:
                snapshot = json.load(response)
            assert [row["display"] for row in snapshot["messages"]] == [
                "Alice(42)：等待区", "Alice(42)：对局", "Alice(42)：观战",
            ]
            body = json.dumps({"roomId": "9123", "channel": "battle_observer_all", "text": "123"}).encode()
            with urlopen(Request(url, data=body, headers=headers), timeout=3) as response:
                assert json.load(response) == {"submitted": True}
            outbound = decode_apc(read_packet(main_peer))
            assert outbound["functionName"] == "createBattleMessage"
            assert LobbySession._decode_chat_xml(outbound["parameters"][0]) == {
                "sender": "观战号", "text": "队友甲说：123",
                "chatType": "battle_observer_all", "fromCid": 77,
            }
            assert len(session.room_chat_messages) == 4
            assert session.room_chat_messages[-1].get("source") == "relay-self"
            conn = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=3)
            conn.request("GET", "/chat", headers={"Authorization": f"Bearer {TOKEN}", "Accept": "text/event-stream"})
            response = conn.getresponse()
            assert response.status == 200
            assert "text/event-stream" in response.getheader("Content-Type")
            first_event = b""
            while b"data: " not in first_event:
                first_event += response.readline()
            assert b"Alice" in first_event
            session.room_chat_messages.append(chat("battle_all", "新消息"))
            incoming = b""
            while "新消息".encode() not in incoming:
                chunk = response.readline()
                if not chunk:
                    break
                incoming += chunk
            assert b"data: " in incoming
            conn.close()
        finally:
            server.shutdown()
            server.server_close()


def test_waiting_room_send_uses_create_message_not_battle_rpc():
    session = LobbySession.__new__(LobbySession)
    session.lock = RLock()
    session.user_id = 77
    session.user_info = {"characterId": 77, "playerName": "观战号"}
    session.joined_room = True
    session.current_room = {"roomId": 9123}
    session.room_chat_messages = []
    session.in_game_server = False
    session._last_self_chat = None
    session.battle_bridge = None
    channel, channel_peer = socket.socketpair()
    main, main_peer = socket.socketpair()
    with channel, channel_peer, main, main_peer:
        session.channel = channel
        session.main = main
        main_peer.settimeout(2)
        server = start_chat_relay(lambda: session, 0, parse_members(json.dumps({TOKEN: "队友甲"})))
        try:
            url = f"http://127.0.0.1:{server.server_port}/chat"
            headers = {"Authorization": f"Bearer {TOKEN}", "Content-Type": "application/json"}
            body = json.dumps({"roomId": "9123", "channel": "battle_all", "text": "123"}).encode()
            with urlopen(Request(url, data=body, headers=headers), timeout=3) as response:
                assert json.load(response) == {"submitted": True}
            outbound = decode_apc(read_packet(main_peer))
            assert outbound["functionName"] == "createMessage"
            assert LobbySession._decode_chat_xml(outbound["parameters"][0])["chatType"] == "current"
            assert LobbySession._decode_chat_xml(outbound["parameters"][0])["text"] == "队友甲说：123"
        finally:
            server.shutdown()
            server.server_close()
