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
    """
    payload = battle_login_data(
        room_id=cfg.room_id,
        user_id=cfg.char_id,
        timestamp=cfg.timestamp,
        sign=cfg.sign,
        login_type=2,
        # FakeGameNetworkStack.connect never sets NpGray; only Unity login does.
        np_gray=False,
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
        for attempt in range(4):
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
            if method_id == 1:
                inner = decode_fields(content) if content else []
                res_ok = any(f.number == 1 and f.value == 1 for f in inner)
                trace_protocol_event(f"stage1 login_ok={res_ok}")
                return sock, res_ok, f"Stage-1 CallBackLoginData res={res_ok}"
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


def encode_unity_proxy(func: str, key: str, params: list[bytes] | None = None) -> bytes:
    """NetData.UnityProxyData: Type=1 (CALLMSG), Key, Func, repeated Params."""
    payload = bytearray(field_varint(1, 1))
    payload += field_bytes(2, key)
    payload += field_bytes(3, func)
    for param in params or []:
        payload += field_bytes(4, param)
    return battle_apc(23, bytes(payload))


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


def run_battle_proxy_relay(sock: socket.socket, room_info: dict[str, Any],
                           key: str, stop: threading.Event) -> None:
    """Keep the Fake lobby socket responsive while the official battle exe runs."""
    started = datetime.now()
    end_reason = "stop_requested"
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
            handled = handle_battle_proxy_frame(sock, frame, room_info, key)
            if method == 199:
                func = next((f.value for f in decode_fields(content) if f.number == 3), b"")
                known = func.decode("ascii", "ignore") if func in (
                    b"getRoomInfo", b"getFriendlyFlag", b"LoginSucc",
                    b"setBattleRaceType", b"getConfig") else "other"
                trace_protocol_event(f"stage1 proxy={known} handled={handled}")
            else:
                trace_protocol_event(f"stage1 recv method={method}")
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
        "-npopen", "1",
        "-window-mode", cfg.window_mode or "borderless",
        "--la", la_token,
        "--ua", "wd",
        "--preload_dir", find_preload_dir(),
    ])
    return cmd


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
    proc = subprocess.Popen(cmd, cwd=str(exe.parent))
    threading.Thread(target=_watch_battle_process, args=(proc,), daemon=True,
                     name="ssjj-battle-exit-watch").start()
    return {
        "ok": True,
        "pid": proc.pid,
        "exe": str(exe),
        "server": f"{cfg.battle_server_ip}:{cfg.battle_server_tcp_port}",
        "room_id": cfg.room_id,
    }


def _watch_battle_process(proc: subprocess.Popen[Any]) -> None:
    """Log only process lifetime and exit code for disconnect correlation."""
    started = datetime.now()
    try:
        exit_code = proc.wait()
        elapsed = int((datetime.now() - started).total_seconds())
        trace_protocol_event(f"unity process_exit elapsed_s={elapsed} code={exit_code}")
    except OSError as exc:
        trace_protocol_event(f"unity process_watch_error={type(exc).__name__}")
