# -*- coding: utf-8 -*-
"""打包 生死狙击工具箱.exe。

    python build_exe.py            打包到 versions\\v<版本>\\dist\\
    python build_exe.py --deploy   另部署到 versions\\v<版本>\\app\\
    python build_exe.py --release  另生成 versions\\v<版本>\\release\\ 便携包

为什么要自己写：仓库里没有 .spec，之前那个 49MB 的 onefile 是手工敲
PyInstaller 命令行出来的，参数没留下来。风险模式的 risk 包、预编译载荷、
证书目录都要跟着进包，所以参数必须固定成脚本，不能每次靠记忆。
"""
import os
import json
import shutil
import subprocess
import sys
import time
from importlib.util import find_spec
from pathlib import Path
from toolbox.updater import APP_VERSION

ROOT = Path(__file__).resolve().parent
ENTRY = ROOT / "toolbox" / "ssjj_toolbox.py"
NAME = "生死狙击工具箱"
PAYLOAD = ROOT / "risk" / "payload"
PAYLOAD_DLL = PAYLOAD / "bin" / "System.Configuration.Install.dll"


def _bridge_assets_dir() -> Path:
    """冒险模式 514 桥随包资产目录（完全自包含在 ssjj-tool/assets/bridge）。"""
    d = ROOT / "assets" / "bridge"
    for req in ("aressoul.dll", "rpc_catalog.json", "item_names.json.gz"):
        if not (d / req).is_file():
            raise SystemExit("缺少 514 桥接资产：%s" % (d / req))
    return d
VERSION_DIR = ROOT / "versions" / ("v" + APP_VERSION)
DIST = VERSION_DIR / "dist"


def main(argv=None):
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(errors="backslashreplace")
    argv = list(sys.argv[1:] if argv is None else argv)
    if "--skip-canon" in argv:
        print("[!] 已移除旧版硬编码基线校验，构建期自动生成 proxy_manifest.json")
    deploy = "--deploy" in argv
    hard = "--hard" in argv
    dist_arg = next((a.split("=", 1)[1] for a in argv if a.startswith("--dist-dir=")), None)
    dist = Path(dist_arg).resolve() if dist_arg else DIST
    VERSION_DIR.mkdir(parents=True, exist_ok=True)
    name = NAME + "-强杀版" if hard else NAME

    if not ENTRY.is_file():
        raise SystemExit("找不到入口: %s" % ENTRY)

    # 代理将托管载荷直接编进 hid.dll。每次打包先重编这两层，
    # 否则 exe 会携带上次的代理，即使 payload/bin 已经是新版本。
    if "--use-existing-proxy" not in argv:
        from risk import injector
        payload, lines = injector.csc_build(publish=False)
        for line in lines:
            print(line)
        if not payload:
            raise SystemExit("载荷编译失败，停止打包")
        # Keep the release route identical to `python -m risk build --force`.
        # The earlier direct csc route silently skipped the post-build check.
        print(injector._harden(payload))
        subprocess.run([sys.executable, str(ROOT / "risk" / "proxy" / "build_proxy.py"),
                        "--payload", payload], cwd=str(ROOT), check=True)

    # 动态生成本次构建的 proxy_manifest.json（不再硬编码历史 MD5/字节数）
    try:
        from risk import proxy_sync
        manifest = proxy_sync.write_manifest(version=APP_VERSION)
        _ok, _detail = proxy_sync.canon_ok()
        if not _ok:
            raise SystemExit("[FAIL] 代理完整性校验未通过：%s" % _detail)
        _pok, _pdetail = proxy_sync.payload_canon_ok()
        if not _pok:
            raise SystemExit("[FAIL] 载荷完整性校验未通过：%s" % _pdetail)
        print("[OK] 已生成随包清单 proxy_manifest.json (v%s)" % manifest.get("version"))
        print("[OK] 代理完整性通过：%s" % _detail)
        print("[OK] 载荷完整性通过：%s" % _pdetail)
    except SystemExit:
        raise
    except Exception as _exc:
        raise SystemExit("[FAIL] 生成随包校验清单失败：%r" % (_exc,))

    fmod_spec = find_spec("fmod_toolkit")
    fmod = (Path(fmod_spec.origin).parent / "libfmod" / "Windows" / "x64" / "fmod.dll"
            if fmod_spec and fmod_spec.origin else None)
    if not fmod or not fmod.is_file():
        raise SystemExit("构建环境缺少 fmod.dll，无法打包含 Unity 资源读取功能的 EXE")
    build_env = os.environ.copy()
    build_env["PYFMODEX_DLL_PATH"] = str(fmod)

    cmd = [
        sys.executable, "-m", "PyInstaller",
        "--noconfirm", "--clean", "--onefile", "--noconsole", "--uac-admin",
        "--name", name,
        "--distpath", str(dist),
        "--workpath", str(VERSION_DIR / "work"),
        "--specpath", str(VERSION_DIR / "spec"),
        "--paths", str(ROOT),                      # core / services / features / risk / protocol_client
        "--paths", str(ROOT / "services" / "engine"),  # ssjj_paths / local_cdn / swf_fps / ssjj_boost / cdn_assets
        "--paths", str(ENTRY.parent),              # backend / ui
        # Frozen builds use the compiled payload; do not ship C# sources or
        # the retired independent-lobby relay experiment.
        "--add-data", "%s;risk\\payload\\bin" % PAYLOAD_DLL,
        # hid.dll 代理与构建期动态生成的校验清单（进程内加载通道）。
        "--add-data", "%s;risk\\proxy" % (ROOT / "risk" / "proxy" / "hid.dll"),
        "--add-data", "%s;risk\\proxy" % (ROOT / "risk" / "proxy" / "proxy_manifest.json"),
        "--add-data", "%s;risk\\driver" % (ROOT / "risk" / "driver" / "Drive.vmp.sys"),
        "--add-data", "%s;." % (ROOT / "weapon_catalog.json"),
        # 保留 bundle_index.json 供旧静态记录还原与皮肤目录兜底
        "--add-data", "%s;toolbox\\data" % (ENTRY.parent / "data"),
        # "--local-client-ui" 第三方本地网页大厅随包资源与协议目录表
        "--add-data", "%s;protocol_client\\web" % (ROOT / "protocol_client" / "web"),
        "--add-data", "%s;protocol_client" % (ROOT / "protocol_client" / "official_names.json"),
        "--add-data", "%s;protocol_client" % (ROOT / "protocol_client" / "weapon_slots.json"),
        "--add-data", "%s;protocol_client" % (ROOT / "protocol_client" / "weapon_speciality.json"),
        # ---- 冒险模式（514 桥）随包资产：aressoul.dll + rpc_catalog.json + item_names.json.gz
        "--add-data", "%s;assets\\bridge" % _bridge_assets_dir(),
        # ---- 按键宏原生 DLL + 游戏内输入桥（可选随包，整目录带上）
        *(["--add-data", "%s;assets\\macro" % (ROOT / "assets" / "macro")]
          if (ROOT / "assets" / "macro" / "macro_engine.dll").is_file() else []),
        # 大厅反编译脚本、缓存库、_analysis 及已停用的静态改包重依赖都不进包（UnityPy / PIL 保留供自定义 Mod 使用）
        # UnityPy.export 会无条件 import fmod_toolkit（音频转换那个模块），
        # 排掉它会让 Texture2D.image 这条换肤主路径在打包版里直接
        # ModuleNotFoundError，所以这两个模块必须留在包里（合计 ~2.6MB）。
        "--exclude-module", "matplotlib",
        "--exclude-module", "numpy",
        "--exclude-module", "pandas",
        "--exclude-module", "PySide6.Qt3DCore",
        "--exclude-module", "PySide6.QtWebEngineCore",
        "--exclude-module", "PySide6.QtQuick",
        "--exclude-module", "PySide6.QtMultimedia",
    ]
    for _bp in sorted((ROOT / "risk" / "data").glob("lobby_streamer_*_report.bsdiff")):
        cmd += ["--add-data", "%s;risk\\data" % _bp]
    for _df in ("skin_aliases.json", "weapon_models.json", "kill_icon_catalog.json", "role_catalog.json"):
        _dp = ROOT / "data" / _df
        if _dp.is_file():
            cmd += ["--add-data", "%s;data" % _dp]
    if hard:
        # 强杀版：多带一个标记文件，启动时把 risk_hard.txt 置 on。
        # 普通版不带，行为与现在完全一致。
        cmd += ["--add-data", "%s;risk\\data" % (ROOT / "risk" / "data" / "hard_default.marker")]
    # backend 里风险模式是 importlib.import_module("risk." + name) 动态导入的，
    # PyInstaller 静态分析看不到，必须在命令行里逐个点名，否则打包版点「风险」页
    # 直接 ModuleNotFoundError。
    for mod in ("cleanup", "room_crack", "quick_login", "skin_swap", "skin_pack", "custom_mods", "spray_mod", "kill_icon_mod", "role_mod", "bg_mod", "chat_mute", "visual_cleanse", "crosshair_mod", "macro_engine", "oneclick",
                "updater", "cache_location", "diagnostics", "cdn_assets", "ui.diagnostic_export",
                "ui.pages.dashboard", "ui.pages.adventure", "ui.pages.skins", "ui.pages.streamer",
                "ui.pages.fps", "ui.pages.accel", "ui.pages.crack", "ui.pages.aim", "ui.pages.macro", "ui.pages.backgrounds",
                "ui.pages.resources", "ui.pages.settings",
                "core", "core.paths", "core.store", "core.log", "core.events", "core.result", "core.lifecycle",
                "services", "services.bridge", "services.bridge.wire", "services.bridge.amf3",
                "services.bridge.catalog", "services.bridge.item_db", "services.bridge.inject",
                "services.bridge.server", "services.bridge.battle",
                "services.data", "services.data.cdn_gamedata", "services.game", "services.risk",
                "features", "features.registry", "features.adventure",
                "protocol_client.mp_bridge", "protocol_client.skin_aliases",
                "protocol_client.name_index", "protocol_client.amf3",
                "protocol_client.battle_bridge", "protocol_client.catalog",
                "protocol_client.codec", "protocol_client.lobby_probe",
                "protocol_client.login_probe", "protocol_client.seamless_proxy",
                "protocol_client.session", "protocol_client.ui_server",
                "protocol_client.skin_source", "protocol_client.skin_sync",
                "protocol_client.weapon_models", "protocol_client.weapon_assets",
                "risk", "risk.config", "risk.paths", "risk.swfpatch", "risk.airdesc", "risk.lobby_streamer", "risk.microclient_streamer",
                "risk.lobby", "risk.injector", "risk.mitm", "risk.guard",
                "risk.proxy", "risk.proxy.build_proxy", "risk.privilege", "risk.driver",
                "risk.proxy_sync", "risk.streamer_fix",
                "risk.selftest", "risk.livetest", "risk.__main__",
                "cryptography", "cryptography.x509", "cryptography.hazmat.primitives.asymmetric.rsa"):
        cmd += ["--hidden-import", mod]
    # UnityPy 是运行期按名导入子模块的（UnityPy.resources 等），单独点名否则
    # 打出来的 exe 里只有一个空壳包，自检和「还原静态改包」都会 ModuleNotFoundError。
    cmd += ["--collect-submodules", "UnityPy", "--collect-data", "UnityPy"]
    # UnityPy.export -> AudioClipConverter -> fmod_toolkit -> pyfmodex，链条末端是
    # ctypes 加载 libfmod/Windows/x64/fmod.dll；只要少了这个 DLL，Texture2D.image
    # 整条换肤主路径在打包版里就会 ImportError。所以两个包连二进制一起收。
    cmd += ["--collect-all", "fmod_toolkit", "--collect-all", "pyfmodex"]
    # astc_encoder 是 UnityPy 解码 ASTC 贴图的依赖，它又依赖 archspec 的
    # json/cpu/*.json 数据表；少一个 json 就是「FileNotFoundError: microarchitectures.json」。
    cmd += ["--collect-all", "astc_encoder", "--collect-all", "archspec"]
    cmd += [
        str(ENTRY),
    ]
    # 先生成 .spec，再过滤掉实测无用的 ~49 MB 二进制（opengl32sw / Qt6Quick / Qt6Qml / Qt6Pdf / Qt6OpenGL / PIL._avif / astc .iobj）
    # makespec 不接受 --distpath / --workpath，需剔除后再传
    _ms_args = []
    _it = iter(cmd[cmd.index("--onefile"):])
    for _tok in _it:
        if _tok in ("--distpath", "--workpath"):
            next(_it, None)
            continue
        _ms_args.append(_tok)
    makespec_cmd = [
        sys.executable, "-m", "PyInstaller.utils.cliutils.makespec",
        *_ms_args,
    ]
    t0 = time.time()
    rc_spec = subprocess.call(makespec_cmd, cwd=str(ROOT), env=build_env)
    spec_path = VERSION_DIR / "spec" / (name + ".spec")
    if rc_spec != 0 or not spec_path.is_file():
        print("[!] 生成 spec 失败，回退直接构建")
        print("[*] %s" % " ".join('"%s"' % c if " " in c else c for c in cmd))
        rc = subprocess.call(cmd, cwd=str(ROOT), env=build_env)
    else:
        spec_txt = spec_path.read_text(encoding="utf-8")
        filter_snippet = (
            "\n# ---- 自动剔除实测无用的大体积二进制（节省 ~49 MB 解压体积） ----\n"
            "_DROP_SUBSTRS = (\n"
            "    'opengl32sw.dll', 'qt6quick.dll', 'qt6qml.dll', 'qt6pdf.dll',\n"
            "    'qt6opengl.dll', '_avif', '.iobj', 'qt6qmlmodels.dll', 'qt6qmlmeta.dll',\n"
            "    'qt6qmlworkerscript.dll',\n"
            ")\n"
            "a.binaries = [b for b in a.binaries if not any(k in (b[0] + '|' + b[1]).lower() for k in _DROP_SUBSTRS)]\n"
            "a.datas = [d for d in a.datas if not any(k in (d[0] + '|' + d[1]).lower() for k in _DROP_SUBSTRS)]\n"
            "\n"
        )
        if "pyz = PYZ(" in spec_txt:
            spec_txt = spec_txt.replace("pyz = PYZ(", filter_snippet + "pyz = PYZ(", 1)
            spec_path.write_text(spec_txt, encoding="utf-8")
        build_cmd = [
            sys.executable, "-m", "PyInstaller",
            "--noconfirm", "--clean",
            "--distpath", str(dist),
            "--workpath", str(VERSION_DIR / "work"),
            str(spec_path),
        ]
        print("[*] %s" % " ".join('"%s"' % c if " " in c else c for c in build_cmd))
        rc = subprocess.call(build_cmd, cwd=str(ROOT), env=build_env)
    if rc != 0:
        print("[!] PyInstaller 失败，退出码 %d" % rc)
        return rc
    exe = dist / (name + ".exe")
    if not exe.is_file():
        print("[!] 没找到产物: %s" % exe)
        return 3
    print("[OK] %s  %.1f MB  用时 %.0fs"
          % (exe, exe.stat().st_size / 1048576.0, time.time() - t0))

    if deploy:
        trash = ROOT / "_trash"
        trash.mkdir(exist_ok=True)
        # 本地运行包按版本隔离，避免把构建文件散落在源码根目录。
        app_dir = VERSION_DIR / "app"
        app_dir.mkdir(parents=True, exist_ok=True)
        data_root = ROOT / "_local"
        data_root.mkdir(parents=True, exist_ok=True)
        (app_dir / "toolbox_data.json").write_text(
            json.dumps({"data_root": str(data_root)}, ensure_ascii=False, indent=2),
            encoding="utf-8")
        cur = app_dir / (name + ".exe")
        if cur.is_file():
            old = trash / ("%s.exe.%s" % (name, time.strftime("%Y%m%d-%H%M%S")))
            try:
                cur.replace(old)
                print("[*] 旧 exe -> %s" % old)
            except Exception as e:
                print("[!] 旧 exe 挪不动（是否还在运行？）: %r" % (e,))
                return 4
        shutil.copy2(str(exe), str(cur))
        print("[OK] 已部署到 %s" % cur)

    if "--release" in argv:
        import zipfile
        rel_root = VERSION_DIR / "release"
        stage_dir = rel_root / "_stage"
        if stage_dir.exists():
            shutil.rmtree(stage_dir, ignore_errors=True)
        stage_dir.mkdir(parents=True, exist_ok=True)
        shutil.copy2(str(exe), str(stage_dir / (name + ".exe")))

        readme = stage_dir / "使用说明.txt"
        readme.write_text(
            f"================ 生死狙击工具箱（绿色免安装版 {APP_VERSION}） ================\r\n\r\n"
            "就一件事：选好皮肤，点一下，进游戏。别的什么都不用开。\r\n\r\n"
            "【怎么用（三步）】\r\n"
            "1. 双击「生死狙击工具箱.exe」，弹出的管理员确认点「是」（必须，因为要往\r\n"
            "   游戏目录写文件）。\r\n"
            "2. 首页「一键启动」：选武器与外观，加入规则后点「一键启动」。工具箱\r\n"
            "   会部署代理并打开官方启动器；请在游戏窗口登录并选择区服。\r\n"
            "3. 想停用换肤：在首页「一键启动」页「⑤ 高级开关」点「移除代理」（正常关闭\r\n"
            "   工具箱也会自动清理已投放的代理文件），下次进游戏就是原样。\r\n\r\n"
            "【换肤是怎么进去的】\r\n"
            "- 加载方式是「代理 DLL」：工具箱往游戏的 battle\\*_64\\ 目录写一个\r\n"
            "  hid.dll。战斗端启动时 Windows 加载器会先加载它，载荷在游戏进程\r\n"
            "  内部自己进 mono 运行时。\r\n"
            "- 加载通道为本地代理 DLL。部分机器在载荷加载阶段仍可能与游戏保护\r\n"
            "  模块冲突；出现卡加载或异常退出时，请导出诊断日志反馈。\r\n"
            "- 代理一进进程就把自己从模块链表里摘掉并伪装系统路径，同时由自身定时器\r\n"
            "  与工具箱协同将文件快速改名成 .hid.dat，绕开 RuntimeCheatGuard 自检。\r\n"
            "- 换肤规则是「冷加载」：进场应用一次就结束，进程里不留常驻线程。\r\n\r\n"
            "【生效时机】\r\n"
            "- 代理部署后新开一局生效；改规则要退出这一局、重进一局才生效。\r\n"
            "- 退出时会把改过的代码字节写回原样，等 2 秒再放行，避免退出瞬间被\r\n"
            "  GameGuard 的收尾扫描判成异常（治「退出偶发崩溃」的那个开关）。\r\n\r\n"
            "【默认关闭的东西】\r\n"
            "- 本地加速、资源缓存、根证书、HTTPS 拦截：全部默认关闭，不会偷偷写 hosts、\r\n"
            "  不会往硬盘塞缓存。只影响下载速度，对换肤没帮助，需要时自己在侧栏开。\r\n\r\n"
            "【账号密码】\r\n"
            "- 可选账号资料用 Windows DPAPI 加密保存在本机，不传给官方启动器。\r\n"
            "- 不想存就取消勾选「记住账号和密码」。\r\n\r\n"
            "【换台电脑能不能用】\r\n"
            "- 全部依赖都打在 exe 里：Qt 界面、代理 hid.dll、托管载荷、武器皮肤清单\r\n"
            "  （1200+ 武器 / 470+ 皮肤）全在包内，不需要 Python、不需要 .NET、不需要\r\n"
            "  联网下任何数据文件，解压就能用。\r\n"
            "- 游戏目录自动探测（默认路径 + 注册表 + 卸载表 + 各盘符扫描），装在 D 盘、\r\n"
            "  E 盘也能认出来。\r\n"
            "- 配置写在 exe 同目录；放在只读位置（只读 U 盘、Program Files）时自动改存\r\n"
            "  %LOCALAPPDATA%\\ssjj-toolbox\\data，功能不受影响。\r\n\r\n"
            "【其它】\r\n"
            "- 「创建桌面快捷方式.bat」可在桌面生成快捷图标。\r\n"
            "- 日志在 %LOCALAPPDATA%\\ssjj-toolbox\\（proxy.log / risk_inject.log /\r\n"
            "  risk_mode.log），出问题时把这三个发出来就能定位。\r\n"
            "- 卸载：先把代理「移除」，再直接删掉本文件夹，不写注册表、不装服务、\r\n"
            "  不留残留。\r\n",
            encoding="utf-8-sig",
        )

        bat = stage_dir / "创建桌面快捷方式.bat"
        bat.write_text(
            "@echo off\r\n"
            "chcp 65001 >nul\r\n"
            "set \"TARGET=%~dp0" + name + ".exe\"\r\n"
            "powershell -NoProfile -Command \""
            "$s=(New-Object -ComObject WScript.Shell).CreateShortcut([Environment]::GetFolderPath('Desktop')+'\\" + name + ".lnk');"
            "$s.TargetPath='%TARGET%';"
            "$s.WorkingDirectory='%~dp0';"
            "$s.Description='生死狙击工具箱 - 官方启动与武器换肤';"
            "$s.Save()\"\r\n"
            "echo 已在桌面创建「" + name + "」快捷方式！\r\n"
            "pause\r\n",
            encoding="utf-8",
        )
        if hard:
            # 强杀版的说明与快捷方式都得指向自己的文件名，别把普通版覆盖了。
            # newline='' 两个方向都要带上，否则 \r\n 会被当成换行再各补一个 \r，
            # 生成出来的说明每行之间都会多一个空行。
            with open(str(readme), "r", encoding="utf-8-sig", newline="") as f:
                txt = f.read()
            txt = txt.replace("生死狙击工具箱.exe", name + ".exe")
            txt = txt.replace("【默认关闭的东西】",
                              "【强杀模式（本版本默认开启）】\r\n"
                              "- 战斗端进程里额外装一层硬拦截：VEH 吞 STATUS_SINGLE_STEP / 断点 / 对齐，\r\n"
                              "  清掉线程 TF 单步标志；TerminateProcess / ExitProcess / RtlExitUserProcess /\r\n"
                              "  NtTerminateProcess 的自杀调用直接忽略；EnumProcessModules(Ex) /\r\n"
                              "  K32EnumProcessModules(Ex) / Module32FirstW/NextW 的返回里摘掉 hid.dll；\r\n"
                              "  IsDebuggerPresent / CheckRemoteDebuggerPresent 恒报「无调试器」。\r\n"
                              "- 想回到温和模式：首页「⑤ 高级开关」把「强杀模式」的勾去掉，再进一局。\r\n"
                              "- 每局的拦截统计写在 risk_inject.log 的 [shield] 行里。\r\n\r\n"
                              "【默认关闭的东西】")
            with open(str(readme), "w", encoding="utf-8-sig", newline="") as f:
                f.write(txt)

        zip_name = "生死工具箱" + APP_VERSION + ("-强杀版" if hard else "")
        for a in argv:
            if a.startswith("--zip-name="):
                zip_name = a.split("=", 1)[1].strip() or zip_name
        zip_path = rel_root / ("%s.zip" % zip_name)
        if zip_path.exists():
            zip_path.unlink()
        with zipfile.ZipFile(str(zip_path), "w", zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
            for item in sorted(stage_dir.iterdir()):
                zf.write(str(item), arcname="%s/%s" % (zip_name, item.name))
        shutil.rmtree(stage_dir, ignore_errors=True)
        print("[OK] 已生成分发压缩包: %s (%.1f MB)"
              % (zip_path, zip_path.stat().st_size / 1048576.0))
    return 0


if __name__ == "__main__":
    sys.exit(main())
