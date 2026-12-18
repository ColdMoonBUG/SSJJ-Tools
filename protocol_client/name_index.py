r"""统一名称索引：一次搜遍武器/皮肤/道具/称号/皮肤箱。

工具箱原来的搜索只看 ``weapon_catalog.json`` 的 skins，所以「圣裁」这种**称号道具**
（`shop_item_personalise.json` 的 type=2）永远搜不到，看上去像丢了。

用法::

    python -m protocol_client.name_index 圣裁
    python -m protocol_client.name_index 破鸿 --limit 40
    python -m protocol_client.name_index 圣裁 --json out.json

来源（按可用性自动跳过）：
  * ssjj-tool/weapon_catalog.json            武器 + 皮肤
  * D:\\code\\sjsf\\...\\shop_weapon.json       官方武器表
  * ...\\shop_skin.json                        官方皮肤表
  * ...\\shop_skin_box.json                    皮肤箱
  * ...\\shop_item.json                        道具（含称号道具）
  * ...\\shop_item_personalise.json            称号（personalise，type=2）
"""

from __future__ import annotations

import argparse
import json
import pathlib
import sys
from typing import Any

_REPO = pathlib.Path(__file__).resolve().parents[2]
_SJSF_GD = pathlib.Path(r"D:\code\sjsf\_work\reverse\official\gamedata")


def _catalog_path() -> pathlib.Path:
    frozen = getattr(sys, "_MEIPASS", None)
    if frozen:
        cand = pathlib.Path(frozen) / "weapon_catalog.json"
        if cand.is_file():
            return cand
    return _REPO / "ssjj-tool" / "weapon_catalog.json"


def _alias_dir() -> pathlib.Path:
    """打包版把补录/自定义表放在数据目录旁边。"""
    try:
        import boot

        return pathlib.Path(str(boot.data_dir()))
    except Exception:
        return _REPO / "ssjj-tool" / "data"


_CATALOG = _catalog_path()

KIND_LABEL = {
    "weapon": "武器",
    "skin": "皮肤",
    "skin_box": "皮肤箱",
    "item": "道具",
    "title": "称号",
    "personalise": "个性化",
}


def _load(path: pathlib.Path) -> Any:
    if not path.is_file():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError):
        return None


def build() -> list[dict[str, Any]]:
    """把所有表拉平成统一条目。"""
    out: list[dict[str, Any]] = []

    cat = _load(_CATALOG) or {}
    for w in cat.get("weapons") or []:
        out.append({"name": w.get("name") or "", "kind": "weapon", "id": w.get("id"),
                    "code": w.get("code"), "extra": w.get("cat") or ""})
    for s in cat.get("skins") or []:
        out.append({"name": s.get("name") or "", "kind": "skin", "id": s.get("id"),
                    "code": s.get("code"), "extra": ",".join(s.get("weapons") or [])})

    for fname, kind in (("shop_item.json", "item"),
                        ("shop_item_personalise.json", "personalise"),
                        ("shop_skin_box.json", "skin_box")):
        data = _load(_SJSF_GD / fname)
        if isinstance(data, dict):
            for key, v in data.items():
                if not isinstance(v, dict):
                    continue
                out.append({"name": v.get("name") or "", "kind": kind,
                            "id": v.get("id") or key, "code": v.get("codeName"),
                            "extra": v.get("comment") or ""})
    return [x for x in out if x.get("name")]


def search(keyword: str, limit: int = 60) -> list[dict[str, Any]]:
    kw = keyword.strip().lower()
    if not kw:
        return []
    hits = []
    for entry in build():
        blob = " ".join(str(entry.get(k) or "") for k in ("name", "id", "code", "extra")).lower()
        if kw in blob:
            hits.append(entry)
    # 名字完全匹配优先，其次是名字包含，最后是注释/代码命中
    hits.sort(key=lambda e: (0 if str(e.get("name")).lower() == kw else
                             1 if kw in str(e.get("name")).lower() else 2,
                             KIND_LABEL.get(e.get("kind"), e.get("kind") or "")))
    return hits[:limit]


def summarize(hits: list[dict[str, Any]]) -> str:
    if not hits:
        return "没有命中"
    lines = ["命中 %d 条：" % len(hits)]
    for h in hits:
        lines.append("  [%s] %s  id=%s  code=%s  %s"
                     % (KIND_LABEL.get(h.get("kind"), h.get("kind")), h.get("name"),
                        h.get("id"), h.get("code") or "-", h.get("extra") or ""))
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="backslashreplace")
    except Exception:
        pass
    parser = argparse.ArgumentParser(prog="name_index", description="统一名称索引")
    parser.add_argument("keyword")
    parser.add_argument("--limit", type=int, default=60)
    parser.add_argument("--json", default="")
    args = parser.parse_args(argv)
    hits = search(args.keyword, args.limit)
    print(summarize(hits))
    if args.json:
        pathlib.Path(args.json).write_text(
            json.dumps(hits, ensure_ascii=False, indent=1), encoding="utf-8")
        print("-> %s" % args.json)
    return 0 if hits else 1


if __name__ == "__main__":
    raise SystemExit(main())
