r"""皮肤表自动同步：优先从 4399 CDN（测试服 s994 / 正式服 s3）实时解包 GameDataBin，
再叠加 514 桥 / 本地资源清单 / 战斗端模型包索引。
"""

from __future__ import annotations

import datetime
import json
import pathlib
from typing import Any

from . import skin_source

DEFAULT_INTERVAL = 6 * 3600  # 6 小时自动检查一次；force=True 立即强制拉取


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
        return skin_source._live_path().parent


def _state_path() -> pathlib.Path:
    return _data_dir() / "skin_sync_state.json"


def load_state() -> dict[str, Any]:
    path = _state_path()
    if not path.is_file():
        return {}
    try:
        return json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError):
        return {}


def _save_state(state: dict[str, Any]) -> None:
    path = _state_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    state["updated"] = datetime.datetime.now().astimezone().isoformat(timespec="seconds")
    path.write_text(json.dumps(state, ensure_ascii=False, indent=1), encoding="utf-8")


def get_channel() -> str:
    from services.data import cdn_gamedata

    state = load_state()
    return cdn_gamedata.normalize_channel(state.get("channel"))


def set_channel(channel: str) -> str:
    from services.data import cdn_gamedata

    ch = cdn_gamedata.normalize_channel(channel)
    state = load_state()
    state["channel"] = ch
    _save_state(state)
    return ch


def fingerprint() -> str:
    parts: list[str] = [get_channel()]
    try:
        info = skin_source.res_config_info()
        entry = (info.get("entries") or {}).get("gameDataBin") or {}
        parts.append(str(entry.get("md5") or ""))
        parts.append(str(info.get("skin_resources") or ""))
    except Exception:
        pass
    try:
        manifest = skin_source.manifest_skins()
        parts.append(str(len(manifest)))
    except Exception:
        pass
    return "|".join(p for p in parts if p)


def status_line() -> str:
    """给外观页展示的一行皮肤同步摘要。"""
    from services.data import cdn_gamedata

    state = load_state()
    if not state:
        return "皮肤表：等待首次同步（默认源：%s）" % cdn_gamedata.channel_label(cdn_gamedata.DEFAULT_CHANNEL)
    src = state.get("channel_label") or state.get("source") or "?"
    when = str(state.get("updated") or "")[5:16].replace("T", " ")
    weapons = int(state.get("weapons") or 0)
    skins = int(state.get("skins") or 0)
    bundles = int(state.get("model_bundles") or 0)
    if weapons or skins:
        extra = ""
        new_s = int(state.get("new_skins") or 0)
        new_w = int(state.get("new_weapons") or 0)
        if new_w or new_s:
            extra = "（本次新增 %d 武器 / %d 皮肤）" % (new_w, new_s)
        return "皮肤表：%s 更新 · %s · 武器 %d / 皮肤 %d%s · 模型包 %d" % (
            when,
            src,
            weapons,
            skins,
            extra,
            bundles,
        )
    return "皮肤表：%s 更新 · 来源 %s · 清单 %d / 新增 %d · 模型 %d · 模型包 %d" % (
        when,
        src,
        int(state.get("manifest") or 0),
        int(state.get("added") or 0),
        int(state.get("models") or 0),
        bundles,
    )


def _recent(interval: int) -> bool:
    state = load_state()
    stamp = str(state.get("ts") or "")
    if not stamp:
        return False
    try:
        when = datetime.datetime.fromisoformat(stamp)
    except ValueError:
        return False
    now = datetime.datetime.now().astimezone()
    return (now - when).total_seconds() < interval


def refresh_from_bridge(timeout: float = 4.0) -> dict[str, Any]:
    """仅当冒险模式 514 桥已在运行且有连接时，额外从桥抓一次线上皮肤表。"""
    try:
        from features.adventure import get_service

        bb = get_service().bridge
        if bb is None or not bb.listening or bb.connected <= 0:
            return {}
    except Exception:
        return {}

    entries: list[dict] = []
    hit_functions: list[str] = []
    for function in ("getShopOverviewInfo", "getShopBuyInfo", "getWeaponGroupSkinData"):
        try:
            bb.rpc(function)
        except Exception:
            continue
        deadline = __import__("time").time() + timeout
        seen = 0
        while __import__("time").time() < deadline:
            history = bb.server.history
            while seen < len(history):
                call = history[seen]
                seen += 1
                found = skin_source.extract_json(call.params)
                if found:
                    entries.extend(found)
                    if call.function not in hit_functions:
                        hit_functions.append(call.function)
            if entries:
                break
            __import__("time").sleep(0.2)

    if not entries:
        return {}
    path = skin_source.save_entries(entries)
    return {
        "source": "bridge",
        "functions": hit_functions,
        "entries": len(entries),
        "path": str(path),
    }


def auto_refresh(
    force: bool = False,
    interval: int = DEFAULT_INTERVAL,
    channel: str | None = None,
) -> dict[str, Any]:
    """同步最新官方武器与皮肤目录：
      1. 优先直连 4399 CDN（默认测试服 s994，可切正式服 s3）解析 GameDataBin（带 MD5 增量判断）；
      2. 叠加 514 桥（若已连接）、本地资源清单与战斗端模型包索引。
    """
    from services.data import cdn_gamedata

    state = load_state()
    ch = cdn_gamedata.normalize_channel(channel or state.get("channel"))
    same_channel = (state.get("channel") == ch)
    if not force and same_channel and state.get("cdn_md5") and _recent(interval):
        state["skipped"] = "unchanged"
        return state

    result: dict[str, Any] = {
        "source": "none",
        "channel": ch,
        "channel_label": cdn_gamedata.channel_label(ch),
        "added": 0,
        "manifest": 0,
        "weapons": int(state.get("weapons") or 0),
        "skins": int(state.get("skins") or 0),
        "new_weapons": 0,
        "new_skins": 0,
    }

    # 1) 权威在线源：直接拉取并解码 s994 / s3 CDN 的 GameData_*.bin
    try:
        cdn_res = cdn_gamedata.sync_from_cdn(
            channel=ch,
            force=force or (not same_channel),
            last_md5=str(state.get("cdn_md5") or "") if same_channel else "",
        )
        result["cdn_md5"] = cdn_res.get("md5") or state.get("cdn_md5") or ""
        if cdn_res.get("skipped") == "unchanged":
            result["source"] = "cdn:" + ch
            result["weapons"] = int(state.get("weapons") or 0)
            result["skins"] = int(state.get("skins") or 0)
        else:
            result["source"] = "cdn:" + ch
            result["weapons"] = int(cdn_res.get("weapons") or 0)
            result["skins"] = int(cdn_res.get("skins") or 0)
            result["new_weapons"] = int(cdn_res.get("new_weapons") or 0)
            result["new_skins"] = int(cdn_res.get("new_skins") or 0)
            result["new_weapon_names"] = cdn_res.get("new_weapon_names") or []
            result["new_skin_names"] = cdn_res.get("new_skin_names") or []
            result["added"] = result["new_skins"] + result["new_weapons"]
            result["skin_resources"] = cdn_res.get("skin_resources") or 0
    except Exception as exc:  # noqa: BLE001
        result["cdn_error"] = repr(exc)

    # 2) 若 514 桥正在运行，顺手补录桥侧皮肤条目
    bridge_result = refresh_from_bridge()
    if bridge_result:
        if result["source"] == "none":
            result["source"] = "bridge"
        result["bridge_entries"] = bridge_result.get("entries", 0)

    # 3) 本地资源清单兜底扫描
    try:
        catalog = skin_source.load_catalog_json()
        manifest = skin_source.manifest_skins(catalog=catalog)
        missing = skin_source.diff_missing(manifest, catalog)
        sync = skin_source.sync_live(catalog)
        result["manifest"] = len(manifest)
        result["missing"] = len(missing)
        if result["source"] == "none":
            result["source"] = "manifest"
        result["added"] = max(int(result.get("added") or 0), int(sync.get("added") or 0))
        result["live_total"] = sync.get("total")
    except Exception as exc:  # noqa: BLE001
        result["manifest_error"] = repr(exc)

    # 4) 本地皮肤模型与战斗端模型包索引
    try:
        catalog2 = skin_source.load_catalog_json()
        models = skin_source.model_index(catalog2)
        path = skin_source.save_models(models)
        result["models"] = len(models)
        result["models_path"] = str(path)
    except Exception as exc:  # noqa: BLE001
        result["models_error"] = repr(exc)

    try:
        from . import weapon_models

        info = weapon_models.sync()
        result["model_bundles"] = info.get("count")
        result["model_bundles_merged"] = info.get("merged_into_skin_models")
    except Exception as exc:  # noqa: BLE001
        result["model_bundles_error"] = repr(exc)

    result["fp"] = fingerprint()
    result["ts"] = datetime.datetime.now().astimezone().isoformat(timespec="seconds")
    _save_state(result)
    return result


auto_sync = auto_refresh


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(prog="skin_sync")
    parser.add_argument("--force", action="store_true")
    parser.add_argument("--channel", default="", choices=["", "s994", "s3"])
    parser.add_argument("--interval", type=int, default=DEFAULT_INTERVAL)
    args = parser.parse_args()
    print(
        json.dumps(
            auto_refresh(force=args.force, interval=args.interval, channel=args.channel or None),
            ensure_ascii=False,
            indent=1,
        )
    )
    print(status_line())
