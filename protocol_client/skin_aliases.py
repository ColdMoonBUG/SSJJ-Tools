r"""皮肤/道具的「补录层」：把静态表里没有、但游戏里真实存在的东西收进来。

工具箱的皮肤下拉来自 ``weapon_catalog.json``（475 条，来自官方 shop 表快照）。
新上架的皮肤在快照里不存在 → 搜索、替换映射全都找不到。

本模块提供三层补录，全部写在 ``ssjj-tool/data/skin_aliases.json``（可手改、可被
``mp_bridge`` 自动追加）：

    {
      "skins": [
        {"code": "skin_hammer_machinegun_shengcai", "name": "圣裁", "id": null,
         "weapons": ["hammer_machinegun", "hammer_machinegun1", "hammer_machinegun2"],
         "desc": "补录：来自存储快照", "source": "storage", "verified": false}
      ],
      "tid_names": {"300000": "未知皮肤"}
    }

``merge_into_catalog()`` 把它并进 catalog：code/id 已存在就跳过，避免覆盖官方条目。
"""

from __future__ import annotations

import json
import pathlib
import sys
from typing import Any

_REPO = pathlib.Path(__file__).resolve().parents[2]


def _default_alias_path() -> pathlib.Path:
    """补录文件落点：源码运行用仓库 data/，打包版落到工具箱数据目录。"""
    repo_path = _REPO / "ssjj-tool" / "data" / "skin_aliases.json"
    if not getattr(sys, "frozen", False) and repo_path.parent.is_dir():
        return repo_path
    try:
        import boot  # 工具箱启动器（按 exe 位置解析 data_root）

        return pathlib.Path(str(boot.data_dir())) / "skin_aliases.json"
    except Exception:
        return repo_path


_ALIAS = _default_alias_path()

SCHEMA = {"skins": [], "tid_names": {}}


def path() -> pathlib.Path:
    return _ALIAS


def load() -> dict[str, Any]:
    if not _ALIAS.is_file():
        return {"skins": [], "tid_names": {}}
    try:
        data = json.loads(_ALIAS.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError) as exc:
        print("[skin_aliases] 读取失败: %s" % exc, file=sys.stderr)
        return {"skins": [], "tid_names": {}}
    if not isinstance(data, dict):
        return {"skins": [], "tid_names": {}}
    data.setdefault("skins", [])
    data.setdefault("tid_names", {})
    if not isinstance(data["skins"], list):
        data["skins"] = []
    if not isinstance(data["tid_names"], dict):
        data["tid_names"] = {}
    return data


def save(data: dict[str, Any]) -> None:
    _ALIAS.parent.mkdir(parents=True, exist_ok=True)
    _ALIAS.write_text(json.dumps(data, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")


def add_skin(name: str, weapons: list[str], code: str = "", skin_id: int | str | None = None,
             desc: str = "", source: str = "manual", verified: bool = False) -> bool:
    """补一条皮肤。已存在（同 code 或同 name+武器）则返回 False。"""
    if not name or not weapons:
        return False
    data = load()
    for item in data["skins"]:
        if code and item.get("code") == code:
            return False
        same_name = item.get("name") == name
        same_weapon = set(item.get("weapons") or []) & set(weapons)
        if same_name and same_weapon:
            return False
    data["skins"].append({
        "code": code or ("alias_" + "_".join(sorted(weapons))[:40] + "_" + name),
        "name": name,
        "id": skin_id,
        "weapons": list(weapons),
        "desc": desc,
        "source": source,
        "verified": bool(verified),
    })
    save(data)
    return True


def add_tid_name(tid: int | str, name: str) -> bool:
    """按 tid 补名字（库存里 name 为空时用）。"""
    tid = str(tid)
    if not tid or not name:
        return False
    data = load()
    if data["tid_names"].get(tid) == name:
        return False
    data["tid_names"][tid] = name
    save(data)
    return True


def name_for_tid(tid: int | str, fallback: str = "") -> str:
    return load()["tid_names"].get(str(tid), fallback)


def merge_into_catalog(catalog: dict[str, Any] | None) -> dict[str, Any]:
    """把补录条目并进 catalog（不修改入参）。"""
    if not isinstance(catalog, dict):
        return {"weapons": [], "skins": []}
    cat = {"weapons": list(catalog.get("weapons") or []),
           "skins": list(catalog.get("skins") or [])}
    data = load()
    codes = {str(s.get("code")) for s in cat["skins"]}
    ids = {str(s.get("id")) for s in cat["skins"] if s.get("id") is not None}
    known_weapons = {w.get("code") for w in cat["weapons"]}
    added = 0
    for item in data["skins"]:
        code = str(item.get("code") or "")
        sid = item.get("id")
        if code and code in codes:
            continue
        if sid is not None and str(sid) in ids:
            continue
        weapons = [w for w in (item.get("weapons") or []) if w in known_weapons or not known_weapons]
        entry = {
            "code": code,
            "name": item.get("name") or "",
            "id": sid,
            "weapons": weapons or list(item.get("weapons") or []),
            "desc": item.get("desc") or "",
            "alias": True,
        }
        entry["search"] = " ".join(str(entry.get(k) or "") for k in ("name", "code", "desc"))
        cat["skins"].append(entry)
        codes.add(code)
        if sid is not None:
            ids.add(str(sid))
        added += 1
    cat["alias_added"] = added
    return cat


def skins_for_weapon(catalog: dict[str, Any], code: str) -> list[dict[str, Any]]:
    """某把武器（含别名条目）名下的皮肤。"""
    return [s for s in (catalog.get("skins") or [])
            if code in (s.get("weapons") or [])]
