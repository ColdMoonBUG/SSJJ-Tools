r"""战斗端武器/皮肤**模型包**索引（实时）。

大厅 CDN 缓存里每个模型包都叫 ``<代码>_<md5>``：::

    Windows/weapon/oath_sniper_7cd3d458ae78437bb88a85bef7925c1d
    Windows/weapon/skin_shotgun_paila_summer_94697dacc36e511...

这就是「建模」层的权威清单：有文件 = 客户端已下载该武器/皮肤的模型。
本模块扫这些目录，生成 ``data/weapon_models.json``，并给皮肤表补 ``model_bundle``。

用法::

    python -m protocol_client.weapon_models stats
    python -m protocol_client.weapon_models find 誓言
    python -m protocol_client.weapon_models coverage
    python -m protocol_client.weapon_models sync
"""
from __future__ import annotations

import argparse
import json
import pathlib
import re
import sys
from typing import Any, Iterable

_REPO = pathlib.Path(__file__).resolve().parents[2]
_NAME_RE = re.compile(r"^(?P<code>[a-z0-9_]+?)_(?P<md5>[0-9a-f]{32})$")


def _data_dir() -> pathlib.Path:
    try:
        from core import paths as core_paths  # 新的统一路径入口

        return core_paths.data_dir()
    except Exception:
        pass
    try:
        import boot

        return pathlib.Path(str(boot.data_dir()))
    except Exception:
        return _REPO / "ssjj-tool" / "data"


def _model_roots() -> list[pathlib.Path]:
    """模型包目录：大厅 CDN 缓存的 Windows/weapon（含测试服等额外源）。"""
    roots: list[pathlib.Path] = []
    try:
        from core.paths import weapon_model_dir

        roots.append(weapon_model_dir())
    except Exception:
        pass
    try:
        import boot

        roots.append(pathlib.Path(str(boot.data_dir())) / "lobby_res_cache" / "Windows" / "weapon")
    except Exception:
        pass
    roots.append(_REPO / "ssjj-tool" / "_local" / "lobby_res_cache" / "Windows" / "weapon")
    try:
        from .skin_source import configured_roots

        for _name, base in configured_roots():
            roots.append(base / "Windows" / "weapon")
    except Exception:
        pass
    seen, out = set(), []
    for path in roots:
        if path.is_dir() and str(path) not in seen:
            seen.add(str(path))
            out.append(path)
    return out


def parse_bundle_name(name: str) -> tuple[str, str] | None:
    m = _NAME_RE.match(name)
    if not m:
        return None
    return m.group("code"), m.group("md5")


def scan(roots: Iterable[pathlib.Path] | None = None) -> dict[str, dict[str, Any]]:
    """返回 {代码: {bundle, md5, size, path, is_skin}}。"""
    out: dict[str, dict[str, Any]] = {}
    for root in (roots if roots is not None else _model_roots()):
        for path in root.rglob("*"):
            if not path.is_file():
                continue
            parsed = parse_bundle_name(path.name)
            if not parsed:
                continue
            code, md5 = parsed
            out[code] = {
                "code": code,
                "bundle": path.name,
                "md5": md5,
                "size": path.stat().st_size,
                "path": str(path),
                "is_skin": code.startswith("skin_"),
            }
    return out


def sync(models: dict[str, dict[str, Any]] | None = None) -> dict[str, Any]:
    """写 data/weapon_models.json，并把 model_bundle 合进 skin_models.json。"""
    models = models if models is not None else scan()
    data_dir = _data_dir()
    data_dir.mkdir(parents=True, exist_ok=True)
    out_path = data_dir / "weapon_models.json"
    payload = {
        "count": len(models),
        "skins": sum(1 for v in models.values() if v["is_skin"]),
        "models": models,
    }
    out_path.write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")

    skin_models_path = data_dir / "skin_models.json"
    merged = 0
    existing: dict[str, Any] = {}
    if skin_models_path.is_file():
        try:
            existing = json.loads(skin_models_path.read_text(encoding="utf-8-sig"))
        except json.JSONDecodeError:
            existing = {}
    table = existing.get("models") if isinstance(existing, dict) else None
    if not isinstance(table, dict):
        table = {}
    variant_codes: set[str] = set()
    try:
        from .skin_source import load_catalog_json

        cat = load_catalog_json()
        variant_codes = {str((s.get("weapons") or [""])[0]) for s in cat.get("skins") or []
                         if s.get("weapons")}
    except Exception:
        pass
    for code, info in models.items():
        # 既合并 skin_ 前缀，也合并"皮肤的所属变体武器"代码（如 break_star_machinegun_legend2）
        if not (info["is_skin"] or code in variant_codes):
            continue
        slot = table.setdefault(code, {"bundle": info["bundle"], "where": "model_cache"})
        slot["model_bundle"] = info["bundle"]
        slot["model_size"] = info["size"]
        slot["cached"] = True
        merged += 1
    existing["models"] = table
    skin_models_path.write_text(json.dumps(existing, ensure_ascii=False, indent=1),
                                encoding="utf-8")
    return {"weapon_models": str(out_path), "count": len(models),
            "skins": payload["skins"], "merged_into_skin_models": merged}


def load() -> dict[str, dict[str, Any]]:
    path = _data_dir() / "weapon_models.json"
    if not path.is_file():
        return {}
    try:
        return json.loads(path.read_text(encoding="utf-8-sig")).get("models") or {}
    except (OSError, json.JSONDecodeError):
        return {}


def for_weapon(code: str) -> dict[str, dict[str, Any]]:
    """某武器（含其皮肤变体）的模型包：``code`` 本身 + ``skin_<code>_*``。"""
    models = load() or scan()
    out = {}
    for key, info in models.items():
        if key == code or key.startswith("skin_%s_" % code):
            out[key] = info
    return out


def _catalog_codes(keyword: str) -> list[str]:
    try:
        from .skin_source import load_catalog_json

        cat = load_catalog_json()
    except Exception:
        return []
    codes = []
    for w in cat.get("weapons") or []:
        name = str(w.get("name") or "")
        code = str(w.get("code") or "")
        if code and (keyword == code or keyword in name):
            codes.append(code)
    for s in cat.get("skins") or []:
        name = str(s.get("name") or "")
        code = str(s.get("code") or "")
        if code and keyword in name and keyword:
            codes.extend(str(x) for x in (s.get("weapons") or []))
    return list(dict.fromkeys(codes))


def main(argv: list[str] | None = None) -> int:
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="backslashreplace")
    except Exception:
        pass
    parser = argparse.ArgumentParser(prog="weapon_models", description="模型包索引")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("stats")
    p_find = sub.add_parser("find")
    p_find.add_argument("keyword")
    sub.add_parser("coverage")
    sub.add_parser("sync")
    args = parser.parse_args(argv)

    if args.command == "stats":
        models = scan()
        skins = [k for k, v in models.items() if v["is_skin"]]
        weapons = [k for k, v in models.items() if not v["is_skin"]]
        print("模型包 %d 个（skin_ 前缀 %d / 其它 %d）" % (len(models), len(skins), len(weapons)))
        for root in _model_roots():
            print("  目录:", root)
        return 0

    if args.command == "find":
        models = load() or scan()
        hits: dict[str, dict] = {}
        for code in _catalog_codes(args.keyword):
            hits.update(for_weapon(code))
        if not hits:
            hits = {k: v for k, v in models.items() if args.keyword in k}
        print("命中 %d 个：" % len(hits))
        for code, info in sorted(hits.items()):
            print("   %-52s %8.1f MB  %s" % (code, info["size"] / 1048576, info["bundle"]))
        return 0

    if args.command == "coverage":
        models = scan()
        have = set(models)
        try:
            from .skin_source import load_catalog_json

            cat = load_catalog_json()
        except Exception:
            cat = {"weapons": [], "skins": []}
        weapons = [str(w.get("code")) for w in cat.get("weapons") or [] if w.get("code")]
        variants = {str((s.get("weapons") or [""])[0]) for s in cat.get("skins") or [] if s.get("weapons")}
        w_hit = [c for c in weapons if c in have]
        v_hit = [c for c in variants if c in have]
        unknown = [c for c in have if c not in weapons and c not in variants]
        print("catalog 武器 %d：本地有模型 %d" % (len(weapons), len(w_hit)))
        print("catalog 皮肤所属变体 %d：本地有模型 %d" % (len(variants), len(v_hit)))
        print("模型里 catalog 未收录的代码 %d 个（新武器/新皮肤模型）" % len(unknown))
        for code in sorted(unknown)[:20]:
            print("   ", code)
        return 0

    if args.command == "sync":
        print(json.dumps(sync(), ensure_ascii=False, indent=1))
        return 0

    return 2


if __name__ == "__main__":
    raise SystemExit(main())
