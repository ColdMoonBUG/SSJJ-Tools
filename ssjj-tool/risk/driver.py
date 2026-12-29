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
    """返回 (本地配置目录, 驱动文件绝对路径, 开关文件)。

    驱动服务要求固定绝对路径。默认仍放在 %LOCALAPPDATA%\\ssjj-toolbox\\driver；
    若 LOCALAPPDATA 含中文/非 ASCII 字符（中文用户名），自动回退到
    %PROGRAMDATA%\\SSJJ-Toolbox\\driver 这个纯 ASCII、公共可写路径，
    避免中文路径在驱动加载/代码完整性校验阶段引发兼容问题。
    也可通过环境变量 SSJJ_DRIVER_DIR 显式指定目录。
    """
    base = Path(os.environ.get("LOCALAPPDATA") or (Path.home() / "AppData" / "Local"))
    toolbox = base / "ssjj-toolbox"
    flag = toolbox / "driver_on.txt"
    override = str(os.environ.get("SSJJ_DRIVER_DIR") or "").strip()
    if override:
        driver_dir = Path(override)
    else:
        default = toolbox / "driver"
        public = Path(os.environ.get("PROGRAMDATA") or r"C:\ProgramData")
        driver_dir = default if str(default).isascii() else (public / "SSJJ-Toolbox" / "driver")
    return toolbox, driver_dir / "Drive.vmp.sys", flag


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
    if not dst.is_file() or dst.stat().st_size != src.stat().st_size:
        return False, "驱动复制后被安全软件拦截或删除: %s" % dst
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
        2: "找不到驱动文件（可能刚复制完就被安全软件隔离或删除）",
        5: "权限不足（需要管理员）",
        193: "驱动文件损坏或系统架构不匹配",
        225: "文件被 Windows Defender 或其他安全软件拦截",
        577: "签名校验失败（驱动未通过系统校验，需要 EV/WHQL 签名或测试签名）",
        1056: "服务已在运行",
        1072: "旧服务已标记删除（请稍等卸载完成或重启电脑后重试）",
        1073: "服务已存在",
        1275: "驱动被策略阻止加载",
        4551: "系统代码完整性/易受攻击驱动阻止列表已拦下此驱动（请检查 Windows 安全中心→设备安全性→内核隔离）",
    }
    return "err=%d %s" % (code, hints.get(code, ""))


def _read_reg_dword(hive, subkey: str, value_name: str):
    try:
        import winreg
        with winreg.OpenKey(hive, subkey) as key:
            return bool(winreg.QueryValueEx(key, value_name)[0])
    except Exception:
        return None


def _env_diagnostics() -> dict:
    """只读检查与内核驱动加载相关的系统策略。"""
    import winreg
    info: dict = {
        "secure_boot": _read_reg_dword(
            winreg.HKEY_LOCAL_MACHINE,
            r"SYSTEM\CurrentControlSet\Control\SecureBoot\State",
            "UEFISecureBootEnabled",
        ),
        "vbs_policy": _read_reg_dword(
            winreg.HKEY_LOCAL_MACHINE,
            r"SYSTEM\CurrentControlSet\Control\CI\Policy",
            "VerifiedAndReputablePolicyState",
        ),
        "hvci": _read_reg_dword(
            winreg.HKEY_LOCAL_MACHINE,
            r"SYSTEM\CurrentControlSet\Control\DeviceGuard\Scenarios\HypervisorEnforcedCodeIntegrity",
            "Enabled",
        ),
        "driver_blocklist": _read_reg_dword(
            winreg.HKEY_LOCAL_MACHINE,
            r"SYSTEM\CurrentControlSet\Control\CI\Config",
            "VulnerableDriverBlocklistEnable",
        ),
    }
    try:
        import ctypes.wintypes as wt
        tok = wt.HANDLE()
        adv = ctypes.WinDLL("advapi32", use_last_error=True)
        adv.OpenProcessToken.argtypes = (wt.HANDLE, wt.DWORD, ctypes.POINTER(wt.HANDLE))
        adv.GetTokenInformation.argtypes = (wt.HANDLE, ctypes.c_int, ctypes.c_void_p,
                                            wt.DWORD, ctypes.POINTER(wt.DWORD))
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        if adv.OpenProcessToken(k32.GetCurrentProcess(), 0x0008, ctypes.byref(tok)):
            elev = ctypes.c_int(0)
            size = ctypes.c_ulong()
            adv.GetTokenInformation(tok, 20, ctypes.byref(elev), ctypes.sizeof(elev), ctypes.byref(size))
            adv.CloseHandle(tok)
            info["elevated"] = bool(elev.value)
    except Exception:
        info["elevated"] = None
    return info


def _service_info(adv) -> dict:
    """查询服务的当前状态与 ImagePath。"""
    info = {"running": False, "image_path": "", "exists": False}
    scm = adv.OpenSCManagerW(None, None, SC_MANAGER_CONNECT)
    if not scm:
        return info
    try:
        svc = adv.OpenServiceW(scm, SERVICE_NAME, SERVICE_QUERY_STATUS | 0x0000_0100)  # SERVICE_QUERY_CONFIG
        if not svc:
            return info
        try:
            info["exists"] = True
            adv.QueryServiceStatus.argtypes = (wintypes.HANDLE, ctypes.c_void_p)
            buf = (ctypes.c_byte * 36)()
            if adv.QueryServiceStatus(svc, ctypes.byref(buf)):
                info["running"] = ctypes.cast(
                    ctypes.addressof(buf) + 4, ctypes.POINTER(wintypes.DWORD)
                ).contents.value == 4
            adv.QueryServiceConfigW.argtypes = (
                wintypes.HANDLE, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD)
            )
            adv.QueryServiceConfigW.restype = wintypes.BOOL
            need = wintypes.DWORD()
            # 第一次调用：缓冲区为 0，GetLastError=122 表示所需字节数
            ctypes.set_last_error(0)
            if not adv.QueryServiceConfigW(svc, None, 0, ctypes.byref(need)) and ctypes.get_last_error() == 122:
                cfg_buf = ctypes.create_string_buffer(need.value)
                if adv.QueryServiceConfigW(svc, cfg_buf, need.value, ctypes.byref(need)):
                    # QUERY_SERVICE_CONFIGW: serviceType(4), startType(4), errorControl(4),
                    # binaryPathName(wchar*), loadOrderGroup(wchar*)...
                    ptr = ctypes.cast(ctypes.addressof(cfg_buf) + 12, ctypes.POINTER(ctypes.c_wchar_p))
                    info["image_path"] = ptr.contents.value or ""
        finally:
            adv.CloseServiceHandle(svc)
    finally:
        adv.CloseServiceHandle(scm)
    return info


def _service_running(adv) -> bool:
    return bool(_service_info(adv).get("running"))


def load() -> tuple[bool, str]:
    """部署并启动驱动服务。

    失败时附带只读环境诊断（管理员、Secure Boot、VBS 状态），
    让使用者能立刻判断是权限问题还是平台签名策略问题，而不是反复重试。
    """
    ok, msg = deploy()
    if not ok:
        return False, msg
    path = msg

    adv = _api()
    adv.QueryServiceStatus.argtypes = (wintypes.HANDLE, ctypes.c_void_p)
    scm = adv.OpenSCManagerW(None, None, SC_MANAGER_CREATE_SERVICE | SC_MANAGER_CONNECT)
    if not scm:
        return False, "OpenSCManager 失败: " + _err()

    def _fail(prefix: str, created: bool = False) -> tuple[bool, str]:
        env = _env_diagnostics()
        extra = []
        if env.get("elevated") is False:
            extra.append("请以管理员身份运行工具箱")
        if env.get("secure_boot"):
            extra.append("Secure Boot 已启用")
        if env.get("hvci"):
            extra.append("内核隔离/内存完整性(HVCI) 已启用")
        if env.get("driver_blocklist"):
            extra.append("易受攻击驱动阻止列表已启用")
        if env.get("vbs_policy"):
            extra.append("VBS/代码完整性策略已启用")
        diag = "；".join(extra)
        return False, (prefix + _err() +
                       ("（已创建服务但启动失败）" if created else "") +
                       ("\n诊断：" + diag if diag else "") +
                       "\n服务路径: " + path)

    service_path = f'"{path}"' if (" " in path and not path.startswith('"')) else path

    try:
        # 服务已存在：检查 ImagePath 是否指向当前驱动路径
        existing = _service_info(adv)
        old_path = str(existing.get("image_path") or "")
        need_change = bool(old_path) and os.path.normcase(old_path.strip('"')) != os.path.normcase(path)
        svc = None
        created = False
        if existing.get("exists"):
            if need_change:
                old = adv.OpenServiceW(scm, SERVICE_NAME, SERVICE_STOP | DELETE)
                if old:
                    if existing.get("running"):
                        adv.ControlService(old, SERVICE_CONTROL_STOP, None)
                    adv.DeleteService(old)
                    adv.CloseServiceHandle(old)
                existing["exists"] = False
                existing["running"] = False
            elif existing.get("running"):
                return True, "驱动已在运行（%s）" % SERVICE_NAME
            else:
                svc = adv.OpenServiceW(scm, SERVICE_NAME, SERVICE_START | SERVICE_STOP | DELETE)
                if not svc:
                    return _fail("OpenService 失败: ")
        if not existing.get("exists"):
            svc = adv.CreateServiceW(
                scm, SERVICE_NAME, DISPLAY_NAME,
                SERVICE_START | SERVICE_STOP | SERVICE_QUERY_STATUS | DELETE,
                SERVICE_KERNEL_DRIVER, SERVICE_DEMAND_START, SERVICE_ERROR_NORMAL,
                service_path, None, None, None, None, None)
            created = bool(svc)
            if not svc and ctypes.get_last_error() != 1073:
                return _fail("CreateService 失败: ")
        if svc is None:
            svc = adv.OpenServiceW(scm, SERVICE_NAME, SERVICE_START | SERVICE_STOP | DELETE)
            if not svc:
                return _fail("OpenService 失败: ")
        try:
            if adv.StartServiceW(svc, 0, None):
                return True, "驱动已加载并启动（%s）" % SERVICE_NAME
            code = ctypes.get_last_error()
            if code == 1056 or _service_running(adv):
                return True, "驱动已在运行（%s）" % SERVICE_NAME
            return _fail("StartService 失败: ", created)
        finally:
            adv.CloseServiceHandle(svc)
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
    local_driver = Path(os.environ.get("LOCALAPPDATA") or (Path.home() / "AppData" / "Local")) / "ssjj-toolbox" / "driver"
    st = {
        "enabled": enabled(),
        "deployed": dst.is_file(),
        "deployed_path": str(dst),
        "deployed_size": dst.stat().st_size if dst.is_file() else 0,
        "source": str(source_path()),
        "source_exists": source_path().is_file(),
        "driver_dir_source": ("SSJJ_DRIVER_DIR" if os.environ.get("SSJJ_DRIVER_DIR") else
                              ("ASCII_LOCALAPPDATA" if str(local_driver).isascii()
                               else "PROGRAMDATA_FALLBACK")),
        "environment": _env_diagnostics(),
    }
    try:
        adv = _api()
        st["running"] = _service_running(adv)
    except Exception:
        st["running"] = None
    return st


def ensure_if_enabled(emit=print) -> None:
    """工具箱启动时调用：开关打开就确保驱动在位。

    明确区分「服务启动失败」与「系统策略不允许加载」：
    Secure Boot / VBS 下无签名驱动会被代码完整性拦截，此时应继续以无驱动模式运行，
    并把原因与可操作提示显示给用户，而不是静默失败或反复重试。
    """
    if not enabled():
        return
    ok, msg = load()
    try:
        emit("[%s] 驱动: %s" % ("OK" if ok else "!", msg))
    except Exception:
        pass
    if not ok:
        env = _env_diagnostics()
        if env.get("secure_boot") or env.get("vbs_policy") or "577" in msg or "1275" in msg or "4551" in msg:
            try:
                emit("[!] 系统启用了 Secure Boot / VBS 代码完整性保护，未签名驱动无法加载；"
                     "工具箱已自动降级为无驱动模式，可在「设置→进程、驱动与软件更新」查看环境诊断。")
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
