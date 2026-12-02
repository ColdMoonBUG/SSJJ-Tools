"""读取 SSJJProbe 探针驱动的日志。

前提：probe.sys 已用 tools/driver_loader.ps1 加载（或 sc create/start）。

用法：
    python tools/probe_driver/probe_client.py --pid 12345 --seconds 600
    python tools/probe_driver/probe_client.py --name SSJJ_BattleClient_Unity.exe
"""

from __future__ import annotations

import argparse
import ctypes
from ctypes import wintypes
import struct
import time

kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

GENERIC_READ = 0x80000000
GENERIC_WRITE = 0x40000000
OPEN_EXISTING = 3
FILE_ATTRIBUTE_NORMAL = 0x80

CTL_BASE = 0
METHOD_BUFFERED = 0
FILE_ANY_ACCESS = 0
FILE_DEVICE_UNKNOWN = 0x22

MAX_ENTRIES = 512
ENTRY = struct.Struct("<QQIIII130s")   # Time, Kind, Owner, Target, Access, pad, Image(65 wchar)
KIND = {1: "句柄打开", 2: "模块加载"}


def _ctl(code: int) -> int:
    return (FILE_DEVICE_UNKNOWN << 16) | (FILE_ANY_ACCESS << 14) | (code << 2) | METHOD_BUFFERED


IOCTL_SET_TARGET = _ctl(0x800)
IOCTL_GET_LOG = _ctl(0x801)


def _open_device():
    kernel32.CreateFileW.restype = wintypes.HANDLE
    h = kernel32.CreateFileW(r"\\.\SSJJProbe", GENERIC_READ | GENERIC_WRITE, 0,
                             None, OPEN_EXISTING, FILE_ATTRIBUTE_NORMAL, None)
    if h == wintypes.HANDLE(-1).value:
        raise SystemExit("打不开 \\\\.\\SSJJProbe —— 驱动没加载？（先用 driver_loader.ps1）")
    return h


def _ioctl(h, code, in_buf: bytes, out_size: int) -> bytes:
    in_buf = in_buf or b"\x00" * 4
    out = ctypes.create_string_buffer(max(out_size, 4))
    returned = wintypes.DWORD(0)
    ok = kernel32.DeviceIoControl(wintypes.HANDLE(h), code, in_buf, len(in_buf),
                                  out, len(out), ctypes.byref(returned), None)
    if not ok:
        raise OSError(ctypes.get_last_error(), "DeviceIoControl 失败")
    return out.raw[:returned.value]


def _find_pid(name: str) -> int:
    import subprocess
    out = subprocess.run(["tasklist", "/FI", f"IMAGENAME eq {name}", "/FO", "CSV", "/NH"],
                         capture_output=True, text=True).stdout
    for line in out.splitlines():
        parts = [p.strip('"') for p in line.split('","')]
        if len(parts) > 1 and parts[1].isdigit():
            return int(parts[1])
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description="SSJJProbe 日志读取")
    ap.add_argument("--pid", type=int, default=0)
    ap.add_argument("--name", default="SSJJ_BattleClient_Unity.exe")
    ap.add_argument("--seconds", type=float, default=600)
    ap.add_argument("--interval", type=float, default=0.5)
    args = ap.parse_args()

    pid = args.pid or _find_pid(args.name)
    if not pid:
        print("没找到目标进程")
        return 2

    h = _open_device()
    _ioctl(h, IOCTL_SET_TARGET, struct.pack("<I", pid), 4)
    print(f"开始监视 pid={pid}，{args.seconds:.0f}s ...")

    seen = 0
    deadline = time.time() + args.seconds
    while time.time() < deadline:
        time.sleep(args.interval)
        raw = _ioctl(h, IOCTL_GET_LOG, b"", 4 + MAX_ENTRIES * ENTRY.size)
        if len(raw) < 4:
            continue
        count = struct.unpack_from("<I", raw, 0)[0]
        if count == 0:
            continue
        base = 4
        for i in range(count):
            chunk = raw[base + i * ENTRY.size: base + (i + 1) * ENTRY.size]
            if len(chunk) < ENTRY.size:
                break
            ts, kind, owner, target, access, _pad, image = ENTRY.unpack(chunk)
            name = image.decode("utf-16-le", "ignore").split("\x00")[0]
            flags = []
            if access & 0x10:
                flags.append("VM_READ")
            if access & 0x20:
                flags.append("VM_WRITE")
            if access & 0x08:
                flags.append("VM_OP")
            print(f"{KIND.get(kind, kind)} owner={owner} target={target} "
                  f"access=0x{access:X} [{','.join(flags) or '-'}] {name}")
            seen += 1
    print(f"结束，共 {seen} 条。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
