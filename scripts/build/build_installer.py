# -*- coding: utf-8 -*-
"""一键构建主程序与独立安装程序（锁死 v1.2.26 稳定版基线二进制）。

用法：
    python build_installer.py             编译主程序 + 同步素材 + 打包安装程序
    python build_installer.py --skip-app  跳过主程序打包，仅用当前版本主程序打包安装程序
"""
from __future__ import annotations

import hashlib
import shutil
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
for _p in (ROOT, ROOT / "toolbox", ROOT / "services" / "engine"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

from risk import proxy_sync
from toolbox.updater import APP_VERSION


def _md5(p: Path) -> str:
    h = hashlib.md5()
    with p.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def main(argv=None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(errors="backslashreplace")
    argv = list(sys.argv[1:] if argv is None else argv)
    skip_app = "--skip-app" in argv

    # 1. 双重基线校验（绝不允许误打非 v1.2.26 二进制）
    ok, detail = proxy_sync.canon_ok()
    if not ok:
        raise SystemExit("[FAIL] hid.dll 基线校验失败: %s" % detail)
    pok, pdetail = proxy_sync.payload_canon_ok()
    if not pok:
        raise SystemExit("[FAIL] 托管载荷基线校验失败: %s" % pdetail)
    print("[OK] v1.2.26 代理基线: %s" % detail)
    print("[OK] v1.2.26 载荷基线: %s" % pdetail)

    ver_dir = ROOT / "versions" / ("v" + APP_VERSION)
    app_exe = ver_dir / "dist" / "生死狙击工具箱.exe"

    # 2. 打包主程序（使用 --use-existing-proxy 锁死 v1.2.26 基线）
    if not skip_app or not app_exe.is_file():
        print("[*] 正在打包主程序 v%s …" % APP_VERSION)
        rc = subprocess.call(
            [sys.executable, str(ROOT / "build_exe.py"), "--use-existing-proxy"],
            cwd=str(ROOT),
        )
        if rc != 0 or not app_exe.is_file():
            raise SystemExit("[FAIL] 主程序打包失败 (rc=%d)" % rc)

    # 3. 同步素材到 installer/assets
    inst_dir = ROOT / "installer"
    assets = inst_dir / "assets"
    assets.mkdir(parents=True, exist_ok=True)
    shutil.copy2(app_exe, assets / "生死狙击工具箱.exe")
    shutil.copy2(ROOT / "risk" / "proxy" / "hid.dll", assets / "hid.dll")
    (assets / "version.txt").write_text(APP_VERSION + "\n", encoding="ascii")
    print("[OK] 已同步安装素材: exe=%.1f MB, hid.dll=%s"
          % ((assets / "生死狙击工具箱.exe").stat().st_size / 1024 / 1024,
             _md5(assets / "hid.dll")[:8]))

    # 4. 打包独立图形安装程序（带 UAC 管理员提权，支持自动识别游戏目录与写注册表/部署代理）
    inst_name = "SSJJ工具箱安装程序-v%s" % APP_VERSION
    release_dir = ver_dir / "release"
    release_dir.mkdir(parents=True, exist_ok=True)
    dist_dir = inst_dir / "dist"
    work_dir = ver_dir / "installer_work"
    spec_dir = ver_dir / "installer_spec"

    cmd = [
        sys.executable, "-m", "PyInstaller",
        "--noconfirm", "--clean", "--onefile", "--noconsole", "--uac-admin",
        "--name", inst_name,
        "--distpath", str(dist_dir),
        "--workpath", str(work_dir),
        "--specpath", str(spec_dir),
        "--paths", str(inst_dir),
        "--add-data", "%s;assets" % assets,
        str(inst_dir / "gui.py"),
    ]
    print("[*] 正在打包安装程序: %s.exe …" % inst_name)
    t0 = time.time()
    rc = subprocess.call(cmd, cwd=str(inst_dir))
    if rc != 0:
        raise SystemExit("[FAIL] 安装程序打包失败 (rc=%d)" % rc)

    built = dist_dir / (inst_name + ".exe")
    if not built.is_file():
        raise SystemExit("[FAIL] 未找到构建产物: %s" % built)

    final_out = release_dir / built.name
    shutil.copy2(built, final_out)
    print("[OK] 安装程序构建成功 (%.1fs): %s (%.1f MB)"
          % (time.time() - t0, final_out, final_out.stat().st_size / 1024 / 1024))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
