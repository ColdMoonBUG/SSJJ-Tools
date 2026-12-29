"""Official Unity battle client bridge: Stage-1 pre-login + BootConfigData + CLI launcher."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
import json
import os
from pathlib import Path
import socket
import struct
import subprocess
import select
import threading
import time
from typing import Any

from .codec import (
    base62_encode,
    battle_apc,
    battle_login_data,
    decode_fields,
    field_bytes,
    field_varint,
    parse_battle_frame,
)
from . import gameguard


def _focus_battle_window(pid: int, timeout: float = 25.0) -> None:
    """[已停用] 对战斗端窗口做 Win32 置前会导致 DirectX 初始化阶段闪退（exit 0xFFFFFFFF）。

    保留代码仅作记录，任何路径都不得再调用。
    """
    return None


def _pid_alive_quick(pid: int) -> bool:
    try:
        import ctypes
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        handle = kernel.OpenProcess(0x1000, False, int(pid))
        if not handle:
            return False
        code = ctypes.c_ulong(0)
        try:
            if kernel.GetExitCodeProcess(handle, ctypes.byref(code)):
                return code.value == 259
            return False
        finally:
            kernel.CloseHandle(ctypes.c_void_p(handle))
    except Exception:  # noqa: BLE001
        return True


DEFAULT_BATTLE_ROOTS = (
    Path(r"D:\SSJJ-4399\battle"),
    Path(r"C:\SSJJ-4399\battle"),
    Path(r"D:\Program Files\SSJJ-4399\battle"),
    Path(r"C:\Program Files (x86)\SSJJ-4399\battle"),
)

BATTLE_SUBDIR_FALLBACK = ("5_64", "10_64", "16_64")
DEFAULT_CONFIG_MD5 = "4e7e6b4b42b0d83472d8dae65a13a13c"
DEFAULT_GAME_START_JSON = json.dumps(
    {
        "aceControlSwitch": False,
        "aceModeList": ["2", "3", "19", "130", "41", "51", "106"],
        "pluginReportRuleList": ["2", "42", "53", "3", "9", "6", "14", "19", "27", "36", "51"],
    },
    separators=(",", ":"),
)


# 对局结束信号：服务器在 Stage-1(UnityProxy/199) 上发 func='GAME_CLOSE' 表示
# 本场战斗结束（实测 elapsed≈119s = 变异战一局长度）。收到后必须结束会话，
# 绝不能再重连 —— 服务端已关会话，重连必被拒，战斗端会卡在"断线重连"界面。
GAME_CLOSE = threading.Event()


def trace_protocol_event(event: str) -> None:
    """Record protocol state without account names, tickets, keys or payload bodies."""
    try:
        root = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local")
        folder = root / "ssjj-toolbox"
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / "local_client_protocol.log"
        if path.exists() and path.stat().st_size > 2 * 1024 * 1024:
            path.replace(folder / "local_client_protocol.previous.log")
        with path.open("a", encoding="utf-8") as log:
            log.write(f"{datetime.now():%Y-%m-%d %H:%M:%S.%f} {event}\n")
    except OSError:
        pass


@dataclass
class BattleLaunchConfig:
    """Exact schema matching NetData.BootConfigData in SSJJ.Contract.dll."""

    resource_base: str
    battle_server_ip: str
    battle_server_tcp_port: int
    battle_server_udp_port: int
    room_id: int
    user_id: int
    char_id: int
    timestamp: str
    sign: str
    server_id: int = 5
    external_url: str = ""
    platform: str = "4399"
    game_start_count: int = 1
    is_direct_proxy: bool = False
    client_debug: bool = False
    stat_url: str = ""
    login_id: int = 9           # Tag 17: Int32 (MUST be varint!)
    generate_id: int = 1        # Tag 18: Int32 (operatorId)
    is_global_server: bool = False
    scene_tcp_proxy: str = ""
    is_plugin_report_enable: bool = False
    sign_file_name: str = ""
    window_mode: str = "borderless"  # Tag 23: String
    game_engine: str = ""            # Tag 24: String (omitted by official launcher)
    is_new_player: str = "false"     # Tag 25: String
    speech_control_close: bool = True
    hall_mode_rule_id: int = 1
    effect_is_open: bool = True
    pvp_effect_type: int = 0
    pvp_effect_color: int = 0
    pve_effect_type: int = 1
    pve_effect_color: int = 0
    self_kill_icons: list[str] = field(default_factory=list)
    game_start_json_attribute: str = DEFAULT_GAME_START_JSON
    use_d3d11: bool = True  # Local launch flag; not a BootConfigData field.


def encode_boot_config(cfg: BattleLaunchConfig) -> bytes:
    """Serialize NetData.BootConfigData using exact ProtoBuf wire types from SSJJ.Contract.dll."""
    res_base = cfg.resource_base
    if res_base and not res_base.endswith("/"):
        res_base += "/"

    out = bytearray()
    if res_base:
        out += field_bytes(1, res_base)
    if cfg.battle_server_ip:
        out += field_bytes(2, cfg.battle_server_ip)
    if cfg.battle_server_tcp_port:
        out += field_varint(3, int(cfg.battle_server_tcp_port))
    if cfg.battle_server_udp_port:
        out += field_varint(4, int(cfg.battle_server_udp_port))
    if cfg.room_id:
        out += field_varint(5, int(cfg.room_id))
    if cfg.user_id:
        out += field_varint(6, int(cfg.user_id))
    if cfg.char_id:
        out += field_varint(7, int(cfg.char_id))
    if cfg.timestamp:
        out += field_bytes(8, str(cfg.timestamp))
    if cfg.sign:
        out += field_bytes(9, str(cfg.sign))
    if cfg.server_id:
        out += field_varint(10, int(cfg.server_id))
    if cfg.external_url:
        out += field_bytes(11, cfg.external_url)
    if cfg.platform:
        out += field_bytes(12, cfg.platform)
    if cfg.game_start_count:
        out += field_varint(13, int(cfg.game_start_count))
    if cfg.is_direct_proxy:
        out += field_varint(14, 1)
    if cfg.client_debug:
        out += field_varint(15, 1)
    if cfg.stat_url:
        out += field_bytes(16, cfg.stat_url)
    # Tag 17 & 18 MUST be Int32 varints!
    out += field_varint(17, int(cfg.login_id))
    out += field_varint(18, int(cfg.generate_id))
    if cfg.is_global_server:
        out += field_varint(19, 1)
    if cfg.scene_tcp_proxy:
        out += field_bytes(20, cfg.scene_tcp_proxy)
    out += field_varint(21, 1 if cfg.is_plugin_report_enable else 0)
    if cfg.sign_file_name:
        out += field_bytes(22, cfg.sign_file_name)
    # Tag 23, 24, 25 MUST be length-delimited Strings!
    if cfg.window_mode:
        out += field_bytes(23, str(cfg.window_mode))
    if cfg.game_engine:
        out += field_bytes(24, str(cfg.game_engine))
    if cfg.is_new_player:
        out += field_bytes(25, str(cfg.is_new_player))
    out += field_varint(26, 1 if cfg.speech_control_close else 0)
    out += field_varint(27, int(cfg.hall_mode_rule_id))
    out += field_varint(28, 1 if cfg.effect_is_open else 0)
    out += field_varint(29, int(cfg.pvp_effect_type))
    out += field_varint(30, int(cfg.pvp_effect_color))
    out += field_varint(31, int(cfg.pve_effect_type))
    out += field_varint(32, int(cfg.pve_effect_color))
    if len(cfg.self_kill_icons) >= 4:
        for idx, tag in enumerate((33, 34, 35, 36)):
            if cfg.self_kill_icons[idx]:
                out += field_bytes(tag, str(cfg.self_kill_icons[idx]))
    if cfg.game_start_json_attribute:
        out += field_bytes(37, cfg.game_start_json_attribute)
    return bytes(out)


def encode_launch_arg(cfg: BattleLaunchConfig) -> str:
    """Return the official `--la` Base62 string expected by SSJJ_BattleClient_Unity.exe."""
    return base62_encode(encode_boot_config(cfg))


def find_unity_battle_exe(
    custom_path: str | Path | None = None,
    server_id: int | None = None,
    login_id: int | None = None,
) -> Path | None:
    """Locate the matching installed official SSJJ_BattleClient_Unity.exe (e.g. 5_64 for s5)."""
    if custom_path:
        p = Path(custom_path)
        if p.is_file():
            return p
        if p.is_dir():
            cand = p / "SSJJ_BattleClient_Unity.exe"
            if cand.is_file():
                return cand

    env_path = os.environ.get("SSJJ_BATTLE_EXE", "").strip()
    if env_path:
        p = Path(env_path)
        if p.is_file():
            return p

    preferred: list[str] = []
    if server_id and server_id > 0:
        preferred.append(f"{server_id}_64")
    if login_id and login_id > 0:
        preferred.append(f"{login_id}_64")
    for sub in BATTLE_SUBDIR_FALLBACK:
        if sub not in preferred:
            preferred.append(sub)

    for root in DEFAULT_BATTLE_ROOTS:
        if not root.is_dir():
            continue
        for sub in preferred:
            cand = root / sub / "SSJJ_BattleClient_Unity.exe"
            if cand.is_file():
                return cand
        for cand in sorted(root.glob("*/SSJJ_BattleClient_Unity.exe")):
            if cand.is_file():
                return cand
    return None


def find_preload_dir() -> str:
    local_app = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
    cand = Path(local_app) / "Wooduan" / "Preload"
    return str(cand)


def _env_flag(name: str, default: bool) -> bool:
    """实验开关：SSJJ_* 环境变量，1/true/yes/on 为真。"""
    raw = os.environ.get(name)
    if raw is None or not raw.strip():
        return default
    return raw.strip().lower() in ("1", "true", "yes", "on")


def _env_int(name: str, default: int) -> int:
    try:
        return int(os.environ.get(name) or default)
    except (TypeError, ValueError):
        return default


def _flag_file(name: str) -> bool:
    """运行中可切换的开关文件：%LOCALAPPDATA%/ssjj-toolbox/<name> 存在即开。

    这样能在同一个大厅会话里做「第一次正常进 / 第二次跳过 Fake」的对照，
    不用重启客户端（环境变量只有进程启动时读一次）。
    """
    try:
        root = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local")
        return (root / "ssjj-toolbox" / name).exists()
    except OSError:
        return False


def _flag_value(name: str, env_name: str, default: int) -> int:
    """数值开关：环境变量优先，其次同目录同名文件的内容。"""
    raw = os.environ.get(env_name)
    if raw is None or not str(raw).strip():
        try:
            root = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local")
            path = root / "ssjj-toolbox" / name
            if path.exists():
                raw = path.read_text(encoding="utf-8").strip()
        except OSError:
            raw = None
    try:
        return int(str(raw or default).strip())
    except (TypeError, ValueError):
        return default


def np_gray() -> bool:
    """Stage-1 登录包 #202：这条连接是否声明「已启用 NP」。

    官方 FakeGameNetworkStack 从不设置它；这里做成可开，用来验证服务端
    是不是按“自报能力”决定发不发 234。热切换：np_gray.txt 存在即开。
    """
    return _env_flag("SSJJ_NP_GRAY", False) or _flag_file("np_gray.txt")


def battle_login_type() -> int:
    """Stage-1 登录包 #200。0=Flash / 1=Unity / 2=Fake（默认）。

    热切换：%LOCALAPPDATA%\\ssjj-toolbox\\login_type.txt 写数字。
    """
    return _flag_value("login_type.txt", "SSJJ_BATTLE_LOGIN_TYPE", 2)


def np_open() -> int:
    """战斗端 -npopen。默认 1；写 np_open.txt=0 关掉。

    注意它同时决定 Unity 登录包的 NpGray（ConnectToServerUtility 里
    NpGray = GameBootConfig.NpOpen）。
    """
    return _flag_value("np_open.txt", "SSJJ_NP_OPEN", 1)


def leave_room_after_ms() -> int:
    """进局后多少毫秒发 leaveRoom（0=不发）。热切换
    %LOCALAPPDATA%\\ssjj-toolbox\\leave_room_after_ms.txt。"""
    return _flag_value("leave_room_after_ms.txt", "SSJJ_LEAVE_ROOM_AFTER_MS", 0)


def skip_fake_login() -> bool:
    """跳过 Fake 预登录：只有 Unity 连接，没有 Stage-1。

    两种用法：
      1) 冷启动就跳 —— 服务端 50ms 直接断链（实测，没用）。
      2) 「先进一遍、退出来、再进一遍」的第二遍 —— 服务端还留着上一轮的
         战斗上下文，这时可能被接纳，正是传闻里「离线登录」的形态。
    运行中切换：新建/删除 %LOCALAPPDATA%\\ssjj-toolbox\\skip_fake_login.txt。
    """
    return _env_flag("SSJJ_SKIP_FAKE_LOGIN", False) or _flag_file("skip_fake_login.txt")


def pre_handshake_battle_server(
    cfg: BattleLaunchConfig,
    micro_json: str,
    timeout: float = 5.0,
) -> tuple[socket.socket | None, bool, str]:
    """Perform Stage-1 FakeGameNetworkStack login (LoginDataType.Fake = 2) before launching Unity.

    Mirrors FakeGameNetworkStack.connect + FakeCallbackLoginHandler in Assembly-CSharp.dll:
    sends method 2 with #100=SceneHost, #101=ScenePort, #200=2, #201=microJsonKey, #202=1,
    waits for method 1 (CallBackLoginData #1=1), and returns the live socket so the battle
    session stays registered while Unity boots and connects with LoginDataType.Unity = 1.

    实验开关（默认值 = 当前已实测可用的行为）：
      SSJJ_BATTLE_LOGIN_TYPE  默认 2（Fake）；设 1 = 直接按 Unity 登录
      SSJJ_NP_GRAY            默认 0；设 1 = 让这条连接声明「已启用 NP」
    """
    payload = battle_login_data(
        room_id=cfg.room_id,
        user_id=cfg.char_id,
        timestamp=cfg.timestamp,
        sign=cfg.sign,
        login_type=battle_login_type(),
        # FakeGameNetworkStack.connect never sets NpGray; only Unity login does.
        np_gray=np_gray(),
        scene_host=cfg.battle_server_ip,
        scene_port=cfg.battle_server_tcp_port,
        additional_json=micro_json,
    )
    frame = battle_apc(2, payload)
    sock: socket.socket | None = None
    try:
        trace_protocol_event("stage1 connect")
        sock = socket.create_connection(
            (cfg.battle_server_ip, int(cfg.battle_server_tcp_port)),
            timeout=timeout,
        )
        sock.settimeout(timeout)
        sock.sendall(frame)
        # Read reply frames: 4B big-endian len + APC protobuf (1=methodId, 2=content).
        # BattleServer sends method 1000 (ConnectionID) first and method 1 (CallBackLoginData) second.
        #
        # login_type=0（Flash）走的是另一条握手：实测回的是 1000 / 12 / 3(LoadingSuccess) / 44，
        # 没有 method=1。SSJJ_ACCEPT_LOADING_SUCCESS=1 时把 LoadingSuccess 也当成受理，
        # 保持这条连接不当场放弃 —— 用来验证 Flash 类型的连接上还发不发 234。
        accept_loading = _env_flag("SSJJ_ACCEPT_LOADING_SUCCESS", False) or \
            _flag_file("accept_loading_success.txt")
        saw_loading_success = False
        for attempt in range(8):
            if attempt > 0:
                readable, _, _ = select.select([sock], [], [], min(timeout, 0.8))
                if not readable:
                    break
            hdr = _recv_exact(sock, 4)
            body_len = struct.unpack(">I", hdr)[0]
            if not 0 < body_len <= 65536:
                break
            body = _recv_exact(sock, body_len)
            apc_fields = decode_fields(body)
            method_id = next((f.value for f in apc_fields if f.number == 1), None)
            trace_protocol_event(f"stage1 recv method={method_id}")
            content = next((f.value for f in apc_fields if f.number == 2 and isinstance(f.value, bytes)), b"")
            if method_id == 3:
                saw_loading_success = True
            if method_id == 1:
                inner = decode_fields(content) if content else []
                res_ok = any(f.number == 1 and f.value == 1 for f in inner)
                trace_protocol_event(f"stage1 login_ok={res_ok}")
                return sock, res_ok, f"Stage-1 CallBackLoginData res={res_ok}"
        if accept_loading and saw_loading_success and sock:
            trace_protocol_event("stage1 accept_loading_success")
            return sock, True, "Stage-1 LoadingSuccess（Flash 流程受理）"
        trace_protocol_event("stage1 login_reply_missing")
        return sock, False, "Stage-1 login reply missing"
    except Exception as exc:
        trace_protocol_event(f"stage1 error={type(exc).__name__}")
        if sock:
            try:
                sock.close()
            except OSError:
                pass
        return None, False, f"Stage-1 warning: {exc}"


def _recv_exact(sock: socket.socket, n: int) -> bytes:
    buf = bytearray()
    while len(buf) < n:
        chunk = sock.recv(n - len(buf))
        if not chunk:
            raise ConnectionError("battle server closed Stage-1 socket")
        buf.extend(chunk)
    return bytes(buf)


def encode_unity_proxy(func: str, key: str, params: list[bytes] | None = None,
                       method: int = 23) -> bytes:
    """NetData.UnityProxyData: Type=1 (CALLMSG), Key, Func, repeated Params.

    method=23 为客户端→服务器上报；method=199 为服务器→客户端下发
    （UnityProxyHandler.MethodId()==199，战斗端只认 199 上的 packetBattleChatMessage）。
    """
    payload = bytearray(field_varint(1, 1))
    payload += field_bytes(2, key)
    payload += field_bytes(3, func)
    for param in params or []:
        payload += field_bytes(4, param)
    return battle_apc(method, bytes(payload))


def handle_battle_proxy_frame(sock: socket.socket, frame: bytes,
                              room_info: dict[str, Any], key: str) -> bool:
    """Answer Unity lookups normally handled by the official Flash lobby."""
    method, content = parse_battle_frame(frame)
    if method != 199:
        return False
    fields = decode_fields(content)
    values = {f.number: f.value for f in fields if f.number in (1, 2, 3, 4)}
    func = values.get(3, b"")
    req_key = values.get(2, b"")
    if values.get(1) != 1:
        return False
    if key and req_key and req_key != key.encode("utf-8"):
        return False
    if func == b"getRoomInfo":
        response = json.dumps(room_info, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        sock.sendall(encode_unity_proxy("onGetRoomInfo", key, [response]))
        return True
    if func == b"getFriendlyFlag" and isinstance(values.get(4), bytes):
        try:
            request = json.loads(values[4])
            cid = int(request["Cid"])
        except (ValueError, TypeError, KeyError, json.JSONDecodeError):
            return False
        # The standalone lobby has no verified social relationship cache yet.
        # The official Flash command returns false for an unknown relationship.
        response = json.dumps({"Friendly": False, "Cid": cid,
                               "PlayerName": request.get("PlayerName", "")},
                              ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        sock.sendall(encode_unity_proxy("onGetFriendlyFlag", key, [response]))
        return True
    return False


def _close_quietly(sock: socket.socket, tag: str) -> None:
    try:
        sock.shutdown(socket.SHUT_RDWR)
    except OSError:
        pass
    try:
        sock.close()
    except OSError:
        pass
    trace_protocol_event(f"stage1 offline_close tag={tag}")


def run_battle_proxy_relay(sock: socket.socket, room_info: dict[str, Any],
                           key: str, stop: threading.Event, *, on_chat=None) -> None:
    """Keep the Fake lobby socket responsive while the official battle exe runs.

    「离线登录」实验：SSJJ_OFFLINE_AFTER_MS=N 时，进局 N 毫秒后主动关掉 Stage-1
    连接、只留战斗端。服务端侧看到的是「大厅已离线」，而 234 只发给这条连接，
    所以理论上不会再被那套心跳踢。用来看服务端到底按大厅会话还是按战斗会话判定。
    """
    started = datetime.now()
    end_reason = "stop_requested"
    offline_ms = _flag_value("offline_after_ms.txt", "SSJJ_OFFLINE_AFTER_MS", 0)
    if offline_ms > 0:
        timer = threading.Timer(offline_ms / 1000.0, _close_quietly, (sock, "offline"))
        timer.daemon = True
        timer.start()
        trace_protocol_event(f"stage1 offline_after_ms={offline_ms}")
    trace_protocol_event("stage1 relay_start")
    try:
        sock.settimeout(15.0)
        while not stop.is_set():
            readable, _, _ = select.select([sock], [], [], 1.0)
            if not readable:
                continue
            hdr = _recv_exact(sock, 4)
            length = struct.unpack(">I", hdr)[0]
            if not 0 < length <= 4 * 1024 * 1024:
                end_reason = "invalid_frame_length"
                break
            frame = hdr + _recv_exact(sock, length)
            method, content = parse_battle_frame(frame)
            # 心跳应答：method=330（len=3，空 body）是 Stage-1 的保活心跳，
            # 每 ~60s 一次（实测 t=57s / t=117s）。**必须回**，否则第二次心跳后
            # 约 2 秒服务器就发 GAME_CLOSE(res=false) 并断开 Stage-1 →
            # 整场战斗被清理（这就是「约 108~119 秒固定断/卡在断线重连」的真因）。
            if method == 330:
                try:
                    sock.sendall(battle_apc(330, b""))
                    trace_protocol_event(
                        f"stage1 330 heartbeat t={int((datetime.now() - started).total_seconds())}s → replied")
                except OSError:
                    pass
                if os.environ.get("SSJJ_STAGE1_DUMP") == "1":
                    trace_protocol_event(
                        f"stage1 RAW t={int((datetime.now() - started).total_seconds())}s "
                        f"method=330 len={length} body={content[:96].hex()}")
                continue
            # 全量取证（SSJJ_STAGE1_DUMP=1 时开启）：记录 Stage-1 收到的每一帧，
            # 用来定位「服务器约 108~119s 发 GAME_CLOSE 前到底在等什么」。
            if os.environ.get("SSJJ_STAGE1_DUMP") == "1":
                trace_protocol_event(
                    f"stage1 RAW t={int((datetime.now() - started).total_seconds())}s "
                    f"method={method} len={length} body={content[:96].hex()}")
            if method == gameguard.METHOD_GAMEGUARD:
                # 90 秒那一发 GameGuard 心跳：默认只取证，SSJJ_GG_MODE 决定要不要应答。
                action = gameguard.handle(sock, content)
                trace_protocol_event(f"stage1 {action}")
                continue
            handled = handle_battle_proxy_frame(sock, frame, room_info, key)
            if method == 199:
                func = next((f.value for f in decode_fields(content) if f.number == 3), b"")
                name = func.decode("ascii", "ignore") if isinstance(func, bytes) else str(func)
                if name == "sendBattleChatMessage":
                    try:
                        payload = next(f.value for f in decode_fields(content)
                                       if f.number == 4 and isinstance(f.value, bytes))
                        trace_protocol_event("battle_chat stage1_received")
                        if on_chat is not None:
                            on_chat(payload)
                        else:
                            trace_protocol_event("battle_chat stage1_no_handler")
                    except (StopIteration, ValueError, TypeError, OSError, RuntimeError) as exc:
                        trace_protocol_event(f"battle_chat stage1_error={type(exc).__name__}")
                    continue
                known = name if name in (
                    "getRoomInfo", "getFriendlyFlag", "LoginSucc",
                    "setBattleRaceType", "getConfig") else "other"
                # 对局结束：服务器发 GAME_CLOSE，置事件让上层干净收尾（不重连）。
                if name == "GAME_CLOSE":
                    GAME_CLOSE.set()
                    trace_protocol_event("stage1 GAME_CLOSE detected → 对局结束，停止重连")
                    continue
                # 未知请求必须原样记录名字：服务器发来后不应答就会断 Stage-1（会话锚），
                # 导致整场战斗被清理（实测 30s/113~120s 固定断的真因）。
                if known == "other":
                    args = next((f.value for f in decode_fields(content) if f.number == 4), b"")
                    trace_protocol_event(
                        f"stage1 proxy=OTHER func={name!r} handled={handled} args={args[:120]!r}")
                else:
                    trace_protocol_event(f"stage1 proxy={known} handled={handled}")
            else:
                hexdump = content[:60].hex() if content else ""
                trace_protocol_event(f"stage1 recv method={method} len={length} body={hexdump}")
    except (OSError, ConnectionError, ValueError) as exc:
        end_reason = "peer_closed" if isinstance(exc, ConnectionError) else type(exc).__name__
        trace_protocol_event(f"stage1 relay_error={type(exc).__name__}")
    finally:
        trace_protocol_event(f"stage1 relay_end elapsed_s={int((datetime.now() - started).total_seconds())} reason={end_reason} stop_requested={stop.is_set()}")


def build_unity_command(exe: Path, cfg: BattleLaunchConfig,
                        use_d3d11: bool | None = None) -> list[str]:
    """Build the exact 16-arg official command line verified from 5_64/10_64 debug.log."""
    la_token = encode_launch_arg(cfg)
    cmd = [str(exe)]
    if (cfg.use_d3d11 if use_d3d11 is None else use_d3d11):
        cmd.append("-force-d3d11")
    cmd.extend([
        "-configrevise", "0",
        "-configmd5", DEFAULT_CONFIG_MD5,
        # 官方永远是 1。写 np_open.txt=0 可以让战斗端完全不初始化 nProtect，
        # 同时 Unity 登录包的 NpGray 也会跟着变 false（ConnectToServerUtility 里同源）。
        "-npopen", str(np_open()),
        "-window-mode", cfg.window_mode or "borderless",
        "--la", la_token,
        "--ua", "wd",
        "--preload_dir", find_preload_dir(),
    ])
    return cmd


def ensure_proxy_deployed(battle_dir=None) -> str:
    """拉起战斗端前确保代理 DLL 就位。

    代理加载后会把自身改名成 `.hid.dat` 隐藏，工具箱清理时又会删掉它；
    本地客户端不像工具箱那样每次重新部署，所以之前每局都是裸跑 ——
    注入载荷（含 234 中继 GGRelay）完全没加载，relay 模式必然 no_pipe。
    """
    try:
        from risk import proxy  # 延迟导入：没有 risk 模块时不影响启动
    except Exception:
        return "risk_module_unavailable"
    try:
        if battle_dir is not None and proxy.deployed():
            return "already"
        result = proxy.install(dirs=[str(battle_dir)] if battle_dir else None)
        ok = bool(result and result[0])
        return "installed" if ok else "install_failed"
    except Exception as exc:  # noqa: BLE001
        return "error:" + type(exc).__name__


def launch_unity_battle(
    cfg: BattleLaunchConfig,
    exe_path: str | Path | None = None,
    use_d3d11: bool | None = None,
    dry_run: bool = False,
) -> dict[str, Any]:
    """Launch the official Unity battle client with exact official CLI flags & BootConfigData."""
    exe = find_unity_battle_exe(
        exe_path,
        server_id=cfg.server_id,
        login_id=cfg.login_id,
    )
    if not exe:
        return {
            "ok": False,
            "error": "未找到官方战斗客户端 SSJJ_BattleClient_Unity.exe（请确认 D:\\SSJJ-4399\\battle 已安装）",
        }
    cmd = build_unity_command(exe, cfg, use_d3d11=use_d3d11)
    if dry_run:
        return {
            "ok": True,
            "dry_run": True,
            "exe": str(exe),
            "cwd": str(exe.parent),
            "server": f"{cfg.battle_server_ip}:{cfg.battle_server_tcp_port}",
            "room_id": cfg.room_id,
            "arg_count": len(cmd),
        }
    # 拉起之前确保代理 DLL 就位：代理加载后会改名成 .hid.dat 自我隐藏，
    # 工具箱清理又会删掉它；不重新部署的话这一局就是裸跑，注入载荷（含 234 中继）全部失效。
    deployed = ensure_proxy_deployed(exe.parent)
    trace_protocol_event(f"battle proxy_deploy={deployed}")

    proc = subprocess.Popen(cmd, cwd=str(exe.parent))
    threading.Thread(target=_watch_battle_process, args=(proc,), daemon=True,
                     name="ssjj-battle-exit-watch").start()
    threading.Thread(target=_probe_gg_modules, args=(proc.pid,), daemon=True,
                     name="ssjj-gg-module-probe").start()
    # 注意：不要对战斗端窗口做任何 Win32 置前/样式操作 —— 官方客户端在 DirectX
    # 初始化阶段被打断会当场闪退（exit 0xFFFFFFFF，实测 elapsed_s≈10s 与窗口出现
    # 时机完全吻合，sjsf 历史摘要有同类结论）。
    return {
        "ok": True,
        "pid": proc.pid,
        "exe": str(exe),
        "server": f"{cfg.battle_server_ip}:{cfg.battle_server_tcp_port}",
        "room_id": cfg.room_id,
    }


def _probe_gg_modules(pid: int, rounds: int = 24, interval: float = 5.0) -> None:
    """进局后持续探测战斗进程里有没有被注入 npgg / GameMon 相关模块。

    之前只在载荷初始化那一瞬间读过一次（太早），这里改成整局轮询，
    用来判断「服务端判死」到底是不是因为我们的进程里根本没有 nProtect。
    """
    import ctypes
    import time
    from ctypes import wintypes

    PROCESS_QUERY_INFORMATION = 0x0400
    PROCESS_VM_READ = 0x0010
    LIST_MODULES_ALL = 0x03
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    psapi = ctypes.WinDLL("psapi", use_last_error=True)

    k32.OpenProcess.restype = wintypes.HANDLE
    k32.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
    psapi.EnumProcessModulesEx.argtypes = (wintypes.HANDLE, ctypes.POINTER(wintypes.HMODULE),
                                           wintypes.DWORD, ctypes.POINTER(wintypes.DWORD),
                                           wintypes.DWORD)
    psapi.GetModuleBaseNameW.argtypes = (wintypes.HANDLE, wintypes.HMODULE,
                                         wintypes.LPWSTR, wintypes.DWORD)

    seen: set[str] = set()
    for i in range(rounds):
        time.sleep(interval)
        h = k32.OpenProcess(PROCESS_QUERY_INFORMATION | PROCESS_VM_READ, False, pid)
        if not h:
            trace_protocol_event("gg_probe open_failed")
            return
        try:
            arr = (wintypes.HMODULE * 2048)()
            need = wintypes.DWORD()
            if not psapi.EnumProcessModulesEx(h, arr, ctypes.sizeof(arr), ctypes.byref(need),
                                              LIST_MODULES_ALL):
                trace_protocol_event("gg_probe enum_failed")
                return
            buf = ctypes.create_unicode_buffer(260)
            for m in arr[: need.value // ctypes.sizeof(wintypes.HMODULE)]:
                if psapi.GetModuleBaseNameW(h, m, buf, 260):
                    name = buf.value.lower()
                    if any(k in name for k in ("npgg", "gamemon", "npsc", "npgmup")):
                        seen.add(buf.value)
            trace_protocol_event(
                "gg_probe t=%ds npgg=%s" % (int((i + 1) * interval),
                                            ",".join(sorted(seen)) if seen else "none"))
        finally:
            k32.CloseHandle(h)


def _watch_battle_process(proc: subprocess.Popen[Any]) -> None:
    """Log only process lifetime and exit code for disconnect correlation."""
    started = datetime.now()
    try:
        exit_code = proc.wait()
        elapsed = int((datetime.now() - started).total_seconds())
        trace_protocol_event(f"unity process_exit elapsed_s={elapsed} code={exit_code}")
    except OSError as exc:
        trace_protocol_event(f"unity process_watch_error={type(exc).__name__}")
