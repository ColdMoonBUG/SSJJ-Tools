"""Build the portable weapon-id to bag-slot map from official lobby and battle tables.

Example: python -m protocol_client.generate_weapon_slots D:/code/sjsf
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path


SLOT_BY_BATTLE_TYPE = {
    "0": "副武器", "1": "主武器", "2": "近战武器", "3": "投掷武器",
    "5": "主武器", "6": "主武器", "10": "主武器", "12": "主武器",
    "14": "战术武器",
}


def build_map(source_root: Path) -> dict[str, str]:
    lobby = json.loads((source_root / "_work/all_weapons.json").read_text(encoding="utf-8"))
    battle = json.loads((source_root / "SSJJ-Server/Data/Tables/Weapon.json").read_text(encoding="utf-8"))
    battle_by_name = {row["Name"]: row for row in battle["rows"]}
    slots: dict[str, str] = {}
    for item in lobby:
        row = battle_by_name.get(item.get("codeName"))
        label = SLOT_BY_BATTLE_TYPE.get(str(row.get("WeaponType"))) if row else None
        if not label:
            continue
        item_id = str(item["id"])
        if item_id in slots and slots[item_id] != label:
            raise ValueError(f"conflicting weapon slot for id {item_id}")
        slots[item_id] = label
    return dict(sorted(slots.items(), key=lambda pair: int(pair[0])))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source_root", type=Path, help="directory containing _work and SSJJ-Server")
    parser.add_argument("--output", type=Path, default=Path(__file__).with_name("weapon_slots.json"))
    args = parser.parse_args()
    slots = build_map(args.source_root)
    args.output.write_text(json.dumps(slots, ensure_ascii=False, separators=(",", ":")) + "\n", encoding="utf-8")
    print(f"Wrote {len(slots)} weapon slots to {args.output}")


if __name__ == "__main__":
    main()
