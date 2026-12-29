"""Headless observer bot following a main account's room and battle.

Supports:
1. Multi-account fallback pool (2-3 backup observer accounts; automatically switches
   if one account is busy or rejected).
2. Retaining room residency even after the main account auto-leaves the lobby room
   upon entering battle (`auto_leave_room`), only leaving when the main account's
   battle actually ends or the main account joins a different room.
3. Periodic ~110s headless `startGame` ticket refresh so the observer bot stays
   `inGameServer=True` for multi-round matches (>150s) without getting dropped by Stage-1.
"""
from __future__ import annotations

import logging
import threading
import time
from typing import Any

from . import seamless_proxy
from .session import LobbySession, _send, fetch_lobby_page

LOG = logging.getLogger(__name__)
HEADLESS_REFRESH_SEC = 108.0


class ObserverFollower:
    def __init__(self, status_callback=None) -> None:
        self.lock = threading.RLock()
        self.stop = threading.Event()
        self.status_callback = status_callback
        self.session: LobbySession | None = None
        self.main_session: LobbySession | None = None
        self.chat_to_game = False
        self.bridge: seamless_proxy.SeamlessBattleBridge | None = None
        self.username = ""
        self._secret = ""
        self.accounts: list[dict[str, str]] = []
        self._account_idx = 0
        self.sid = 5
        self.server_name = ""
        self.target_room: dict[str, Any] | None = None
        self._last_headless_start_ts: float = 0.0
        self._thread: threading.Thread | None = None
        self._error = ""
        self._status = "未启动"

    def configure(
        self,
        username: str,
        password: str,
        sid: int = 5,
        server_name: str = "",
        chat_to_game: bool = False,
        accounts: list[dict[str, str]] | None = None,
    ) -> None:
        with self.lock:
            pool: list[dict[str, str]] = []
            seen: set[str] = set()
            u0 = str(username or "").strip()
            p0 = str(password or "")
            if u0 and p0:
                pool.append({"username": u0, "password": p0})
                seen.add(u0)
            for item in (accounts or []):
                if not isinstance(item, dict):
                    continue
                u = str(item.get("username") or "").strip()
                p = str(item.get("password") or "")
                if u and p and u not in seen:
                    pool.append({"username": u, "password": p})
                    seen.add(u)
            self.accounts = pool
            self._account_idx = 0
            self.username = pool[0]["username"] if pool else u0
            self._secret = pool[0]["password"] if pool else p0
            self.sid = int(sid or 5)
            self.server_name = str(server_name or "联通二区")
            self.chat_to_game = bool(chat_to_game)
            self._error = ""
            self._status = "已配置，等待跟随大号"

    def start(self) -> None:
        with self.lock:
            if not self.username or not getattr(self, "_secret", ""):
                raise ValueError("请先配置小号账号和密码")
            if self._thread and self._thread.is_alive():
                return
            self.stop.clear()
            self._thread = threading.Thread(target=self._run, name="ssjj-observer-follower", daemon=True)
            self._thread.start()

    def stop_follower(self) -> None:
        self.stop.set()
        bridge = self.bridge
        self.bridge = None
        if bridge is not None:
            try:
                bridge.close()
            except Exception:  # noqa: BLE001
                pass
        session = self.session
        self.session = None
        if session is not None:
            try:
                session.close()
            except Exception:  # noqa: BLE001
                pass
        self._report("已停止")

    def _report(self, text: str) -> None:
        self._status = text
        if self.status_callback:
            try:
                self.status_callback(text)
            except Exception:  # noqa: BLE001
                pass

    def status(self) -> dict[str, Any]:
        with self.lock:
            room = (self.session.current_room if (self.session and self.session.joined_room) else None) or {}
            return {
                "username": self.username,
                "accountPoolSize": len(self.accounts) or (1 if self.username else 0),
                "sid": self.sid,
                "status": self._status,
                "error": self._error,
                "roomId": (self.target_room or {}).get("roomId"),
                "roomDisplayId": room.get("roomDisplayId"),
                "roomName": room.get("roomName") or "",
                "playerName": (self.session.user_info.get("playerName") if self.session else "") or "",
                "connected": bool(self.session and self.session.main),
                "inRoom": bool(self.session and self.session.joined_room),
                "inBattle": bool(self.bridge and not self.bridge.stop.is_set()),
                "inGameServer": bool(self.session and self.session.in_game_server),
                "chatToGame": self.chat_to_game,
            }

    def sync_from_main(self, main: LobbySession | None) -> None:
        """Follow the main session's room and battle state."""
        with self.lock:
            self.main_session = main
            if self.session is not None:
                self.session.main_session = main
            if self.stop.is_set() or not self.session or not self.session.main:
                return
            try:
                in_battle = self._main_in_battle(main)
                target = self._main_room(main)
                current = self.target_room
                if target is None:
                    if current is not None:
                        self.target_room = None
                        self._leave_battle_and_room()
                        self._report("大号已结束对局并退房，小号退出待命")
                    return

                room_id = int(target["roomId"])
                if current is None or int(current.get("roomId") or 0) != room_id:
                    if current is not None:
                        self._leave_battle_and_room()
                    self.target_room = dict(target)
                    self._enter_room_as_observer(room_id, str(target.get("password") or ""))
                else:
                    if target.get("password") and current.get("password") != target.get("password"):
                        self.target_room = dict(target)
                    if not getattr(self.session, "joined_room", False) and self.target_room:
                        self._enter_room_as_observer(room_id, str(self.target_room.get("password") or ""))

                now = time.monotonic()
                if in_battle:
                    need_enter = self.bridge is None or self.bridge.stop.is_set()
                    need_refresh = (
                        not need_enter
                        and self._last_headless_start_ts > 0
                        and (now - self._last_headless_start_ts) >= HEADLESS_REFRESH_SEC
                    )
                    if need_refresh and self.bridge is not None:
                        self.bridge.close()
                        self.bridge = None
                        need_enter = True
                    if need_enter:
                        self._enter_battle_headless(room_id)
                elif not in_battle and self.bridge is not None:
                    self.bridge.close()
                    self.bridge = None
                    self._report("已驻留房间观战席")
            except Exception as exc:  # noqa: BLE001
                self._error = f"{type(exc).__name__}: {exc}"
                LOG.warning("observer follow error: %s", self._error)

    @staticmethod
    def _main_room(main: LobbySession | None) -> dict[str, Any] | None:
        if main is None:
            return None
        if getattr(main, "joined_room", False) and getattr(main, "current_room", None):
            room_id = int(main.current_room.get("roomId") or 0)
            if room_id > 0:
                return {
                    "roomId": room_id,
                    "channelId": getattr(main, "current_channel_id", None),
                    "password": getattr(main, "_room_password", ""),
                }
        # 大号进图加载完成后会自动调 leaveRoom 释放战斗位（auto_leave_room），
        # 此时大号虽不在大厅房间列表里，但仍在同一 roomId 的战斗服中对局！
        # 小号必须继续驻留该房间观战位以接收和代发局内聊天，直到大号退出战局。
        if ObserverFollower._main_in_battle(main):
            bridge = getattr(main, "battle_bridge", None)
            cfg = getattr(bridge, "cfg", None) if bridge is not None else None
            room_id = int(getattr(cfg, "room_id", 0) or 0)
            if room_id <= 0:
                last_ticket = getattr(main, "_last_ticket", None) or {}
                room_id = int(last_ticket.get("roomId") or 0)
            if room_id > 0:
                return {
                    "roomId": room_id,
                    "channelId": room_id // (1 << 38),
                    "password": getattr(main, "_room_password", ""),
                }
        return None

    @staticmethod
    def _main_in_battle(main: LobbySession | None) -> bool:
        if main is None:
            return False
        bridge = getattr(main, "battle_bridge", None)
        if bridge is not None:
            stop_ev = getattr(bridge, "stop", None)
            stopped = bool(stop_ev.is_set()) if hasattr(stop_ev, "is_set") else False
            ended = getattr(bridge, "match_ended", False) is True
            if not stopped and not ended and (
                getattr(bridge, "up_tcp", None) is not None
                or getattr(bridge, "listen_srv", None) is not None
            ):
                return True
        return False

    def _rotate_account_if_available(self) -> bool:
        with self.lock:
            if len(self.accounts) <= 1:
                return False
            self._account_idx = (self._account_idx + 1) % len(self.accounts)
            acc = self.accounts[self._account_idx]
            self.username = acc["username"]
            self._secret = acc["password"]
            return True

    def _ensure_logged_in(self) -> None:
        if self.session and self.session.main:
            return
        attempts = max(1, len(self.accounts))
        last_exc: Exception | None = None
        for idx in range(attempts):
            user = self.username
            pwd = getattr(self, "_secret", "")
            try:
                page = fetch_lobby_page(user, pwd, self.sid)
                session = LobbySession(page, server_name=self.server_name)
                session.connect()
                session.get_channels()
                self.session = session
                self.session.main_session = self.main_session
                self._error = ""
                self._install_chat_forward(session)
                pname = str(session.user_info.get("playerName") or user)
                self._report(f"小号 {pname}({user}) 已在线待命")
                return
            except Exception as exc:  # noqa: BLE001
                last_exc = exc
                if idx + 1 < attempts and self._rotate_account_if_available():
                    self._report(f"小号 {user} 不可用，自动切换备用小号 {self.username}…")
                    continue
                break
        if last_exc is not None:
            raise last_exc

    def _install_chat_forward(self, session: LobbySession) -> None:
        dispatch = session._handle_channel_push

        def forward(msg):
            fn = msg.get("functionName")
            params = msg.get("parameters") or []
            if (
                self.chat_to_game
                and fn in ("callBackAddMessage", "callBackAddBattleMessage")
                and params
                and self.main_session is not None
            ):
                bridge = getattr(self.main_session, "battle_bridge", None)
                if bridge is not None and hasattr(bridge, "relay_chat_to_client"):
                    try:
                        bridge.relay_chat_to_client(str(params[0]))
                    except Exception:  # noqa: BLE001
                        pass
            return dispatch(msg)

        session._handle_channel_push = forward

    def _enter_room_as_observer(self, room_id: int, password: str) -> None:
        booth = self.session
        assert booth is not None
        if booth.joined_room and int((booth.current_room or {}).get("roomId") or 0) == room_id:
            return
        reply = booth.enter_room(room_id, password)
        if not booth.joined_room:
            self._error = f"进房失败: {reply.get('functionName')}"
            self._report(self._error)
            return
        self._error = ""
        own_ids = set(booth._my_char_ids())
        for key in ("characterId", "globalCharId"):
            value = booth.user_info.get(key)
            if str(value or "").isdigit() and int(value) > 0:
                own_ids.add(int(value))
        player_name = str(booth.user_info.get("playerName") or "")
        for user in booth.room_users:
            uid = int(user.get("characterId") or 0)
            if uid in own_ids or (uid % 100000000) in own_ids or (player_name and user.get("playerName") == player_name):
                own_ids.add(uid)
        if not any(user.get("observerFlag") for user in booth.room_users if user.get("characterId") in own_ids):
            _send(booth.channel, "changeTeam", [1, True])
            booth.poll_channel_events(0.35)
        # 刚进房时先等待 callBackRefreshUserStatus 把本号 inGameServer 状态刷新出来；
        # 否则 in_battle 期间 send_to_room 会误判为等待房而误走 current。
        if self.main_session is not None and self._main_in_battle(self.main_session):
            deadline = time.monotonic() + 2.0
            while time.monotonic() < deadline and not booth.in_game_server:
                booth.poll_channel_events(0.15)
        disp = (booth.current_room or {}).get("roomDisplayId") or room_id
        self._report(f"已进入房间 #{disp} 观战席 ({self.username})")

    def _enter_battle_headless(self, room_id: int) -> None:
        booth = self.session
        assert booth is not None
        ticket = None
        for _ in range(3):
            try:
                ticket = booth.request_rejoin_ticket(timeout=4)
            except Exception:  # noqa: BLE001
                ticket = None
            if ticket:
                break
            # 观战位在战斗进行中时，直接走频道 startGame 拉 callBackStartGame。
            # request_rejoin_ticket 有时会因 startGame 等待窗口被其他推送占满而错过票据。
            try:
                booth.pending_battle_ticket = None
                _send(booth.channel, "startGame", [])
                deadline = time.monotonic() + 4
                while time.monotonic() < deadline and not booth.pending_battle_ticket:
                    booth.poll_channel_events(0.2)
                ticket = booth.pending_battle_ticket
                booth.pending_battle_ticket = None
            except Exception:  # noqa: BLE001
                ticket = None
            if ticket:
                break
            time.sleep(0.4)
        if not ticket:
            self._error = "未获取到观战对局票据"
            self._report(self._error)
            return
        cfg = booth.build_battle_launch_config(ticket)
        bridge = seamless_proxy.SeamlessBattleBridge(
            booth, cfg, auto_leave_room=False, verbose=False
        )
        booth.battle_bridge = bridge
        self.bridge = bridge
        self._last_headless_start_ts = time.monotonic()
        self._error = ""
        threading.Thread(target=self._headless_loop, args=(bridge,), daemon=True).start()
        disp = (booth.current_room or {}).get("roomDisplayId") or room_id
        self._report(f"观战对局监听中 · 房间 #{disp} ({self.username})")

    def _headless_loop(self, bridge: seamless_proxy.SeamlessBattleBridge) -> None:
        try:
            bridge.run_headless(3600)
        except Exception as exc:  # noqa: BLE001
            self._error = f"无头对局异常: {type(exc).__name__}"
            LOG.warning("%s", self._error)
        finally:
            if self.bridge is bridge:
                self.bridge = None

    def _leave_battle_and_room(self) -> None:
        if self.bridge is not None:
            self.bridge.close()
            self.bridge = None
        self._last_headless_start_ts = 0.0
        if self.session is not None:
            try:
                self.session.leave_room()
            except Exception:  # noqa: BLE001
                pass

    def _run(self) -> None:
        while not self.stop.is_set():
            try:
                self._ensure_logged_in()
                while not self.stop.is_set():
                    booth = self.session
                    if booth is None or not booth.main:
                        break
                    # 与 sync_from_main/_enter_battle_headless 互斥，避免后台线程抢走
                    # callBackStartGame 导致观战票据超时。
                    with self.lock:
                        booth.send_heartbeat()
                        if booth.channel:
                            booth.poll_channel_events(0.15)
                        else:
                            booth.maintain_channel()
                    time.sleep(0.25)
            except Exception as exc:  # noqa: BLE001
                self._error = f"{type(exc).__name__}: {exc}"
                self._report(f"等待重连: {self._error}")
                if self.session is not None:
                    try:
                        self.session.close()
                    except Exception:  # noqa: BLE001
                        pass
                self.session = None
                # 遇到验证码或密码错误时避免 2s 高频死循环撞风控，退避 15s
                err_str = str(exc)
                backoff = 15.0 if ("验证码" in err_str or "密码" in err_str or "频繁" in err_str) else 3.0
                self.stop.wait(backoff)
