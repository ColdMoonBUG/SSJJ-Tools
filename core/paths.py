r"""统一路径解析：游戏目录 / 战斗端 / 大厅缓存 / 数据目录 / 随包静态资产。

所有模块都应该从这里取路径，不要再各自拼 ``D:\\SSJJ-4399``、``battle\\*_64``、
``lobby_res_cache`` 或外部研究目录。
"""

from __future__ import annotations

import os
import pathlib
import sys
from functools import lru_cache

_REPO = pathlib.Path(__file__).resolve().parents[1]   # ssjj-tool/


def repo_root() -> pathlib.Path:
    """源码仓库根目录（ssjj-tool/）。"""
    return _REPO


def bundle_root() -> pathlib.Path:
    """只读资源根目录：打包版为 PyInstaller ``_MEIPASS``，源码模式为 ``ssjj-tool/``。"""
    frozen = getattr(sys, "_MEIPASS", None)
    if frozen:
        return pathlib.Path(frozen)
    return _REPO


def assets_dir() -> pathlib.Path:
    """随包只读静态资产目录（assets/）。"""
    return bundle_root() / "assets"


def bridge_assets_dir() -> pathlib.Path:
    """514 桥接随包资产目录（aressoul.dll / rpc_catalog.json / item_names.json.gz）。"""
    primary = assets_dir() / "bridge"
    if primary.is_dir():
        return primary
    # 兼容旧打包目录结构
    legacy = bundle_root() / "mpbridge"
    if legacy.is_dir():
        return legacy
    return primary


def weapon_catalog_path() -> pathlib.Path:
    """武器/皮肤目录 weapon_catalog.json：优先在线 CDN 同步版，其次随包内置版。"""
    live = data_dir() / "weapon_catalog.json"
    if live.is_file():
        return live
    cand = bundle_root() / "weapon_catalog.json"
    if cand.is_file():
        return cand
    return _REPO / "weapon_catalog.json"


@lru_cache(maxsize=1)
def data_dir() -> pathlib.Path:
    """可写数据目录：环境变量 > 打包版(boot/exe 旁) > 源码模式 ssjj-tool/data。"""
    env = os.environ.get("SSJJ_TOOLBOX_DATA")
    if env:
        p = pathlib.Path(env)
        p.mkdir(parents=True, exist_ok=True)
        return p
    if not getattr(sys, "frozen", False):
        dev = _REPO / "data"
        dev.mkdir(parents=True, exist_ok=True)
        return dev
    try:
        import boot  # 迁移兼容：读取 exe 同目录或 LOCALAPPDATA 兜底

        return pathlib.Path(str(boot.data_dir()))
    except Exception:
        pass
    return pathlib.Path(sys.executable).resolve().parent


def data_file(name: str) -> pathlib.Path:
    """先找可写数据目录，若打包只读资产里有同名文件也提供显式回退 helper。"""
    return data_dir() / name


def bundled_data_file(name: str) -> pathlib.Path:
    """优先取可写数据目录中的同名文件，不存在时回退到随包内置 data/。"""
    writable = data_dir() / name
    if writable.is_file():
        return writable
    bundled = bundle_root() / "data" / name
    if bundled.is_file():
        return bundled
    return writable


def local_appdata_dir() -> pathlib.Path:
    base = os.environ.get("LOCALAPPDATA") or str(pathlib.Path.home() / "AppData" / "Local")
    p = pathlib.Path(base) / "ssjj-toolbox"
    p.mkdir(parents=True, exist_ok=True)
    return p


@lru_cache(maxsize=1)
def game_dir() -> pathlib.Path:
    env = os.environ.get("SSJJ_GAME_DIR")
    if env and pathlib.Path(env).is_dir():
        return pathlib.Path(env)
    for cand in (pathlib.Path(r"D:\SSJJ-4399"), pathlib.Path(r"C:\SSJJ-4399")):
        if cand.is_dir():
            return cand
    return pathlib.Path(r"D:\SSJJ-4399")


def battle_dir() -> pathlib.Path:
    return game_dir() / "battle"


def lobby_dir() -> pathlib.Path:
    return game_dir() / "Lobby"


def lobby_cache() -> pathlib.Path:
    """大厅/微端 CDN 缓存根目录（内含 Windows/weapon、resources/sign_*.xml）。"""
    primary = data_dir() / "lobby_res_cache"
    if primary.is_dir():
        return primary
    legacy = _REPO / "_local" / "lobby_res_cache"
    if legacy.is_dir():
        return legacy
    return primary


def weapon_model_dir() -> pathlib.Path:
    """战斗端模型包目录：``lobby_res_cache\\Windows\\weapon``。"""
    return lobby_cache() / "Windows" / "weapon"


def reset_cache() -> None:
    """清除路径缓存（供测试或用户切换游戏目录后调用）。"""
    data_dir.cache_clear()
    game_dir.cache_clear()
