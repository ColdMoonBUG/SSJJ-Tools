r"""RPC 目录查询：从随包资产 assets/bridge/rpc_catalog.json 读取。"""

from __future__ import annotations

import json
import pathlib
import re
from functools import lru_cache

from core import paths

BATTLE_KEYWORDS = re.compile(
    r"battle|Battle|room|Room|race|Race|match|Match|ticket|Ticket|"
    r"enter|Enter|start|Start|join|Join", re.I)


def catalog_path() -> pathlib.Path:
    return paths.bridge_assets_dir() / "rpc_catalog.json"


@lru_cache(maxsize=1)
def load() -> dict:
    p = catalog_path()
    if not p.is_file():
        return {"send": {}, "callback": {}, "tool": {}}
    try:
        return json.loads(p.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError):
        return {"send": {}, "callback": {}, "tool": {}}


def send_names() -> dict[str, list[str]]:
    return load().get("send") or {}


def callback_names() -> dict[str, list[str]]:
    return load().get("callback") or {}


def tool_calls() -> dict[str, dict]:
    return load().get("tool") or {}


def search(pattern: str, side: str = "both") -> dict[str, list[str]]:
    rx = re.compile(pattern, re.I)
    out: dict[str, list[str]] = {}
    for name, files in send_names().items():
        if side in ("send", "both") and rx.search(name):
            out.setdefault("send:" + name, files)
    for name, files in callback_names().items():
        if side in ("callback", "both") and rx.search(name):
            out.setdefault("callback:" + name, files)
    return out


def battle_related() -> dict[str, list[str]]:
    out: dict[str, list[str]] = {}
    for name, files in send_names().items():
        if BATTLE_KEYWORDS.search(name):
            out.setdefault("send:" + name, files)
    for name, files in callback_names().items():
        if BATTLE_KEYWORDS.search(name):
            out.setdefault("callback:" + name, files)
    return out


def signature(name: str) -> dict | None:
    return tool_calls().get(name)


def summary() -> dict[str, int]:
    return {
        "send": len(send_names()),
        "callback": len(callback_names()),
        "battle": len(battle_related()),
    }
