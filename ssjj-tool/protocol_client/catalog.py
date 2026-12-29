"""Official asset, item, mode & map catalog for the 1:1 SSJJ Local Client.

Combines:
1. Bundled `official_names.json` (508 official modes, 269 Chinese map names,
   14,434 items/props, 210 root avatars, 32 medals).
2. Local official PNG previews & UI textures from `D:\\code\\sjsf\\lobby-launcher\\swf-rebuild`
   when available on disk (zero-copy mounted at `/assets/official/` and `/assets/ui/`).
"""

from __future__ import annotations

import json
from pathlib import Path
import re
from typing import Any


OFFICIAL_NAMES_PATH = Path(__file__).parent / "official_names.json"
WEAPON_SLOTS_PATH = Path(__file__).parent / "weapon_slots.json"
WEAPON_SPECIALITY_PATH = Path(__file__).parent / "weapon_speciality.json"

# WeaponStorageListMediator.as filters WeaponVO.weaponSpeciality (weaponType in
# the official GameData weapon table), in this exact order.
WEAPON_QUALITY: dict[int, tuple[str, str, str]] = {
    8: ("传说品质", "legend", "ledengBg.png"),
    6: ("黄金（NEW）", "legend", "god_ItemBg.png"),
    2: ("黄金品质", "gold", "goldItemBg.png"),
    1: ("英雄品质", "hero", "hero_bg.png"),
    3: ("卓越品质", "brilliant", "brilliant_bg.png"),
}
OTHER_QUALITY = ("其它品质", "standard", "rmb_layer.png")

# 个人仓库展示排序：传说 → 彩金(黄金NEW) → 英雄 → 黄金 → 卓越 → 普通/其它
QUALITY_SORT_RANK: dict[str, int] = {
    "传说品质": 0,
    "黄金（NEW）": 1,
    "英雄品质": 2,
    "黄金品质": 3,
    "卓越品质": 4,
    "其它品质": 5,
}

ASSET_ROOTS = (
    Path(__file__).parent / "assets" / "official_lobby",
    Path(r"D:\code\sjsf\lobby-launcher\swf-rebuild\dist\SSJJ-Flash-Lobby\data\previews\official_lobby"),
    Path(r"D:\code\sjsf\lobby-launcher\data\previews\official_lobby"),
)

DATASET_PATHS = (
    Path(__file__).parent / "official_lobby_dataset.json",
    Path(r"D:\code\sjsf\lobby-launcher\swf-rebuild\assets\official_lobby_dataset.json"),
    Path(r"D:\code\sjsf\lobby-launcher\data\official_lobby_dataset.json"),
)

UI_ASSET_ROOTS = (
    Path(__file__).parent / "assets" / "ui",
    Path(r"D:\code\sjsf\lobby-launcher\swf-rebuild\assets"),
)

# Verified against lobby/common/GameModeType.as & official gameModeXML
RACE_MODE_TABS: list[dict[str, Any]] = [
    {"key": "channel", "raceType": 0, "subRaceType": 0, "name": "当前频道全部"},
    {"key": "team", "raceType": 3, "subRaceType": 0, "name": "经典团战"},
    {"key": "fast_team", "raceType": 91, "subRaceType": 0, "name": "高速团战"},
    {"key": "bomb", "raceType": 2, "subRaceType": 0, "name": "爆破战"},
    {"key": "joy_bomb", "raceType": 8, "subRaceType": 0, "name": "娱乐爆破"},
    {"key": "knife", "raceType": 4, "subRaceType": 41, "name": "刀战"},
    {"key": "sniper", "raceType": 4, "subRaceType": 42, "name": "狙击战"},
    {"key": "person", "raceType": 5, "subRaceType": 0, "name": "个人战"},
    {"key": "knife_soldier", "raceType": 15, "subRaceType": 0, "name": "刀锋战士"},
    {"key": "variation", "raceType": 6, "subRaceType": 0, "name": "变异战"},
    {"key": "final_var", "raceType": 14, "subRaceType": 0, "name": "终极变异"},
    {"key": "var_evo", "raceType": 119, "subRaceType": 0, "name": "变异进化"},
    {"key": "bighead", "raceType": 19, "subRaceType": 0, "name": "大头英雄"},
    {"key": "hide", "raceType": 25, "subRaceType": 0, "name": "躲猫猫"},
    {"key": "jump", "raceType": 30, "subRaceType": 0, "name": "身法跳跳乐"},
    {"key": "bot", "raceType": 2003, "subRaceType": 0, "name": "人机练习"},
]

# Legacy dict export kept for backward compatibility
RACE_TYPES: dict[int, str] = {m["raceType"]: m["name"] for m in RACE_MODE_TABS if m["raceType"] > 0}

SLOT_LABELS = {
    1: "武器",
    2: "角色",
    3: "道具",
    4: "投掷武器",
    5: "角色/装扮",
    6: "道具",
    8: "角色",
}

MILITARY_RANKS = (
    (100, "元帅"),
    (90, "大将"),
    (80, "上将"),
    (70, "中将"),
    (60, "少将"),
    (50, "大校"),
    (40, "上校"),
    (30, "中校"),
    (20, "少校"),
    (10, "尉官"),
    (1, "列兵"),
)

_PREVIEW_PATTERNS = {
    "weapons": re.compile(r"WeaponAssets_weapon_(\d+)\.", re.IGNORECASE),
    "characters": re.compile(r"RoleAssets_avatar_(\d+)(?:_\d+)?\.", re.IGNORECASE),
    "items": re.compile(r"StuffAssets_item_(\d+)(?:_\d+)?\.", re.IGNORECASE),
    "maps": re.compile(r"MapAssets_map_(\d+)\.", re.IGNORECASE),
    "titles": re.compile(r"(\d+)\.", re.IGNORECASE),
    "medals": re.compile(r"_medal_(\d+)\.", re.IGNORECASE),
}


def rank_title_for_level(lv: int) -> str:
    for threshold, name in MILITARY_RANKS:
        if lv >= threshold:
            stars = max(1, min(5, (lv - threshold) // 2 + 1))
            return f"{stars}星{name}" if threshold >= 60 else name
    return "新兵"


class OfficialCatalog:
    def __init__(self) -> None:
        self.preview_root: Path | None = next((p for p in ASSET_ROOTS if p.is_dir()), None)
        self.ui_root: Path | None = next((p for p in UI_ASSET_ROOTS if p.is_dir()), None)
        self.preview_index: dict[str, dict[int, str]] = {k: {} for k in _PREVIEW_PATTERNS}
        self.mode_names: dict[int, str] = dict(RACE_TYPES)
        self.map_names: dict[int, str] = {}
        self.item_names: dict[int, str] = {}
        self.avatar_meta: dict[int, dict[str, str]] = {}
        self.medal_names: dict[int, str] = {}

        self.weapons_by_id: dict[int, dict[str, Any]] = {}
        self.weapon_slots: dict[int, str] = {}
        self.weapon_speciality: dict[int, int] = {}
        self.characters_by_id: dict[int, dict[str, Any]] = {}
        self.maps_by_id: dict[int, dict[str, Any]] = {}

        self._index_previews()
        self._load_official_names()
        self._load_weapon_speciality()
        self._load_dataset()
        self._load_weapon_slots()

    def _load_weapon_speciality(self) -> None:
        try:
            rows = json.loads(WEAPON_SPECIALITY_PATH.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        self.weapon_speciality = {
            int(item_id): int(value)
            for item_id, value in rows.items()
            if str(item_id).isdigit() and str(value).isdigit()
        }

    def _quality_for_weapon(self, item_id: int) -> tuple[str, str, str]:
        quality, rarity, bg_name = WEAPON_QUALITY.get(
            self.weapon_speciality.get(item_id, -1), OTHER_QUALITY
        )
        has_ui = bool(self.preview_root and (self.preview_root / "ui").is_dir())
        bg_url = f"/assets/official/ui/{bg_name}" if has_ui else ""
        return quality, rarity, bg_url

    def _load_weapon_slots(self) -> None:
        """Use the battle client's Weapon table for actual equipment slots.

        The lobby shop export's weaponType is a shop grouping, not the bag slot.
        The bundled map joins the official shop id/codeName with Weapon.Name.
        """
        try:
            rows = json.loads(WEAPON_SLOTS_PATH.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        valid = {"主武器", "副武器", "近战武器", "投掷武器", "战术武器"}
        self.weapon_slots = {
            int(item_id): label
            for item_id, label in rows.items()
            if item_id.isdigit() and label in valid
        }
        for item_id, label in self.weapon_slots.items():
            if item_id in self.weapons_by_id:
                self.weapons_by_id[item_id]["slotLabel"] = label

    def _index_previews(self) -> None:
        if not self.preview_root:
            return
        for folder, pat in _PREVIEW_PATTERNS.items():
            sub = self.preview_root / folder
            if not sub.is_dir():
                continue
            bucket = self.preview_index[folder]
            for entry in sub.iterdir():
                if not entry.is_file():
                    continue
                m = pat.search(entry.name)
                if m:
                    num = int(m.group(1))
                    if folder == "characters":
                        # Prefer tall standing portrait (_4) over horizontal banner (_2)
                        if num not in bucket or "_4." in entry.name:
                            bucket[num] = f"/assets/official/{folder}/{entry.name}"
                    elif num not in bucket or "_2." in entry.name or "_1." in entry.name:
                        bucket[num] = f"/assets/official/{folder}/{entry.name}"

    def _load_official_names(self) -> None:
        if not OFFICIAL_NAMES_PATH.is_file():
            return
        try:
            data = json.loads(OFFICIAL_NAMES_PATH.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        for k, v in (data.get("modes") or {}).items():
            if k.isdigit():
                self.mode_names[int(k)] = str(v)
        for k, v in (data.get("maps") or {}).items():
            if k.isdigit():
                mid = int(k)
                self.map_names[mid] = str(v)
                self.maps_by_id[mid] = {
                    "id": mid,
                    "name": str(v),
                    "image": self.preview_index["maps"].get(mid, ""),
                }
        for k, v in (data.get("items") or {}).items():
            if k.isdigit():
                self.item_names[int(k)] = str(v)
        for k, v in (data.get("avatars") or {}).items():
            if k.isdigit() and isinstance(v, dict):
                cid = int(k)
                self.avatar_meta[cid] = v
                self.characters_by_id[cid] = {
                    "id": cid,
                    "name": str(v.get("name") or f"角色 #{cid}"),
                    "category": "characters",
                    "slotLabel": str(v.get("faction") or "通用"),
                    "faction": str(v.get("faction") or "通用"),
                    "quality": "英雄",
                    "rarity": "hero",
                    "image": self.preview_index["characters"].get(cid, ""),
                }
        for k, v in (data.get("medals") or {}).items():
            if k.isdigit():
                self.medal_names[int(k)] = str(v)

    def _load_dataset(self) -> None:
        dataset_path = next((p for p in DATASET_PATHS if p.is_file()), None)
        if not dataset_path:
            return
        try:
            raw = json.loads(dataset_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        if not isinstance(raw, dict):
            return

        for row in raw.get("weapons") or []:
            if not isinstance(row, dict):
                continue
            item_id = _to_int(row.get("id"))
            if item_id <= 0:
                continue
            # The legacy dataset inferred a quality label with the wrong value
            # mapping. Use the complete official weaponType table instead.
            q_tag, rarity, bg_url = self._quality_for_weapon(item_id)
            cat_name = str(row.get("categoryName") or row.get("category") or "主武器")
            self.weapons_by_id[item_id] = {
                "id": item_id,
                "name": str(row.get("name") or self.item_names.get(item_id) or f"武器 #{item_id}"),
                "category": "weapons",
                "slotLabel": cat_name,
                "quality": q_tag,
                "rarity": rarity,
                "bgUrl": bg_url,
                "image": self.preview_index["weapons"].get(item_id, ""),
            }

        for row in raw.get("characters") or []:
            if not isinstance(row, dict):
                continue
            char_id = _to_int(row.get("id"))
            if char_id <= 0:
                continue
            raw_fac = str(row.get("faction") or "")
            # The dataset's legacy labels are from group=1 (T) / group=2 (CT).
            # Prefer the separately extracted official avatar faction metadata.
            official_fac = str(self.avatar_meta.get(char_id, {}).get("faction") or "")
            fac = official_fac or (
                "风暴联盟" if "联" in raw_fac or "匪" in raw_fac
                else ("雷霆战警" if "风" in raw_fac or "警" in raw_fac else (raw_fac or "通用"))
            )
            existing = self.characters_by_id.get(char_id, {})
            self.characters_by_id[char_id] = {
                "id": char_id,
                "name": str(row.get("name") or existing.get("name") or f"角色 #{char_id}"),
                "category": "characters",
                "slotLabel": fac,
                "faction": fac,
                "quality": "英雄",
                "rarity": "hero",
                "image": self.preview_index["characters"].get(char_id, "") or existing.get("image", ""),
            }

    def ui_assets(self) -> dict[str, Any]:
        has_ui = bool(self.preview_root and (self.preview_root / "ui").is_dir())
        has_assets = bool(self.ui_root)
        return {
            "lobbyBg": "/assets/ui/lobby_bg.png" if has_assets else "",
            "warehouseBg": "/assets/ui/warehouse_bg.png" if has_assets else "",
            "roleBg": "/assets/ui/role_bg.png" if has_assets else "",
            "permIcon": "/assets/official/ui/nerver_expired_weapon_icon.png" if has_ui else "",
            "posterMaps": {
                "ent": self.preview_index["maps"].get(12, ""),
                "ladder": self.preview_index["maps"].get(1, ""),
                "adv": self.preview_index["maps"].get(18, ""),
                "classic": self.preview_index["maps"].get(14, ""),
                "var": self.preview_index["maps"].get(13, ""),
            },
        }

    def lookup_mode_name(self, race_type: int, sub_race_type: int = 0) -> str:
        if sub_race_type > 0 and sub_race_type in self.mode_names:
            return self.mode_names[sub_race_type]
        if race_type in self.mode_names:
            return self.mode_names[race_type]
        return f"模式 #{race_type}"

    def lookup_map(self, scene_id: int) -> dict[str, Any]:
        if scene_id in self.maps_by_id:
            return self.maps_by_id[scene_id]
        name = self.map_names.get(scene_id) or f"地图 #{scene_id}"
        return {
            "id": scene_id,
            "name": name,
            "image": self.preview_index["maps"].get(scene_id, ""),
        }

    def lookup_item(self, tid: int, item_type: int = 0) -> dict[str, Any]:
        if item_type == 1:
            if tid in self.weapons_by_id:
                return self.weapons_by_id[tid]
            nm = self.item_names.get(tid) or f"武器 #{tid}"
            quality, rarity, bg_url = self._quality_for_weapon(tid)
            return {
                "id": tid,
                "name": nm,
                "category": "weapons",
                "slotLabel": self.weapon_slots.get(tid, "主武器"),
                "quality": quality,
                "rarity": rarity,
                "bgUrl": bg_url,
                "image": self.preview_index["weapons"].get(tid, ""),
            }
        if item_type in (2, 5, 8) and tid in self.characters_by_id:
            return self.characters_by_id[tid]
        if item_type == 3:
            nm = self.item_names.get(tid) or f"道具 #{tid}"
            return {
                "id": tid,
                "name": nm,
                "category": "items",
                "slotLabel": "道具",
                "quality": "道具",
                "rarity": "epic",
                "bgUrl": "",
                "image": self.preview_index["items"].get(tid, ""),
            }
        if tid in self.weapons_by_id:
            return self.weapons_by_id[tid]
        if tid in self.characters_by_id:
            return self.characters_by_id[tid]
        nm = self.item_names.get(tid) or f"{SLOT_LABELS.get(item_type, '物品')} #{tid}"
        return {
            "id": tid,
            "name": nm,
            "category": "items",
            "slotLabel": SLOT_LABELS.get(item_type, "道具"),
            "quality": "",
            "rarity": "standard",
            "bgUrl": "",
            "image": self.preview_index["items"].get(tid, ""),
        }

    def format_room_row(self, row: dict[str, Any], fallback_race_type: int = 0) -> dict[str, Any]:
        """Normalize RoomListItemInfo / RoomInfo with exact official 16p + 2-observer semantics."""
        room_id = int(row.get("roomId") or 0)
        display_id = int(row.get("roomDisplayId") or (room_id % 10000))
        channel_id = int(row.get("channelId") or (room_id // (1 << 38) if room_id >= (1 << 38) else 0))
        race_type = int(row.get("raceType") or fallback_race_type or 0)
        sub_race_type = int(row.get("subRaceType") or 0)
        scene_id = int(row.get("sceneId") or 0)
        map_info = self.lookup_map(scene_id)

        # Combat player limit vs total room limit (gameLimitNumber=16, limitNumber=18 when 2 observers)
        raw_game_limit = int(row.get("gameLimitNumber") or 0)
        raw_total_limit = int(row.get("limitNumber") or 0)
        observer_flag = bool(row.get("observerFlag"))

        if raw_game_limit > 0:
            game_limit = raw_game_limit
        elif raw_total_limit > 0:
            game_limit = raw_total_limit - 2 if (observer_flag and raw_total_limit in (18, 12, 10)) else raw_total_limit
        else:
            game_limit = 16

        total_limit = max(raw_total_limit, game_limit + (2 if observer_flag else 0))
        observer_limit = max(2 if observer_flag else 0, total_limit - game_limit)

        raw_battle = row.get("battleNumber")
        access_num = int(row.get("accessNumber") or 0)
        battle_num = int(raw_battle) if isinstance(raw_battle, (int, float)) else min(access_num, game_limit)
        observer_num = max(0, access_num - battle_num)

        # Official room status from SearchRoomProxy.as: status==0 waiting, status==2 in-game
        status = int(row.get("status") or 0)
        game_status = int(row.get("gameStatus") or 0)
        is_join = bool(row.get("isJoin", True))
        if status == 0:
            status_label = "等待中"
            status_kind = "waiting"
        elif game_status >= 2 or not is_join:
            status_label = "即将结束"
            status_kind = "closing"
        else:
            status_label = "游戏中"
            status_kind = "playing"

        is_encrypt = bool(row.get("isEncrypt") or row.get("password"))
        rule_type = int(row.get("ruleType") or 0)
        rule_val = int(row.get("ruleValue") or 0)
        rule_text = _format_rule_summary(race_type, rule_type, rule_val)

        return {
            "roomId": room_id,
            "roomDisplayId": display_id,
            "channelId": channel_id,
            "roomName": str(row.get("roomName") or f"房间 #{display_id}"),
            "raceType": race_type,
            "subRaceType": sub_race_type,
            "raceName": self.lookup_mode_name(race_type, sub_race_type),
            "sceneId": scene_id,
            "mapName": map_info["name"],
            "mapImage": map_info["image"],
            "battleNumber": battle_num,
            "gameLimitNumber": game_limit,
            "accessNumber": access_num,
            "limitNumber": total_limit,
            "observerFlag": observer_flag,
            "observerNumber": observer_num,
            "observerLimit": observer_limit,
            "status": status,
            "gameStatus": game_status,
            "statusLabel": status_label,
            "statusKind": status_kind,
            "isEncrypt": is_encrypt,
            "isJoin": is_join,
            "ruleType": rule_type,
            "ruleValue": rule_val,
            "ruleText": rule_text,
            "ownerId": int(row.get("createCharacterId") or 0),
            "ownerName": str(row.get("createCharName") or ""),
            "ownerVipLv": int(row.get("createCharVipLv") or 0),
        }

    def hydrate_user_state(self, user_info: dict[str, Any], server_name: str = "") -> dict[str, Any]:
        """Convert official callBackGetUserDataByLogin UserInfo into UI-ready JSON."""
        lv = _to_int(user_info.get("lv") or 1)
        avatar_bags = user_info.get("avatarBagData") or []
        avatar_bag_index = _to_int(user_info.get("selectAvatarBagIndex") or 0)
        selected_avatar_bag = (
            avatar_bags[avatar_bag_index]
            if isinstance(avatar_bags, list) and 0 <= avatar_bag_index < len(avatar_bags)
            and isinstance(avatar_bags[avatar_bag_index], dict)
            else {}
        )
        avatar_ct = user_info.get("rootAvatarDataCT") or {}
        avatar_t = user_info.get("rootAvatarDataT") or {}
        if not isinstance(avatar_ct, dict):
            avatar_ct = {}
        if not isinstance(avatar_t, dict):
            avatar_t = {}
        profile = {
            "playerName": str(user_info.get("playerName") or user_info.get("username") or "未知战士"),
            "username": str(user_info.get("username") or ""),
            "userId": _to_int(user_info.get("userId")),
            "characterId": _to_int(user_info.get("characterId")),
            "globalCharId": _to_int(user_info.get("globalCharId") or user_info.get("characterId")),
            "lv": lv,
            "rankTitle": rank_title_for_level(lv),
            "vipLv": _to_int(user_info.get("vipLv") or 0),
            "exp": _to_int(user_info.get("exp") or 0),
            "gp": _to_int(user_info.get("gp") or 0),
            "gold": _to_int(user_info.get("gold") or 0),
            "cash": _to_int(user_info.get("cash") or user_info.get("voucher") or 0),
            "selectedBagIndex": _to_int(user_info.get("selectedBagIndex") or 0),
            "clientTeam": _to_int(user_info.get("clientTeam") or 1),
            "selectedAvatarBagIndex": avatar_bag_index,
            "avatarBagCount": len(avatar_bags) if isinstance(avatar_bags, list) else 0,
            "selectedAvatarCTId": _to_int(selected_avatar_bag.get("rootAvatarCTID") or avatar_ct.get("rootAvatarId") or 0),
            "selectedAvatarTId": _to_int(selected_avatar_bag.get("rootAvatarTID") or avatar_t.get("rootAvatarId") or 0),
            "teamName": str(user_info.get("teamName") or ""),
            "serverName": server_name,
        }

        storage_map = user_info.get("storageMap")
        if not isinstance(storage_map, dict):
            storage_map = {}

        warehouse: list[dict[str, Any]] = []
        storage_by_id: dict[str, dict[str, Any]] = {}
        for sid_key, bean in storage_map.items():
            if not isinstance(bean, dict):
                continue
            tid = _to_int(bean.get("tid") or bean.get("itemId") or bean.get("id"))
            item_type = _to_int(bean.get("type") or bean.get("itemType"))
            meta = self.lookup_item(tid, item_type)
            storage_id = _extract_storage_id(bean.get("id")) or _extract_storage_id(sid_key) or str(sid_key)
            item_obj = {
                "storageId": storage_id,
                "tid": tid,
                "name": meta["name"],
                "category": meta["category"],
                "type": item_type,
                "slotLabel": meta.get("slotLabel") or SLOT_LABELS.get(item_type, "道具"),
                "quality": meta.get("quality") or "",
                "rarity": meta.get("rarity") or "standard",
                "bgUrl": meta.get("bgUrl") or "",
                "image": meta["image"],
                "count": _to_int(bean.get("count") or bean.get("num") or 1),
                "expiredTime": _to_int(bean.get("expiredTime") or 0),
                "isPermanent": _to_int(bean.get("expiredTime") or 0) <= 0,
                "equippedBags": [],
                "favorite": bool((bean.get("extBean") or {}).get("store"))
                if isinstance(bean.get("extBean"), dict) else False,
            }
            warehouse.append(item_obj)
            storage_by_id[storage_id] = item_obj

        # 武器按 传说 → 彩金(黄金NEW) → 英雄 → 黄金 → 卓越 → 其它品质 排序；同品质按 tid 从大到小（发布时间由新到旧）
        warehouse.sort(
            key=lambda it: (
                0 if it["category"] == "weapons" else 1,
                QUALITY_SORT_RANK.get(it.get("quality") or "", 5) if it["category"] == "weapons" else 0,
                -_to_int(it.get("tid")),
            )
        )

        raw_bags = user_info.get("bagArray")
        if not isinstance(raw_bags, list):
            raw_bags = []

        bags: list[dict[str, Any]] = []
        bag_slot_fields = (
            ("masterWeapon", "主武器"),
            ("secondaryWeapon", "副武器"),
            ("closedWeapon", "近战武器"),
            ("bom1", "投掷武器"),
            ("bom2", "战术雷 2"),
            ("bom3", "战术雷 3"),
            ("tacticalWeapon", "战术武器"),
        )
        for idx, bag in enumerate(raw_bags):
            if not isinstance(bag, dict):
                bags.append({"index": idx, "name": f"配置 {idx + 1}", "slots": []})
                continue
            slots = []
            for field_name, label in bag_slot_fields:
                raw_val = bag.get(field_name)
                sid_str = _extract_storage_id(raw_val)
                item = storage_by_id.get(sid_str) if sid_str else None
                if item and idx not in item["equippedBags"]:
                    item["equippedBags"].append(idx)
                if item and item["category"] == "weapons" and item["tid"] not in self.weapon_slots:
                    item["slotLabel"] = "投掷武器" if field_name.startswith("bom") else label
                slots.append({
                    "slotKey": field_name,
                    "label": label,
                    "storageId": sid_str,
                    "item": item,
                })
            bags.append({
                "index": idx,
                "name": f"配置 {idx + 1}",
                "score": _to_int(bag.get("bagDataScore") or 0),
                "slots": slots,
            })

        while len(bags) < 5:
            idx = len(bags)
            bags.append({"index": idx, "name": f"配置 {idx + 1}", "score": 0, "slots": []})

        characters: list[dict[str, Any]] = []
        known_char_ids: set[int] = set()
        avatar_map = user_info.get("rootAvatarDataHashMap")
        if isinstance(avatar_map, dict):
            for k, v in avatar_map.items():
                tid = _to_int(v.get("rootAvatarId") or v.get("tid") if isinstance(v, dict) else k)
                if tid <= 0 or tid in known_char_ids:
                    continue
                meta = self.lookup_item(tid, 2)
                characters.append({
                    "id": tid,
                    "storageId": _extract_storage_id(v.get("id") if isinstance(v, dict) else k),
                    "name": meta["name"],
                    "faction": meta.get("faction") or meta.get("slotLabel") or "通用",
                    "image": meta["image"],
                })
                known_char_ids.add(tid)

        for item in warehouse:
            if item["category"] == "characters" and item["tid"] not in known_char_ids:
                characters.append({
                    "id": item["tid"],
                    "storageId": item["storageId"],
                    "name": item["name"],
                    "faction": item["slotLabel"],
                    "image": item["image"],
                })
                known_char_ids.add(item["tid"])

        rarity_rank = {"legend": 0, "brilliant": 1, "hero": 2, "gold": 3, "epic": 4, "standard": 5}
        warehouse.sort(key=lambda x: (
            0 if x["equippedBags"] else 1,
            0 if x["category"] == "weapons" else (1 if x["category"] == "characters" else 2),
            rarity_rank.get(x["rarity"], 9),
            0 if x["image"] else 1,
            -x["tid"],
        ))
        characters.sort(key=lambda c: (0 if c["image"] else 1, c["id"]))

        return {
            "profile": profile,
            "warehouse": warehouse,
            "bags": bags,
            "characters": characters,
            "uiAssets": self.ui_assets(),
            "stats": {
                "warehouseCount": len(warehouse),
                "weaponCount": sum(1 for x in warehouse if x["category"] == "weapons"),
                "characterCount": len(characters),
                "imagesResolved": sum(1 for x in warehouse if x["image"]),
                "hasOfficialAssets": bool(self.preview_root),
            },
        }


def _format_rule_summary(race_type: int, rule_type: int, rule_value: int) -> str:
    if rule_value <= 0:
        return "标准规则"
    if race_type in (2, 8, 13, 23, 27, 61, 6, 7, 14, 16, 17, 19, 25, 31, 33, 119):
        return f"{rule_value} 回合"
    if rule_type == 1:
        return f"{rule_value} 杀敌"
    if rule_type == 2:
        return f"{rule_value} 分钟"
    return f"目标 {rule_value}"


def _to_int(val: Any) -> int:
    if isinstance(val, bool):
        return int(val)
    if isinstance(val, (int, float)):
        return int(val)
    if isinstance(val, str):
        try:
            return int(float(val))
        except ValueError:
            return 0
    return 0


def _extract_storage_id(val: Any) -> str:
    if val is None or isinstance(val, bool):
        return ""
    if isinstance(val, (int, float)):
        iv = int(val)
        return str(iv) if iv > 0 else ""
    if isinstance(val, str):
        s = val.strip()
        if s in ("", "0"):
            return ""
        try:
            return str(int(float(s)))
        except ValueError:
            return s
    if isinstance(val, dict):
        raw = val.get("id") or val.get("storageId")
        return _extract_storage_id(raw)
    return ""
