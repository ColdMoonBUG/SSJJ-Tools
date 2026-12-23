# -*- coding: utf-8 -*-
"""自定义背景图管理（启动器 / 大厅 / 加载背景图），含真实 MD5 校验链同步。

实测确认的游戏真实资源与校验机制：
  1. 启动器背景图（launcher）：
     - WDlauncher.exe 读取 <GAME_DIR>\\res.zip 内的 background-4399.png (1061x747)
       并按 <GAME_DIR>\\md5cache\\*.md5.list 与 *.md5.list.md5 校验 res.zip 的 MD5；
     - MicroClient.exe 读取 <GAME_DIR>\\MicroClient64\\skin\\zh-CN\\background-4399.png / background.png / background2.png。
     本模块同步更新 res.zip + 重算 md5.list + 重算 md5.list.md5 + MicroClient64 皮肤图，并保留原件备份供一键还原。
  2. 加载背景图（loading）：
     - WDlauncher 战斗启动界面：res.zip 内的 background-battle.jpg (1920x1080)（同步更新 md5cache 校验链）；
     - 战斗内加载图：sign_*.xml 中登记的 ui/GameGUIRes/load/(air|flash)/*.jpg（严格校验 sign=MD5 与 size）。
       由 local_cdn.py 与 risk/mitm.py 在下发 sign_*.xml 时自动将 load/(air|flash)/*.jpg 的 sign/size 改写为
       自定义图的真实 MD5 与字节数，并在客户端按新 MD5 请求时直接返回对应 JPEG 字节。
  3. 大厅外框/登录背景图（lobby）：
     - 写入并拦截 resource/images/bg.jpg (1920x1040)、bg_micro.jpg (1920x1040)、img/logger_bg.jpg (1045x671)。
"""
from __future__ import annotations

import hashlib
import io
import json
import lzma
import os
import re
import shutil
import struct
import time
import urllib.request
import zipfile
import zlib
from pathlib import Path

from PIL import Image, ImageOps

STATE_DIR = Path(os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")) / "ssjj-toolbox"
BG_DIR = STATE_DIR / "custom_bg"
BACKUP_DIR = BG_DIR / "backup"
CONFIG_PATH = STATE_DIR / "custom_bg.json"

SLOTS = ("launcher", "lobby", "loading")
SLOT_LABELS = {
    "launcher": "启动器背景图",
    "lobby": "大厅背景图",
    "loading": "加载背景图",
}
ALLOWED_EXTS = (".png", ".jpg", ".jpeg", ".bmp", ".webp", ".gif")
MAX_BYTES = 24 * 1024 * 1024

MICROCLIENT_TARGETS = (
    ("MicroClient64/skin/zh-CN/background-4399.png", (1061, 747), "PNG"),
    ("MicroClient64/skin/zh-CN/background.png", (1000, 550), "PNG"),
    ("MicroClient64/skin/zh-CN/background2.png", (1000, 550), "PNG"),
)

LOBBY_CACHE_TARGETS = (
    ("resource/images/bg.jpg", (1920, 1040), "JPEG"),
    ("resource/images/bg_micro.jpg", (1920, 1040), "JPEG"),
    ("img/logger_bg.jpg", (1045, 671), "JPEG"),
)

_CDN_STATIC_MAP = {
    "/images/loading.jpg": ("loading", (1920, 1080)),
    "/resource/images/bg.jpg": ("lobby", (1920, 1040)),
    "/resource/images/bg_micro.jpg": ("lobby", (1920, 1040)),
    "/img/logger_bg.jpg": ("lobby", (1045, 671)),
}

# 匹配 sign_*.xml 中的战斗加载图条目：
# <bundle sign="<md5>" name="ui/GameGUIRes/load/air/default.jpg" size="331359"/>
_SIGN_LOAD_RE = re.compile(
    rb'(<bundle\s+sign=")[0-9a-fA-F]{32}("\s+name="ui/GameGUIRes/load/(?:air|flash)/[^"]+\.jpg"\s+size=")\d+(")',
)
_LOAD_JPG_REQ_RE = re.compile(
    r"/ui/GameGUIRes/load/(?:air|flash)/[^/?]+_([0-9a-fA-F]{32})\.jpg$",
    re.IGNORECASE,
)
_SIGN_XML_REQ_RE = re.compile(r"/sign_[0-9a-fA-F]{32}\.xml$", re.IGNORECASE)


def _game_dir() -> Path | None:
    for mod_name in ("services.engine.ssjj_paths", "ssjj_paths"):
        try:
            mod = __import__(mod_name, fromlist=["GAME_DIR"])
            gd = getattr(mod, "GAME_DIR", "")
            if gd and Path(gd).is_dir():
                return Path(gd)
        except Exception:
            pass
    for cand in (Path(r"D:\SSJJ-4399"), Path(r"C:\Program Files (x86)\Wooduan\SSJJ-4399")):
        if cand.is_dir():
            return cand
    return None


def _cache_dir() -> Path | None:
    for mod_name in ("services.engine.ssjj_paths", "ssjj_paths"):
        try:
            mod = __import__(mod_name, fromlist=["CACHE_DIR"])
            cd = getattr(mod, "CACHE_DIR", "")
            if cd and Path(cd).is_dir():
                return Path(cd)
        except Exception:
            pass
    cand = Path(r"D:\SSdata")
    return cand if cand.is_dir() else None


def _atomic_write_json(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(str(tmp), str(path))


def _default_slot() -> dict:
    return {
        "enabled": False,
        "image_path": "",
        "jpg_path": "",
        "jpg_md5": "",
        "jpg_size": 0,
        "source_path": "",
        "image_url": "",
        "source_name": "",
        "applied_count": 0,
        "updated_at": 0,
    }


def load() -> dict:
    data = {s: _default_slot() for s in SLOTS}
    try:
        if CONFIG_PATH.is_file():
            raw = json.loads(CONFIG_PATH.read_text(encoding="utf-8-sig"))
            if isinstance(raw, dict):
                for s in SLOTS:
                    item = raw.get(s)
                    if isinstance(item, dict):
                        d = _default_slot()
                        d["enabled"] = bool(item.get("enabled", False))
                        d["image_path"] = str(item.get("image_path") or "")
                        d["jpg_path"] = str(item.get("jpg_path") or "")
                        d["jpg_md5"] = str(item.get("jpg_md5") or "")
                        d["jpg_size"] = int(item.get("jpg_size") or 0)
                        d["source_path"] = str(item.get("source_path") or "")
                        d["image_url"] = str(item.get("image_url") or "")
                        d["source_name"] = str(item.get("source_name") or "")
                        d["applied_count"] = int(item.get("applied_count") or 0)
                        d["updated_at"] = int(item.get("updated_at") or 0)
                        if d["image_path"] and not Path(d["image_path"]).is_file():
                            d["image_path"] = ""
                        if d["jpg_path"] and not Path(d["jpg_path"]).is_file():
                            d["jpg_path"] = ""
                            d["jpg_md5"] = ""
                            d["jpg_size"] = 0
                        data[s] = d
    except Exception:
        pass
    return data


def _cover_fit(img: Image.Image, size: tuple[int, int]) -> Image.Image:
    resample = getattr(Image, "Resampling", Image).LANCZOS
    return ImageOps.fit(img.convert("RGB"), size, method=resample, centering=(0.5, 0.5))


def _backup_once(rel: str, target: Path) -> None:
    if not target.is_file():
        return
    bak = BACKUP_DIR / rel.replace("/", os.sep)
    if bak.is_file():
        return
    bak.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(str(target), str(bak))


def _update_md5cache_files(base_dir: Path, rel_paths: list[str], backup_prefix: str = "md5cache") -> int:
    """重算指定文件在 base_dir\\md5cache\\*.md5.list 中的 MD5，同步 *.md5.list.md5，
    若 patch_version.conf 因旧版校验失败被清空/删除则按清单版本号自动恢复。"""
    md5_dir = base_dir / "md5cache"
    if not md5_dir.is_dir():
        return 0
    actual_md5: dict[str, str] = {}
    for rel in rel_paths:
        norm = rel.replace("/", "\\")
        fp = base_dir / norm
        if fp.is_file():
            actual_md5[norm.lower()] = hashlib.md5(fp.read_bytes()).hexdigest().lower()
    if not actual_md5:
        return 0

    updated = 0
    latest_ver = ""
    for lst in sorted(md5_dir.glob("*.md5.list")):
        ver = lst.name[:-len(".md5.list")]
        if ver:
            latest_ver = ver
        _backup_once(backup_prefix + "/" + lst.name, lst)
        raw = lst.read_text(encoding="utf-8", errors="ignore")
        changed = False
        out_lines = []
        for line in raw.splitlines(keepends=True):
            stripped = line.strip()
            if "," in stripped:
                key_part, old_md5 = stripped.rsplit(",", 1)
                new_md5 = actual_md5.get(key_part.replace("/", "\\").lower())
                if new_md5 and new_md5 != old_md5.lower():
                    eol = "\r\n" if line.endswith("\r\n") else ("\n" if line.endswith("\n") else "")
                    line = f"{key_part},{new_md5}{eol}"
                    changed = True
            out_lines.append(line)
        if changed:
            tmp = lst.with_suffix(".list.tmp")
            tmp.write_text("".join(out_lines), encoding="utf-8", newline="")
            os.replace(str(tmp), str(lst))
            lst_md5_file = Path(str(lst) + ".md5")
            if lst_md5_file.is_file():
                _backup_once(backup_prefix + "/" + lst_md5_file.name, lst_md5_file)
                lst_md5_file.write_text(hashlib.md5(lst.read_bytes()).hexdigest().lower(), encoding="ascii")
            updated += 1

    if latest_ver:
        pv = base_dir / "patch_version.conf"
        cur_pv = pv.read_text(encoding="utf-8", errors="ignore").strip() if pv.is_file() else ""
        if not cur_pv or cur_pv == "0.0.0.000":
            try:
                pv.write_text(latest_ver, encoding="ascii")
            except OSError:
                pass
    return updated


def _update_md5cache_for_res_zip(gdir: Path, res_zip: Path) -> int:
    """重算 res.zip 的 MD5 并同步更新 md5cache\\*.md5.list 与 *.md5.list.md5。"""
    if not res_zip.is_file():
        return 0
    return _update_md5cache_files(gdir, ["res.zip"], backup_prefix="md5cache")


def _rebuild_res_zip(gdir: Path, cfg: dict) -> tuple[int, str]:
    """基于原始 res.zip 备份重建，同时嵌入启用的 launcher / loading 背景图并更新 md5cache。"""
    res_zip = gdir / "res.zip"
    if not res_zip.is_file():
        return 0, ""
    _backup_once("res.zip", res_zip)
    base_zip = BACKUP_DIR / "res.zip"
    if not base_zip.is_file():
        base_zip = res_zip

    replacements: dict[str, bytes] = {}
    launcher_cfg = cfg.get("launcher") or {}
    if launcher_cfg.get("enabled") and launcher_cfg.get("image_path") and Path(launcher_cfg["image_path"]).is_file():
        with Image.open(launcher_cfg["image_path"]) as im:
            buf = io.BytesIO()
            _cover_fit(im, (1061, 747)).save(buf, format="PNG")
            replacements["background-4399.png"] = buf.getvalue()

    loading_cfg = cfg.get("loading") or {}
    if loading_cfg.get("enabled") and loading_cfg.get("jpg_path") and Path(loading_cfg["jpg_path"]).is_file():
        replacements["background-battle.jpg"] = Path(loading_cfg["jpg_path"]).read_bytes()

    if not replacements:
        # 两者均未启用：直接还原原始 res.zip 与 md5cache 备份
        if base_zip != res_zip and base_zip.is_file():
            shutil.copy2(str(base_zip), str(res_zip))
        _update_md5cache_for_res_zip(gdir, res_zip)
        return 0, "已还原 res.zip 与 md5cache"

    tmp_zip = res_zip.with_suffix(".zip.tmp")
    replaced = 0
    with zipfile.ZipFile(str(base_zip), "r") as zin, zipfile.ZipFile(str(tmp_zip), "w") as zout:
        for info in zin.infolist():
            if info.filename in replacements:
                zout.writestr(info, replacements[info.filename])
                replaced += 1
            else:
                zout.writestr(info, zin.read(info.filename))
    os.replace(str(tmp_zip), str(res_zip))
    md5_cnt = _update_md5cache_for_res_zip(gdir, res_zip)
    return replaced, f"已重写 res.zip（{replaced} 项）并同步 {md5_cnt} 份 md5cache"


def _apply_microclient_launcher(gdir: Path, master_png: Path, enable: bool) -> int:
    written = 0
    if not enable:
        for rel, _sz, _fmt in MICROCLIENT_TARGETS:
            bak = BACKUP_DIR / rel.replace("/", os.sep)
            dst = gdir / rel.replace("/", os.sep)
            if bak.is_file():
                try:
                    shutil.copy2(str(bak), str(dst))
                    written += 1
                except OSError:
                    pass
        return written
    if not master_png.is_file():
        return 0
    with Image.open(str(master_png)) as im:
        im.load()
        for rel, sz, fmt in MICROCLIENT_TARGETS:
            dst = gdir / rel.replace("/", os.sep)
            if not dst.parent.is_dir():
                continue
            _backup_once(rel, dst)
            tmp = dst.with_suffix(dst.suffix + ".tmp")
            _cover_fit(im, sz).save(str(tmp), format=fmt)
            os.replace(str(tmp), str(dst))
            written += 1
    return written


def _patch_swf_large_jpegs(swf_bytes: bytes, img: Image.Image) -> tuple[bytes, int]:
    """纯 Python 替换 CWS/FWS SWF 中大图 DefineBitsJPEG2（宽>=800 且高>=500，跳过进度条等小图）。"""
    if len(swf_bytes) < 8:
        return swf_bytes, 0
    sig = swf_bytes[:3]
    ver = swf_bytes[3]
    if sig == b"CWS":
        body = zlib.decompress(swf_bytes[8:])
    elif sig == b"ZWS":
        if len(swf_bytes) < 17:
            return swf_bytes, 0
        body = lzma.decompress(swf_bytes[12:17] + b"\xff" * 8 + swf_bytes[17:])
    elif sig == b"FWS":
        body = swf_bytes[8:]
    else:
        return swf_bytes, 0

    nbits = body[0] >> 3
    header_end = (5 + 4 * nbits + 7) // 8 + 4
    out = bytearray(body[:header_end])
    pos = header_end
    replaced = 0

    while pos + 2 <= len(body):
        tc = struct.unpack_from("<H", body, pos)[0]
        pos += 2
        tag = tc >> 6
        length = tc & 0x3F
        if length == 0x3F:
            if pos + 4 > len(body):
                break
            length = struct.unpack_from("<I", body, pos)[0]
            pos += 4
        payload = body[pos:pos + length]
        pos += length

        if tag == 21 and len(payload) > 6:
            cid = struct.unpack_from("<H", payload, 0)[0]
            try:
                with Image.open(io.BytesIO(payload[2:])) as orig_im:
                    ow, oh = orig_im.size
                if ow >= 800 and oh >= 500:
                    buf = io.BytesIO()
                    _cover_fit(img, (ow, oh)).save(buf, format="JPEG", quality=90, progressive=False)
                    payload = struct.pack("<H", cid) + buf.getvalue()
                    replaced += 1
            except Exception:
                pass

        new_len = len(payload)
        if new_len >= 0x3F:
            out += struct.pack("<HI", (tag << 6) | 0x3F, new_len)
        else:
            out += struct.pack("<H", (tag << 6) | new_len)
        out += payload
        if tag == 0:
            break

    if replaced == 0:
        return swf_bytes, 0
    new_body = bytes(out)
    uncompressed_len = 8 + len(new_body)
    if sig in (b"CWS", b"ZWS"):
        return b"CWS" + bytes([ver]) + struct.pack("<I", uncompressed_len) + zlib.compress(new_body, 6), replaced
    return b"FWS" + bytes([ver]) + struct.pack("<I", uncompressed_len) + new_body, replaced


def _apply_lobby_preloader_swfs(gdir: Path, cfg: dict) -> tuple[int, str]:
    """替换 <GAME_DIR>\\Lobby\\AirLobbyPreloader.swf 与 preloaderui.swf 内嵌的大图（1024x650 / 1920x1080），
    并同步更新 Lobby\\md5cache\\*.md5.list 与 *.md5.list.md5。"""
    lobby_dir = gdir / "Lobby"
    if not lobby_dir.is_dir():
        return 0, ""
    swf_names = ("AirLobbyPreloader.swf", "preloaderui.swf")

    # 优先使用 lobby 背景图，其次 loading 背景图
    src_path = ""
    for slot in ("lobby", "loading"):
        it = cfg.get(slot) or {}
        if it.get("enabled") and it.get("image_path") and Path(it["image_path"]).is_file():
            src_path = it["image_path"]
            break

    if not src_path:
        restored = 0
        for name in swf_names:
            bak = BACKUP_DIR / "Lobby" / name
            dst = lobby_dir / name
            if bak.is_file():
                try:
                    shutil.copy2(str(bak), str(dst))
                    restored += 1
                except OSError:
                    pass
        if restored:
            _update_md5cache_files(lobby_dir, list(swf_names), backup_prefix="Lobby/md5cache")
        return 0, f"已还原 {restored} 个大厅预加载 SWF" if restored else ""

    patched_files = 0
    patched_imgs = 0
    with Image.open(src_path) as im:
        im.load()
        for name in swf_names:
            dst = lobby_dir / name
            if not dst.is_file():
                continue
            _backup_once("Lobby/" + name, dst)
            base_src = BACKUP_DIR / "Lobby" / name
            raw = (base_src if base_src.is_file() else dst).read_bytes()
            new_raw, n_img = _patch_swf_large_jpegs(raw, im)
            if n_img > 0:
                tmp = dst.with_suffix(".swf.tmp")
                tmp.write_bytes(new_raw)
                os.replace(str(tmp), str(dst))
                patched_files += 1
                patched_imgs += n_img
    if patched_files:
        _update_md5cache_files(lobby_dir, list(swf_names), backup_prefix="Lobby/md5cache")
        return patched_files, f"已替换大厅预加载 SWF（{patched_files} 文件/{patched_imgs} 图）并同步 Lobby md5cache"
    return 0, ""


def _apply_lobby_cache(cdir: Path | None, master_png: Path, enable: bool) -> int:
    if cdir is None:
        return 0
    written = 0
    if not enable:
        for rel, _sz, _fmt in LOBBY_CACHE_TARGETS:
            bak = BACKUP_DIR / rel.replace("/", os.sep)
            dst = cdir / rel.replace("/", os.sep)
            if bak.is_file():
                try:
                    shutil.copy2(str(bak), str(dst))
                    written += 1
                except OSError:
                    pass
        return written
    if not master_png.is_file():
        return 0
    with Image.open(str(master_png)) as im:
        im.load()
        for rel, sz, fmt in LOBBY_CACHE_TARGETS:
            dst = cdir / rel.replace("/", os.sep)
            dst.parent.mkdir(parents=True, exist_ok=True)
            _backup_once(rel, dst)
            tmp = dst.with_suffix(dst.suffix + ".tmp")
            _cover_fit(im, sz).save(str(tmp), format=fmt, quality=92)
            os.replace(str(tmp), str(dst))
            written += 1
    return written


def _sync_all_targets(cfg: dict, changed_slot: str) -> tuple[int, list[str]]:
    notes: list[str] = []
    total = 0
    gdir = _game_dir()
    cdir = _cache_dir()

    if changed_slot in ("launcher", "loading") and gdir is not None:
        try:
            n_res, res_note = _rebuild_res_zip(gdir, cfg)
            total += n_res
            if res_note:
                notes.append(res_note)
        except Exception as exc:
            notes.append(f"更新 res.zip 失败（请先关闭启动器）：{exc}")

    if changed_slot == "launcher" and gdir is not None:
        item = cfg["launcher"]
        n_mc = _apply_microclient_launcher(gdir, Path(item.get("image_path") or ""), bool(item.get("enabled")))
        total += n_mc
        mc_dir = gdir / "MicroClient64"
        if mc_dir.is_dir():
            _update_md5cache_files(
                mc_dir,
                [
                    "skin\\zh-CN\\background-4399.png",
                    "skin\\zh-CN\\background.png",
                    "skin\\zh-CN\\background2.png",
                    "skin\\zh-CN\\GameBoxFrame.xml",
                ],
                backup_prefix="MicroClient64/md5cache",
            )
        if n_mc and item.get("enabled"):
            notes.append(f"MicroClient 皮肤图 {n_mc} 张与 md5cache 已同步")

    if changed_slot == "lobby":
        item = cfg["lobby"]
        n_lb = _apply_lobby_cache(cdir, Path(item.get("image_path") or ""), bool(item.get("enabled")))
        total += n_lb
        if gdir is not None:
            n_swf, swf_note = _apply_lobby_preloader_swfs(gdir, cfg)
            total += n_swf
            if swf_note:
                notes.append(swf_note)
        if item.get("enabled"):
            notes.append("已写入外框背景并启用本地 CDN 拦截")

    if changed_slot == "loading":
        item = cfg["loading"]
        if gdir is not None:
            n_swf, swf_note = _apply_lobby_preloader_swfs(gdir, cfg)
            total += n_swf
            if swf_note:
                notes.append(swf_note)
        if item.get("enabled"):
            if _sync_singleskinmod_if_present("loading", item.get("image_path") or ""):
                total += 1
            notes.append(
                f"战斗加载图 MD5={item.get('jpg_md5', '')[:8]}（开本地加速后自动改写 sign_*.xml 并下发）"
            )
    return total, notes


def _save_pil_for_slot(
    slot: str,
    img: Image.Image,
    *,
    source_name: str,
    source_path: str = "",
    image_url: str = "",
) -> tuple[dict, int, list[str]]:
    BG_DIR.mkdir(parents=True, exist_ok=True)
    rgba = ImageOps.exif_transpose(img).convert("RGBA")
    out_png = BG_DIR / f"{slot}.png"
    rgba.save(str(out_png), format="PNG")

    # 预生成 1920x1080 JPEG 与精确 MD5/大小（供 res.zip 与 sign_*.xml 校验使用）
    out_jpg = BG_DIR / f"{slot}_1920x1080.jpg"
    _cover_fit(rgba, (1920, 1080)).save(str(out_jpg), format="JPEG", quality=92)
    jpg_bytes = out_jpg.read_bytes()
    jpg_md5 = hashlib.md5(jpg_bytes).hexdigest().lower()

    cfg = load()
    cfg[slot] = {
        "enabled": True,
        "image_path": str(out_png),
        "jpg_path": str(out_jpg),
        "jpg_md5": jpg_md5,
        "jpg_size": len(jpg_bytes),
        "source_path": str(source_path or "").strip(),
        "image_url": str(image_url or "").strip(),
        "source_name": str(source_name or out_png.name),
        "applied_count": 0,
        "updated_at": int(time.time()),
    }
    written, notes = _sync_all_targets(cfg, slot)
    cfg[slot]["applied_count"] = written
    _atomic_write_json(CONFIG_PATH, cfg)
    return cfg, written, notes


def set_local_image(slot: str, src_path: str | Path) -> tuple[bool, str, dict]:
    if slot not in SLOTS:
        return False, "未知背景槽位", load()
    src = Path(src_path)
    if not src.is_file():
        return False, "图片文件不存在", load()
    if src.suffix.lower() not in ALLOWED_EXTS:
        return False, "不支持的图片格式", load()
    try:
        if src.stat().st_size > MAX_BYTES:
            return False, "图片超过 24 MB 上限", load()
        with Image.open(str(src)) as im:
            cfg, _w, notes = _save_pil_for_slot(
                slot, im, source_name=src.name, source_path=str(src), image_url=""
            )
        detail = "；" + "，".join(notes) if notes else ""
        return True, f"已设置{SLOT_LABELS[slot]}：{src.name}{detail}", cfg
    except Exception as exc:
        return False, f"保存{SLOT_LABELS[slot]}失败：{exc}", load()


def set_image_from_url(slot: str, url: str, timeout: float = 15.0) -> tuple[bool, str, dict]:
    if slot not in SLOTS:
        return False, "未知背景槽位", load()
    u = str(url or "").strip()
    if not u.startswith(("http://", "https://")):
        return False, "请输入有效的 http(s):// 图片或 API 接口地址", load()
    try:
        raw = download_image_bytes(u, timeout=timeout)
        with Image.open(io.BytesIO(raw)) as im:
            cfg, _w, notes = _save_pil_for_slot(
                slot, im, source_name=u, source_path="", image_url=u
            )
        detail = "；" + "，".join(notes) if notes else ""
        return True, f"已从接口更新{SLOT_LABELS[slot]}{detail}", cfg
    except Exception as exc:
        return False, f"拉取{SLOT_LABELS[slot]}失败：{exc}", load()


def set_enabled(slot: str, enabled: bool) -> tuple[bool, str, dict]:
    if slot not in SLOTS:
        return False, "未知背景槽位", load()
    cfg = load()
    cfg[slot]["enabled"] = bool(enabled)
    cfg[slot]["updated_at"] = int(time.time())
    written, notes = _sync_all_targets(cfg, slot)
    cfg[slot]["applied_count"] = written if enabled else 0
    _atomic_write_json(CONFIG_PATH, cfg)
    detail = "（" + "，".join(notes) + "）" if notes else ""
    return True, f"{SLOT_LABELS[slot]}已{'启用' if enabled else '关闭并还原'}{detail}", cfg


def clear_slot(slot: str) -> tuple[bool, str, dict]:
    if slot not in SLOTS:
        return False, "未知背景槽位", load()
    cfg = load()
    for key in ("image_path", "jpg_path"):
        fp = Path(cfg[slot].get(key) or "")
        try:
            if fp.is_file():
                fp.unlink()
        except OSError:
            pass
    cfg[slot] = _default_slot()
    _w, notes = _sync_all_targets(cfg, slot)
    _atomic_write_json(CONFIG_PATH, cfg)
    detail = "（" + "，".join(notes) + "）" if notes else ""
    return True, f"已恢复{SLOT_LABELS[slot]}默认{detail}", cfg


def patch_sign_manifest(req_path: str, data: bytes) -> bytes:
    """供 local_cdn.py / risk/mitm.py 调用：当加载背景图启用时，改写 sign_*.xml 中 load/(air|flash)/*.jpg 的 MD5 与 size。"""
    if not data or not _SIGN_XML_REQ_RE.search((req_path or "").split("?", 1)[0]):
        return data
    cfg = load()
    item = cfg.get("loading") or {}
    if not item.get("enabled") or not item.get("jpg_md5") or not item.get("jpg_size"):
        return data
    md5_b = item["jpg_md5"].encode("ascii")
    size_b = str(int(item["jpg_size"])).encode("ascii")
    return _SIGN_LOAD_RE.sub(lambda m: m.group(1) + md5_b + m.group(2) + size_b + m.group(3), data)


def resolve_cdn_override(req_path: str) -> tuple[bytes, str] | None:
    """供 local_cdn.py / risk/mitm.py 调用：
    1) 命中改写后 MD5 的 ui/GameGUIRes/load/(air|flash)/*_<md5>.jpg 时直接返回精确匹配的自定义 JPEG；
    2) 命中 lobby / loading 静态背景路径时返回对应自定义 JPEG。
    """
    p = (req_path or "").split("?", 1)[0]
    cfg = load()

    m = _LOAD_JPG_REQ_RE.search(p)
    if m:
        item = cfg.get("loading") or {}
        if item.get("enabled") and item.get("jpg_path") and Path(item["jpg_path"]).is_file():
            # 无论是否刚改写 MD5，只要启用加载图替换就返回该 JPEG
            return Path(item["jpg_path"]).read_bytes(), "image/jpeg"

    pl = p.lower()
    for suffix, (slot, size) in _CDN_STATIC_MAP.items():
        if pl.endswith(suffix):
            item = cfg.get(slot) or {}
            if not item.get("enabled"):
                return None
            if slot == "loading" and item.get("jpg_path") and Path(item["jpg_path"]).is_file():
                return Path(item["jpg_path"]).read_bytes(), "image/jpeg"
            mp = Path(item.get("image_path") or "")
            if not mp.is_file():
                return None
            try:
                with Image.open(str(mp)) as im:
                    buf = io.BytesIO()
                    _cover_fit(im, size).save(buf, format="JPEG", quality=92)
                    return buf.getvalue(), "image/jpeg"
            except Exception:
                return None
    return None


def _sync_singleskinmod_if_present(slot: str, img_path: str) -> bool:
    if slot != "loading" or not img_path or not Path(img_path).is_file():
        return False
    try:
        import backend
        ms = backend.mod_state() or {}
        if ms.get("plugin") and ms.get("mod_dir"):
            ok, _ = backend.set_background(ms["mod_dir"], img_path)
            return bool(ok)
    except Exception:
        pass
    return False


def download_image_bytes(url: str, timeout: float = 15.0) -> bytes:
    """供喷漆/击杀图标/背景图共用的安全图片接口下载函数。"""
    u = str(url or "").strip()
    if not u.startswith(("http://", "https://")):
        raise ValueError("请输入有效的 http(s):// 图片或 API 接口地址")
    req = urllib.request.Request(u, headers={"User-Agent": "SSJJ-Toolbox/ImageFetch"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        raw = resp.read(MAX_BYTES + 1)
    if len(raw) > MAX_BYTES:
        raise ValueError("接口返回图片超过 24 MB 上限")
    return raw
