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
# 官方 ChannelsProxy.rapid_channels = [106]（疾速频道，服务端强制只开放背包 1-2）
RAPID_BAG_LIMIT_CHANNELS = {106}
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


def _detect_micro_version() -> str:
    """读取本机官方微端版本号（对应 lobby.php 中 wdapp.getMicoVersion()）。"""
    try:
        conf = Path(quick_login.P.GAME_DIR) / "patch_version.conf"
        if conf.is_file():
            ver = conf.read_text(encoding="utf-8", errors="ignore").strip()
            if ver:
                return ver
    except Exception:
        pass
    return "1.0.1.477"


def fetch_lobby_page(username: str, password: str, sid: int,
                     captcha_code: str = "", captcha_session: str = "") -> bytes:
    """Get the official one-time launcher page with MicroClient identity cookies."""
    if captcha_code or captcha_session:
        ok, entry, captcha = quick_login.get_login_url(
            username, password, sid,
            captcha_code=captcha_code, captcha_session=captcha_session,
        )
    else:
        ok, entry, captcha = quick_login.get_login_url(username, password, sid)
    if not ok:
        if captcha:
            raise LobbyError(
                "4399 当前触发图形验证码风控（请检查账号密码是否正确，或在下方输入图形验证码后重试）："
                + str(entry)
            )
        raise LobbyError(f"4399 登录未通过：{entry}")
    if urlsplit(entry).hostname != "login.4399ssjj.com":
        raise LobbyError("unexpected entry host")
    cj = http.cookiejar.CookieJar()
    opener = build_opener(HTTPCookieProcessor(cj))
    with opener.open(Request(entry, headers={"User-Agent": quick_login.UA}), timeout=20) as response:
        landing = urlsplit(response.url)
        if landing.hostname != "cdn.4399ssjj.com" or not landing.path.endswith("/lobby.php"):
            raise LobbyError("unexpected lobby landing page")
        target = urlunsplit((landing.scheme, landing.netloc,
                             landing.path[:-9] + "lobby_truly.php", landing.query, ""))
        # 复刻 lobby.php 里 CEF 微端注入的 wdapp JS Cookie，否则 lobby_truly.php 默认按网页 Flash
        # 生成 flashvars.extParams.isMicroClient=0，导致官服偶发按网页 Flash 锁死 3-5 号背包（仅开放 1-2 背包）
        micro_ver = _detect_micro_version()
        wd_cookies = (
            f"ssjj_isMicroClient=1; ssjj_microVersion={micro_ver}; ssjj_lobbyScale=1"
        )
        jar_cookies = "; ".join(f"{c.name}={c.value}" for c in cj)
        cookie_hdr = f"{jar_cookies}; {wd_cookies}" if jar_cookies else wd_cookies
        req_truly = Request(
            target,
            headers={
                "User-Agent": quick_login.UA,
                "Referer": response.url,
                "Cookie": cookie_hdr,
            },
        )
        with opener.open(req_truly, timeout=20) as lobby:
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
        self.battle_bridge: Any = None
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
        self.room_chat_messages: list[dict[str, Any]] = []
        self._room_password = ""
        self._room_reconnect_snapshot: dict[str, Any] | None = None
        self._room_restore_retry_at: float = 0.0
        self._last_self_chat: dict[str, Any] | None = None
        self._chat_send_times: list[float] = []
        self._rpg2_chat_sock: socket.socket | None = None
        self._rpg2_chat_host_port: tuple[str, int] | None = None
        self._rpg2_battle_room_id: int = 0
        self._rpg2_battle_camp: int = 1
        self._rpg2_seen_ids: set[int] = set()
        self._rpg2_last_heartbeat: float = 0.0
        self.pending_battle_ticket: dict[str, Any] | None = None
        self.in_game_server: bool = False
        self._cached_micro_json: str = ""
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
            if getattr(self, "battle_bridge", None) is not None:
                try:
                    self.battle_bridge.close()
                except Exception:  # noqa: BLE001
                    pass
                self.battle_bridge = None
            if self._battle_pre_stop:
                self._battle_pre_stop.set()
            if self.joined_room and self.channel:
                try:
                    _send(self.channel, "leaveRoom", [])
                except OSError:
                    pass
                self.joined_room = False
            for conn in (getattr(self, "_rpg2_chat_sock", None), self.battle_pre_sock, self.channel, self.main):
                if conn:
                    try:
                        conn.close()
                    except OSError:
                        pass
            self._rpg2_chat_sock = None
            self._rpg2_chat_host_port = None
            self.battle_pre_sock = self.channel = self.main = None
            self.token = ""
            self.current_room = None
            self.room_users = []
            self.room_chat_messages = []
            self._room_password = ""
            self._room_reconnect_snapshot = None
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
                        # 登录大厅后立即预声明 Unity 微端战斗标记 (battleFlag=1)，
                        # 确保无论是自己点开始还是房主开局推送 callBackStartGame，服务端都按 Unity 5 背包构建对局快照
                        try:
                            username = str(self.user_info.get("username") or vars.get("username") or "")
                            if username:
                                _send(conn, "loginBattle", [username, 1])
                                b_rep = _await(conn, {"callbackLoginBattle"})
                                b_params = b_rep.get("parameters") or []
                                if b_params and b_params[0]:
                                    self._cached_micro_json = str(b_params[0])
                        except Exception:  # noqa: BLE001
                            pass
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

    def _await_main(self, names: set[str], limit: int = 40) -> dict:
        return _await(self.main, names, limit=limit, on_other=self._handle_channel_push)

    def drain_main_pushes(self, max_packets: int = 32) -> None:
        """排空大厅主连接上的异步推送包并路由到推送处理器（聊天推送走主连接）。"""
        with self.lock:
            if not self.main:
                return
            for _ in range(max_packets):
                try:
                    readable, _, _ = select.select([self.main], [], [], 0.0)
                    if not readable:
                        break
                    msg = decode_apc(read_packet(self.main))
                    if isinstance(msg, dict):
                        self._handle_channel_push(msg)
                except Exception:  # noqa: BLE001
                    break

    def send_heartbeat(self) -> None:
        with self.lock:
            self.drain_main_pushes()
            self._poll_rpg2_chat_events()
            now = time.monotonic()
            if now - self._last_heartbeat < 18.0:
                return
            self._last_heartbeat = now
            rpg2_sock = getattr(self, "_rpg2_chat_sock", None)
            if rpg2_sock is not None:
                try:
                    _send(rpg2_sock, "heartBeat", [])
                except OSError:
                    self._close_rpg2_chat()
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
            reply = self._await_main({"callBackGetUserDataByLogin"})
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
            reply = self._await_main({"onSelectBag"})
            params = reply.get("parameters") or []
            chosen = int(params[0]) if params and isinstance(params[0], (int, float)) else int(bag_index)
            self.user_info["selectedBagIndex"] = chosen
            return {"ok": True, "selectedBagIndex": chosen}

    def equip_item(self, bag_index: int, storage_id: str) -> dict[str, Any]:
        with self.lock:
            if not self.main:
                raise LobbyError("not connected")
            _send(self.main, "equip", [int(bag_index), str(storage_id)])
            reply = self._await_main({"onEquip"}, limit=60)
            params = reply.get("parameters") or []
            ok = (len(params) < 3) or (params[2] == 1)
            err_code = int(params[2]) if len(params) >= 3 and isinstance(params[2], (int, float)) else 1
            error = {1: "", -1: "该物品不能装备到此背包", -2: "背包槽位不匹配或物品已装备",
                     -3: "该物品已过期或无权限"}.get(err_code, f"装备失败（{err_code}）")
            if ok:
                try:
                    self.refresh_user_data()
                except Exception:  # noqa: BLE001
                    pass
            return {"ok": ok, "error": error, "bagIndex": int(bag_index),
                    "storageId": str(storage_id), "raw": params}

    def unequip_item(self, bag_index: int, storage_id: str) -> dict[str, Any]:
        with self.lock:
            if not self.main:
                raise LobbyError("not connected")
            _send(self.main, "unequip", [int(bag_index), str(storage_id)])
            reply = self._await_main({"onUnequip"}, limit=60)
            params = reply.get("parameters") or []
            try:
                self.refresh_user_data()
            except Exception:  # noqa: BLE001
                pass
            return {"ok": True, "bagIndex": int(bag_index), "storageId": str(storage_id), "raw": params}

    def change_role_team(self, team: int) -> dict[str, Any]:
        with self.lock:
            if not self.main:
                raise LobbyError("not connected")
            _send(self.main, "avatarChanged", [int(team)])
            reply = self._await_main({"callbackAvatarChanged"})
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
            reply = self._await_main({"callBackSelectAvatarBag"})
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
            reply = self._await_main({"callBackEquipRootAvatar"})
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
            reply = self._await_main({"callbackLoginBattle"})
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
                reply = self._await_main({"callChannelList"}, limit=300)
            except LobbyError:
                # 极端情况下再补发一次请求
                _send(self.main, "getRoomChannel", [])
                reply = self._await_main({"callChannelList"}, limit=300)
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
            available = self._await_main({"onChannelAvaliable"})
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
        """Drop a dead channel while retaining enough state to restore the room."""
        trace_protocol_event(f"lobby channel_drop={reason}")
        if self.joined_room and self.current_room:
            self._room_reconnect_snapshot = {
                "channel_id": self.current_channel_id,
                "room_id": int(self.current_room.get("roomId") or 0),
                "password": getattr(self, "_room_password", ""),
                "room": dict(self.current_room),
                "users": list(self.room_users),
            }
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

    def _restore_room_after_channel_drop(self) -> bool:
        snapshot = self._room_reconnect_snapshot
        if not snapshot or not self.main or self.channel:
            return bool(self.channel)
        now = time.monotonic()
        if now < self._room_restore_retry_at:
            return False
        self._room_restore_retry_at = now + 2.0
        channel_id = int(snapshot.get("channel_id") or 0)
        room_id = int(snapshot.get("room_id") or 0)
        if channel_id <= 0 or room_id <= 0:
            return False
        try:
            self.ensure_channel(channel_id)
            if not self.channel:
                return False
            _send(self.channel, "joinRoom", [room_id, str(snapshot.get("password") or "")])
            joined = _await(self.channel, {
                "callBackJoinRoom", "callBackRoomNotExist", "callBackRoomFull",
                "callBackJoinRoomFail", "callBackEnterRoomPasswordFalse", "callBackRoomBlackUser",
            }, on_other=self._handle_channel_push)
            self._apply_join_reply(joined, fallback_room_id=room_id)
            if self.joined_room:
                self._room_reconnect_snapshot = None
                trace_protocol_event(f"lobby room_restored room_id={room_id}")
                return True
        except (OSError, LobbyError, ValueError) as exc:
            trace_protocol_event(f"lobby room_restore_error={type(exc).__name__}")
            self._drop_channel("room_restore_failed")
        return False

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
        # Prefer populated normal channels and avoid rapid_channels (106 疾速频道 restricts bags to 1-2)
        normal.sort(key=lambda c: (
            1 if int(c.get("id") or 0) in RAPID_BAG_LIMIT_CHANNELS else 0,
            -int(c.get("number") or 0),
            int(c.get("position") or 999),
        ))
        return int(normal[0]["id"])

    def list_channel_rooms(self, channel_id: int | None = None) -> list[dict[str, Any]]:
        """Enter channel and fetch full live room list via official roomList -> callBackShowRoomList."""
        with self.lock:
            if not self.channel and self._room_reconnect_snapshot and self._restore_room_after_channel_drop():
                return list(self.channel_rooms.values())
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
            reply = self._await_main({"onSearchRoomListAllChannel"})
            params = reply.get("parameters") or []
            return params[0] if params and isinstance(params[0], list) else []

    def _close_rpg2_chat(self) -> None:
        sock = getattr(self, "_rpg2_chat_sock", None)
        self._rpg2_chat_sock = None
        self._rpg2_chat_host_port = None
        if sock is not None:
            try:
                sock.close()
            except OSError:
                pass

    def rebind_rpg2_battle_chat(self, room_id: int = 0) -> bool:
        """Reconnect Rpg2ChatServer after battle disconnect/relink clears server-side room binding."""
        with self.lock:
            rid = int(room_id or getattr(self, "_rpg2_battle_room_id", 0) or 0)
            camp = int(getattr(self, "_rpg2_battle_camp", 1) or 1)
            self._close_rpg2_chat()
            return self._ensure_rpg2_chat_server(rid, camp=camp) if rid > 0 else False

    def _ensure_rpg2_chat_server(self, room_id: int, camp: int = 1, window_type: str = "roomBattle") -> bool:
        """Connect to official Rpg2ChatServer (assistant-base.4399ssjj.com) for room/battle chat."""
        with self.lock:
            if room_id > 0:
                self._rpg2_battle_room_id = int(room_id)
            if camp in (1, 2):
                self._rpg2_battle_camp = int(camp)
            if getattr(self, "_rpg2_chat_sock", None) is not None:
                return True
            if not getattr(self, "main", None) or not getattr(self, "token", ""):
                return False
            try:
                _send(self.main, "applyChatWindowId", [{
                    "$class": "bean.WindowParamBean",
                    "type": window_type,
                    "toGCid": None,
                }])
                rep = self._await_main({"callbackApplyChatWindowId"}, limit=40)
                params = rep.get("parameters") or []
                ep: dict[str, Any] | None = None
                if len(params) >= 3 and params[0] == 1 and isinstance(params[2], dict):
                    win_str = str(params[1] or "")
                    if "-" in win_str:
                        tail = win_str.split("-", 2)[1]
                        if tail.isdigit() and int(tail) > 0:
                            self._rpg2_battle_room_id = int(tail)
                    ep = params[2]
                elif getattr(self, "_rpg2_last_endpoint", None):
                    ep = self._rpg2_last_endpoint
                if not isinstance(ep, dict):
                    return False
                self._rpg2_last_endpoint = dict(ep)
                host = str(ep.get("domain") or ep.get("ip") or "").strip()
                port = int(ep.get("port") or 0)
                if not host or not (0 < port < 65536):
                    return False
                cs = socket.create_connection((host, port), timeout=5.0)
                cs.settimeout(5.0)
                _send(cs, "enterChatServer", [self.token])
                ec = _await(cs, {"callbackEnterChatServer"}, limit=20, on_other=self._handle_rpg2_chat_packet)
                if (ec.get("parameters") or [None])[0] != 1:
                    cs.close()
                    return False
                self._rpg2_chat_sock = cs
                self._rpg2_chat_host_port = (host, port)
                if self.joined_room:
                    for extra_wtype in ("roomBattleTeam", "roomBattle", "roomBattleCamp"):
                        if extra_wtype == window_type:
                            continue
                        try:
                            _send(self.main, "applyChatWindowId", [{
                                "$class": "bean.WindowParamBean",
                                "type": extra_wtype,
                                "toGCid": None,
                            }])
                            camp_rep = self._await_main({"callbackApplyChatWindowId"}, limit=24)
                            c_params = camp_rep.get("parameters") or []
                            c_win = str(c_params[1] or "") if len(c_params) > 1 else ""
                            parts = c_win.split("-")
                            if extra_wtype == "roomBattleCamp" and len(parts) >= 3 and parts[-1] in ("1", "2"):
                                self._rpg2_battle_camp = int(parts[-1])
                        except Exception:  # noqa: BLE001
                            pass
                self._poll_rpg2_chat_events()
                trace_protocol_event(f"battle_chat rpg2_connected room_id={self._rpg2_battle_room_id} camp={self._rpg2_battle_camp}")
                return True
            except Exception as exc:  # noqa: BLE001
                trace_protocol_event(f"battle_chat rpg2_connect_error={type(exc).__name__}")
                self._close_rpg2_chat()
                return False

    def _poll_rpg2_chat_events(self, max_packets: int = 24) -> None:
        with self.lock:
            cs = getattr(self, "_rpg2_chat_sock", None)
            if cs is None:
                return
            for _ in range(max_packets):
                try:
                    readable, _, _ = select.select([cs], [], [], 0.0)
                except (OSError, ValueError):
                    self._close_rpg2_chat()
                    break
                if not readable:
                    break
                try:
                    cs.settimeout(1.5)
                    pkt = decode_apc(read_packet(cs))
                except TimeoutError:
                    break
                except (OSError, ValueError):
                    self._close_rpg2_chat()
                    break
                finally:
                    if getattr(self, "_rpg2_chat_sock", None) is cs:
                        cs.settimeout(5.0)
                if isinstance(pkt, dict):
                    self._handle_rpg2_chat_packet(pkt)

    def _handle_rpg2_chat_packet(self, msg: dict[str, Any]) -> None:
        fn = msg.get("functionName")
        params = msg.get("parameters") or []
        if fn != "onSyncNewMessage" or not params or not isinstance(params[0], list):
            return
        rid = int(getattr(self, "_rpg2_battle_room_id", 0) or 0)
        if rid <= 0:
            room = getattr(self, "current_room", None) or {}
            rid = int(room.get("roomId") or 0)
        seen = getattr(self, "_rpg2_seen_ids", None)
        if seen is None:
            seen = set()
            self._rpg2_seen_ids = seen
        my_ids = self._my_char_ids()
        for item in params[0]:
            if not isinstance(item, dict):
                continue
            win_id = str(item.get("windowId") or "")
            wtype = win_id.split("-", 1)[0]
            if wtype not in ("roomBattle", "roomBattleCamp", "roomBattleTeam", "roomBattleObserver", "team", "friend"):
                continue
            if wtype.startswith("roomBattle") and rid > 0 and f"-{rid}" not in win_id:
                continue
            mid_raw = item.get("id")
            if isinstance(mid_raw, (int, float)) and int(mid_raw) > 0:
                mid_int = int(mid_raw)
                if mid_int in seen:
                    continue
                seen.add(mid_int)
                if len(seen) > 600:
                    seen.clear()
                    seen.add(mid_int)
            from_gcid = int(item.get("fromCid") or 0) if isinstance(item.get("fromCid"), (int, float)) else 0
            from_cid = (from_gcid % 100000000) if from_gcid >= 100000000 else from_gcid
            sender = str(item.get("fromName") or "玩家")
            content = str(item.get("content") or "")
            if not content:
                continue
            extra = item.get("extraData") if isinstance(item.get("extraData"), dict) else {}
            vip_lv = int(extra.get("VIP_LV") or 0) if isinstance(extra.get("VIP_LV"), (int, float)) else 0
            if wtype in ("roomBattle", "roomBattleTeam"):
                ctype = "battle_all"
            elif wtype == "roomBattleCamp":
                ctype = "battle_team"
            elif wtype == "roomBattleObserver":
                ctype = "battle_observer_all"
            elif wtype == "friend":
                ctype = "personal"
            else:
                ctype = "team"
            from xml.sax.saxutils import escape, quoteattr
            display_from = "我" if (from_gcid in my_ids or from_cid in my_ids) else sender
            xml_client = (
                f'<message from={quoteattr(display_from)} fromCid="{from_cid}" to="" '
                f'vipLv="{vip_lv}" type="{ctype}"><body>{escape(content)}</body></message>'
            )
            xml_hist = (
                f'<message from={quoteattr(sender)} fromCid="{from_cid}" to="" '
                f'vipLv="{vip_lv}" type="{ctype}"><body>{escape(content)}</body></message>'
            )
            bridge = getattr(self, "battle_bridge", None)
            if bridge is not None and hasattr(bridge, "relay_chat_to_client"):
                try:
                    bridge.relay_chat_to_client(xml_client)
                except Exception:  # noqa: BLE001
                    pass
            is_self_echo = (
                (from_gcid in my_ids or from_cid in my_ids)
                and self._last_self_chat is not None
                and self._last_self_chat.get("text") == content
                and time.time() - self._last_self_chat.get("ts", 0) < 15.0
            )
            if not is_self_echo:
                if not hasattr(self, "room_chat_messages"):
                    self.room_chat_messages = []
                self.room_chat_messages.append({
                    "type": "battle",
                    "source": "rpg2-chat",
                    "raw": xml_hist,
                    "time": time.time(),
                })
                del self.room_chat_messages[:-200]

    def send_rpg2_battle_chat(self, text: str, *, channel: str = "battle_all",
                              recipient: str = "", recipient_id: str = "") -> bool:
        """Send in-battle or post-leaveRoom chat directly through Rpg2ChatServer."""
        with self.lock:
            rid = int(getattr(self, "_rpg2_battle_room_id", 0) or 0)
            if rid <= 0:
                bridge = getattr(self, "battle_bridge", None)
                if bridge is not None and getattr(bridge, "cfg", None) is not None:
                    rid = int(getattr(bridge.cfg, "room_id", 0) or 0)
            if rid <= 0 and getattr(self, "current_room", None):
                rid = int(self.current_room.get("roomId") or 0)
            if rid <= 0:
                return False
            camp = int(getattr(self, "_rpg2_battle_camp", 0) or self.user_info.get("clientTeam") or 1)
            if camp not in (1, 2):
                camp = 1
            if not self._ensure_rpg2_chat_server(rid, camp):
                return False
            cs = getattr(self, "_rpg2_chat_sock", None)
            if cs is None:
                return False
            if channel == "battle_team":
                win_id = f"roomBattleCamp-{rid}-{camp}"
            elif channel == "battle_observer_all":
                win_id = f"roomBattleObserver-{rid}"
            elif channel == "current":
                win_id = f"roomBattleTeam-{rid}"
            elif channel == "team":
                lid = int(self.user_info.get("loginId") or 9)
                tid = int(self.user_info.get("teamId") or 0)
                if tid <= 0:
                    return False
                win_id = f"team-{lid}-{tid}"
            else:
                win_id = f"roomBattle-{rid}"
            try:
                if recipient:
                    _send(cs, "sendMessageWithExtra", [win_id, text, {"toName": recipient}])
                else:
                    _send(cs, "sendMessage", [win_id, text])
                self._poll_rpg2_chat_events()
                trace_protocol_event(f"battle_chat rpg2_sent win={win_id} len={len(text)}")
                return True
            except OSError:
                self._close_rpg2_chat()
                return False

    def submit_native_battle_chat(self, payload: bytes) -> None:
        """Handle the Unity input delivered to the lobby over Stage-1 or Stage-2 proxy."""
        rows = json.loads(payload)
        if not isinstance(rows, list) or len(rows) != 1 or not isinstance(rows[0], dict):
            raise ValueError("invalid Unity chat payload")
        entry = rows[0]
        text = entry.get("content")
        kind = entry.get("type")
        if not isinstance(text, str) or kind not in (
            "battle_all", "battle_team", "battle_observer_all", "team", "personal", "friend"
        ):
            raise ValueError("invalid Unity chat content or type")
        hook = getattr(self, "external_battle_chat_sender", None)
        if not self.joined_room and callable(hook) and kind in ("battle_all", "battle_team", "battle_observer_all"):
            if hook(text, kind):
                return
        self.send_room_chat(text, channel=kind, native=True, local_echo=False,
                            recipient=str(entry.get("to") or ""), recipient_id=str(entry.get("toCid") or ""))

    def send_room_chat(self, text: str, *, channel: str = "current", native: bool = False,
                       recipient: str = "", recipient_id: str = "",
                       local_echo: bool = True) -> dict[str, Any]:
        """Send official chat via createBattleMessage on the MAIN lobby connection.

        Official AS3: ServersLogic.sendChatMsg/sendBattleChatMsg (main ServersProtocol
        connection) -> callRemote("createMessage"/"createBattleMessage"). The channel
        socket carries only the pushes (LobbyProtocol/BaseChannelProtocol
        callBackAddMessage), not the send RPC.
        """
        with self.lock:
            if not self.main:
                raise LobbyError("尚未登录官方服务器")
            text = str(text or "").strip()
            if not text:
                raise ValueError("聊天内容不能为空")
            if len(text) > 120:
                raise ValueError("聊天内容不能超过120个字符")
            in_battle = getattr(self, "battle_bridge", None) is not None
            if not self.joined_room and not in_battle:
                raise LobbyError("当前不在房间或对局内，无法发送房间聊天")
            now = time.monotonic()
            self._chat_send_times = [t for t in getattr(self, "_chat_send_times", []) if now - t < 20.0]
            if len(self._chat_send_times) >= 5:
                raise LobbyError("发送过于频繁（官服限制 20 秒 5 条），请稍后再试")
            self._chat_send_times.append(now)
            username = str(self.user_info.get("playerName") or self.user_info.get("username") or "玩家")
            char_id = int(self.user_info.get("characterId") or self.user_id or 0)
            import urllib.parse
            body = json.dumps({"arr": [{"type": 3, "text": text}]}, ensure_ascii=False, separators=(",", ":"))
            encoded_name = urllib.parse.quote(username, safe="")
            encoded_body = urllib.parse.quote(body, safe="")
            attrs = {"from": encoded_name, "fromCid": str(char_id), "type": channel,
                     "to": urllib.parse.quote(recipient, safe="")}
            if recipient_id.isdecimal() and int(recipient_id) > 0:
                attrs["toCid"] = recipient_id
            message = ET.Element("message", attrs)
            ET.SubElement(message, "body").text = encoded_body
            xml = ET.tostring(message, encoding="unicode")
            # 官方 AS3 (SendClassicChatMsgCommand / SendBattleChatMessageCommand):
            # 大厅房间内等待聊天 (current) 及战队/私聊 (team/personal/friend) 走 createMessage；
            # 局内对战聊天 (battle_all / battle_team / battle_observer_all) 走 createBattleMessage。
            if channel in ("current", "team", "personal", "friend"):
                rpc = "createMessage"
            else:
                rpc = "createBattleMessage"
            sent_rpg2 = False
            if channel in ("battle_all", "battle_team", "battle_observer_all", "current", "team") and (
                getattr(self, "_rpg2_chat_sock", None) is not None
                or (not self.joined_room and in_battle)
            ):
                sent_rpg2 = self.send_rpg2_battle_chat(
                    text, channel=channel, recipient=recipient, recipient_id=recipient_id
                )
                if sent_rpg2:
                    rpc = "rpg2:sendMessage"
            if self.joined_room or not sent_rpg2:
                _send(self.main, rpc if self.joined_room else ("createMessage" if channel in ("current", "team", "personal", "friend") else "createBattleMessage"), [xml])
            if sent_rpg2 and not self.joined_room and local_echo:
                # 退房后的纯直连形态：若独立聊天服未回推自身消息，保证本地战斗端左栏与网页历史立即回显。
                bridge = getattr(self, "battle_bridge", None)
                if bridge is not None and hasattr(bridge, "relay_chat_to_client"):
                    try:
                        bridge.relay_chat_to_client(xml)
                    except Exception:  # noqa: BLE001
                        pass
                if not hasattr(self, "room_chat_messages"):
                    self.room_chat_messages = []
                self.room_chat_messages.append({"type": "self", "source": "rpg2-chat", "raw": xml, "time": time.time()})
                del self.room_chat_messages[:-200]
                self._last_self_chat = {"text": text, "ts": time.time()}
            if native:
                trace_protocol_event(f"battle_chat lobby_sent rpc={rpc} type={channel} len={len(text)}")
                return {"ok": True}
            if local_echo:
                # 立即上屏自己这条；若服务端也回推给自己的 callBackAddMessage / onSyncNewMessage，
                # 推送处理器会按 _last_self_chat 去重，不会显示两条。
                if not hasattr(self, "room_chat_messages"):
                    self.room_chat_messages = []
                self.room_chat_messages.append({"type": "self", "raw": xml, "time": time.time()})
                del self.room_chat_messages[:-200]
                self._last_self_chat = {"text": text, "ts": time.time()}
            return {"ok": True}

    @staticmethod
    def _decode_chat_xml(raw: str) -> dict[str, Any] | None:
        """Decode official chat XML.

        大厅房间聊天：from=encodeURI(name)、body=encodeURI(JSON arr)。
        对局战斗聊天（mid 199 packetBattleChatMessage）：XML 属性 + body 纯文本。
        """
        try:
            import urllib.parse
            root = ET.fromstring(raw)
        except ET.ParseError:
            return None
        sender = urllib.parse.unquote(root.attrib.get("from", "玩家"))
        body = root.findtext("body") or ""
        try:
            decoded_body = urllib.parse.unquote(body)
            parsed = json.loads(decoded_body)
            if isinstance(parsed, dict) and isinstance(parsed.get("arr"), list):
                text = "".join(str(part.get("text") or "") for part in parsed["arr"] if isinstance(part, dict))
            else:
                text = body
        except ValueError:
            text = body
        try:
            cid = int(root.attrib.get("fromCid") or 0)
        except (TypeError, ValueError):
            cid = 0
        return {
            "sender": sender,
            "text": text or raw,
            "chatType": str(root.attrib.get("type") or ""),
            "fromCid": cid,
        }

    def get_room_chat(self, limit: int = 50) -> list[dict[str, Any]]:
        with self.lock:
            rows = self.room_chat_messages[-max(1, min(int(limit), 200)):]
            output: list[dict[str, Any]] = []
            for row in rows:
                item = dict(row)
                item.setdefault("source", "lobby")
                raw = str(item.pop("raw", ""))
                decoded = self._decode_chat_xml(raw) if raw else None
                if decoded:
                    item.update(decoded)
                else:
                    item["sender"] = "系统"
                    if item.get("type") == "notify":
                        item["text"] = "房间聊天发送失败" if item.get("code") == -25 else str(raw or item.get("code") or "系统消息")
                    else:
                        item["text"] = raw
                output.append(item)
            return output

    def maintain_channel(self) -> bool:
        """Restore a previously joined room after a transient channel disconnect."""
        with self.lock:
            if self.channel:
                return True
            return self._restore_room_after_channel_drop()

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
            if self.joined_room:
                self._room_password = str(password or "")
                self._room_reconnect_snapshot = None
                if hasattr(self, "room_chat_messages"):
                    self.room_chat_messages.clear()
                self._close_rpg2_chat()
                cur_rid = int((self.current_room or {}).get("roomId") or room_id)
                self._ensure_rpg2_chat_server(cur_rid, window_type="roomBattleTeam")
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
            if getattr(self, "joined_room", False):
                self._room_password = str(password or "")
                self._room_reconnect_snapshot = None
                if hasattr(self, "room_chat_messages"):
                    self.room_chat_messages.clear()
                self._close_rpg2_chat()
                cur_rid = int((getattr(self, "current_room", None) or {}).get("roomId") or 0)
                if cur_rid > 0:
                    self._ensure_rpg2_chat_server(cur_rid, window_type="roomBattleTeam")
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

    def _ensure_channel_for_request(self) -> bool:
        if self.channel:
            return True
        return self._restore_room_after_channel_drop()

    def request_rejoin_ticket(self, timeout: float = 4.0, rpc_name: str = "startGame",
                              params: list[Any] | None = None) -> dict[str, Any] | None:
        """对局进行中再要一张战斗票 —— 就是大厅里「进战斗」按钮做的事。

        官方 AS3：`LobbyLogic.reStartGame()` = `callRemote("startGame")`，
        服务端回 `callBackStartGame(...)`，里面带着新的 serverIp/port/timestamp/sign。
        房间不用动，人在房间里，反复走这条路就能反复重进同一场对局。
        """
        with self.lock:
            if not self._ensure_channel_for_request():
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
            self._room_password = ""
            self._room_reconnect_snapshot = None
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
            # 发 startGame 前先刷新一次 loginBattle(username, 1)，显式锁定 Unity 客户端标记（避免回退 Flash 1-2 背包限制）
            try:
                self.drain_main_pushes()
                tok = self.request_battle_token(battle_flag=1)
                if tok:
                    self._cached_micro_json = tok
            except Exception:  # noqa: BLE001
                pass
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
            if not self.channel and self._room_reconnect_snapshot:
                self._restore_room_after_channel_drop()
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

        if fn in ("callBackAddMessage", "callBackAddBattleMessage") and params:
            raw = str(params[0] or "")
            # 官方链路：战斗服把房间聊天广播到大厅连接，官方 Flash 客户端
            # （ServersLogic.callBackAddBattleMessage）再转成 mid 199 给战斗端渲染。
            # 这里做同样转发：大厅收到 XML → 战斗代理 → mid 199 packetBattleChatMessage。
            bridge = getattr(self, "battle_bridge", None)
            if bridge is not None and hasattr(bridge, "relay_chat_to_client"):
                try:
                    result = bridge.relay_chat_to_client(raw)
                    trace_protocol_event(f"battle_chat lobby_push rpc={fn} forwarded={bool(result.get('ok'))}")
                except Exception as exc:  # noqa: BLE001
                    trace_protocol_event(f"battle_chat lobby_push_error={type(exc).__name__}")
            info = self._decode_chat_xml(raw)
            is_self_echo = (
                info is not None
                and info.get("fromCid") in my_ids
                and self._last_self_chat is not None
                and self._last_self_chat.get("text") == info.get("text")
                and time.time() - self._last_self_chat.get("ts", 0) < 15.0
            )
            if not is_self_echo:
                self.room_chat_messages.append({
                    "type": "battle" if fn == "callBackAddBattleMessage" else "chat",
                    "raw": raw,
                    "time": time.time(),
                })
                del self.room_chat_messages[:-200]
        elif fn == "callbackNotifyChatMessage" and params:
            if isinstance(params[0], (int, float)):
                trace_protocol_event(f"battle_chat lobby_notify code={params[0]}")
            self.room_chat_messages.append({"type": "notify", "code": params[0], "raw": str(params[1] if len(params) > 1 else ""), "time": time.time()})
            del self.room_chat_messages[:-200]
        elif fn == "callBackStartGame" and len(params) >= 6:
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
            if cid in my_ids:
                self.in_game_server = in_game
        elif fn == "callBackRefreshReadyUsersStatusStartGame" and params and isinstance(params[0], list):
            cids = {int(x) for x in params[0] if isinstance(x, (int, float))}
            for u in self.room_users:
                if u["characterId"] in cids:
                    u["ready"] = True
                    u["inGame"] = True
            if cids & my_ids:
                self.in_game_server = True
        elif fn == "callBackRefreshUserEndGame" and params and isinstance(params[0], list):
            cids = {int(x) for x in params[0] if isinstance(x, (int, float))}
            for u in self.room_users:
                if u["characterId"] in cids:
                    u["ready"] = False
                    u["inGame"] = False
            if cids & my_ids:
                self.in_game_server = False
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

    def _auto_leave_room_enabled(self) -> bool:
        """进图自动退房开关（默认开启以释放房间位置；设 SSJJ_AUTO_LEAVE_ROOM=0 或写 no_auto_leave_room.txt 可关闭）。"""
        raw = str(os.environ.get("SSJJ_AUTO_LEAVE_ROOM") or "").strip().lower()
        if raw in ("0", "false", "no", "off"):
            return False
        if raw in ("1", "true", "yes", "on"):
            return True
        try:
            root = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local")
            if (root / "ssjj-toolbox" / "no_auto_leave_room.txt").exists():
                return False
        except OSError:
            pass
        return True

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
        if dry_run:
            res = launch_unity_battle(cfg, dry_run=True)
            res["pre_handshake_ok"] = True
            res["pre_handshake_msg"] = "dry_run"
            return res

        self.drain_main_pushes()
        micro_json = getattr(self, "_cached_micro_json", "") or ""
        self._cached_micro_json = ""
        if not micro_json:
            try:
                micro_json = self.request_battle_token(battle_flag=1)
                trace_protocol_event(f"lobby battle_token_present={bool(micro_json)}")
            except Exception as exc:
                trace_protocol_event(f"lobby battle_token_error={type(exc).__name__}")
                return {"ok": False, "error": "官服战斗令牌获取失败，已取消启动",
                        "pre_handshake_ok": False}
        else:
            trace_protocol_event("lobby battle_token_reused_pre_start=True")
        if not micro_json:
            return {"ok": False, "error": "官服未下发战斗令牌，已取消启动",
                    "pre_handshake_ok": False}

        if getattr(self, "battle_bridge", None) is not None:
            try:
                self.battle_bridge.close()
            except Exception:  # noqa: BLE001
                pass
            self.battle_bridge = None
        # 单战斗端保证：拉新战斗端前先关掉上一局进程，
        # 否则新旧两个战斗端同账号同时在线（服务端互踢 + 双窗口）。
        prev_pid = getattr(self, "_last_battle_pid", None)
        if prev_pid and _pid_alive(int(prev_pid)):
            try:
                subprocess.run(["taskkill", "/PID", str(prev_pid), "/F"],
                               capture_output=True, timeout=5)
                trace_protocol_event(f"battle previous_killed pid={prev_pid}")
            except (OSError, subprocess.SubprocessError):
                pass
            deadline = time.time() + 3.0
            while _pid_alive(int(prev_pid)) and time.time() < deadline:
                time.sleep(0.1)
        if self.battle_pre_sock:
            if self._battle_pre_stop:
                self._battle_pre_stop.set()
            try:
                self.battle_pre_sock.close()
            except OSError:
                pass
            self.battle_pre_sock = None

        from .seamless_proxy import SeamlessBattleBridge, build_room_info_dict

        cached_room = getattr(self, "channel_rooms", {}).get(cfg.room_id) or {}
        room = getattr(self, "current_room", None) or cached_room
        init_race = int(room.get("raceType") or cached_room.get("raceType") or 0)
        rinfo = build_room_info_dict(self, cfg.room_id)

        # 在进局退房前先绑定官服 Rpg2ChatServer 房间战斗频道 (roomBattle-<roomId> / roomBattleCamp-<roomId>-<team>)，
        # 确保 leaveRoom 释放大厅房间座位后，局内全员/队伍聊天仍可双向原生收发并渲染到 Unity 左侧聊天栏。
        uinfo = getattr(self, "user_info", None) or {}
        my_camp = int(uinfo.get("clientTeam") or 1)
        for u in getattr(self, "room_users", []) or []:
            if u.get("isSelf") and u.get("team") in (1, 2):
                my_camp = int(u["team"])
                break
        self._close_rpg2_chat()
        self._ensure_rpg2_chat_server(cfg.room_id, camp=my_camp)

        bridge = SeamlessBattleBridge(
            self,
            cfg,
            initial_race_type=init_race,
            room_info=rinfo,
            auto_leave_room=self._auto_leave_room_enabled(),
            proactive_bomb_reconnect=True,
        )
        res = bridge.start_unity_session(initial_micro_json=micro_json)
        if res.get("ok"):
            self.battle_bridge = bridge
            self._last_battle_pid = res.get("pid")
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
