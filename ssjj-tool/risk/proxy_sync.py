"""代理 DLL 版本收敛：保证所有 battle\\*_64 目录里永远只有当前安装包自带的那一份。

设计原则
--------
1. 动态清单：不再在源码里硬编码历史构建 MD5/字节数；构建时自动生成
   risk/proxy/proxy_manifest.json 并随 EXE/安装程序打包；
2. 开发兜底：未生成 manifest 时直接以当前 risk/proxy/hid.dll 与载荷文件为准；
3. 运行期收敛：工具箱启动与进战斗前自动清理旧版本 hid.dll / version.dll / .hid*.dat / *.bak；
4. 残留清理：升级启动时自动清除旧版异常标志与不匹配的代理文件，保留用户正常配置。
"""

from __future__ import annotations

import datetime
import hashlib
import json
import os
import shutil
import threading
from pathlib import Path

_WATCH_LOCK = threading.Lock()
_WATCH_STOP: threading.Event | None = None
_WATCH_THREAD: threading.Thread | None = None

MANIFEST_NAME = "proxy_manifest.json"

LEFTOVERS = ("version.dll", "version.dll.bak", ".hid.dat", ".hid.bak",
             "hid.dll.bak", ".ver.dat", ".ver.bak")

# 所有可能被我们写进 battle 目录的注入载体。
# version.dll 属于旧的代理方案：一旦和 hid.dll 同时存在，一个进程会加载两个代理、
# 注入两次载荷，行为不可预期 —— 这类残留必须能一键清掉。
INJECT_FILES = ("hid.dll", "version.dll", ".hid.dat", ".ver.dat",
                "hid.dll.bak", "version.dll.bak")


def suspend_flag() -> Path:
    base = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local")
    return base / "ssjj-toolbox" / "proxy_sync_off.txt"


def suspended() -> bool:
    """用户手动清理后置位：暂停自动部署，免得被周期巡检立刻补回来。"""
    return suspend_flag().is_file()


def set_suspended(on: bool) -> None:
    p = suspend_flag()
    try:
        if on:
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text("1", encoding="ascii")
        elif p.is_file():
            p.unlink()
    except OSError:
        pass


def remove_all(emit=None) -> dict:
    """清掉所有 battle 目录里的注入 DLL 与残留，回到“纯净官方”状态。

    同时暂停自动部署：否则下次周期巡检会把文件又补回来（实测踩过）。
    要恢复功能请调用 sync_all(force=True)。
    """
    try:
        from risk.proxy import battle_dirs
        dirs = battle_dirs()
    except Exception as exc:
        return {"ok": False, "error": "无法枚举 battle 目录: %r" % (exc,), "removed": []}

    removed, failed, skipped = [], [], []
    for d in dirs:
        d = Path(d)
        if not d.is_dir():
            continue
        busy, why = dir_busy(d)
        if busy:
            skipped.append("%s（%s）" % (d.name, why))
            continue
        for name in INJECT_FILES:
            p = d / name
            if not p.is_file():
                continue
            try:
                p.unlink()
                removed.append(str(p))
            except OSError as exc:
                failed.append("%s (%r)" % (p, exc))
    set_suspended(True)
    if emit:
        emit("[*] 已清理 %d 个文件%s（已暂停自动部署，点“重新部署代理”恢复）"
             % (len(removed), "" if not failed else "，%d 个失败" % len(failed)))
    if skipped and emit:
        emit("[*] 跳过正在使用的目录: " + ", ".join(skipped))
    return {"ok": not failed, "removed": removed, "failed": failed,
            "skipped": skipped, "dirs": [str(d) for d in dirs], "suspended": True}


def status_table() -> list:
    """每个 battle 目录的注入载体状态（给界面显示用）。"""
    try:
        from risk.proxy import battle_dirs
        dirs = battle_dirs()
    except Exception:
        return []
    rows = []
    for d in dirs:
        d = Path(d)
        if not d.is_dir():
            continue
        row = {"dir": str(d), "hid": "-", "version": "-", "leftover": False, "ok": True}
        hid = d / "hid.dll"
        ver = d / "version.dll"
        if hid.is_file():
            try:
                row["hid"] = _md5(hid)[:8]
                exp_md5, _exp_sz = expected_hid_digest()
                ref = exp_md5[:8] if exp_md5 else ""
                row["ok"] = bool(ref and row["hid"] == ref)
            except OSError:
                row["hid"] = "err"
                row["ok"] = False
        if ver.is_file():
            row["version"] = "%d B" % ver.stat().st_size
            row["ok"] = False
        if any((d / n).is_file() for n in (".hid.dat", ".ver.dat")):
            row["leftover"] = True
        rows.append(row)
    return rows


def _md5(path: Path) -> str:
    h = hashlib.md5()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _base_root() -> Path:
    return Path(getattr(__import__("sys"), "_MEIPASS", Path(__file__).resolve().parent.parent))


def canonical() -> Path:
    return _base_root() / "risk" / "proxy" / "hid.dll"


def manifest_path() -> Path:
    return _base_root() / "risk" / "proxy" / MANIFEST_NAME


def load_manifest() -> dict:
    p = manifest_path()
    if not p.is_file():
        return {}
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def write_manifest(version: str = "", out_path: Path | None = None) -> dict:
    """按当前 hid.dll 与载荷文件动态生成构建期校验清单（不再硬编码历史 MD5）。"""
    hid = canonical()
    payload = payload_canonical()
    if not hid.is_file():
        raise FileNotFoundError("找不到代理文件: %s" % hid)
    if not payload.is_file():
        raise FileNotFoundError("找不到载荷文件: %s" % payload)
    data = {
        "version": str(version or "").strip(),
        "built_at": datetime.datetime.now().isoformat(timespec="seconds"),
        "hid_md5": _md5(hid),
        "hid_size": hid.stat().st_size,
        "payload_md5": _md5(payload),
        "payload_size": payload.stat().st_size,
    }
    target = Path(out_path) if out_path else (Path(__file__).resolve().parent / "proxy" / MANIFEST_NAME)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    return data


def _is_valid_pe(path: Path) -> bool:
    try:
        with path.open("rb") as fh:
            return fh.read(2) == b"MZ"
    except OSError:
        return False


def expected_hid_digest() -> tuple[str, int]:
    """返回当前包内期望的 (md5, size)：优先 manifest，其次实时读取内置 hid.dll。"""
    mf = load_manifest()
    if mf.get("hid_md5") and mf.get("hid_size"):
        return str(mf["hid_md5"]), int(mf["hid_size"])
    src = canonical()
    if src.is_file():
        try:
            return _md5(src), src.stat().st_size
        except OSError:
            pass
    return "", 0


def expected_payload_digest() -> tuple[str, int]:
    """返回当前包内期望的载荷 (md5, size)：优先 manifest，其次实时读取内置载荷。"""
    mf = load_manifest()
    if mf.get("payload_md5") and mf.get("payload_size"):
        return str(mf["payload_md5"]), int(mf["payload_size"])
    src = payload_canonical()
    if src.is_file():
        try:
            return _md5(src), src.stat().st_size
        except OSError:
            pass
    return "", 0


def canon_ok() -> tuple[bool, str]:
    """校验当前内置代理文件完整性（存在、为有效 PE、且与随包 manifest 一致）。"""
    src = canonical()
    if not src.is_file():
        return False, "找不到代理源文件: %s" % src
    if not _is_valid_pe(src):
        return False, "代理文件不是有效 DLL: %s" % src
    size = src.stat().st_size
    digest = _md5(src)
    mf = load_manifest()
    if mf.get("hid_md5") and mf.get("hid_size"):
        exp_sz = int(mf["hid_size"])
        exp_md5 = str(mf["hid_md5"])
        if size != exp_sz or digest != exp_md5:
            return False, ("代理文件与随包清单不一致: %d 字节 md5=%s（清单为 %d / %s）"
                           % (size, digest, exp_sz, exp_md5))
    return True, "%d 字节 md5=%s" % (size, digest)


def _battle_pids_by_dir() -> dict:
    """返回 {目录小写: [pid, ...]}：哪些 battle 目录正在被战斗端进程使用。"""
    import ctypes
    from ctypes import wintypes

    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.OpenProcess.restype = wintypes.HANDLE
    k32.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
    k32.QueryFullProcessImageNameW.argtypes = (wintypes.HANDLE, wintypes.DWORD,
                                               wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD))

    class PE32(ctypes.Structure):
        _fields_ = [("dwSize", wintypes.DWORD), ("cntUsage", wintypes.DWORD),
                    ("th32ProcessID", wintypes.DWORD), ("th32DefaultHeapID", ctypes.c_void_p),
                    ("th32ModuleID", wintypes.DWORD), ("cntThreads", wintypes.DWORD),
                    ("th32ParentProcessID", wintypes.DWORD), ("pcPriClassBase", ctypes.c_long),
                    ("dwFlags", wintypes.DWORD), ("szExeFile", wintypes.WCHAR * 260)]

    k32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
    snap = k32.CreateToolhelp32Snapshot(0x2, 0)
    out: dict = {}
    if snap == wintypes.HANDLE(-1).value:
        return out
    try:
        e = PE32()
        e.dwSize = ctypes.sizeof(e)
        ok = k32.Process32FirstW(snap, ctypes.byref(e))
        while ok:
            if e.szExeFile.lower() == "ssjj_battleclient_unity.exe":
                h = k32.OpenProcess(0x1000, False, e.th32ProcessID)  # QUERY_LIMITED
                if h:
                    try:
                        buf = ctypes.create_unicode_buffer(520)
                        size = wintypes.DWORD(520)
                        if k32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(size)):
                            parent = str(Path(buf.value).parent).lower()
                            out.setdefault(parent, []).append(e.th32ProcessID)
                    finally:
                        k32.CloseHandle(h)
            ok = k32.Process32NextW(snap, ctypes.byref(e))
    finally:
        k32.CloseHandle(snap)
    return out


def dir_busy(d) -> tuple[bool, str]:
    """目录是否正在被使用：只看有没有战斗端进程从这儿启动。

    注意：不能把 .hid*.dat 的存在当成"使用中"——进程退出后它照样留着，
    那样目录会被永久跳过。残留交给 sync 的清理逻辑处理。
    """
    d = Path(d)
    busy_map = _battle_pids_by_dir()
    key = str(d).lower()
    if key in busy_map:
        return True, "战斗端运行中(pid=%s)" % ",".join(str(x) for x in busy_map[key])
    return False, ""


def _is_leftover(name: str) -> bool:
    """`.hid.dat` / `.hid1.dat` … / `.ver.dat` / `*.bak` 都算残留。"""
    low = name.lower()
    if low in LEFTOVERS:
        return True
    if low.startswith(".hid") and low.endswith(".dat"):
        return True
    if low.startswith(".ver") and low.endswith(".dat"):
        return True
    return False


def sync_all(emit=None, force=False) -> dict:
    """把所有 battle 目录的 hid.dll 拉回唯一版本，并清掉残留。

    force=False 时如果处于"手动清理"状态就跳过，避免把用户刚清掉的文件又补回来。
    """
    if not force and suspended():
        if emit:
            emit("[*] 代理部署处于暂停状态（手动清理过），跳过自动同步")
        return {"ok": True, "skipped": True, "fixed": [], "already": [], "dirs": []}
    if force:
        set_suspended(False)
    try:
        from risk.proxy import battle_dirs
        dirs = battle_dirs()
    except Exception as exc:
        return {"ok": False, "error": "无法枚举 battle 目录: %r" % (exc,), "fixed": [], "dirs": []}

    ok, detail = canon_ok()
    if not ok:
        if emit:
            emit("[!] proxy-sync: %s" % detail)
        return {"ok": False, "error": detail, "fixed": [], "dirs": [str(d) for d in dirs]}

    src = canonical()
    # 跳过当前正在运行战斗端的目录：避免战斗期间把已改名收起的 hid.dll 每隔几秒重新拷回去，
    # 导致 guard 不断改名生成 .hid1.dat ~ .hid9.dat 并在活跃目录反复写入文件。
    active_norm = set()
    try:
        from risk.guard import active_battle_dirs
        active_norm = {os.path.normcase(os.path.abspath(str(x))) for x in active_battle_dirs()}
    except Exception:
        pass

    fixed, already, cleaned, skipped_active = [], [], [], []
    for d in dirs:
        d = Path(d)
        if not d.is_dir():
            continue
        # 双重判定：正在跑战斗端，或代理已自我改名（说明目录已被接管）
        busy, why = dir_busy(d)
        if not busy and os.path.normcase(os.path.abspath(str(d))) in active_norm:
            busy, why = True, "guard 报告使用中"
        if busy:
            skipped_active.append("%s(%s)" % (d.name, why))
            continue
        target = d / "hid.dll"
        need = True
        if target.is_file():
            try:
                need = _md5(target) != _md5(src) or target.stat().st_size != src.stat().st_size
            except OSError:
                need = True
        if need:
            try:
                shutil.copy2(src, target)
                fixed.append(str(target))
            except OSError as exc:
                if emit:
                    emit("[!] proxy-sync: 写入失败 %s (%r)" % (target, exc))
        else:
            already.append(str(target))

        # 清残留：.hid.dat / .hid1.dat … .hid9.dat / .ver*.dat / *.bak
        try:
            names = [p.name for p in d.iterdir() if p.is_file() and _is_leftover(p.name)]
        except OSError:
            names = []
        for name in names:
            p = d / name
            if p.is_file():
                try:
                    p.unlink()
                    cleaned.append(str(p))
                except OSError:
                    pass

    # 记录本次收敛结果，方便诊断导出时一眼看出有没有漂移
    exp_md5, exp_sz = expected_hid_digest()
    try:
        tb = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local") / "ssjj-toolbox"
        tb.mkdir(parents=True, exist_ok=True)
        (tb / "proxy_sync.json").write_text(json.dumps({
            "hid_md5": exp_md5,
            "hid_size": exp_sz,
            "dirs": [str(x) for x in dirs],
            "fixed": fixed,
            "already": already,
            "cleaned": cleaned,
        }, ensure_ascii=False, indent=2), encoding="utf-8")
    except OSError:
        pass

    if skipped_active and emit:
        emit("[*] proxy-sync: 跳过 %d 个正在使用的目录: %s"
             % (len(skipped_active), ", ".join(os.path.basename(x) for x in skipped_active)))
    if emit and (fixed or cleaned):
        emit("[*] proxy-sync: 修正 %d 个目录、清理 %d 个残留（当前代理 %s）"
             % (len(fixed), len(cleaned), exp_md5[:8]))
    return {"ok": True, "fixed": fixed, "already": already,
            "cleaned": cleaned, "skipped_active": skipped_active, "dirs": [str(d) for d in dirs]}


def verify(emit=None) -> bool:
    """只检查不修改：所有目录是否都与当前随包代理一致。"""
    ok, detail = canon_ok()
    if not ok:
        if emit:
            emit("[!] " + detail)
        return False
    try:
        from risk.proxy import battle_dirs
        dirs = battle_dirs()
    except Exception:
        return False
    ref, _exp_sz = expected_hid_digest()
    bad = []
    for d in dirs:
        p = Path(d) / "hid.dll"
        if not p.is_file() or (ref and _md5(p) != ref):
            bad.append(str(p))
    if bad and emit:
        emit("[!] 以下目录与当前代理不一致: " + ", ".join(bad))
    return not bad


def payload_canonical() -> Path:
    return _base_root() / "risk" / "payload" / "bin" / "System.Configuration.Install.dll"


def payload_canon_ok() -> tuple[bool, str]:
    """校验当前内置托管载荷完整性（存在、为有效 PE、且与随包 manifest 一致）。"""
    src = payload_canonical()
    if not src.is_file():
        return False, "找不到载荷文件: %s" % src
    if not _is_valid_pe(src):
        return False, "载荷文件不是有效 DLL: %s" % src
    size = src.stat().st_size
    digest = _md5(src)
    mf = load_manifest()
    if mf.get("payload_md5") and mf.get("payload_size"):
        exp_sz = int(mf["payload_size"])
        exp_md5 = str(mf["payload_md5"])
        if size != exp_sz or digest != exp_md5:
            return False, ("载荷与随包清单不一致: %d 字节 md5=%s（清单为 %d / %s）"
                           % (size, digest, exp_sz, exp_md5))
    return True, "%d 字节 md5=%s" % (size, digest)


def start_watcher(interval: float = 6.0, emit=None) -> threading.Thread | None:
    """启动受控的周期代理防篡改巡检线程，可通过 stop_watcher() 安全终止。"""
    global _WATCH_STOP, _WATCH_THREAD
    with _WATCH_LOCK:
        if _WATCH_THREAD is not None and _WATCH_THREAD.is_alive():
            return _WATCH_THREAD
        stop_ev = threading.Event()
        _WATCH_STOP = stop_ev

        def _loop():
            while not stop_ev.wait(timeout=max(1.0, float(interval))):
                try:
                    res = sync_all()
                    if emit and res.get("fixed"):
                        emit("[*] proxy-sync 周期修正: %d 个目录已拉回基线" % len(res["fixed"]))
                except Exception:
                    pass

        t = threading.Thread(target=_loop, name="ssjj-proxy-sync", daemon=True)
        _WATCH_THREAD = t
        t.start()
        return t


def stop_watcher(timeout: float = 2.0) -> None:
    """停止代理巡检线程，避免退出卸载时出现竞态回写。"""
    global _WATCH_STOP, _WATCH_THREAD
    with _WATCH_LOCK:
        ev = _WATCH_STOP
        t = _WATCH_THREAD
        _WATCH_STOP = None
        _WATCH_THREAD = None
    if ev is not None:
        ev.set()
    if t is not None and t.is_alive():
        t.join(timeout=timeout)


def main(argv=None) -> int:
    argv = list(__import__("sys").argv[1:] if argv is None else argv)
    cmd = argv[0] if argv else "status"
    if cmd == "sync":
        res = sync_all(emit=print)
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return 0 if res.get("ok") else 1
    if cmd == "verify":
        return 0 if verify(emit=print) else 1
    ok, detail = canon_ok()
    print("基线: %s" % detail)
    print("一致: %s" % ("是" if verify(emit=print) else "否"))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
