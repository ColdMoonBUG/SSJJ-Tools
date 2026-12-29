"""战斗端五层透明无感重连代理 + 爆破回合末主动重连 + 进局自动退房引擎。

职责：
1. Stage-1 预登录保活与断线串行重建（复用同一战斗票据，~400ms 毫秒级续连）；
2. 本地 TCP + UDP(+150) 透明代理桥接官方 SSJJ_BattleClient_Unity.exe（亦支持 headless 纯协议模式）；
3. 重连后转发新 ConnectionId(1000)，拦截重初始化帧 {1,3,12,111,119,125,127,210,216,241,242} 与 2.5s 窗口场景重放包 {38,74,77}，
   补发 23(LoginSucc)/140/3(LoadingSuccess) 与新源端口 UDP P2P Probe(0)，双向改写上行 UDP ConnectionId；
4. Raw LZ4 分片快照双向 SeqId 单调递增平移（消除真服重连 SeqId 归零导致的客户端静默丢包）
   + 玩家实体槽位双射 orig_self_id <-> cur_srv_self_id（消除客户端多 MyPlayer 实体异常）；
5. 爆破模式 (raceType in BOMB_RACE_TYPES) 检测新回合开局信号 (TCP method 62 ClearForNewSection -> method 13 StartNewSection)，
   在对局开始后 1.0 秒主动触发一次无感重连以重置服务端 ~150s 计时器（避免回合末结算重连导致新回合未出生/直接死亡）；
6. 进局完成加载 (LoadingSuccess=3) 后自动发送大厅 leaveRoom 释放房间位置。
"""

from __future__ import annotations

import dataclasses
import os
import random
import select
import socket
import struct
import threading
import time
import zlib
import json as _json
from typing import Any

from .battle_bridge import (
    GAME_CLOSE,
    BattleLaunchConfig,
    encode_unity_proxy,
    launch_unity_battle,
    pre_handshake_battle_server,
    run_battle_proxy_relay,
    skip_fake_login,
    trace_protocol_event,
)
from .codec import (
    battle_apc,
    battle_login_data,
    decode_fields,
    decode_varint,
    encode_varint,
    field_bytes,
    field_varint,
)

# 重连后永久拦截的重初始化包：防止已进图的战斗端触发 GoToBattleLoading(3)、规则重置(1/12)或场景静态表重复 Add
REINIT_DROP_METHODS = frozenset({1, 3, 12, 111, 119, 125, 127, 210, 216, 241, 242})
# 重连后前 2.5s 窗口内额外拦截的场景重放包（如 38 喷漆重放会导致 SceneObjectEntity 主键重复异常）
REINIT_WINDOW_DROP_METHODS = frozenset({38, 74, 77})
# 爆破类回合制模式（2=爆破战, 8=娱乐爆破, 23=鬼魂爆破, 27=赏金爆破, 61=经典爆破, 66=狂欢爆破）
BOMB_RACE_TYPES = frozenset({2, 8, 23, 27, 61, 66})
ROUND_START_RECONNECT_DELAY_SEC = 1.0
ROUND_RECONNECT_COOLDOWN_SEC = 5.0
PROACTIVE_BOMB_ROUND_RECONNECT = os.environ.get(
    "SSJJ_BOMB_ROUND_RECONNECT", "1"
).strip().lower() not in ("0", "false", "no", "off")

# ---- 对局内聊天（协议证据：D:\code\sjsf\docs\协议字典-其它网络面.md §9.1） ----
# 上行 C→S mid 23 UnityProxyData{Type=CALLMSG, Func="sendBattleChatMessage",
#   Params[0]=JSON [{"content":..,"type":"battle_all|battle_team|personal","to":"","toCid":""}]}
#   （type 是字符串，证据 ChatJobSystem.cs:343-364）
# 下行 S→C mid 199 UnityProxyData{Func="packetBattleChatMessage", Params[0]=XML}
UNITY_PROXY_TYPE_CALLMSG = 1
CHAT_TYPE_ALIASES = {
    "battle_all": "battle_all", "all": "battle_all", "1": "battle_all", 1: "battle_all",
    "battle_team": "battle_team", "team": "battle_team", "2": "battle_team", 2: "battle_team",
    "personal": "personal", "3": "personal", 3: "personal",
    "battle_observer_all": "battle_observer_all", "observer": "battle_observer_all",
}
# 大厅聊天 XML type → 战斗端 ChatList 可渲染的 MsgType（ChatJobSystem.cs:264-315）
CHAT_TYPE_FOR_CLIENT = {
    "current": "battle_all",
    "battle_all": "battle_all",
    "battle_team": "battle_team",
    "team": "battle_team",
    "personal": "personal",
    "system": "system",
    "battle_observer_all": "battle_observer_all",
}


def mirror_chat_queue() -> list[dict[str, Any]]:
    """返回最近聊天镜像列表（线程安全快照）。"""
    with _chat_mirror_lock:
        return list(_chat_mirror)


def clear_chat_mirror() -> None:
    """清除本地聊天镜像，供新一轮网页客户端启动时调用。"""
    with _chat_mirror_lock:
        _chat_mirror.clear()


_chat_mirror: list[dict[str, Any]] = []
_chat_mirror_lock = threading.Lock()


def mirror_chat_append(item: dict[str, Any]) -> None:
    with _chat_mirror_lock:
        _chat_mirror.append(item)
        del _chat_mirror[:-100]


def build_send_battle_chat_frame(content: str, chat_type: str = "battle_all", sign: str = "",
                                 to: str = "", to_cid: str = "") -> bytes:
    """构造官方客户端 sendBattleChatMessage 上行帧（mid 23 UnityProxyData）。

    客户端证据 ChatJobSystem.cs:343-364：Params[0] = JSON 数组字符串，
    元素字段 content/type/to/toCid，type 为字符串（"battle_all"/"battle_team"/"personal"）。
    """
    entry: dict[str, Any] = {"content": str(content), "type": str(chat_type)}
    if to:
        entry["to"] = str(to)
    if to_cid:
        entry["toCid"] = str(to_cid)
    payload = _json.dumps([entry], ensure_ascii=False, separators=(",", ":"))
    return encode_unity_proxy("sendBattleChatMessage", sign, [payload.encode("utf-8")])


def parse_packet_chat_xml(raw: str) -> dict[str, Any] | None:
    """解析 mid 199 packetBattleChatMessage XML（客户端解析证据 ChatJobSystem.cs:439-556）。

    属性均为 XML 属性（无 URI 编码），body 为 UTF-8 文本。
    """
    import xml.etree.ElementTree as ET
    try:
        root = ET.fromstring(raw)
    except ET.ParseError:
        return None
    return {
        "sender": str(root.attrib.get("from") or "玩家"),
        "fromCid": str(root.attrib.get("fromCid") or ""),
        "type": str(root.attrib.get("type") or "battle_all"),
        "text": (root.findtext("body") or ""),
    }


def to_int32(val: int) -> int:
    u = int(val) & 0xFFFFFFFF
    return u - 0x100000000 if (u & 0x80000000) else u


def lz4_decompress_block(src: bytes) -> bytes:
    """纯标准库解码 C# LZ4Codec.Decode 使用的 Raw LZ4 Block。"""
    out = bytearray()
    pos = 0
    n = len(src)
    while pos < n:
        token = src[pos]
        pos += 1
        lit_len = token >> 4
        if lit_len == 15:
            while pos < n:
                b = src[pos]
                pos += 1
                lit_len += b
                if b != 255:
                    break
        if pos + lit_len > n:
            raise ValueError("lz4 literal overflow")
        out.extend(src[pos : pos + lit_len])
        pos += lit_len
        if pos >= n:
            break
        if pos + 2 > n:
            raise ValueError("lz4 truncated offset")
        offset = src[pos] | (src[pos + 1] << 8)
        pos += 2
        if offset <= 0 or offset > len(out):
            raise ValueError(f"lz4 invalid offset {offset}")
        match_len = (token & 0x0F) + 4
        if (token & 0x0F) == 15:
            while pos < n:
                b = src[pos]
                pos += 1
                match_len += b
                if b != 255:
                    break
        start = len(out) - offset
        for i in range(match_len):
            out.append(out[start + i])
    return bytes(out)


def lz4_compress_literals(raw: bytes) -> bytes:
    """将任意字节流编码为合法的 Raw LZ4 纯字面量块（零第三方依赖，C# LZ4Codec 原生直解）。"""
    n = len(raw)
    out = bytearray()
    if n < 15:
        out.append(n << 4)
    else:
        out.append(0xF0)
        rem = n - 15
        while rem >= 255:
            out.append(255)
            rem -= 255
        out.append(rem)
    out.extend(raw)
    return bytes(out)


@dataclasses.dataclass
class ParsedSnapshot:
    base_id: int
    server_time: int
    self_id: int
    seq_id: int
    last_cmd: int
    proto_bytes: bytes
    entity_tail: bytes
    prefix5: bytes
    use_lz4: bool


def swap_player_id(pid: int, orig_self: int, cur_srv_self: int) -> int:
    if orig_self <= 0 or cur_srv_self <= 0 or orig_self == cur_srv_self:
        return pid
    if pid == cur_srv_self:
        return orig_self
    if pid == orig_self:
        return cur_srv_self
    return pid


def unpack_snapshot_body(body: bytes) -> ParsedSnapshot:
    if len(body) < 8:
        raise ValueError("short snapshot body")
    prefix5 = body[:5]
    if body[5:8] == b"LZ4":
        use_lz4 = True
        raw = lz4_decompress_block(body[8:])
    else:
        use_lz4 = False
        raw = zlib.decompress(body[5:])

    if len(raw) < 7:
        raise ValueError("short decompressed snapshot")
    hdr_len = struct.unpack(">H", raw[:2])[0]
    proto_end = 2 + hdr_len
    if hdr_len >= 20000 or proto_end > len(raw):
        raise ValueError(f"invalid snapshot header len {hdr_len}")

    pos = 2
    base_v, pos = decode_varint(raw, pos)
    time_v, pos = decode_varint(raw, pos)
    self_v, pos = decode_varint(raw, pos)
    seq_v, pos = decode_varint(raw, pos)
    cmd_v, pos = decode_varint(raw, pos)
    if pos > proto_end:
        raise ValueError("varints overflow snapshot header")

    return ParsedSnapshot(
        base_id=to_int32(base_v),
        server_time=to_int32(time_v),
        self_id=to_int32(self_v),
        seq_id=to_int32(seq_v),
        last_cmd=to_int32(cmd_v),
        proto_bytes=raw[pos:proto_end],
        entity_tail=raw[proto_end:],
        prefix5=prefix5,
        use_lz4=use_lz4,
    )


def pack_entity_chunk(etype: int, payload: bytes) -> bytes:
    plen = len(payload)
    if plen <= 127:
        return encode_varint(plen) + bytes([etype]) + payload
    return encode_varint(plen) + payload + bytes([etype])


def remap_snapshot_proto(proto_bytes: bytes, orig_self: int, cur_srv_self: int) -> bytes:
    """对 SnapshotData 头部的 observer(5)/controlId(9)/deleteIdList(10)/mainCameraId(12) 做双射槽位映射，
    并确保绝不把客户端常驻的 orig_self 放进 DeleteIdList（避免销毁唯一 MyPlayer 实体）。"""
    out = bytearray()
    for f in decode_fields(proto_bytes):
        if f.wire_type == 0 and isinstance(f.value, int):
            val = to_int32(f.value)
            if f.number in (5, 9, 12) and val > 0:
                val = swap_player_id(val, orig_self, cur_srv_self)
            elif f.number == 10:
                val = swap_player_id(val, orig_self, cur_srv_self)
                if orig_self > 0 and val == orig_self:
                    continue
            out += field_varint(f.number, val)
        elif f.wire_type == 2 and isinstance(f.value, bytes):
            out += field_bytes(f.number, f.value)
        elif f.wire_type == 5 and isinstance(f.value, bytes):
            out += encode_varint((f.number << 3) | 5) + f.value
        elif f.wire_type == 1 and isinstance(f.value, bytes):
            out += encode_varint((f.number << 3) | 1) + f.value
    return bytes(out)


def remap_entity_tail_players(tail: bytes, orig_self: int, cur_srv_self: int) -> bytes:
    """对快照实体流中的 PlayerEntityData (etype==1) 执行双射槽位映射 orig_self <-> cur_srv_self。"""
    if orig_self <= 0 or cur_srv_self <= 0 or orig_self == cur_srv_self or not tail:
        return tail
    out = bytearray()
    tpos = 0
    n = len(tail)
    while tpos < n:
        chunk_start = tpos
        plen, tpos = decode_varint(tail, tpos)
        if plen <= 127:
            if tpos + 1 + plen > n:
                out.extend(tail[chunk_start:])
                break
            etype = tail[tpos]
            payload = tail[tpos + 1 : tpos + 1 + plen]
            tpos += 1 + plen
        else:
            if tpos + plen + 1 > n:
                out.extend(tail[chunk_start:])
                break
            payload = tail[tpos : tpos + plen]
            etype = tail[tpos + plen]
            tpos += plen + 1

        if etype == 1 and payload:
            pid_v, id_end = decode_varint(payload, 0)
            pid = to_int32(pid_v)
            mapped = swap_player_id(pid, orig_self, cur_srv_self)
            if mapped != pid:
                new_payload = encode_varint(mapped) + payload[id_end:]
                out.extend(pack_entity_chunk(1, new_payload))
                continue
        out.extend(tail[chunk_start:tpos])
    return bytes(out)


def remap_tcp_player_packet(mid: int, content: bytes, orig_self: int, cur_srv_self: int) -> bytes | None:
    """对含 PlayerId 的下行 TCP 信令 (9 PlayerLogin / 10 PlayerLogout / 6 Kill / 7 BeKill) 同步做槽位双射。"""
    if orig_self <= 0 or cur_srv_self <= 0 or orig_self == cur_srv_self or not content:
        return content
    if mid not in (6, 7, 9, 10):
        return content
    target_tags = {1, 2} if mid == 6 else {1}
    out = bytearray()
    for f in decode_fields(content):
        if f.wire_type == 0 and isinstance(f.value, int) and f.number in target_tags:
            mapped = swap_player_id(to_int32(f.value), orig_self, cur_srv_self)
            if mid == 10 and f.number == 1 and mapped == orig_self:
                return None
            out += field_varint(f.number, mapped)
        elif f.wire_type == 0 and isinstance(f.value, int):
            out += field_varint(f.number, f.value)
        elif f.wire_type == 2 and isinstance(f.value, bytes):
            out += field_bytes(f.number, f.value)
        elif f.wire_type == 5 and isinstance(f.value, bytes):
            out += encode_varint((f.number << 3) | 5) + f.value
        elif f.wire_type == 1 and isinstance(f.value, bytes):
            out += encode_varint((f.number << 3) | 1) + f.value
    return bytes(out)


def pack_raw_snapshot(
    base_id: int,
    server_time: int,
    self_id: int,
    seq_id: int,
    last_cmd: int,
    proto_bytes: bytes,
    entity_tail: bytes,
) -> bytes:
    varints = (
        encode_varint(base_id)
        + encode_varint(server_time)
        + encode_varint(self_id)
        + encode_varint(seq_id)
        + encode_varint(last_cmd)
    )
    hdr_block = varints + proto_bytes
    return struct.pack(">H", len(hdr_block)) + hdr_block + entity_tail


def pack_udp_snapshot_slices(
    raw_snap: bytes,
    slice_seq: int,
    prefix5: bytes,
    use_lz4: bool,
    max_chunk: int = 480,
) -> list[bytes]:
    comp = (b"LZ4" + lz4_compress_literals(raw_snap)) if use_lz4 else zlib.compress(raw_snap)
    body = prefix5 + comp
    chunks = [body[i : i + max_chunk] for i in range(0, len(body), max_chunk)] or [body]
    total = len(chunks)
    packets: list[bytes] = []
    for idx, ch in enumerate(chunks):
        inner = struct.pack(">BiBB", 1, to_int32(slice_seq), total, idx) + ch
        packets.append(struct.pack(">I", len(inner)) + inner)
    return packets


def recv_exact(sock: socket.socket, n: int) -> bytes:
    buf = bytearray()
    while len(buf) < n:
        chunk = sock.recv(n - len(buf))
        if not chunk:
            raise ConnectionError("remote socket EOF")
        buf.extend(chunk)
    return bytes(buf)


def read_apc_frame(sock: socket.socket) -> tuple[int, bytes, bytes]:
    hdr = recv_exact(sock, 4)
    length = struct.unpack(">I", hdr)[0]
    if not 0 < length <= 4 * 1024 * 1024:
        raise ValueError(f"invalid APC frame length: {length}")
    body = recv_exact(sock, length)
    fields = decode_fields(body)
    mid = next((int(f.value) for f in fields if f.number == 1 and isinstance(f.value, int)), 0)
    content = next((f.value for f in fields if f.number == 2 and isinstance(f.value, bytes)), b"")
    return mid, content, hdr + body


def parse_room_race_type(content: bytes) -> int:
    """从战斗服 RoomData (TCP method 12) 提取 Tag 1 (raceType)。"""
    try:
        for f in decode_fields(content):
            if f.number == 1 and f.wire_type == 0 and isinstance(f.value, int):
                return to_int32(f.value)
    except Exception:
        pass
    return 0


def build_loading_success(conn_id: int) -> bytes:
    return battle_apc(3, field_varint(1, to_int32(conn_id)))


def build_udp_p2p_probe(conn_id: int, splice: bool = True, compress: bool = False) -> bytes:
    payload = struct.pack(">iBbb", to_int32(conn_id), 0, int(splice), int(compress))
    return struct.pack(">I", len(payload)) + payload


def pick_free_port_pair(preferred_tcp: int = 28300) -> tuple[int, int]:
    """分配一对本地端口 (tcp_port, tcp_port + 150)，满足战斗端 udp = tcp + 150 约定。"""
    for base in range(preferred_tcp, preferred_tcp + 600, 2):
        udp_port = base + 150
        t_sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        u_sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            t_sock.bind(("127.0.0.1", base))
            u_sock.bind(("127.0.0.1", udp_port))
            return base, udp_port
        except OSError:
            continue
        finally:
            t_sock.close()
            u_sock.close()
    raise RuntimeError("无法分配可用的本地 TCP/UDP(+150) 端口对")


def build_room_info_dict(lobby: Any, room_id: int) -> dict[str, Any]:
    cached_room = getattr(lobby, "channel_rooms", {}).get(room_id) or {}
    room = getattr(lobby, "current_room", None) or cached_room
    ch_id = int(room.get("channelId") or getattr(lobby, "current_channel_id", 0) or (room_id // (1 << 38)) or 0)
    channel = (getattr(lobby, "channels", {}) or {}).get(ch_id, {})
    room_display_id = int(
        room.get("roomDisplayId")
        or cached_room.get("roomDisplayId")
        or (room_id % 10000)
    )
    return {
        "channelName": str(channel.get("name") or ""),
        "channelId": ch_id,
        "roomId": room_display_id,
        "roomName": str(room.get("roomName") or cached_room.get("roomName") or ""),
        "limitNumber": int(room.get("limitNumber") or cached_room.get("limitNumber") or 16),
        "battleType": 0,
    }


def start_stage1_anchor(
    lobby: Any,
    cfg: BattleLaunchConfig,
    room_info: dict[str, Any] | None = None,
    initial_micro_json: str = "",
) -> tuple[socket.socket | None, bool, str, threading.Event | None]:
    """建立并保活 Stage-1 预登录连接（应答 330 心跳与 199 房间信息查询）。"""
    GAME_CLOSE.clear()
    if skip_fake_login():
        return None, True, "跳过 Fake 预登录（SSJJ_SKIP_FAKE_LOGIN）", None

    micro_json = initial_micro_json
    if not micro_json:
        try:
            micro_json = lobby.request_battle_token(battle_flag=1)
        except Exception as exc:
            return None, False, f"loginBattle 异常: {type(exc).__name__}", None
    if not micro_json:
        return None, False, "loginBattle 未返回战斗令牌", None

    sock: socket.socket | None = None
    ok = False
    msg = ""
    for attempt in range(3):
        sock, ok, msg = pre_handshake_battle_server(cfg, micro_json)
        trace_protocol_event(f"stage1 handshake try={attempt + 1} ok={ok}")
        if ok and sock is not None:
            break
        if sock:
            try:
                sock.close()
            except OSError:
                pass
            sock = None
        if attempt < 2:
            time.sleep(0.5)

    if not ok or sock is None:
        return None, False, msg or "Stage-1 预登录失败", None

    rinfo = dict(room_info) if room_info else build_room_info_dict(lobby, cfg.room_id)
    stop_ev = threading.Event()
    threading.Thread(
        target=run_battle_proxy_relay,
        args=(sock, rinfo, cfg.sign, stop_ev),
        kwargs={"on_chat": getattr(lobby, "submit_native_battle_chat", None)},
        daemon=True,
        name="ssjj-stage1-anchor",
    ).start()
    return sock, True, msg, stop_ev


class SeamlessBattleBridge:
    """支持「本地透明代理桥接 Unity 战斗端」与「纯协议直连(headless)」的无感重连引擎。"""

    def __init__(
        self,
        lobby: Any,
        cfg: BattleLaunchConfig,
        *,
        initial_race_type: int = 0,
        room_info: dict[str, Any] | None = None,
        auto_leave_room: bool = True,
        proactive_bomb_reconnect: bool = True,
        verbose: bool = False,
    ) -> None:
        self.lobby = lobby
        self.cfg = cfg
        self.real_host = cfg.battle_server_ip
        self.real_tcp_port = int(cfg.battle_server_tcp_port)
        self.real_udp_port = int(cfg.battle_server_udp_port)

        self.race_type: int = int(initial_race_type or 0)
        self.room_info: dict[str, Any] = dict(room_info) if room_info else build_room_info_dict(lobby, cfg.room_id)
        self.auto_leave_room = bool(auto_leave_room)
        self.proactive_bomb_reconnect = bool(proactive_bomb_reconnect)
        self.verbose = bool(verbose)

        self.stop = threading.Event()
        self.entered_map = threading.Event()
        self.entered_map_ts: float = 0.0
        self.match_ended = False
        self.room_left = False
        self._state_lock = threading.RLock()
        self._down_send_lock = threading.Lock()
        self._reconn_lock = threading.Lock()

        self.stage1_sock: socket.socket | None = None
        self.stage1_stop: threading.Event | None = None
        self.listen_srv: socket.socket | None = None
        self.up_tcp: socket.socket | None = None
        self.up_udp: socket.socket | None = None
        self.down_tcp: socket.socket | None = None
        self.local_udp: socket.socket | None = None
        self.unity_udp_addr: tuple[str, int] | None = None

        self.conn_id: int = 0
        self.last_connect_ts: float = 0.0
        self.reconnect_count: int = 0
        self.proactive_round_reconnects: int = 0
        self.udp_snap_total: int = 0
        self.udp_snap_after_reconn: int = 0
        self.last_snap_ts: float = 0.0
        self.reconn_drain_until: float = 0.0

        self.orig_self_id: int = 0
        self.cur_srv_self_id: int = 0
        self.max_client_seq: int = 0
        self.seq_offset: int = 0
        self._awaiting_reconn_keyframe: bool = False
        self._pending_new_round: bool = False
        self._vote_panel_open: bool = False
        self._slice_buf: dict[int, dict[int, bytes]] = {}
        self._out_slice_seq: int = 0x10000000

        self._cached_login_frame: bytes = self._make_login_frame()
        self._cached_cfg140_frame: bytes | None = None
        self._cached_race_proxy_frame: bytes | None = None

    def _log(self, msg: str) -> None:
        trace_protocol_event(msg)
        if self.verbose:
            try:
                print(msg, flush=True)
            except OSError:
                pass

    @property
    def is_bomb_mode(self) -> bool:
        return self.race_type in BOMB_RACE_TYPES

    def close(self) -> None:
        """停止代理并释放所有本地/上游套接字。"""
        self.stop.set()
        self._close_up_tcp()
        self._close_stage1()
        with self._state_lock:
            socks = [self.listen_srv, self.down_tcp, self.local_udp, self.up_udp]
            self.listen_srv = None
            self.down_tcp = None
            self.local_udp = None
            self.up_udp = None
        for s in socks:
            if s is not None:
                try:
                    s.close()
                except OSError:
                    pass

    def _close_stage1(self) -> None:
        if self.stage1_stop is not None:
            self.stage1_stop.set()
            self.stage1_stop = None
        sock, self.stage1_sock = self.stage1_sock, None
        if sock is not None:
            try:
                sock.close()
            except OSError:
                pass
        GAME_CLOSE.clear()

    def _ensure_stage1(self, refresh_ticket: bool, initial_micro_json: str = "") -> tuple[bool, str]:
        self._close_stage1()
        if refresh_ticket and not self.room_left and getattr(self.lobby, "joined_room", False):
            fresh = None
            for rpc in ("startGame", "reconnectGame"):
                try:
                    fresh = self.lobby.request_rejoin_ticket(timeout=1.5, rpc_name=rpc)
                    if fresh:
                        self._log(f"seamless relink_ticket rpc={rpc}")
                        break
                except Exception:
                    continue
            if fresh:
                self.real_host = str(fresh["serverIp"])
                self.real_tcp_port = int(fresh["serverPort"])
                self.real_udp_port = self.real_tcp_port + 150
                self.cfg.battle_server_ip = self.real_host
                self.cfg.battle_server_tcp_port = self.real_tcp_port
                self.cfg.battle_server_udp_port = self.real_udp_port
                self.cfg.timestamp = str(fresh["timestamp"])
                self.cfg.sign = str(fresh["passwordStr"])
                self._cached_login_frame = self._make_login_frame()

        sock, ok, msg, stop_ev = start_stage1_anchor(
            self.lobby,
            self.cfg,
            room_info=self.room_info,
            initial_micro_json=initial_micro_json,
        )
        if not ok:
            return False, msg
        self.stage1_sock = sock
        self.stage1_stop = stop_ev
        return True, msg

    def _leave_lobby_room_once(self) -> None:
        if not self.auto_leave_room or self.room_left:
            return
        self.room_left = True

        def _do_leave() -> None:
            try:
                if getattr(self.lobby, "joined_room", False):
                    self.lobby.leave_room()
                    self._log(f"seamless auto_left_room room_id={self.cfg.room_id}")
            except Exception as exc:
                self._log(f"seamless auto_leave_room_error={type(exc).__name__}")

        threading.Thread(target=_do_leave, daemon=True, name="ssjj-auto-leave-room").start()

    def send_battle_chat(self, content: str, chat_type: str | int = "battle_all",
                         to: str = "", to_cid: str = "") -> dict[str, Any]:
        """对局内聊天：同时发往战斗服 TCP mid 23 与独立聊天服 Rpg2ChatServer 直连通道。"""
        normalized = CHAT_TYPE_ALIASES.get(chat_type if not isinstance(chat_type, str) else chat_type.strip().lower())
        if normalized is None:
            raise ValueError(f"未知聊天类型: {chat_type}")
        content = str(content or "").strip()
        if not content:
            raise ValueError("聊天内容不能为空")
        if len(content) > 120:
            raise ValueError("聊天内容不能超过120个字符")
        with self._state_lock:
            up = self.up_tcp
        if up is None:
            raise RuntimeError("战斗连接未就绪，无法发送对局聊天")
        frame = build_send_battle_chat_frame(content, normalized, self.cfg.sign, to, to_cid)
        try:
            up.sendall(frame)
        except OSError as exc:
            raise RuntimeError("战斗聊天发送失败（上游连接断开）") from exc
        lobby = getattr(self, "lobby", None)
        if lobby is not None and not getattr(lobby, "joined_room", False):
            send_fn = getattr(lobby, "send_room_chat", None)
            if callable(send_fn):
                try:
                    send_fn(content, channel=normalized, native=True, recipient=to, recipient_id=to_cid)
                except Exception as exc:  # noqa: BLE001
                    self._log(f"battle chat_rpg2_error={type(exc).__name__}")
        self._log(f"battle chat_sent type={normalized} len={len(content)}")
        return {"ok": True, "chatType": normalized}

    def _send_unity_frame(self, frame: bytes) -> None:
        with self._down_send_lock:
            client = self.down_tcp
            if client is None:
                raise ConnectionError("Unity connection is closed")
            client.sendall(frame)

    def relay_chat_to_client(self, raw_xml: str) -> dict[str, Any]:
        """Deliver a lobby server's chat push to the local Unity connection."""
        if (self.down_tcp is None or self.stop.is_set() or self.match_ended
                or not self.entered_map.is_set()):
            return {"ok": False, "skipped": "battle_closed"}
        info = None
        decode = getattr(getattr(self, "lobby", None), "_decode_chat_xml", None)
        if callable(decode):
            try:
                info = decode(raw_xml)
            except Exception:  # noqa: BLE001
                info = None
        if not info:
            info = parse_packet_chat_xml(raw_xml)
        if not info:
            return {"ok": False, "skipped": "unparsable"}
        chat_type = CHAT_TYPE_FOR_CLIENT.get(str(info.get("chatType") or "current"), "battle_all")
        sender = str(info.get("sender") or "玩家")
        cid = str(info.get("fromCid") or "")
        text = str(info.get("text") or "")
        if not text:
            return {"ok": False, "skipped": "empty"}
        lobby = getattr(self, "lobby", None)
        my_ids = lobby._my_char_ids() if (lobby is not None and hasattr(lobby, "_my_char_ids")) else set()
        try:
            cid_int = int(cid) if cid else 0
        except ValueError:
            cid_int = 0
        if cid_int > 0 and cid_int in my_ids:
            sender = "我"
        from xml.sax.saxutils import escape, quoteattr
        xml = (f'<message from={quoteattr(sender)} fromCid="{cid}" to="" '
               f'type="{chat_type}"><body>{escape(text)}</body></message>')
        frame = encode_unity_proxy("packetBattleChatMessage", self.cfg.sign,
                                   [xml.encode("utf-8")], method=199)
        self._send_unity_frame(frame)
        self._log(f"battle_chat unity_forwarded source=lobby type={chat_type} len={len(text)}")
        return {"ok": True}

    def _record_battle_chat(self, raw_xml: str) -> None:
        info = parse_packet_chat_xml(raw_xml)
        if not info:
            return
        mirror_chat_append({"time": time.time(), **info})
        lobby = getattr(self, "lobby", None)
        if lobby is not None:
            try:
                with lobby.lock:
                    lobby.room_chat_messages.append({
                        "type": "battle",
                        "source": "battle-method-199",
                        "raw": raw_xml,
                        "time": time.time(),
                    })
                    del lobby.room_chat_messages[:-200]
            except Exception:  # noqa: BLE001
                pass

    def _make_login_frame(self) -> bytes:
        payload = battle_login_data(
            room_id=self.cfg.room_id,
            user_id=self.cfg.char_id,
            timestamp=self.cfg.timestamp,
            sign=self.cfg.sign,
            login_type=1,
            np_gray=True,
        )
        return battle_apc(2, payload)

    def _rotate_up_udp(self) -> socket.socket:
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.bind(("0.0.0.0", 0))
        sock.settimeout(0.5)
        with self._state_lock:
            old, self.up_udp = self.up_udp, sock
        if old is not None:
            try:
                old.close()
            except OSError:
                pass
        return sock

    def _send_udp_p2p_burst(self, conn_id: int, count: int = 4) -> None:
        with self._state_lock:
            u = self.up_udp
        if u is None:
            return
        probe = build_udp_p2p_probe(conn_id, splice=True, compress=False)
        for i in range(count):
            try:
                u.sendto(probe, (self.real_host, self.real_udp_port))
            except OSError:
                return
            if i + 1 < count:
                time.sleep(0.04)

    def _close_up_tcp(self) -> None:
        with self._state_lock:
            s, self.up_tcp = self.up_tcp, None
        if s is not None:
            try:
                s.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            try:
                s.close()
            except OSError:
                pass

    def force_drop_upstream(self) -> None:
        self._log("[fault] force_drop_upstream")
        self._close_up_tcp()

    def _trigger_proactive_round_start_reconnect(
        self,
        headless: bool,
        delay_sec: float = ROUND_START_RECONNECT_DELAY_SEC,
    ) -> None:
        """爆破模式每回合新开局 (62 ClearForNewSection -> 13 StartNewSection) 后延迟 1.0 秒主动后台重连一次。

        根因：在上一回合结算 (18/19) 的 3 秒冻结期断线重连，服务端执行新回合全员出生重置时连接正处于重握手窗口，
        重连完成后会被服务端按「已开局中途进场」判为本回合死亡观战；改为新回合开局 (13) 满 1 秒（角色已在出生点存活就位、
        处于开局不可移动准备期）再做 ~420ms 无感重连，服务端保留当前回合存活实体并将 ~150s 计时器清零。
        """
        if self.stop.is_set() or self.match_ended or not self.entered_map.is_set():
            return
        if not self.proactive_bomb_reconnect or not self.is_bomb_mode or not PROACTIVE_BOMB_ROUND_RECONNECT:
            return
        now = time.monotonic()
        if (now - self.last_connect_ts) < ROUND_RECONNECT_COOLDOWN_SEC:
            return
        if self._reconn_lock.locked():
            return

        def _worker() -> None:
            if delay_sec > 0:
                time.sleep(delay_sec)
            if self.stop.is_set() or self.match_ended:
                return
            if (time.monotonic() - self.last_connect_ts) < ROUND_RECONNECT_COOLDOWN_SEC:
                return
            self.proactive_round_reconnects += 1
            self.reconnect_upstream("bomb_round_start_1s", headless=headless)

        threading.Thread(target=_worker, daemon=True, name="ssjj-bomb-round-relink").start()

    def _handshake_upstream(self, is_reconnect: bool, headless: bool) -> bool:
        sock = socket.create_connection((self.real_host, self.real_tcp_port), timeout=6.0)
        sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        sock.settimeout(8.0)
        try:
            sock.sendall(self._cached_login_frame)

            new_conn_id: int | None = None
            login_ok = False
            saw_reinit = False
            buffered_init: list[bytes] = []
            deadline = time.monotonic() + 6.0

            while time.monotonic() < deadline:
                wait_sec = 0.45 if new_conn_id is not None else 5.0
                readable, _, _ = select.select([sock], [], [], wait_sec)
                if not readable:
                    if new_conn_id is not None:
                        login_ok = True
                    break

                mid, content, raw_frame = read_apc_frame(sock)
                if mid == 330:
                    sock.sendall(battle_apc(330, b""))
                    continue
                if mid == 12:
                    rt = parse_room_race_type(content)
                    if rt > 0:
                        self.race_type = rt
                if mid == 1000:
                    fields = decode_fields(content)
                    raw_id = next((int(f.value) for f in fields if f.number == 1 and isinstance(f.value, int)), 0)
                    new_conn_id = to_int32(raw_id)
                    if not headless and self.down_tcp is not None:
                        self._send_unity_frame(raw_frame)
                elif mid == 1:
                    fields = decode_fields(content)
                    res = next((int(f.value) for f in fields if f.number == 1 and isinstance(f.value, int)), 0)
                    if res != 1:
                        sock.close()
                        return False
                    if not is_reconnect:
                        buffered_init.append(raw_frame)
                    login_ok = True
                    break
                else:
                    if mid in (3, 12, 44, 127):
                        saw_reinit = True
                    if not is_reconnect:
                        buffered_init.append(raw_frame)
                    elif mid not in REINIT_DROP_METHODS and not headless and self.down_tcp is not None:
                        self._send_unity_frame(raw_frame)

            if not login_ok or new_conn_id is None:
                sock.close()
                return False

            if not is_reconnect and not headless and self.down_tcp is not None:
                for frm in buffered_init:
                    self._send_unity_frame(frm)

            self._rotate_up_udp()
            with self._state_lock:
                self.conn_id = new_conn_id
                self.up_tcp = sock
                self.last_connect_ts = time.monotonic()

            if headless or (is_reconnect and saw_reinit):
                if self._cached_race_proxy_frame:
                    sock.sendall(self._cached_race_proxy_frame)
                sock.sendall(encode_unity_proxy("LoginSucc", self.cfg.sign))
                if self._cached_cfg140_frame:
                    sock.sendall(self._cached_cfg140_frame)
                if headless:
                    sock.sendall(encode_unity_proxy("getRoomInfo", self.cfg.sign))
                sock.sendall(build_loading_success(new_conn_id))
            if is_reconnect or headless:
                self._send_udp_p2p_burst(new_conn_id, count=4)
                if not self.entered_map.is_set():
                    self.entered_map_ts = time.monotonic()
                    self.entered_map.set()
                    should_leave_after_bind = headless
                else:
                    should_leave_after_bind = False
            else:
                should_leave_after_bind = False

            sock.settimeout(15.0)
            if should_leave_after_bind:
                self._leave_lobby_room_once()
            return True
        except Exception as exc:
            self._log(f"seamless handshake_error={type(exc).__name__}:{exc}")
            try:
                sock.close()
            except OSError:
                pass
            return False

    def reconnect_upstream(self, reason: str, headless: bool) -> bool:
        if self.stop.is_set() or self.match_ended:
            return False
        if not self._reconn_lock.acquire(blocking=False):
            return True

        try:
            t0 = time.perf_counter()
            self._close_up_tcp()
            self._close_stage1()
            is_reconn = self.entered_map.is_set()
            if is_reconn:
                with self._state_lock:
                    self._slice_buf.clear()
                    self.seq_offset = self.max_client_seq + 8
                    self._awaiting_reconn_keyframe = True
            time.sleep(0.1)

            for attempt in range(1, 6):
                if self.stop.is_set() or self.match_ended:
                    return False

                # 退房后的纯 Stage-2 直连形态（对齐 restart-ssjj-battleclient.cmd）：
                # 首轮尝试完全不建 Stage-1 锚连接，直接用原票据建 Stage-2 Unity 连接，
                # 此时战斗服不再下发 Stage-1 234 心跳踢线；若直连未通过再回退 Stage-1 + Stage-2。
                if not (is_reconn and self.room_left and attempt == 1):
                    ok_s1, _ = self._ensure_stage1(refresh_ticket=(attempt >= 2))
                    if not ok_s1:
                        time.sleep(min(3.0, 0.3 * attempt))
                        continue

                if self._handshake_upstream(is_reconnect=is_reconn, headless=headless):
                    self.reconnect_count += 1
                    self.udp_snap_after_reconn = 0
                    self.reconn_drain_until = time.monotonic() + 2.5
                    # 重连后服务端不会重发投票关闭信令 (mid 135 VotePanelCloseHandler)，
                    # 若重连前曾弹出投票踢人面板 (mid 133)，主动补发空 135 关闭，防止投票框常驻卡死屏幕。
                    if is_reconn and not headless and self._vote_panel_open and self.down_tcp is not None:
                        try:
                            self._send_unity_frame(battle_apc(135, b""))
                        except OSError:
                            pass
                        self._vote_panel_open = False
                    cost_ms = (time.perf_counter() - t0) * 1000.0
                    self._log(
                        f"seamless relink_ok count={self.reconnect_count} reason={reason} "
                        f"attempt={attempt} ms={cost_ms:.0f} conn_id={self.conn_id} "
                        f"race={self.race_type} self={self.orig_self_id}<->{self.cur_srv_self_id} "
                        f"seq_off={self.seq_offset}"
                    )
                    return True

                delay = min(3.0, 0.3 * (2 ** (attempt - 1))) + random.uniform(0.0, 0.15)
                time.sleep(delay)

            self._log(f"seamless relink_exhausted reason={reason}")
            self.stop.set()
            return False
        finally:
            self._reconn_lock.release()

    def start_unity_session(self, initial_micro_json: str = "") -> dict[str, Any]:
        """非阻塞启动：完成首轮 Stage-1 预登录 + 本地代理端口绑定 + 拉起 Unity 战斗端，后台接管会话。"""
        ok_s1, s1_msg = self._ensure_stage1(refresh_ticket=False, initial_micro_json=initial_micro_json)
        if not ok_s1:
            self.close()
            return {
                "ok": False,
                "error": "战斗服预登录失败，已取消启动",
                "pre_handshake_ok": False,
                "pre_handshake_msg": s1_msg,
            }

        try:
            local_tcp_port, local_udp_port = pick_free_port_pair()
            srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            srv.bind(("127.0.0.1", local_tcp_port))
            srv.listen(2)
            self.listen_srv = srv

            local_udp = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            local_udp.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            local_udp.bind(("127.0.0.1", local_udp_port))
            local_udp.settimeout(0.5)
            self.local_udp = local_udp
        except OSError as exc:
            self.close()
            return {
                "ok": False,
                "error": f"本地无感重连代理端口绑定失败: {exc}",
                "pre_handshake_ok": True,
                "pre_handshake_msg": s1_msg,
            }

        proxy_cfg = dataclasses.replace(
            self.cfg,
            battle_server_ip="127.0.0.1",
            battle_server_tcp_port=local_tcp_port,
            battle_server_udp_port=local_udp_port,
        )
        launched = launch_unity_battle(proxy_cfg)
        if not launched.get("ok"):
            self.close()
            launched["pre_handshake_ok"] = True
            launched["pre_handshake_msg"] = s1_msg
            return launched

        launched["server"] = f"{self.real_host}:{self.real_tcp_port}"
        launched["proxy"] = f"127.0.0.1:{local_tcp_port}"
        launched["pre_handshake_ok"] = True
        launched["pre_handshake_msg"] = s1_msg

        threading.Thread(
            target=self._accept_and_serve_unity,
            args=(srv,),
            daemon=True,
            name="ssjj-seamless-accept",
        ).start()
        return launched

    def _accept_and_serve_unity(self, srv: socket.socket) -> None:
        srv.settimeout(40.0)
        try:
            conn, _ = srv.accept()
        except OSError as exc:
            self._log(f"seamless accept_timeout={type(exc).__name__}")
            self.close()
            return
        finally:
            try:
                srv.close()
            except OSError:
                pass
            if self.listen_srv is srv:
                self.listen_srv = None

        if self.stop.is_set():
            try:
                conn.close()
            except OSError:
                pass
            return

        try:
            conn.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            conn.settimeout(30.0)
            self.down_tcp = conn
            mid, _, raw_login = read_apc_frame(conn)
            if mid == 2:
                self._cached_login_frame = raw_login
            if not self._handshake_upstream(is_reconnect=False, headless=False):
                self._log("seamless initial_upstream_handshake_failed")
                self.close()
                return
        except Exception as exc:
            self._log(f"seamless unity_init_error={type(exc).__name__}")
            self.close()
            return

        threading.Thread(target=self._c2s_tcp_loop, daemon=True, name="ssjj-proxy-c2s-tcp").start()
        threading.Thread(target=self._s2c_tcp_loop, args=(False,), daemon=True, name="ssjj-proxy-s2c-tcp").start()
        threading.Thread(target=self._c2s_udp_loop, daemon=True, name="ssjj-proxy-c2s-udp").start()
        threading.Thread(target=self._s2c_udp_loop, args=(False,), daemon=True, name="ssjj-proxy-s2c-udp").start()

    def run_headless(self, duration: float, inject_drop_sec: float = 0.0) -> int:
        ok_s1, _ = self._ensure_stage1(refresh_ticket=False)
        if not ok_s1:
            return 1
        if not self._handshake_upstream(is_reconnect=False, headless=True):
            return 1

        threading.Thread(target=self._s2c_tcp_loop, args=(True,), daemon=True).start()
        threading.Thread(target=self._s2c_udp_loop, args=(True,), daemon=True).start()

        started = time.monotonic()
        injected = False
        next_p2p = started + 1.0
        while not self.stop.is_set():
            now = time.monotonic()
            elapsed = now - started
            if elapsed >= duration:
                break
            if inject_drop_sec > 0 and not injected and elapsed >= inject_drop_sec and self.udp_snap_total > 0:
                injected = True
                self.force_drop_upstream()
            if now >= next_p2p:
                next_p2p = now + 1.0
                if time.time() - self.last_snap_ts > 1.2 and self.conn_id != 0 and not self._reconn_lock.locked():
                    self._send_udp_p2p_burst(self.conn_id, count=1)
            time.sleep(0.1)

        self.close()
        if inject_drop_sec > 0:
            return 0 if (self.reconnect_count >= 1 and self.udp_snap_after_reconn > 0) else 2
        return 0

    def run_with_unity(self, duration: float = 0.0, inject_drop_sec: float = 0.0) -> int:
        res = self.start_unity_session()
        if not res.get("ok"):
            return 1
        started = time.monotonic()
        injected = False
        while not self.stop.is_set():
            if duration > 0 and (time.monotonic() - started) >= duration:
                break
            if (
                inject_drop_sec > 0
                and not injected
                and self.entered_map.is_set()
                and self.udp_snap_total > 30
                and (time.monotonic() - self.entered_map_ts) >= inject_drop_sec
            ):
                injected = True
                self.force_drop_upstream()
            time.sleep(0.2)
        self.close()
        return 0

    def _c2s_tcp_loop(self) -> None:
        down = self.down_tcp
        if down is None:
            return
        while not self.stop.is_set():
            try:
                mid, content, raw = read_apc_frame(down)
            except socket.timeout:
                continue
            except (OSError, ConnectionError, ValueError):
                self._log("seamless unity_disconnected")
                self.close()
                return

            if mid == 140:
                self._cached_cfg140_frame = raw
            elif mid == 3:
                if not self.entered_map.is_set():
                    self.entered_map_ts = time.monotonic()
                    self.entered_map.set()
                    self._log(f"seamless entered_map race_type={self.race_type} bomb={self.is_bomb_mode}")
                    self._leave_lobby_room_once()
                raw = build_loading_success(self.conn_id)
            elif mid == 23:
                fields = decode_fields(content)
                func_b = next((f.value for f in fields if f.number == 3 and isinstance(f.value, bytes)), b"")
                params_b = [f.value for f in fields if f.number == 4 and isinstance(f.value, bytes)]
                if func_b:
                    func_name = func_b.decode("utf-8", "ignore")
                    if func_name == "GAME_WIN":
                        self.match_ended = True
                    raw = encode_unity_proxy(func_name, self.cfg.sign, params_b)
                    if func_name == "setBattleRaceType":
                        self._cached_race_proxy_frame = raw
                    elif func_name == "sendBattleChatMessage" and params_b and self.stage1_sock is None:
                        # 纯 Stage-2 直连（无 Stage-1 锚连接）时，直接由本地代理将 Unity 按回车发出的
                        # sendBattleChatMessage 转交聊天直连通道，无需再绕经战斗服 Stage-1 回传。
                        submit_fn = getattr(self.lobby, "submit_native_battle_chat", None)
                        if callable(submit_fn):
                            try:
                                submit_fn(params_b[0])
                            except Exception as exc:  # noqa: BLE001
                                self._log(f"battle chat_direct_c2s_error={type(exc).__name__}")
            elif mid == 18:
                # 客户端上行 method 18 = BackLobby（玩家主动退出战局返回大厅）
                self.match_ended = True

            with self._state_lock:
                up = self.up_tcp
            if up is None:
                continue
            try:
                up.sendall(raw)
            except OSError:
                if not self.match_ended:
                    self.reconnect_upstream("c2s_send_fail", headless=False)

    def _s2c_tcp_loop(self, headless: bool) -> None:
        while not self.stop.is_set():
            with self._state_lock:
                up = self.up_tcp
            if up is None:
                time.sleep(0.05)
                continue
            try:
                mid, content, raw = read_apc_frame(up)
            except socket.timeout:
                continue
            except (OSError, ConnectionError, ValueError) as exc:
                if self.stop.is_set() or self.match_ended:
                    return
                self._log(f"seamless s2c_disconnect={type(exc).__name__}")
                self.reconnect_upstream("s2c_disconnect", headless=headless)
                continue

            if mid == 330:
                try:
                    up.sendall(battle_apc(330, b""))
                except OSError:
                    pass
                continue

            if mid == 12 and not self.entered_map.is_set():
                rt = parse_room_race_type(content)
                if rt > 0:
                    self.race_type = rt

            if mid == 5:
                # 下行 method 5 = GameWinDataHandler（整场大局彻底结束，不再重连）
                self.match_ended = True
                self._pending_new_round = False
                self._vote_panel_open = False
            elif mid == 133:
                self._vote_panel_open = True
            elif mid == 135:
                self._vote_panel_open = False
            elif mid in (18, 19, 62) and not self.match_ended:
                # 18/19 小局胜负结算 -> 3.0s 后 62 ClearForNewSection 清理旧回合 -> 紧跟 13 StartNewSection 开启新回合
                self._pending_new_round = True

            is_new_round_start = False
            if mid == 13 and not self.match_ended and self._pending_new_round:
                self._pending_new_round = False
                is_new_round_start = True

            func_b = b""
            if mid == 199:
                # 下行 mid 199 UnityProxyData（S→C）：官方聊天广播镜像 + 原样转发给战斗端
                try:
                    fields = decode_fields(content)
                    func_b = next((f.value for f in fields if f.number == 3 and isinstance(f.value, bytes)), b"")
                    params_b = [f.value for f in fields if f.number == 4 and isinstance(f.value, bytes)]
                    if func_b and func_b.decode("utf-8", "ignore") == "packetBattleChatMessage" and params_b:
                        payload = params_b[0] if isinstance(params_b[0], bytes) else str(params_b[0]).encode()
                        self._log("battle_chat unity_downlink_received")
                        self._record_battle_chat(payload.decode("utf-8", "ignore"))
                except Exception as exc:  # noqa: BLE001
                    self._log(f"battle chat_mirror_error={type(exc).__name__}")

            if self.entered_map.is_set():
                if mid in REINIT_DROP_METHODS:
                    continue
                if mid in REINIT_WINDOW_DROP_METHODS and time.monotonic() < self.reconn_drain_until:
                    continue
                if func_b == b"onGetRoomInfo":
                    continue
                if mid in (6, 7, 9, 10) and self.orig_self_id > 0 and self.cur_srv_self_id > 0:
                    mapped_content = remap_tcp_player_packet(mid, content, self.orig_self_id, self.cur_srv_self_id)
                    if mapped_content is None:
                        continue
                    raw = battle_apc(mid, mapped_content)

            if not headless and self.down_tcp is not None:
                try:
                    self._send_unity_frame(raw)
                except OSError:
                    self.close()
                    return

            if is_new_round_start:
                # 新回合开局 (method 13 StartNewSection) 转发给客户端后，延迟 1.0 秒主动执行一次无感重连
                self._trigger_proactive_round_start_reconnect(headless=headless)

    def _c2s_udp_loop(self) -> None:
        loc_u = self.local_udp
        if loc_u is None:
            return
        while not self.stop.is_set():
            try:
                pkt, addr = loc_u.recvfrom(65535)
            except socket.timeout:
                continue
            except OSError:
                if self.stop.is_set():
                    return
                continue

            self.unity_udp_addr = addr
            if len(pkt) >= 9:
                with self._state_lock:
                    cid = self.conn_id
                    up_u = self.up_udp
                    seq_off = self.seq_offset
                if cid != 0:
                    pkt = pkt[:4] + struct.pack(">i", to_int32(cid)) + pkt[8:]
                if seq_off > 0 and pkt[8] == 2 and len(pkt) >= 22:
                    client_ack = struct.unpack(">i", pkt[18:22])[0]
                    server_ack = max(0, client_ack - seq_off)
                    pkt = pkt[:18] + struct.pack(">i", server_ack) + pkt[22:]
                if up_u is not None:
                    try:
                        up_u.sendto(pkt, (self.real_host, self.real_udp_port))
                    except OSError:
                        pass

    def _s2c_udp_loop(self, headless: bool) -> None:
        while not self.stop.is_set():
            with self._state_lock:
                up_u = self.up_udp
            if up_u is None:
                time.sleep(0.05)
                continue
            try:
                readable, _, _ = select.select([up_u], [], [], 0.2)
            except (OSError, ValueError):
                continue
            if not readable:
                continue
            try:
                pkt, _ = up_u.recvfrom(65535)
            except OSError:
                continue
            if not pkt:
                continue

            self.udp_snap_total += 1
            self.last_snap_ts = time.time()
            if self.reconnect_count > 0:
                self.udp_snap_after_reconn += 1

            if len(pkt) > 11 and pkt[4] == 1:
                slice_seq = struct.unpack(">i", pkt[5:9])[0]
                slice_cnt = pkt[9]
                slice_idx = pkt[10]
                if 0 < slice_cnt <= 32 and slice_idx < slice_cnt:
                    bmap = self._slice_buf.setdefault(slice_seq, {})
                    bmap[slice_idx] = pkt[11:]
                    if len(self._slice_buf) > 24:
                        oldest = next(iter(self._slice_buf))
                        self._slice_buf.pop(oldest, None)
                    if len(bmap) < slice_cnt:
                        if self.seq_offset > 0 or self._awaiting_reconn_keyframe:
                            continue
                        if not headless and self.local_udp is not None and self.unity_udp_addr is not None:
                            try:
                                self.local_udp.sendto(pkt, self.unity_udp_addr)
                            except OSError:
                                pass
                        continue

                    full_body = b"".join(bmap[i] for i in range(slice_cnt))
                    self._slice_buf.pop(slice_seq, None)
                    try:
                        snap = unpack_snapshot_body(full_body)
                    except Exception:
                        if self._awaiting_reconn_keyframe:
                            self._awaiting_reconn_keyframe = False
                        if not headless and self.local_udp is not None and self.unity_udp_addr is not None:
                            try:
                                self.local_udp.sendto(pkt, self.unity_udp_addr)
                            except OSError:
                                pass
                        continue

                    if self._awaiting_reconn_keyframe:
                        if snap.base_id != -1:
                            continue
                        self._awaiting_reconn_keyframe = False
                        if snap.self_id > 0:
                            if self.orig_self_id == 0:
                                self.orig_self_id = snap.self_id
                            self.cur_srv_self_id = snap.self_id
                    elif snap.self_id > 0:
                        if self.orig_self_id == 0:
                            self.orig_self_id = snap.self_id
                            self.cur_srv_self_id = snap.self_id
                        elif self.cur_srv_self_id != snap.self_id:
                            self.cur_srv_self_id = snap.self_id

                    if self.seq_offset == 0 and (self.orig_self_id == self.cur_srv_self_id):
                        srv_seq = snap.seq_id if snap.base_id == -1 else (snap.base_id + snap.seq_id)
                        if srv_seq > self.max_client_seq:
                            self.max_client_seq = srv_seq
                        if not headless and self.local_udp is not None and self.unity_udp_addr is not None:
                            try:
                                self.local_udp.sendto(pkt, self.unity_udp_addr)
                            except OSError:
                                pass
                        continue

                    if snap.base_id == -1:
                        new_base = -1
                        new_seq = snap.seq_id + self.seq_offset
                        client_seq = new_seq
                    else:
                        new_base = snap.base_id + self.seq_offset
                        new_seq = snap.seq_id
                        client_seq = new_base + new_seq
                    if client_seq > self.max_client_seq:
                        self.max_client_seq = client_seq

                    mapped_self = swap_player_id(snap.self_id, self.orig_self_id, self.cur_srv_self_id) if snap.self_id > 0 else 0
                    mapped_proto = remap_snapshot_proto(snap.proto_bytes, self.orig_self_id, self.cur_srv_self_id)
                    mapped_tail = remap_entity_tail_players(snap.entity_tail, self.orig_self_id, self.cur_srv_self_id)

                    rewritten_raw = pack_raw_snapshot(
                        base_id=new_base,
                        server_time=snap.server_time,
                        self_id=mapped_self,
                        seq_id=new_seq,
                        last_cmd=snap.last_cmd,
                        proto_bytes=mapped_proto,
                        entity_tail=mapped_tail,
                    )
                    self._out_slice_seq += 1
                    out_pkts = pack_udp_snapshot_slices(
                        rewritten_raw, self._out_slice_seq, snap.prefix5, snap.use_lz4
                    )
                    if not headless and self.local_udp is not None and self.unity_udp_addr is not None:
                        for opkt in out_pkts:
                            try:
                                self.local_udp.sendto(opkt, self.unity_udp_addr)
                            except OSError:
                                pass
                    continue

            if not headless and self.local_udp is not None and self.unity_udp_addr is not None:
                try:
                    self.local_udp.sendto(pkt, self.unity_udp_addr)
                except OSError:
                    pass
