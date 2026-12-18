"""Live official 4399 lobby session: auth, warehouse/bags, channels, rooms, and battle launch."""

from __future__ import annotations

import http.cookiejar
import json
import os
from datetime import datetime
from pathlib import Path
import select
import socket
import struct
import subprocess
import threading
import time
from typing import Any
from urllib.parse import unquote, urljoin, urlsplit, urlunsplit
from urllib.request import HTTPCookieProcessor, Request, build_opener, urlopen
import xml.etree.ElementTree as ET

from .amf3 import decode_apc, encode_apc
from .battle_bridge import (
    DEFAULT_GAME_START_JSON,
    BattleLaunchConfig,
    launch_unity_battle,
    leave_room_after_ms,
    pre_handshake_battle_server,
    run_battle_proxy_relay,
    skip_fake_login,
    trace_protocol_event,
)
from .lobby_probe import CAPTURES, endpoints, flashvars_from_page, read_packet
from .login_probe import quick_login


BIO_Z_MODES = {134, 145, 146, 147, 170}
ROOM_NAME_MAX_CHARS = 12
DEFAULT_ROOM_NAME = "生死狙击，来战个痛快！"

# Official i18n ERRORCODE_2001..2013 mapped by LobbyLogic.callbackCanNotCreateRoom
# via LanguageConfig.getErrorCode(2000, Math.abs(param1)).
CREATE_ROOM_ERROR_CODES: dict[int, str] = {
    2001: "房间名为空",
    2002: "房间名超过12个字",
    2003: "房间密码超过50个字",
    2004: "房间最大人数非法",
    2005: "房间游戏类型与频道类型不符",
    2006: "房间游戏类型非法",
    2007: "房间游戏地图非法",
    2008: "房间游戏规则非法",
    2009: "房间游戏规则内容非法",
    2010: "房间游戏复活时间非法",
    2011: "房间不允许开启观察者",
    2012: "您当前的强袭武器配件评分不满足选项条件，请重新选择！",
    2013: "频道只支持Unity",
}


def normalize_room_name(room_name: str, default: str = DEFAULT_ROOM_NAME) -> str:
    """Trim and clamp room name to the official CreateRoomMediator limit (12 chars)."""
    cleaned = str(room_name or "").strip()
    if not cleaned:
        cleaned = default
    return cleaned[:ROOM_NAME_MAX_CHARS]


def format_create_room_error(code: Any) -> str:
    """Translate callBackCanNotCreateRoom param1 (-1..-13 or 2001..2013) to official i18n text."""
    if isinstance(code, int) and not isinstance(code, bool):
        abs_code = abs(code)
        err_code = 2000 + abs_code if 1 <= abs_code < 1000 else abs_code
        msg = CREATE_ROOM_ERROR_CODES.get(err_code)
        if msg:
            return f"{msg} ({err_code})"
        return f"无法创建房间 (code={code})"
    return "当前频道不支持创建该模式房间"


class LobbyError(RuntimeError):
    pass


def fetch_lobby_page(username: str, password: str, sid: int) -> bytes:
    """Get the official one-time launcher page; keep tokens in memory only."""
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


def fetch_hall_config(resurl: str) -> dict[str, Any]:
    """Read official hall_config.xml metadata."""
    resurl = str(resurl or "").strip()
    if not resurl.lower().startswith(("http://", "https://")):
        # resurl 为空或不是绝对 URL 时，urljoin 会得到相对路径，
        # urlopen 会把它当本地文件打开 → FileNotFoundError。
        # 这里直接抛可捕获的异常，让上层回退到缓存节点。
        raise LobbyError("invalid resurl for hall config: %r" % (resurl,))
    config_url = urljoin(resurl, "config/hall_config.xml")
    with urlopen(config_url, timeout=15) as response:
        content = response.read(256 * 1024)
    try:
        CAPTURES.mkdir(parents=True, exist_ok=True)
        (CAPTURES / "hall_config.xml").write_bytes(content)
    except OSError:
        pass
    return parse_hall_config_xml(content)


def parse_hall_config_xml(content: bytes) -> dict[str, Any]:
    root = ET.fromstring(content)
    servers_raw = root.findtext("servers") or ""
    ep_list: list[tuple[str, int]] = []
    for server in servers_raw.split("|"):
        host, sep, port = server.rpartition(":")
        if sep and port.isdigit() and 0 < int(port) < 65536:
            ep_list.append((host, int(port)))
    return {
        "endpoints": ep_list,
        "externalURL": root.findtext("externalURL") or "",
        "statURL": root.findtext("statURL") or "",
        "sceneTcpProxy": root.findtext("sceneTcpProxy") or "",
        "signConfigFileName": root.findtext("signConfigFileName") or "",
        "directProxyIsp": [v.strip() for v in (root.findtext("direct_proxy_isp") or "").replace(",", "|").split("|") if v.strip()],
        "speechControlClose": (root.findtext("SpeechControlClose") or "false").strip().lower() == "true",
        "platform": root.findtext("platform") or "4399",
    }


def _send(conn: socket.socket, function: str, params: list) -> None:
    packet = encode_apc(function, params)
    conn.sendall(struct.pack(">I", len(packet) + 1) + b"\x00" + packet)


def _await(conn: socket.socket, names: set[str], limit: int = 40,
           on_other: Any = None) -> dict:
    seen = []
    for _ in range(limit):
        try:
            reply = decode_apc(read_packet(conn))
        except TimeoutError as exc:
            raise LobbyError(f"timeout waiting for {sorted(names)}; saw {seen[-8:]}") from exc
        fn = reply.get("functionName", "")
        seen.append(fn)
        if fn in names:
            return reply
        if on_other is not None:
            on_other(reply)
    raise LobbyError(f"expected {sorted(names)} was not received; saw {seen[-8:]}")


def _pid_alive(pid: int) -> bool:
    """进程还活着吗（用于等优雅退出完成）。"""
    try:
        import ctypes
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        handle = kernel.OpenProcess(0x1000, False, int(pid))  # QUERY_LIMITED_INFORMATION
        if not handle:
            return False
        code = ctypes.c_ulong(0)
        try:
            if kernel.GetExitCodeProcess(handle, ctypes.byref(code)):
                return code.value == 259  # STILL_ACTIVE
            return False
        finally:
            kernel.CloseHandle(handle)
    except Exception:  # noqa: BLE001
        return False


ENDPOINT_CACHE = CAPTURES / "lobby_endpoints.json"


def load_cached_endpoints() -> list[tuple[str, int]]:
    """读取上次登录成功的登录服节点（对应 StrikeGod 的 LOGIN_SERVER 缓存）。"""
    try:
        raw = json.loads(ENDPOINT_CACHE.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return []
    out: list[tuple[str, int]] = []
    for item in raw if isinstance(raw, list) else []:
        try:
            host = str(item[0])
            port = int(item[1])
        except Exception:  # noqa: BLE001
            continue
        if host and 0 < port < 65536:
            out.append((host, port))
    return out


def save_endpoint(host: str, port: int, limit: int = 6) -> None:
    """把登录成功的节点记到最前面（去重），供下次直连。"""
    try:
        cur = [e for e in load_cached_endpoints() if e != (host, int(port))]
        cur.insert(0, (str(host), int(port)))
        CAPTURES.mkdir(parents=True, exist_ok=True)
        ENDPOINT_CACHE.write_text(
            json.dumps(cur[:limit], ensure_ascii=False, indent=2), encoding="utf-8")
    except Exception:  # noqa: BLE001
        pass


class LobbySession:
    def __init__(self, page: bytes, server_name: str = "",
                 endpoints_hint: list[tuple[str, int]] | None = None) -> None:
        self.vars = flashvars_from_page(page)
        self.extra = json.loads(unquote(self.vars["extParams"]))
        self.server_name = server_name
        # 登录节点直连（对应 StrikeGod 客户端把 LOGIN_SERVER 缓存在 SharedObject
        # 里的做法）：给了 hint 就跳过 hall_config.xml / resurl 的节点发现，
        # 少一次 HTTP 往返、少一次 DNS 依赖，登录更快更稳。
        self.endpoints_hint = list(endpoints_hint or [])
        self.lock = threading.RLock()
        self.main: socket.socket | None = None
        self.channel: socket.socket | None = None
        self.battle_pre_sock: socket.socket | None = None
        self._battle_pre_stop: threading.Event | None = None
        self.token = ""
        self.channels: dict[int, dict] = {}
        self.user_id: int | None = None
        self.user_info: dict[str, Any] = {}
        self.hall_config: dict[str, Any] = {}
        self.joined_room = False
        self.current_channel_id: int | None = None
        self.channel_rooms: dict[int, dict[str, Any]] = {}
        self.current_room: dict[str, Any] | None = None
        self.room_users: list[dict[str, Any]] = []
        self.pending_battle_ticket: dict[str, Any] | None = None
        self.last_room_error: str = ""
        self.game_start_count: int = 0
        self._last_heartbeat: float = 0.0

    def __enter__(self) -> "LobbySession":
        self.connect()
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    def _my_char_ids(self) -> set[int]:
        ids: set[int] = set()
        if self.user_id:
            ids.add(int(self.user_id))
        for k in ("characterId", "globalCharId"):
            v = self.user_info.get(k)
            if isinstance(v, (int, float)) and int(v) > 0:
                ids.add(int(v))
        return ids

    def close(self) -> None:
        with self.lock:
            if self._battle_pre_stop:
                self._battle_pre_stop.set()
            if self.joined_room and self.channel:
                try:
                    _send(self.channel, "leaveRoom", [])
                except OSError:
                    pass
                self.joined_room = False
            for conn in (self.battle_pre_sock, self.channel, self.main):
                if conn:
                    try:
                        conn.close()
                    except OSError:
                        pass
            self.battle_pre_sock = self.channel = self.main = None
            self.token = ""
            self.current_room = None
            self.room_users = []
            self.pending_battle_ticket = None
            self.current_channel_id = None
            self.channel_rooms.clear()

    def connect(self) -> None:
        with self.lock:
            vars = self.vars
            errors: list[str] = []

            def _discover() -> list[tuple[str, int]]:
                resurl = str(vars.get("resurl") or "").strip()
                if resurl.lower().startswith(("http://", "https://")):
                    try:
                        self.hall_config = fetch_hall_config(resurl)
                        eps = self.hall_config.get("endpoints")
                        if eps:
                            return eps
                    except Exception:  # noqa: BLE001
                        pass
                    try:
                        return endpoints(resurl)
                    except Exception:  # noqa: BLE001
                        pass
                # resurl 缺失/无效（页面没 flashvars、或网络失败拿到错误页）时，
                # 退回上次登录成功记住的节点，避免直接抛 FileNotFoundError。
                cached = load_cached_endpoints()
                if cached:
                    print("[login] resurl 无效，改用本地缓存的登录节点", flush=True)
                    return cached
                raise LobbyError("大厅配置不可用且无本地节点缓存（检查网络或重新登录）")

            def _try(ep_list: list[tuple[str, int]]) -> bool:
                for host, port in ep_list[:4]:
                    conn = None
                    try:
                        conn = socket.create_connection((host, port), timeout=6)
                        conn.settimeout(8)
                        _send(conn, "getUserCharacterState",
                              [vars["username"], vars["timestamp"],
                               int(vars["isadult"]), vars["sign"], self.extra])
                        state = _await(conn, {"callbackGetUserCharacterState"})
                        if state.get("parameters") != [True]:
                            raise LobbyError("character check rejected")
                        _send(conn, "loginV3", [vars["username"], int(vars["isadult"]),
                                                vars["timestamp"], vars["sign"], 1,
                                                self.extra, ""])
                        login = _await(conn, {"callBackLoginV3", "callBackLoginFail"})
                        if (login.get("functionName") != "callBackLoginV3"
                                or login.get("parameters") != [1]):
                            raise LobbyError("lobby login rejected")
                        _send(conn, "getUserDataByLogin", [])
                        user_reply = _await(conn, {"callBackGetUserDataByLogin"})
                        params = user_reply.get("parameters") or []
                        user = params[0] if params and isinstance(params[0], dict) else {}
                        self.user_info = user
                        self.token = str(user.get("token") or "")
                        if not self.token:
                            raise LobbyError("channel token missing from login reply")
                        raw_id = user.get("characterId")
                        if isinstance(raw_id, (int, float)):
                            self.user_id = int(raw_id)
                        self.main = conn
                        self._last_heartbeat = time.monotonic()
                        # 记忆可用登录节点（下次直连，等价 StrikeGod 缓存 LOGIN_SERVER）
                        save_endpoint(host, port)
                        return True
                    except (OSError, ValueError, KeyError, LobbyError) as exc:
                        errors.append(f"{host}:{port} {type(exc).__name__}")
                        if conn:
                            conn.close()
                return False

            if self.endpoints_hint:
                # 直连已知登录节点（StrikeGod 形态）：先不解析 hall_config.xml。
                print("[login] 使用缓存登录节点 %d 个: %s" %
                      (len(self.endpoints_hint),
                       ", ".join("%s:%d" % e for e in self.endpoints_hint[:4])), flush=True)
                if _try(list(self.endpoints_hint)):
                    return
                print("[login] 缓存节点全部失败，回退节点发现…", flush=True)
            if _try(_discover()):
                return
            raise LobbyError("lobby connection failed: " + ", ".join(errors))

    def send_heartbeat(self) -> None:
        with self.lock:
            now = time.monotonic()
            if now - self._last_heartbeat < 18.0:
                return
            self._last_heartbeat = now
            for conn in (self.main, self.channel):
                if conn:
                    try:
                        _send(conn, "heartBeat", [])
                    except OSError as exc:
                        target = "channel" if conn is self.channel else "main"
                        trace_protocol_event(f"lobby heartbeat_error target={target} type={type(exc).__name__}")
                        if conn is self.channel:
                            self._drop_channel("heartbeat_error")
                        else:
                            try:
                                self.main.close()
                            except OSError:
                                pass
                            self.main = None

    def refresh_user_data(self) -> dict[str, Any]:
        with self.lock:
            if not self.main:
                raise LobbyError("not connected")
            _send(self.main, "getUserDataByLogin", [])
            reply = _await(self.main, {"callBackGetUserDataByLogin"})
            params = reply.get("parameters") or []
            if params and isinstance(params[0], dict):
                self.user_info = params[0]
            return self.user_info

    # -------------------------------------------------------- Warehouse & Bags
    def select_bag(self, bag_index: int) -> dict[str, Any]:
        with self.lock:
            if not self.main:
                raise LobbyError("not connected")
            _send(self.main, "selectBag", [int(bag_index)])
            reply = _await(self.main, {"onSelectBag"})
            params = reply.get("parameters") or []
            chosen = int(params[0]) if params and isinstance(params[0], (int, float)) else int(bag_index)
            self.user_info["selectedBagIndex"] = chosen
            return {"ok": True, "selectedBagIndex": chosen}

    def equip_item(self, bag_index: int, storage_id: str) -> dict[str, Any]:
        with self.lock:
            if not self.main:
                raise LobbyError("not connected")
            _send(self.main, "equip", [int(bag_index), str(storage_id)])
            reply = _await(self.main, {"onEquip"})
            params = reply.get("parameters") or []
            ok = (len(params) < 3) or (params[2] == 1)
            if ok:
                try:
                    self.refresh_user_data()
                except Exception:
                    pass
            return {"ok": ok, "bagIndex": int(bag_index), "storageId": str(storage_id), "raw": params}

    def unequip_item(self, bag_index: int, storage_id: str) -> dict[str, Any]:
        with self.lock:
            if not self.main:
                raise LobbyError("not connected")
            _send(self.main, "unequip", [int(bag_index), str(storage_id)])
            reply = _await(self.main, {"onUnequip"})
            params = reply.get("parameters") or []
            try:
                self.refresh_user_data()
            except Exception:
                pass
            return {"ok": True, "bagIndex": int(bag_index), "storageId": str(storage_id), "raw": params}

    def change_role_team(self, team: int) -> dict[str, Any]:
        with self.lock:
            if not self.main:
                raise LobbyError("not connected")
            _send(self.main, "avatarChanged", [int(team)])
            reply = _await(self.main, {"callbackAvatarChanged"})
            params = reply.get("parameters") or []
            new_team = int(params[0]) if params and isinstance(params[0], (int, float)) else int(team)
            self.user_info["clientTeam"] = new_team
            return {"ok": True, "clientTeam": new_team}

    def select_avatar_bag(self, bag_index: int) -> dict[str, Any]:
        """Switch the official role bag, separate from the five weapon bags."""
        with self.lock:
            if not self.main:
                raise LobbyError("not connected")
            bags = self.user_info.get("avatarBagData") or []
            if not isinstance(bags, list) or not 0 <= bag_index < len(bags):
                raise LobbyError("角色背包序号无效")
            _send(self.main, "selectAvatarBag", [int(bag_index)])
            reply = _await(self.main, {"callBackSelectAvatarBag"})
            params = reply.get("parameters") or []
            code = int(params[0]) if params else 0
            if code == 1:
                self.user_info["selectAvatarBagIndex"] = int(params[1]) if len(params) > 1 else bag_index
                if len(params) > 2:
                    self.user_info["defaultAvatar"] = int(params[2])
            return {"ok": code == 1, "code": code,
                    "selectedAvatarBagIndex": self.user_info.get("selectAvatarBagIndex")}

    def equip_avatar(self, bag_index: int, avatar_id: int) -> dict[str, Any]:
        """Equip an owned root avatar via the lobby's equipRootAvatar RPC."""
        with self.lock:
            if not self.main:
                raise LobbyError("not connected")
            bags = self.user_info.get("avatarBagData") or []
            owned = self.user_info.get("rootAvatarDataHashMap") or {}
            if not isinstance(bags, list) or not 0 <= bag_index < len(bags):
                raise LobbyError("角色背包序号无效")
            if not isinstance(owned, dict) or str(avatar_id) not in owned:
                raise LobbyError("该角色未在官服个人仓库中")
            _send(self.main, "equipRootAvatar", [int(bag_index), int(avatar_id)])
            reply = _await(self.main, {"callBackEquipRootAvatar"})
            params = reply.get("parameters") or []
            code = int(params[0]) if params else 0
            if code == 1 and len(params) > 1 and isinstance(params[1], list):
                self.user_info["avatarBagData"] = params[1]
                if len(params) > 2:
                    self.user_info["defaultAvatar"] = int(params[2])
            return {"ok": code == 1, "code": code, "avatarId": avatar_id}

    def request_battle_token(self, battle_flag: int = 1) -> str:
        with self.lock:
            if not self.main:
                raise LobbyError("not connected")
            username = str(self.user_info.get("username") or self.vars.get("username") or "")
            _send(self.main, "loginBattle", [username, int(battle_flag)])
            reply = _await(self.main, {"callbackLoginBattle"})
            params = reply.get("parameters") or []
            return str(params[0]) if params and params[0] is not None else ""

    # -------------------------------------------------------- Channels & Rooms
    def get_channels(self) -> dict[int, dict]:
        with self.lock:
            if not self.main:
                raise LobbyError("not connected")
            _send(self.main, "getRoomChannel", [])
            # 登录后服务端会先推一批业务帧（callbackUpdateRpgTask /
            # onCheckIllegalPlayerOrTeamName / callbackSyncUnreadWindows 等），
            # 默认 limit=40 不够，callChannelList 会被挤到后面导致超时。
            # 这里放宽到 300，并容忍中途推送。
            try:
                reply = _await(self.main, {"callChannelList"}, limit=300)
            except LobbyError:
                # 极端情况下再补发一次请求
                _send(self.main, "getRoomChannel", [])
                reply = _await(self.main, {"callChannelList"}, limit=300)
            params = reply.get("parameters") or []
            rows = params[0] if params and isinstance(params[0], list) else []
            self.channels = {int(row["id"]): row for row in rows
                             if isinstance(row, dict) and isinstance(row.get("id"), (int, float))}
            return self.channels

    def ensure_channel(self, channel_id: int) -> None:
        """Connect to the target channel server if not already connected to it."""
        with self.lock:
            if not self.main:
                raise LobbyError("not connected")
            if self.channel and self.current_channel_id == channel_id:
                return
            if self.joined_room:
                self.leave_room()
            if self.channel:
                try:
                    self.channel.close()
                except OSError:
                    pass
                self.channel = None
                self.current_channel_id = None
                self.channel_rooms.clear()

            if not self.channels:
                self.get_channels()
            channel = self.channels.get(channel_id)
            if not channel:
                raise LobbyError(f"频道 {channel_id} 不存在")
            _send(self.main, "channelAvaliable", [channel_id])
            available = _await(self.main, {"onChannelAvaliable"})
            result = available.get("parameters") or []
            if len(result) < 2 or result[0] != channel_id or result[1] != 1:
                raise LobbyError(f"频道 {channel.get('name', channel_id)} 当前不可用")
            host = channel.get("serverDomain") or channel.get("ip")
            port = int(channel["port"])
            conn = socket.create_connection((host, port), timeout=6)
            try:
                conn.settimeout(8)
                _send(conn, "enterChannel", [self.token, channel_id])
                entered = _await(
                    conn,
                    {"callEnterChannelSuccess", "callbackEnterChannelSuccess"},
                    on_other=self._handle_channel_push,
                )
                if (entered.get("parameters") or [None])[0] != 1:
                    raise LobbyError("进入频道被服务器拒绝")
                self.channel = conn
                self.current_channel_id = channel_id
                self.channel_rooms.clear()
            except Exception:
                conn.close()
                raise

    def _drop_channel(self, reason: str) -> None:
        """Forget a closed channel socket so the next room request can reconnect."""
        trace_protocol_event(f"lobby channel_drop={reason}")
        if self.channel:
            try:
                self.channel.close()
            except OSError:
                pass
        self.channel = None
        self.current_channel_id = None
        self.joined_room = False
        self.current_room = None
        self.room_users = []
        self.channel_rooms.clear()

    def pick_default_channel_id(self) -> int:
        if not self.channels:
            self.get_channels()
        lv = int(self.user_info.get("lv") or 50)
        normal = [
            ch for ch in self.channels.values()
            if int(ch.get("allowedRoomTypeId") or 1) == 1
            and int(ch.get("limitMinLV") or 0) <= lv <= int(ch.get("limitMaxLV") or 999)
        ]
        if not normal:
            normal = list(self.channels.values())
        if not normal:
            raise LobbyError("未获取到可用频道")
        # Prefer populated normal channels (e.g. 自由频道 / 爆破频道 / 娱乐频道)
        normal.sort(key=lambda c: (-int(c.get("number") or 0), int(c.get("position") or 999)))
        return int(normal[0]["id"])

    def list_channel_rooms(self, channel_id: int | None = None) -> list[dict[str, Any]]:
        """Enter channel and fetch full live room list via official roomList -> callBackShowRoomList."""
        with self.lock:
            cid = int(channel_id) if channel_id else (self.current_channel_id or self.pick_default_channel_id())
            for attempt in range(2):
                self.ensure_channel(cid)
                assert self.channel is not None
                try:
                    _send(self.channel, "roomList", [])
                    reply = _await(
                        self.channel,
                        {"callBackShowRoomList"},
                        limit=48,
                        on_other=self._handle_channel_push,
                    )
                    break
                except (OSError, LobbyError) as exc:
                    self._drop_channel(type(exc).__name__)
                    if attempt:
                        raise
            params = reply.get("parameters") or []
            raw = params[0] if params else []
            rows = _extract_dict_list(raw)
            self.channel_rooms = {}
            for r in rows:
                rid = int(r.get("roomId") or 0)
                if rid > 0:
                    r.setdefault("channelId", cid)
                    self.channel_rooms[rid] = r
            return list(self.channel_rooms.values())

    def search_rooms(self, race_type: int, sub_race_type: int = 0,
                     map_id: int = 0) -> list[dict]:
        with self.lock:
            if not self.main:
                raise LobbyError("not connected")
            if race_type <= 0:
                raise ValueError("race_type must be positive")
            _send(self.main, "searchRoomListAllChannel", [race_type, sub_race_type, map_id])
            reply = _await(self.main, {"onSearchRoomListAllChannel"})
            params = reply.get("parameters") or []
            return params[0] if params and isinstance(params[0], list) else []

    def enter_room(self, room_id: int, password: str = "") -> dict:
        with self.lock:
            if not self.main:
                raise LobbyError("not connected")
            if self.joined_room:
                self.leave_room()
            channel_id = room_id // (1 << 38)
            self.ensure_channel(channel_id)
            assert self.channel is not None
            _send(self.channel, "joinRoom", [room_id, password])
            joined = _await(
                self.channel,
                {
                    "callBackJoinRoom",
                    "callBackRoomNotExist",
                    "callBackRoomFull",
                    "callBackJoinRoomFail",
                    "callBackEnterRoomPasswordFalse",
                    "callBackRoomBlackUser",
                },
                on_other=self._handle_channel_push,
            )
            self._apply_join_reply(joined, fallback_room_id=room_id)
            return joined

    def create_room(
        self,
        room_name: str = DEFAULT_ROOM_NAME,
        race_type: int = 3,
        sub_race_type: int = 0,
        scene_id: int = 12,
        game_limit: int = 16,
        observer_flag: bool = False,
        password: str = "",
        rule_type: int = 1,
        rule_value: int = 150,
        channel_id: int | None = None,
        extra_fields: dict | None = None,
    ) -> dict[str, Any]:
        with self.lock:
            cid = int(channel_id) if channel_id else (self.current_channel_id or self.pick_default_channel_id())
            self.ensure_channel(cid)
            assert self.channel is not None
            room_obj = {
                "$class": "bean.RoomInfo",
                "roomId": 0,
                "roomDisplayId": 0,
                "roomName": normalize_room_name(room_name),
                "password": str(password or ""),
                "raceType": int(race_type),
                "subRaceType": int(sub_race_type),
                "ruleType": int(rule_type),
                "ruleValue": int(rule_value),
                # Official CreateRoomMediator copies the selected player count
                # directly into limitNumber. The server fills gameLimitNumber.
                "limitNumber": int(game_limit),
                "sceneId": int(scene_id),
                "status": 0,
                "reLiveTime": 0,
                "createCharacterId": 0,
                "createCharVipLv": 0,
                "isGmCreated": False,
                "onlyGMJoinObserver": False,
                "createCharName": "",
                "accessNumber": 0,
                "battleNumber": 0,
                "isJoin": True,
                "observerFlag": bool(observer_flag),
                "quickStartFlag": False,
                "gameStatus": 0,
                "gameLimitNumber": 0,
                "mateBoomHurtInvalid": False,
                "botLevel": 1,
                "botWeapon": 7,
                "bagDataWeaponSlotScore": 0,
                "customizeWeaponIndexList": None,
                "customizeWeaponRoundNum": 0,
                "isUnlimitedSpeed": False,
            }
            if extra_fields:
                room_obj.update(extra_fields)
            _send(self.channel, "createRoom", [room_obj])
            joined = _await(
                self.channel,
                {"callBackJoinRoom", "callBackCanNotCreateRoom", "callBackJoinRoomFail"},
                on_other=self._handle_channel_push,
            )
            self._apply_join_reply(joined, fallback_room_id=0)
            return joined

    def _apply_join_reply(self, joined: dict[str, Any], fallback_room_id: int) -> None:
        params = joined.get("parameters") or []
        ok = joined.get("functionName") == "callBackJoinRoom" and (params[0] if params else None) == 1
        self.joined_room = ok
        self.pending_battle_ticket = None
        self.last_room_error = ""
        if ok:
            room_dict = params[1] if len(params) > 1 and isinstance(params[1], dict) else {"roomId": fallback_room_id}
            self.current_room = room_dict
            owner_id = int(room_dict.get("createCharacterId") or 0)
            raw_users = params[2] if len(params) > 2 else []
            self.room_users = _normalize_room_users(raw_users, owner_id, self._my_char_ids())
        else:
            fn = str(joined.get("functionName") or "join failed")
            if fn == "callBackCanNotCreateRoom":
                self.last_room_error = format_create_room_error(params[0] if params else None)
            else:
                err_map = {
                    "callBackRoomFull": "房间人数已满",
                    "callBackRoomNotExist": "房间已解散或不存在",
                    "callBackEnterRoomPasswordFalse": "房间密码错误",
                    "callBackRoomBlackUser": "无法加入该房间",
                }
                self.last_room_error = err_map.get(fn, fn)

    def request_rejoin_ticket(self, timeout: float = 4.0, rpc_name: str = "startGame",
                              params: list[Any] | None = None) -> dict[str, Any] | None:
        """对局进行中再要一张战斗票 —— 就是大厅里「进战斗」按钮做的事。

        官方 AS3：`LobbyLogic.reStartGame()` = `callRemote("startGame")`，
        服务端回 `callBackStartGame(...)`，里面带着新的 serverIp/port/timestamp/sign。
        房间不用动，人在房间里，反复走这条路就能反复重进同一场对局。
        """
        with self.lock:
            if not self.channel:
                raise LobbyError("当前不在频道，无法请求重进票据")
            self.pending_battle_ticket = None
            _send(self.channel, rpc_name, list(params or []))
            deadline = time.time() + timeout
            while time.time() < deadline:
                ticket = self.pending_battle_ticket
                if ticket:
                    return ticket
                try:
                    readable, _, _ = select.select([self.channel], [], [], 0.12)
                except (OSError, ValueError):
                    return None
                if not readable:
                    continue
                try:
                    msg = read_packet(self.channel)
                except (OSError, ValueError):
                    return None
                if isinstance(msg, dict):
                    self._handle_channel_push(msg)
                    ticket = self.pending_battle_ticket
                    if ticket:
                        return ticket
            return None

    def leave_room(self) -> None:
        """Leave current room while keeping the channel connection open for instant room browsing."""
        with self.lock:
            if self.channel and self.joined_room:
                try:
                    _send(self.channel, "leaveRoom", [])
                    self.poll_channel_events(timeout=0.15)
                except OSError:
                    pass
            self.joined_room = False
            self.current_room = None
            self.room_users = []
            self.pending_battle_ticket = None

    def change_team(self, team: int, observer: bool = False) -> dict[str, Any]:
        """Switch to Team 1 (雷霆战警 CT) or Team 2 (风暴联盟 T) via official changeTeam([1|2, False])."""
        with self.lock:
            if not self.channel or not self.joined_room:
                raise LobbyError("当前不在房间内")
            if observer:
                return self.switch_to_observer()
            target_team = 1 if int(team) <= 1 else 2
            _send(self.channel, "changeTeam", [target_team, False])
            self.poll_channel_events(timeout=0.35)
            return {"ok": True, "team": target_team}

    def switch_to_observer(self) -> dict[str, Any]:
        """Switch into room observer seat via official changeGameToObserver."""
        with self.lock:
            if not self.channel or not self.joined_room:
                raise LobbyError("当前不在房间内")
            _send(self.channel, "changeGameToObserver", [])
            self.poll_channel_events(timeout=0.35)
            return {"ok": True, "observer": True}

    def start_game(self) -> dict[str, Any]:
        """Send startGame (ready / cancelReady / joinInProgress / hostStart) on channel socket."""
        with self.lock:
            if not self.channel or not self.joined_room:
                raise LobbyError("当前不在房间内")
            self.pending_battle_ticket = None
            self.last_room_error = ""
            race_type = int((self.current_room or {}).get("raceType") or 0)
            if race_type in BIO_Z_MODES:
                _send(self.channel, "syncBattleBioEquip", [])
            else:
                _send(self.channel, "startGame", [])

            # Wait up to 2.2s: if host started or room is already in-game, callBackStartGame arrives immediately;
            # if non-host clicked Ready in a waiting room, callBackRefreshUserStatus arrives quickly!
            deadline = time.monotonic() + 2.2
            saw_ready_change = False
            while time.monotonic() < deadline:
                evs = self.poll_channel_events(timeout=0.2)
                if self.pending_battle_ticket:
                    return {"ok": True, "ticket": self.pending_battle_ticket}
                if self.last_room_error:
                    return {"ok": False, "error": self.last_room_error}
                if "callBackRefreshUserStatus" in evs:
                    saw_ready_change = True
                    break
            if saw_ready_change:
                return {"ok": True, "waiting": True, "message": "准备状态已更新，等待房主开始对局"}
            return {"ok": True, "waiting": True, "message": "已发送请求，等待房主开局或服务器分配战斗服"}

    def poll_channel_events(self, timeout: float = 0.05) -> list[str]:
        events: list[str] = []
        with self.lock:
            if not self.channel:
                return events
            for _ in range(24):
                try:
                    readable, _, _ = select.select([self.channel], [], [], timeout)
                except (OSError, ValueError) as exc:
                    self._drop_channel(type(exc).__name__)
                    break
                if not readable:
                    break
                timeout = 0.0
                try:
                    self.channel.settimeout(2.0)
                    msg = decode_apc(read_packet(self.channel))
                except TimeoutError:
                    break
                except (OSError, ValueError) as exc:
                    self._drop_channel(type(exc).__name__)
                    break
                finally:
                    if self.channel:
                        self.channel.settimeout(8.0)
                fn = str(msg.get("functionName") or "")
                events.append(fn)
                self._handle_channel_push(msg)
        return events

    def _handle_channel_push(self, msg: dict[str, Any]) -> None:
        fn = msg.get("functionName")
        params = msg.get("parameters") or []
        owner_id = int((self.current_room or {}).get("createCharacterId") or 0)
        my_ids = self._my_char_ids()

        if fn == "callBackStartGame" and len(params) >= 6:
            self.pending_battle_ticket = {
                "characterId": int(params[0]),
                "roomId": int(params[1]),
                "serverIp": str(params[2]),
                "serverPort": int(params[3]),
                "timestamp": str(params[4]),
                "passwordStr": str(params[5]),
                "model": str(params[6]) if len(params) > 6 else "normal",
            }
        elif fn == "callbackSyncBattleBioEquip" and params and params[0] == 1 and self.channel:
            try:
                _send(self.channel, "startGame", [])
            except OSError:
                pass
        elif fn == "callBackStartGameFail":
            code = params[0] if params else "?"
            code_map = {
                162: "阵营人数不平衡或有人未准备",
                163: "需要至少两名玩家才能开始",
            }
            self.last_room_error = code_map.get(code, f"无法开始对局 (错误码={code})")
        elif fn == "callBackRefreshCurrentRoom" and params and isinstance(params[0], dict):
            self.current_room = params[0]
            new_owner = int(self.current_room.get("createCharacterId") or 0)
            for u in self.room_users:
                u["isOwner"] = (u["characterId"] == new_owner and new_owner > 0)
        elif fn == "callBackRefreshRoomStatus" and params and self.current_room:
            self.current_room["status"] = int(params[0])
        elif fn == "callBackRefreshUser" and params:
            self.room_users = _normalize_room_users(params[0], owner_id, my_ids)
        elif fn == "callBackUserJoin" and params and isinstance(params[0], dict):
            u = _normalize_room_user(params[0], owner_id, my_ids)
            cid = u["characterId"]
            self.room_users = [x for x in self.room_users if x["characterId"] != cid] + [u]
        elif fn == "callBackUserLeave" and params:
            # LobbyLogic: callBackUserLeave(newOwnerId, leftCharId)
            if len(params) >= 2:
                new_owner = int(params[0])
                left_id = int(params[1])
                if self.current_room and new_owner > 0:
                    self.current_room["createCharacterId"] = new_owner
                self.room_users = [x for x in self.room_users if x["characterId"] != left_id]
                for u in self.room_users:
                    u["isOwner"] = (u["characterId"] == new_owner and new_owner > 0)
            else:
                left_id = int(params[0])
                self.room_users = [x for x in self.room_users if x["characterId"] != left_id]
        elif fn == "callBackUserWasKicked" and params:
            left_id = int(params[0])
            self.room_users = [x for x in self.room_users if x["characterId"] != left_id]
        elif fn == "callBackRefreshUserStatus" and len(params) >= 3:
            cid = int(params[0])
            ready_val = int(params[1])
            in_game = bool(params[2])
            for u in self.room_users:
                if u["characterId"] == cid:
                    u["ready"] = (ready_val == 1)
                    u["inGame"] = in_game
        elif fn == "callBackRefreshReadyUsersStatusStartGame" and params and isinstance(params[0], list):
            cids = {int(x) for x in params[0] if isinstance(x, (int, float))}
            for u in self.room_users:
                if u["characterId"] in cids:
                    u["ready"] = True
                    u["inGame"] = True
        elif fn == "callBackRefreshUserEndGame" and params and isinstance(params[0], list):
            cids = {int(x) for x in params[0] if isinstance(x, (int, float))}
            for u in self.room_users:
                if u["characterId"] in cids:
                    u["ready"] = False
                    u["inGame"] = False
        elif fn == "callBackChangeTeam" and len(params) >= 2:
            cid = int(params[0])
            new_team = int(params[1])
            obs = bool(params[2]) if len(params) > 2 else False
            if cid in my_ids and new_team in (1, 2):
                self.user_info["clientTeam"] = new_team
            for u in self.room_users:
                if u["characterId"] == cid:
                    if new_team in (1, 2):
                        u["team"] = new_team
                    u["observerFlag"] = obs
        elif fn == "callBackChangeGameToObserver" and len(params) >= 2:
            cid = int(params[0])
            obs = bool(params[1])
            for u in self.room_users:
                if u["characterId"] == cid:
                    u["observerFlag"] = obs
        elif fn in ("callBackLeaveRoom", "callBackWasKickedRoom"):
            self.joined_room = False
            self.current_room = None
            self.room_users = []
        elif fn in ("callBackAddRoom", "callBackChangeRoomData") and len(params) >= 2 and isinstance(params[1], dict):
            r = params[1]
            rid = int(r.get("roomId") or 0)
            if rid > 0:
                r.setdefault("channelId", int(params[0]) if isinstance(params[0], (int, float)) else (self.current_channel_id or 0))
                self.channel_rooms[rid] = r
        elif fn == "callBackDeleteRoom" and len(params) >= 2:
            rid = int(params[1])
            self.channel_rooms.pop(rid, None)

    def build_battle_launch_config(self, ticket: dict[str, Any]) -> BattleLaunchConfig:
        """Assemble genuine official NetData.BootConfigData matching 5_64/10_64 debug.log."""
        self.game_start_count += 1
        tcp_port = int(ticket["serverPort"])
        udp_port = tcp_port + 150

        server_id_str = str(self.vars.get("serverId") or "5")
        try:
            server_id = int(server_id_str)
        except ValueError:
            server_id = 5

        raw_login_id = self.user_info.get("loginId")
        try:
            login_id = int(raw_login_id) if raw_login_id is not None else 9
        except (TypeError, ValueError):
            login_id = 9

        raw_op_id = self.user_info.get("operatorId")
        try:
            generate_id = int(raw_op_id) if raw_op_id is not None else 1
        except (TypeError, ValueError):
            generate_id = 1

        setting = self.user_info.get("settingBean")
        if not isinstance(setting, dict):
            setting = {}
        # UserSettingBean.unityWindowModelValue is a computed Flash getter; the
        # official AMF object only contains the raw "0"/"1" field.
        win_mode = "exclusive" if str(setting.get("unityWindowModel") or "0") == "1" else "borderless"
        other_setting: dict[str, Any] = {}
        try:
            parsed_other = json.loads(setting.get("otherSettingString") or "{}")
            if isinstance(parsed_other, dict):
                other_setting = parsed_other
        except (TypeError, ValueError, AttributeError):
            other_setting = {}

        default_kill_icons = ["defaultkill", "headshot", "knifekill", "defaultkill"]
        kill_icons_raw = setting.get("killIcon")
        if not isinstance(kill_icons_raw, list):
            kill_icons_raw = other_setting.get("killIcon")
        kill_icons = (
            [str(x or fallback) for x, fallback in zip(kill_icons_raw[:4], default_kill_icons)]
            if isinstance(kill_icons_raw, list) and len(kill_icons_raw) >= 4
            else list(default_kill_icons)
        )

        pvp_effect_type = (0 if bool(other_setting["pvpEfectType"]) else 1) if "pvpEfectType" in other_setting else 0
        pve_effect_type = (0 if bool(other_setting["pveEfectType"]) else 1) if "pveEfectType" in other_setting else 1
        try:
            pvp_effect_color = int(other_setting.get("pvpEfectColor") or 0)
        except (TypeError, ValueError):
            pvp_effect_color = 0
        try:
            pve_effect_color = int(other_setting.get("pveEfectColor") or 0)
        except (TypeError, ValueError):
            pve_effect_color = 0

        return BattleLaunchConfig(
            resource_base=str(self.vars.get("resurl") or ""),
            battle_server_ip=str(ticket["serverIp"]),
            battle_server_tcp_port=tcp_port,
            battle_server_udp_port=udp_port,
            room_id=int(ticket["roomId"]),
            user_id=int(self.user_info.get("userId") or self.user_id or 0),
            char_id=int(ticket["characterId"]),
            timestamp=str(ticket["timestamp"]),
            sign=str(ticket["passwordStr"]),
            server_id=server_id,
            external_url=str(self.hall_config.get("externalURL") or ""),
            platform=str(self.hall_config.get("platform") or "4399"),
            game_start_count=self.game_start_count,
            is_direct_proxy=str(self.user_info.get("isp") or "") in self.hall_config.get("directProxyIsp", []),
            client_debug=bool(self.user_info.get("isDebugAccount")),
            stat_url=str(self.hall_config.get("statURL") or ""),
            login_id=login_id,
            generate_id=generate_id,
            scene_tcp_proxy=str(self.hall_config.get("sceneTcpProxy") or ""),
            sign_file_name=str(self.hall_config.get("signConfigFileName") or ""),
            window_mode=win_mode,
            is_new_player="false",
            speech_control_close=bool(self.hall_config.get("speechControlClose", False)),
            hall_mode_rule_id=1,
            effect_is_open=True,
            pvp_effect_type=pvp_effect_type,
            pvp_effect_color=pvp_effect_color,
            pve_effect_type=pve_effect_type,
            pve_effect_color=pve_effect_color,
            self_kill_icons=kill_icons,
            game_start_json_attribute=DEFAULT_GAME_START_JSON,
            use_d3d11=bool(other_setting.get("useD3d11", False)),
        )

    def _auto_reconnect_enabled(self) -> bool:
        """续命重连开关：%LOCALAPPDATA%\\ssjj-toolbox\\auto_reconnect.txt 或环境变量。"""
        try:
            root = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local")
            if (root / "ssjj-toolbox" / "auto_reconnect.txt").exists():
                return True
        except OSError:
            pass
        return str(os.environ.get("SSJJ_AUTO_RECONNECT") or "").strip() in ("1", "true", "yes", "on")

    def _rejoin_every_ms(self) -> int:
        """定时重拉战斗端（无限丢枪用）：%LOCALAPPDATA%\\ssjj-toolbox\\rejoin_every_ms.txt。

        实测：服务端只在**开局**推 callBackStartGame 发票据，重进房间拿不到新票；
        但用同一张票重新做 Unity 登录，战斗服会当成断线重连接受，武器重新发放。
        所以刷枪的循环是「同票重拉战斗端」，不是「重新进房」。
        """
        try:
            root = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local")
            path = root / "ssjj-toolbox" / "rejoin_every_ms.txt"
            if path.exists():
                return int(path.read_text(encoding="utf-8").strip() or 0)
        except (OSError, ValueError):
            pass
        try:
            return int(os.environ.get("SSJJ_REJOIN_EVERY_MS") or 0)
        except (TypeError, ValueError):
            return 0

    def _start_rejoin_loop(self) -> None:
        every = self._rejoin_every_ms()
        if every <= 0 or getattr(self, "_rejoin_loop_on", False):
            return
        self._rejoin_loop_on = True
        trace_protocol_event(f"lobby rejoin_loop every_ms={every}")

        def _loop() -> None:
            while self._rejoin_loop_on:
                time.sleep(every / 1000.0)
                if not self._rejoin_loop_on:
                    break
                if getattr(self, "_rejoining", False):
                    continue
                self._rejoining = True
                try:
                    self._rejoin_battle()
                finally:
                    self._rejoining = False
                    # _rejoin_battle 内部会再次调用 launch_battle_from_ticket，
                    # 那一次不应重置本轮循环状态。

        threading.Thread(target=_loop, daemon=True, name="ssjj-rejoin-loop").start()

    def _drop_rejoin_enabled(self) -> bool:
        try:
            root = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local")
            return (root / "ssjj-toolbox" / "drop_rejoin.txt").exists()
        except OSError:
            return False

    def _drop_delay_ms(self) -> int:
        try:
            root = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local")
            path = root / "ssjj-toolbox" / "drop_delay_ms.txt"
            if path.exists():
                return int(path.read_text(encoding="utf-8").strip() or 50)
        except (OSError, ValueError):
            pass
        return 50

    @staticmethod
    def _foreground_pid() -> int:
        try:
            import ctypes
            user32 = ctypes.WinDLL("user32", use_last_error=True)
            hwnd = user32.GetForegroundWindow()
            if not hwnd:
                return 0
            pid = ctypes.c_ulong(0)
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            return int(pid.value)
        except Exception:  # noqa: BLE001
            return 0

    def _fast_rejoin_pipe(self) -> str | None:
        """让战斗端自己重连一次（不重启进程、不重载资源）。

        载荷里的 FastRejoin 调 ConnectToServerUtility.Connect()：
        断连接 → 用当前 BootConfig 的 RoomId/Timestamp/Sign 重发 LoginData。
        战斗服把同票重连当成回到同一局，玩家状态（含武器）重新下发。
        """
        import struct as _struct
        try:
            with open(r"\\.\pipe\ssjj-fast-rejoin", "r+b", buffering=0) as pipe:
                pipe.write(b"GO")
                header = pipe.read(8)
                if len(header) < 8:
                    return "short_reply"
                status = header[:4].decode("latin1").strip()
                length = _struct.unpack("<I", header[4:])[0]
                return f"{status}:{pipe.read(length).decode('utf-8', 'replace')}"
        except FileNotFoundError:
            return None
        except OSError as exc:
            return f"pipe_error:{type(exc).__name__}"

    def _start_drop_hook(self) -> None:
        """监听 G 键：战斗窗口在前台时按下 G，就在 delay 毫秒后重进对局。

        对应「丢枪 → 秒退 → 秒进 → 又一把枪」。GetAsyncKeyState 只读状态，
        不注入输入，不会碰 GameGuard 的输入检测。
        """
        if getattr(self, "_drop_hook_on", False) or not self._drop_rejoin_enabled():
            return
        self._drop_hook_on = True
        delay = self._drop_delay_ms()
        trace_protocol_event(f"lobby drop_hook on delay_ms={delay}")

        def _loop() -> None:
            import ctypes
            user32 = ctypes.WinDLL("user32", use_last_error=True)
            pressed_before = False
            while self._drop_hook_on:
                down = bool(user32.GetAsyncKeyState(0x47) & 0x8000)  # VK_G
                if down and not pressed_before:
                    pid = self._foreground_pid()
                    battle_pid = getattr(self, "_last_battle_pid", 0) or 0
                    if battle_pid and pid == battle_pid and not getattr(self, "_rejoining", False):
                        trace_protocol_event("drop_hook G_detected")
                        time.sleep(max(0, delay) / 1000.0)
                        # 优先让战斗端自己重连（毫秒级、不重载资源）；
                        # 载荷没注入时才退回「杀进程 + 重拉」。
                        outcome = self._fast_rejoin_pipe()
                        if outcome is None:
                            trace_protocol_event("drop_hook no_fast_rejoin_pipe -> kill path")
                            self._rejoining = True
                            try:
                                self._rejoin_battle()
                            finally:
                                self._rejoining = False
                        else:
                            trace_protocol_event(f"drop_hook fast_rejoin={outcome}")
                pressed_before = down
                time.sleep(0.01)

        threading.Thread(target=_loop, daemon=True, name="ssjj-drop-hook").start()

    def _arm_reconnect(self) -> None:
        """把 234 检查接成续命触发器。

        服务端 90 秒发 S2C_CHECK、150 秒下 verdict 并断链。抢在 verdict 之前
        主动断开重进，就能永远收不到那句判定 —— 这就是「秒进秒出」的原理。
        """
        from . import gameguard as _gg
        _gg.CHECK_HOOK = self._on_gameguard_check
        trace_protocol_event("lobby auto_reconnect_armed=%s" % self._auto_reconnect_enabled())
        if self._rejoin_every_ms() > 0 and not getattr(self, "_rejoin_loop_on", False):
            self._start_rejoin_loop()

    def _on_gameguard_check(self, _beat) -> None:
        if not self._auto_reconnect_enabled():
            return
        if getattr(self, "_rejoining", False):
            return
        self._rejoining = True
        threading.Thread(target=self._rejoin_battle, daemon=True,
                         name="ssjj-rejoin").start()

    def _rejoin_battle(self) -> None:
        """踢线前主动重进：杀战斗端 → 关 Stage-1 → 用同一张票重新进局。"""
        started = datetime.now()
        try:
            pid = getattr(self, "_last_battle_pid", None)
            if pid:
                # 先优雅关闭（等价于点窗口右上角/客户端自己的退局流程 BackLobby），
                # 强杀会让战斗服当场清掉对局会话，之后 reconnectGame 就没得重连了。
                closed = False
                try:
                    subprocess.run(["taskkill", "/PID", str(pid)],
                                   capture_output=True, timeout=4)
                    deadline = time.time() + 4.0
                    while time.time() < deadline:
                        if not _pid_alive(pid):
                            closed = True
                            break
                        time.sleep(0.1)
                except (OSError, subprocess.SubprocessError):
                    pass
                trace_protocol_event("rejoin graceful_close=%s" % closed)
                if not closed:
                    try:
                        subprocess.run(["taskkill", "/PID", str(pid), "/F"],
                                       capture_output=True, timeout=5)
                    except (OSError, subprocess.SubprocessError):
                        pass
            try:
                if self._battle_pre_stop:
                    self._battle_pre_stop.set()
                if self.battle_pre_sock:
                    self.battle_pre_sock.close()
            except OSError:
                pass
            self.battle_pre_sock = None
            trace_protocol_event("rejoin kill_done")
            # 先问大厅要一张新票（官方「进战斗」按钮走 reconnectGame 一类 RPC），
            # 拿不到就退回同一张票 —— 战斗服会把同票登录当成断线重连。
            ticket = None
            for rpc in ("reconnectGame", "reconnectGameByRoomId", "resumeGame"):
                try:
                    if rpc == "reconnectGameByRoomId":
                        ticket = self.request_rejoin_ticket(timeout=0.6, rpc_name=rpc,
                                                            params=[self.current_room.get("roomId")
                                                                    if self.current_room else 0])
                    else:
                        ticket = self.request_rejoin_ticket(timeout=0.6, rpc_name=rpc)
                except Exception:
                    ticket = None
                trace_protocol_event("rejoin rpc=%s ticket=%s" % (rpc, bool(ticket)))
                if ticket:
                    break
            if not ticket:
                # 关键分支：Stage-1 还开着，直接用同一张票重拉战斗端。
                # 不重做预登录（服务端会拒绝第二条 Stage-1），也不关旧连接。
                cfg = getattr(self, "_last_cfg", None)
                if cfg is None:
                    trace_protocol_event("rejoin no_cfg")
                    return
                trace_protocol_event("rejoin same_ticket_relaunch")
                res = launch_unity_battle(cfg)
                self._last_battle_pid = res.get("pid")
                trace_protocol_event(
                    "rejoin relaunch ok=%s pid=%s elapsed_s=%.1f"
                    % (res.get("ok"), res.get("pid"),
                       (datetime.now() - started).total_seconds()))
                return
            res = self.launch_battle_from_ticket(ticket)
            trace_protocol_event(
                "rejoin done ok=%s elapsed_s=%.1f"
                % (res.get("ok"), (datetime.now() - started).total_seconds()))
        except Exception as exc:  # noqa: BLE001
            trace_protocol_event("rejoin error=%s:%s" % (type(exc).__name__, exc))
        finally:
            self._rejoining = False

    def launch_battle_from_ticket(self, ticket: dict[str, Any],
                                  dry_run: bool = False) -> dict[str, Any]:
        self._last_ticket = ticket
        cfg = self.build_battle_launch_config(ticket)
        self._last_cfg = cfg
        if not dry_run:
            try:
                micro_json = self.request_battle_token(battle_flag=1)
                trace_protocol_event(f"lobby battle_token_present={bool(micro_json)}")
            except Exception as exc:
                trace_protocol_event(f"lobby battle_token_error={type(exc).__name__}")
                return {"ok": False, "error": "官服战斗令牌获取失败，已取消启动",
                        "pre_handshake_ok": False}
            if not micro_json:
                return {"ok": False, "error": "官服未下发战斗令牌，已取消启动",
                        "pre_handshake_ok": False}
            if self.battle_pre_sock:
                if self._battle_pre_stop:
                    self._battle_pre_stop.set()
                try:
                    self.battle_pre_sock.close()
                except OSError:
                    pass
                self.battle_pre_sock = None
            sock, pre_ok, pre_msg = (None, True, "跳过 Fake 预登录（SSJJ_SKIP_FAKE_LOGIN）") \
                if skip_fake_login() else pre_handshake_battle_server(cfg, micro_json)
            if not pre_ok:
                if sock:
                    try:
                        sock.close()
                    except OSError:
                        pass
                return {"ok": False, "error": "战斗服预登录失败，已取消启动",
                        "pre_handshake_ok": False, "pre_handshake_msg": pre_msg}
            self.battle_pre_sock = sock
            if sock and pre_ok:
                cached_room = self.channel_rooms.get(cfg.room_id) or {}
                room = self.current_room or cached_room
                ch_id = int(room.get("channelId") or self.current_channel_id or (cfg.room_id // (1 << 38)) or 0)
                channel = self.channels.get(ch_id, {})
                room_display_id = int(
                    room.get("roomDisplayId")
                    or cached_room.get("roomDisplayId")
                    or (cfg.room_id % 10000)
                )
                room_info = {
                    "channelName": str(channel.get("name") or ""),
                    "channelId": ch_id,
                    "roomId": room_display_id,
                    "roomName": str(room.get("roomName") or cached_room.get("roomName") or ""),
                    "limitNumber": int(room.get("limitNumber") or cached_room.get("limitNumber") or 0),
                    "battleType": 0,
                }
                stop = threading.Event()
                self._battle_pre_stop = stop
                threading.Thread(target=run_battle_proxy_relay,
                                 args=(sock, room_info, cfg.sign, stop),
                                 daemon=True, name="ssjj-battle-proxy").start()
        else:
            pre_ok, pre_msg = True, "dry_run"

        res = launch_unity_battle(cfg, dry_run=dry_run)
        if not dry_run:
            self._last_battle_pid = res.get("pid")
            self._arm_reconnect()
            # 「退房间但留在局里」实验：leaveRoom 只摘掉大厅侧的房间成员状态，
            # 战斗服已经接纳的战斗连接不受影响。用来验证 234 是不是按房间成员下发。
            try:
                leave_after = leave_room_after_ms()
            except Exception:  # noqa: BLE001 - 任何异常都不能影响进局
                leave_after = 0
            if leave_after > 0:
                def _leave_later() -> None:
                    try:
                        self.leave_room()
                        trace_protocol_event(f"lobby leave_room_after_ms={leave_after}")
                    except Exception as exc:  # noqa: BLE001
                        trace_protocol_event(
                            f"lobby leave_room_error={type(exc).__name__}")
                timer = threading.Timer(leave_after / 1000.0, _leave_later)
                timer.daemon = True
                timer.start()
        if not res.get("ok") and not dry_run:
            if self._battle_pre_stop:
                self._battle_pre_stop.set()
            if self.battle_pre_sock:
                try:
                    self.battle_pre_sock.close()
                except OSError:
                    pass
                self.battle_pre_sock = None
        res["pre_handshake_ok"] = pre_ok
        res["pre_handshake_msg"] = pre_msg
        return res


def _extract_dict_list(raw: Any) -> list[dict[str, Any]]:
    if isinstance(raw, list):
        return [r for r in raw if isinstance(r, dict)]
    if isinstance(raw, dict):
        return [r for r in raw.values() if isinstance(r, dict)]
    return []


def _normalize_room_user(row: dict[str, Any], owner_id: int, my_ids: set[int]) -> dict[str, Any]:
    """Normalize ClientRoomUser using exact AS3 fields (`team` 1=CT/2=T, `observerFlag`, `readyGame`, `inGameServer`)."""
    cid = int(row.get("characterId") or row.get("globalCharId") or 0)
    raw_team = row.get("team")
    if raw_team is None:
        raw_team = row.get("_team")
    team = int(raw_team) if isinstance(raw_team, (int, float)) and int(raw_team) in (1, 2) else 1
    obs = bool(row.get("observerFlag"))
    ready = int(row.get("readyGame") or 0) == 1
    in_game = bool(row.get("inGameServer"))
    return {
        "characterId": cid,
        "playerName": str(row.get("playerName") or row.get("name") or "玩家"),
        "lv": int(row.get("lv") or 1),
        "vipLv": int(row.get("vipLv") or 0),
        "team": team,                  # 1 = 雷霆战警 (CT), 2 = 风暴联盟 (T)
        "observerFlag": obs,           # True = 观战位
        "ready": ready,
        "inGame": in_game,
        "isOwner": (cid == owner_id and owner_id > 0),
        "isSelf": cid in my_ids,
        "clanName": str(row.get("teamName") or ""),
    }


def _normalize_room_users(raw: Any, owner_id: int, my_ids: set[int]) -> list[dict[str, Any]]:
    return [_normalize_room_user(r, owner_id, my_ids) for r in _extract_dict_list(raw)]
