# -*- coding: utf-8 -*-
"""Local visual cleanup preferences consumed by the battle payload at startup."""
import json
import os
from pathlib import Path


OPTIONS = {
    "bomb_sites": False,
    "teammate_names": False,
}
CONFIG_PATH = Path(os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")) / "ssjj-toolbox" / "visual_cleanse.json"


def _write_state(state):
    CONFIG_PATH.parent.mkdir(parents=True, exist_ok=True)
    temp = CONFIG_PATH.with_suffix(".json.tmp")
    temp.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(temp, CONFIG_PATH)


def load():
    state = OPTIONS.copy()
    try:
        raw = json.loads(CONFIG_PATH.read_text(encoding="utf-8-sig"))
        if isinstance(raw, dict):
            for key in state:
                if isinstance(raw.get(key), bool):
                    state[key] = raw[key]
            if set(raw) - set(state):
                try:
                    _write_state(state)
                except OSError:
                    pass
    except (OSError, ValueError):
        pass
    return state


def save_option(key, enabled):
    if key not in OPTIONS:
        raise ValueError("未知的画面净化选项：%s" % key)
    state = load()
    state[key] = bool(enabled)
    _write_state(state)
    return state
