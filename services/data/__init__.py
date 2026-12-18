r"""统一数据服务：收口 weapon_catalog / skin_aliases / weapon_models / weapon_assets / skin_sync / name_index。"""

from __future__ import annotations

import json
import pathlib
from typing import Any

from core import paths, store


def load_weapon_catalog() -> dict[str, Any]:
    p = paths.weapon_catalog_path()
    if not p.is_file():
        return {"weapons": [], "skins": []}
    try:
        return json.loads(p.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError):
        return {"weapons": [], "skins": []}


def load_weapon_models() -> dict[str, Any]:
    p = paths.bundled_data_file("weapon_models.json")
    if not p.is_file():
        return {}
    try:
        data = json.loads(p.read_text(encoding="utf-8-sig"))
        return data.get("models") if isinstance(data, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


def load_weapon_assets() -> dict[str, Any]:
    p = paths.bundled_data_file("weapon_assets.json")
    if not p.is_file():
        return {}
    try:
        data = json.loads(p.read_text(encoding="utf-8-sig"))
        return data if isinstance(data, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


def asset_summary() -> dict[str, int]:
    return {
        "model_bundles": len(load_weapon_models()),
        "parsed_assets": len(load_weapon_assets()),
    }


def scan_single_weapon_asset(bundle_path: str | pathlib.Path) -> dict[str, Any]:
    from protocol_client import weapon_assets as wa

    return wa.scan_one(pathlib.Path(bundle_path))


def sync_skins(force: bool = False, channel: str | None = None) -> dict[str, Any]:
    from protocol_client import skin_sync

    return skin_sync.auto_refresh(force=force, channel=channel)


def sync_skins_from_cdn(channel: str = "s994", force: bool = False) -> dict[str, Any]:
    from services.data import cdn_gamedata

    return cdn_gamedata.sync_from_cdn(channel=channel, force=force)


def search_name(query: str, limit: int = 30) -> list[dict[str, Any]]:
    from protocol_client import name_index

    return name_index.search(query, limit=limit)


def skin_aliases_store() -> dict[str, Any]:
    return store.load("skin_aliases.json", {}) or {}
