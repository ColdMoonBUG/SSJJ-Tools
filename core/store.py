r"""统一 JSON 状态读写：原子写 + 旧文件按需迁移。

任何模块要落状态，都走这里：``store.load("skin_sync_state.json", {})`` /
``store.save("skin_sync_state.json", data)``。这样数据目录、编码、原子性只有一处实现。
"""

from __future__ import annotations

import json
import os
import pathlib
from typing import Any

from . import paths


def path_of(name: str) -> pathlib.Path:
    return paths.data_file(name)


def load(name: str, default: Any = None) -> Any:
    path = path_of(name)
    if not path.is_file():
        return default
    try:
        return json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError):
        return default


def save(name: str, data: Any, *, indent: int = 1) -> pathlib.Path:
    path = path_of(name)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=indent), encoding="utf-8")
    os.replace(tmp, path)          # 原子替换，避免半截文件
    return path


def merge(name: str, patch: dict) -> dict:
    """浅合并写入（读-改-写），用于只更新几个字段的场景。"""
    data = load(name, {})
    if not isinstance(data, dict):
        data = {}
    data.update(patch)
    save(name, data)
    return data
