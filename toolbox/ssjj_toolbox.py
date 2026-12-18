# -*- coding: utf-8 -*-
"""生死狙击工具箱入口。

  ssjj_toolbox.exe                      打开主界面
  ssjj_toolbox.exe --accel-daemon       后台加速服务（守护 + 服务同进程）
  ssjj_toolbox.exe --risk-inject <pid>  只做一次注入（用提权副本调用，做完就退）
"""
import os
import sys
import threading
import time

# 源码模式下确保工程根与 services/engine 在导入路径上（打包版由 PyInstaller 内建路径处理）
if not getattr(sys, "frozen", False):
    _TB_DIR = os.path.dirname(os.path.abspath(__file__))
    _ROOT_DIR = os.path.dirname(_TB_DIR)
    for _p in (_TB_DIR, _ROOT_DIR, os.path.join(_ROOT_DIR, "services", "engine")):
        if _p not in sys.path:
            sys.path.insert(0, _p)


class _Null:
    def write(self, s):
        return len(s)

    def flush(self):
        pass


def _fix_stdio():
    # A PyInstaller --noconsole child may expose a non-None stream backed by
    # an invalid Windows handle. print(..., flush=True) then raises Errno 22.
    if getattr(sys, "frozen", False) or sys.stdout is None:
        sys.stdout = _Null()
    if getattr(sys, "frozen", False) or sys.stderr is None:
        sys.stderr = _Null()
    if getattr(sys, "frozen", False):
        def hook(exc_type, exc, tb):
            try:
                import traceback
                import backend
                with open(os.path.join(str(backend.DATA), "toolbox_error.log"),
                          "a", encoding="utf-8") as f:
                    traceback.print_exception(exc_type, exc, tb, file=f)
            except Exception:
                pass
        sys.excepthook = hook


def _risk_inject_once(pid):
    """提权副本的活：注入一次，把结果写进 risk_inject_result.json，然后退出。

    退出码 0 = 成功。主界面那边轮询结果文件，所以这里绝不能弹窗、不能留窗口。
    """
    from risk import guard
    ok = False
    detail = ""
    try:
        ok, detail = guard.inject_now(pid=pid, allow_elevate=False)
    except Exception as e:
        detail = repr(e)
    try:
        guard.write_result(pid, ok, detail if isinstance(detail, str) else str(detail))
    except Exception:
        pass
    return 0 if ok else 1


def _install_quit_guard(app):
    """退出兜底：后台收尾卡住时才强制退出。

    普通退出路径先跑完（窗口 close、事件循环返回、sys.exit），只有它卡住时
    这个看门线程才会真的开枪。
    """
    shutdown_done = threading.Event()
    app.ssjj_shutdown_event = shutdown_done

    def arm():
        def shoot():
            # Event 可跨线程等待；不要从看门线程读取 Qt QObject 属性。
            # 先等收尾线程最多 20 秒，再硬退。
            # 以前是固定 1.5 秒后 os._exit，正好把 shutdown_all 掐在半路：
            # 注入守护停了、风险模式停了，加速守护和 hosts 还原根本没跑到。
            shutdown_done.wait(timeout=20.0)
            try:
                os._exit(0)
            except Exception:
                pass
        t = threading.Thread(target=shoot, name="ssjj-hard-exit", daemon=True)
        t.start()
    try:
        app.aboutToQuit.connect(arm)
    except Exception:
        pass


def _selfcheck():
    """打包版自检：确认静态换肤要用的模块和清单真的进包了。

    结果写到 %LOCALAPPDATA%\\ssjj-toolbox\\selfcheck.log（打包版没有控制台，
    这里也不 import backend，避免导入失败时连日志都写不出来）。
    """
    base = os.path.join(os.environ.get("LOCALAPPDATA") or os.path.expanduser("~"), "ssjj-toolbox")
    try:
        os.makedirs(base, exist_ok=True)
    except Exception:
        base = os.path.dirname(sys.executable)
    log = os.path.join(base, "selfcheck.log")
    lines = ["argv=%r" % (sys.argv,), "frozen=%s" % getattr(sys, "frozen", False),
             "exe=%s" % sys.executable, "meipass=%s" % getattr(sys, "_MEIPASS", None)]
    try:
        import skin_pack as SP
        lines.append("index entries=%d" % len(SP.index()))
        lines.append("ak47 skins=%d" % len(SP.available_skins("ak47")))
        p = SP.bundle_path("weapon/ak47")
        lines.append("ak47 bundle=%s exists=%s" % (p, bool(p and p.is_file())))
        import UnityPy
        lines.append("UnityPy=%s" % getattr(UnityPy, "__version__", "?"))
        if p and p.is_file():
            env = UnityPy.load(str(p))
            tex = [o for o in env.objects if o.type.name == "Texture2D"]
            lines.append("textures=%d" % len(tex))
            if tex:
                d = tex[0].read()
                lines.append("first=%s %dx%d fmt=%s" % (d.m_Name, d.m_Width, d.m_Height, d.m_TextureFormat))
                lines.append("decoded=%s" % (d.image.size,))
        import oneclick
        lines.append("oneclick modes=%s" % (list(oneclick.MODE_NAMES),))
        # 真跑一次静态换肤再还原，确认打包版能改也能回
        try:
            import skin_pack as SP2
            p2 = SP2.bundle_path("weapon/ak47")
            if p2 and p2.is_file():
                before = p2.stat().st_size
                ok2, msg2 = SP2.apply_weapon_skin("ak47", "raise")
                mid = p2.stat().st_size
                n2 = SP2.restore_all()
                after = p2.stat().st_size
                lines.append("swap ok=%s %d->%d restored=%d back=%d msg=%s" % (ok2, before, mid, n2, after, msg2))
        except Exception:
            import traceback
            lines.append("swap FAIL\n" + traceback.format_exc())
        # 校验核心基础设施 + 冒险模式 514 桥资产
        from features.adventure import get_service as _adv_svc
        from services.bridge import item_db as _item_db
        adv_st = _adv_svc().get_status()
        lines.append("adventure status ok=%s dll=%s rpc=%s sample_name=%s" % (
            adv_st.ok,
            (adv_st.data or {}).get("payload_exists"),
            (adv_st.data or {}).get("catalog"),
            _item_db.resolve_name("1", item_type=1),
        ))
        # 离屏建一次主窗口，确认全部注册页面可切换且外观页可加载目录
        os.environ["QT_QPA_PLATFORM"] = "offscreen"
        from PySide6.QtWidgets import QApplication
        from ui.main_window import MainWindow
        app = QApplication([])
        win = MainWindow()
        lines.append("current=%s widget=%s nav=%s pages=%d" % (
            win._current, type(win.stack.currentWidget()).__name__,
            [k for k in win.nav_buttons], len(win.pages)))
        for page_key in win.registry.keys():
            win.goto(page_key)
            app.processEvents()
        win.goto("dashboard")
        app.processEvents()
        skins_page = win.pages.get("skins")
        if skins_page is not None:
            try:
                import backend
                d = {
                    "cat": backend.skin_catalog(),
                    "rules_cfg": backend.skin_load_rules(),
                    "mods": backend.custom_mods_list(),
                }
                skins_page._apply(d)
                lines.append("after apply weapons=%d cur=%s skins=%d" % (
                    skins_page.cmb_weapon.count(), skins_page.cmb_weapon.currentData(),
                    skins_page.cmb_skin.count()))
            except Exception:
                import traceback
                lines.append("apply FAIL\n" + traceback.format_exc())
        win.deleteLater()
        app.quit()
    except Exception as exc:
        import traceback
        lines.append("FAIL %r" % (exc,))
        lines.append(traceback.format_exc())
    try:
        with open(log, "w", encoding="utf-8") as f:
            f.write("\n".join(lines))
    except Exception:
        pass
    return 0


def _ensure_hard_default():
    """强杀版打包物：首次启动把 risk_hard.txt 置 on。

    只有 build_exe.py --hard 打出来的 exe 里才带 risk\\data\\hard_default.marker，
    普通版没有这个文件，走不到这里，行为一行不变。
    用户在界面上把「强杀模式」的勾去掉（或手写 off）之后不再回写。
    """
    try:
        base = getattr(sys, "_MEIPASS", None) or os.path.dirname(
            os.path.dirname(os.path.abspath(__file__)))
        marker = os.path.join(base, "risk", "data", "hard_default.marker")
        if not os.path.isfile(marker):
            return
        local = os.path.join(os.environ.get("LOCALAPPDATA") or os.path.expanduser("~"),
                             "ssjj-toolbox")
        os.makedirs(local, exist_ok=True)
        flag = os.path.join(local, "risk_hard.txt")
        if os.path.isfile(flag):
            return
        with open(flag, "w", encoding="utf-8") as f:
            f.write("on")
    except Exception:
        pass


_SINGLETON_MUTEX = None


def _kill_other_gui_instances(dry_run=False):
    """关掉所有别的工具箱 GUI（跨目录），只放行本次父子进程和后台辅助进程。

    以前只认同目录，于是 release\生死工具箱1.1 和 release\生死工具箱last 各起一份，
    两个 GUI 就有两个注入守护抢同一个战斗端（日志里「已由另一个守护进程接管」）。
    """
    import subprocess
    folder = (os.path.dirname(sys.executable) if getattr(sys, "frozen", False)
              else os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    env = os.environ.copy()
    env["SSJJ_TOOLBOX_CLEANUP_DIR"] = folder
    env["SSJJ_TOOLBOX_CLEANUP_ME"] = str(os.getpid())
    env["SSJJ_TOOLBOX_CLEANUP_PARENT"] = str(os.getppid())
    env["SSJJ_TOOLBOX_CLEANUP_DRY_RUN"] = "1" if dry_run else "0"
    ps = r"""
$folder = [IO.Path]::GetFullPath($env:SSJJ_TOOLBOX_CLEANUP_DIR).TrimEnd('\')
$me = [int]$env:SSJJ_TOOLBOX_CLEANUP_ME
$parent = [int]$env:SSJJ_TOOLBOX_CLEANUP_PARENT
Get-CimInstance Win32_Process | Where-Object {
    $_.ProcessId -ne $me -and $_.ProcessId -ne $parent -and
    (
        # 同名不同目录的旧版也要杀
        $_.Name -match '^(生死狙击工具箱|生死工具箱|SSJJ-Toolbox)' -or
        # 换了名字但放在同一个目录里的旧版
        ($_.ExecutablePath -and [IO.Path]::GetDirectoryName($_.ExecutablePath).TrimEnd('\') -ieq $folder)
    ) -and
    $_.Name.EndsWith('.exe', [StringComparison]::OrdinalIgnoreCase) -and
    # 连旧版本的常驻加速守护（--accel-daemon）和一次性注入助手一起清掉：
    # 以前特意放过 --accel-daemon，结果每装一个版本就多一个永久驻留的守护，
    # 各自往 battle\*_64 写自己那份 hid.dll —— 这就是"某个区服行为不一样"的根源。
    # 本进程要用的守护会在清理之后由自己重新拉起。
    $true
} | ForEach-Object {
    try {
        if ($env:SSJJ_TOOLBOX_CLEANUP_DRY_RUN -ne '1') {
            Stop-Process -Id $_.ProcessId -Force -ErrorAction Stop
        }
        [string]$_.ProcessId
    } catch {}
}
"""
    try:
        result = subprocess.run(
            ["powershell.exe", "-NoProfile", "-Command", ps],
            capture_output=True, text=True, timeout=10, env=env,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        return [int(line) for line in result.stdout.splitlines() if line.strip().isdigit()]
    except Exception:
        return []


# 启动时暴力清理：把所有跟游戏相关的进程全部杀掉，再干净启动。
# 顺序：先杀游戏侧（战斗端/微端/GameGuard），再杀遗留的工具箱实例。
_FORCE_KILL_NAMES = (
    "SSJJ_BattleClient_Unity.exe",
    "MicroClient.exe",
    "AirLobbyPreloader.exe",
    "GameMon64.des",
    "GameMon.des",
    "npsc64.des",
    "npsc.des",
    "生死狙击工具箱.exe",
    "生死工具箱.exe",
    "SSJJ-Toolbox.exe",
)


def _force_kill_all(emit=None):
    """清掉本机所有工具箱进程（任意版本、任意目录），返回 [(pid, name, path), ...]。

    关键点：以前按**精确进程名**匹配，名单里只有 生死狙击工具箱.exe，
    于是带版本号的名字（生死狙击工具箱1.2.26.exe）根本杀不到，
    这些旧实例就一直在后台往 battle\\*_64 写自己那份 hid.dll ——
    表现为「某个区服行为不一样 / 突然被检测」。现在改成前缀匹配。
    """
    import subprocess
    killed = []
    try:
        ps = (
            "$me=[int]$env:SSJJ_KILL_ME;"
            "$pa=[int]$env:SSJJ_KILL_PARENT;"
            "Get-CimInstance Win32_Process | Where-Object {"
            "  $_.ProcessId -ne $me -and $_.ProcessId -ne $pa -and"
            "  ($_.Name -like '生死*' -or $_.Name -like 'SSJJ-Toolbox*')"
            "} | ForEach-Object {"
            "  $p=$_.ExecutablePath; if (-not $p) { $p='' };"
            "  try { Stop-Process -Id $_.ProcessId -Force -ErrorAction Stop;"
            "        '{0}|{1}|{2}' -f $_.ProcessId, $_.Name, $p } catch {}"
            "}"
        )
        env = os.environ.copy()
        env["SSJJ_KILL_ME"] = str(os.getpid())
        env["SSJJ_KILL_PARENT"] = str(os.getppid())
        out = subprocess.run(
            ["powershell.exe", "-NoProfile", "-Command", ps],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=25, env=env,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).stdout
        for line in out.splitlines():
            parts = line.strip().split("|")
            if len(parts) >= 2 and parts[0].isdigit():
                killed.append((int(parts[0]), parts[1], parts[2] if len(parts) > 2 else ""))
    except Exception as exc:
        if emit:
            emit("[!] 清理旧实例异常: %s" % exc)
    if emit and killed:
        emit("[*] 已结束 %d 个工具箱进程：" % len(killed))
        for pid, name, path in killed[:10]:
            emit("      %s (pid=%d) %s" % (name, pid, path or "路径不可读"))
    return killed


def _ensure_single_instance():
    """取得全局单实例锁；先尝试结束旧版本实例，再获取互斥锁。"""
    global _SINGLETON_MUTEX
    try:
        import ctypes
        from ctypes import wintypes
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.CreateMutexW.argtypes = (ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR)
        k32.CreateMutexW.restype = wintypes.HANDLE
        k32.CloseHandle.argtypes = (wintypes.HANDLE,)
        k32.CloseHandle.restype = wintypes.BOOL
        names = ("Global\\SSJJ_Toolbox_v2_Singleton", "Local\\SSJJ_Toolbox_v2_Singleton")
        for name in names:
            for _ in range(12):
                h = k32.CreateMutexW(None, False, name)
                err = ctypes.get_last_error()
                if h and err != 183:
                    _SINGLETON_MUTEX = h
                    return True
                if h:
                    k32.CloseHandle(h)
                if err == 5:  # ERROR_ACCESS_DENIED on Global\ -> fallback to Local\
                    break
                time.sleep(0.2)
        from PySide6.QtWidgets import QMessageBox
        QMessageBox.warning(None, "工具箱已在运行",
                            "另一个生死狙击工具箱实例正在运行，请先关闭后再启动。")
        return False
    except Exception:
        return False


def _run_uninstall():
    """响应控制面板「卸载程序」入口（生死狙击工具箱.exe --uninstall）。"""
    import subprocess
    from pathlib import Path
    try:
        import cleanup
        cleanup.kill_other_toolbox_processes()
    except Exception:
        pass
    try:
        import backend
        backend.shutdown_all()
    except Exception:
        pass
    try:
        import risk.proxy_sync as psync
        psync.stop_watcher()
        psync.remove_all()
    except Exception:
        pass
    try:
        import cleanup
        cleanup.clean_local_abnormal_files()
        cleanup.clean_battle_leftovers(remove_mismatched_hid=True, remove_all_hid=True)
    except Exception:
        pass
    # 清理注册表卸载项与桌面/开始菜单快捷方式
    try:
        subprocess.run(
            ["reg", "delete",
             r"HKCU\Software\Microsoft\Windows\CurrentVersion\Uninstall\SSJJ-Toolbox", "/f"],
            capture_output=True,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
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
            capture_output=True,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except Exception:
        pass
    # 冻结版安排退出后自清理安装目录（仅当目录内有 install.json 标记时，防止误删用户开发目录）
    if getattr(sys, "frozen", False):
        try:
            inst_dir = Path(sys.executable).resolve().parent
            if (inst_dir / "install.json").is_file():
                cmd = (
                    'timeout /t 2 /nobreak >nul & '
                    'rmdir /s /q "%s"' % str(inst_dir)
                )
                subprocess.Popen(
                    ["cmd.exe", "/c", cmd],
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    close_fds=True,
                )
        except Exception:
            pass
    return 0


def main():
    _fix_stdio()
    argv = sys.argv[1:]

    if "--local-client-ui" in argv:
        return 2  # The standalone lobby is no longer part of the toolbox.

    if "--uninstall" in argv:
        sys.exit(_run_uninstall())

    if "--selfcheck" in argv:
        sys.exit(_selfcheck())

    if "--accel-daemon" in argv:
        import backend
        backend.accel_daemon_main()
        return

    if "--risk-inject" in argv:
        i = argv.index("--risk-inject")
        pid = int(argv[i + 1]) if i + 1 < len(argv) else 0
        sys.exit(_risk_inject_once(pid))

    import diagnostics
    diagnostics.start()
    _ensure_hard_default()
    old_hook = sys.excepthook

    def _log_exception(exc_type, exc, tb):
        import traceback
        diagnostics.record("未处理异常 " + "".join(
            traceback.format_exception(exc_type, exc, tb)))
        old_hook(exc_type, exc, tb)

    sys.excepthook = _log_exception
    old_thread_hook = threading.excepthook

    def _log_thread_exception(args):
        import traceback
        diagnostics.record("线程异常 %s %s" % (
            getattr(args.thread, "name", "?"),
            "".join(traceback.format_exception(args.exc_type, args.exc_value,
                                               args.exc_traceback))))
        old_thread_hook(args)

    threading.excepthook = _log_thread_exception
    from PySide6.QtWidgets import QApplication

    from ui.main_window import MainWindow
    from ui.theme import apply_theme

    app = QApplication(sys.argv)
    app.setApplicationName("生死狙击工具箱")
    app.setOrganizationName("ssjj-tools")
    apply_theme(app)
    if "--startup-smoke" in argv:
        win = MainWindow()
        diagnostics.record("启动自检通过：主窗口已创建")
        diagnostics.finish()
        return 0

    # 先清理旧版本残留进程，避免跨目录旧版抢占锁、端口与 battle\*_64\hid.dll
    try:
        import cleanup as _cleanup
        killed = _cleanup.kill_other_toolbox_processes()
        if killed:
            time.sleep(0.5)
    except Exception:
        pass

    if not _ensure_single_instance():
        diagnostics.finish()
        sys.exit(0)

    # 启动即清理旧版异常残留文件与冲突 DLL
    try:
        import cleanup as _cleanup
        _cleanup.clean_local_abnormal_files()
        _cleanup.clean_battle_leftovers(remove_mismatched_hid=True, remove_all_hid=False)
    except Exception:
        pass

    try:
        import backend as _bk
        threading.Thread(target=_bk.startup_housekeeping,
                         name="ssjj-housekeeping", daemon=True).start()
    except Exception:
        pass
    _install_quit_guard(app)

    # 启动即收敛：把所有 battle 目录的代理拉回 v1.2.26 唯一基线，并用可安全终止的巡检线程防护
    try:
        import risk.proxy_sync as _psync
        _psync.sync_all(emit=print)
        _psync.start_watcher(interval=6.0, emit=print)
    except Exception:
        pass

    # 内核驱动默认加载：挡住反作弊对战斗进程的读取，注入才不会被扫描到。
    # 失败不打断启动（可能没提权 / 签名策略拦截），只打印原因。
    try:
        import risk.driver as _drv
        if _drv.enabled():
            def _load_driver():
                try:
                    ok, msg = _drv.load()
                    print(("[OK] 驱动: " if ok else "[!] 驱动: ") + str(msg))
                except Exception as exc:
                    print("[!] 驱动加载异常: %r" % (exc,))
            threading.Thread(target=_load_driver, name="ssjj-driver-load",
                             daemon=True).start()
    except Exception:
        pass

    win = MainWindow()
    win.show()

    # --autostart：启动即用已保存的凭据登录并拉起官方大厅（桌面快捷方式用）。
    # 凭据来自 quick_login（DPAPI 加密），首次仍需在「快速启动」里登录一次；
    # 之后双击带该参数的快捷方式就等于「一键进大厅」，不用再输账号、不用选大区。
    if "--autostart" in argv:
        def _auto_enter_lobby():
            import time as _t
            _t.sleep(1.2)          # 等主窗口与主题就绪
            try:
                import backend as _bk
                prof = _bk.quick_login_load() or {}
                user = str(prof.get("username") or "")
                pwd = str(prof.get("password") or "")
                server = str(prof.get("server") or "")
                if not (user and pwd):
                    diagnostics.record("autostart: 未找到已保存的账号，跳过自动进大厅")
                    return
                sid = int(prof.get("sid") or 5)
                # 直接用浏览器打开大厅页面（跳过 WDlauncher 官方外壳）。
                ok, msg = _bk.quick_login_open_lobby(user, pwd, sid, emit=None)
                diagnostics.record("autostart: open_lobby ok=%s msg=%s" % (ok, msg))
            except Exception as exc:  # noqa: BLE001
                diagnostics.record("autostart 异常: %r" % (exc,))
        threading.Thread(target=_auto_enter_lobby, name="ssjj-autostart",
                         daemon=True).start()

    result = app.exec()
    try:
        import risk.proxy_sync as _psync
        _psync.stop_watcher()
    except Exception:
        pass
    diagnostics.finish()
    sys.exit(result)


if __name__ == "__main__":
    main()
