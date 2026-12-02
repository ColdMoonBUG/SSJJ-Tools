"""监视「谁在打开战斗进程的句柄」——不需要驱动，现在就能跑。

原理：
  1. 先 OpenProcess 拿到战斗进程，再读系统句柄表，找到这个句柄对应的
     Object 指针（内核对象地址）。
  2. 再遍历整张系统句柄表，所有 Object 指针相同的条目，就是「指向同一个
     进程对象」的句柄 —— 包括别的进程持有的。
  3. 记录 (持有者 PID, 权限掩码)，和上次比对，只打印新增的。

这样能直接回答：npgg 是跨进程扫我们，还是在进程内自扫。
  · 如果每隔一段时间就冒出 GameMon64.des / npsc64.des 持有
    PROCESS_VM_READ 的句柄 → 是跨进程扫描，句柄保护驱动有用。
  · 如果从头到尾没有任何外部进程持有读句柄 → 它是进程内自扫，
    内核驱动也拦不住。

用法：
    python tools/handle_watch.py --pid 12345 --seconds 300
    python tools/handle_watch.py --name SSJJ_BattleClient_Unity.exe
"""

from __future__ import annotations

import argparse
import ctypes
from ctypes import wintypes
import time

ntdll = ctypes.WinDLL("ntdll", use_last_error=True)
ntdll.NtQuerySystemInformation.argtypes = (wintypes.ULONG, ctypes.c_void_p,
                                           wintypes.ULONG, ctypes.POINTER(wintypes.ULONG))
ntdll.NtQuerySystemInformation.restype = ctypes.c_long
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
psapi = ctypes.WinDLL("psapi", use_last_error=True)

SystemExtendedHandleInformation = 64
STATUS_INFO_LENGTH_MISMATCH = 0xC0000004

PROCESS_VM_READ = 0x0010
PROCESS_VM_WRITE = 0x0020
PROCESS_VM_OPERATION = 0x0008
PROCESS_QUERY_INFORMATION = 0x0400

ACCESS_FLAGS = (
    (PROCESS_VM_READ, "VM_READ"),
    (PROCESS_VM_WRITE, "VM_WRITE"),
    (PROCESS_VM_OPERATION, "VM_OP"),
    (PROCESS_QUERY_INFORMATION, "QUERY"),
)


class SYSTEM_HANDLE_TABLE_ENTRY_INFO_EX(ctypes.Structure):
    _fields_ = [
        ("Object", ctypes.c_void_p),
        ("UniqueProcessId", ctypes.c_void_p),
        ("HandleValue", ctypes.c_void_p),
        ("GrantedAccess", wintypes.ULONG),
        ("CreatorBackTraceIndex", wintypes.USHORT),
        ("ObjectTypeIndex", wintypes.USHORT),
        ("HandleAttributes", wintypes.ULONG),
        ("Reserved", wintypes.ULONG),
    ]


def _query_handles() -> list[SYSTEM_HANDLE_TABLE_ENTRY_INFO_EX]:
    size = 1 << 22
    for _ in range(8):
        buf = ctypes.create_string_buffer(size)
        ret_len = wintypes.ULONG(0)
        status = ntdll.NtQuerySystemInformation(
            SystemExtendedHandleInformation, buf, size, ctypes.byref(ret_len))
        if (status & 0xFFFFFFFF) == STATUS_INFO_LENGTH_MISMATCH:
            size = max(size * 2, ret_len.value)
            continue
        if status < 0:
            raise OSError(f"NtQuerySystemInformation 失败: 0x{status & 0xFFFFFFFF:X}")
        count = ctypes.cast(buf, ctypes.POINTER(ctypes.c_size_t))[0]
        base = ctypes.cast(ctypes.addressof(buf) + ctypes.sizeof(ctypes.c_size_t) * 2,
                           ctypes.POINTER(SYSTEM_HANDLE_TABLE_ENTRY_INFO_EX))
        return [base[i] for i in range(count)]
    raise OSError("句柄表过大，无法读取")


def _process_name(pid: int) -> str:
    h = kernel32.OpenProcess(0x1000, False, pid)  # QUERY_LIMITED_INFORMATION
    if not h:
        return f"pid{pid}"
    try:
        buf = ctypes.create_unicode_buffer(1024)
        size = wintypes.DWORD(1024)
        if kernel32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(size)):
            return buf.value.rsplit("\\", 1)[-1]
        return f"pid{pid}"
    finally:
        kernel32.CloseHandle(h)


def _access_text(mask: int) -> str:
    return ",".join(name for bit, name in ACCESS_FLAGS if mask & bit) or f"0x{mask:X}"


def _find_pid_by_name(name: str) -> int:
    import subprocess
    out = subprocess.run(["tasklist", "/FI", f"IMAGENAME eq {name}", "/FO", "CSV", "/NH"],
                         capture_output=True, text=True).stdout
    for line in out.splitlines():
        parts = [p.strip('"') for p in line.split('","')]
        if len(parts) > 1 and parts[1].isdigit():
            return int(parts[1])
    return 0


def watch(pid: int, seconds: float, interval: float) -> None:
    target = kernel32.OpenProcess(PROCESS_QUERY_INFORMATION, False, pid)
    if not target:
        raise SystemExit(f"打不开进程 {pid}")
    try:
        mypid = kernel32.GetCurrentProcessId()
        handles = _query_handles()
        obj = None
        for entry in handles:
            if int(entry.UniqueProcessId or 0) == mypid and int(entry.HandleValue or 0) == target:
                obj = entry.Object
                break
        if obj is None:
            raise SystemExit("没在句柄表里找到自己的目标句柄（权限不足？试试管理员）")
        print(f"目标进程 {pid} 的对象地址 = 0x{int(obj):X}，开始监视 {seconds:.0f}s ...")
        seen: set[tuple[int, int]] = set()
        deadline = time.time() + seconds
        polls = 0
        while time.time() < deadline:
            polls += 1
            try:
                handles = _query_handles()
            except OSError as exc:
                print("读取句柄表失败:", exc)
                time.sleep(interval)
                continue
            for entry in handles:
                if entry.Object != obj:
                    continue
                owner = int(entry.UniqueProcessId or 0)
                if owner == mypid:
                    continue
                access = int(entry.GrantedAccess)
                key = (owner, access)
                if key in seen:
                    continue
                seen.add(key)
                name = _process_name(owner)
                mark = " <== 读内存" if access & PROCESS_VM_READ else ""
                print(f"[{time.strftime('%H:%M:%S')}] {name}(pid={owner}) "
                      f"access=0x{access:X} ({_access_text(access)}){mark}")
            time.sleep(interval)
        print(f"结束：共轮询 {polls} 次，观察到 {len(seen)} 组外部持有者。")
        if not seen:
            print("结论：没有任何外部进程持有我们进程的句柄 → 检测是进程内自扫，句柄保护无效。")
    finally:
        kernel32.CloseHandle(target)


def main() -> int:
    ap = argparse.ArgumentParser(description="监视谁在打开战斗进程的句柄")
    ap.add_argument("--pid", type=int, default=0)
    ap.add_argument("--name", default="SSJJ_BattleClient_Unity.exe")
    ap.add_argument("--seconds", type=float, default=300)
    ap.add_argument("--interval", type=float, default=0.2)
    ap.add_argument("--wait", type=float, default=0,
                    help="进程还没起来时最多等这么多秒（进局前就开监视用）")
    args = ap.parse_args()

    pid = args.pid
    if not pid and args.wait > 0:
        deadline = time.time() + args.wait
        while time.time() < deadline and not pid:
            pid = _find_pid_by_name(args.name)
            if not pid:
                time.sleep(0.5)
        if pid:
            print(f"等到进程 {args.name} pid={pid}")
    if not pid:
        pid = _find_pid_by_name(args.name)
    if not pid:
        print(f"没找到进程 {args.name}")
        return 2
    watch(pid, args.seconds, args.interval)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
