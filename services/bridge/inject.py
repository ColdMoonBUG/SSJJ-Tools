r"""将 aressoul.dll 远程注入到 AirLobbyPreloader.exe（32 位微端大厅进程）。

关键修复：
  * 资产路径完全自包含在 ``assets/bridge/aressoul.dll``（支持 ``aressoul*.dll`` 兜底）；
  * ``module_loaded`` 同时匹配精确文件名与 ``aressoul*.dll``，修复带哈希后缀 DLL 永远报“未注入”的缺陷；
  * ``find_pid`` 带 ``CREATE_NO_WINDOW``，在无控制台打包版里不弹黑框。
"""

from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import os
import pathlib
import struct
import subprocess
import sys

from core import paths

PROCESS_ALL_ACCESS = 0x1F0FFF
MEM_COMMIT = 0x1000
MEM_RESERVE = 0x2000
MEM_RELEASE = 0x8000
PAGE_EXECUTE_READWRITE = 0x40
TH32CS_SNAPMODULE = 0x00000008
TH32CS_SNAPMODULE32 = 0x00000010
INFINITE = 0xFFFFFFFF

DEFAULT_PROCESS = "AirLobbyPreloader.exe"
DEFAULT_DLL_NAME = "aressoul.dll"


class InjectError(RuntimeError):
    pass


def payload_dll() -> pathlib.Path:
    """定位 514 桥原生注入 DLL（优先 assets/bridge/aressoul.dll）。"""
    base = paths.bridge_assets_dir()
    exact = base / DEFAULT_DLL_NAME
    if exact.is_file():
        return exact
    for folder in (base, base / "payload"):
        if folder.is_dir():
            for cand in sorted(folder.glob("aressoul*.dll")):
                return cand
    return exact


if sys.platform == "win32":
    _k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _k32.OpenProcess.restype = wt.HANDLE
    _k32.OpenProcess.argtypes = (wt.DWORD, wt.BOOL, wt.DWORD)
    _k32.CloseHandle.argtypes = (wt.HANDLE,)
    _k32.ReadProcessMemory.restype = wt.BOOL
    _k32.ReadProcessMemory.argtypes = (
        wt.HANDLE, wt.LPCVOID, wt.LPVOID, ctypes.c_size_t, ctypes.POINTER(ctypes.c_size_t)
    )
    _k32.WriteProcessMemory.restype = wt.BOOL
    _k32.WriteProcessMemory.argtypes = (
        wt.HANDLE, wt.LPVOID, wt.LPCVOID, ctypes.c_size_t, ctypes.POINTER(ctypes.c_size_t)
    )
    _k32.VirtualAllocEx.restype = wt.LPVOID
    _k32.VirtualAllocEx.argtypes = (wt.HANDLE, wt.LPVOID, ctypes.c_size_t, wt.DWORD, wt.DWORD)
    _k32.VirtualFreeEx.restype = wt.BOOL
    _k32.VirtualFreeEx.argtypes = (wt.HANDLE, wt.LPVOID, ctypes.c_size_t, wt.DWORD)
    _k32.CreateRemoteThread.restype = wt.HANDLE
    _k32.CreateRemoteThread.argtypes = (
        wt.HANDLE, wt.LPVOID, ctypes.c_size_t, wt.LPVOID, wt.LPVOID, wt.DWORD, ctypes.POINTER(wt.DWORD)
    )
    _k32.WaitForSingleObject.argtypes = (wt.HANDLE, wt.DWORD)
    _k32.GetExitCodeThread.restype = wt.BOOL
    _k32.GetExitCodeThread.argtypes = (wt.HANDLE, ctypes.POINTER(wt.DWORD))
    _k32.CreateToolhelp32Snapshot.restype = wt.HANDLE
    _k32.CreateToolhelp32Snapshot.argtypes = (wt.DWORD, wt.DWORD)
    _k32.Module32FirstW.argtypes = (wt.HANDLE, ctypes.c_void_p)
    _k32.Module32NextW.argtypes = (wt.HANDLE, ctypes.c_void_p)

    class MODULEENTRY32W(ctypes.Structure):
        _fields_ = [
            ("dwSize", wt.DWORD),
            ("th32ModuleID", wt.DWORD),
            ("th32ProcessID", wt.DWORD),
            ("GlblcntUsage", wt.DWORD),
            ("ProccntUsage", wt.DWORD),
            ("modBaseAddr", ctypes.c_void_p),
            ("modBaseSize", wt.DWORD),
            ("hModule", wt.HMODULE),
            ("szModule", wt.WCHAR * 256),
            ("szExePath", wt.WCHAR * 260),
        ]


def find_pid(process_name: str = DEFAULT_PROCESS) -> int:
    """按进程镜像名找 PID（不依赖 psutil，不弹控制台窗口）。"""
    out = subprocess.run(
        ["tasklist", "/FI", "IMAGENAME eq %s" % process_name, "/FO", "CSV", "/NH"],
        capture_output=True,
        encoding="mbcs",
        errors="replace",
        check=False,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    ).stdout
    for line in out.splitlines():
        parts = [p.strip('" ') for p in line.split('","')]
        if len(parts) >= 2 and parts[0].lower() == process_name.lower():
            try:
                return int(parts[1])
            except ValueError:
                continue
    raise InjectError("未找到进程 %s（请先启动官方微端并进入大厅）" % process_name)


def list_modules(pid: int) -> list[tuple[str, int]]:
    snap = _k32.CreateToolhelp32Snapshot(TH32CS_SNAPMODULE | TH32CS_SNAPMODULE32, pid)
    if snap in (None, 0, wt.HANDLE(-1).value):
        err = ctypes.get_last_error()
        hint = "（请以管理员权限运行工具箱）" if err == 5 else ""
        raise InjectError("CreateToolhelp32Snapshot 失败: %d%s" % (err, hint))
    try:
        entry = MODULEENTRY32W()
        entry.dwSize = ctypes.sizeof(MODULEENTRY32W)
        result: list[tuple[str, int]] = []
        ok = _k32.Module32FirstW(snap, ctypes.byref(entry))
        while ok:
            result.append((entry.szModule, int(entry.modBaseAddr or 0)))
            ok = _k32.Module32NextW(snap, ctypes.byref(entry))
        return result
    finally:
        _k32.CloseHandle(snap)


def is_bridge_module_name(name: str, dll_name: str = DEFAULT_DLL_NAME) -> bool:
    low = (name or "").lower()
    target = os.path.basename(dll_name or DEFAULT_DLL_NAME).lower()
    if low == target:
        return True
    # 兼容 aressoul.dll / aressoul_022df434.dll 等变体文件名
    return low.startswith("aressoul") and low.endswith(".dll")


def module_loaded(pid: int, dll_name: str = DEFAULT_DLL_NAME) -> bool:
    return any(is_bridge_module_name(name, dll_name) for name, _ in list_modules(pid))


def _read(handle, address: int, size: int) -> bytes:
    buf = ctypes.create_string_buffer(size)
    read = ctypes.c_size_t(0)
    if not _k32.ReadProcessMemory(handle, ctypes.c_void_p(address), buf, size, ctypes.byref(read)):
        raise InjectError("ReadProcessMemory(0x%X) 失败: %d" % (address, ctypes.get_last_error()))
    return buf.raw[:read.value]


def _write(handle, address: int, data: bytes) -> None:
    written = ctypes.c_size_t(0)
    if not _k32.WriteProcessMemory(
        handle, ctypes.c_void_p(address), data, len(data), ctypes.byref(written)
    ):
        raise InjectError("WriteProcessMemory(0x%X) 失败: %d" % (address, ctypes.get_last_error()))


def _alloc(handle, size: int) -> int:
    address = _k32.VirtualAllocEx(handle, None, size, MEM_COMMIT | MEM_RESERVE, PAGE_EXECUTE_READWRITE)
    if not address:
        raise InjectError("VirtualAllocEx 失败: %d" % ctypes.get_last_error())
    return int(address)


def export_rva(handle, base: int, name: str) -> int:
    dos = _read(handle, base, 0x40)
    e_lfanew = struct.unpack_from("<I", dos, 0x3C)[0]
    pe = _read(handle, base + e_lfanew, 0x18 + 0xE0)
    if pe[:4] != b"PE\0\0":
        raise InjectError("目标模块不是合法 PE")
    magic = struct.unpack_from("<H", pe, 0x18)[0]
    if magic != 0x10B:
        raise InjectError("目标模块不是 32 位 PE (magic=0x%X)" % magic)
    data_dir = 0x18 + 96
    export_rva_val, _export_size = struct.unpack_from("<II", pe, data_dir)
    if not export_rva_val:
        raise InjectError("目标模块没有导出表")
    exp = _read(handle, base + export_rva_val, 40)
    (
        _flags, _ts, _major, _minor, _name, _ordbase,
        num_funcs, num_names, addr_funcs, addr_names, addr_ordinals,
    ) = struct.unpack("<IIHHIIIIIII", exp)
    names = _read(handle, base + addr_names, 4 * num_names)
    ords = _read(handle, base + addr_ordinals, 2 * num_names)
    funcs = _read(handle, base + addr_funcs, 4 * num_funcs)
    for i in range(num_names):
        name_rva = struct.unpack_from("<I", names, 4 * i)[0]
        raw = _read(handle, base + name_rva, 64).split(b"\0", 1)[0]
        if raw.decode("ascii", "replace") == name:
            ordinal = struct.unpack_from("<H", ords, 2 * i)[0]
            return struct.unpack_from("<I", funcs, 4 * ordinal)[0]
    raise InjectError("目标模块没有导出 %s" % name)


def inject(
    dll_path: str | None = None,
    pid: int | None = None,
    process_name: str = DEFAULT_PROCESS,
) -> dict:
    if sys.platform != "win32":
        raise InjectError("只能在 Windows 上注入")
    target_path = os.path.abspath(str(dll_path or payload_dll()))
    if not os.path.isfile(target_path):
        raise InjectError("桥接 DLL 不存在: %s" % target_path)
    pid = pid or find_pid(process_name)
    if module_loaded(pid, os.path.basename(target_path)):
        return {
            "pid": pid,
            "module_base": None,
            "dll": target_path,
            "already_loaded": True,
        }

    handle = _k32.OpenProcess(PROCESS_ALL_ACCESS, False, pid)
    if not handle:
        err = ctypes.get_last_error()
        raise InjectError("OpenProcess(%d) 失败: %d（需要以管理员权限运行工具箱）" % (pid, err))
    try:
        kernel32_base = next(
            (base for name, base in list_modules(pid) if name.lower() == "kernel32.dll"), 0
        )
        if not kernel32_base:
            raise InjectError("目标进程中找不到 32 位 kernel32.dll")
        load_library = kernel32_base + export_rva(handle, kernel32_base, "LoadLibraryW")

        path_bytes = (target_path + "\0").encode("utf-16-le")
        path_addr = _alloc(handle, len(path_bytes))
        _write(handle, path_addr, path_bytes)

        code = bytearray(b"\x55\x89\xE5")
        code += b"\x68" + struct.pack("<I", path_addr & 0xFFFFFFFF)
        code += b"\xB8" + struct.pack("<I", load_library & 0xFFFFFFFF)
        code += b"\xFF\xD0"
        code += b"\x5D"
        code += b"\xC2\x00\x00"
        code_addr = _alloc(handle, len(code))
        _write(handle, code_addr, bytes(code))

        tid = wt.DWORD(0)
        thread = _k32.CreateRemoteThread(
            handle, None, 0, ctypes.c_void_p(code_addr), None, 0, ctypes.byref(tid)
        )
        if not thread:
            raise InjectError("CreateRemoteThread 失败: %d" % ctypes.get_last_error())
        try:
            _k32.WaitForSingleObject(thread, INFINITE)
            exit_code = wt.DWORD(0)
            _k32.GetExitCodeThread(thread, ctypes.byref(exit_code))
        finally:
            _k32.CloseHandle(thread)
            _k32.VirtualFreeEx(handle, ctypes.c_void_p(code_addr), 0, MEM_RELEASE)
            _k32.VirtualFreeEx(handle, ctypes.c_void_p(path_addr), 0, MEM_RELEASE)

        base = int(exit_code.value)
        if base == 0xC0000005:
            raise InjectError("远程线程 0xC0000005：LoadLibraryW 崩溃")
        if base == 0:
            raise InjectError("LoadLibraryW 返回 0：DLL 加载失败（请确认路径无权限隔离且为 32 位 DLL）")
        return {
            "pid": pid,
            "module_base": hex(base),
            "dll": target_path,
            "already_loaded": False,
        }
    finally:
        _k32.CloseHandle(handle)
