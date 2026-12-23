r"""皮肤数据来源审计 + 实时清单补齐。

回答「工具箱现在到底从哪拉皮肤」并顺手把漏掉的补上。

三条来源（优先级从高到低）：
  1. **实时资源清单**：本地 CDN 缓存里的 ``resources/sign_*.xml``（大厅每次登录从
     cdn.4399ssjj.com 下载的资源 manifest）。里面每个资源都有
     ``<bundle name="ui/.../skin_<weapon>_<variant>_170026_p1.atf">``，
     所以能枚举**当前线上真实存在**的皮肤，跟静态表无关。
  2. ``weapon_catalog.json``（打包内置，来自 2026-11-21 官方 gamedata 快照）。
  3. ``D:\code\sjsf\...\shop_skin.json``（开发机上的同源快照）。

用法::

    python -m protocol_client.skin_source report
    python -m protocol_client.skin_source diff 誓言
    python -m protocol_client.skin_source sync          # 把清单里缺的写进 data/skin_catalog_live.json
"""

from __future__ import annotations

import argparse
import json
import os
import pathlib
import re
import sys
from typing import Any, Iterable

_REPO = pathlib.Path(__file__).resolve().parents[2]
_SKIN_TOKEN_RE = re.compile(r"skin_[a-z0-9_]+?(?=_\d+_p\d+\.|[.\"'&\s])", re.I)
_TAIL_RE = re.compile(r"(?:_\d+_p\d+|_p\d+)$")


def configured_roots() -> list[tuple[str, pathlib.Path]]:
    """用户/环境配置的额外数据源（例如**测试服**客户端缓存）。

    优先级：``SSJJ_SKIN_ROOTS`` 环境变量（分号分隔）> ``data/skin_sources.json``。
    文件格式：
        {"roots": [{"name": "测试服", "path": "D:\\\\SSJJ-Test\\\\lobby_res_cache"}]}
    """
    out: list[tuple[str, pathlib.Path]] = []
    env = os.environ.get("SSJJ_SKIN_ROOTS")
    if env:
        for idx, raw in enumerate(env.split(";")):
            raw = raw.strip()
            if raw and pathlib.Path(raw).is_dir():
                out.append(("env%d" % idx, pathlib.Path(raw)))
    cfg = _data_dir() / "skin_sources.json"
    if cfg.is_file():
        try:
            data = json.loads(cfg.read_text(encoding="utf-8-sig"))
            for item in data.get("roots") or []:
                path = pathlib.Path(str(item.get("path") or ""))
                if path.is_dir():
                    out.append((str(item.get("name") or path.name), path))
        except (OSError, json.JSONDecodeError):
            pass
    return out


def _cache_roots() -> list[pathlib.Path]:
    """所有本地 CDN 缓存目录（含测试服等额外源）。"""
    roots: list[pathlib.Path] = []
    try:
        import boot

        roots.append(pathlib.Path(str(boot.data_dir())) / "lobby_res_cache")
    except Exception:
        pass
    roots.append(_REPO / "ssjj-tool" / "_local" / "lobby_res_cache")
    roots.append(_REPO / "ssjj-tool" / "lobby_res_cache")
    for _name, extra in configured_roots():
        roots.append(extra)
    seen, out = set(), []
    for r in roots:
        if r.is_dir() and str(r) not in seen:
            seen.add(str(r))
            out.append(r)
    return out


def root_label(root: pathlib.Path) -> str:
    """缓存目录 → 数据源名字（正式服 / 测试服 / 自定义）。"""
    for name, path in configured_roots():
        if path == root:
            return name
    return "正式服" if "SSJJ-4399" in str(root) or "lobby_res_cache" in root.name else str(root)


def _catalog_path() -> pathlib.Path:
    try:
        from core import paths as core_paths

        p = core_paths.weapon_catalog_path()
        if p.is_file():
            return p
    except Exception:
        pass
    frozen = getattr(sys, "_MEIPASS", None)
    if frozen:
        cand = pathlib.Path(frozen) / "weapon_catalog.json"
        if cand.is_file():
            return cand
    return _REPO / "ssjj-tool" / "weapon_catalog.json"


def _live_path() -> pathlib.Path:
    try:
        import boot

        return pathlib.Path(str(boot.data_dir())) / "skin_catalog_live.json"
    except Exception:
        return _REPO / "ssjj-tool" / "data" / "skin_catalog_live.json"


def load_catalog_json(path: pathlib.Path | None = None) -> dict[str, Any]:
    path = path or _catalog_path()
    try:
        return json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError):
        return {"weapons": [], "skins": []}


def manifest_skins(roots: Iterable[pathlib.Path] | None = None,
                   catalog: dict[str, Any] | None = None) -> dict[str, dict[str, Any]]:
    """扫资源清单，返回 {skin_code: {weapon, variant, sample}}（不含中文名）。

    资源名形如 ``ui/GameGUIRes/.../skin_hammer_machinegun_baozou_170026_p1.atf``；
    武器代码本身带下划线（``hammer_machinegun``），所以用 catalog 里的武器代码做
    最长前缀匹配来切分，切不出来就整段当 variant。
    """
    catalog = catalog if catalog is not None else load_catalog_json()
    weapon_codes = sorted({str(w.get("code") or "") for w in (catalog.get("weapons") or [])
                           if w.get("code")}, key=len, reverse=True)
    found: dict[str, dict[str, Any]] = {}
    for root in (roots if roots is not None else _cache_roots()):
        for path in list(root.glob("resources/sign_*.xml")) + list(root.glob("**/sign_*.xml")):
            try:
                text = path.read_text(encoding="utf-8", errors="ignore")
            except OSError:
                continue
            for match in _SKIN_TOKEN_RE.finditer(text):
                code = match.group(0)
                body = code[5:]  # 去掉 "skin_"
                weapon, variant = "", body
                for wc in weapon_codes:
                    if body == wc or body.startswith(wc + "_"):
                        weapon, variant = wc, body[len(wc) + 1:] if body != wc else ""
                        break
                variant = _TAIL_RE.sub("", variant or "")
                if variant.endswith("_zip"):
                    variant = variant[:-4]
                if not variant or not weapon:
                    continue
                # 只收能对上 catalog 武器代码的皮肤，避免把资源包名当皮肤
                normalized = "skin_%s_%s" % (weapon, variant)
                found.setdefault(normalized.lower(), {
                    "code": normalized.lower(),
                    "weapon": weapon,
                    "variant": variant,
                    "sample": match.group(0),
                    "source": str(path),
                })
    return found


def catalog_skin_index(catalog: dict[str, Any]) -> dict[str, dict[str, Any]]:
    out = {}
    for skin in catalog.get("skins") or []:
        code = str(skin.get("code") or "")
        if code:
            out[code.lower()] = skin
    return out


def diff_missing(manifest: dict[str, dict[str, Any]], catalog: dict[str, Any]) -> dict[str, dict]:
    """清单里有、catalog 里没有的皮肤。

    过滤两类噪声：
      * 同一皮肤的**子资源**（``..._p1`` / ``..._ct`` / ``..._t`` / ``..._zip`` / ``..._default``）
      * 某个已存在皮肤代码的**更长前缀变体**（``skin_awm_legend_dragon`` 存在时，
        ``skin_awm_legend_dragon_ct`` 只是它的一个部件）
    """
    have = catalog_skin_index(catalog)
    known = {code.lower() for code in have} | {code.lower() for code in manifest}
    piece = re.compile(r"(?:_p\d+|_ct|_t|_zip|_default|_lobbyweaponskin|_P1)$", re.I)

    out: dict[str, dict] = {}
    for code, info in manifest.items():
        low = code.lower()
        if low in have:
            continue
        variant = str(info.get("variant") or "")
        if piece.search(code) or piece.search(variant):
            continue
        # 若存在更短的已收录代码作为前缀，视作部件
        if any(low.startswith(other + "_") for other in known if other != low):
            continue
        out[code] = info
    return out


def build_live_entries(missing: dict[str, dict[str, Any]], catalog: dict[str, Any]) -> list[dict]:
    """把缺失皮肤转成 catalog 条目（名字先用 variant，等别名/线上补）。"""
    weapons = {str(w.get("code")) for w in (catalog.get("weapons") or [])}
    entries = []
    for code, info in sorted(missing.items()):
        weapon = str(info.get("weapon") or "")
        same_family = [w for w in weapons if w == weapon or w.startswith(weapon)]
        entries.append({
            "code": code,
            "name": str(info.get("variant") or code),
            "id": None,
            "weapons": same_family or ([weapon] if weapon else []),
            "desc": "实时资源清单补录（%s）" % pathlib.Path(str(info.get("source") or "")).name,
            "alias": True,
            "source": "manifest",
        })
    return entries


def sync_live(catalog: dict[str, Any] | None = None) -> dict[str, Any]:
    """把清单里缺的皮肤写进 data/skin_catalog_live.json（不动官方表）。"""
    catalog = catalog if catalog is not None else load_catalog_json()
    manifest = manifest_skins()
    missing = diff_missing(manifest, catalog)
    entries = build_live_entries(missing, catalog)

    path = _live_path()
    existing: list[dict] = []
    if path.is_file():
        try:
            data = json.loads(path.read_text(encoding="utf-8-sig"))
            existing = list(data.get("skins") or [])
        except (OSError, json.JSONDecodeError):
            existing = []
    by_code = {str(e.get("code")).lower(): e for e in existing}
    added = 0
    for entry in entries:
        key = entry["code"].lower()
        if key not in by_code:
            by_code[key] = entry
            added += 1
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"skins": list(by_code.values()), "updated": _now()},
                               ensure_ascii=False, indent=1), encoding="utf-8")
    return {"path": str(path), "manifest": len(manifest), "missing": len(missing),
            "added": added, "total": len(by_code)}


def load_live() -> list[dict]:
    path = _live_path()
    if not path.is_file():
        return []
    try:
        return list(json.loads(path.read_text(encoding="utf-8-sig")).get("skins") or [])
    except (OSError, json.JSONDecodeError):
        return []


def extract_json(obj: Any, weapon: str = "") -> list[dict]:
    """从任意 RPC/JSON 回包里抠皮肤条目。

    兼容三种常见形状：
      {"code":"skin_ak47_g","name":"赤金","id":123}
      {"123": {"name": "赤金", "codeName": "skin_ak47_g"}}
      [{"skinCode": "...", "skinName": "..."}]
    """
    out: list[dict] = []

    def push(code: Any, name: Any, sid: Any = None, parent_weapon: str = "") -> None:
        code_s = str(code or "")
        if not code_s.lower().startswith("skin_"):
            return
        w = parent_weapon or weapon
        if not w:
            body = code_s[5:]
            for cand in sorted((str(x.get("code")) for x in
                                (load_catalog_json().get("weapons") or []) if x.get("code")),
                               key=len, reverse=True):
                if body.startswith(cand + "_"):
                    w = cand
                    break
        out.append({"code": code_s, "name": str(name or ""), "id": sid,
                    "weapons": [w] if w else [], "source": "rpc"})

    def walk(node: Any, context_weapon: str = "") -> None:
        if isinstance(node, dict):
            code = (node.get("codeName") or node.get("skinCode") or node.get("code")
                    or node.get("skin"))
            name = (node.get("name") or node.get("skinName") or node.get("displayName"))
            if isinstance(code, str) and code.lower().startswith("skin_"):
                push(code, name, node.get("id"), context_weapon)
                return
            for key, value in node.items():
                walk(value, context_weapon)
        elif isinstance(node, list):
            for item in node:
                walk(item, context_weapon)

    walk(obj)
    dedup = {e["code"].lower(): e for e in out}
    return list(dedup.values())


def save_entries(entries: list[dict]) -> pathlib.Path:
    """把条目并入 data/skin_catalog_live.json。"""
    path = _live_path()
    existing: dict[str, dict] = {}
    if path.is_file():
        try:
            for e in json.loads(path.read_text(encoding="utf-8-sig")).get("skins") or []:
                existing[str(e.get("code")).lower()] = e
        except (OSError, json.JSONDecodeError):
            existing = {}
    for e in entries:
        key = str(e.get("code")).lower()
        if not key:
            continue
        old = existing.get(key) or {}
        merged = dict(old)
        merged.update({k: v for k, v in e.items() if v not in (None, "", [])})
        existing[key] = merged
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"skins": list(existing.values()), "updated": _now()},
                               ensure_ascii=False, indent=1), encoding="utf-8")
    return path


def res_config_info() -> dict[str, Any]:
    """读（或从上游拉）大厅 res_config，拿到 gameDataBin / 皮肤资源的版本指纹。

    这个 XML 是**明文**（不用 decode），里面每条资源都带 md5/size/version，
    正好用来做"官方有新皮肤/新模型了吗"的实时对比。
    """
    roots = _cache_roots()
    path = None
    for root in roots:
        cands = sorted(root.glob("config/res_config_*.xml"))
        if cands:
            path = max(cands, key=lambda p: p.stat().st_mtime)
            break
    if path is None:
        return {}
    try:
        text = path.read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return {}
    info: dict[str, Any] = {"source": str(path), "entries": {}}
    for tag in ("gameDataBin", "gameDataOtherBin", "I18N", "gameData"):
        match = re.search(r'<%s\s+url="([^"]+)"[^>]*md5="([0-9a-f]+)"[^>]*size="(\d+)"' % tag, text)
        if match:
            info["entries"][tag] = {"url": match.group(1), "md5": match.group(2),
                                    "size": int(match.group(3))}
    skins = re.findall(r'<([A-Za-z0-9_]*[Ss]kin[A-Za-z0-9_]*)\s+url="([^"]+)"', text)
    info["skin_resources"] = len(skins)
    info["skin_samples"] = [{"tag": t, "url": u} for t, u in skins[:20]]
    return info


def model_index(catalog: dict[str, Any] | None = None) -> dict[str, dict[str, Any]]:
    """本地已有的皮肤**模型/资源包**清单：{skin_code: {bundle, where, size}}。

    两处来源：
      * 大厅/微端 CDN 缓存里的 ``resources/weapon/*``、``resources/*skin*``
      * 战斗端 ``D:\\SSJJ-4399\\battle\\*_64`` 的资源包（skin_pack 索引）
    """
    catalog = catalog if catalog is not None else load_catalog_json()
    weapon_codes = sorted({str(w.get("code") or "") for w in (catalog.get("weapons") or [])
                           if w.get("code")}, key=len, reverse=True)
    out: dict[str, dict[str, Any]] = {}

    def register(name: str, where: str, size: int = 0) -> None:
        low = name.lower()
        if "skin_" not in low:
            return
        start = low.find("skin_")
        token = low[start:]
        for suffix in (".atf", ".png", ".jpg", ".zip", ".bundle", "$2"):
            if token.endswith(suffix):
                token = token[: -len(suffix)]
        for wc in weapon_codes:
            if token.startswith("skin_" + wc + "_"):
                code = "skin_%s_%s" % (wc, token[len("skin_" + wc + "_"):])
                out.setdefault(code, {"bundle": token, "where": where, "size": size})
                return

    for root in _cache_roots():
        for path in list(root.glob("resources/weapon/*")) + list(root.glob("resources/*/*skin*")):
            if path.is_file():
                register(path.name, "lobby_cache", path.stat().st_size)

    try:
        from toolbox import skin_pack  # 战斗端资源包索引

        for key in skin_pack.index():
            if "skin_" in key.lower():
                register(key.rsplit("/", 1)[-1].replace("$2", ""), "battle_bundle")
    except Exception:
        pass

    # 官方资源清单里的模型包（最权威）：标出"官方已发布 / 本地已缓存"
    for code, info in manifest_models().items():
        slot = out.setdefault(code, {"bundle": info.get("bundle"), "where": "manifest",
                                     "size": info.get("size", 0)})
        slot["published"] = True
        slot["manifest_size"] = info.get("size", 0)
        slot.setdefault("cached", False)
    for code, info in out.items():
        info.setdefault("published", False)

    return out


def save_models(models: dict[str, dict[str, Any]]) -> pathlib.Path:
    path = _data_dir() / "skin_models.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"models": models, "updated": _now()},
                               ensure_ascii=False, indent=1), encoding="utf-8")
    return path


def _data_dir() -> pathlib.Path:
    try:
        from core import paths as core_paths

        return core_paths.data_dir()
    except Exception:
        pass
    try:
        import boot

        return pathlib.Path(str(boot.data_dir()))
    except Exception:
        return _live_path().parent


def manifest_models() -> dict[str, dict[str, Any]]:
    """从大厅资源清单（sign_*.xml）里枚举皮肤**模型包**。

    条目形如 ``<bundle name="lobbyweaponskin/skin_abyss_pistol_sky_zip" size="1186995"/>``，
    比按目录猜文件名可靠得多：这就是官方当前已发布的皮肤模型全集。
    """
    out: dict[str, dict[str, Any]] = {}
    pattern = re.compile(
        r'<bundle[^>]*name="(lobbyweaponskin|weaponskin)/(skin_[a-z0-9_]+?)(?:_zip)?"[^>]*size="(\d+)"',
        re.I)
    for root in _cache_roots():
        for path in list(root.glob("resources/sign_*.xml")) + list(root.glob("**/sign_*.xml")):
            try:
                text = path.read_text(encoding="utf-8", errors="ignore")
            except OSError:
                continue
            for match in pattern.finditer(text):
                kind, token, size = match.group(1), match.group(2), int(match.group(3))
                out.setdefault(token.lower(), {
                    "bundle": token.lower(),
                    "kind": kind,
                    "size": size,
                    "where": "manifest",
                    "source": path.name,
                })
    return out


def _now() -> str:
    import datetime

    return datetime.datetime.now().astimezone().isoformat(timespec="seconds")


def report() -> list[str]:
    lines = []
    catalog_path = _catalog_path()
    catalog = load_catalog_json(catalog_path)
    lines.append("静态 catalog: %s" % catalog_path)
    lines.append("  武器 %d / 皮肤 %d" % (len(catalog.get("weapons") or []),
                                         len(catalog.get("skins") or [])))
    roots = _cache_roots()
    lines.append("本地 CDN 缓存目录: %s" % ([str(r) for r in roots] or "无"))
    manifest = manifest_skins()
    lines.append("资源清单里扫到皮肤 %d 个" % len(manifest))
    if manifest:
        missing = diff_missing(manifest, catalog)
        lines.append("清单有、catalog 没有: %d 个" % len(missing))
        for code in sorted(missing)[:40]:
            lines.append("  - %s" % code)
    live = load_live()
    lines.append("已补录(实时): %d 条 -> %s" % (len(live), _live_path()))
    return lines


def weapon_report(keyword: str) -> list[str]:
    """某把武器（按名字或代码）在各数据源里的皮肤情况，用于排查"为什么搜不到"。"""
    catalog = load_catalog_json()
    weapons = [w for w in (catalog.get("weapons") or [])
               if keyword in str(w.get("name") or "") or keyword in str(w.get("code") or "")]
    lines = ["武器命中 %d：" % len(weapons)]
    codes = []
    for w in weapons:
        lines.append("  id=%s code=%s name=%s" % (w.get("id"), w.get("code"), w.get("name")))
        if w.get("code"):
            codes.append(str(w["code"]))
    if not codes:
        return lines

    manifest = manifest_skins(catalog=catalog)
    models = manifest_models()
    live = {str(s.get("code")): s for s in load_live()}
    for code in codes:
        skins = [s for s in (catalog.get("skins") or []) if code in (s.get("weapons") or [])]
        lines.append("")
        lines.append("== %s" % code)
        lines.append("  catalog 皮肤 %d：%s" % (len(skins), [(s.get("name"), s.get("code")) for s in skins]))
        man = sorted(k for k in manifest if k.startswith("skin_" + code))
        lines.append("  资源清单皮肤 %d：%s" % (len(man), man[:10]))
        mod = sorted(k for k in models if k.startswith("skin_" + code))
        lines.append("  已发布模型 %d：%s" % (len(mod), mod[:10]))
        lv = [k for k in live if k.startswith("skin_" + code)]
        lines.append("  live 补录 %d：%s" % (len(lv), lv[:10]))
    return lines


def main(argv: list[str] | None = None) -> int:
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="backslashreplace")
    except Exception:
        pass
    parser = argparse.ArgumentParser(prog="skin_source", description="皮肤数据来源审计")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("report")
    p_diff = sub.add_parser("diff")
    p_diff.add_argument("keyword", nargs="?", default="")
    p_diff.add_argument("--limit", type=int, default=80)
    sub.add_parser("sync")
    sub.add_parser("roots")
    p_weapon = sub.add_parser("weapon")
    p_weapon.add_argument("keyword")
    args = parser.parse_args(argv)

    if args.command == "roots":
        rows = [("  %-14s %s" % (root_label(r), r)) for r in _cache_roots()]
        cfg = _data_dir() / "skin_sources.json"
        print("本地数据源 %d 个：" % len(rows))
        print("\n".join(rows))
        print("额外源配置：%s%s" % (cfg, "" if cfg.is_file() else "（不存在）"))
        print('格式：{"roots":[{"name":"测试服","path":"D:\\\\SSJJ-Test\\\\lobby_res_cache"}]}')
        return 0

    if args.command == "weapon":
        print("\n".join(weapon_report(args.keyword)))
        return 0

    if args.command == "report":
        print("\n".join(report()))
        return 0

    if args.command == "diff":
        catalog = load_catalog_json()
        manifest = manifest_skins()
        missing = diff_missing(manifest, catalog)
        kw = (args.keyword or "").lower()
        rows = [c for c in sorted(missing) if not kw or kw in c.lower()]
        print("清单有、catalog 没有：%d 个（筛选后 %d）" % (len(missing), len(rows)))
        for code in rows[: args.limit]:
            info = missing[code]
            print("  %-46s weapon=%s variant=%s" % (code, info.get("weapon"), info.get("variant")))
        return 0

    if args.command == "sync":
        print(json.dumps(sync_live(), ensure_ascii=False, indent=1))
        return 0

    return 2


if __name__ == "__main__":
    raise SystemExit(main())
