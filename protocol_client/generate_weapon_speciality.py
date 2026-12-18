"""Export the official lobby weaponType values used by its storage quality filter.

Example: python -m protocol_client.generate_weapon_speciality D:/code/sjsf
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path


def build_map(source_root: Path) -> dict[str, int]:
    rows = json.loads((source_root / "_work/all_weapons.json").read_text(encoding="utf-8"))
    values: dict[str, int] = {}
    for row in rows:
        item_id = int(row.get("id") or 0)
        if item_id <= 0:
            continue
        speciality = int(row.get("weaponType") or 0)
        key = str(item_id)
        if key in values and values[key] != speciality:
            raise ValueError(f"conflicting weaponType for id {key}")
        values[key] = speciality
    return dict(sorted(values.items(), key=lambda pair: int(pair[0])))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source_root", type=Path)
    parser.add_argument("--output", type=Path,
                        default=Path(__file__).with_name("weapon_speciality.json"))
    args = parser.parse_args()
    values = build_map(args.source_root)
    args.output.write_text(json.dumps(values, separators=(",", ":")) + "\n", encoding="utf-8")
    print(f"Wrote {len(values)} weapon quality values to {args.output}")


if __name__ == "__main__":
    main()
