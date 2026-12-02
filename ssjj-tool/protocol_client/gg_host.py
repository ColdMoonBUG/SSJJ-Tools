"""让本机 GameGuard 代替 Python 客户端应答 method=234。

为什么需要这个模块
------------------
`GameguardDataHandler` 收到 234[type=1] 之后只做一件事：把后面的 CSAuth3
包交给 GameGuard，GameGuard 再把它送到 `gameguard.issjj.com:2200` 认证。
独立 Python 客户端没有 GameMon 会话（`debug.log` 里的 `np check error 620`），
所以 90 秒后那一发 234 永远无人应答，150 秒左右被战斗服断开。

`npggNT64.des` 的 PE 结构说明了可行的接法：它只导入
`USER32/ADVAPI32/VERSION/CRYPT32/WINTRUST/KERNEL32/ntdll`，**没有 ws2_32**
—— 真正的联网在 `GameMon64.des` 里，npgg 只是游戏进程内的转发桩，靠 IPC
找 GameMon。也就是说：只要在任意一个 GameMon 认识/至少能建链的进程里调用
npgg 的 CSAuth3 导出，认证就走 GG 通道完成，和这条游戏 socket 无关。

因此有两条喂包路径：

  1. `--load`：在本进程 `LoadLibrary(npggNT64.des)`，直接调导出。
     最省事，也最可能被 npgg 的宿主校验挡住（被挡的表现是本进程被结束）。
  2. `--pipe`：把载荷写进命名管道，交给已经加载 npgg 的战斗端进程里的
     托管载荷调用导出（复用仓库现有的 `version.dll` 代理 + Loader 框架）。
     托管侧调用等价于 `ExecuteGG.SendCSAuth3ToGameMon(ptr, size, 0)`：

         var npgg = LoadLibraryA("npggNT64.des");
         var fn = GetProcAddress(npgg, (IntPtr)ORDINAL);
         fn(packetPtr, (uint)len, 0u);

     管道协议（一帧一问一答，便于观察）:
         请求  b"GG01" + 4 字节小端长度 + payload
         应答  b"OK  " + 4 字节小端长度 + 结果文本
                 b"ERR " + 4 字节小端长度 + 错误文本

命令行
------
    python -m protocol_client.gg_host status
    python -m protocol_client.gg_host watch --seconds 240
    python -m protocol_client.gg_host load                 # 本进程加载 npgg 并打印导出
    python -m protocol_client.gg_host call --payload f.bin # 用导出发一次 CSAuth3
"""

from __future__ import annotations

import argparse
import ctypes
from ctypes import wintypes
import os
from pathlib import Path
import struct
import subprocess
import sys
import time

GG_DIR_CANDIDATES = (
    r"D:\SSJJ-4399\MicroClient64\GameGuard",
    r"C:\SSJJ-4399\MicroClient64\GameGuard",
    r"D:\Program Files\SSJJ-4399\MicroClient64\GameGuard",
    r"C:\Program Files (x86)\Wooduan\SSJJ-4399\MicroClient64\GameGuard",
    r"D:\Program Files (x86)\Wooduan\SSJJ-4399\MicroClient64\GameGuard",
)

NPGG_NAMES = ("npggNT64.des", "npggNT.des")
GAMEMON_NAMES = ("GameMon64.des", "GameMon.des", "MicroClient.exe")
BATTLE_NAMES = ("SSJJ_BattleClient_Unity.exe",)

PIPE_NAME = r"\\.\pipe\ssjj-gg-relay"
PIPE_ENV = "SSJJ_GG_RELAY_PIPE"
ORDINAL_ENV = "SSJJ_GG_ORDINAL"

TH32CS_SNAPPROCESS = 0x00000002
TH32CS_SNAPMODULE = 0x00000008
TH32CS_SNAPMODULE32 = 0x00000010
MAX_PATH = 260


class PROCESSENTRY32W(ctypes.Structure):
    _fields_ = [
        ("dwSize", wintypes.DWORD),
        ("cntUsage", wintypes.DWORD),
        ("th32ProcessID", wintypes.DWORD),
        ("th32DefaultHeapID", ctypes.POINTER(ctypes.c_ulong)),
        ("th32ModuleID", wintypes.DWORD),
        ("cntThreads", wintypes.DWORD),
        ("th32ParentProcessID", wintypes.DWORD),
        ("pcPriClassBase", ctypes.c_long),
        ("dwFlags", wintypes.DWORD),
        ("szExeFile", wintypes.WCHAR * MAX_PATH),
    ]


class MODULEENTRY32W(ctypes.Structure):
    _fields_ = [
        ("dwSize", wintypes.DWORD),
        ("th32ModuleID", wintypes.DWORD),
        ("th32ProcessID", wintypes.DWORD),
        ("GlblcntUsage", wintypes.DWORD),
        ("ProccntUsage", wintypes.DWORD),
        ("modBaseAddr", ctypes.POINTER(ctypes.c_byte)),
        ("modBaseSize", wintypes.DWORD),
        ("hModule", wintypes.HMODULE),
        ("szModule", wintypes.WCHAR * 256),
        ("szExePath", wintypes.WCHAR * MAX_PATH),
    ]


_kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
_kernel32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
_kernel32.CreateToolhelp32Snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]
_kernel32.Process32FirstW.argtypes = [wintypes.HANDLE, ctypes.POINTER(PROCESSENTRY32W)]
_kernel32.Process32NextW.argtypes = [wintypes.HANDLE, ctypes.POINTER(PROCESSENTRY32W)]
_kernel32.Module32FirstW.argtypes = [wintypes.HANDLE, ctypes.POINTER(MODULEENTRY32W)]
_kernel32.Module32NextW.argtypes = [wintypes.HANDLE, ctypes.POINTER(MODULEENTRY32W)]
_kernel32.CloseHandle.argtypes = [wintypes.HANDLE]


def processes() -> list[tuple[int, str]]:
    snap = _kernel32.CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0)
    if snap == wintypes.HANDLE(-1).value or not snap:
        return []
    rows: list[tuple[int, str]] = []
    entry = PROCESSENTRY32W()
    entry.dwSize = ctypes.sizeof(PROCESSENTRY32W)
    try:
        ok = _kernel32.Process32FirstW(snap, ctypes.byref(entry))
        while ok:
            rows.append((int(entry.th32ProcessID), entry.szExeFile))
            ok = _kernel32.Process32NextW(snap, ctypes.byref(entry))
    finally:
        _kernel32.CloseHandle(snap)
    return rows


def modules(pid: int) -> list[str]:
    snap = _kernel32.CreateToolhelp32Snapshot(TH32CS_SNAPMODULE | TH32CS_SNAPMODULE32, pid)
    if snap == wintypes.HANDLE(-1).value or not snap:
        return []
    names: list[str] = []
    entry = MODULEENTRY32W()
    entry.dwSize = ctypes.sizeof(MODULEENTRY32W)
    try:
        ok = _kernel32.Module32FirstW(snap, ctypes.byref(entry))
        while ok:
            names.append(entry.szModule)
            ok = _kernel32.Module32NextW(snap, ctypes.byref(entry))
    finally:
        _kernel32.CloseHandle(snap)
    return names


def find_pids(names: tuple[str, ...]) -> list[tuple[int, str]]:
    wanted = {name.lower() for name in names}
    return [(pid, name) for pid, name in processes() if name.lower() in wanted]


def find_gameguard_dir() -> Path | None:
    env = (os.environ.get("SSJJ_GAMEGUARD_DIR") or "").strip()
    candidates = [Path(env)] if env else []
    candidates += [Path(path) for path in GG_DIR_CANDIDATES]
    for path in candidates:
        if (path / "npggNT64.des").is_file():
            return path
    return None


def service_state(name: str = "npggsvc") -> str:
    try:
        out = subprocess.run(["sc.exe", "query", name], capture_output=True,
                             text=True, timeout=8).stdout
    except (OSError, subprocess.SubprocessError):
        return "unknown"
    for line in out.splitlines():
        if line.strip().startswith("STATE"):
            return line.split(":", 1)[-1].strip() if ":" in line else line.strip()
    return "not-installed"


# --- npgg 宿主 -------------------------------------------------------------

class NpggSession:
    """在本进程里加载 npggNT64.des，并暴露它的序数导出。"""

    def __init__(self) -> None:
        self.path: Path | None = None
        self.module: int = 0
        self.exports: dict[int, int] = {}

    def load(self) -> "NpggSession":
        directory = find_gameguard_dir()
        if not directory:
            raise FileNotFoundError("找不到 npggNT64.des（设 SSJJ_GAMEGUARD_DIR）")
        dll = directory / "npggNT64.des"
        # DLL 没有名字导出，只有 1..3 三个序数（PE 里 names=0）。
        handle = ctypes.WinDLL(str(dll))
        self.path = dll
        self.module = int(handle._handle)
        get_proc = _kernel32.GetProcAddress
        get_proc.argtypes = [wintypes.HMODULE, ctypes.c_char_p]
        get_proc.restype = ctypes.c_void_p
        for ordinal in (1, 2, 3):
            addr = get_proc(handle._handle, ctypes.cast(ctypes.c_void_p(ordinal),
                                                        ctypes.c_char_p))
            if addr:
                self.exports[ordinal] = int(addr)
        return self

    def ensure(self) -> "NpggSession":
        if not self.module:
            self.load()
        return self

    def call(self, ordinal: int, payload: bytes) -> str:
        self.ensure()
        addr = self.exports.get(ordinal)
        if not addr:
            return f"ordinal{ordinal}=missing"
        proto = ctypes.WINFUNCTYPE(None, ctypes.c_void_p, wintypes.DWORD, wintypes.DWORD)
        fn = proto(addr)
        buf = ctypes.create_string_buffer(payload, len(payload))
        started = time.perf_counter()
        fn(ctypes.cast(buf, ctypes.c_void_p), len(payload), 0)
        elapsed = (time.perf_counter() - started) * 1000
        return f"ordinal{ordinal} called {len(payload)}B in {elapsed:.1f}ms"


_SESSION: NpggSession | None = None


def session() -> NpggSession:
    global _SESSION
    if _SESSION is None:
        _SESSION = NpggSession()
    return _SESSION


def _ordinals() -> list[int]:
    raw = os.environ.get(ORDINAL_ENV) or "3"
    out: list[int] = []
    for part in raw.replace(";", ",").split(","):
        part = part.strip()
        if part.isdigit():
            out.append(int(part))
    return out or [3]


def feed_csauth(payload: bytes, backend: str | None = None) -> str:
    """gameguard.py 的 relay 模式调用这里。

    顺序很重要：**先走管道**（战斗端里的 npgg 是被 GameMon 认可的宿主），
    再退回本进程 npgg（实测在 python 里导出是空转，只作兜底和诊断）。
    backend=pipe / npgg 可强制单通道。
    """
    if not payload:
        return "empty"
    backend = (backend or os.environ.get("SSJJ_GG_BACKEND") or "auto").strip().lower()

    if backend in ("auto", "pipe"):
        outcome = _feed_pipe(payload)
        if not outcome.startswith("no_pipe") or backend == "pipe":
            return outcome

    if backend in ("auto", "npgg"):
        try:
            sess = session().ensure()
        except OSError as exc:
            return f"npgg_unavailable={exc}"
        if sess.module:
            return " | ".join(sess.call(ordinal, payload) for ordinal in _ordinals())
    return "no_gg_host"


def _feed_pipe(payload: bytes) -> str:
    pipe_name = os.environ.get(PIPE_ENV) or PIPE_NAME
    try:
        with open(pipe_name, "r+b", buffering=0) as pipe:
            pipe.write(b"GG01" + struct.pack("<I", len(payload)) + payload)
            header = pipe.read(8)
            if len(header) < 8:
                return "pipe_short_reply"
            status, length = header[:4], struct.unpack("<I", header[4:])[0]
            text = pipe.read(length).decode("utf-8", "replace")
            return f"pipe_{status.decode('latin1').strip()}={text}"
    except FileNotFoundError:
        return "no_pipe"
    except OSError as exc:
        return f"pipe_error={type(exc).__name__}:{exc}"


# --- 命令行 ---------------------------------------------------------------

def cmd_status(_: argparse.Namespace) -> int:
    directory = find_gameguard_dir()
    print("GameGuard 目录:", directory or "未找到")
    print("npggsvc 服务 :", service_state())
    for label, names in (("GameMon/微端", GAMEMON_NAMES), ("战斗端", BATTLE_NAMES)):
        rows = find_pids(names)
        print(f"{label:12}:", rows or "未运行")
        for pid, name in rows:
            mods = [m for m in modules(pid) if m.lower() in {n.lower() for n in NPGG_NAMES}]
            print(f"   pid={pid} {name} npgg={'已加载 ' + str(mods) if mods else '未加载'}")
    print("relay 管道   :", os.environ.get(PIPE_ENV) or PIPE_NAME)
    print("喂包序数     :", os.environ.get(ORDINAL_ENV) or 3)
    return 0


def cmd_load(_: argparse.Namespace) -> int:
    """在本进程加载 npgg。被宿主校验挡掉时，本进程会直接消失。"""
    try:
        sess = session().load()
    except OSError as exc:
        # WinError 1114 = DllMain 返回 FALSE：npgg 拒绝在这个宿主里初始化
        # （实测 npggsvc 为 STOPPED 时就是这个错，因为没有 GameMon 可建链）。
        print(f"加载失败: {exc}")
        print("npggsvc:", service_state())
        print("GameMon:", find_pids(GAMEMON_NAMES) or "未运行")
        print("→ 先让 GameMon 起来（官方微端进一次大厅，或 sc start npggsvc），再重试。")
        return 2
    print("已加载:", sess.path, "base=0x%X" % sess.module)
    print("导出:", {k: hex(v) for k, v in sess.exports.items()})
    print("保持 5 秒观察是否被 wpd/selfcheck 结束...")
    time.sleep(5)
    print("仍存活：npgg 接受了这个宿主。之后 relay 模式会直接走本进程。")
    return 0


def cmd_call(args: argparse.Namespace) -> int:
    payload = Path(args.payload).read_bytes() if args.payload else bytes(range(32))
    ordinal = args.ordinal or int(os.environ.get(ORDINAL_ENV) or 3)
    print("喂包:", len(payload), "B →", session().call(ordinal, payload))
    return 0


def cmd_watch(args: argparse.Namespace) -> int:
    """盯战斗端/GameMon 的模块与 GG 连接，给 234 现场做时间对齐。"""
    deadline = time.time() + args.seconds
    last: dict[str, object] = {}
    while time.time() < deadline:
        battle = find_pids(BATTLE_NAMES)
        state = {
            "battle": [pid for pid, _ in battle],
            "npgg": [m for pid, _ in battle for m in modules(pid)
                     if m.lower() in {n.lower() for n in NPGG_NAMES}],
            "gamemon": [pid for pid, _ in find_pids(GAMEMON_NAMES)],
        }
        if state != last:
            dirty = {k: v for k, v in state.items() if last.get(k) != v}
            print(f"{time.strftime('%H:%M:%S')} {dirty}")
            last = state
        time.sleep(1.0)
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="GameGuard 宿主探针 / CSAuth3 喂包")
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("status").set_defaults(func=cmd_status)
    sub.add_parser("load").set_defaults(func=cmd_load)
    call = sub.add_parser("call")
    call.add_argument("--payload", help="CSAuth3 包文件；缺省用 32 字节占位")
    call.add_argument("--ordinal", type=int, help="npgg 序数（默认 3，可用 SSJJ_GG_ORDINAL）")
    call.set_defaults(func=cmd_call)
    watch = sub.add_parser("watch")
    watch.add_argument("--seconds", type=int, default=240)
    watch.set_defaults(func=cmd_watch)
    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
