r"""直接从 4399 CDN（测试服 s994 / 正式服 s3）实时拉取并解析官方 GameDataBin 武器与皮肤全表。

链路已对照大厅反编译源码（CacheBinaryItem.as / GameDataBinHelper.as / swfDecode.as）100% 校验：
  1. 拉取 ``https://cdn.4399ssjj.com/<channel>/config/res_config.xml``，读取 ``<gameDataBin>`` URL 与 MD5；
  2. 下载 ``GameData_<md5>.bin``，按 1024 字节分块对偏移 ``0x5B`` 执行 ``swfDecode``（6 字节密钥 ``b"3.1415"`` 逆序循环异或）；
  3. 两次 ``zlib.decompress`` 解压后用 ``protocol_client.amf3.Decoder`` 解出完整 AMF3 游戏数据字典；
  4. 从 ``shop_weapon`` 与 ``shop_skin``（``skinType == 1``）构建与 ``weapon_catalog.json`` 完全兼容的武器/皮肤全量目录。
"""

from __future__ import annotations

import datetime
import json
import os
import pathlib
import urllib.request
import xml.etree.ElementTree as ET
import zlib
from typing import Any

from core import get_logger, paths

log = get_logger("data.cdn_gamedata")

SWF_DECODE_KEY = b"3.1415"
SWF_BLOCK_SIZE = 1024
SWF_XOR_OFFSET = 0x5B  # 91

CHANNELS: dict[str, tuple[str, str]] = {
    "s994": ("测试服 (s994)", "https://cdn.4399ssjj.com/s994/"),
    "s3": ("正式服 (s3)", "https://cdn.4399ssjj.com/s3/"),
}
DEFAULT_CHANNEL = "s994"

SUBTYPE_NAMES: dict[int, str] = {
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

_UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"}


def normalize_channel(channel: str | None) -> str:
    ch = str(channel or DEFAULT_CHANNEL).strip().lower()
    return ch if ch in CHANNELS else DEFAULT_CHANNEL


def channel_label(channel: str | None) -> str:
    return CHANNELS[normalize_channel(channel)][0]


def channel_base_url(channel: str | None) -> str:
    return CHANNELS[normalize_channel(channel)][1]


def swf_decode(data: bytes) -> bytes:
    """复刻 wdnative.lobby_decoder.swfDecode：每 1024B 块的 0x5B 偏移与 b'3.1415' 异或。"""
    buf = bytearray(data)
    n = len(buf)
    blocks = n // SWF_BLOCK_SIZE
    for b in range(blocks):
        buf[b * SWF_BLOCK_SIZE + SWF_XOR_OFFSET] ^= SWF_DECODE_KEY[5 - (b % 6)]
    if n - blocks * SWF_BLOCK_SIZE >= SWF_XOR_OFFSET:
        pos = blocks * SWF_BLOCK_SIZE + SWF_XOR_OFFSET
        if pos < n:
            buf[pos] ^= SWF_DECODE_KEY[5 - (blocks % 6)]
    return bytes(buf)


def swf_encode(data: bytes) -> bytes:
    """异或操作自反：编码与解码完全相同（供单元测试构造样本使用）。"""
    return swf_decode(data)


def _http_get(url: str, timeout: float = 20.0) -> bytes:
    req = urllib.request.Request(url, headers=_UA)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read()


def parse_res_config(xml_bytes: bytes, channel: str = DEFAULT_CHANNEL) -> dict[str, Any]:
    root = ET.fromstring(xml_bytes)
    entries: dict[str, dict[str, Any]] = {}
    skin_resources = 0
    for el in root.iter():
        tag = el.tag
        if tag in ("gameDataBin", "gameDataOtherBin", "gameData", "I18N"):
            url = el.attrib.get("url") or ""
            if url:
                entries[tag] = {
                    "url": url,
                    "md5": el.attrib.get("md5") or "",
                    "size": int(el.attrib.get("size") or 0),
                    "compress": str(el.attrib.get("compress") or "true").lower() == "true",
                    "encode": str(el.attrib.get("encode") or "true").lower() == "true",
                }
        if "skin" in tag.lower() or "skin_" in (el.attrib.get("url") or "").lower():
            skin_resources += 1
    return {
        "channel": normalize_channel(channel),
        "base_url": channel_base_url(channel),
        "entries": entries,
        "skin_resources": skin_resources,
    }


def fetch_res_config(channel: str = DEFAULT_CHANNEL, timeout: float = 15.0) -> dict[str, Any]:
    ch = normalize_channel(channel)
    url = channel_base_url(ch) + "config/res_config.xml"
    raw = _http_get(url, timeout=timeout)
    info = parse_res_config(raw, channel=ch)
    info["res_config_url"] = url
    return info


def decode_gamedata_bin(
    raw: bytes, *, encoded: bool = True, compressed: bool = True
) -> dict[str, Any]:
    from protocol_client.amf3 import Decoder

    data = swf_decode(raw) if encoded else raw
    if compressed:
        data = zlib.decompress(data)
    # GameDataBinHelper.initGameData() 在外层解压后还会对内层再执行一次 uncompress()
    if len(data) >= 2 and data[0] == 0x78 and data[1] in (0x01, 0x5E, 0x9C, 0xDA):
        try:
            data = zlib.decompress(data)
        except zlib.error:
            pass
    obj = Decoder(data).value()
    if not isinstance(obj, dict):
        raise ValueError("GameDataBin 解码结果不是字典：%s" % type(obj).__name__)
    return obj


def build_catalog_from_gamedata(
    gamedata: dict[str, Any], base_catalog: dict[str, Any] | None = None
) -> dict[str, Any]:
    """从官方 AMF3 GameData 构建与 weapon_catalog.json 完全兼容的武器/皮肤全表。"""
    sw = gamedata.get("shop_weapon") or {}
    ss = gamedata.get("shop_skin") or {}
    if not isinstance(sw, dict) or not isinstance(ss, dict):
        raise ValueError("GameData 缺少 shop_weapon 或 shop_skin 表")

    id_to_code: dict[str, str] = {}
    weapons_by_code: dict[str, dict[str, Any]] = {}

    for k, v in sw.items():
        if not isinstance(v, dict):
            continue
        code = str(v.get("codeName") or "").strip()
        name = str(v.get("name") or "").strip()
        wid = str(v.get("id") if v.get("id") is not None else k).strip()
        if not code or not name:
            continue
        id_to_code[wid] = code
        if code not in weapons_by_code:
            try:
                st = int(v.get("subType") or 0)
            except (TypeError, ValueError):
                st = 0
            weapons_by_code[code] = {
                "code": code,
                "name": name,
                "aliases": [],
                "id": int(wid) if wid.isdigit() else 0,
                "cat": SUBTYPE_NAMES.get(st, "特殊"),
                "subType": st,
                "inDyeing": bool(v.get("inDyeing")),
                "dyeingPos": str(v.get("dyeingPos") or "") if v.get("inDyeing") else "",
            }
        else:
            entry = weapons_by_code[code]
            if v.get("inDyeing"):
                entry["inDyeing"] = True
                if not entry.get("dyeingPos") and v.get("dyeingPos"):
                    entry["dyeingPos"] = str(v.get("dyeingPos"))
            if (not 0 < entry["id"] < 100000) and wid.isdigit() and 0 < int(wid) < 100000:
                entry["id"] = int(wid)
            if name != entry["name"] and name not in entry["aliases"]:
                if ("（" in entry["name"] or "(" in entry["name"]) and (
                    "（" not in name and "(" not in name
                ):
                    entry["aliases"].append(entry["name"])
                    entry["name"] = name
                else:
                    entry["aliases"].append(name)

    skins: list[dict[str, Any]] = []
    seen_skin: set[str] = set()
    for k, v in ss.items():
        if not isinstance(v, dict):
            continue
        if v.get("skinType") != 1:
            continue
        code = str(v.get("codeName") or "").strip()
        name = str(v.get("name") or "").strip()
        if not code or not name or code.lower() in seen_skin:
            continue
        seen_skin.add(code.lower())
        wids = [x.strip() for x in str(v.get("weaponId") or "").split("|") if x.strip()]
        wcodes = sorted({id_to_code[i] for i in wids if i in id_to_code})
        desc = str(v.get("description") or "").replace("\r", " ").replace("\n", " ").strip()[:80]
        for wc in wcodes:
            wobj = weapons_by_code.get(wc)
            if wobj and desc and desc not in wobj["aliases"]:
                wobj["aliases"].append(desc)
        sid_raw = v.get("id") if v.get("id") is not None else k
        try:
            sid = int(sid_raw)
        except (TypeError, ValueError):
            sid = 0
        skins.append(
            {
                "code": code,
                "name": name,
                "id": sid,
                "weapons": wcodes,
                "desc": desc,
                "wornActive": bool(v.get("isWornActive")),
            }
        )

    # 继承已有基线目录中的双阵营变体（_ct / _t），确保不丢历史阵营条目
    if isinstance(base_catalog, dict):
        for w in base_catalog.get("weapons") or ():
            wcode = str(w.get("code") or "").strip()
            if not wcode or wcode in weapons_by_code:
                continue
            for suf in ("_ct", "_t"):
                if wcode.endswith(suf):
                    base_code = wcode[: -len(suf)]
                    if base_code in weapons_by_code:
                        weapons_by_code[wcode] = {
                            "code": wcode,
                            "name": str(w.get("name") or wcode),
                            "aliases": [base_code, weapons_by_code[base_code]["name"]],
                            "id": int(w.get("id") or weapons_by_code[base_code]["id"]),
                            "cat": str(w.get("cat") or weapons_by_code[base_code]["cat"]),
                            "subType": int(w.get("subType", weapons_by_code[base_code]["subType"])),
                        }
                        for s in skins:
                            if base_code in s["weapons"] and wcode not in s["weapons"]:
                                s["weapons"].append(wcode)
                    break

    weapons = []
    for w in weapons_by_code.values():
        w["search"] = " ".join([w["name"], w["code"]] + w.pop("aliases", [])).lower()
        weapons.append(w)

    from catalog_order import ordered_catalog

    out = ordered_catalog({"weapons": weapons, "skins": skins})

    # 同步官方磨损度档位与染色盘色卡
    worn_raw = gamedata.get("shop_skin_worn")
    if isinstance(worn_raw, dict) and worn_raw:
        tiers = []
        for k, v in sorted(worn_raw.items(), key=lambda x: int(x[0]) if str(x[0]).isdigit() else 0):
            if isinstance(v, dict) and v.get("name"):
                tiers.append({
                    "id": int(v.get("id") or 0),
                    "name": str(v.get("name")),
                    "min": int(v.get("minWear") or 0),
                    "max": int(v.get("maxWear") or 1000000),
                })
        if tiers:
            out["worn_tiers"] = tiers

    dc_raw = gamedata.get("dyeing_color")
    if isinstance(dc_raw, dict) and dc_raw:
        swatches = []
        for k, v in sorted(dc_raw.items(), key=lambda x: int(x[0]) if str(x[0]).isdigit() else 0):
            if isinstance(v, dict):
                col = str(v.get("color") or "").strip()[:7].lower()
                if len(col) == 7 and col.startswith("#"):
                    swatches.append({
                        "id": int(v.get("id") or 0),
                        "name": str(v.get("name") or col),
                        "color": col,
                    })
        if swatches:
            out["dyeing_colors"] = swatches

    return out


def live_catalog_path() -> pathlib.Path:
    return paths.data_file("weapon_catalog.json")


def _atomic_write_json(path: pathlib.Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    os.replace(tmp, path)


def sync_from_cdn(
    channel: str = DEFAULT_CHANNEL,
    *,
    force: bool = False,
    last_md5: str = "",
    write_bundled: bool = False,
    timeout: float = 25.0,
) -> dict[str, Any]:
    """从指定频道（s994 测试服 / s3 正式服）拉取最新 GameDataBin 并落盘为 weapon_catalog.json。"""
    ch = normalize_channel(channel)
    res_info = fetch_res_config(ch, timeout=min(timeout, 15.0))
    entry = (res_info.get("entries") or {}).get("gameDataBin")
    if not entry or not entry.get("url"):
        raise RuntimeError("res_config.xml 中缺少 gameDataBin 节点（频道 %s）" % ch)

    md5 = str(entry.get("md5") or "")
    target = live_catalog_path()
    if not force and md5 and md5 == last_md5 and target.is_file():
        return {
            "ok": True,
            "skipped": "unchanged",
            "channel": ch,
            "channel_label": channel_label(ch),
            "md5": md5,
            "path": str(target),
        }

    # 读取现有基线用于比对新增数量 + 继承 _ct/_t 变体
    base_cat: dict[str, Any] = {"weapons": [], "skins": []}
    for cand in (target, paths.weapon_catalog_path()):
        if cand.is_file():
            try:
                base_cat = json.loads(cand.read_text(encoding="utf-8-sig"))
                break
            except (OSError, json.JSONDecodeError):
                pass
    old_weapon_codes = {str(w.get("code") or "").lower() for w in base_cat.get("weapons") or ()}
    old_skin_codes = {str(s.get("code") or "").lower() for s in base_cat.get("skins") or ()}

    gd_url = res_info["base_url"] + entry["url"].lstrip("/")
    raw = _http_get(gd_url, timeout=timeout)
    gamedata = decode_gamedata_bin(
        raw,
        encoded=bool(entry.get("encode", True)),
        compressed=bool(entry.get("compress", True)),
    )
    new_cat = build_catalog_from_gamedata(gamedata, base_catalog=base_cat)

    _atomic_write_json(target, new_cat)
    # 兼容 boot.data_dir() 与 core.paths.data_dir() 在源码/打包不同路径时的同步
    try:
        import boot
        boot_target = pathlib.Path(str(boot.data_dir())) / "weapon_catalog.json"
        if boot_target.resolve() != target.resolve():
            _atomic_write_json(boot_target, new_cat)
    except Exception:
        pass
    if write_bundled:
        _atomic_write_json(paths.repo_root() / "weapon_catalog.json", new_cat)

    # 清除 skin_swap 内存缓存，让界面立刻看到最新武器与皮肤
    try:
        import skin_swap
        skin_swap.clear_catalog_cache()
    except Exception:
        pass

    new_weapons = [
        w for w in new_cat["weapons"] if str(w.get("code") or "").lower() not in old_weapon_codes
    ]
    new_skins = [
        s for s in new_cat["skins"] if str(s.get("code") or "").lower() not in old_skin_codes
    ]
    log.info(
        "CDN GameData synced (%s md5=%s): weapons=%d (+%d), skins=%d (+%d)",
        ch,
        md5[:10],
        len(new_cat["weapons"]),
        len(new_weapons),
        len(new_cat["skins"]),
        len(new_skins),
    )
    return {
        "ok": True,
        "channel": ch,
        "channel_label": channel_label(ch),
        "md5": md5,
        "url": gd_url,
        "weapons": len(new_cat["weapons"]),
        "skins": len(new_cat["skins"]),
        "new_weapons": len(new_weapons),
        "new_skins": len(new_skins),
        "new_weapon_names": [w.get("name") for w in new_weapons[:12]],
        "new_skin_names": [s.get("name") for s in new_skins[:12]],
        "skin_resources": int(res_info.get("skin_resources") or 0),
        "path": str(target),
        "updated": datetime.datetime.now().astimezone().isoformat(timespec="seconds"),
    }
