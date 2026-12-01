"""Small live lobby client: authenticate, search rooms, optionally enter one."""

from __future__ import annotations

import http.cookiejar
import json
import socket
import struct
from urllib.parse import unquote, urlsplit, urlunsplit
from urllib.request import HTTPCookieProcessor, Request, build_opener

from .amf3 import decode_apc, encode_apc
from .lobby_probe import endpoints, flashvars_from_page, read_packet
from .login_probe import quick_login


class LobbyError(RuntimeError):
    pass


def fetch_lobby_page(username: str, password: str, sid: int) -> bytes:
    """Get the official one time launcher page; keep tokens in memory only."""
    ok, entry, captcha = quick_login.get_login_url(username, password, sid)
    if not ok:
        raise LobbyError(f"4399 login failed (captcha={captcha}): {entry}")
    if urlsplit(entry).hostname != "login.4399ssjj.com":
        raise LobbyError("unexpected entry host")
    opener = build_opener(HTTPCookieProcessor(http.cookiejar.CookieJar()))
    with opener.open(Request(entry, headers={"User-Agent": quick_login.UA}), timeout=20) as response:
        landing = urlsplit(response.url)
        if landing.hostname != "cdn.4399ssjj.com" or not landing.path.endswith("/lobby.php"):
            raise LobbyError("unexpected lobby landing page")
        target = urlunsplit((landing.scheme, landing.netloc,
                             landing.path[:-9] + "lobby_truly.php", landing.query, ""))
        with opener.open(Request(target, headers={"User-Agent": quick_login.UA}),
                         timeout=20) as lobby:
            page = lobby.read(4 * 1024 * 1024)
    return page


def _send(conn: socket.socket, function: str, params: list) -> None:
    packet = encode_apc(function, params)
    conn.sendall(struct.pack(">I", len(packet) + 1) + b"\x00" + packet)


def _await(conn: socket.socket, names: set[str], limit: int = 24) -> dict:
    seen = []
    for _ in range(limit):
        try:
            reply = decode_apc(read_packet(conn))
        except TimeoutError as exc:
            raise LobbyError(f"timeout waiting for {sorted(names)}; saw {seen[-8:]}") from exc
        seen.append(reply["functionName"])
        if reply["functionName"] in names:
            return reply
    raise LobbyError(f"expected {sorted(names)} was not received; saw {seen[-8:]}")


class LobbySession:
    def __init__(self, page: bytes) -> None:
        self.vars = flashvars_from_page(page)
        self.extra = json.loads(unquote(self.vars["extParams"]))
        self.main: socket.socket | None = None
        self.channel: socket.socket | None = None
        self.token = ""
        self.channels: dict[int, dict] = {}
        self.user_id: int | None = None
        self.joined_room = False

    def __enter__(self) -> "LobbySession":
        self.connect()
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    def close(self) -> None:
        if self.joined_room and self.channel:
            try:
                _send(self.channel, "leaveRoom", [])
            except OSError:
                pass
            self.joined_room = False
        for conn in (self.channel, self.main):
            if conn:
                conn.close()
        self.channel = self.main = None
        self.token = ""

    def connect(self) -> None:
        vars = self.vars
        errors = []
        for host, port in endpoints(vars["resurl"])[:4]:
            conn = None
            try:
                conn = socket.create_connection((host, port), timeout=6)
                conn.settimeout(8)
                _send(conn, "getUserCharacterState", [vars["username"], vars["timestamp"],
                                                       int(vars["isadult"]), vars["sign"], self.extra])
                state = _await(conn, {"callbackGetUserCharacterState"})
                if state.get("parameters") != [True]:
                    raise LobbyError("character check rejected")
                _send(conn, "loginV3", [vars["username"], int(vars["isadult"]),
                                        vars["timestamp"], vars["sign"], 1, self.extra, ""])
                login = _await(conn, {"callBackLoginV3", "callBackLoginFail"})
                if login.get("functionName") != "callBackLoginV3" or login.get("parameters") != [1]:
                    raise LobbyError("lobby login rejected")
                _send(conn, "getUserDataByLogin", [])
                user_reply = _await(conn, {"callBackGetUserDataByLogin"})
                params = user_reply.get("parameters") or []
                user = params[0] if params and isinstance(params[0], dict) else {}
                self.token = str(user.get("token") or "")
                if not self.token:
                    raise LobbyError("channel token missing from login reply")
                raw_id = user.get("characterId")
                if isinstance(raw_id, (int, float)):
                    self.user_id = int(raw_id)
                self.main = conn
                return
            except (OSError, ValueError, KeyError, LobbyError) as exc:
                errors.append(f"{host}:{port} {type(exc).__name__}")
                if conn:
                    conn.close()
        raise LobbyError("lobby connection failed: " + ", ".join(errors))

    def get_channels(self) -> dict[int, dict]:
        if not self.main:
            raise LobbyError("not connected")
        _send(self.main, "getRoomChannel", [])
        reply = _await(self.main, {"callChannelList"})
        params = reply.get("parameters") or []
        rows = params[0] if params and isinstance(params[0], list) else []
        self.channels = {int(row["id"]): row for row in rows
                         if isinstance(row, dict) and isinstance(row.get("id"), (int, float))}
        return self.channels

    def search_rooms(self, race_type: int, sub_race_type: int = 0,
                     map_id: int = 0) -> list[dict]:
        if not self.main:
            raise LobbyError("not connected")
        if race_type <= 0:
            raise ValueError("race_type must be positive")
        _send(self.main, "searchRoomListAllChannel", [race_type, sub_race_type, map_id])
        reply = _await(self.main, {"onSearchRoomListAllChannel"})
        params = reply.get("parameters") or []
        return params[0] if params and isinstance(params[0], list) else []

    def enter_room(self, room_id: int, password: str = "") -> dict:
        if not self.main:
            raise LobbyError("not connected")
        if not self.channels:
            self.get_channels()
        channel_id = room_id // (1 << 38)
        channel = self.channels.get(channel_id)
        if not channel:
            raise LobbyError(f"channel {channel_id} is absent from the current list")
        _send(self.main, "channelAvaliable", [channel_id])
        available = _await(self.main, {"onChannelAvaliable"})
        result = available.get("parameters") or []
        if len(result) < 2 or result[0] != channel_id or result[1] != 1:
            raise LobbyError(f"channel {channel_id} unavailable")
        host = channel.get("serverDomain") or channel.get("ip")
        port = int(channel["port"])
        conn = socket.create_connection((host, port), timeout=6)
        try:
            conn.settimeout(8)
            _send(conn, "enterChannel", [self.token, channel_id])
            entered = _await(conn, {"callEnterChannelSuccess"})
            if (entered.get("parameters") or [None])[0] != 1:
                raise LobbyError("enterChannel rejected")
            _send(conn, "joinRoom", [room_id, password])
            joined = _await(conn, {"callBackJoinRoom", "callBackRoomNotExist",
                                   "callBackRoomFull", "callBackJoinRoomFail"})
            self.channel = conn
            self.joined_room = (joined.get("functionName") == "callBackJoinRoom"
                                and (joined.get("parameters") or [None])[0] == 1)
            return joined
        except Exception:
            conn.close()
            raise
