"""Local 1:1 SSJJ Flash-Style Lobby UI HTTP server backed by live official LobbySession."""

from __future__ import annotations

import argparse
import ctypes
import hashlib
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import mimetypes
import os
from pathlib import Path
import shutil
import subprocess
import sys
import threading
import time
from typing import Any
from urllib.error import HTTPError
from urllib.parse import parse_qs, unquote, urlparse
from urllib.request import Request, urlopen
import webbrowser

from .amf3 import decode_apc
from .battle_bridge import find_unity_battle_exe, trace_protocol_event
from .catalog import OfficialCatalog, RACE_MODE_TABS
from .lobby_probe import CAPTURES
from .login_probe import quick_login
from .seamless_proxy import clear_chat_mirror
from .session import LobbyError, LobbySession, fetch_lobby_page


WEB_DIR = Path(__file__).parent / "web"


def _acquire_account_instance(username: str) -> int | None:
    """Keep one live local lobby session per account on this Windows desktop."""
    if os.name != "nt" or not username:
        return None
    digest = hashlib.sha256(username.strip().lower().encode("utf-8")).hexdigest()[:24]
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    create = kernel.CreateMutexW
    create.argtypes = (ctypes.c_void_p, ctypes.c_int, ctypes.c_wchar_p)
    create.restype = ctypes.c_void_p
    handle = create(None, 0, f"Local\\SSJJLocalClient-{digest}")
    if not handle:
        raise OSError(ctypes.get_last_error(), "无法创建本地客户端实例锁")
    if ctypes.get_last_error() == 183:  # ERROR_ALREADY_EXISTS
        kernel.CloseHandle(ctypes.c_void_p(handle))
        raise LobbyError("此账号的本地客户端已经在运行，请关闭旧窗口后重试")
    return handle


def _release_account_instance(handle: int | None) -> None:
    if handle is not None:
        ctypes.WinDLL("kernel32", use_last_error=True).CloseHandle(ctypes.c_void_p(handle))


class ClientState:
    """Thread-safe controller bridging HTTP UI requests to the live LobbySession."""

    def __init__(self, replay_capture: bool = False) -> None:
        self.lock = threading.RLock()
        self._login_lock = threading.RLock()
        self._account_handle: int | None = None
        self._account_username = ""
        self.catalog = OfficialCatalog()
        self.session: LobbySession | None = None
        self.replay_mode = replay_capture
        self.replay_user_info: dict[str, Any] = {}
        self.server_name: str = ""
        self.sid: int = 5
        self.status_message: str = "请登录 4399 账号进入本地客户端"
        self.last_error: str = ""
        self.last_battle_launch: dict[str, Any] | None = None
        self._launched_ticket_keys: set[str] = set()
        self._stop_event = threading.Event()
        from .observer_follower import ObserverFollower
        self.follower = ObserverFollower()
        obs_saved = quick_login.load_observer_profile() or {}
        self.remote_relay_url: str = os.environ.get("SSJJ_REMOTE_RELAY_URL", "").strip() or str(obs_saved.get("remoteUrl") or "").strip()
        self.remote_relay_token: str = os.environ.get("SSJJ_REMOTE_RELAY_TOKEN", "").strip() or str(obs_saved.get("remoteToken") or "").strip()
        self.remote_relay_inject: bool = True
        self.remote_relay_room_id: str | None = None
        self.remote_relay_room_name: str = ""
        self.remote_relay_in_battle: bool = False
        self.remote_relay_messages: list[dict[str, Any]] = []
        self.remote_relay_error: str = ""
        self._remote_seen_keys: set[str] = set()
        self._crack_lock = threading.RLock()
        self._crack_stop: threading.Event | None = None
        self._crack_status: dict[str, Any] = {"running": False, "ok": False, "tried": 0, "message": "", "password": ""}
        self._bg_thread = threading.Thread(target=self._background_loop, daemon=True)
        self._bg_thread.start()
        self._configure_observer_from_env()

        if replay_capture:
            self._load_capture_replay()

    def _configure_observer_from_env(self) -> None:
        username = os.environ.get("SSJJ_OBSERVER_USERNAME", "").strip()
        password = os.environ.get("SSJJ_OBSERVER_PASSWORD", "")
        accounts_raw = os.environ.get("SSJJ_OBSERVER_ACCOUNTS", "").strip()
        accounts: list[dict[str, str]] = []
        if accounts_raw:
            try:
                parsed = json.loads(accounts_raw)
                if isinstance(parsed, list):
                    accounts = [a for a in parsed if isinstance(a, dict)]
            except ValueError:
                accounts = []
        if (not username or not password) and accounts:
            username = str(accounts[0].get("username") or "").strip()
            password = str(accounts[0].get("password") or "")
        if not username or not password:
            return
        self.follower.configure(
            username,
            password,
            int(os.environ.get("SSJJ_OBSERVER_SID") or self.sid),
            self.server_name,
            chat_to_game=os.environ.get("SSJJ_OBSERVER_CHAT_TO_GAME") == "1",
            accounts=accounts,
        )
        try:
            self.follower.start()
        except Exception as exc:  # noqa: BLE001
            self.last_error = f"小号跟随启动失败: {exc}"
            trace_protocol_event(f"observer env_start_error={type(exc).__name__}")

    def _load_capture_replay(self) -> None:
        boot_path = CAPTURES / "user_bootstrap.bin"
        if boot_path.is_file():
            try:
                apc = decode_apc(boot_path.read_bytes())
                params = apc.get("parameters") or []
                if params and isinstance(params[0], dict):
                    self.replay_user_info = params[0]
                    self.server_name = "离线回放"
                    self.status_message = "已载入本机抓包快照（离线预览模式）"
            except Exception as exc:
                self.last_error = f"载入本地抓包失败: {exc}"

    def _background_loop(self, _once: bool = False) -> None:
        while not self._stop_event.is_set():
            if _once:
                self._stop_event.set()
            else:
                time.sleep(0.6)
            if not _once and getattr(self, "remote_relay_url", ""):
                try:
                    self._poll_remote_relay_once()
                except Exception:  # noqa: BLE001
                    pass
            sess = self.session
            if not sess or not sess.main:
                continue
            try:
                sess.send_heartbeat()
                if sess.channel:
                    sess.poll_channel_events(timeout=0.04)
                else:
                    sess.maintain_channel()
                self.follower.sync_from_main(sess)
                with sess.lock:
                    ticket = sess.pending_battle_ticket
                    sess.pending_battle_ticket = None
                if ticket:
                    self._trigger_battle_launch(sess, ticket)
            except Exception as exc:
                trace_protocol_event(f"lobby background_error={type(exc).__name__}")

    def _default_relay_token(self) -> str:
        if self.remote_relay_token:
            return self.remote_relay_token
        sess = self.session
        if sess and sess.user_info:
            pname = str(sess.user_info.get("playerName") or "").strip()
            cid = int(sess.user_info.get("characterId") or 0)
            if pname and cid > 0:
                return f"{pname}({cid})"
            if pname:
                return pname
        return "队友"

    def configure_remote_relay(self, url: str, token: str = "", inject_to_game: bool = True) -> dict[str, Any]:
        url = str(url or "").strip().rstrip("/")
        if url and not url.startswith(("http://", "https://")):
            url = "http://" + url
        with self.lock:
            changed = url != self.remote_relay_url
            self.remote_relay_url = url
            self.remote_relay_token = str(token or "").strip()
            self.remote_relay_inject = bool(inject_to_game)
            if changed or not url:
                self.remote_relay_room_id = None
                self.remote_relay_room_name = ""
                self.remote_relay_in_battle = False
                self.remote_relay_messages = []
                self.remote_relay_error = ""
                self._remote_seen_keys.clear()
        try:
            prof = quick_login.load_observer_profile() or {}
            quick_login.save_observer_profile(
                prof.get("username") or "",
                prof.get("password") or "",
                prof.get("server") or "联通二区",
                chat_to_game=bool(prof.get("chatToGame", False)),
                relay_port=int(prof.get("relayPort") or 8765),
                members=prof.get("members") or {},
                accounts=prof.get("accounts") or [],
                remote_url=self.remote_relay_url,
                remote_token=self.remote_relay_token,
            )
        except Exception:  # noqa: BLE001
            pass
        if url:
            self._poll_remote_relay_once()
        return self.remote_relay_status()

    def remote_relay_status(self) -> dict[str, Any]:
        with self.lock:
            return {
                "url": self.remote_relay_url,
                "token": self.remote_relay_token,
                "effectiveToken": self._default_relay_token(),
                "injectToGame": self.remote_relay_inject,
                "roomId": self.remote_relay_room_id,
                "roomName": self.remote_relay_room_name,
                "inBattle": self.remote_relay_in_battle,
                "messages": list(self.remote_relay_messages[-80:]),
                "error": self.remote_relay_error,
            }

    def _poll_remote_relay_once(self) -> None:
        url = self.remote_relay_url
        if not url:
            return
        token = self._default_relay_token()
        endpoint = url if url.endswith("/chat") else f"{url}/chat"
        headers = {"Accept": "application/json"}
        if token:
            headers["Authorization"] = "Bearer " + urllib.parse.quote(token, safe="()")
        try:
            with urlopen(Request(endpoint, headers=headers), timeout=3.5) as resp:
                snap = json.loads(resp.read().decode("utf-8"))
        except HTTPError as exc:
            self.remote_relay_error = "口令未在服务端登记 (401)" if exc.code == 401 else f"HTTP {exc.code}"
            return
        except Exception as exc:  # noqa: BLE001
            self.remote_relay_error = f"连接中继失败: {type(exc).__name__}"
            return
        new_room = snap.get("roomId")
        msgs = snap.get("messages") if isinstance(snap.get("messages"), list) else []
        to_inject: list[dict[str, Any]] = []
        with self.lock:
            if new_room != self.remote_relay_room_id:
                self._remote_seen_keys.clear()
            self.remote_relay_room_id = new_room
            self.remote_relay_room_name = str(snap.get("roomName") or "")
            self.remote_relay_in_battle = bool(snap.get("inBattle"))
            self.remote_relay_messages = msgs
            self.remote_relay_error = ""
            for m in msgs:
                if not isinstance(m, dict):
                    continue
                mkey = f"{m.get('time')}|{m.get('display')}"
                if mkey not in self._remote_seen_keys:
                    self._remote_seen_keys.add(mkey)
                    if self.remote_relay_inject:
                        to_inject.append(m)
        sess = self.session
        bridge = getattr(sess, "battle_bridge", None) if sess else None
        if bridge is not None and hasattr(bridge, "relay_chat_to_client") and to_inject:
            from xml.sax.saxutils import escape, quoteattr
            for m in to_inject:
                disp = str(m.get("display") or "")
                who, sep, body_txt = disp.partition("：")
                if not sep:
                    who = str(m.get("sender") or "玩家")
                    body_txt = disp or str(m.get("text") or "")
                cid = str(m.get("gameId") or "0")
                ctype = str(m.get("channel") or "battle_all")
                xml = (
                    f'<message from={quoteattr(who)} fromCid="{escape(cid)}" to="" '
                    f'type="{escape(ctype)}"><body>{escape(body_txt)}</body></message>'
                )
                try:
                    bridge.relay_chat_to_client(xml)
                except Exception:  # noqa: BLE001
                    pass

    def send_remote_relay_chat(self, text: str, channel: str = "") -> dict[str, Any]:
        url = self.remote_relay_url
        if not url:
            raise LobbyError("尚未连接 FRP 远程聊天中继地址")
        text = str(text or "").strip()
        if not text:
            raise ValueError("聊天内容不能为空")
        if not self.remote_relay_room_id:
            self._poll_remote_relay_once()
        room_id = self.remote_relay_room_id
        if not room_id:
            raise LobbyError("观战中继小号当前尚未进入任何房间")
        token = self._default_relay_token()
        endpoint = url if url.endswith("/chat") else f"{url}/chat"
        eff_channel = channel or ("battle_all" if self.remote_relay_in_battle else "current")
        payload: dict[str, Any] = {"roomId": room_id, "text": text, "channel": eff_channel}
        sess = self.session
        if sess and sess.user_info and sess.user_info.get("characterId"):
            payload["callerGameId"] = str(int(sess.user_info["characterId"]))
        headers = {"Content-Type": "application/json; charset=utf-8"}
        if token:
            headers["Authorization"] = "Bearer " + urllib.parse.quote(token, safe="()")
        req = Request(endpoint, data=json.dumps(payload, ensure_ascii=False).encode("utf-8"), headers=headers)
        try:
            with urlopen(req, timeout=5.0) as resp:
                res = json.loads(resp.read().decode("utf-8"))
        except HTTPError as exc:
            try:
                err_body = json.loads(exc.read().decode("utf-8"))
                raise LobbyError(str(err_body.get("error") or f"中继返回 HTTP {exc.code}")) from exc
            except ValueError:
                raise LobbyError(f"中继返回 HTTP {exc.code}") from exc
        self._poll_remote_relay_once()
        return {"ok": True, "result": res}

    def _trigger_battle_launch(self, sess: LobbySession, ticket: dict[str, Any]) -> dict[str, Any]:
        tkey = f"{ticket.get('roomId')}:{ticket.get('timestamp')}:{ticket.get('serverPort')}"
        with self._login_lock:
            with self.lock:
                if self.session is not sess:
                    return {"ok": False, "error": "大厅会话已切换，已取消旧战斗票据"}
                if tkey in self._launched_ticket_keys:
                    return self.last_battle_launch or {"ok": True, "dedup": True}
                self._launched_ticket_keys.add(tkey)
            res = sess.launch_battle_from_ticket(ticket, dry_run=False)
            with self.lock:
                self.last_battle_launch = {**res, "time": time.time()}
                if res.get("ok"):
                    self.status_message = (
                        f"已拉起官方战斗端 ({res.get('server')})，PID={res.get('pid')} · 无感重连/房内聊天已就绪"
                    )
                else:
                    self.last_error = str(res.get("error") or "拉起战斗端失败")
            return res

    def close(self) -> None:
        self._stop_event.set()
        self.follower.stop_follower()
        self.logout()

    def logout(self) -> None:
        """Release both the official session and its per-account instance lock."""
        with self._login_lock:
            with self.lock:
                if self.session:
                    self.session.close()
                    self.session = None
                _release_account_instance(self._account_handle)
                self._account_handle = None
                self._account_username = ""
                self._launched_ticket_keys.clear()
                self.last_battle_launch = None
                self.replay_mode = False
                self.status_message = "已退出登录"

    def login(
        self,
        username: str,
        password: str,
        sid: int,
        server_name: str = "",
        captcha_code: str = "",
        captcha_session: str = "",
    ) -> dict[str, Any]:
        with self._login_lock:
            return self._login_serialized(
                username, password, sid, server_name,
                captcha_code=captcha_code, captcha_session=captcha_session,
            )

    def _login_serialized(self, username: str, password: str, sid: int,
                          server_name: str, captcha_code: str = "",
                          captcha_session: str = "") -> dict[str, Any]:
        username = username.strip()
        if not username or not password:
            raise LobbyError("请输入 4399 账号和密码")
        if not server_name:
            server_name = next((n for n, s in quick_login.SERVERS if s == sid), f"区服 {sid}")
        account_key = username.casefold()
        handle = (self._account_handle if account_key == self._account_username
                  else _acquire_account_instance(username))
        with self.lock:
            if self.session:
                self.session.close()
                self.session = None
            if handle is not self._account_handle:
                _release_account_instance(self._account_handle)
            self._account_handle = handle
            self._account_username = account_key
            self._launched_ticket_keys.clear()
            self.last_battle_launch = None
            self.last_error = ""
            self.status_message = f"正在登录 4399 ({server_name})…"

        try:
            if captcha_code or captcha_session:
                page = fetch_lobby_page(
                    username, password, sid,
                    captcha_code=captcha_code, captcha_session=captcha_session,
                )
            else:
                page = fetch_lobby_page(username, password, sid)
            sess = LobbySession(page, server_name=server_name)
            sess.connect()
            try:
                sess.get_channels()
            except Exception:
                pass
        except Exception:
            with self.lock:
                _release_account_instance(self._account_handle)
                self._account_handle = None
                self._account_username = ""
                self.status_message = "官服登录失败"
            raise

        def _relay_from_unity(text_msg: str, _kind: str) -> bool:
            if self.remote_relay_url and self.remote_relay_room_id:
                try:
                    self.send_remote_relay_chat(text_msg, "battle_all")
                    return True
                except Exception:  # noqa: BLE001
                    pass
            obs_sess = self.follower.session
            if obs_sess is not None and obs_sess.joined_room:
                pname = str(sess.user_info.get("playerName") or "玩家")
                cid_int = int(sess.user_info.get("characterId") or 0)
                label = f"{pname}({cid_int})" if cid_int > 0 else pname
                obs_line = f"{label}说：{text_msg.strip()}"[:120]
                try:
                    from .room_chat_relay import echo_relayed_chat_to_host
                    obs_sess.send_room_chat(obs_line, channel="battle_all", native=True, local_echo=False)
                    echo_relayed_chat_to_host(obs_sess, obs_line)
                    return True
                except Exception:  # noqa: BLE001
                    pass
            return False

        sess.external_battle_chat_sender = _relay_from_unity

        with self.lock:
            self.session = sess
            self.replay_mode = False
            self.sid = sid
            self.server_name = server_name
            self.status_message = f"已连接官服 · {server_name}"
            self.last_error = ""
        return self.get_bootstrap_payload()

    def login_from_saved_profile(self, sid_override: int | None = None) -> dict[str, Any]:
        prof = quick_login.load_profile() or {}
        username = str(prof.get("username") or "").strip()
        password = str(prof.get("password") or "")
        server_name = str(prof.get("server") or "联通二区")
        sid = sid_override if sid_override else next(
            (s for n, s in quick_login.SERVERS if n == server_name), 5
        )
        if not username or not password:
            raise LobbyError("工具箱尚未保存账号密码，请先在首页填写并勾选「记住密码」")
        return self.login(username, password, sid, server_name=server_name)

    def get_bootstrap_payload(self) -> dict[str, Any]:
        with self.lock:
            servers = [{"name": n, "sid": s} for n, s in quick_login.SERVERS]
            battle_exe = find_unity_battle_exe(server_id=self.sid)
            saved = quick_login.load_profile() or {}
            base: dict[str, Any] = {
                "connected": bool(self.session and self.session.main),
                "replayMode": self.replay_mode,
                "serverName": self.server_name,
                "sid": self.sid,
                "statusMessage": self.status_message,
                "lastError": self.last_error,
                "servers": servers,
                "savedUsername": str(saved.get("username") or ""),
                "savedServer": str(saved.get("server") or "联通二区"),
                "raceTypes": RACE_MODE_TABS,
                "uiAssets": self.catalog.ui_assets(),
                "battleExeFound": bool(battle_exe),
                "battleExePath": str(battle_exe) if battle_exe else "",
                "lastBattleLaunch": self.last_battle_launch,
                "popularMaps": [
                    self.catalog.lookup_map(mid)
                    for mid in (12, 1, 13, 14, 18, 24, 3, 5, 9, 29)
                ],
            }
            if self.session and self.session.main:
                hydrated = self.catalog.hydrate_user_state(self.session.user_info, self.server_name)
                base.update(hydrated)
                ch_rows = list(self.session.channels.values())
                ch_rows.sort(key=lambda c: int(c.get("position") or 999))
                base["channels"] = [
                    {
                        "id": int(ch.get("id") or 0),
                        "name": str(ch.get("name") or f"频道 {ch.get('id')}"),
                        "online": int(ch.get("number") or 0),
                        "maxClient": int(ch.get("maxClient") or 500),
                        "minLv": int(ch.get("limitMinLV") or 0),
                        "maxLv": int(ch.get("limitMaxLV") or 200),
                        "roomType": int(ch.get("allowedRoomTypeId") or 1),
                    }
                    for ch in ch_rows
                    if int(ch.get("allowedRoomTypeId") or 1) == 1
                ]
                base["currentChannelId"] = self.session.current_channel_id
                base["roomState"] = self._room_state_dict(self.session)
            elif self.replay_mode and self.replay_user_info:
                hydrated = self.catalog.hydrate_user_state(self.replay_user_info, self.server_name)
                base.update(hydrated)
                base["channels"] = []
                base["currentChannelId"] = None
                base["roomState"] = {"inRoom": False, "room": None, "users": []}
            else:
                base["profile"] = None
                base["warehouse"] = []
                base["bags"] = []
                base["characters"] = []
                base["channels"] = []
                base["currentChannelId"] = None
                base["roomState"] = {"inRoom": False, "room": None, "users": []}
            return base

    def _room_state_dict(self, sess: LobbySession) -> dict[str, Any]:
        if not sess.joined_room or not sess.current_room:
            return {
                "inRoom": False,
                "channelId": sess.current_channel_id,
                "room": None,
                "users": [],
                "error": sess.last_room_error,
            }
        formatted_room = self.catalog.format_room_row(sess.current_room)
        # Recompute exact battle / observer counts from live room_users when available
        combat_users = [u for u in sess.room_users if not u.get("observerFlag")]
        obs_users = [u for u in sess.room_users if u.get("observerFlag")]
        if sess.room_users:
            formatted_room["battleNumber"] = len(combat_users)
            formatted_room["observerNumber"] = len(obs_users)
            formatted_room["accessNumber"] = len(sess.room_users)
        ch_name = ""
        if sess.current_channel_id and sess.current_channel_id in sess.channels:
            ch_name = str(sess.channels[sess.current_channel_id].get("name") or "")
        return {
            "inRoom": True,
            "channelId": sess.current_channel_id,
            "channelName": ch_name,
            "room": formatted_room,
            "users": sess.room_users,
            "chatMessages": sess.get_room_chat(),
            "error": sess.last_room_error,
            "lastBattleLaunch": self.last_battle_launch,
        }

    def fetch_rooms(
        self,
        race_type: int = 0,
        sub_race_type: int = 0,
        map_id: int = 0,
        channel_id: int = 0,
    ) -> dict[str, Any]:
        sess = self.session
        if not sess or not sess.main:
            raise LobbyError("尚未登录官方服务器")
        if race_type <= 0:
            raw_rooms = sess.list_channel_rooms(channel_id or None)
        else:
            raw_rooms = sess.search_rooms(race_type, sub_race_type, map_id)

        rooms = [
            self.catalog.format_room_row(row, fallback_race_type=race_type)
            for row in raw_rooms
            if isinstance(row, dict)
        ]
        # Sort waiting + unlocked rooms with players first, matching official RoomsProxy
        rooms.sort(key=lambda r: (
            1 if r["isEncrypt"] else 0,
            0 if r["status"] == 0 else (1 if r["statusKind"] == "playing" else 2),
            -r["battleNumber"],
            r["roomDisplayId"],
        ))
        ch_id = sess.current_channel_id
        ch_name = str(sess.channels.get(ch_id, {}).get("name") or "") if ch_id else ""
        return {
            "rooms": rooms,
            "channelId": ch_id,
            "channelName": ch_name,
        }


def _battle_chat_payload(sess: LobbySession | None) -> dict[str, Any]:
    if sess is None or not sess.main:
        return {"chatMessages": [], "chatCaptureActive": False}
    bridge = sess.battle_bridge
    stop_ev = getattr(bridge, "stop", None) if bridge is not None else None
    stopped = bool(stop_ev.is_set()) if isinstance(stop_ev, threading.Event) else False
    ended = getattr(bridge, "match_ended", False) is True
    active = bridge is not None and not stopped and not ended and (
        getattr(bridge, "up_tcp", None) is not None
        or isinstance(getattr(bridge, "entered_map", None), threading.Event)
    )
    return {
        "chatMessages": sess.get_room_chat() if sess.joined_room or active else [],
        "chatCaptureActive": active,
    }


def make_handler(state: ClientState):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:
            return

        def _send_json(self, data: Any, status: int = 200) -> None:
            body = json.dumps(data, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def _send_file(self, path: Path) -> None:
            if not path.is_file():
                self.send_error(HTTPStatus.NOT_FOUND)
                return
            mime, _ = mimetypes.guess_type(str(path))
            data = path.read_bytes()
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", mime or "application/octet-stream")
            self.send_header("Content-Length", str(len(data)))
            if path.suffix.lower() in (".png", ".jpg", ".webp"):
                self.send_header("Cache-Control", "public, max-age=86400")
            else:
                self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(data)

        def _read_json_body(self) -> dict[str, Any]:
            length = int(self.headers.get("Content-Length") or 0)
            if length <= 0 or length > 1024 * 1024:
                return {}
            raw = self.rfile.read(length)
            data = json.loads(raw.decode("utf-8"))
            return data if isinstance(data, dict) else {}

        def do_GET(self) -> None:
            parsed = urlparse(self.path)
            path = parsed.path
            qs = parse_qs(parsed.query)

            if path == "/api/observer/status":
                return self._send_json({
                    "ok": True,
                    "observer": state.follower.status(),
                    "remoteRelay": state.remote_relay_status(),
                })

            if path == "/api/relay/remote/status":
                return self._send_json({"ok": True, "remoteRelay": state.remote_relay_status()})

            if path == "/api/room/crack/status":
                with state._crack_lock:
                    return self._send_json({"ok": True, "crack": dict(state._crack_status)})

            if path == "/api/login/captcha":
                try:
                    user_q = (qs.get("username") or [""])[0].strip()
                    cap = quick_login.fetch_ptlogin_captcha(user_q)
                    return self._send_json({"ok": True, **cap})
                except Exception as exc:
                    return self._send_json({"ok": False, "error": str(exc)}, status=400)

            if path == "/api/state":
                return self._send_json(state.get_bootstrap_payload())

            if path == "/api/rooms":
                try:
                    race_type = int((qs.get("raceType") or ["0"])[0])
                    sub_race_type = int((qs.get("subRaceType") or ["0"])[0])
                    map_id = int((qs.get("mapId") or ["0"])[0])
                    channel_id = int((qs.get("channelId") or ["0"])[0])
                    res = state.fetch_rooms(race_type, sub_race_type, map_id, channel_id)
                    return self._send_json({"ok": True, **res})
                except Exception as exc:
                    return self._send_json({"ok": False, "error": str(exc)}, status=400)

            if path == "/api/battle/chat":
                return self._send_json(_battle_chat_payload(state.session))

            if path == "/api/room/state":
                sess = state.session
                if not sess or not sess.main:
                    return self._send_json({
                        "inRoom": False, "room": None, "users": [],
                        **_battle_chat_payload(None),
                    })
                if sess.channel:
                    sess.poll_channel_events(timeout=0.05)
                else:
                    sess.maintain_channel()
                with sess.lock:
                    ticket = sess.pending_battle_ticket
                    sess.pending_battle_ticket = None
                if ticket:
                    state._trigger_battle_launch(sess, ticket)
                payload = state._room_state_dict(sess)
                payload.update(_battle_chat_payload(sess))
                return self._send_json(payload)

            if path.startswith("/assets/official/"):
                root = state.catalog.preview_root
                if not root:
                    self.send_error(HTTPStatus.NOT_FOUND)
                    return
                rel = unquote(path[len("/assets/official/"):]).lstrip("/")
                target = (root / rel).resolve()
                if root.resolve() not in target.parents and target != root.resolve():
                    self.send_error(HTTPStatus.FORBIDDEN)
                    return
                return self._send_file(target)

            if path.startswith("/assets/ui/"):
                root = state.catalog.ui_root
                if not root:
                    self.send_error(HTTPStatus.NOT_FOUND)
                    return
                rel = unquote(path[len("/assets/ui/"):]).lstrip("/")
                target = (root / rel).resolve()
                if root.resolve() not in target.parents and target != root.resolve():
                    self.send_error(HTTPStatus.FORBIDDEN)
                    return
                return self._send_file(target)

            if path in ("/", "/index.html"):
                return self._send_file(WEB_DIR / "index.html")
            rel = path.lstrip("/")
            target = (WEB_DIR / rel).resolve()
            if WEB_DIR.resolve() in target.parents and target.is_file():
                return self._send_file(target)
            self.send_error(HTTPStatus.NOT_FOUND)

        def do_POST(self) -> None:
            path = urlparse(self.path).path
            try:
                body = self._read_json_body()
                if path == "/api/login":
                    if body.get("useSaved"):
                        payload = state.login_from_saved_profile()
                    else:
                        payload = state.login(
                            str(body.get("username") or ""),
                            str(body.get("password") or ""),
                            int(body.get("sid") or 5),
                            str(body.get("serverName") or ""),
                            captcha_code=str(body.get("captchaCode") or ""),
                            captcha_session=str(body.get("captchaSession") or ""),
                        )
                    return self._send_json({"ok": True, "state": payload})

                if path == "/api/observer/configure":
                    raw_accounts = body.get("accounts")
                    acc_list = [a for a in raw_accounts if isinstance(a, dict)] if isinstance(raw_accounts, list) else None
                    state.follower.configure(
                        str(body.get("username") or ""),
                        str(body.get("password") or ""),
                        int(body.get("sid") or state.sid),
                        str(body.get("serverName") or state.server_name),
                        chat_to_game=bool(body.get("chatToGame", False)),
                        accounts=acc_list,
                    )
                    if body.get("start", True):
                        state.follower.start()
                    return self._send_json({"ok": True, "observer": state.follower.status()})

                if path == "/api/observer/stop":
                    state.follower.stop_follower()
                    return self._send_json({"ok": True, "observer": state.follower.status()})

                if path == "/api/relay/remote/configure":
                    res = state.configure_remote_relay(
                        str(body.get("url") or ""),
                        str(body.get("token") or ""),
                        inject_to_game=bool(body.get("injectToGame", True)),
                    )
                    return self._send_json({"ok": True, "remoteRelay": res})

                if path == "/api/relay/remote/send":
                    res = state.send_remote_relay_chat(
                        str(body.get("text") or ""),
                        str(body.get("channel") or ""),
                    )
                    return self._send_json({"ok": True, **res, "remoteRelay": state.remote_relay_status()})

                if path == "/api/logout":
                    state.logout()
                    return self._send_json({"ok": True, "state": state.get_bootstrap_payload()})

                sess = state.session
                if not sess or not sess.main:
                    return self._send_json({"ok": False, "error": "尚未登录官方服务器"}, status=400)

                if path == "/api/bag/select":
                    res = sess.select_bag(int(body.get("bagIndex") or 0))
                    return self._send_json({"ok": True, "result": res, "state": state.get_bootstrap_payload()})

                if path == "/api/bag/equip":
                    res = sess.equip_item(int(body.get("bagIndex") or 0), str(body.get("storageId") or ""))
                    return self._send_json({
                        "ok": bool(res.get("ok")),
                        "error": res.get("error") or "",
                        "result": res, "state": state.get_bootstrap_payload(),
                    }, status=200 if res.get("ok") else 400)

                if path == "/api/bag/unequip":
                    res = sess.unequip_item(int(body.get("bagIndex") or 0), str(body.get("storageId") or ""))
                    return self._send_json({"ok": True, "result": res, "state": state.get_bootstrap_payload()})

                if path == "/api/role/team":
                    res = sess.change_role_team(int(body.get("team") or 1))
                    return self._send_json({"ok": True, "result": res, "state": state.get_bootstrap_payload()})

                if path == "/api/avatar/bag":
                    res = sess.select_avatar_bag(int(body.get("bagIndex") or 0))
                    return self._send_json({
                        "ok": bool(res["ok"]),
                        "error": "官服拒绝切换角色背包" if not res["ok"] else "",
                        "result": res, "state": state.get_bootstrap_payload(),
                    })

                if path == "/api/avatar/equip":
                    res = sess.equip_avatar(
                        int(body.get("bagIndex") or 0), int(body.get("avatarId") or 0)
                    )
                    return self._send_json({
                        "ok": bool(res["ok"]),
                        "error": "官服拒绝装备该角色" if not res["ok"] else "",
                        "result": res, "state": state.get_bootstrap_payload(),
                    })

                if path == "/api/room/join":
                    joined = sess.enter_room(int(body.get("roomId") or 0), str(body.get("password") or ""))
                    rs = state._room_state_dict(sess)
                    return self._send_json({
                        "ok": sess.joined_room,
                        "reply": joined.get("functionName"),
                        "error": rs.get("error") or ("" if sess.joined_room else "加入房间失败"),
                        "roomState": rs,
                    })

                if path == "/api/room/crack/stop":
                    with state._crack_lock:
                        if state._crack_stop is not None:
                            state._crack_stop.set()
                        state._crack_status["message"] = "正在停止爆破…"
                    return self._send_json({"ok": True})

                if path == "/api/room/crack":
                    target_rid = int(body.get("roomId") or 0)
                    target_cid = int(body.get("channelId") or (target_rid // (1 << 38) if target_rid >= (1 << 38) else sess.current_channel_id or 0))
                    mode = str(body.get("mode") or "common")
                    if target_rid <= 0:
                        return self._send_json({"ok": False, "error": "房间 ID 无效"}, status=400)
                    with state._crack_lock:
                        if state._crack_status.get("running"):
                            return self._send_json({"ok": False, "error": "已有爆破任务正在运行"}, status=409)
                        stop_ev = threading.Event()
                        state._crack_stop = stop_ev
                        state._crack_status = {
                            "running": True, "ok": False, "roomId": target_rid,
                            "mode": mode, "tried": 0, "password": "",
                            "message": "正在尝试常用密码并连接房间…",
                        }

                    def _crack_worker() -> None:
                        try:
                            import room_crack
                            res = room_crack.crack(
                                username="", password="",
                                sid=state.sid, server_name=state.server_name,
                                channel=target_cid, room_id=target_rid,
                                mode=mode, lobby_in=sess,
                                stop_event=stop_ev,
                                log=lambda msg: state._crack_status.__setitem__("message", str(msg)),
                                progress=lambda done, _tot, _msg="": state._crack_status.__setitem__("tried", int(done)),
                            )
                            with state._crack_lock:
                                state._crack_status.update({
                                    "running": False,
                                    "ok": bool(res.get("ok")),
                                    "password": str(res.get("password") or ""),
                                    "tried": int(res.get("tried") or state._crack_status.get("tried") or 0),
                                    "message": (
                                        f"爆破成功，密码：{res.get('password')}"
                                        if res.get("ok") else str(res.get("reason") or "未命中密码")
                                    ),
                                })
                        except Exception as exc:  # noqa: BLE001
                            with state._crack_lock:
                                state._crack_status.update({
                                    "running": False, "ok": False,
                                    "message": f"爆破异常：{exc}",
                                })

                    threading.Thread(target=_crack_worker, name="ssjj-room-crack", daemon=True).start()
                    return self._send_json({"ok": True, "crack": dict(state._crack_status)})

                if path == "/api/room/create":
                    joined = sess.create_room(
                        room_name=str(body.get("roomName") or "生死狙击，来战个痛快！"),
                        race_type=int(body.get("raceType") or 3),
                        sub_race_type=int(body.get("subRaceType") or 0),
                        scene_id=int(body.get("sceneId") or 12),
                        game_limit=int(body.get("gameLimit") or 16),
                        observer_flag=bool(body.get("observerFlag", True)),
                        password=str(body.get("password") or ""),
                        rule_type=int(body.get("ruleType") or 1),
                        rule_value=int(body.get("ruleValue") or 150),
                        channel_id=int(body.get("channelId") or 0) or None,
                    )
                    rs = state._room_state_dict(sess)
                    return self._send_json({
                        "ok": sess.joined_room,
                        "reply": joined.get("functionName"),
                        "error": rs.get("error") or ("" if sess.joined_room else "创建房间失败"),
                        "roomState": rs,
                    })

                if path == "/api/room/chat":
                    text = str(body.get("text") or "")
                    chat_type = body.get("chatType", 1)
                    bridge = getattr(sess, "battle_bridge", None)
                    in_battle = bridge is not None and getattr(bridge, "up_tcp", None) is not None
                    # 若大号已进局退房：优先走远程 FRP 中继或本机观战小号代发到房内公屏
                    if in_battle and not sess.joined_room:
                        if state.remote_relay_url and state.remote_relay_room_id:
                            res = state.send_remote_relay_chat(text, "battle_all")
                            return self._send_json({"ok": True, "channel": "remote-relay", "result": res})
                        obs_sess = state.follower.session
                        if obs_sess is not None and obs_sess.joined_room:
                            pname = str(sess.user_info.get("playerName") or "玩家")
                            cid = int(sess.user_info.get("characterId") or 0)
                            label = f"{pname}({cid})" if cid > 0 else pname
                            obs_msg = f"{label}说：{text.strip()}"[:120]
                            from .room_chat_relay import echo_relayed_chat_to_host
                            res = obs_sess.send_room_chat(obs_msg, channel="battle_all", native=True, local_echo=False)
                            echo_relayed_chat_to_host(obs_sess, obs_msg)
                            return self._send_json({"ok": True, "channel": "observer-relay", "result": res})
                    if in_battle:
                        res = bridge.send_battle_chat(text, chat_type)
                        return self._send_json({"ok": True, "channel": "battle", "result": res})
                    res = sess.send_room_chat(text, channel=str(body.get("channel") or "current"))
                    return self._send_json({"ok": True, "channel": "room", "result": res, "roomState": state._room_state_dict(sess)})

                if path == "/api/battle/chat":
                    bridge = getattr(sess, "battle_bridge", None)
                    if bridge is None:
                        return self._send_json({"ok": False, "error": "对局未进行"}, status=400)
                    res = bridge.send_battle_chat(
                        str(body.get("text") or ""),
                        body.get("chatType", 1),
                        to=str(body.get("to") or ""),
                        to_cid=str(body.get("toCid") or ""),
                    )
                    return self._send_json({"ok": True, "result": res})

                if path == "/api/room/leave":
                    sess.leave_room()
                    return self._send_json({"ok": True, "roomState": state._room_state_dict(sess)})

                if path == "/api/room/team":
                    res = sess.change_team(int(body.get("team") or 1), bool(body.get("observer")))
                    return self._send_json({"ok": True, "result": res, "roomState": state._room_state_dict(sess)})

                if path == "/api/room/observer":
                    res = sess.switch_to_observer()
                    return self._send_json({"ok": True, "result": res, "roomState": state._room_state_dict(sess)})

                if path == "/api/room/start":
                    res = sess.start_game()
                    battle_res = None
                    with sess.lock:
                        ticket = sess.pending_battle_ticket or res.get("ticket")
                        sess.pending_battle_ticket = None
                    if ticket:
                        battle_res = state._trigger_battle_launch(sess, ticket)
                    if battle_res is not None and not battle_res.get("ok"):
                        return self._send_json({
                            "ok": False,
                            "error": str(battle_res.get("error") or "启动战斗端失败"),
                            "battle": battle_res,
                            "roomState": state._room_state_dict(sess),
                        }, status=502)
                    return self._send_json({
                        "ok": bool(res.get("ok")),
                        "result": res,
                        "battle": battle_res,
                        "roomState": state._room_state_dict(sess),
                    })

                self.send_error(HTTPStatus.NOT_FOUND)
            except Exception as exc:
                return self._send_json({"ok": False, "error": str(exc)}, status=400)

    return Handler


def open_desktop_window(url: str) -> None:
    """Open local client UI in an Edge/Chrome frameless --app window (1024x650 stage aspect)."""
    candidates = [
        shutil.which("msedge"),
        r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
        shutil.which("chrome"),
        r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    ]
    for cand in candidates:
        if cand and os.path.isfile(cand):
            try:
                subprocess.Popen([cand, f"--app={url}", "--window-size=1280,820"])
                return
            except OSError:
                continue
    webbrowser.open(url)


def run_ui_server(
    host: str = "127.0.0.1",
    port: int = 0,
    open_window: bool = True,
    auto_login_profile: bool = False,
    sid_override: int | None = None,
    replay_capture: bool = False,
    initial_login: dict[str, Any] | None = None,
    status_file: str = "",
) -> int:
    clear_chat_mirror()
    state = ClientState(replay_capture=replay_capture)
    relay = None
    server = None
    try:
        relay_port = os.environ.get("SSJJ_CHAT_RELAY_PORT", "")
        if relay_port:
            from .room_chat_relay import parse_members, start_chat_relay

            port_number = int(relay_port)
            if not 1 <= port_number <= 65535:
                raise ValueError("中继端口必须在 1–65535 之间")
            relay_members = parse_members(os.environ.get("SSJJ_CHAT_RELAY_MEMBERS", ""))
        if initial_login:
            # The toolbox already has the credentials and selected server.
            # Finish authentication before showing the lobby window; never open bare captcha.do!
            state.login(
                str(initial_login.get("username") or ""),
                str(initial_login.get("password") or ""),
                int(initial_login.get("sid") or 5),
                str(initial_login.get("serverName") or ""),
            )
        elif auto_login_profile:
            state.login_from_saved_profile(sid_override=sid_override)
        server = ThreadingHTTPServer((host, port), make_handler(state))
        if relay_port:
            relay = start_chat_relay(lambda: state.follower.session, port_number, relay_members)
    except Exception as exc:
        if server is not None:
            server.server_close()
        state.close()
        _write_startup_status(status_file, {"ok": False, "error": str(exc)})
        return 1
    actual_port = server.server_address[1]
    url = f"http://{host}:{actual_port}/"
    try:
        print(f"SSJJ Local Client UI running at {url}", flush=True)
    except OSError:
        # Windowed EXEs have no usable stdout; the browser still opens at url.
        pass
    try:
        if open_window:
            open_desktop_window(url)
        _write_startup_status(status_file, {"ok": True, "url": url})
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    except Exception as exc:
        _write_startup_status(status_file, {"ok": False, "error": str(exc)})
        return 1
    finally:
        if relay is not None:
            relay.shutdown()
            relay.server_close()
        server.server_close()
        state.close()
    return 0


def _write_startup_status(path: str, payload: dict[str, Any]) -> None:
    if not path:
        return
    try:
        target = Path(path)
        staged = target.with_suffix(".tmp")
        staged.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        os.replace(staged, target)
    except OSError:
        pass


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="SSJJ 1:1 Local Lobby Client UI")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=0)
    parser.add_argument("--no-open", action="store_true")
    parser.add_argument("--auto-login-profile", action="store_true")
    parser.add_argument("--login-stdin", action="store_true")
    parser.add_argument("--status-file", default="")
    parser.add_argument("--sid", type=int, default=0)
    parser.add_argument("--replay-capture", action="store_true")
    args = parser.parse_args(argv)
    initial_login = None
    if args.login_stdin:
        try:
            initial_login = json.loads(sys.stdin.buffer.readline().decode("utf-8"))
        except (AttributeError, UnicodeError, ValueError):
            parser.error("--login-stdin 需要从标准输入读取一行 JSON 登录数据")
        if not isinstance(initial_login, dict):
            parser.error("--login-stdin 登录数据必须为 JSON 对象")
    return run_ui_server(
        host=args.host,
        port=args.port,
        open_window=not args.no_open,
        auto_login_profile=args.auto_login_profile,
        sid_override=args.sid or None,
        replay_capture=args.replay_capture,
        initial_login=initial_login,
        status_file=args.status_file,
    )


if __name__ == "__main__":
    raise SystemExit(main())
