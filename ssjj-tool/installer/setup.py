# -*- coding: utf-8 -*-
"""SSJJ 工具箱正式安装包底层引擎。

核心能力：
  1. 自动探测官方 4399 生死狙击游戏安装目录（用户配置 → 注册表 URL 协议/卸载项
     → 运行中游戏进程 → 桌面快捷方式 → 全盘常见路径扫描），彻底告别硬编码。
  2. 自动探测已有工具箱安装目录（卸载注册表 → 运行中进程 → 常见安装目录）。
  3. 安装前彻底结束所有跨目录/带版本号的旧版工具箱与守护进程，清除 %LOCALAPPDATA%\\ssjj-toolbox
     中的旧版异常文件与 battle\\*_64 旧版/冲突 DLL，保留用户正常配置。
  4. 按构建期自动生成的 proxy_manifest.json 校验并部署当前安装包自带的 hid.dll，
     写入标准卸载注册表与快捷方式。

CLI 用法：
    SSJJ工具箱安装程序.exe                        启动图形安装向导
    SSJJ工具箱安装程序.exe install [--dir PATH] [--game-dir PATH]
    SSJJ工具箱安装程序.exe uninstall [--dir PATH]
    SSJJ工具箱安装程序.exe status
"""
from __future__ import annotations

import argparse
import datetime
import hashlib
import json
import os
import re
import shutil
import string
import subprocess
import sys
import time
from pathlib import Path

APP_NAME = "SSJJ-Toolbox"
DISPLAY_NAME = "生死狙击工具箱"
PUBLISHER = "SSJJ Toolbox"
TOOLBOX_EXE = "生死狙击工具箱.exe"
HID_NAME = "hid.dll"
MANIFEST_NAME = "proxy_manifest.json"


def load_proxy_manifest() -> dict:
    p = assets_dir() / MANIFEST_NAME
    if not p.is_file():
        return {}
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def verify_asset_hid(src: Path) -> tuple[bool, str]:
    if not src.is_file():
        return False, "缺少 %s" % HID_NAME
    try:
        with src.open("rb") as fh:
            if fh.read(2) != b"MZ":
                return False, "%s 不是有效 PE DLL" % HID_NAME
        size = src.stat().st_size
        digest = _md5(src)
    except OSError as exc:
        return False, "读取失败: %r" % (exc,)
    mf = load_proxy_manifest()
    if mf.get("hid_md5") and mf.get("hid_size"):
        if size != int(mf["hid_size"]) or digest != str(mf["hid_md5"]):
            return False, "与随包清单不符（%d B / %s）" % (size, digest[:8])
    return True, digest

INJECT_FILES = (
    "hid.dll",
    "version.dll",
    ".hid.dat",
    ".hid.bak",
    ".ver.dat",
    ".ver.bak",
    "hid.dll.bak",
    "version.dll.bak",
)

ABNORMAL_LOCAL_FILES = (
    "driver_on.txt",
    "risk_hard.txt",
    "gg_mode.txt",
    "drop_delay_ms.txt",
    "drop_rejoin.txt",
    "rejoin_only.txt",
    "proxy_sync_off.txt",
    "local_client_protocol.log",
    "gg_activity.log",
    "npgg_timeline.log",
    "System.Configuration.Install.dll",
    "SsjjRisk.dll",
)

ABNORMAL_LOCAL_DIRS = (
    "driver",
    "risk_payload",
)

CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def log(msg: str) -> None:
    print(msg, flush=True)


def assets_dir() -> Path:
    for cand in (
        Path(getattr(sys, "_MEIPASS", "")) / "assets",
        Path(__file__).resolve().parent / "assets",
    ):
        if cand.is_dir():
            return cand
    return Path(__file__).resolve().parent / "assets"


def local_data_dir() -> Path:
    base = Path(os.environ.get("LOCALAPPDATA") or (Path.home() / "AppData" / "Local"))
    return base / "ssjj-toolbox"


def install_dir() -> Path:
    base = Path(os.environ.get("LOCALAPPDATA") or (Path.home() / "AppData" / "Local"))
    return base / "Programs" / APP_NAME


def _md5(p: Path) -> str:
    h = hashlib.md5()
    with p.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


# ---------------------------------------------------------------- 自动识别游戏目录
def is_valid_game_dir(d: str | Path | None) -> bool:
    if not d:
        return False
    p = Path(d)
    if not p.is_dir():
        return False
    return any(
        (p / rel).is_file()
        for rel in (
            "WDlauncher.exe",
            Path("MicroClient64") / "MicroClient.exe",
            Path("MicroClient") / "MicroClient.exe",
            "MicroClient.exe",
        )
    )


def normalize_game_dir(path: str | Path | None) -> Path | None:
    if not path:
        return None
    raw = str(path).strip().strip('"').strip("'")
    if "," in raw and not os.path.exists(raw):
        raw = raw.split(",", 1)[0].strip().strip('"')
    p = Path(raw)
    if p.is_file():
        p = p.parent
    if not p.is_dir():
        return None
    if p.name.lower() in ("microclient64", "microclient", "lobby", "battle"):
        if is_valid_game_dir(p.parent):
            return p.parent.resolve()
    if p.parent.name.lower() == "battle" and is_valid_game_dir(p.parent.parent):
        return p.parent.parent.resolve()
    if is_valid_game_dir(p):
        return p.resolve()
    return None


def detect_game_dir() -> tuple[Path | None, str]:
    """多源自动探测 4399 生死狙击安装根目录，返回 (Path|None, 来源说明)。"""
    # 0) 工具箱已保存的游戏目录配置
    cfg_file = local_data_dir() / "game_dir.json"
    if cfg_file.is_file():
        try:
            data = json.loads(cfg_file.read_text(encoding="utf-8"))
            gd = normalize_game_dir(data.get("game_dir") if isinstance(data, dict) else "")
            if gd:
                return gd, "已保存配置"
        except Exception:
            pass

    # 1) 注册表 URL 协议与卸载项
    try:
        import winreg
        for root, sub in (
            (winreg.HKEY_CLASSES_ROOT, r"wd.ssjj.4399\shell\open\command"),
            (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Classes\wd.ssjj.4399\shell\open\command"),
            (winreg.HKEY_CURRENT_USER, r"SOFTWARE\Classes\wd.ssjj.4399\shell\open\command"),
        ):
            try:
                with winreg.OpenKey(root, sub) as k:
                    val, _ = winreg.QueryValueEx(k, "")
                m = re.search(r'"([^"]*?(?:WDlauncher|MicroClient)\.exe)"', val, re.I) or \
                    re.search(r'(\S+?(?:WDlauncher|MicroClient)\.exe)', val, re.I)
                if m:
                    gd = normalize_game_dir(m.group(1))
                    if gd:
                        return gd, "注册表协议"
            except OSError:
                pass

        for root, sub in (
            (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall"),
            (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall"),
            (winreg.HKEY_CURRENT_USER, r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall"),
        ):
            try:
                with winreg.OpenKey(root, sub) as parent:
                    i = 0
                    while True:
                        try:
                            name = winreg.EnumKey(parent, i)
                            i += 1
                        except OSError:
                            break
                        try:
                            with winreg.OpenKey(parent, name) as sk:
                                vals = {}
                                for key in ("DisplayName", "InstallLocation", "DisplayIcon", "UninstallString"):
                                    try:
                                        vals[key], _ = winreg.QueryValueEx(sk, key)
                                    except OSError:
                                        pass
                            blob = " ".join(str(v) for v in vals.values()).lower()
                            if not any(tag in blob for tag in ("ssjj", "wooduan", "生死狙击")):
                                continue
                            for key in ("InstallLocation", "DisplayIcon", "UninstallString"):
                                gd = normalize_game_dir(vals.get(key))
                                if gd:
                                    return gd, "系统卸载项"
                        except OSError:
                            pass
            except OSError:
                pass
    except Exception:
        pass

    # 2) 运行中的游戏进程
    try:
        ps = (
            "Get-CimInstance Win32_Process -ErrorAction SilentlyContinue | "
            "Where-Object { $_.Name -in @('WDlauncher.exe','MicroClient.exe','SSJJ_BattleClient_Unity.exe') -and $_.ExecutablePath } | "
            "Select-Object -First 1 -ExpandProperty ExecutablePath"
        )
        out = subprocess.run(
            ["powershell.exe", "-NoProfile", "-Command", ps],
            capture_output=True, text=True, timeout=8, creationflags=CREATE_NO_WINDOW
        ).stdout.strip()
        gd = normalize_game_dir(out)
        if gd:
            return gd, "运行中进程"
    except Exception:
        pass

    # 3) 桌面快捷方式
    try:
        desktops = [
            Path(os.environ.get("USERPROFILE", "")) / "Desktop",
            Path(os.environ.get("PUBLIC", r"C:\Users\Public")) / "Desktop",
        ]
        for desk in desktops:
            if not desk.is_dir():
                continue
            for lnk in desk.glob("*.lnk"):
                if not any(tag in lnk.name.lower() for tag in ("生死狙击", "ssjj", "4399", "微端")):
                    continue
                try:
                    raw = lnk.read_bytes()
                    for enc in ("utf-16le", "gbk", "latin1"):
                        txt = raw.decode(enc, errors="ignore")
                        for m in re.finditer(
                            r'([A-Za-z]:\\[^\x00-\x1f"*?<>|]{2,180}?(?:WDlauncher|MicroClient)\.exe)',
                            txt, re.I
                        ):
                            gd = normalize_game_dir(m.group(1))
                            if gd:
                                return gd, "桌面快捷方式"
                except Exception:
                    pass
    except Exception:
        pass

    # 4) 全盘常见目录扫描
    rels = (
        r"Program Files (x86)\Wooduan\SSJJ-4399",
        r"Program Files\Wooduan\SSJJ-4399",
        r"Wooduan\SSJJ-4399",
        r"SSJJ-4399",
        r"Games\SSJJ-4399",
        r"Game\SSJJ-4399",
        r"4399\SSJJ-4399",
        r"生死狙击",
        r"4399生死狙击",
    )
    for drv in string.ascii_uppercase:
        root = Path(f"{drv}:\\")
        if not root.exists():
            continue
        for rel in rels:
            cand = root / rel
            if is_valid_game_dir(cand):
                return cand.resolve(), f"磁盘扫描 ({drv}:)"

    return None, "未自动找到"


def save_game_dir_config(game_root: Path, emit=log) -> None:
    try:
        cfg_dir = local_data_dir()
        cfg_dir.mkdir(parents=True, exist_ok=True)
        fp = cfg_dir / "game_dir.json"
        fp.write_text(
            json.dumps({"game_dir": str(game_root)}, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        emit("[*] 已写入游戏目录配置: %s" % game_root)
    except OSError as exc:
        emit("[!] 写入游戏目录配置失败: %r" % (exc,))


def detect_install() -> tuple[str, str]:
    """探测本机已有的工具箱安装位置，返回 (路径, 说明)。"""
    try:
        import winreg
        key = r"Software\Microsoft\Windows\CurrentVersion\Uninstall\%s" % APP_NAME
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key) as k:
            loc = winreg.QueryValueEx(k, "InstallLocation")[0]
            ver = ""
            try:
                ver = winreg.QueryValueEx(k, "DisplayVersion")[0]
            except OSError:
                pass
            if loc:
                cand = Path(loc)
                if cand.name.lower() == APP_NAME.lower() and (cand.parent / TOOLBOX_EXE).is_file():
                    cand = cand.parent
                for probe in (cand, cand / APP_NAME):
                    if (probe / TOOLBOX_EXE).is_file():
                        return str(probe), "已安装 %s（将原地升级）" % (
                            ("v" + ver) if ver not in ("", "unknown") else "旧版本"
                        )
    except Exception:
        pass

    try:
        ps = (
            "Get-CimInstance Win32_Process -ErrorAction SilentlyContinue | "
            "Where-Object { $_.Name -match '^(生死狙击工具箱|生死工具箱|SSJJ-Toolbox)' -and $_.ExecutablePath } | "
            "Select-Object -First 1 -ExpandProperty ExecutablePath"
        )
        out = subprocess.run(
            ["powershell.exe", "-NoProfile", "-Command", ps],
            capture_output=True, text=True, timeout=8, creationflags=CREATE_NO_WINDOW
        ).stdout.strip()
        if out and Path(out).is_file():
            return str(Path(out).parent), "检测到运行中的工具箱（将更新该位置）"
    except Exception:
        pass

    for cand in (
        install_dir(),
        Path(r"C:\Program Files\SSJJ-Toolbox"),
        Path(r"C:\Program Files (x86)\SSJJ-Toolbox"),
        Path(os.environ.get("ProgramData", r"C:\ProgramData")) / APP_NAME,
    ):
        if (cand / TOOLBOX_EXE).is_file():
            return str(cand), "检测到已有安装（将原地升级）"

    return str(install_dir()), "全新安装"


# ---------------------------------------------------------------- 进程与残留清理
def kill_running(emit=log) -> int:
    """结束所有工具箱实例（任意版本、任意目录，含带版本号 exe 及 --accel-daemon）。"""
    ps = (
        "$me = %d; $pa = %d;"
        "Get-CimInstance Win32_Process -ErrorAction SilentlyContinue | "
        "Where-Object { $_.ProcessId -ne $me -and $_.ProcessId -ne $pa -and ("
        "  $_.Name -match '^(生死狙击工具箱|生死工具箱|SSJJ-Toolbox)' -or "
        "  ($_.CommandLine -and $_.CommandLine -match 'ssjj_toolbox\\.py|--accel-daemon|--risk-inject')"
        ") } | ForEach-Object { try { Stop-Process -Id $_.ProcessId -Force -ErrorAction Stop; $_.ProcessId } catch {} }"
        % (os.getpid(), os.getppid())
    )
    try:
        out = subprocess.run(
            ["powershell.exe", "-NoProfile", "-Command", ps],
            capture_output=True, text=True, timeout=25, creationflags=CREATE_NO_WINDOW
        ).stdout
        pids = [x for x in out.split() if x.isdigit()]
        if pids:
            emit("[*] 已结束 %d 个旧工具箱/守护进程: %s" % (len(pids), ", ".join(pids)))
        return len(pids)
    except Exception as exc:
        emit("[!] 清理旧实例失败: %r" % (exc,))
        return 0


def clean_local_abnormal(emit=log) -> tuple[int, int]:
    """清理 %LOCALAPPDATA%\\ssjj-toolbox 中的旧版异常残留文件与目录，保留正常用户配置。"""
    root = local_data_dir()
    if not root.is_dir():
        return 0, 0
    rf, rd = 0, 0
    for name in ABNORMAL_LOCAL_FILES:
        fp = root / name
        if fp.is_file():
            try:
                fp.unlink()
                rf += 1
            except OSError:
                pass
    for name in ABNORMAL_LOCAL_DIRS:
        dp = root / name
        if dp.is_dir():
            try:
                shutil.rmtree(dp)
                rd += 1
            except OSError:
                pass
    if rf or rd:
        emit("[*] 已清理旧版异常残留: %d 个文件、%d 个目录" % (rf, rd))
    return rf, rd


def battle_dirs(game_root: Path | None = None) -> list[Path]:
    if game_root is None:
        game_root, _ = detect_game_dir()
    if not game_root:
        return []
    root = Path(game_root) / "battle"
    if not root.is_dir():
        return []
    return [d for d in sorted(root.iterdir()) if d.is_dir() and (d / "SSJJ_BattleClient_Unity.exe").is_file()]


def clean_inject(game_root: Path | None = None, emit=log) -> list[str]:
    removed = []
    for d in battle_dirs(game_root):
        candidates = [d / name for name in INJECT_FILES]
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
        for p in candidates:
            key = str(p).lower()
            if key in seen or not p.is_file():
                continue
            seen.add(key)
            try:
                p.unlink()
                removed.append(str(p))
            except OSError:
                pass
    if removed:
        emit("[*] 已清理战斗目录旧注入/冲突文件 %d 个" % len(removed))
    return removed


def deploy_hid(game_root: Path | None = None, emit=log) -> bool:
    src = assets_dir() / HID_NAME
    ok, info = verify_asset_hid(src)
    if not ok:
        emit("[!] 代理校验未通过（%s），跳过部署" % info)
        return False
    dirs = battle_dirs(game_root)
    if not dirs:
        emit("[!] 未发现 battle\\*_64 目录（进入一次游戏后工具箱将自动同步）")
        return False
    n = 0
    for d in dirs:
        try:
            shutil.copy2(src, d / HID_NAME)
            n += 1
        except OSError as exc:
            emit("[!] 写入失败 %s: %r" % (d, exc))
    emit("[*] 已部署当前版本代理到 %d 个战斗目录（md5=%s）" % (n, info[:8]))
    return n > 0


# ---------------------------------------------------------------- 文件替换 / 快捷方式 / 注册表
def replace_file(src: Path, dst: Path, emit=log, attempts: int = 8, delay: float = 0.6) -> bool:
    dst.parent.mkdir(parents=True, exist_ok=True)
    last = None
    for i in range(attempts):
        try:
            if dst.exists():
                dst.unlink()
            shutil.copy2(src, dst)
            if i:
                emit("[*] 覆盖成功（重试 %d 次，旧进程句柄已释放）" % i)
            return True
        except (PermissionError, OSError) as exc:
            last = exc
            time.sleep(delay)
        try:
            tmp = dst.with_name(dst.name + ".new")
            shutil.copy2(src, tmp)
            os.replace(tmp, dst)
            emit("[*] 通过临时文件原子替换成功")
            return True
        except (PermissionError, OSError) as exc:
            last = exc
            time.sleep(delay)
    emit("[!] 写入失败 %s：%r" % (dst, last))
    emit("    请确认旧程序已退出、且未被安全软件锁定后重试。")
    return False


def make_shortcuts(target: Path, desktop: bool = True, startmenu: bool = True, emit=log) -> None:
    targets_ps = []
    if desktop:
        targets_ps.append("[Environment]::GetFolderPath('Desktop')")
    if startmenu:
        targets_ps.append("(Join-Path $env:APPDATA 'Microsoft\\Windows\\Start Menu\\Programs')")
    if not targets_ps:
        return
    ps = (
        "$ErrorActionPreference = 'SilentlyContinue'\n"
        "$ws = New-Object -ComObject WScript.Shell\n"
        "$targets = @(" + ", ".join(targets_ps) + ")\n"
        "foreach ($dir in $targets) {\n"
        "  if (-not (Test-Path $dir)) { continue }\n"
        "  $lnk = Join-Path $dir '生死狙击工具箱.lnk'\n"
        "  $s = $ws.CreateShortcut($lnk)\n"
        "  $s.TargetPath = $env:SSJJ_SHORTCUT_TARGET\n"
        "  $s.WorkingDirectory = Split-Path $env:SSJJ_SHORTCUT_TARGET\n"
        "  $s.IconLocation = $env:SSJJ_SHORTCUT_TARGET\n"
        "  $s.Save()\n"
        "}\n"
    )
    env = os.environ.copy()
    env["SSJJ_SHORTCUT_TARGET"] = str(target)
    try:
        subprocess.run(
            ["powershell.exe", "-NoProfile", "-Command", ps],
            env=env, capture_output=True, timeout=60, creationflags=CREATE_NO_WINDOW
        )
        emit("[*] 已创建快捷方式")
    except Exception as exc:
        emit("[!] 创建快捷方式失败: %r" % (exc,))


def write_uninstall_registry(target: Path, version: str, emit=log) -> None:
    key = r"HKCU\Software\Microsoft\Windows\CurrentVersion\Uninstall\%s" % APP_NAME
    values = {
        "DisplayName": DISPLAY_NAME,
        "DisplayVersion": version,
        "Publisher": PUBLISHER,
        "InstallLocation": str(target.parent),
        "DisplayIcon": str(target),
        "UninstallString": '"%s" --uninstall' % target,
        "NoModify": "1",
        "NoRepair": "1",
    }
    for name, val in values.items():
        subprocess.run(
            ["reg", "add", key, "/v", name, "/t", "REG_SZ", "/d", val, "/f"],
            capture_output=True, creationflags=CREATE_NO_WINDOW
        )
    try:
        size = max(1, target.stat().st_size // 1024)
        subprocess.run(
            ["reg", "add", key, "/v", "EstimatedSize", "/t", "REG_DWORD", "/d", str(size), "/f"],
            capture_output=True, creationflags=CREATE_NO_WINDOW
        )
    except OSError:
        pass
    emit("[*] 已写入控制面板卸载信息（支持标准卸载）")


def remove_registry() -> None:
    subprocess.run(
        ["reg", "delete", r"HKCU\Software\Microsoft\Windows\CurrentVersion\Uninstall\%s" % APP_NAME, "/f"],
        capture_output=True, creationflags=CREATE_NO_WINDOW
    )


def remove_shortcuts() -> None:
    ps = (
        "$ErrorActionPreference='SilentlyContinue';"
        "$p=@("
        "(Join-Path ([Environment]::GetFolderPath('Desktop')) '生死狙击工具箱.lnk'),"
        "(Join-Path $env:APPDATA 'Microsoft\\Windows\\Start Menu\\Programs\\生死狙击工具箱.lnk')"
        ");"
        "foreach($f in $p){if(Test-Path $f){Remove-Item $f -Force}}"
    )
    subprocess.run(
        ["powershell.exe", "-NoProfile", "-Command", ps],
        capture_output=True, creationflags=CREATE_NO_WINDOW
    )


def asset_version() -> str:
    p = assets_dir() / "version.txt"
    try:
        v = p.read_text(encoding="ascii", errors="ignore").strip()
        if v:
            return v
    except OSError:
        pass
    return "2.0.0"


# ---------------------------------------------------------------- CLI 入口
def do_install(args) -> int:
    src = Path(args.source) if getattr(args, "source", None) else (assets_dir() / TOOLBOX_EXE)
    if not src.is_file():
        log("[!] 找不到主程序素材: %s" % src)
        return 2

    target_dir = Path(args.dir) if getattr(args, "dir", None) else Path(detect_install()[0])
    game_root = normalize_game_dir(getattr(args, "game_dir", None)) if getattr(args, "game_dir", None) else detect_game_dir()[0]

    log("=== 安装 %s v%s ===" % (DISPLAY_NAME, asset_version()))
    log("[*] 安装目录: %s" % target_dir)
    log("[*] 游戏目录: %s" % (game_root or "未自动识别"))

    kill_running()
    clean_local_abnormal()
    if game_root:
        save_game_dir_config(game_root)
        clean_inject(game_root)
    time.sleep(0.8)

    target_dir.mkdir(parents=True, exist_ok=True)
    target = target_dir / TOOLBOX_EXE
    if not replace_file(src, target):
        return 3

    if game_root:
        deploy_hid(game_root)
    make_shortcuts(target)
    version = asset_version()
    hid_ok, hid_info = verify_asset_hid(assets_dir() / HID_NAME)
    (target_dir / "install.json").write_text(json.dumps({
        "app": APP_NAME,
        "version": version,
        "installed_at": datetime.datetime.now().isoformat(timespec="seconds"),
        "proxy_md5": hid_info if hid_ok else "",
        "game_dir": str(game_root) if game_root else "",
    }, ensure_ascii=False, indent=2), encoding="utf-8")
    write_uninstall_registry(target, version)
    log("[*] 安装完成: %s" % target)
    return 0


def do_uninstall(args) -> int:
    log("=== 卸载 %s ===" % DISPLAY_NAME)
    kill_running()
    remove_shortcuts()
    remove_registry()
    game_root = normalize_game_dir(getattr(args, "game_dir", None)) if getattr(args, "game_dir", None) else detect_game_dir()[0]
    clean_local_abnormal()
    removed = clean_inject(game_root)
    target_dir = Path(args.dir) if getattr(args, "dir", None) else Path(detect_install()[0])
    if target_dir.is_dir():
        try:
            shutil.rmtree(target_dir)
            log("[*] 已删除安装目录: %s" % target_dir)
        except OSError as exc:
            log("[!] 删除安装目录失败: %r" % (exc,))
    log("[*] 已清理注入文件 %d 个，卸载完成" % len(removed))
    return 0


def do_status(args) -> int:
    inst, note = detect_install()
    gd, gnote = detect_game_dir()
    log("工具箱位置: %s (%s)" % (inst, note))
    log("游戏目录  : %s (%s)" % (gd or "未找到", gnote))
    for bd in battle_dirs(gd):
        hid = bd / HID_NAME
        ver = bd / "version.dll"
        state = _md5(hid)[:8] if hid.is_file() else "-"
        log("  %-10s hid=%s%s" % (bd.name, state, "  [存在 version.dll 冲突]" if ver.is_file() else ""))
    return 0


def main(argv=None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if "--uninstall" in argv:
        argv = ["uninstall"]
    p = argparse.ArgumentParser(description="%s 安装工具" % DISPLAY_NAME)
    sub = p.add_subparsers(dest="cmd")
    pi = sub.add_parser("install", help="静默安装")
    pi.add_argument("--dir", help="工具箱安装目录")
    pi.add_argument("--game-dir", help="游戏安装根目录")
    pi.add_argument("--source", help="自定义主程序路径")
    pu = sub.add_parser("uninstall", help="卸载")
    pu.add_argument("--dir", help="工具箱安装目录")
    pu.add_argument("--game-dir", help="游戏安装根目录")
    sub.add_parser("status", help="查看当前状态")
    args = p.parse_args(argv)
    if args.cmd == "install":
        return do_install(args)
    if args.cmd == "uninstall":
        return do_uninstall(args)
    if args.cmd == "status":
        return do_status(args)
    return do_install(args)


if __name__ == "__main__":
    raise SystemExit(main())
