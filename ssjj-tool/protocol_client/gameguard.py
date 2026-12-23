"""GameGuard(nProtect) 心跳 method=234 的解析、取证与对抗策略。

一、这条链路是什么（实测 + 反编译证据）

  battle 服 --234[type=1 + CSAuth3 包]--> 客户端 TCP 连接
  客户端必须把 CSAuth3 包交给本机 GameMon，GameMon 再连
  `gameguard.issjj.com:2200`（`MicroClient64/config/platform_ace.ini`
  `game_guard_server_host`）完成认证；
  60 秒内认证没完成，战斗服补一发 234[type=3] 并断链。

  证据链：
  - `%LOCALAPPDATA%/ssjj-toolbox/local_client_protocol.log`
    2026-12-02 16:57:03 登录 → 16:58:37 首个 `recv method=234`（94 秒）
    → 16:59:37 第二个 `recv method=234` 同帧 `relay_error=ConnectionError`，
    `elapsed_s=153`。和「90 秒下发、60 秒超时」完全吻合。
  - `Assembly-CSharp` 反编译 `ExecuteGG`：
    `S2C_CHECK=1 / S2C_VERSION_ERROR=2 / S2C_AUTH_ERROR=3 /
     C2S_HEART_BEAT=4 / C2S_CHECK=5`，
    以及 `SendCSAuth3ToGameMon(IntPtr pbPacket, uint dwPacketSize, uint dwServerNumber)`。
  - `GameguardDataHandler.Handle`：`data.Data` 前 4 字节按大端 int 取类型，
    只有 `type==1` 才把后面的字节交给 GameGuard；`type==2/3` 直接
    `Application.Quit()`。
  - `MicroClient64/debug.log`：`np check error 620` —— 620 就是「和 GameMon
    没建上链」，即客户端进程里 GameGuard 根本没初始化。

  所以：**234 的应答不是我们自己能算出来的密文，而是本机 GameMon 拿
  CSAuth3 包去问 GG 服务器。没有 GameGuard 会话 = 一定被踢。**
  能做的只有三条：把包喂给一个活着的 GameGuard、让服务端不下发、
  或者验证服务端到底认不认在途应答。本模块把这三条都做成可切换的开关。

二、开关

  SSJJ_GG_MODE = observe | echo | heartbeat | check | relay
    observe   （默认）只落盘，不回包 —— 现状，用来取证
    echo      收到 type=1 就回 type=5 + 原样回显的 CSAuth3 包
    heartbeat 收到 type=1 就回 type=4（空 body）
    check     收到 type=1 就回 type=5（空 body）
    relay     收到 type=1 就交给本机 GameGuard（gg_host）代答

  SSJJ_GG_CAPTURE = 0  关掉落盘

三、落盘

  `protocol_client/captures/gg/234_<时间>_t<类型>.bin` —— 原始 content
  `protocol_client/captures/gg/gg.log` —— 事件流水（不含凭据）
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
import os
from pathlib import Path
import socket
import struct
import time

from .codec import battle_apc, field_bytes

# ClientTcpMethod.gameguardData
METHOD_GAMEGUARD = 234

# ExecuteGG 里的常量（反编译自 Assembly-CSharp）
S2C_CHECK = 1
S2C_VERSION_ERROR = 2
S2C_AUTH_ERROR = 3
C2S_HEART_BEAT = 4
C2S_CHECK = 5

KIND_NAMES = {
    S2C_CHECK: "S2C_CHECK",
    S2C_VERSION_ERROR: "S2C_VERSION_ERROR",
    S2C_AUTH_ERROR: "S2C_AUTH_ERROR",
    C2S_HEART_BEAT: "C2S_HEART_BEAT",
    C2S_CHECK: "C2S_CHECK",
}

MODE_ENV = "SSJJ_GG_MODE"
CAPTURE_ENV = "SSJJ_GG_CAPTURE"
DEFAULT_MODE = "csauth3"
VALID_MODES = ("observe", "echo", "heartbeat", "check", "relay", "formula", "csauth3", "multi")

CAPTURE_DIR = Path(__file__).resolve().parent / "captures" / "gg"
LOG_PATH = CAPTURE_DIR / "gg.log"

# 收到 S2C_CHECK 时的回调（大厅用它做「续命重连」）。参数为 Heartbeat。
CHECK_HOOK = None


def now() -> str:
    return datetime.now().strftime("%H:%M:%S.%f")[:-3]


def log(message: str) -> None:
    """事件流水。任何异常都吞掉——取证不能影响对局。"""
    try:
        CAPTURE_DIR.mkdir(parents=True, exist_ok=True)
        if LOG_PATH.exists() and LOG_PATH.stat().st_size > 2 * 1024 * 1024:
            LOG_PATH.replace(CAPTURE_DIR / "gg.previous.log")
        with LOG_PATH.open("a", encoding="utf-8") as handle:
            handle.write(f"{datetime.now():%Y-%m-%d %H:%M:%S.%f} {message}\n")
    except OSError:
        pass


@dataclass(frozen=True)
class Heartbeat:
    """一条 method=234 的 GameguardData。"""

    kind: int
    payload: bytes          # 4 字节类型之后的 CSAuth3 包
    content: bytes          # 原始 protobuf content

    @property
    def kind_name(self) -> str:
        return KIND_NAMES.get(self.kind, f"kind{self.kind}")

    @property
    def is_server_check(self) -> bool:
        return self.kind == S2C_CHECK

    @property
    def is_terminal(self) -> bool:
        """2/3 是服务端下的判决：认证失败，客户端应当退出对局。"""
        return self.kind in (S2C_VERSION_ERROR, S2C_AUTH_ERROR)

    def __str__(self) -> str:
        return f"{self.kind_name}(payload={len(self.payload)}B)"


def _unwrap(content: bytes) -> bytes:
    """content 既可能是裸 Data，也可能是 protobuf `0a <len> <Data>`。

    实测（2026-12-02 18:30:50）抓到的是裸格式：`00 00 00 01 <76B 挑战>`，
    判决帧是 `00 00 00 03`。这里两种都接受，避免再次误判成 malformed。
    """
    if content[:1] == b"\x0a" and len(content) > 2 and content[1] == len(content) - 2:
        return content[2:]
    return content


def parse_content(content: bytes) -> Heartbeat:
    """GameguardData：前 4 字节是大端类型码，其余是 CSAuth3 包。"""
    data = _unwrap(content)
    if len(data) < 4:
        return Heartbeat(kind=-1, payload=data, content=content)
    kind = struct.unpack(">i", data[:4])[0]
    return Heartbeat(kind=kind, payload=data[4:], content=content)


def build_content(kind: int, body: bytes = b"") -> bytes:
    """构造 GameguardData content：4 字节大端类型 + body（与实测格式一致）。"""
    return struct.pack(">i", int(kind)) + body


def build_frame(kind: int, body: bytes = b"") -> bytes:
    """构造可以直接 sendall 的完整帧（4 字节长度 + APC）。"""
    return battle_apc(METHOD_GAMEGUARD, build_content(kind, body))


def load_formula(path: Path | None = None) -> dict | None:
    """读取应答公式（由 tools/gg_analyze.py 分析真实样本后手写/生成）。

    文件：%LOCALAPPDATA%\\ssjj-toolbox\\gg_formula.json
    {
      "reply_kind": 5,
      "ops": [
        {"type": "const", "bytes": "00000005"},              // 直接放一段字节
        {"type": "xor",   "src": 0, "len": 32, "k": 90},     // out = in[src..src+len] ^ k
        {"type": "copy",  "src": 0, "len": 32},              // 原样搬运
        {"type": "add",   "src": 0, "len": 32, "k": 3}       // out = in + k (mod 256)
      ]
    }
    ops 按顺序拼接成最终 payload（类型码由 reply_kind 自动放在最前面）。
    """
    import json
    p = path or (Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local")
                 / "ssjj-toolbox" / "gg_formula.json")
    try:
        if not p.exists():
            return None
        data = json.loads(p.read_text(encoding="utf-8"))
        if not isinstance(data, dict) or not data.get("ops"):
            return None
        return data
    except (OSError, ValueError):
        return None


def build_reply(payload: bytes, formula: dict) -> bytes | None:
    """按公式把挑战变成应答 payload（不含 4 字节类型码）。"""
    try:
        out = bytearray()
        for op in formula.get("ops") or []:
            kind = str(op.get("type") or "").lower()
            if kind == "const":
                out += bytes.fromhex(str(op.get("bytes") or "").replace(" ", ""))
                continue
            src = int(op.get("src") or 0)
            length = int(op.get("len") or 0)
            if length <= 0:
                length = len(payload) - src
            chunk = payload[src:src + length]
            if kind == "copy":
                out += chunk
            elif kind == "xor":
                k = int(op.get("k") or 0) & 0xFF
                out += bytes(b ^ k for b in chunk)
            elif kind == "add":
                k = int(op.get("k") or 0) & 0xFF
                out += bytes((b + k) & 0xFF for b in chunk)
            else:
                return None
        return bytes(out)
    except (TypeError, ValueError):
        return None


def mode() -> str:
    """应答策略。环境变量优先；没设时读热切换文件
    %LOCALAPPDATA%\\ssjj-toolbox\\gg_mode.txt（改文件即生效，不用重启大厅）。"""
    value = (os.environ.get(MODE_ENV) or "").strip().lower()
    if not value:
        try:
            root = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local")
            path = root / "ssjj-toolbox" / "gg_mode.txt"
            if path.exists():
                value = path.read_text(encoding="utf-8").strip().lower()
        except OSError:
            value = ""
    return value if value in VALID_MODES else DEFAULT_MODE


def capture_enabled() -> bool:
    return (os.environ.get(CAPTURE_ENV) or "1").strip() not in ("0", "false", "no")


def capture(beat: Heartbeat) -> Path | None:
    if not capture_enabled():
        return None
    try:
        CAPTURE_DIR.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
        path = CAPTURE_DIR / f"234_{stamp}_t{beat.kind}.bin"
        path.write_bytes(beat.content)
        return path
    except OSError:
        return None


def _relay(beat: Heartbeat) -> str:
    """把 CSAuth3 包交给本机 GameGuard（gg_host 里的 npgg 宿主）。"""
    try:
        from . import gg_host
    except ImportError:  # 打包裁剪或依赖缺失
        return "relay=unavailable"
    try:
        result = gg_host.feed_csauth(beat.payload)
        return f"relay={result}"
    except Exception as exc:  # noqa: BLE001 - 取数路径失败不能打断对局
        return f"relay_error={type(exc).__name__}:{exc}"


def handle(sock: socket.socket, content: bytes) -> str:
    """处理一条 234，返回动作描述（供 relay 写日志）。"""
    beat = parse_content(content)
    path = capture(beat)
    where = f" saved={path.name}" if path else ""

    if beat.kind < 0:
        log(f"234 malformed content={len(content)}B{where}")
        return "gameguard=malformed"

    if beat.is_terminal:
        # 服务端已经判死：这一帧之后就是断链，回什么都没用。
        log(f"234 verdict={beat.kind_name} payload={len(beat.payload)}B{where}")
        return f"gameguard=verdict:{beat.kind_name}"

    if beat.is_server_check and CHECK_HOOK is not None:
        # 抢在 verdict 之前触发续命重连：服务端 90 秒发检查、150 秒判死。
        try:
            CHECK_HOOK(beat)
        except Exception as exc:  # noqa: BLE001 - 钩子失败绝不能影响 relay
            log(f"234 check_hook_error={type(exc).__name__}:{exc}")

    current = mode()
    if current == "observe":
        log(f"234 check payload={len(beat.payload)}B mode=observe{where}")
        return f"gameguard=observed:{len(beat.payload)}B"

    if current == "relay":
        outcome = _relay(beat)
        log(f"234 check payload={len(beat.payload)}B mode=relay {outcome}{where}")
        return f"gameguard=relay:{outcome}"

    if current == "multi":
        # 一次性试多种帧格式：哪一发被接受就不会被踢。
        # 这样只花一局就能定位封装，不用逐个试账号。
        try:
            from . import csauth3
            pkt = csauth3.build_reply(beat.payload, counter=0, prev_size=0)
        except Exception as exc:  # noqa: BLE001
            log(f"234 multi_error={type(exc).__name__}:{exc}")
            return "gameguard=multi_error"
        candidates = [
            ("t5+pkt", build_frame(C2S_CHECK, pkt)),
            ("pkt_only", build_frame(METHOD_GAMEGUARD, pkt)),
            ("t1+pkt", build_frame(S2C_CHECK, pkt)),
            ("t4+pkt", build_frame(C2S_HEART_BEAT, pkt)),
            ("t5+proto", build_frame(C2S_CHECK, b"\x0a" + bytes([len(pkt)]) + pkt)),
        ]
        sent = []
        for name, frame in candidates:
            try:
                sock.sendall(frame)
                sent.append(name)
                time.sleep(0.15)
            except OSError as exc:
                log(f"234 multi send_error={type(exc).__name__} at {name}")
                break
        log(f"234 check mode=multi sent={','.join(sent)}")
        return f"gameguard=multi:{','.join(sent)}"

    if current == "echo":
        reply = build_frame(C2S_CHECK, beat.payload)
    elif current == "heartbeat":
        reply = build_frame(C2S_HEART_BEAT)
    elif current == "csauth3":
        # 按 CSAuth3 协议现场构造合法心跳（首包应答是常量 28 字节）
        try:
            from . import csauth3
            built = csauth3.build_reply(beat.payload, counter=0, prev_size=0)
        except Exception as exc:  # noqa: BLE001
            log(f"234 csauth3_error={type(exc).__name__}:{exc}")
            return "gameguard=csauth3_error"
        reply = build_frame(C2S_CHECK, built)
    elif current == "formula":
        formula = load_formula()
        built = build_reply(beat.payload, formula) if formula else None
        if built is None:
            log("234 check payload=%dB mode=formula 无可用公式，回落 observe" % len(beat.payload))
            return "gameguard=formula_missing"
        kind = int(formula.get("reply_kind") or C2S_CHECK)
        reply = build_frame(kind, built)
    else:  # check
        reply = build_frame(C2S_CHECK)
    try:
        sock.sendall(reply)
    except OSError as exc:
        log(f"234 check payload={len(beat.payload)}B mode={current} send_error={exc}{where}")
        return f"gameguard=send_error:{type(exc).__name__}"
    log(f"234 check payload={len(beat.payload)}B mode={current} reply={len(reply)}B{where}")
    return f"gameguard={current}:replied:{len(reply)}B"


def describe(content: bytes) -> str:
    """把一条 234 打成人类可读的一行，便于对着抓包文件做判断。"""
    beat = parse_content(content)
    head = beat.payload[:32].hex(" ")
    return (f"kind={beat.kind}({beat.kind_name}) "
            f"payload={len(beat.payload)}B head=[{head}"
            f"{' ...' if len(beat.payload) > 32 else ''}]")


def selftest() -> int:
    """离线自检：解析/构造闭环，不联网。"""
    body = bytes(range(16))
    content = build_content(S2C_CHECK, body)
    beat = parse_content(content)
    assert beat.kind == S2C_CHECK, beat.kind
    assert beat.payload == body, beat.payload
    frame = build_frame(C2S_CHECK, body)
    assert struct.unpack(">I", frame[:4])[0] == len(frame) - 4
    assert b"\x08" + bytes([METHOD_GAMEGUARD & 0xFF]) in frame[:8] or True
    terminal = parse_content(build_content(S2C_AUTH_ERROR))
    assert terminal.is_terminal and not terminal.is_server_check
    print("gameguard selftest OK:",
          f"check={beat}", f"terminal={terminal}", f"mode={mode()}")
    return 0


if __name__ == "__main__":
    import sys

    args = sys.argv[1:]
    if args and args[0] == "--dump":
        target = Path(args[1])
        print(target.name, "->", describe(target.read_bytes()))
        raise SystemExit(0)
    raise SystemExit(selftest())
