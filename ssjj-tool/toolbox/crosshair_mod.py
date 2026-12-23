# -*- coding: utf-8 -*-
"""Custom in-game crosshair configuration and image persistence.

State files live under ``%LOCALAPPDATA%\\ssjj-toolbox``:
  - ``crosshair_mod.json``      flat JSON config read & hot-reloaded by the battle payload
  - ``crosshair_custom.png``    normalized RGBA PNG copy for custom crosshair image mode
  - ``crosshair_scope.png``     normalized RGBA PNG copy for optional sniper scope override
"""
from __future__ import annotations

import json
import os
import re
from pathlib import Path

STATE_DIR = Path(os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")) / "ssjj-toolbox"
CONFIG_PATH = STATE_DIR / "crosshair_mod.json"
CUSTOM_IMAGE_PATH = STATE_DIR / "crosshair_custom.png"
SCOPE_IMAGE_PATH = STATE_DIR / "crosshair_scope.png"

VALID_MODES = ("cross", "t_shape", "dot", "circle", "image")
_HEX_COLOR_RE = re.compile(r"^#[0-9A-Fa-f]{6}$")

DEFAULTS = {
    "enabled": False,
    "mode": "cross",
    "preset": "classic_green",
    "color": "#00FF66",
    "alpha": 100,
    "length": 10,
    "thickness": 2,
    "gap": 4,
    "radius": 14,
    "center_dot": False,
    "dot_size": 2,
    "outline": True,
    "outline_thickness": 1,
    "outline_alpha": 85,
    "dynamic_spread": False,
    "spread_scale": 1.0,
    "hit_flash": True,
    "hit_color": "#FF3333",
    "image_path": "",
    "image_size": 48,
    "image_tint": False,
    "image_rotation": 0,
    "scope_enabled": False,
    "scope_image_path": "",
    "scope_alpha": 100,
}

PRESETS = (
    {
        "id": "classic_green",
        "name": "经典绿十字",
        "desc": "经典静态细十字 + 黑色描边",
        "values": {
            "mode": "cross",
            "color": "#00FF66",
            "alpha": 100,
            "length": 10,
            "thickness": 2,
            "gap": 4,
            "center_dot": False,
            "dot_size": 2,
            "outline": True,
            "outline_thickness": 1,
            "outline_alpha": 85,
            "dynamic_spread": False,
        },
    },
    {
        "id": "pro_cyan",
        "name": "职业青小十字",
        "desc": "紧凑高对比青色短十字，爆头线清晰",
        "values": {
            "mode": "cross",
            "color": "#00F0FF",
            "alpha": 100,
            "length": 6,
            "thickness": 2,
            "gap": 3,
            "center_dot": False,
            "dot_size": 2,
            "outline": True,
            "outline_thickness": 1,
            "outline_alpha": 90,
            "dynamic_spread": False,
        },
    },
    {
        "id": "t_headshot",
        "name": "T 形爆头准星",
        "desc": "去掉上臂不遮挡头部视野",
        "values": {
            "mode": "t_shape",
            "color": "#FFE600",
            "alpha": 100,
            "length": 8,
            "thickness": 2,
            "gap": 3,
            "center_dot": False,
            "dot_size": 2,
            "outline": True,
            "outline_thickness": 1,
            "outline_alpha": 85,
            "dynamic_spread": False,
        },
    },
    {
        "id": "red_dot",
        "name": "极简小红点",
        "desc": "单点聚焦，适合点射与步枪拉枪",
        "values": {
            "mode": "dot",
            "color": "#FF2E4D",
            "alpha": 100,
            "dot_size": 4,
            "center_dot": True,
            "outline": True,
            "outline_thickness": 1,
            "outline_alpha": 90,
            "dynamic_spread": False,
        },
    },
    {
        "id": "green_dot",
        "name": "翠绿精准点",
        "desc": "高亮翠绿中心点，低遮挡",
        "values": {
            "mode": "dot",
            "color": "#00FF66",
            "alpha": 100,
            "dot_size": 4,
            "center_dot": True,
            "outline": True,
            "outline_thickness": 1,
            "outline_alpha": 90,
            "dynamic_spread": False,
        },
    },
    {
        "id": "valorant_white",
        "name": "纯净白十字",
        "desc": "白十字 + 中心点 + 细黑描边",
        "values": {
            "mode": "cross",
            "color": "#FFFFFF",
            "alpha": 100,
            "length": 7,
            "thickness": 2,
            "gap": 3,
            "center_dot": True,
            "dot_size": 2,
            "outline": True,
            "outline_thickness": 1,
            "outline_alpha": 90,
            "dynamic_spread": False,
        },
    },
    {
        "id": "dynamic_classic",
        "name": "动态扩散十字",
        "desc": "跟随移动与射击实时扩张收缩",
        "values": {
            "mode": "cross",
            "color": "#00FF66",
            "alpha": 100,
            "length": 10,
            "thickness": 2,
            "gap": 4,
            "center_dot": False,
            "dot_size": 2,
            "outline": True,
            "outline_thickness": 1,
            "outline_alpha": 85,
            "dynamic_spread": True,
            "spread_scale": 1.0,
        },
    },
    {
        "id": "shotgun_circle",
        "name": "战术圆环",
        "desc": "抗锯齿圆环 + 中心点，适合霰弹与冲锋",
        "values": {
            "mode": "circle",
            "color": "#00E5FF",
            "alpha": 95,
            "radius": 14,
            "thickness": 2,
            "center_dot": True,
            "dot_size": 2,
            "outline": True,
            "outline_thickness": 1,
            "outline_alpha": 80,
            "dynamic_spread": True,
            "spread_scale": 1.0,
        },
    },
)

QUICK_COLORS = (
    ("翠绿", "#00FF66"),
    ("青色", "#00F0FF"),
    ("荧光黄", "#FFE600"),
    ("亮红", "#FF2E4D"),
    ("纯白", "#FFFFFF"),
    ("洋红", "#FF4DFF"),
)


def _clamp_int(value, lo, hi, fallback):
    try:
        v = int(round(float(value)))
    except (TypeError, ValueError):
        return fallback
    return max(lo, min(hi, v))


def _clamp_float(value, lo, hi, fallback):
    try:
        v = float(value)
    except (TypeError, ValueError):
        return fallback
    if v != v:  # NaN
        return fallback
    return round(max(lo, min(hi, v)), 2)


def _norm_color(value, fallback):
    s = str(value or "").strip()
    if s and not s.startswith("#") and len(s) == 6:
        s = "#" + s
    if _HEX_COLOR_RE.match(s):
        return s.upper()
    return fallback


def _norm_path(value):
    s = str(value or "").strip()
    return s[:512]


def normalize(raw):
    """Return a clean, range-validated config dictionary."""
    src = raw if isinstance(raw, dict) else {}
    out = dict(DEFAULTS)

    out["enabled"] = bool(src.get("enabled", DEFAULTS["enabled"]))
    mode = str(src.get("mode", DEFAULTS["mode"]) or "").strip().lower()
    out["mode"] = mode if mode in VALID_MODES else DEFAULTS["mode"]
    out["preset"] = str(src.get("preset", DEFAULTS["preset"]) or "").strip()[:48]
    out["color"] = _norm_color(src.get("color"), DEFAULTS["color"])
    out["alpha"] = _clamp_int(src.get("alpha", DEFAULTS["alpha"]), 10, 100, DEFAULTS["alpha"])
    out["length"] = _clamp_int(src.get("length", DEFAULTS["length"]), 2, 40, DEFAULTS["length"])
    out["thickness"] = _clamp_int(src.get("thickness", DEFAULTS["thickness"]), 1, 12, DEFAULTS["thickness"])
    out["gap"] = _clamp_int(src.get("gap", DEFAULTS["gap"]), 0, 32, DEFAULTS["gap"])
    out["radius"] = _clamp_int(src.get("radius", DEFAULTS["radius"]), 4, 48, DEFAULTS["radius"])
    out["center_dot"] = bool(src.get("center_dot", DEFAULTS["center_dot"]))
    out["dot_size"] = _clamp_int(src.get("dot_size", DEFAULTS["dot_size"]), 1, 12, DEFAULTS["dot_size"])
    out["outline"] = bool(src.get("outline", DEFAULTS["outline"]))
    out["outline_thickness"] = _clamp_int(
        src.get("outline_thickness", DEFAULTS["outline_thickness"]), 1, 4, DEFAULTS["outline_thickness"]
    )
    out["outline_alpha"] = _clamp_int(
        src.get("outline_alpha", DEFAULTS["outline_alpha"]), 0, 100, DEFAULTS["outline_alpha"]
    )
    out["dynamic_spread"] = bool(src.get("dynamic_spread", DEFAULTS["dynamic_spread"]))
    out["spread_scale"] = _clamp_float(
        src.get("spread_scale", DEFAULTS["spread_scale"]), 0.2, 3.0, DEFAULTS["spread_scale"]
    )
    out["hit_flash"] = bool(src.get("hit_flash", DEFAULTS["hit_flash"]))
    out["hit_color"] = _norm_color(src.get("hit_color"), DEFAULTS["hit_color"])
    out["image_path"] = _norm_path(src.get("image_path"))
    out["image_size"] = _clamp_int(src.get("image_size", DEFAULTS["image_size"]), 12, 256, DEFAULTS["image_size"])
    out["image_tint"] = bool(src.get("image_tint", DEFAULTS["image_tint"]))
    out["image_rotation"] = _clamp_int(
        src.get("image_rotation", DEFAULTS["image_rotation"]), 0, 359, DEFAULTS["image_rotation"]
    )
    out["scope_enabled"] = bool(src.get("scope_enabled", DEFAULTS["scope_enabled"]))
    out["scope_image_path"] = _norm_path(src.get("scope_image_path"))
    out["scope_alpha"] = _clamp_int(
        src.get("scope_alpha", DEFAULTS["scope_alpha"]), 10, 100, DEFAULTS["scope_alpha"]
    )
    return out


def _atomic_write_json(path: Path, data: dict):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, path)


def load():
    """Load crosshair configuration, returning validated defaults on missing/corrupt files."""
    try:
        if CONFIG_PATH.is_file():
            raw = json.loads(CONFIG_PATH.read_text(encoding="utf-8-sig"))
            return normalize(raw)
    except (OSError, ValueError):
        pass
    return dict(DEFAULTS)


def save(cfg):
    """Validate and atomically persist crosshair configuration."""
    clean = normalize(cfg)
    _atomic_write_json(CONFIG_PATH, clean)
    return clean


def reset():
    """Reset configuration to defaults (disabled) while preserving imported image files if cleared separately."""
    clean = dict(DEFAULTS)
    _atomic_write_json(CONFIG_PATH, clean)
    return clean


def apply_preset(preset_id, current=None):
    """Apply a preset's values onto current config and return the merged (unsaved) dict."""
    base = normalize(current if current is not None else load())
    for item in PRESETS:
        if item["id"] == preset_id:
            merged = dict(base)
            merged.update(item["values"])
            merged["preset"] = preset_id
            return normalize(merged)
    raise ValueError("未知的准星预设：%s" % preset_id)


def _target_image_path(kind: str) -> Path:
    if kind == "scope":
        return SCOPE_IMAGE_PATH
    if kind == "main":
        return CUSTOM_IMAGE_PATH
    raise ValueError("未知图片类型：%s" % kind)


def import_image(src_path: str, kind: str = "main") -> dict:
    """Validate and copy a user-selected image into local appdata as normalized RGBA PNG."""
    src = Path(str(src_path or "").strip())
    if not src.is_file():
        return {"ok": False, "error": "找不到所选图片文件：%s" % src}

    dst = _target_image_path(kind)
    max_w, max_h = (1920, 1080) if kind == "scope" else (512, 512)
    dst.parent.mkdir(parents=True, exist_ok=True)
    tmp = dst.with_suffix(".png.tmp")

    width = 0
    height = 0
    try:
        from PIL import Image
        with Image.open(src) as im:
            im = im.convert("RGBA")
            if im.width > max_w or im.height > max_h:
                im.thumbnail((max_w, max_h), Image.Resampling.LANCZOS)
            width, height = im.size
            im.save(tmp, format="PNG", optimize=True)
        os.replace(tmp, dst)
    except Exception as exc:
        try:
            if tmp.exists():
                tmp.unlink()
        except OSError:
            pass
        return {"ok": False, "error": "图片解码或转换失败：%s" % exc}

    cfg = load()
    if kind == "scope":
        cfg["scope_image_path"] = str(dst)
        cfg["scope_enabled"] = True
    else:
        cfg["image_path"] = str(dst)
        cfg["mode"] = "image"
        cfg["preset"] = "custom_image"
    saved = save(cfg)
    return {
        "ok": True,
        "path": str(dst),
        "width": width,
        "height": height,
        "config": saved,
    }


def clear_image(kind: str = "main") -> dict:
    """Remove imported image reference (and delete cached copy if inside STATE_DIR)."""
    dst = _target_image_path(kind)
    try:
        if dst.is_file():
            dst.unlink()
    except OSError:
        pass
    cfg = load()
    if kind == "scope":
        cfg["scope_image_path"] = ""
        cfg["scope_enabled"] = False
    else:
        cfg["image_path"] = ""
        if cfg["mode"] == "image":
            cfg["mode"] = "cross"
    return save(cfg)
