# -*- coding: utf-8 -*-
"""自定义喷漆后端：将任意本地图片转换为 Unity 喷漆贴图并写入本地配置。

数据位置（%LOCALAPPDATA%\\ssjj-toolbox\\）：
  - custom_spray.json      配置与元数据（C# 载荷热加载）
  - custom_spray.png       处理后的 RGBA PNG（供局内 ImageConversion.LoadImage 直接读取）
  - custom_spray_src.png   无损保留的源图（调整比例 / 不透明度 / 清晰度时无损重绘）

纯客户端本地渲染替换，零上行网络包。
"""
from __future__ import annotations

import json
import os
import time
from pathlib import Path

from PIL import Image, ImageOps

STATE_DIR = Path(os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")) / "ssjj-toolbox"
CONFIG_PATH = STATE_DIR / "custom_spray.json"
IMAGE_PATH = STATE_DIR / "custom_spray.png"
SOURCE_BACKUP_PATH = STATE_DIR / "custom_spray_src.png"

ALLOWED_EXTS = (".png", ".jpg", ".jpeg", ".bmp", ".webp", ".gif")
VALID_RESOLUTIONS = (256, 512, 1024)
MAX_SOURCE_BYTES = 32 * 1024 * 1024  # 32 MB safety limit

DEFAULTS = {
    "enabled": False,
    "image_path": "",
    "source_name": "",
    "self_only": True,
    "hide_name": False,
    "keep_aspect": True,
    "opacity": 100,
    "resolution": 512,
    "updated_at": 0,
}


def _atomic_write_json(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(str(tmp), str(path))


def _clamp_opacity(value) -> int:
    try:
        v = int(round(float(value)))
    except (TypeError, ValueError):
        return 100
    return max(20, min(100, v))


def _clamp_resolution(value) -> int:
    try:
        v = int(value)
    except (TypeError, ValueError):
        return 512
    return v if v in VALID_RESOLUTIONS else 512


def load() -> dict:
    """读取自定义喷漆配置（带安全默认值与文件存在性校验）。"""
    state = dict(DEFAULTS)
    try:
        if CONFIG_PATH.is_file():
            raw = json.loads(CONFIG_PATH.read_text(encoding="utf-8-sig"))
            if isinstance(raw, dict):
                state["enabled"] = bool(raw.get("enabled", False))
                state["source_name"] = str(raw.get("source_name") or "").strip()
                state["self_only"] = bool(raw.get("self_only", True))
                state["hide_name"] = bool(raw.get("hide_name", False))
                state["keep_aspect"] = bool(raw.get("keep_aspect", True))
                state["opacity"] = _clamp_opacity(raw.get("opacity", 100))
                state["resolution"] = _clamp_resolution(raw.get("resolution", 512))
                try:
                    state["updated_at"] = int(raw.get("updated_at") or 0)
                except (TypeError, ValueError):
                    state["updated_at"] = 0
                raw_path = str(raw.get("image_path") or "").strip()
                if raw_path and Path(raw_path).is_file():
                    state["image_path"] = raw_path
                elif IMAGE_PATH.is_file():
                    state["image_path"] = str(IMAGE_PATH)
    except (OSError, ValueError):
        pass
    if not state["image_path"] and IMAGE_PATH.is_file():
        state["image_path"] = str(IMAGE_PATH)
    state["has_image"] = bool(state["image_path"] and Path(state["image_path"]).is_file())
    return state


def _render_spray_png(
    src_img: Image.Image,
    out_path: Path,
    *,
    resolution: int = 512,
    keep_aspect: bool = True,
    opacity: int = 100,
) -> tuple[int, int]:
    """将源图规范化为带 2px 透明防溢边的正方形 RGBA PNG。"""
    res = _clamp_resolution(resolution)
    op = _clamp_opacity(opacity)
    rgba = ImageOps.exif_transpose(src_img).convert("RGBA")
    sw, sh = rgba.size
    if sw <= 0 or sh <= 0:
        raise ValueError("图片尺寸无效")

    # 四周留 2px 透明安全边距，确保 Unity TextureWrapMode.Clamp 在墙面投影边缘绝不拉丝
    pad = 2
    inner = max(16, res - pad * 2)
    resample = getattr(Image, "Resampling", Image).LANCZOS

    if keep_aspect:
        scale = min(inner / float(sw), inner / float(sh))
        nw = max(1, int(round(sw * scale)))
        nh = max(1, int(round(sh * scale)))
        fitted = rgba.resize((nw, nh), resample)
        canvas = Image.new("RGBA", (res, res), (0, 0, 0, 0))
        ox = (res - nw) // 2
        oy = (res - nh) // 2
        canvas.paste(fitted, (ox, oy), fitted)
    else:
        fitted = rgba.resize((inner, inner), resample)
        canvas = Image.new("RGBA", (res, res), (0, 0, 0, 0))
        canvas.paste(fitted, (pad, pad), fitted)

    if op < 100:
        factor = op / 100.0
        r, g, b, a = canvas.split()
        a = a.point(lambda px: int(round(px * factor)))
        canvas = Image.merge("RGBA", (r, g, b, a))

    out_path.parent.mkdir(parents=True, exist_ok=True)
    tmp = out_path.with_suffix(".png.tmp")
    canvas.save(str(tmp), format="PNG", optimize=True)
    os.replace(str(tmp), str(out_path))
    return res, res


def import_image(
    src_path: str | Path,
    *,
    keep_aspect: bool | None = None,
    opacity: int | None = None,
    resolution: int | None = None,
    auto_enable: bool = True,
) -> tuple[bool, str, dict]:
    """导入任意本地图片并生成可被局内直接加载的自定义喷漆 PNG。"""
    p = Path(str(src_path or "").strip())
    if not p.is_file():
        return False, "找不到图片文件：%s" % p, load()
    ext = p.suffix.lower()
    if ext not in ALLOWED_EXTS:
        return False, "不支持的图片格式（%s），请选择 PNG / JPG / WEBP / BMP / GIF" % (ext or "无扩展名"), load()
    try:
        if p.stat().st_size > MAX_SOURCE_BYTES:
            return False, "图片文件过大（上限 32 MB）", load()
    except OSError as exc:
        return False, "无法读取图片：%s" % exc, load()

    cur = load()
    use_aspect = cur["keep_aspect"] if keep_aspect is None else bool(keep_aspect)
    use_opacity = cur["opacity"] if opacity is None else _clamp_opacity(opacity)
    use_res = cur["resolution"] if resolution is None else _clamp_resolution(resolution)

    try:
        STATE_DIR.mkdir(parents=True, exist_ok=True)
        with Image.open(str(p)) as im:
            im.seek(0)
            norm = ImageOps.exif_transpose(im).convert("RGBA")
            # 备份无损源图，方便后续切换比例/透明度/清晰度时无损重绘
            src_tmp = SOURCE_BACKUP_PATH.with_suffix(".png.tmp")
            norm.save(str(src_tmp), format="PNG")
            os.replace(str(src_tmp), str(SOURCE_BACKUP_PATH))
            w, h = _render_spray_png(
                norm, IMAGE_PATH,
                resolution=use_res,
                keep_aspect=use_aspect,
                opacity=use_opacity,
            )
    except Exception as exc:
        return False, "解析或转换图片失败：%s" % exc, load()

    now = int(time.time())
    saved = {
        "enabled": True if auto_enable else cur["enabled"],
        "image_path": str(IMAGE_PATH),
        "source_name": p.name,
        "self_only": cur["self_only"],
        "hide_name": cur["hide_name"],
        "keep_aspect": use_aspect,
        "opacity": use_opacity,
        "resolution": use_res,
        "updated_at": now,
    }
    try:
        _atomic_write_json(CONFIG_PATH, saved)
    except OSError as exc:
        return False, "保存喷漆配置失败：%s" % exc, load()

    saved["has_image"] = True
    return True, "已导入喷漆「%s」（%dx%d RGBA）" % (p.name, w, h), saved


def update_options(
    *,
    enabled: bool | None = None,
    self_only: bool | None = None,
    hide_name: bool | None = None,
    keep_aspect: bool | None = None,
    opacity: int | None = None,
    resolution: int | None = None,
) -> tuple[bool, str, dict]:
    """更新喷漆开关或渲染参数；比例/透明度/清晰度变化时自动从源图无损重绘。"""
    cur = load()
    need_rerender = False

    if enabled is not None:
        cur["enabled"] = bool(enabled)
    if self_only is not None:
        cur["self_only"] = bool(self_only)
    if hide_name is not None:
        cur["hide_name"] = bool(hide_name)
    if keep_aspect is not None and bool(keep_aspect) != cur["keep_aspect"]:
        cur["keep_aspect"] = bool(keep_aspect)
        need_rerender = True
    if opacity is not None:
        op = _clamp_opacity(opacity)
        if op != cur["opacity"]:
            cur["opacity"] = op
            need_rerender = True
    if resolution is not None:
        res = _clamp_resolution(resolution)
        if res != cur["resolution"]:
            cur["resolution"] = res
            need_rerender = True

    if need_rerender:
        src_file = SOURCE_BACKUP_PATH if SOURCE_BACKUP_PATH.is_file() else (
            Path(cur["image_path"]) if cur.get("image_path") and Path(cur["image_path"]).is_file() else None
        )
        if src_file is not None:
            try:
                with Image.open(str(src_file)) as im:
                    _render_spray_png(
                        im, IMAGE_PATH,
                        resolution=cur["resolution"],
                        keep_aspect=cur["keep_aspect"],
                        opacity=cur["opacity"],
                    )
                cur["image_path"] = str(IMAGE_PATH)
            except Exception as exc:
                return False, "重绘喷漆图片失败：%s" % exc, load()

    cur["updated_at"] = int(time.time())
    payload = {k: cur[k] for k in DEFAULTS}
    try:
        _atomic_write_json(CONFIG_PATH, payload)
    except OSError as exc:
        return False, "保存喷漆配置失败：%s" % exc, load()

    cur["has_image"] = bool(cur.get("image_path") and Path(cur["image_path"]).is_file())
    return True, "喷漆设置已保存", cur


def clear() -> tuple[bool, str, dict]:
    """清除自定义喷漆图片并关闭开关。"""
    for fp in (IMAGE_PATH, SOURCE_BACKUP_PATH):
        try:
            if fp.is_file():
                fp.unlink()
        except OSError:
            pass
    state = dict(DEFAULTS)
    state["updated_at"] = int(time.time())
    try:
        _atomic_write_json(CONFIG_PATH, state)
    except OSError as exc:
        return False, "重置喷漆配置失败：%s" % exc, load()
    state["has_image"] = False
    return True, "已清除自定义喷漆并恢复游戏默认喷漆", state


def set_image_from_url(url: str, *, auto_enable: bool = True) -> tuple[bool, str, dict]:
    """从图片直链或 API 接口拉取并应用自定义喷漆图片。"""
    import io
    import tempfile
    try:
        try:
            import bg_mod
        except ModuleNotFoundError:
            from toolbox import bg_mod
        raw = bg_mod.download_image_bytes(url)
        with Image.open(io.BytesIO(raw)) as im:
            im.load()
        with tempfile.NamedTemporaryFile(suffix=".png", delete=False) as tf:
            tmp_path = Path(tf.name)
        try:
            with Image.open(io.BytesIO(raw)) as im:
                im.convert("RGBA").save(str(tmp_path), format="PNG")
            ok, msg, st = set_image(tmp_path, auto_enable=auto_enable)
        finally:
            try:
                tmp_path.unlink()
            except OSError:
                pass
        if ok:
            st["source_name"] = str(url).strip()
            payload = {k: st[k] for k in DEFAULTS}
            _atomic_write_json(CONFIG_PATH, payload)
            return True, "已从接口更新自定义喷漆图片", st
        return ok, msg, st
    except Exception as exc:
        return False, "拉取喷漆图片失败：%s" % exc, load()
