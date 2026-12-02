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
from urllib.parse import parse_qs, unquote, urlparse
import webbrowser

from .amf3 import decode_apc
from .battle_bridge import find_unity_battle_exe, trace_protocol_event
from .catalog import OfficialCatalog, RACE_MODE_TABS
from .lobby_probe import CAPTURES
from .login_probe import quick_login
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
        self._bg_thread = threading.Thread(target=self._background_loop, daemon=True)
        self._bg_thread.start()

        if replay_capture:
            self._load_capture_replay()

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

    def _background_loop(self) -> None:
        while not self._stop_event.is_set():
            time.sleep(0.6)
            sess = self.session
            if not sess or not sess.main:
                continue
            try:
                sess.send_heartbeat()
                if sess.channel:
                    sess.poll_channel_events(timeout=0.04)
                with sess.lock:
                    ticket = sess.pending_battle_ticket
                    sess.pending_battle_ticket = None
                if ticket:
                    self._trigger_battle_launch(sess, ticket)
            except Exception as exc:
                trace_protocol_event(f"lobby background_error={type(exc).__name__}")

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
                    self.status_message = f"已拉起官方战斗端 ({res.get('server')})，PID={res.get('pid')}"
                else:
                    self.last_error = str(res.get("error") or "拉起战斗端失败")
            return res

    def close(self) -> None:
        self._stop_event.set()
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

    def login(self, username: str, password: str, sid: int, server_name: str = "") -> dict[str, Any]:
        with self._login_lock:
            return self._login_serialized(username, password, sid, server_name)

    def _login_serialized(self, username: str, password: str, sid: int,
                          server_name: str) -> dict[str, Any]:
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

            if path == "/api/room/state":
                sess = state.session
                if not sess or not sess.main:
                    return self._send_json({"inRoom": False, "room": None, "users": []})
                if sess.channel:
                    sess.poll_channel_events(timeout=0.05)
                with sess.lock:
                    ticket = sess.pending_battle_ticket
                    sess.pending_battle_ticket = None
                if ticket:
                    state._trigger_battle_launch(sess, ticket)
                return self._send_json(state._room_state_dict(sess))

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
                        )
                    return self._send_json({"ok": True, "state": payload})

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
                    return self._send_json({"ok": bool(res.get("ok")), "result": res, "state": state.get_bootstrap_payload()})

                if path == "/api/bag/unequip":
                    res = sess.unequip_item(int(body.get("bagIndex") or 0), str(body.get("storageId") or ""))
                    return self._send_json({"ok": bool(res.get("ok")), "result": res, "state": state.get_bootstrap_payload()})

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
    state = ClientState(replay_capture=replay_capture)
    try:
        if initial_login:
            # The toolbox already has the credentials and selected server.
            # Finish authentication before showing the lobby window.
            state.login(
                    str(initial_login.get("username") or ""),
                    str(initial_login.get("password") or ""),
                    int(initial_login.get("sid") or 5),
                    str(initial_login.get("serverName") or ""),
            )
        elif auto_login_profile:
            state.login_from_saved_profile(sid_override=sid_override)
        server = ThreadingHTTPServer((host, port), make_handler(state))
    except Exception as exc:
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
