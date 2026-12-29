# -*- coding: utf-8 -*-
"""底层异常残留清理与防抢占模块。

职责：
1. 清理 %LOCALAPPDATA%\\ssjj-toolbox 中旧版本/实验版本遗留的异常开关、驱动、过期日志与外部载荷覆盖文件，
   同时严格保留用户的正常配置（skin_swap.json / streamer_mode.json / visual_cleanse.json /
   quick_login.json / toolbox_settings.json / 缓存路径配置 / 自定义 Mod）。
2. 清理游戏 battle\\*_64 目录中旧版残留的 version.dll / .hid.dat / .ver.dat / *.bak 及非基线 hid.dll。
3. 结束跨目录、跨版本的残留工具箱进程与 --accel-daemon 守护进程，防止多版本互相抢写 DLL 和端口。
4. 兜底还原异常残留的 hosts 劫持记录。
"""
from __future__ import annotations

import hashlib
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

def _expected_hid_digest() -> tuple[str, int]:
    """从随包代理清单或内置 hid.dll 动态获取当前版本期望的 (md5, size)。"""
    try:
        from risk import proxy_sync as _psync
        return _psync.expected_hid_digest()
    except Exception:
        return "", 0

# 旧版本 / 实验版本遗留在 %LOCALAPPDATA%\ssjj-toolbox 的异常文件（白名单外精确清理）
# 注意：driver_on.txt / driver 目录 / proxy_sync_off.txt 自 2.0.1 起是正式功能，
# 不再是"实验残留"，清掉会导致驱动文件丢失、开关被重置。
ABNORMAL_LOCAL_FILES = (
    "risk_hard.txt",
    "gg_mode.txt",
    "drop_delay_ms.txt",
    "drop_rejoin.txt",
    "rejoin_only.txt",
    "gg_activity.log",
    "npgg_timeline.log",
    "System.Configuration.Install.dll",
    "SsjjRisk.dll",
)

ABNORMAL_LOCAL_DIRS = (
    "risk_payload",
)

# battle\*_64 中必须清除的冲突/残留文件（不含当前有效基线 hid.dll）
BATTLE_CONFLICT_FILES = (
    "version.dll",
    "version.dll.bak",
    ".ver.dat",
    ".ver.bak",
    ".hid.dat",
    ".hid.bak",
    "hid.dll.bak",
)


def local_data_dir() -> Path:
    base = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
    return Path(base) / "ssjj-toolbox"


def md5_file(path: Path) -> str:
    h = hashlib.md5()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def kill_other_toolbox_processes(emit=None, exclude_pids=None) -> list[dict]:
    """终止除当前进程/父进程外的所有旧版本工具箱及守护进程（跨目录、含带版本号文件名）。"""
    excludes = {os.getpid(), os.getppid()}
    if exclude_pids:
        excludes.update(int(p) for p in exclude_pids if p)

    killed: list[dict] = []
    # 优先使用 psutil 直接枚举进程（毫秒级，避免每次启动拉起 PowerShell/CIM 阻塞 1-3 秒）
    try:
        import psutil
        for proc in psutil.process_iter(["pid", "name", "exe", "cmdline"]):
            try:
                pid = int(proc.info.get("pid") or 0)
                if pid <= 0 or pid in excludes:
                    continue
                name = str(proc.info.get("name") or "")
                cmdline = " ".join(str(a) for a in (proc.info.get("cmdline") or []))
                if "--local-client-ui" in cmdline:
                    continue
                name_hit = name.startswith(("生死狙击工具箱", "生死工具箱", "SSJJ-Toolbox"))
                cmd_hit = any(k in cmdline for k in ("ssjj_toolbox.py", "--accel-daemon", "--risk-inject"))
                if not (name_hit or cmd_hit):
                    continue
                proc.kill()
                item = {"pid": pid, "name": name, "path": str(proc.info.get("exe") or "")}
                killed.append(item)
                if emit:
                    emit("[*] 已终止旧实例: %s (PID %d)" % (item["name"], item["pid"]))
            except (psutil.Error, OSError):
                continue
        return killed
    except Exception:
        pass

    ps = (
        "$ex = @(" + ",".join(str(p) for p in sorted(excludes)) + ");"
        "Get-CimInstance Win32_Process -ErrorAction SilentlyContinue | Where-Object {"
        "  ($ex -notcontains [int]$_.ProcessId) -and ("
        "    $_.Name -match '^(生死狙击工具箱|生死工具箱|SSJJ-Toolbox)' -or "
        "    ($_.CommandLine -and $_.CommandLine -match 'ssjj_toolbox\\.py|--accel-daemon|--risk-inject')"
        "  ) -and (-not $_.CommandLine -or $_.CommandLine -notmatch '--local-client-ui')"
        "} | ForEach-Object {"
        "  $p = if ($_.ExecutablePath) { $_.ExecutablePath } else { '' };"
        "  try {"
        "    Stop-Process -Id $_.ProcessId -Force -ErrorAction Stop;"
        "    '{0}|{1}|{2}' -f $_.ProcessId, $_.Name, $p"
        "  } catch {}"
        "}"
    )
    try:
        res = subprocess.run(
            ["powershell.exe", "-NoProfile", "-Command", ps],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=20,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        for line in (res.stdout or "").splitlines():
            parts = line.strip().split("|")
            if len(parts) >= 2 and parts[0].isdigit():
                item = {
                    "pid": int(parts[0]),
                    "name": parts[1],
                    "path": parts[2] if len(parts) > 2 else "",
                }
                killed.append(item)
                if emit:
                    emit("[*] 已终止旧实例: %s (PID %d)" % (item["name"], item["pid"]))
    except Exception as exc:
        if emit:
            emit("[!] 扫描/终止旧实例异常: %r" % (exc,))
    return killed


def clean_local_abnormal_files(emit=None, data_dir: Path | None = None) -> dict:
    """清理 %LOCALAPPDATA%\\ssjj-toolbox 中的旧版异常文件与目录，保留用户正常配置。"""
    root = Path(data_dir) if data_dir else local_data_dir()
    removed_files: list[str] = []
    removed_dirs: list[str] = []
    failed: list[str] = []

    if not root.is_dir():
        return {"removed_files": removed_files, "removed_dirs": removed_dirs, "failed": failed}

    for name in ABNORMAL_LOCAL_FILES:
        fp = root / name
        if fp.is_file():
            try:
                fp.unlink()
                removed_files.append(str(fp))
            except OSError as exc:
                failed.append("%s (%s)" % (fp.name, exc))

    for name in ABNORMAL_LOCAL_DIRS:
        dp = root / name
        if dp.is_dir():
            try:
                shutil.rmtree(dp)
                removed_dirs.append(str(dp))
            except OSError as exc:
                failed.append("%s (%s)" % (dp.name, exc))

    # 清理残留在数据目录中大于 50MB 的旧滚动日志（保留最近正常日志）
    for log_name in ("risk_inject.log", "risk_mode.log", "proxy.log", "local_cdn.log"):
        lp = root / log_name
        try:
            if lp.is_file() and lp.stat().st_size > 20 * 1024 * 1024:
                lp.unlink()
                removed_files.append(str(lp))
        except OSError:
            pass

    if emit and (removed_files or removed_dirs):
        emit("[*] 已清理 %d 个异常残留文件、%d 个异常目录"
             % (len(removed_files), len(removed_dirs)))
    if emit and failed:
        emit("[!] %d 个残留项清理失败: %s" % (len(failed), ", ".join(failed[:5])))

    return {
        "removed_files": removed_files,
        "removed_dirs": removed_dirs,
        "failed": failed,
    }


def clean_battle_leftovers(battle_dirs: list[Path] | None = None,
                           remove_mismatched_hid: bool = True,
                           remove_all_hid: bool = False,
                           skip_busy: bool = False,
                           emit=None) -> dict:
    """清理各游戏 battle\\*_64 目录中的冲突 DLL、改名残留与非当前版本 hid.dll。"""
    if battle_dirs is None:
        try:
            from risk.proxy import battle_dirs as _bdirs
            dirs = [Path(d) for d in _bdirs()]
        except Exception:
            dirs = []
    else:
        dirs = [Path(d) for d in battle_dirs]

    exp_md5, exp_size = _expected_hid_digest()
    removed: list[str] = []
    failed: list[str] = []
    skipped: list[str] = []

    for d in dirs:
        if not d.is_dir():
            continue
        if skip_busy:
            try:
                from risk import proxy_sync as _psync
                busy, why = _psync.dir_busy(d)
                if busy:
                    skipped.append("%s(%s)" % (d.name, why))
                    continue
            except Exception:
                pass
        # 1. 清理固定冲突与残留文件 + .bak-* 临时文件
        candidates = [d / name for name in BATTLE_CONFLICT_FILES]
        try:
            for item in d.iterdir():
                low = item.name.lower()
                if (low.startswith(".hid") and low.endswith(".dat")) or \
                   (low.startswith(".ver") and low.endswith(".dat")) or \
                   ".bak-" in low:
                    candidates.append(item)
        except OSError:
            pass

        seen = set()
        for fp in candidates:
            key = str(fp).lower()
            if key in seen or not fp.is_file():
                continue
            seen.add(key)
            try:
                fp.unlink()
                removed.append(str(fp))
            except OSError as exc:
                failed.append("%s (%s)" % (fp, exc))

        # 2. 检查 hid.dll（与当前随包版本不一致则清理，确保升级后不会加载到旧版）
        hid = d / "hid.dll"
        if hid.is_file():
            should_remove = remove_all_hid
            if not should_remove and remove_mismatched_hid and exp_md5 and exp_size:
                try:
                    if hid.stat().st_size != exp_size or md5_file(hid) != exp_md5:
                        should_remove = True
                except OSError:
                    should_remove = True
            if should_remove:
                try:
                    hid.unlink()
                    removed.append(str(hid))
                except OSError as exc:
                    failed.append("%s (%s)" % (hid, exc))

    if emit and removed:
        emit("[*] 战斗目录已清理 %d 个冲突/旧版文件" % len(removed))
    return {"removed": removed, "failed": failed, "skipped": skipped, "dirs": [str(d) for d in dirs]}


def scan_environment(battle_dirs: list[Path] | None = None, data_dir: Path | None = None) -> dict:
    """只读扫描当前环境是否存在旧版残留、冲突 DLL 或异常配置。"""
    root = Path(data_dir) if data_dir else local_data_dir()
    abnormal_local = []
    if root.is_dir():
        for name in ABNORMAL_LOCAL_FILES:
            if (root / name).is_file():
                abnormal_local.append(name)
        for name in ABNORMAL_LOCAL_DIRS:
            if (root / name).is_dir():
                abnormal_local.append(name + "/")

    if battle_dirs is None:
        try:
            from risk.proxy import battle_dirs as _bdirs
            dirs = [Path(d) for d in _bdirs()]
        except Exception:
            dirs = []
    else:
        dirs = [Path(d) for d in battle_dirs]

    exp_md5, exp_size = _expected_hid_digest()
    battle_issues = []
    for d in dirs:
        if not d.is_dir():
            continue
        for name in BATTLE_CONFLICT_FILES:
            if (d / name).is_file():
                battle_issues.append("%s/%s" % (d.name, name))
        hid = d / "hid.dll"
        if hid.is_file():
            try:
                if exp_md5 and exp_size and (hid.stat().st_size != exp_size or md5_file(hid) != exp_md5):
                    battle_issues.append("%s/hid.dll(旧版本:%s)" % (d.name, md5_file(hid)[:8]))
            except OSError:
                battle_issues.append("%s/hid.dll(读取失败)" % d.name)

    return {
        "abnormal_local": abnormal_local,
        "battle_issues": battle_issues,
        "clean": (not abnormal_local and not battle_issues),
    }


def deep_clean(emit=None, kill_others: bool = True, resync_proxy: bool = True) -> dict:
    """一键深度清理：结束旧实例 → 清理异常残留 → 清理战斗目录冲突 → 可选重新部署基线代理。"""
    killed = kill_other_toolbox_processes(emit=emit) if kill_others else []
    if killed:
        time.sleep(0.6)
    local_res = clean_local_abnormal_files(emit=emit)
    battle_res = clean_battle_leftovers(remove_mismatched_hid=True, remove_all_hid=False, emit=emit)

    sync_res = None
    if resync_proxy:
        try:
            import risk.proxy_sync as psync
            sync_res = psync.sync_all(emit=emit, force=True)
        except Exception as exc:
            sync_res = {"ok": False, "error": repr(exc)}

    return {
        "killed": killed,
        "local": local_res,
        "battle": battle_res,
        "sync": sync_res,
    }
