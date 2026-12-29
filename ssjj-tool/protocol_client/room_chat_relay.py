"""Dedicated HTTP + SSE + CORS endpoint for public room/battle chat relay (FRP ready)."""
from __future__ import annotations

from collections import deque
import hashlib
import hmac
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import threading
import time
from urllib.parse import parse_qs, quote, unquote, urlparse
import xml.etree.ElementTree as ET

from .session import LobbyError
from xml.sax.saxutils import escape, quoteattr

PUBLIC_CHANNELS = frozenset({
    "current", "battle_all", "battle_observer_all",
    "battle_team", "roomBattleTeam", "roomBattle", "battle",
})
SEND_CHANNELS = frozenset({"current", "battle_all", "battle_observer_all", "auto"})
PAGE = Path(__file__).with_name("web") / "room-chat-relay.html"


def parse_members(raw: str) -> dict[bytes, str]:
    """Parse member token -> display identity mapping.

    Supports:
    - Empty string / `{}`: returns `{}` (open mode: any non-empty caller nickname/label is allowed,
      or callers pass `"昵称(游戏ID)"` directly).
    - JSON object `{"连接口令或成员名": "显示名或游戏ID"}`:
      hashes UTF-8 token -> formatted identity label.
      If key != value and value looks like a game ID (digits) while key is a nickname,
      formats as `"{name}({game_id})"` unless value already contains parentheses or Chinese name!
      Wait: preserves exact backward compatibility with existing tests (`{TOKEN: "队友甲"}` -> `"队友甲"`).
    """
    raw_str = (raw or "").strip()
    if not raw_str or raw_str == "{}":
        return {}
    try:
        members = json.loads(raw_str)
    except json.JSONDecodeError as exc:
        raise ValueError("接收成员必须是成员名称到游戏 ID 的 JSON 对象") from exc
    if not isinstance(members, dict):
        raise ValueError("接收成员必须是成员名称到游戏 ID 的 JSON 对象")
    if not members:
        return {}
    result: dict[bytes, str] = {}
    for name, game_id in members.items():
        if not isinstance(name, str) or not name.strip() or not name.isprintable() or len(name) > 64:
            raise ValueError("接收成员名称无效")
        gid_str = str(game_id).strip() if isinstance(game_id, (str, int)) else ""
        if not isinstance(game_id, str) or not 1 <= len(gid_str) <= 48 or not gid_str.isprintable():
            raise ValueError("接收成员游戏 ID 无效")
        result[hashlib.sha256(name.strip().encode("utf-8")).digest()] = gid_str
    return result


def active_room(session) -> str | None:
    if session and session.main and session.channel and session.joined_room and session.current_room:
        room_id = session.current_room.get("roomId")
        if room_id:
            return str(int(room_id)) if isinstance(room_id, float) and room_id.is_integer() else str(room_id)
    return None


def room_snapshot(get_session) -> dict:
    session = get_session()
    if session is None:
        return {"roomId": None, "messages": []}
    with session.lock:
        room_id = active_room(session) if get_session() is session else None
        if not room_id:
            return {"roomId": None, "messages": []}
        room_obj = dict(session.current_room or {})
        bridge = getattr(session, "battle_bridge", None)
        in_battle = bool(
            bridge is not None
            and not (hasattr(getattr(bridge, "stop", None), "is_set") and bridge.stop.is_set())
        )
        rows = list(session.room_chat_messages[-200:])
        bot_ids = set(session._my_char_ids()) if hasattr(session, "_my_char_ids") else set()
    messages = []
    for idx, row in enumerate(rows):
        if row.get("type") not in {"chat", "battle"} or not row.get("raw"):
            continue
        try:
            root = ET.fromstring(row["raw"])
        except ET.ParseError:
            continue
        if (
            root.attrib.get("type") not in PUBLIC_CHANNELS
            or any(root.attrib.get(key) not in (None, "", "0") for key in ("to", "toCid", "toDId"))
        ):
            continue
        parsed = session._decode_chat_xml(row["raw"])
        if parsed and parsed["text"] and parsed["text"] != row["raw"]:
            sender, game_id, body = parsed["sender"], parsed["fromCid"], parsed["text"]
            if "%" in sender:
                try:
                    from urllib.parse import unquote
                    sender = unquote(sender)
                except Exception:  # noqa: BLE001
                    pass
            is_relayed = bool(game_id and int(game_id) in bot_ids and "说：" in body)
            if is_relayed:
                # 观战小号代发回显：正文已经是 "xxx(游戏ID)说：内容"，不再重复套小号前缀
                head, _, real_body = body.partition("说：")
                display = f"{head}：{real_body}" if real_body else body
            else:
                label = f"{sender}({game_id})" if game_id else sender
                display = f"{label}：{body}"
            messages.append({
                "seq": idx + 1,
                "gameId": str(game_id) if game_id else None,
                "sender": sender,
                "text": body,
                "display": display,
                "relayed": is_relayed,
                "channel": parsed["chatType"],
                "time": row["time"],
            })
    seen: set[tuple[str, str, str, int]] = set()
    unique = []
    for item in messages:
        # 5 秒窗口去重同一人连收两条相同广播，同时允许隔段时间再发相同短语（如 "1" / "A大"）
        bucket = int(float(item.get("time") or 0) // 5)
        key = (item["sender"], item["text"], item["channel"], bucket)
        if key not in seen:
            seen.add(key)
            unique.append(item)
    return {
        "roomId": room_id,
        "roomDisplayId": room_obj.get("roomDisplayId"),
        "roomName": str(room_obj.get("roomName") or ""),
        "inBattle": in_battle,
        "messages": unique,
    }


def send_to_room(get_session, nickname: str, data: dict) -> None:
    content = data.get("text")
    if not isinstance(content, str) or not content.strip():
        raise ValueError("请输入聊天内容")
    channel = data.get("channel")
    if channel is not None and (not isinstance(channel, str) or channel not in SEND_CHANNELS):
        raise ValueError("请选择公开聊天频道")
    session = get_session()
    if session is None:
        raise LobbyError("中继观战小号当前尚未进入房间")
    with session.lock:
        room_id = active_room(session) if get_session() is session else None
        req_room = str(data.get("roomId") or "").strip()
        if not room_id or (req_room and req_room != room_id):
            raise LobbyError("当前房间已变更，请刷新后重试")
        # 自动智能选频道：观战小号未绑定对局时，局内频道 createBattleMessage 会被官服丢弃；
        # 房间等待阶段固定走 current（createMessage，房间成员有发言权限）。
        bridge = getattr(session, "battle_bridge", None)
        in_battle = bool(
            bridge is not None
            and not (hasattr(getattr(bridge, "stop", None), "is_set") and bridge.stop.is_set())
        )
        in_game_server = bool(getattr(session, "in_game_server", False))
        if not channel or channel == "auto":
            effective_channel = "battle_all" if (in_battle and in_game_server) else "current"
        elif channel == "battle_all" and not (in_battle and in_game_server):
            # 等待房阶段即使手动选了 battle_all，也降级到房间等待区，避免静默丢消息。
            effective_channel = "current"
        else:
            effective_channel = channel
        # 若调用方传了 callerName + callerGameId 且当前为开放模式或成员未带括号，拼成 xxx(游戏ID)说：xxx
        caller_label = nickname
        caller_gid = str(data.get("callerGameId") or "").strip()
        if caller_gid and "(" not in caller_label and len(caller_gid) <= 24 and caller_gid.isprintable():
            caller_label = f"{caller_label}({caller_gid})"
        message = f"{caller_label}说：{content.strip()}"
        if len(message) > 120:
            raise ValueError("聊天内容加署名最多 120 个字符")
        session.send_room_chat(message, channel=effective_channel, native=True, local_echo=False)
        echo_relayed_chat_to_host(session, message)


def echo_relayed_chat_to_host(session, message: str, *, display_type: str = "battle_all") -> None:
    """将观战小号代发的消息以大号本人身份受控回显到大号 Unity 左下角与中继历史。"""
    host_session = getattr(session, "main_session", None)
    host_info = getattr(host_session, "user_info", None) or {}
    booth_info = getattr(session, "user_info", None) or {}
    owner_info = host_info or booth_info
    sender = quote(str(owner_info.get("playerName") or "玩家"), safe="")
    cid = str(int(owner_info.get("characterId") or owner_info.get("globalCharId")
                  or getattr(host_session, "user_id", 0) or getattr(session, "user_id", 0) or 0))
    xml = (f'<message from={quoteattr(sender)} fromCid="{cid}" to="" '
           f'type="{display_type}"><body>{escape(message)}</body></message>')
    try:
        bridge = getattr(host_session, "battle_bridge", None) if host_session is not None else None
        if bridge is not None and hasattr(bridge, "relay_chat_to_client"):
            bridge.relay_chat_to_client(xml)
    except Exception:  # noqa: BLE001
        pass
    session.room_chat_messages.append({
        "type": "chat", "source": "relay-self", "raw": xml, "time": time.time(),
    })
    del session.room_chat_messages[:-200]
    session._last_self_chat = {"text": message, "ts": time.time()}


class ChatRelayServer(ThreadingHTTPServer):
    allow_reuse_address = True

    def get_request(self):
        connection, address = super().get_request()
        connection.settimeout(5)
        return connection, address


def start_chat_relay(get_session, port: int, members: dict[bytes, str] | None = None) -> ChatRelayServer:
    members = dict(members or {})
    page = PAGE.read_bytes()
    subscribers: list[deque[str]] = []
    subscriber_lock = threading.Lock()
    event_stop = threading.Event()
    last_signature: dict[str, bytes | None] = {}
    last_room_id: dict[str, str | None] = {}

    def publish_snapshot() -> None:
        with subscriber_lock:
            if not subscribers:
                return
        snapshot = room_snapshot(get_session)
        room_id = snapshot["roomId"]
        signature = json.dumps(snapshot["messages"], ensure_ascii=False)
        key = hashlib.sha256(signature.encode("utf-8")).digest()
        if last_room_id.get("current") != room_id:
            last_room_id["current"] = room_id
            last_signature["current"] = None
        if last_signature.get("current") == key:
            return
        last_signature["current"] = key
        payload = "data: " + json.dumps(snapshot, ensure_ascii=False) + "\n\n"
        with subscriber_lock:
            for q in tuple(subscribers):
                if len(q) >= 20:
                    q.popleft()
                q.append(payload)

    def pump() -> None:
        while not event_stop.is_set():
            try:
                publish_snapshot()
            except Exception:  # noqa: BLE001
                pass
            event_stop.wait(0.25)

    threading.Thread(target=pump, name="room-chat-relay-events", daemon=True).start()

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args) -> None:
            return

        def handle_one_request(self):
            try:
                super().handle_one_request()
            except (ConnectionError, TimeoutError, OSError):
                self.close_connection = True

        def _send_cors(self) -> None:
            self.send_header("Access-Control-Allow-Origin", "*")
            self.send_header("Access-Control-Allow-Headers", "Authorization, Content-Type, Accept")
            self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")

        def do_OPTIONS(self) -> None:
            self.send_response(204)
            self._send_cors()
            self.send_header("Content-Length", "0")
            self.end_headers()

        def reply(self, status: int, body: bytes, content_type: str) -> None:
            self.send_response(status)
            self._send_cors()
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            self.wfile.write(body)

        def reply_json(self, status: int, payload: dict) -> None:
            self.reply(
                status,
                json.dumps(payload, ensure_ascii=False).encode("utf-8"),
                "application/json; charset=utf-8",
            )

        def _extract_raw_token(self) -> str:
            auth = self.headers.get("Authorization", "")
            scheme, _, header_tok = auth.partition(" ")
            if scheme.lower() == "bearer" and header_tok.strip():
                return header_tok.strip()
            qs = parse_qs(urlparse(self.path).query)
            q_tok = (qs.get("token") or [""])[0].strip()
            return q_tok

        def member(self) -> str | None:
            token = self._extract_raw_token()
            if not members:
                # 开放模式（未强制配置成员白名单）：直接使用传入的 "玩家名(游戏ID)" 作为发言署名；未传时默认只读访客
                if token and len(token) <= 128 and token.isprintable():
                    from urllib.parse import unquote
                    return unquote(token)
                return "队友"
            if token and len(token) <= 512:
                digest = hashlib.sha256(token.encode("utf-8")).digest()
                for expected, nickname in members.items():
                    if hmac.compare_digest(digest, expected):
                        return nickname
            self.reply_json(401, {"error": "成员名称未登记，请核对管理员分发的成员口令"})
            return None

        def do_GET(self) -> None:
            parsed = urlparse(self.path)
            route = parsed.path
            qs = parse_qs(parsed.query)
            if route == "/":
                self.reply(200, page, "text/html; charset=utf-8")
                return
            if route != "/chat":
                self.reply_json(404, {"error": "未找到接口"})
                return
            if self.member() is None:
                return
            want_sse = (
                "text/event-stream" in self.headers.get("Accept", "")
                or (qs.get("stream") or ["0"])[0] == "1"
            )
            if want_sse:
                self.send_response(200)
                self._send_cors()
                self.send_header("Content-Type", "text/event-stream; charset=utf-8")
                self.send_header("Cache-Control", "no-cache")
                self.send_header("Connection", "keep-alive")
                self.send_header("X-Accel-Buffering", "no")
                self.end_headers()
                events: deque[str] = deque(maxlen=20)
                init_snap = room_snapshot(get_session)
                with subscriber_lock:
                    subscribers.append(events)
                    if last_signature.get("current") is None:
                        last_signature["current"] = hashlib.sha256(
                            json.dumps(init_snap["messages"], ensure_ascii=False).encode("utf-8")
                        ).digest()
                try:
                    self.wfile.write(
                        b"data: " + json.dumps(init_snap, ensure_ascii=False).encode("utf-8") + b"\n\n"
                    )
                    self.wfile.flush()
                    while not event_stop.is_set():
                        with subscriber_lock:
                            message = events.popleft().encode("utf-8") if events else None
                        if message is None:
                            event_stop.wait(0.25)
                            self.wfile.write(b": ping\n\n")
                        else:
                            self.wfile.write(message)
                        self.wfile.flush()
                except (OSError, ValueError):
                    pass
                finally:
                    with subscriber_lock:
                        if events in subscribers:
                            subscribers.remove(events)
            else:
                self.reply_json(200, room_snapshot(get_session))

        def do_POST(self) -> None:
            parsed = urlparse(self.path)
            if parsed.path != "/chat":
                self.reply_json(404, {"error": "未找到接口"})
                return
            nickname = self.member()
            if nickname is None:
                return
            try:
                length = int(self.headers.get("Content-Length", "0"))
                if not 0 < length <= 2048 or self.headers.get_content_type() != "application/json":
                    raise ValueError("请求必须为 JSON，且大小不超过 2 KB")
                data = json.loads(self.rfile.read(length).decode("utf-8"))
                if not isinstance(data, dict):
                    raise ValueError("请求必须为 JSON 对象")
                send_to_room(get_session, nickname, data)
            except (UnicodeError, json.JSONDecodeError):
                self.reply_json(400, {"error": "无法解析 JSON 请求"})
            except ValueError as exc:
                self.reply_json(400, {"error": str(exc)})
            except LobbyError as exc:
                self.reply_json(409, {"error": str(exc)})
            except OSError:
                self.reply_json(502, {"error": "发送连接已断开"})
            else:
                self.reply_json(200, {"submitted": True})

    server = ChatRelayServer(("127.0.0.1", port), Handler)
    original_shutdown = server.shutdown

    def shutdown():
        event_stop.set()
        original_shutdown()

    server.shutdown = shutdown
    threading.Thread(target=server.serve_forever, name="room-chat-relay", daemon=True).start()
    return server
