# -*- coding: utf-8 -*-
"""战斗内发言屏蔽名单持久化与对局玩家读取（供 C# 载荷 ChatMute.cs 热加载）。"""
from __future__ import annotations

import json
import os
import re
from pathlib import Path

MAX_MUTED_PLAYERS = 200
MAX_NAME_LEN = 64
_SERVER_TAG_RE = re.compile(r"^\[(?:联通|电信|双线|[联电双])(?:[一二三四五六七八九]|[1-9])区?\]\s*")


def strip_server_tag(name: str) -> str:
    clean = (name or "").strip()
    if not clean:
        return ""
    stripped = _SERVER_TAG_RE.sub("", clean, count=1).strip()
    return stripped or clean


def _toolbox_dir() -> Path:
    base = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
    return Path(base) / "ssjj-toolbox"


def config_path() -> Path:
    return _toolbox_dir() / "chat_mute.json"


def players_path() -> Path:
    return _toolbox_dir() / "battle_chat_players.json"


def _normalize_list(items) -> list[str]:
    if not isinstance(items, (list, tuple)):
        return []
    result: list[str] = []
    seen: set[str] = set()
    for raw in items:
        if not isinstance(raw, str):
            continue
        name = raw.strip()
        if not name or len(name) > MAX_NAME_LEN:
            continue
        key = name.casefold()
        if key in seen:
            continue
        seen.add(key)
        result.append(name)
        if len(result) >= MAX_MUTED_PLAYERS:
            break
    return result


def _write_state(state: dict) -> None:
    path = config_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, path)


def load() -> dict:
    state = {"enabled": False, "muted_players": []}
    try:
        raw = json.loads(config_path().read_text(encoding="utf-8-sig"))
        if isinstance(raw, dict):
            state["enabled"] = bool(raw.get("enabled", False))
            state["muted_players"] = _normalize_list(raw.get("muted_players"))
    except (OSError, ValueError):
        pass
    return state


def save(enabled: bool, muted_players) -> dict:
    state = {
        "enabled": bool(enabled),
        "muted_players": _normalize_list(muted_players),
    }
    _write_state(state)
    return state


def set_enabled(enabled: bool) -> dict:
    state = load()
    return save(bool(enabled), state["muted_players"])


def add_player(name: str) -> tuple[bool, str, dict]:
    clean = (name or "").strip()
    if not clean:
        return False, "请输入要屏蔽的玩家昵称", load()
    if len(clean) > MAX_NAME_LEN:
        return False, "玩家昵称长度不能超过 %d 个字符" % MAX_NAME_LEN, load()

    state = load()
    players = list(state["muted_players"])
    key = clean.casefold()
    if any(p.casefold() == key for p in players):
        return False, "「%s」已在屏蔽名单中" % clean, state
    if len(players) >= MAX_MUTED_PLAYERS:
        return False, "屏蔽名单已达上限（%d 人）" % MAX_MUTED_PLAYERS, state

    was_empty = len(players) == 0
    players.append(clean)
    enabled = True if was_empty else state["enabled"]
    saved = save(enabled, players)
    return True, "已屏蔽「%s」（对局内约 0.5 秒生效）" % clean, saved


def remove_player(name: str) -> tuple[bool, str, dict]:
    clean = (name or "").strip()
    state = load()
    if not clean:
        return False, "请选择要取消屏蔽的玩家", state
    key = clean.casefold()
    remaining = [p for p in state["muted_players"] if p.casefold() != key]
    if len(remaining) == len(state["muted_players"]):
        return False, "屏蔽名单中未找到「%s」" % clean, state
    saved = save(state["enabled"], remaining)
    return True, "已取消屏蔽「%s」" % clean, saved


def clear_players() -> dict:
    state = load()
    return save(state["enabled"], [])


def recent_players() -> list[str]:
    try:
        raw = json.loads(players_path().read_text(encoding="utf-8-sig"))
        if isinstance(raw, dict):
            normalized = _normalize_list(raw.get("players"))
            deduped: list[str] = []
            idx_by_bare: dict[str, int] = {}
            for name in normalized:
                if name == "我":
                    continue
                bare = strip_server_tag(name)
                key = bare.casefold()
                has_tag = bare != name
                if key in idx_by_bare:
                    prev_idx = idx_by_bare[key]
                    prev = deduped[prev_idx]
                    if has_tag and strip_server_tag(prev) == prev:
                        deduped[prev_idx] = name
                    continue
                idx_by_bare[key] = len(deduped)
                deduped.append(name)
            return deduped
    except (OSError, ValueError):
        pass
    return []
