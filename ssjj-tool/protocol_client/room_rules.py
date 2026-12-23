"""Read-only official gamedata room rule loader and room-list field validator.

Uses the same authoritative tables as the official AS3 client:
- gamedata/channelRule.json        (allowed modes per channelType)
- gamedata/channel_map_sort.json   (allowed maps per mode & channelType)
- gamedata/channel_roomMember.json (allowed limitNumber per mode & channelType)
- gamedata/channel_roomRule.json   (allowed ruleType/ruleValue per mode & channelType)
- config/map_*.xml                 (map display names only; NOT used as mode-map truth)
"""

from __future__ import annotations

from dataclasses import dataclass, field
import json
from pathlib import Path
from typing import Any
import xml.etree.ElementTree as ET

from .session import ROOM_NAME_MAX_CHARS


DEFAULT_GAMEDATA_DIR = Path(r"D:\code\sjsf\_work\reverse\official\gamedata")
DEFAULT_CONFIG_DIR = Path(r"D:\code\sjsf\_work\reverse\official\config")

# Core fields inspected when auditing read-only room list snapshots.
ROOM_LIST_AUDIT_FIELDS: tuple[str, ...] = (
    "roomId",
    "roomDisplayId",
    "roomName",
    "channelId",
    "raceType",
    "subRaceType",
    "sceneId",
    "ruleType",
    "ruleValue",
    "limitNumber",
    "gameLimitNumber",
    "accessNumber",
    "status",
    "gameStatus",
    "observerFlag",
    "isJoin",
)


def _split_ints(raw: Any) -> list[int]:
    out: list[int] = []
    for part in str(raw or "").split("|"):
        part = part.strip()
        if part.lstrip("-").isdigit():
            out.append(int(part))
    return out


def _effective_mode(race_type: int, sub_race_type: int = 0) -> int:
    return sub_race_type if sub_race_type > 0 else race_type


@dataclass(frozen=True)
class RoomAuditResult:
    """Read-only validation result for a single room entry."""

    room_id: int
    channel_id: int
    channel_type: int | None
    race_type: int
    sub_race_type: int
    effective_mode: int
    scene_id: int
    map_name: str
    rule_type: int
    rule_value: int
    limit_number: int
    ok: bool
    issues: tuple[str, ...] = ()
    error_codes: tuple[int, ...] = ()
    snapshot: dict[str, Any] = field(default_factory=dict)


class OfficialRoomRules:
    """Authoritative read-only rule index built from official gamedata JSON files."""

    def __init__(
        self,
        channel_rule: dict[str, Any],
        channel_map_sort: dict[str, Any],
        channel_room_member: dict[str, Any],
        channel_room_rule: dict[str, Any],
        map_names: dict[int, str] | None = None,
    ) -> None:
        self.channel_rule = channel_rule
        self.channel_map_sort = channel_map_sort
        self.channel_room_member = channel_room_member
        self.channel_room_rule = channel_room_rule
        self.map_names: dict[int, str] = dict(map_names or {})

        # Pre-indexed lookup tables for fast read-only queries.
        self._channel_modes: dict[int, set[int]] = {}
        for entry in channel_rule.values():
            if not isinstance(entry, dict):
                continue
            ct = int(entry.get("id") or 0)
            self._channel_modes[ct] = set(_split_ints(entry.get("mode")))

        # mode -> channelType -> set[sceneId], and mode -> union of all sceneIds
        self._mode_channel_maps: dict[int, dict[int, set[int]]] = {}
        self._mode_all_maps: dict[int, set[int]] = {}
        self._map_all_modes: dict[int, set[int]] = {}
        for entry in channel_map_sort.values():
            if not isinstance(entry, dict):
                continue
            modes = _split_ints(entry.get("type"))
            for data in entry.get("datas") or []:
                maps = _split_ints(data.get("map"))
                cts = _split_ints(data.get("channelType"))
                for mode in modes:
                    ch_dict = self._mode_channel_maps.setdefault(mode, {})
                    mode_union = self._mode_all_maps.setdefault(mode, set())
                    mode_union.update(maps)
                    for ct in cts:
                        ch_dict.setdefault(ct, set()).update(maps)
                    for mid in maps:
                        self._map_all_modes.setdefault(mid, set()).add(mode)

        # mode -> channelType -> set[limitNumber]
        self._mode_channel_members: dict[int, dict[int, set[int]]] = {}
        for entry in channel_room_member.values():
            if not isinstance(entry, dict):
                continue
            modes = _split_ints(entry.get("type"))
            for data in entry.get("datas") or []:
                members = _split_ints(data.get("member"))
                cts = _split_ints(data.get("channelType"))
                for mode in modes:
                    ch_dict = self._mode_channel_members.setdefault(mode, {})
                    for ct in cts:
                        ch_dict.setdefault(ct, set()).update(members)

        # mode -> channelType -> ruleType -> set[ruleValue]
        self._mode_channel_rules: dict[int, dict[int, dict[int, set[int]]]] = {}
        for entry in channel_room_rule.values():
            if not isinstance(entry, dict):
                continue
            modes = _split_ints(entry.get("type"))
            for data in entry.get("datas") or []:
                rt = int(data.get("ruleType") or 0)
                cts = _split_ints(data.get("channelType"))
                vals = {
                    int(r.get("number"))
                    for r in (data.get("rules") or {}).values()
                    if isinstance(r, dict) and str(r.get("number", "")).lstrip("-").isdigit()
                }
                for mode in modes:
                    ch_dict = self._mode_channel_rules.setdefault(mode, {})
                    for ct in cts:
                        ch_dict.setdefault(ct, {}).setdefault(rt, set()).update(vals)

    @classmethod
    def from_dirs(
        cls,
        gamedata_dir: Path = DEFAULT_GAMEDATA_DIR,
        config_dir: Path | None = DEFAULT_CONFIG_DIR,
    ) -> "OfficialRoomRules":
        def _load(name: str) -> dict[str, Any]:
            with open(gamedata_dir / name, encoding="utf-8") as f:
                return json.load(f)

        map_names: dict[int, str] = {}
        if config_dir and config_dir.exists():
            map_xmls = sorted(config_dir.glob("map_*.xml"))
            if map_xmls:
                root = ET.parse(map_xmls[0]).getroot()
                for child in root.findall("child"):
                    raw_id = (child.findtext("id") or "").strip()
                    if raw_id.isdigit():
                        map_names[int(raw_id)] = (child.findtext("name") or "").strip()

        return cls(
            channel_rule=_load("channelRule.json"),
            channel_map_sort=_load("channel_map_sort.json"),
            channel_room_member=_load("channel_roomMember.json"),
            channel_room_rule=_load("channel_roomRule.json"),
            map_names=map_names,
        )

    def map_name(self, scene_id: int) -> str:
        return self.map_names.get(scene_id, "")

    def allowed_modes_for_channel(self, channel_type: int) -> set[int]:
        return set(self._channel_modes.get(channel_type, set()))

    def allowed_maps(self, mode: int, channel_type: int | None = None) -> set[int]:
        if channel_type is not None:
            by_ch = self._mode_channel_maps.get(mode, {})
            if channel_type in by_ch:
                return set(by_ch[channel_type])
            return set()
        return set(self._mode_all_maps.get(mode, set()))

    def modes_for_map(self, scene_id: int) -> set[int]:
        return set(self._map_all_modes.get(scene_id, set()))

    def allowed_members(self, mode: int, channel_type: int | None = None) -> set[int]:
        by_ch = self._mode_channel_members.get(mode, {})
        if channel_type is not None:
            return set(by_ch.get(channel_type, set()))
        out: set[int] = set()
        for vals in by_ch.values():
            out.update(vals)
        return out

    def allowed_rules(self, mode: int, channel_type: int | None = None) -> dict[int, set[int]]:
        by_ch = self._mode_channel_rules.get(mode, {})
        if channel_type is not None:
            return {rt: set(vals) for rt, vals in by_ch.get(channel_type, {}).items()}
        out: dict[int, set[int]] = {}
        for rules_by_rt in by_ch.values():
            for rt, vals in rules_by_rt.items():
                out.setdefault(rt, set()).update(vals)
        return out

    def is_map_allowed(
        self,
        race_type: int,
        scene_id: int,
        sub_race_type: int = 0,
        channel_type: int | None = None,
    ) -> bool:
        eff = _effective_mode(race_type, sub_race_type)
        if scene_id in self.allowed_maps(eff, channel_type):
            return True
        if sub_race_type > 0 and scene_id in self.allowed_maps(race_type, channel_type):
            return True
        return False

    def validate_room_entry(
        self,
        room: dict[str, Any],
        channel_type: int | None = None,
        *,
        check_name: bool = False,
    ) -> RoomAuditResult:
        """Validate a room dict (from roomList or createRoom) without mutating anything."""
        room_id = int(room.get("roomId") or 0)
        channel_id = int(room.get("channelId") or 0)
        race_type = int(room.get("raceType") or 0)
        sub_race_type = int(room.get("subRaceType") or 0)
        eff_mode = _effective_mode(race_type, sub_race_type)
        scene_id = int(room.get("sceneId") or 0)
        rule_type = int(room.get("ruleType") or 0)
        rule_value = int(room.get("ruleValue") or 0)
        limit_number = int(room.get("limitNumber") or 0)
        room_name = str(room.get("roomName") or "")

        issues: list[str] = []
        codes: list[int] = []

        if check_name:
            if not room_name.strip():
                issues.append("roomName is empty")
                codes.append(2001)
            elif len(room_name) > ROOM_NAME_MAX_CHARS:
                issues.append(f"roomName length {len(room_name)} > {ROOM_NAME_MAX_CHARS}")
                codes.append(2002)

        if channel_type is not None:
            allowed_modes = self.allowed_modes_for_channel(channel_type)
            if allowed_modes and eff_mode not in allowed_modes and race_type not in allowed_modes:
                issues.append(f"mode {eff_mode} (race={race_type}) not allowed in channelType={channel_type}")
                codes.append(2005)

        if not self.is_map_allowed(race_type, scene_id, sub_race_type, channel_type):
            issues.append(
                f"sceneId={scene_id} not in channel_map_sort for mode={eff_mode}"
                + (f" channelType={channel_type}" if channel_type is not None else "")
            )
            codes.append(2007)

        members = self.allowed_members(eff_mode, channel_type) or self.allowed_members(race_type, channel_type)
        if members and limit_number not in members:
            issues.append(f"limitNumber={limit_number} not in {sorted(members)}")
            codes.append(2004)

        rules = self.allowed_rules(eff_mode, channel_type) or self.allowed_rules(race_type, channel_type)
        if rules:
            if rule_type not in rules:
                issues.append(f"ruleType={rule_type} not in {sorted(rules)}")
                codes.append(2008)
            elif rules[rule_type] and rule_value not in rules[rule_type]:
                issues.append(f"ruleValue={rule_value} not in {sorted(rules[rule_type])} for ruleType={rule_type}")
                codes.append(2009)

        snapshot = {k: room.get(k) for k in ROOM_LIST_AUDIT_FIELDS if k in room}
        return RoomAuditResult(
            room_id=room_id,
            channel_id=channel_id,
            channel_type=channel_type,
            race_type=race_type,
            sub_race_type=sub_race_type,
            effective_mode=eff_mode,
            scene_id=scene_id,
            map_name=self.map_name(scene_id),
            rule_type=rule_type,
            rule_value=rule_value,
            limit_number=limit_number,
            ok=not issues,
            issues=tuple(issues),
            error_codes=tuple(codes),
            snapshot=snapshot,
        )


def audit_room_list(
    rooms: list[dict[str, Any]],
    rules: OfficialRoomRules,
    channel_types: dict[int, int] | None = None,
) -> dict[str, Any]:
    """Read-only batch audit over a list of room dicts (e.g. from list_channel_rooms)."""
    results: list[RoomAuditResult] = []
    for row in rooms:
        if not isinstance(row, dict):
            continue
        cid = int(row.get("channelId") or 0)
        ct = (channel_types or {}).get(cid)
        results.append(rules.validate_room_entry(row, channel_type=ct))

    mismatches = [r for r in results if not r.ok]
    return {
        "total": len(results),
        "valid": len(results) - len(mismatches),
        "mismatch_count": len(mismatches),
        "results": results,
        "mismatches": mismatches,
    }
