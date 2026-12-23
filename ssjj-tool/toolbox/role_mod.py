# -*- coding: utf-8 -*-
"""本地角色解锁与角色建模替换（含变异体、他人模型替换、第三方模型导入）。

配置保存于 %LOCALAPPDATA%\\ssjj-toolbox\\role_mod.json，由战斗端 RoleMod.cs
按 500ms 节流热加载，纯本地显示（零上行包，关闭/退出自动还原）。
"""
from __future__ import annotations

import json
import os
import shutil
import time
import zlib
from pathlib import Path

STATE_DIR = Path(os.environ.get("LOCALAPPDATA") or Path.home()) / "ssjj-toolbox"
CONFIG_PATH = STATE_DIR / "role_mod.json"
CATALOG_PATH = STATE_DIR / "role_catalog.json"
CUSTOM_DIR = STATE_DIR / "custom_roles"
CUSTOM_META_PATH = CUSTOM_DIR / "custom_roles.json"
BUNDLED_CATALOG_PATH = Path(__file__).resolve().parent.parent / "data" / "role_catalog.json"

GROUP_CUSTOM = 99
SUPPORTED_CUSTOM_EXTS = (".ab", ".unity3d", ".bundle", ".fbx", ".obj")
TARGET_MODES = ("self", "enemy", "ally", "others", "all")

GROUP_LABELS = {
    -1: "全部角色",
    3: "变异体",
    1: "风暴联盟",
    2: "雷霆战警",
    0: "通用 / 特殊",
    GROUP_CUSTOM: "第三方模型",
}


def _atomic_write_json(path: Path, data: dict | list) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(str(tmp), str(path))


def _normalize_target_mode(mode: str | None) -> str:
    m = str(mode or "self").strip().lower()
    return m if m in TARGET_MODES else "self"


def is_custom_code(code: str | None) -> bool:
    return str(code or "").strip().lower().startswith("custom_role_")


def load_config() -> dict:
    try:
        if CONFIG_PATH.is_file():
            raw = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                return {
                    "enabled": bool(raw.get("enabled", False)),
                    "role_id": int(raw.get("role_id") or 0),
                    "char_id": int(raw.get("char_id") or 0),
                    "role_name": str(raw.get("role_name") or ""),
                    "carrer": str(raw.get("carrer") or ""),
                    "res": str(raw.get("res") or ""),
                    "group": int(raw.get("group") or 0),
                    "target_mode": _normalize_target_mode(raw.get("target_mode")),
                    "replace_hand": bool(raw.get("replace_hand", True)),
                    "custom_path": str(raw.get("custom_path") or ""),
                }
    except Exception:
        pass
    return {
        "enabled": False,
        "role_id": 0,
        "char_id": 0,
        "role_name": "",
        "carrer": "",
        "res": "",
        "group": 0,
        "target_mode": "self",
        "replace_hand": True,
        "custom_path": "",
    }


def save_config(
    enabled: bool,
    role_id: int = 0,
    char_id: int = 0,
    role_name: str = "",
    carrer: str = "",
    res: str = "",
    group: int = 0,
    target_mode: str = "self",
    custom_path: str = "",
    replace_hand: bool = True,
) -> dict:
    cfg = {
        "enabled": bool(enabled),
        "role_id": int(role_id or 0),
        "char_id": int(char_id or role_id or 0),
        "role_name": str(role_name or "").strip(),
        "carrer": str(carrer or "").strip(),
        "res": str(res or "").strip(),
        "group": int(group or 0),
        "target_mode": _normalize_target_mode(target_mode),
        "replace_hand": bool(replace_hand),
        "custom_path": str(custom_path or "").strip(),
    }
    _atomic_write_json(CONFIG_PATH, cfg)
    return cfg


def load_custom_roles() -> list[dict]:
    try:
        if CUSTOM_META_PATH.is_file():
            raw = json.loads(CUSTOM_META_PATH.read_text(encoding="utf-8"))
            if isinstance(raw, list):
                out = []
                for it in raw:
                    if not isinstance(it, dict):
                        continue
                    fp = str(it.get("custom_path") or "").strip()
                    if not fp or not Path(fp).is_file():
                        continue
                    out.append(it)
                return out
    except Exception:
        pass
    return []


def import_custom_role(src_path: str | Path, name: str = "") -> tuple[bool, str, dict | None]:
    src = Path(src_path)
    if not src.is_file():
        return False, "文件不存在：%s" % src, None
    ext = src.suffix.lower()
    if ext not in SUPPORTED_CUSTOM_EXTS:
        return False, "不支持的文件格式（支持：%s）" % " / ".join(SUPPORTED_CUSTOM_EXTS), None

    CUSTOM_DIR.mkdir(parents=True, exist_ok=True)
    code = "custom_role_%d" % int(time.time() * 1000)
    dst = CUSTOM_DIR / (code + ext)
    try:
        shutil.copy2(str(src), str(dst))
    except Exception as exc:
        return False, "复制模型文件失败：%s" % exc, None

    disp = (name or src.stem or code).strip()
    is_bundle = ext in (".ab", ".unity3d", ".bundle")
    item = {
        "id": 0,
        "char_id": 0,
        "name": disp,
        "carrer": code,
        "res": dst.name,
        "icon": "",
        "group": GROUP_CUSTOM,
        "sex": 0,
        "source": "custom",
        "custom_path": str(dst),
        "comment": "第三方 AssetBundle" if is_bundle else "第三方原始模型（需打包为 .ab/.bundle 才能在局内直接挂载）",
    }
    items = load_custom_roles()
    items.append(item)
    _atomic_write_json(CUSTOM_META_PATH, items)
    return True, "已导入第三方模型：%s" % disp, item


def delete_custom_role(code: str) -> tuple[bool, str]:
    target = str(code or "").strip()
    if not is_custom_code(target):
        return False, "只能删除第三方导入的角色模型"
    items = load_custom_roles()
    kept = []
    removed = None
    for it in items:
        if str(it.get("carrer") or "").strip() == target:
            removed = it
            fp = Path(str(it.get("custom_path") or ""))
            try:
                if fp.is_file():
                    fp.unlink()
            except Exception:
                pass
        else:
            kept.append(it)
    if removed is None:
        return False, "未找到对应的第三方模型"
    _atomic_write_json(CUSTOM_META_PATH, kept)
    # 若当前正在使用该模型，自动回退关闭
    cfg = load_config()
    if cfg.get("carrer") == target:
        save_config(False, target_mode=cfg.get("target_mode") or "self")
    return True, "已删除第三方模型：%s" % (removed.get("name") or target)


def load_catalog() -> dict:
    base = {"channel": "s994", "count": 0, "items": []}
    for fp in (CATALOG_PATH, BUNDLED_CATALOG_PATH):
        try:
            if fp.is_file():
                raw = json.loads(fp.read_text(encoding="utf-8"))
                if isinstance(raw, dict) and isinstance(raw.get("items"), list):
                    base = dict(raw)
                    break
        except Exception:
            pass
    custom = load_custom_roles()
    merged = list(custom) + list(base.get("items") or [])
    base["items"] = merged
    base["count"] = len(merged)
    base["custom_count"] = len(custom)
    return base


def sync_catalog(channel: str = "s994") -> tuple[bool, str, dict]:
    """从 4399 CDN 实时拉取 shop_avatar 全表（含风暴/雷霆/变异体/特殊角色）。"""
    try:
        from services.data import cdn_gamedata as CG
        from protocol_client.amf3 import Decoder

        ch = CG.normalize_channel(channel)
        info = CG.fetch_res_config(ch, timeout=15.0)
        ent = info["entries"].get("gameDataBin")
        if not ent:
            return False, "res_config.xml 中未找到 gameDataBin", load_catalog()
        raw = CG._http_get(info["base_url"] + ent["url"].lstrip("/"), timeout=30.0)
        if ent.get("encode", True):
            raw = CG.swf_decode(raw)
        if ent.get("compress", True):
            raw = zlib.decompress(raw)
            try:
                raw = zlib.decompress(raw)
            except zlib.error:
                pass
        data = Decoder(raw).value()
        sa = data.get("shop_avatar") if isinstance(data, dict) else None
        if not isinstance(sa, dict) or not sa:
            return False, "GameDataBin 中未找到 shop_avatar 表", load_catalog()

        items = []
        for raw_id, v in sa.items():
            if not isinstance(v, dict):
                continue
            try:
                rid = int(v.get("id") or raw_id or 0)
            except (TypeError, ValueError):
                rid = 0
            if rid <= 0:
                continue
            carrer = str(v.get("carrer") or "").strip()
            name = str(v.get("name") or carrer or rid).strip()
            if not name:
                continue
            try:
                cid = int(v.get("charId") or rid)
            except (TypeError, ValueError):
                cid = rid
            try:
                grp = int(v.get("group") or 0)
            except (TypeError, ValueError):
                grp = 0
            try:
                sex = int(v.get("sex") or 0)
            except (TypeError, ValueError):
                sex = 0
            items.append({
                "id": rid,
                "char_id": cid,
                "name": name,
                "carrer": carrer,
                "res": str(v.get("res") or "").strip(),
                "icon": str(v.get("icon") or "").strip(),
                "group": grp,
                "sex": sex,
                "comment": str(v.get("comment") or "").strip(),
            })
        items.sort(key=lambda x: (x["group"], x["id"]))
        catalog = {"channel": ch, "count": len(items), "items": items}
        _atomic_write_json(CATALOG_PATH, catalog)
        return True, "已同步 %d 个官方角色（含变异体）" % len(items), load_catalog()
    except Exception as exc:
        return False, "同步角色库失败: %s" % exc, load_catalog()


def status() -> dict:
    cat = load_catalog()
    cfg = load_config()
    return {
        "config": cfg,
        "count": len(cat.get("items") or []),
        "custom_count": int(cat.get("custom_count") or 0),
        "channel": cat.get("channel") or "s994",
    }
