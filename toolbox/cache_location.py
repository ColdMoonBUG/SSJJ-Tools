# -*- coding: utf-8 -*-
"""Persist the reusable lobby/CDN resource cache outside version folders."""
import json
import os
import tempfile
from pathlib import Path


def config_path():
    base = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local")
    return base / "ssjj-toolbox" / "lobby_cache_location.json"


def selected_dir(default):
    try:
        saved = json.loads(config_path().read_text(encoding="utf-8"))
        path = Path(saved["path"])
        if path.is_absolute() and path.is_dir():
            return str(path.resolve())
    except (OSError, ValueError, TypeError, KeyError):
        pass
    return str(Path(default).resolve())


def set_dir(value):
    """Select an existing cache or create an empty one, without moving data."""
    raw = str(value or "").strip().strip('"')
    if not raw or not Path(raw).is_absolute() or raw.startswith("\\\\"):
        return False, "请选择本机磁盘上的绝对路径。"
    try:
        path = Path(raw).expanduser().resolve()
        if path == Path(path.anchor):
            return False, "不能直接选择磁盘根目录。"
        if (path / "lobby_res_cache").is_dir() and not any(path.glob("Lobby_*.swf")):
            path = path / "lobby_res_cache"
        path.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryFile(dir=path) as probe:
            probe.write(b"1")
        cfg = config_path()
        cfg.parent.mkdir(parents=True, exist_ok=True)
        temporary = cfg.with_suffix(".tmp")
        temporary.write_text(json.dumps({"path": str(path)}, ensure_ascii=False),
                             encoding="utf-8")
        os.replace(temporary, cfg)
        return True, str(path)
    except (OSError, ValueError) as exc:
        return False, "缓存目录不可用：%s" % exc
