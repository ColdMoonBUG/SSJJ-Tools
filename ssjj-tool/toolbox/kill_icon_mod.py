# -*- coding: utf-8 -*-
"""击杀图标全解锁 / 官方图标图库拉取（含真实 ATF->PNG 预览图） / 自定义击杀图标（与官方图标统一入库、按槽位独立选用）。

数据位置（%LOCALAPPDATA%\\ssjj-toolbox\\）：
  - kill_icon_mod.json         启用开关与 4 个槽位（normal/headshot/knife/special）当前选中的图标 code
  - kill_icon_catalog.json     从 4399 CDN 解析的官方 kill_icon 全表（244 款）+ sign MD5 映射
  - kill_icon_cache\\*.png      解码缓存后的官方真实 RGBA PNG 预览图
  - custom_kill_icons.json     用户上传的自定义击杀图标元数据列表
  - custom_kill_icons\\*.png    规范化后的自定义 256x256 RGBA PNG 图标
"""
from __future__ import annotations

import json
import lzma
import os
import re
import shutil
import subprocess
import tempfile
import time
import urllib.request
import zlib
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any

from PIL import Image, ImageOps

STATE_DIR = Path(os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")) / "ssjj-toolbox"
CONFIG_PATH = STATE_DIR / "kill_icon_mod.json"
CATALOG_PATH = STATE_DIR / "kill_icon_catalog.json"
PREVIEW_DIR = STATE_DIR / "kill_icon_cache"
CUSTOM_DIR = STATE_DIR / "custom_kill_icons"
CUSTOM_LIST_PATH = STATE_DIR / "custom_kill_icons.json"
# 兼容旧版单图路径
CUSTOM_IMAGE_PATH = STATE_DIR / "custom_kill_icon.png"

# 随包内置的兜底目录（离线打开也能看到全量列表）
BUNDLED_CATALOG_PATH = Path(__file__).resolve().parent.parent / "data" / "kill_icon_catalog.json"

ALLOWED_EXTS = (".png", ".jpg", ".jpeg", ".bmp", ".webp", ".gif")
MAX_SOURCE_BYTES = 32 * 1024 * 1024
SLOTS = ("normal", "headshot", "knife", "special")

KIND_LABELS = {
    "1": "普通击杀",
    "2": "爆头击杀",
    "3": "近战击杀",
    "4": "特殊击杀",
    "1|2|3|4": "全类型通用",
}

QUALITY_LABELS = {
    1: "精良",
    2: "卓越",
    3: "英雄",
    4: "传奇",
}

DEFAULTS = {
    "enabled": False,
    "normal": "",
    "headshot": "",
    "knife": "",
    "special": "",
    "custom_paths": {},
    "updated_at": 0,
}

_UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"}
_PREFERRED_FRAMES = (
    "selfKill5.atf", "selfKill4.atf", "selfKill6.atf",
    "selfKill3.atf", "selfKill2.atf", "selfKill1.atf", "selfKill0.atf",
)
_SIGN_ENTRY_RE = re.compile(
    r'sign="([0-9a-f]{32})"\s+name="ui/GameGUIRes/halfLoadedRes/selfKill/([^/]+)/([^"]+)"',
    re.IGNORECASE,
)


def _atomic_write_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(str(tmp), str(path))


def _read_json(path: Path) -> Any:
    try:
        if path.is_file():
            return json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        pass
    return None


def is_custom_code(code: str) -> bool:
    return str(code or "").strip().lower().startswith("custom_")


def load_custom_items() -> list[dict[str, Any]]:
    """读取用户已上传的自定义击杀图标列表（自动过滤已删除文件）。"""
    raw = _read_json(CUSTOM_LIST_PATH)
    items: list[dict[str, Any]] = []
    if isinstance(raw, list):
        for entry in raw:
            if not isinstance(entry, dict):
                continue
            code = str(entry.get("code") or "").strip()
            if not code:
                continue
            fp = Path(str(entry.get("path") or ""))
            if not fp.is_file():
                fp = CUSTOM_DIR / ("%s.png" % code)
            if not fp.is_file():
                continue
            items.append({
                "id": int(entry.get("id") or 0),
                "code": code,
                "name": str(entry.get("name") or code).strip(),
                "kind": "1|2|3|4",
                "kind_label": "自定义（通用）",
                "quality": 4,
                "quality_label": "自定义",
                "weapon": "",
                "is_for_all": True,
                "is_custom": True,
                "path": str(fp),
                "preview_url": "",
                "has_preview": True,
                "created_at": int(entry.get("created_at") or 0),
            })
    return items


def _save_custom_items(items: list[dict[str, Any]]) -> None:
    stripped = [
        {
            "id": it.get("id", 0),
            "code": it.get("code", ""),
            "name": it.get("name", ""),
            "path": it.get("path", ""),
            "created_at": it.get("created_at", 0),
        }
        for it in items
    ]
    _atomic_write_json(CUSTOM_LIST_PATH, stripped)


def _custom_paths_map() -> dict[str, str]:
    return {it["code"]: it["path"] for it in load_custom_items()}


def load() -> dict:
    state = dict(DEFAULTS)
    state["custom_paths"] = _custom_paths_map()
    raw = _read_json(CONFIG_PATH)
    if isinstance(raw, dict):
        state["enabled"] = bool(raw.get("enabled", False))
        for slot in SLOTS:
            state[slot] = str(raw.get(slot) or "").strip()
        try:
            state["updated_at"] = int(raw.get("updated_at") or 0)
        except (TypeError, ValueError):
            state["updated_at"] = 0
    return state


def save_options(**kwargs) -> tuple[bool, str, dict]:
    cur = load()
    for key in ("enabled",) + SLOTS:
        if key in kwargs and kwargs[key] is not None:
            if key == "enabled":
                cur[key] = bool(kwargs[key])
            else:
                cur[key] = str(kwargs[key]).strip()
    cur["custom_paths"] = _custom_paths_map()
    cur["updated_at"] = int(time.time())
    payload = {k: cur[k] for k in DEFAULTS}
    try:
        _atomic_write_json(CONFIG_PATH, payload)
    except OSError as exc:
        return False, "保存击杀图标设置失败：%s" % exc, load()
    return True, "击杀图标设置已保存", cur


def import_custom_image(
    src_path: str | Path,
    *,
    name: str | None = None,
    slot: str | None = None,
    auto_enable: bool = True,
) -> tuple[bool, str, dict, dict | None]:
    """将任意本地图片规范化为 256x256 RGBA PNG 并加入统一图库（可选直接装备到指定槽位）。

    返回 (ok, msg, config_state, created_item)
    """
    p = Path(str(src_path or "").strip())
    if not p.is_file():
        return False, "找不到图片文件：%s" % p, load(), None
    ext = p.suffix.lower()
    if ext not in ALLOWED_EXTS:
        return False, "不支持的图片格式（%s），请选择 PNG / JPG / WEBP / BMP / GIF" % (ext or "无扩展名"), load(), None
    try:
        if p.stat().st_size > MAX_SOURCE_BYTES:
            return False, "图片文件过大（上限 32 MB）", load(), None
    except OSError as exc:
        return False, "无法读取图片：%s" % exc, load(), None

    now = int(time.time())
    now_ms = int(time.time() * 1000)
    code = "custom_%x" % (now_ms & 0xFFFFFFFFFFFF)
    disp_name = (str(name or "").strip() or p.stem).strip()[:32] or code
    dst = CUSTOM_DIR / ("%s.png" % code)

    try:
        CUSTOM_DIR.mkdir(parents=True, exist_ok=True)
        with Image.open(str(p)) as im:
            im.seek(0)
            rgba = ImageOps.exif_transpose(im).convert("RGBA")
            sw, sh = rgba.size
            if sw <= 0 or sh <= 0:
                return False, "图片尺寸无效", load(), None
            target = 256
            pad = 4
            inner = target - pad * 2
            resample = getattr(Image, "Resampling", Image).LANCZOS
            scale = min(inner / float(sw), inner / float(sh))
            nw = max(1, int(round(sw * scale)))
            nh = max(1, int(round(sh * scale)))
            fitted = rgba.resize((nw, nh), resample)
            canvas = Image.new("RGBA", (target, target), (0, 0, 0, 0))
            canvas.paste(fitted, ((target - nw) // 2, (target - nh) // 2), fitted)
            tmp = dst.with_suffix(".png.tmp")
            canvas.save(str(tmp), format="PNG", optimize=True)
            os.replace(str(tmp), str(dst))
    except Exception as exc:
        return False, "解析或转换图片失败：%s" % exc, load(), None

    item = {
        "id": now_ms,
        "code": code,
        "name": disp_name,
        "kind": "1|2|3|4",
        "kind_label": "自定义（通用）",
        "quality": 4,
        "quality_label": "自定义",
        "weapon": "",
        "is_for_all": True,
        "is_custom": True,
        "path": str(dst),
        "preview_url": "",
        "has_preview": True,
        "created_at": now,
    }
    items = load_custom_items()
    items.insert(0, item)
    _save_custom_items(items)

    cur = load()
    cur["custom_paths"] = {it["code"]: it["path"] for it in items}
    if slot and slot in SLOTS:
        cur[slot] = code
    if auto_enable:
        cur["enabled"] = True
    cur["updated_at"] = now
    payload = {k: cur[k] for k in DEFAULTS}
    try:
        _atomic_write_json(CONFIG_PATH, payload)
    except OSError as exc:
        return False, "保存击杀图标配置失败：%s" % exc, load(), item

    slot_label = {"normal": "普通击杀", "headshot": "爆头击杀", "knife": "近战击杀", "special": "特殊击杀"}.get(slot or "", "")
    if slot_label:
        msg = "已上传「%s」到图库并装备到%s" % (disp_name, slot_label)
    else:
        msg = "已上传「%s」到击杀图标图库，可点击装备到任意槽位" % disp_name
    return True, msg, cur, item


def upload_custom_from_url(
    url: str,
    slot: str | None = None,
    *,
    name: str = "",
    auto_enable: bool = True,
) -> tuple[bool, str, dict, dict | None]:
    """从图片直链或 API 接口拉取第三方击杀图标并导入统一图库。"""
    import io
    import tempfile
    try:
        try:
            import bg_mod
        except ModuleNotFoundError:
            from toolbox import bg_mod
        raw = bg_mod.download_image_bytes(url)
        with tempfile.NamedTemporaryFile(suffix=".png", delete=False) as tf:
            tmp_path = Path(tf.name)
        try:
            with Image.open(io.BytesIO(raw)) as im:
                im.convert("RGBA").save(str(tmp_path), format="PNG")
            return import_custom_image(tmp_path, slot=slot, name=name or "接口图标", auto_enable=auto_enable)
        finally:
            try:
                tmp_path.unlink()
            except OSError:
                pass
    except Exception as exc:
        return False, "拉取击杀图标失败：%s" % exc, load(), None


def delete_custom_image(code: str) -> tuple[bool, str, dict]:
    """从图库中删除指定自定义击杀图标，并清空引用它的槽位。"""
    target = str(code or "").strip()
    if not is_custom_code(target):
        return False, "只能删除自定义上传的击杀图标", load()

    items = load_custom_items()
    kept = []
    removed = None
    for it in items:
        if it["code"] == target:
            removed = it
            try:
                fp = Path(it["path"])
                if fp.is_file():
                    fp.unlink()
            except OSError:
                pass
        else:
            kept.append(it)
    _save_custom_items(kept)

    cur = load()
    for slot in SLOTS:
        if cur.get(slot) == target:
            cur[slot] = ""
    cur["custom_paths"] = {it["code"]: it["path"] for it in kept}
    cur["updated_at"] = int(time.time())
    payload = {k: cur[k] for k in DEFAULTS}
    try:
        _atomic_write_json(CONFIG_PATH, payload)
    except OSError as exc:
        return False, "保存击杀图标配置失败：%s" % exc, load()
    if removed:
        return True, "已删除自定义击杀图标「%s」" % removed["name"], cur
    return False, "未找到该自定义击杀图标", cur


def preview_path(code_name: str) -> Path:
    safe = re.sub(r"[^A-Za-z0-9_.-]+", "_", str(code_name or "").strip())
    if is_custom_code(safe):
        return CUSTOM_DIR / ("%s.png" % safe)
    return PREVIEW_DIR / ("%s.png" % safe)


def load_catalog() -> dict:
    """读取统一图库（自定义上传图标置顶 + 官方 kill_icon 全表）。"""
    official = None
    for fp in (CATALOG_PATH, BUNDLED_CATALOG_PATH):
        d = _read_json(fp)
        if isinstance(d, dict) and d.get("items"):
            official = d
            break
    if official is None:
        official = {
            "channel": "s994",
            "base_url": "https://cdn.4399ssjj.com/s994/",
            "items": [],
            "updated_at": 0,
        }
    custom_items = load_custom_items()
    official_items = list(official.get("items") or [])
    merged = custom_items + official_items
    out = dict(official)
    out["items"] = merged
    out["count"] = len(merged)
    out["custom_count"] = len(custom_items)
    out["official_count"] = len(official_items)
    return out


def _http_get(url: str, timeout: float = 15.0) -> bytes:
    req = urllib.request.Request(url, headers=_UA)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read()


def _load_sign_selfkill_map(channel: str = "s994") -> tuple[str, dict[str, dict[str, str]]]:
    base_url = "https://cdn.4399ssjj.com/%s/" % ("s3" if channel == "s3" else "s994")
    sign_txt = ""
    cache_candidates = [
        Path(__file__).resolve().parent.parent / "_local" / "lobby_res_cache",
    ]
    try:
        import ssjj_paths
        if getattr(ssjj_paths, "CACHE_DIR", None):
            cache_candidates.insert(0, Path(ssjj_paths.CACHE_DIR))
    except Exception:
        pass
    for root in cache_candidates:
        if not root or not root.is_dir():
            continue
        best = None
        best_mtime = -1.0
        for p in root.rglob("sign_*.xml"):
            try:
                sz = p.stat().st_size
                mt = p.stat().st_mtime
                if sz > 500_000 and mt > best_mtime:
                    best = p
                    best_mtime = mt
            except OSError:
                continue
        if best is not None:
            try:
                sign_txt = best.read_text(encoding="utf-8", errors="ignore")
                break
            except OSError:
                pass

    if not sign_txt:
        try:
            for ch_try in (channel, "s3", "s4"):
                hc_url = "https://cdn.4399ssjj.com/%s/config/hall_config.xml" % ch_try
                hc_txt = _http_get(hc_url, timeout=10.0).decode("utf-8", "ignore")
                m = re.search(r"sign_[0-9a-f]{32}\.xml", hc_txt)
                if m:
                    s_url = "https://cdn.4399ssjj.com/%s/resources/%s" % (ch_try, m.group(0))
                    sign_txt = _http_get(s_url, timeout=20.0).decode("utf-8", "ignore")
                    if "selfKill/" in sign_txt:
                        base_url = "https://cdn.4399ssjj.com/%s/" % ch_try
                        break
        except Exception:
            pass

    mapping: dict[str, dict[str, str]] = {}
    if sign_txt:
        for md5, code, fname in _SIGN_ENTRY_RE.findall(sign_txt):
            if fname.lower().endswith(".atf"):
                mapping.setdefault(code, {})[fname] = md5
    return base_url, mapping


def sync_catalog(channel: str = "s994") -> tuple[bool, str, dict]:
    """从 4399 CDN 实时拉取 kill_icon 全表（244 款）并关联 selfKill ATF 预览图 MD5。"""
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
        ki_table = data.get("kill_icon") if isinstance(data, dict) else None
        if not isinstance(ki_table, dict) or not ki_table:
            return False, "GameDataBin 中未找到 kill_icon 表", load_catalog()

        sign_base, sign_map = _load_sign_selfkill_map(ch)

        items = []
        for raw_id, entry in ki_table.items():
            if not isinstance(entry, dict):
                continue
            code = str(entry.get("codeName") or "").strip()
            name = str(entry.get("name") or code).strip()
            if not code:
                continue
            try:
                iid = int(entry.get("id") or raw_id)
            except (TypeError, ValueError):
                iid = 0
            try:
                qual = int(entry.get("qualityLv") or 1)
            except (TypeError, ValueError):
                qual = 1
            kind = str(entry.get("kind") or "1").strip()
            frames = sign_map.get(code) or {}
            pick_frame = ""
            pick_md5 = ""
            for cand in _PREFERRED_FRAMES:
                if cand in frames:
                    pick_frame = cand
                    pick_md5 = frames[cand]
                    break
            if not pick_frame and frames:
                pick_frame = sorted(frames.keys())[len(frames) // 2]
                pick_md5 = frames[pick_frame]

            preview_url = ""
            if pick_frame and pick_md5:
                stem, ext = pick_frame.rsplit(".", 1)
                preview_url = "%sresources/ui/GameGUIRes/halfLoadedRes/selfKill/%s/%s_%s.%s" % (
                    sign_base, code, stem, pick_md5, ext,
                )

            items.append({
                "id": iid,
                "code": code,
                "name": name,
                "kind": kind,
                "kind_label": KIND_LABELS.get(kind, "特殊击杀"),
                "quality": qual,
                "quality_label": QUALITY_LABELS.get(qual, "普通"),
                "weapon": str(entry.get("weapon") or "").strip(),
                "is_for_all": bool(entry.get("isForAll")),
                "preview_url": preview_url,
                "has_preview": preview_path(code).is_file(),
            })

        items.sort(key=lambda x: (-x["quality"], -x["id"]))
        catalog = {
            "channel": ch,
            "base_url": sign_base,
            "count": len(items),
            "with_url": sum(1 for x in items if x["preview_url"]),
            "updated_at": int(time.time()),
            "items": items,
        }
        _atomic_write_json(CATALOG_PATH, catalog)
        return True, "已同步 %d 款官方击杀图标（可拉取预览图 %d 款）" % (len(items), catalog["with_url"]), load_catalog()
    except Exception as exc:
        return False, "拉取官方击杀图标目录失败：%s" % exc, load_catalog()


def _parse_atf_bc3_chunks(raw: bytes) -> tuple[int, int, bytes, bytes, bytes, bytes] | None:
    if len(raw) < 16 or raw[:3] != b"ATF":
        return None
    fmt = raw[6]
    if fmt not in (4, 5):
        return None
    w = 1 << raw[7]
    h = 1 << raw[8]
    if w <= 0 or h <= 0 or w > 2048 or h > 2048:
        return None
    pos = 10
    chunks: list[bytes] = []
    for _ in range(4):
        if pos + 3 > len(raw):
            return None
        ln = int.from_bytes(raw[pos:pos + 3], "big")
        pos += 3
        if ln <= 0 or pos + ln > len(raw):
            return None
        chunks.append(raw[pos:pos + ln])
        pos += ln
    return w, h, chunks[0], chunks[1], chunks[2], chunks[3]


def _dec_lzma_raw(buf: bytes) -> bytes:
    props = buf[0]
    lc = props % 9
    rem = props // 9
    lp = rem % 5
    pb = rem // 5
    dict_sz = int.from_bytes(buf[1:5], "little")
    dec = lzma.LZMADecompressor(
        lzma.FORMAT_RAW,
        filters=[{"id": lzma.FILTER_LZMA1, "lc": lc, "lp": lp, "pb": pb, "dict_size": dict_sz}],
    )
    return dec.decompress(buf[5:])


def _batch_decode_jxr_windows(jobs: list[tuple[Path, Path]]) -> None:
    if not jobs:
        return
    manifest_lines = ["%s|%s" % (src, dst) for src, dst in jobs]
    manifest = jobs[0][0].parent / "_jxr_manifest.txt"
    manifest.write_text("\n".join(manifest_lines), encoding="utf-8")
    ps = (
        "Add-Type -AssemblyName PresentationCore\n"
        "$lines = Get-Content -LiteralPath '" + str(manifest).replace("'", "''") + "' -Encoding UTF8\n"
        "foreach ($ln in $lines) {\n"
        "  $parts = $ln -split '\\|', 2\n"
        "  if ($parts.Length -ne 2) { continue }\n"
        "  try {\n"
        "    $fs = [IO.File]::OpenRead($parts[0])\n"
        "    $dec = [System.Windows.Media.Imaging.WmpBitmapDecoder]::new($fs, "
        "[System.Windows.Media.Imaging.BitmapCreateOptions]::PreservePixelFormat, "
        "[System.Windows.Media.Imaging.BitmapCacheOption]::OnLoad)\n"
        "    $fr = $dec.Frames[0]\n"
        "    $stride = [int][Math]::Ceiling($fr.PixelWidth * $fr.Format.BitsPerPixel / 8.0)\n"
        "    $buf = New-Object byte[] ($stride * $fr.PixelHeight)\n"
        "    $fr.CopyPixels($buf, $stride, 0)\n"
        "    [IO.File]::WriteAllBytes($parts[1], $buf)\n"
        "    $fs.Close()\n"
        "  } catch {}\n"
        "}\n"
    )
    subprocess.run(
        ["powershell", "-NoProfile", "-Command", ps],
        capture_output=True,
        timeout=60,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )


def fetch_previews(items: list[dict[str, Any]], max_workers: int = 8) -> dict[str, str]:
    PREVIEW_DIR.mkdir(parents=True, exist_ok=True)
    result: dict[str, str] = {}
    todo: list[dict[str, Any]] = []
    for it in items:
        code = str(it.get("code") or "").strip()
        if not code or is_custom_code(code):
            continue
        dst = preview_path(code)
        if dst.is_file() and dst.stat().st_size > 100:
            result[code] = str(dst)
        elif it.get("preview_url"):
            todo.append(it)

    if not todo:
        return result

    downloaded: list[tuple[str, int, int, bytes, bytes, bytes, bytes]] = []

    def _dl(it: dict[str, Any]):
        url = str(it["preview_url"])
        code = str(it["code"])
        try:
            raw = _http_get(url, timeout=12.0)
            parsed = _parse_atf_bc3_chunks(raw)
            if parsed:
                w, h, a_lz, a_jxr, c_lz, c_jxr = parsed
                return code, w, h, a_lz, a_jxr, c_lz, c_jxr
        except Exception:
            return None
        return None

    with ThreadPoolExecutor(max_workers=max(1, min(max_workers, 12))) as ex:
        futs = [ex.submit(_dl, it) for it in todo]
        for fut in as_completed(futs):
            got = fut.result()
            if got is not None:
                downloaded.append(got)

    if not downloaded:
        return result

    import texture2ddecoder

    td = Path(tempfile.mkdtemp(prefix="ssjj-atf-"))
    try:
        jxr_jobs: list[tuple[Path, Path]] = []
        meta: list[tuple[str, int, int, bytes, bytes, Path, Path]] = []
        for idx, (code, w, h, a_lz, a_jxr, c_lz, c_jxr) in enumerate(downloaded):
            try:
                a_idx = _dec_lzma_raw(a_lz)
                c_idx = _dec_lzma_raw(c_lz)
            except Exception:
                continue
            pa = td / ("%d_a.jxr" % idx)
            par = td / ("%d_a.raw" % idx)
            pc = td / ("%d_c.jxr" % idx)
            pcr = td / ("%d_c.raw" % idx)
            pa.write_bytes(a_jxr)
            pc.write_bytes(c_jxr)
            jxr_jobs.append((pa, par))
            jxr_jobs.append((pc, pcr))
            meta.append((code, w, h, a_idx, c_idx, par, pcr))

        _batch_decode_jxr_windows(jxr_jobs)

        for code, w, h, a_idx, c_idx, par, pcr in meta:
            if not par.is_file() or not pcr.is_file():
                continue
            try:
                a_ep = par.read_bytes()
                c_ep = pcr.read_bytes()
                nb = (w // 4) * (h // 4)
                if len(a_ep) < nb * 2 or len(c_ep) < nb * 4 or len(a_idx) < nb * 6 or len(c_idx) < nb * 4:
                    continue
                bc3 = bytearray(nb * 16)
                for i in range(nb):
                    bc3[i * 16] = a_ep[i]
                    bc3[i * 16 + 1] = a_ep[nb + i]
                    bc3[i * 16 + 2:i * 16 + 8] = a_idx[i * 6:i * 6 + 6]
                    bc3[i * 16 + 8:i * 16 + 10] = c_ep[i * 2:i * 2 + 2]
                    bc3[i * 16 + 10:i * 16 + 12] = c_ep[(nb + i) * 2:(nb + i) * 2 + 2]
                    bc3[i * 16 + 12:i * 16 + 16] = c_idx[i * 4:i * 4 + 4]
                rgba = texture2ddecoder.decode_bc3(bytes(bc3), w, h)
                img = Image.frombytes("RGBA", (w, h), rgba, "raw", "BGRA")
                dst = preview_path(code)
                tmp = dst.with_suffix(".png.tmp")
                img.save(str(tmp), format="PNG", optimize=True)
                os.replace(str(tmp), str(dst))
                result[code] = str(dst)
            except Exception:
                continue
    finally:
        shutil.rmtree(td, ignore_errors=True)

    return result
