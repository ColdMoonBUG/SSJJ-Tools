r"""冒险模式物品中文名与武器模型代码解析表。

说明：服务端 storageMap 的 tid 命名空间按 ``type`` 分表（武器/皮肤/芯片/礼包/道具各自编号），
因此必须先按 ``item_type`` 路由到对应子表，再回退到官方 weapon_catalog / skin_aliases。
"""

from __future__ import annotations

import gzip
import json
import pathlib
from functools import lru_cache
from typing import Any

from core import paths

#: StorageItemType -> 中文名
ITEM_TYPES: dict[int, str] = {
    1: "武器",
    2: "角色",
    3: "道具",
    4: "礼包",
    6: "芯片",
    8: "皮肤",
    9: "皮肤箱",
    10: "自选包",
    11: "龙骑兵",
    12: "芯片礼包",
    13: "龙骑芯片",
    14: "普通箱",
    15: "武器配件",
    16: "角色部件",
    17: "角色装备",
    18: "限时部件",
    19: "收益卡",
    20: "符文",
    21: "符文包",
    23: "自选箱",
    28: "戒指",
    29: "魂石",
}

_TYPE_TO_TABLES: dict[int, tuple[str, ...]] = {
    1: ("weapon", "item"),
    11: ("weapon", "item"),
    8: ("skin", "item"),
    6: ("chip", "item"),
    13: ("chip", "item"),
    4: ("pack", "item"),
    9: ("pack", "skin", "item"),
    10: ("pack", "item"),
    12: ("pack", "item"),
    14: ("pack", "item"),
    21: ("pack", "item"),
    23: ("pack", "item"),
}


def item_names_path() -> pathlib.Path:
    return paths.bridge_assets_dir() / "item_names.json.gz"


@lru_cache(maxsize=1)
def _load_tables() -> dict[str, dict[str, str]]:
    p = item_names_path()
    if p.is_file():
        try:
            with gzip.open(p, "rt", encoding="utf-8") as fh:
                raw = json.load(fh)
            if isinstance(raw, dict):
                return {
                    k: (v if isinstance(v, dict) else {})
                    for k, v in raw.items()
                }
        except (OSError, json.JSONDecodeError):
            pass
    return {"weapon": {}, "skin": {}, "item": {}, "chip": {}, "pack": {}}


@lru_cache(maxsize=1)
def _load_catalog_indexes() -> tuple[dict[str, str], dict[str, str], dict[str, str]]:
    """返回 (id->name, id->code, name->code)。"""
    id_to_name: dict[str, str] = {}
    id_to_code: dict[str, str] = {}
    name_to_code: dict[str, str] = {}
    p = paths.weapon_catalog_path()
    if not p.is_file():
        return id_to_name, id_to_code, name_to_code
    try:
        cat = json.loads(p.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError):
        return id_to_name, id_to_code, name_to_code
    for section in ("weapons", "skins"):
        for entry in cat.get(section) or ():
            if not isinstance(entry, dict):
                continue
            eid = entry.get("id")
            code = str(entry.get("code") or "").strip()
            name = str(entry.get("name") or "").strip()
            if eid is not None:
                sid = str(eid)
                if name and sid not in id_to_name:
                    id_to_name[sid] = name
                if code and sid not in id_to_code:
                    id_to_code[sid] = code
            if name and code and name not in name_to_code:
                name_to_code[name] = code
    return id_to_name, id_to_code, name_to_code


def resolve_name(tid: str | int, item_type: int | None = None, existing_name: str = "") -> str:
    """按 (item_type, tid) 解析中文物品名称。"""
    if existing_name and existing_name.strip():
        return existing_name.strip()
    key = str(int(tid)) if isinstance(tid, (int, float)) else str(tid).strip()
    if not key:
        return ""
    tables = _load_tables()
    order = _TYPE_TO_TABLES.get(int(item_type) if item_type is not None else -1,
                                ("item", "weapon", "pack", "chip", "skin"))
    for bucket in order:
        found = tables.get(bucket, {}).get(key)
        if found:
            return found
    # 皮肤补录表
    try:
        from protocol_client.skin_aliases import name_for_tid

        alias = name_for_tid(key)
        if alias:
            return alias
    except Exception:
        pass
    # 官方 weapon_catalog 兜底
    id_to_name, _, _ = _load_catalog_indexes()
    if key in id_to_name:
        return id_to_name[key]
    return ""


def resolve_weapon_code(tid: str | int, name: str = "", item_type: int | None = None) -> str | None:
    """把背包物品映射为战斗端模型包代码（如 oath_sniper / ak47_hero）。"""
    key = str(int(tid)) if isinstance(tid, (int, float)) else str(tid).strip()
    _, id_to_code, name_to_code = _load_catalog_indexes()
    if key in id_to_code:
        return id_to_code[key]
    resolved_name = name.strip() if name else resolve_name(key, item_type=item_type)
    if resolved_name and resolved_name in name_to_code:
        return name_to_code[resolved_name]
    # 模糊匹配（去掉前后空格/大小写差异）
    if resolved_name:
        low = resolved_name.lower()
        for cname, code in name_to_code.items():
            if cname.lower() == low:
                return code
    return None


def reset_cache() -> None:
    _load_tables.cache_clear()
    _load_catalog_indexes.cache_clear()
