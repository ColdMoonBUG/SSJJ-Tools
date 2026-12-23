# -*- coding: utf-8 -*-
"""武器皮肤与建模替换后端：目录构建、规则读写（供战斗端注入载荷热读取）、单包预热。"""
import json
import os
import shutil
import sys
import time
import xml.etree.ElementTree as ET
from pathlib import Path

import boot
from catalog_order import ordered_catalog

DATA = boot.bootstrap()
if not getattr(sys, "frozen", False):
    _eng = str(Path(__file__).resolve().parent.parent / "services" / "engine")
    if _eng not in sys.path:
        sys.path.insert(0, _eng)
import cdn_assets as core

SJSF_ROOT = Path(r"D:\code\sjsf")
SJSF_WEAPON_JSON = SJSF_ROOT / "_work" / "reverse" / "official" / "gamedata" / "shop_weapon.json"
SJSF_SKIN_JSON = SJSF_ROOT / "_work" / "reverse" / "official" / "gamedata" / "shop_skin.json"
SJSF_MANIFEST = SJSF_ROOT / "_manifest_cache.xml"

SWAP_DIR = Path(os.environ.get("LOCALAPPDATA", os.path.expanduser("~"))) / "ssjj-toolbox"
SWAP_CONFIG = SWAP_DIR / "skin_swap.json"

SUBTYPE_NAMES = {
    0: "近战",
    1: "步枪",
    2: "狙击枪",
    3: "冲锋枪",
    4: "机枪",
    5: "霰弹枪",
    6: "手枪",
    7: "投掷",
    8: "特殊",
    9: "特殊",
}


def _catalog_candidates():
    cands = []
    try:
        from core import paths as _cp
        cands.append(_cp.data_file("weapon_catalog.json"))
    except Exception:
        pass
    cands.append(Path(DATA) / "weapon_catalog.json")
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        cands.append(Path(meipass) / "weapon_catalog.json")
    cands.append(Path(__file__).resolve().parent.parent / "weapon_catalog.json")
    seen, out = set(), []
    for p in cands:
        key = str(p)
        if key not in seen:
            seen.add(key)
            out.append(p)
    return out


def catalog_path():
    for p in _catalog_candidates():
        if p.is_file():
            return p
    return Path(DATA) / "weapon_catalog.json"


def build_catalog_from_sjsf():
    """从 D:\\Ccode\\sjsf 完整提取全部官方武器与武器皮肤（不做 manifest 截断过滤，一把不漏）。"""
    if not (SJSF_WEAPON_JSON.is_file() and SJSF_SKIN_JSON.is_file()):
        return False, "未找到 D:\\Ccode\\sjsf 中的武器/皮肤数据文件", None

    sw = json.loads(SJSF_WEAPON_JSON.read_text(encoding="utf-8"))
    id_to_code = {}
    weapons_by_code = {}
    for k, v in sw.items():
        code = str(v.get("codeName") or "").strip()
        name = str(v.get("name") or "").strip()
        wid = str(v.get("id") or k)
        if not code or not name:
            continue
        id_to_code[wid] = code
        if code not in weapons_by_code:
            st = int(v.get("subType") or 0)
            weapons_by_code[code] = {
                "code": code,
                "name": name,
                "aliases": [],
                "id": int(wid) if wid.isdigit() else 0,
                "cat": SUBTYPE_NAMES.get(st, "特殊"),
                "subType": st,
            }
        else:
            entry = weapons_by_code[code]
            if (not 0 < entry["id"] < 100000) and wid.isdigit() and 0 < int(wid) < 100000:
                entry["id"] = int(wid)
            if name != entry["name"] and name not in entry["aliases"]:
                # 优先保留更简短的基础名作为主名（例如避免被“（乱斗）”顶掉）
                if ("（" in entry["name"] or "(" in entry["name"]) and ("（" not in name and "(" not in name):
                    entry["aliases"].append(entry["name"])
                    entry["name"] = name
                else:
                    entry["aliases"].append(name)

    ss = json.loads(SJSF_SKIN_JSON.read_text(encoding="utf-8"))
    skins = []
    seen_skin = set()
    for _k, v in ss.items():
        if v.get("skinType") != 1:
            continue
        code = str(v.get("codeName") or "").strip()
        name = str(v.get("name") or "").strip()
        if not code or not name or code in seen_skin:
            continue
        seen_skin.add(code)
        wids = [x.strip() for x in str(v.get("weaponId") or "").split("|") if x.strip()]
        wcodes = sorted({id_to_code[i] for i in wids if i in id_to_code})
        desc = str(v.get("description") or "").replace("\n", " ").strip()[:80]
        # 把皮肤描述中提到的别名（如“适用于屠魔/血魔”）同步加入对应武器搜索关键词
        for wc in wcodes:
            wobj = weapons_by_code.get(wc)
            if wobj and desc and desc not in wobj["aliases"]:
                wobj["aliases"].append(desc)
        skins.append({
            "code": code,
            "name": name,
            "id": int(v.get("id") or _k),
            "weapons": wcodes,
            "desc": desc,
        })

    # 补充 manifest 中双阵营武器（如 awm_legend_ct / awm_legend_t），继承基础武器的名称与皮肤
    manifest_weapons = set()
    if SJSF_MANIFEST.is_file():
        try:
            tree = ET.parse(str(SJSF_MANIFEST))
            for el in tree.iter():
                n = (el.attrib.get("Name") or el.attrib.get("name") or "").lower()
                if n.startswith("weapon/"):
                    manifest_weapons.add(n.split("/", 1)[1].split("$")[0])
        except Exception:
            pass

    extra_weapons = {}
    for code, w in list(weapons_by_code.items()):
        for suf, label in (("_ct", "·警"), ("_t", "·匪")):
            sub_code = code + suf
            if sub_code.lower() in manifest_weapons and sub_code not in weapons_by_code:
                extra_weapons[sub_code] = {
                    "code": sub_code,
                    "name": w["name"] + label,
                    "aliases": list(w["aliases"]) + [w["name"], code],
                    "id": w["id"],
                    "cat": w["cat"],
                    "subType": w["subType"],
                }
                for s in skins:
                    if code in s["weapons"] and sub_code not in s["weapons"]:
                        s["weapons"].append(sub_code)
    weapons_by_code.update(extra_weapons)

    weapons = []
    for w in weapons_by_code.values():
        w["search"] = " ".join([w["name"], w["code"]] + w.pop("aliases", [])).lower()
        weapons.append(w)
    cat = ordered_catalog({"weapons": weapons, "skins": skins})
    out = Path(DATA) / "weapon_catalog.json"
    out.write_text(json.dumps(cat, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    return True, "已全量同步 %d 把武器、%d 款武器皮肤" % (len(weapons), len(skins)), cat


_CATALOG_CACHE = None


def clear_catalog_cache():
    global _CATALOG_CACHE
    _CATALOG_CACHE = None


def _merge_aliases(cat):
    """把 data/skin_aliases.json 里的补录皮肤并进 catalog（新皮肤不在官方快照里时用）。"""
    if not isinstance(cat, dict):
        return {"weapons": [], "skins": []}
    try:
        from protocol_client.skin_aliases import merge_into_catalog
    except Exception:
        # 独立运行（没把仓库根加进 sys.path）时退回静默跳过
        try:
            import skin_aliases as _sa  # type: ignore
            merge_into_catalog = _sa.merge_into_catalog
        except Exception:
            return cat
    try:
        return merge_into_catalog(cat)
    except Exception:
        return cat


def _merge_live(cat):
    """并上 data/skin_catalog_live.json（来自实时资源清单 / 桥 RPC 的皮肤条目）。"""
    if not isinstance(cat, dict):
        return {"weapons": [], "skins": []}
    try:
        from protocol_client.skin_source import load_live
    except Exception:
        return cat
    try:
        entries = load_live()
    except Exception:
        return cat
    if not entries:
        return cat
    codes = {str(s.get("code")).lower() for s in cat.get("skins") or []}
    added = 0
    for entry in entries:
        code = str(entry.get("code") or "").lower()
        if not code or code in codes:
            continue
        entry = dict(entry)
        entry.setdefault("alias", True)
        entry["search"] = " ".join(str(entry.get(k) or "") for k in ("name", "code", "desc"))
        cat["skins"].append(entry)
        codes.add(code)
        added += 1
    if added:
        cat["live_added"] = added
    return cat


def load_catalog(force=False):
    global _CATALOG_CACHE
    if _CATALOG_CACHE is not None and not force:
        return _CATALOG_CACHE
    p = catalog_path()
    if p.is_file():
        try:
            raw = json.loads(p.read_text(encoding="utf-8-sig"))
            cat = _merge_live(_merge_aliases(ordered_catalog(raw)))
            for extra_k in ("worn_tiers", "dyeing_colors"):
                if extra_k in raw and extra_k not in cat:
                    cat[extra_k] = raw[extra_k]
            _CATALOG_CACHE = cat
            return _CATALOG_CACHE
        except Exception:
            pass
    ok, _msg, cat = build_catalog_from_sjsf()
    if ok and cat:
        _CATALOG_CACHE = _merge_live(_merge_aliases(cat))
        return _CATALOG_CACHE
    return {"weapons": [], "skins": []}


def load_rules():
    default = {"enabled": True, "rules": []}
    if not SWAP_CONFIG.is_file():
        return default
    try:
        d = json.loads(SWAP_CONFIG.read_text(encoding="utf-8"))
        if not isinstance(d, dict):
            return default
        rules = d.get("rules")
        if not isinstance(rules, list):
            rules = []
        return {"enabled": bool(d.get("enabled", True)), "rules": rules}
    except Exception:
        return default


def _rules_log(text):
    """规则文件的写入日志（排查「规则自己变空」这类问题用）。"""
    try:
        SWAP_DIR.mkdir(parents=True, exist_ok=True)
        with open(str(SWAP_DIR / "rules_guard.log"), "a", encoding="utf-8") as f:
            f.write("%s  %s\n" % (time.strftime("%Y-%m-%d %H:%M:%S"), text))
    except Exception:
        pass


_KNOWN_DUAL_FACTION_SKINS = frozenset({
    "skin_awm_legend_dragon",
    "skin_awm_legend_porcelain",
    "skin_awm_legend_thunder",
    "skin_awm_legend_twilight",
    "skin_rpk_legend_empire",
})
_DUAL_FACTION_CACHE = None

# 官方皮肤磨损度档位（1 ~ 1,000,000，对应 0.000001 ~ 1.000000）
WORN_TIERS = (
    (1, 69999, "崭新出厂", 1000),
    (70000, 149999, "略有磨损", 80000),
    (150000, 379999, "久经沙场", 200000),
    (380000, 449999, "战痕累累", 400000),
    (450000, 1000000, "破损不堪", 700000),
)

# 官方武器染色槽位（DyeingPosType：9 槽逗号分隔 #RRGGBB；官方武器标准使用前 4 槽 0|1|2|3）
DYE_SLOTS = (
    (0, "主要1"),
    (1, "主要2"),
    (2, "主要3"),
    (3, "标志"),
    (4, "次要1"),
    (5, "次要2"),
    (6, "次要3"),
    (7, "灯光"),
)
DYE_SLOT_COUNT = 9

DYE_PRESETS = (
    ("冰蓝赛博", ("#162a45", "#00d2ff", "#7bf0ff", "#ffffff")),
    ("赤金帝皇", ("#1d1916", "#d4af37", "#ffdf73", "#ff3b30")),
    ("暗夜霓虹", ("#14121f", "#8a2be2", "#ff2a85", "#00f5d4")),
    ("樱粉幻梦", ("#fff0f5", "#ff8fab", "#fb6f92", "#ffd6e0")),
    ("翡翠龙魂", ("#0f2e22", "#10b981", "#6ee7b7", "#facc15")),
    ("烈焰炽魂", ("#241111", "#e63946", "#ff9f1c", "#ffe66d")),
    ("纯白极光", ("#f4f7fb", "#dbe7f5", "#93c5fd", "#38bdf8")),
    ("黑金典藏", ("#121212", "#2b2b2b", "#c9a227", "#f5d76e")),
)


def normalize_worn(value):
    """规范化磨损度值：-1 表示不修改，否则钳制到 [0, 1000000]。"""
    if value is None or value == "" or isinstance(value, bool):
        return -1
    if isinstance(value, float) or (isinstance(value, str) and "." in value):
        try:
            fv = float(value)
            if fv < 0:
                return -1
            iv = int(round(fv * 1000000)) if fv <= 1.0 else int(round(fv))
        except (TypeError, ValueError):
            return -1
    else:
        try:
            iv = int(value)
        except (TypeError, ValueError):
            return -1
    if iv < 0:
        return -1
    return min(1000000, iv)


def worn_tier_name(worn):
    iv = normalize_worn(worn)
    if iv < 0:
        return "默认"
    if iv == 0:
        return "无磨损"
    for lo, hi, name, _rep in WORN_TIERS:
        if lo <= iv <= hi:
            return name
    return WORN_TIERS[-1][2]


def format_worn(worn):
    iv = normalize_worn(worn)
    if iv < 0:
        return "默认"
    if iv == 0:
        return "无磨损 (0)"
    return "%s (%.4f)" % (worn_tier_name(iv), iv / 1000000.0)


def _clean_hex_color(raw):
    s = str(raw or "").strip().lower()
    if not s:
        return ""
    if not s.startswith("#"):
        s = "#" + s
    if len(s) == 7 and all(ch in "0123456789abcdef" for ch in s[1:]):
        return s
    return ""


def parse_dyeing(value):
    """解析武器染色盘为固定 9 槽列表（每项为 '#rrggbb' 或 ''）。"""
    slots = [""] * DYE_SLOT_COUNT
    if not value:
        return slots
    items = list(value) if isinstance(value, (list, tuple)) else str(value).split(",")
    for i in range(min(DYE_SLOT_COUNT, len(items))):
        slots[i] = _clean_hex_color(items[i])
    return slots


def normalize_dyeing(value):
    """规范化为官方 9 槽逗号分隔字符串；全空时返回 ''。"""
    slots = parse_dyeing(value)
    if not any(slots):
        return ""
    return ",".join(slots)


def format_dyeing_summary(value):
    slots = parse_dyeing(value)
    active = [(DYE_SLOTS[i][1] if i < len(DYE_SLOTS) else ("槽%d" % i), c)
              for i, c in enumerate(slots) if c]
    if not active:
        return "默认"
    return "%d 槽（%s）" % (len(active), " ".join(c for _, c in active[:4]))


def _strip_faction(code):
    low = (code or "").strip()
    if low.lower().endswith("_ct"):
        return low[:-3], "_ct"
    if low.lower().endswith("_t"):
        return low[:-2], "_t"
    return low, ""


def dual_faction_skins():
    """返回所有按阵营拆分为 _ct / _t 资源包的皮肤基础 code（小写集合）。"""
    global _DUAL_FACTION_CACHE
    if _DUAL_FACTION_CACHE is not None:
        return _DUAL_FACTION_CACHE
    found = set(_KNOWN_DUAL_FACTION_SKINS)
    cands = [Path(__file__).resolve().parent / "data" / "bundle_index.json"]
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        cands.insert(0, Path(meipass) / "toolbox" / "data" / "bundle_index.json")
    for p in cands:
        if p.is_file():
            try:
                idx = json.loads(p.read_text(encoding="utf-8-sig"))
                ct, t = set(), set()
                for k in (idx.keys() if isinstance(idx, dict) else ()):
                    kl = str(k).lower()
                    if not kl.startswith("weaponskin/"):
                        continue
                    name = kl.split("/", 1)[1].split("$", 1)[0]
                    if name.endswith("_ct"):
                        ct.add(name[:-3])
                    elif name.endswith("_t"):
                        t.add(name[:-2])
                found |= (ct & t)
                break
            except Exception:
                pass
    _DUAL_FACTION_CACHE = frozenset(found)
    return _DUAL_FACTION_CACHE


def _catalog_name_maps():
    wmap, smap = {}, {}
    try:
        cat = load_catalog() or {}
        for w in cat.get("weapons") or ():
            c = str(w.get("code") or "").strip()
            n = str(w.get("name") or "").strip()
            if c and n:
                wmap[c.lower()] = n
        for s in cat.get("skins") or ():
            c = str(s.get("code") or "").strip()
            n = str(s.get("name") or "").strip()
            if c and n:
                smap[c.lower()] = n
    except Exception:
        pass
    return wmap, smap


def normalize_rules(rules):
    """规范化换肤规则：
    1) 补齐缺失或退化为英文 code 的中文名称（供击杀播报与界面显示）；
    2) 对仅存在 _ct / _t 阵营包的双阵营皮肤（如 RPK天神「极皇」skin_rpk_legend_empire），
       自动规范/补全为显式 _ct 与 _t 成对规则，确保冷加载模式（factory=False）双阵营 100% 生效。
    """
    dual_skins = dual_faction_skins()
    wmap, smap = _catalog_name_maps()

    def _wname(code, cur=""):
        if cur and cur.lower() != code.lower():
            return cur
        return wmap.get(code.lower()) or cur or code

    def _sname(code, cur=""):
        base, _ = _strip_faction(code)
        if cur and cur.lower() not in (code.lower(), base.lower()):
            return cur
        return smap.get(code.lower()) or smap.get(base.lower()) or cur or code

    ordered = []
    index_by_src = {}

    def _put(rule):
        key = rule["src"].lower()
        if key in index_by_src:
            ordered[index_by_src[key]] = rule
        else:
            index_by_src[key] = len(ordered)
            ordered.append(rule)

    for r in (rules or ()):
        src = str(r.get("src") or "").strip()
        model = str(r.get("model") or "").strip()
        skin = str(r.get("skin") or "").strip()
        worn = normalize_worn(r.get("worn", -1))
        dyeing = normalize_dyeing(r.get("dyeing", ""))
        if not src or (not model and not skin and worn < 0 and not dyeing):
            continue
        enabled = bool(r.get("enabled", True))
        is_static = str(r.get("mode") or "") == "static"
        base_skin, _skin_suf = _strip_faction(skin)
        is_dual_skin = bool(base_skin and base_skin.lower() in dual_skins)

        if is_dual_skin and not is_static:
            if not model:
                base_src, src_suf = _strip_faction(src)
                has_ct_t_weapon = (
                    src_suf in ("_ct", "_t")
                    or (base_src.lower() + "_ct") in wmap
                    or (base_src.lower() + "_t") in wmap
                )
                if has_ct_t_weapon:
                    skin_label = _sname(base_skin, str(r.get("skin_name") or ""))
                    for suf in ("_ct", "_t"):
                        f_src = base_src + suf
                        f_skin = base_skin + suf
                        entry = {
                            "src": f_src,
                            "src_name": _wname(f_src, str(r.get("src_name") or "") if f_src.lower() == src.lower() else ""),
                            "model": "",
                            "model_name": "",
                            "skin": f_skin,
                            "skin_name": skin_label,
                            "enabled": enabled,
                        }
                        if worn >= 0:
                            entry["worn"] = worn
                        if dyeing:
                            entry["dyeing"] = dyeing
                        _put(entry)
                    continue
            else:
                base_model, model_suf = _strip_faction(model)
                if model_suf in ("_ct", "_t"):
                    skin = base_skin + model_suf
                elif (base_model.lower() + "_ct") in wmap:
                    model = base_model + "_ct"
                    skin = base_skin + "_ct"

        rule = {
            "src": src,
            "src_name": _wname(src, str(r.get("src_name") or "")),
            "model": model,
            "model_name": _wname(model, str(r.get("model_name") or "")) if model else "",
            "skin": skin,
            "skin_name": _sname(skin, str(r.get("skin_name") or "")) if skin else "",
            "enabled": enabled,
        }
        if worn >= 0:
            rule["worn"] = worn
        if dyeing:
            rule["dyeing"] = dyeing
        if is_static:
            rule["mode"] = "static"
        _put(rule)
    return ordered


def save_rules(data, allow_empty=False):
    SWAP_DIR.mkdir(parents=True, exist_ok=True)
    clean_rules = normalize_rules(data.get("rules") or [])
    payload = {"enabled": bool(data.get("enabled", True)), "rules": clean_rules}
    # 保险 1：没有显式声明 allow_empty 时，绝不把「原来有规则的配置」写成空表。
    # 之前出现过规则莫名其妙变空（界面建页/竞态时的空 _rules_data 被写回），用户丢了配置。
    try:
        old_n = len(load_rules().get("rules") or [])
    except Exception:
        old_n = 0
    if not clean_rules and old_n and not allow_empty:
        _rules_log("拒绝写入空规则：磁盘上原有 %d 条，caller 未声明 allow_empty。data keys=%s"
                   % (old_n, sorted(list((data or {}).keys()))))
        return False, "拒绝写入空规则（原有 %d 条），这次保存已忽略" % old_n
    # 保险 2：覆盖前留一份上一版，写坏了还能捞回来。
    try:
        if SWAP_CONFIG.is_file():
            shutil.copy2(str(SWAP_CONFIG), str(SWAP_DIR / (SWAP_CONFIG.name + ".prev")))
    except Exception:
        pass
    tmp = str(SWAP_CONFIG) + ".tmp"
    Path(tmp).write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, str(SWAP_CONFIG))
    return True, "已保存 %d 条替换规则（战斗端自动热加载）" % len(clean_rules)


def ensure_bundles_cached(codes, emit=None):
    """确保目标武器/皮肤的 AssetBundle 已预下载到客户端 Preload 缓存，避免进局隐形。"""
    wants = []
    seen_w = set()
    for c in (codes or []):
        cl = (c or "").strip().lower()
        if not cl:
            continue
        base, _ = _strip_faction(cl)
        for cand in (cl, base, base + "_ct", base + "_t"):
            if cand and cand not in seen_w:
                seen_w.add(cand)
                wants.append(cand)
    if not wants:
        return True, "无需预下载"
    import ssjj_boost
    try:
        items, _src = ssjj_boost.load_manifest(core.DEFAULT_BASE, core.DEFAULT_PLATFORM, refresh=False)
    except Exception as e:
        return False, "读取清单失败：%r" % (e,)

    selected = []
    for it in items:
        low = it["name"].lower()
        for w in wants:
            if (low == "weapon/" + w or low.startswith("weapon/" + w + "$")
                    or low == "weaponskin/" + w or low.startswith("weaponskin/" + w + "$")):
                selected.append(it)
                break
    if not selected:
        return True, "未在清单中匹配到额外资源包"

    preload_dir = core.default_preload_dir()
    ok = skip = fail = 0
    for it in selected:
        st, _it, info = core.download_one(it, preload_dir, core.DEFAULT_BASE,
                                          core.DEFAULT_PLATFORM, False, True)
        if st == "ok":
            ok += 1
        elif st == "skip":
            skip += 1
        else:
            fail += 1
            if emit:
                emit("[!] 下载失败 %s: %s" % (it["name"], info))
    return fail == 0, "资源校验完成：新下载 %d / 已缓存 %d / 失败 %d" % (ok, skip, fail)
