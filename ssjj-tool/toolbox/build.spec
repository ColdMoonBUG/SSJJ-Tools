# -*- mode: python ; coding: utf-8 -*-
from pathlib import Path

ROOT = Path(SPECPATH).resolve().parent
TOOLBOX = Path(SPECPATH).resolve()

a = Analysis(
    [str(TOOLBOX / "ssjj_toolbox.py")],
    pathex=[str(TOOLBOX), str(ROOT)],
    binaries=[],
    datas=[(str(TOOLBOX / "data" / name), "toolbox/data")
           for name in ("optical-cover.jpg", "chevron-down.svg")],
    hiddenimports=[],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=["tkinter", "numpy", "matplotlib"],
    noarchive=False,
)

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name="生死狙击工具箱",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    uac_admin=True,
)
