#!/usr/bin/env python3
"""
Read-only runtime probe for SSJJ_BattleClient_Unity.exe.

Strictly read-only:
  - Enumerates target processes (PID, full path, architecture).
  - Probes OpenProcess with PROCESS_QUERY_LIMITED_INFORMATION (0x1000) and
    PROCESS_VM_READ | PROCESS_QUERY_INFORMATION (0x0410), recording exact Win32 error codes.
  - If readable, enumerates base address and size of key modules:
    SSJJ_BattleClient_Unity.exe, UnityPlayer.dll, mono-2.0-bdwgc.dll.
  - Never modifies memory, never bypasses anti-cheat, never strips handle protection.
"""

from __future__ import annotations

import argparse
import ctypes
from ctypes import wintypes
import datetime
import json
import sys
from typing import Any

TH32CS_SNAPPROCESS = 0x00000002
INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value

PROCESS_VM_READ = 0x0010
PROCESS_QUERY_INFORMATION = 0x0400
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000

LIST_MODULES_ALL = 0x03
ERROR_ACCESS_DENIED = 5

TARGET_MODULES = (
    "SSJJ_BattleClient_Unity.exe",
    "UnityPlayer.dll",
    "mono-2.0-bdwgc.dll",
)


class PROCESSENTRY32W(ctypes.Structure):
    _fields_ = [
        ("dwSize", wintypes.DWORD),
        ("cntUsage", wintypes.DWORD),
        ("th32ProcessID", wintypes.DWORD),
        ("th32DefaultHeapID", ctypes.c_size_t),
        ("th32ModuleID", wintypes.DWORD),
        ("cntThreads", wintypes.DWORD),
        ("th32ParentProcessID", wintypes.DWORD),
        ("pcPriClassBase", wintypes.LONG),
        ("dwFlags", wintypes.DWORD),
        ("szExeFile", wintypes.WCHAR * 260),
    ]


class MODULEINFO(ctypes.Structure):
    _fields_ = [
        ("lpBaseOfDll", ctypes.c_void_p),
        ("SizeOfImage", wintypes.DWORD),
        ("EntryPoint", ctypes.c_void_p),
    ]


kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
psapi = ctypes.WinDLL("psapi", use_last_error=True)

kernel32.CreateToolhelp32Snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]
kernel32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE

kernel32.Process32FirstW.argtypes = [wintypes.HANDLE, ctypes.POINTER(PROCESSENTRY32W)]
kernel32.Process32FirstW.restype = wintypes.BOOL

kernel32.Process32NextW.argtypes = [wintypes.HANDLE, ctypes.POINTER(PROCESSENTRY32W)]
kernel32.Process32NextW.restype = wintypes.BOOL

kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
kernel32.OpenProcess.restype = wintypes.HANDLE

kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
kernel32.CloseHandle.restype = wintypes.BOOL

kernel32.IsWow64Process.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.BOOL)]
kernel32.IsWow64Process.restype = wintypes.BOOL

kernel32.QueryFullProcessImageNameW.argtypes = [
    wintypes.HANDLE,
    wintypes.DWORD,
    wintypes.LPWSTR,
    ctypes.POINTER(wintypes.DWORD),
]
kernel32.QueryFullProcessImageNameW.restype = wintypes.BOOL

psapi.EnumProcessModulesEx.argtypes = [
    wintypes.HANDLE,
    ctypes.POINTER(wintypes.HMODULE),
    wintypes.DWORD,
    ctypes.POINTER(wintypes.DWORD),
    wintypes.DWORD,
]
psapi.EnumProcessModulesEx.restype = wintypes.BOOL

psapi.GetModuleBaseNameW.argtypes = [
    wintypes.HANDLE,
    wintypes.HMODULE,
    wintypes.LPWSTR,
    wintypes.DWORD,
]
psapi.GetModuleBaseNameW.restype = wintypes.DWORD

psapi.GetModuleFileNameExW.argtypes = [
    wintypes.HANDLE,
    wintypes.HMODULE,
    wintypes.LPWSTR,
    wintypes.DWORD,
]
psapi.GetModuleFileNameExW.restype = wintypes.DWORD

psapi.GetModuleInformation.argtypes = [
    wintypes.HANDLE,
    wintypes.HMODULE,
    ctypes.POINTER(MODULEINFO),
    wintypes.DWORD,
]
psapi.GetModuleInformation.restype = wintypes.BOOL


def format_win32_error(err: int) -> str:
    if err == 0:
        return "ERROR_SUCCESS (0)"
    if err == ERROR_ACCESS_DENIED:
        return "ERROR_ACCESS_DENIED (5)"
    try:
        msg = ctypes.FormatError(err).strip()
        return f"Win32Error({err}): {msg}"
    except Exception:
        return f"Win32Error({err})"


def find_processes(target_name: str) -> list[dict[str, Any]]:
    snap = kernel32.CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0)
    if snap == INVALID_HANDLE_VALUE or not snap:
        err = ctypes.get_last_error()
        raise OSError(err, f"CreateToolhelp32Snapshot failed: {format_win32_error(err)}")

    matches: list[dict[str, Any]] = []
    try:
        entry = PROCESSENTRY32W()
        entry.dwSize = ctypes.sizeof(PROCESSENTRY32W)
        ok = kernel32.Process32FirstW(snap, ctypes.byref(entry))
        while ok:
            if entry.szExeFile.lower() == target_name.lower():
                matches.append(
                    {
                        "pid": int(entry.th32ProcessID),
                        "ppid": int(entry.th32ParentProcessID),
                        "name": entry.szExeFile,
                    }
                )
            ok = kernel32.Process32NextW(snap, ctypes.byref(entry))
    finally:
        kernel32.CloseHandle(snap)
    return matches


def query_image_path(handle: wintypes.HANDLE) -> str | None:
    buf_len = wintypes.DWORD(1024)
    buf = ctypes.create_unicode_buffer(buf_len.value)
    if kernel32.QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(buf_len)):
        return buf.value
    return None


def query_architecture(handle: wintypes.HANDLE) -> str:
    wow64 = wintypes.BOOL(False)
    if not kernel32.IsWow64Process(handle, ctypes.byref(wow64)):
        return "unknown"
    return "x86" if wow64.value else "x64"


def enumerate_target_modules(handle: wintypes.HANDLE) -> dict[str, Any]:
    needed = wintypes.DWORD(0)
    capacity = 1024
    arr = (wintypes.HMODULE * capacity)()
    if not psapi.EnumProcessModulesEx(
        handle,
        arr,
        ctypes.sizeof(arr),
        ctypes.byref(needed),
        LIST_MODULES_ALL,
    ):
        err = ctypes.get_last_error()
        return {"error": format_win32_error(err), "error_code": err, "modules": {}}

    count = min(capacity, needed.value // ctypes.sizeof(wintypes.HMODULE))
    found: dict[str, Any] = {}
    wanted = {m.lower(): m for m in TARGET_MODULES}

    name_buf = ctypes.create_unicode_buffer(260)
    path_buf = ctypes.create_unicode_buffer(1024)

    for i in range(count):
        hmod = arr[i]
        if not hmod:
            continue
        if psapi.GetModuleBaseNameW(handle, hmod, name_buf, len(name_buf)) == 0:
            continue
        base_name = name_buf.value
        key = wanted.get(base_name.lower())
        if not key:
            continue

        full_path = ""
        if psapi.GetModuleFileNameExW(handle, hmod, path_buf, len(path_buf)) > 0:
            full_path = path_buf.value

        mod_info = MODULEINFO()
        if psapi.GetModuleInformation(
            handle, hmod, ctypes.byref(mod_info), ctypes.sizeof(mod_info)
        ):
            base_addr = int(mod_info.lpBaseOfDll or 0)
            size_of_image = int(mod_info.SizeOfImage)
            found[key] = {
                "base_address": f"0x{base_addr:016X}",
                "size_bytes": size_of_image,
                "path": full_path,
            }
        else:
            err = ctypes.get_last_error()
            found[key] = {
                "error": format_win32_error(err),
                "error_code": err,
                "path": full_path,
            }

    return {"error": None, "error_code": 0, "total_modules_scanned": count, "modules": found}


def probe_process(proc: dict[str, Any]) -> dict[str, Any]:
    pid = proc["pid"]
    result: dict[str, Any] = {
        "pid": pid,
        "ppid": proc["ppid"],
        "name": proc["name"],
        "path": None,
        "architecture": "unknown",
        "access_probes": {},
        "handle_protected": False,
        "modules": {},
    }

    # 1. Low privilege: PROCESS_QUERY_LIMITED_INFORMATION
    ctypes.set_last_error(0)
    h_limited = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    err_limited = ctypes.get_last_error() if not h_limited else 0
    result["access_probes"]["PROCESS_QUERY_LIMITED_INFORMATION"] = {
        "desired_access": "0x1000",
        "success": bool(h_limited),
        "win32_error": err_limited,
        "win32_error_text": format_win32_error(err_limited),
    }
    if h_limited:
        try:
            result["path"] = query_image_path(h_limited)
            result["architecture"] = query_architecture(h_limited)
        finally:
            kernel32.CloseHandle(h_limited)

    # 2. Higher privilege: PROCESS_VM_READ | PROCESS_QUERY_INFORMATION
    ctypes.set_last_error(0)
    h_read = kernel32.OpenProcess(PROCESS_VM_READ | PROCESS_QUERY_INFORMATION, False, pid)
    err_read = ctypes.get_last_error() if not h_read else 0
    result["access_probes"]["PROCESS_VM_READ|PROCESS_QUERY_INFORMATION"] = {
        "desired_access": "0x0410",
        "success": bool(h_read),
        "win32_error": err_read,
        "win32_error_text": format_win32_error(err_read),
    }

    if h_read:
        try:
            if not result["path"]:
                result["path"] = query_image_path(h_read)
            if result["architecture"] == "unknown":
                result["architecture"] = query_architecture(h_read)
            result["modules"] = enumerate_target_modules(h_read)
        finally:
            kernel32.CloseHandle(h_read)
    else:
        # Handle protection suspected when limited query succeeds (or process exists)
        # while VM_READ | QUERY_INFORMATION fails with ERROR_ACCESS_DENIED (5).
        result["handle_protected"] = err_read == ERROR_ACCESS_DENIED

    return result


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Read-only runtime probe for SSJJ_BattleClient_Unity.exe"
    )
    parser.add_argument(
        "--process",
        default="SSJJ_BattleClient_Unity.exe",
        help="Target process name (default: SSJJ_BattleClient_Unity.exe)",
    )
    parser.add_argument(
        "--out",
        default=None,
        help="Optional output JSON file path",
    )
    args = parser.parse_args()

    payload: dict[str, Any] = {
        "timestamp_utc": datetime.datetime.now(datetime.timezone.utc).isoformat(),
        "target_process": args.process,
        "status": "unknown",
        "message": "",
        "processes": [],
    }

    try:
        matches = find_processes(args.process)
    except OSError as exc:
        payload["status"] = "error"
        payload["message"] = str(exc)
        output = json.dumps(payload, ensure_ascii=False, indent=2)
        print(output)
        return 1

    if not matches:
        payload["status"] = "not_running"
        payload["message"] = (
            f"Target process '{args.process}' is not currently running."
        )
        output = json.dumps(payload, ensure_ascii=False, indent=2)
        print(output)
        if args.out:
            with open(args.out, "w", encoding="utf-8") as f:
                f.write(output + "\n")
        return 2

    probed = [probe_process(p) for p in matches]
    payload["status"] = "ok"
    payload["message"] = f"Probed {len(probed)} instance(s) of '{args.process}'."
    payload["processes"] = probed

    output = json.dumps(payload, ensure_ascii=False, indent=2)
    print(output)
    if args.out:
        with open(args.out, "w", encoding="utf-8") as f:
            f.write(output + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
