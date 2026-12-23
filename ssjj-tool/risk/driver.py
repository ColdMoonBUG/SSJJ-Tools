"""内置驱动加载：把 risk/driver/Drive.vmp.sys 作为内核服务装上并启动。

设计要点：
  · 开关默认关闭，只有 %LOCALAPPDATA%\\ssjj-toolbox\\driver_on.txt 内容为 1 时才加载；
  · 装载走 advapi32 的 CreateServiceW + StartServiceW（等价 sc create/start），
    不依赖 sc.exe，避免被外壳拦截；
  · 服务名与显示名都做成中性名字，避免直接暴露特征；
  · 全程返回 (ok, message)，失败时带上 Win32 错误码方便定位
    （常见：5=权限不足、577=签名校验失败、1275=驱动被阻止加载）。
"""

from __future__ import annotations

import ctypes
import os
import shutil
import sys
from ctypes import wintypes
from pathlib import Path

SERVICE_NAME = "DsmFxHost"
DISPLAY_NAME = "DsmFx Host"
DEVICE_PATH = r"\\.\DSFXZA"

SERVICE_KERNEL_DRIVER = 0x00000001
SERVICE_DEMAND_START = 0x00000003
SERVICE_ERROR_NORMAL = 0x00000001
SC_MANAGER_CREATE_SERVICE = 0x0002
SC_MANAGER_CONNECT = 0x0001
SERVICE_START = 0x0010
SERVICE_STOP = 0x0020
SERVICE_QUERY_STATUS = 0x0004
DELETE = 0x00010000
SERVICE_CONTROL_STOP = 0x00000001


def _paths():
    base = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local")
    toolbox = base / "ssjj-toolbox"
    return toolbox, toolbox / "driver" / "Drive.vmp.sys", toolbox / "driver_on.txt"


def source_path() -> Path:
    """驱动源文件位置：冻结版在 _MEIPASS 里，源码版在 risk/driver/。"""
    here = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent.parent))
    return here / "risk" / "driver" / "Drive.vmp.sys"


def enabled() -> bool:
    """默认开启：只有显式写 0 才关闭。

    2.0.4 起驱动回归默认开启 —— 实测「纯净 hook 不加驱动」会在几秒内被
    npgg 卸载崩溃带走（0xfb3f），而「加驱动」能正常打满。驱动是前提，
    纯净 hook 是去掉自找的麻烦，两者配合才是完整方案。
    """
    _tb, _dst, flag = _paths()
    try:
        if not flag.is_file():
            return True
        return flag.read_text(encoding="ascii", errors="ignore").strip() != "0"
    except OSError:
        return True


def set_enabled(on: bool) -> None:
    _tb, _dst, flag = _paths()
    flag.parent.mkdir(parents=True, exist_ok=True)
    flag.write_text("1" if on else "0", encoding="ascii")


def deploy() -> tuple[bool, str]:
    """把驱动复制到稳定路径（服务必须从固定绝对路径加载）。"""
    _tb, dst, _flag = _paths()
    src = source_path()
    if not src.is_file():
        return False, "找不到驱动文件: %s" % src
    dst.parent.mkdir(parents=True, exist_ok=True)
    if not dst.is_file() or dst.stat().st_size != src.stat().st_size:
        shutil.copy2(src, dst)
    return True, str(dst)


def _api():
    adv = ctypes.WinDLL("advapi32", use_last_error=True)
    adv.OpenSCManagerW.restype = wintypes.HANDLE
    adv.OpenSCManagerW.argtypes = (wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD)
    adv.CreateServiceW.restype = wintypes.HANDLE
    adv.CreateServiceW.argtypes = (wintypes.HANDLE, wintypes.LPCWSTR, wintypes.LPCWSTR,
                                   wintypes.DWORD, wintypes.DWORD, wintypes.DWORD,
                                   wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR,
                                   ctypes.POINTER(wintypes.DWORD), wintypes.LPCWSTR,
                                   wintypes.LPCWSTR, wintypes.LPCWSTR)
    adv.OpenServiceW.restype = wintypes.HANDLE
    adv.OpenServiceW.argtypes = (wintypes.HANDLE, wintypes.LPCWSTR, wintypes.DWORD)
    adv.StartServiceW.argtypes = (wintypes.HANDLE, wintypes.DWORD,
                                  ctypes.POINTER(wintypes.LPCWSTR))
    adv.ControlService.argtypes = (wintypes.HANDLE, wintypes.DWORD, ctypes.c_void_p)
    adv.DeleteService.argtypes = (wintypes.HANDLE,)
    adv.CloseServiceHandle.argtypes = (wintypes.HANDLE,)
    return adv


def _err() -> str:
    code = ctypes.get_last_error()
    hints = {
        5: "权限不足（需要管理员）",
        577: "签名校验失败（驱动未通过系统校验，需要测试签名或关闭强制签名）",
        1275: "驱动被策略阻止加载",
        4551: "系统代码完整性/易受攻击驱动阻止列表已拦下此驱动（请检查 Windows 安全中心→设备安全性→内核隔离）",
        1073: "服务已存在",
        1056: "服务已在运行",
    }
    return "err=%d %s" % (code, hints.get(code, ""))


def load() -> tuple[bool, str]:
    """部署并启动驱动服务。"""
    ok, msg = deploy()
    if not ok:
        return False, msg
    path = msg

    adv = _api()
    scm = adv.OpenSCManagerW(None, None, SC_MANAGER_CREATE_SERVICE | SC_MANAGER_CONNECT)
    if not scm:
        return False, "OpenSCManager 失败: " + _err()
    try:
        svc = adv.CreateServiceW(
            scm, SERVICE_NAME, DISPLAY_NAME,
            SERVICE_START | SERVICE_STOP | SERVICE_QUERY_STATUS | DELETE,
            SERVICE_KERNEL_DRIVER, SERVICE_DEMAND_START, SERVICE_ERROR_NORMAL,
            path, None, None, None, None, None)
        created = bool(svc)
        if not svc:
            code = ctypes.get_last_error()
            if code != 1073:            # 1073 = 已存在
                return False, "CreateService 失败: " + _err()
            svc = adv.OpenServiceW(scm, SERVICE_NAME, SERVICE_START | SERVICE_STOP | DELETE)
            if not svc:
                return False, "OpenService 失败: " + _err()

        if adv.StartServiceW(svc, 0, None):
            adv.CloseServiceHandle(svc)
            return True, "驱动已加载并启动（%s）" % SERVICE_NAME

        code = ctypes.get_last_error()
        adv.CloseServiceHandle(svc)
        if code == 1056:
            return True, "驱动已在运行（%s）" % SERVICE_NAME
        return False, ("StartService 失败: " + _err() +
                       ("（已创建服务但启动失败）" if created else "") +
                       "\n服务路径: " + path)
    finally:
        adv.CloseServiceHandle(scm)


def unload(delete: bool = True) -> tuple[bool, str]:
    adv = _api()
    scm = adv.OpenSCManagerW(None, None, SC_MANAGER_CONNECT)
    if not scm:
        return False, "OpenSCManager 失败: " + _err()
    try:
        svc = adv.OpenServiceW(scm, SERVICE_NAME, SERVICE_STOP | DELETE)
        if not svc:
            return False, "OpenService 失败（可能没装）: " + _err()
        try:
            adv.ControlService(svc, SERVICE_CONTROL_STOP, None)
            if delete:
                adv.DeleteService(svc)
            return True, "驱动服务已停止" + ("并删除" if delete else "")
        finally:
            adv.CloseServiceHandle(svc)
    finally:
        adv.CloseServiceHandle(scm)


def status() -> dict:
    _tb, dst, _flag = _paths()
    return {
        "enabled": enabled(),
        "deployed": dst.is_file(),
        "deployed_path": str(dst),
        "deployed_size": dst.stat().st_size if dst.is_file() else 0,
        "source": str(source_path()),
        "source_exists": source_path().is_file(),
    }


def ensure_if_enabled(emit=print) -> None:
    """工具箱启动时调用：开关打开就确保驱动在位。"""
    if not enabled():
        return
    ok, msg = load()
    try:
        emit("[%s] 驱动: %s" % ("OK" if ok else "!", msg))
    except Exception:
        pass


def main(argv=None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    cmd = argv[0] if argv else "status"
    if cmd == "on":
        set_enabled(True)
        ok, msg = load()
        print(("[OK] " if ok else "[FAIL] ") + msg)
        return 0 if ok else 1
    if cmd == "off":
        set_enabled(False)
        ok, msg = unload()
        print(("[OK] " if ok else "[!] ") + msg)
        return 0
    if cmd == "load":
        ok, msg = load()
        print(("[OK] " if ok else "[FAIL] ") + msg)
        return 0 if ok else 1
    if cmd == "unload":
        ok, msg = unload()
        print(("[OK] " if ok else "[FAIL] ") + msg)
        return 0 if ok else 1
    import json
    print(json.dumps(status(), ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
