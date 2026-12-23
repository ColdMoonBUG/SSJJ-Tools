# -*- coding: utf-8 -*-
"""Keep the game's standard Preload path pointed at the selected cache directory."""
import json
import os
import subprocess
import time
from pathlib import Path


def _local():
    return Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local")


def official_dir():
    return _local() / "Wooduan" / "Preload"


def _state_file():
    return _local() / "ssjj-toolbox" / "preload_location.json"


def _state():
    try:
        return json.loads(_state_file().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _save_state(value):
    path = _state_file()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, path)


def selected_dir():
    official = official_dir()
    if official.is_junction():
        return str(official.resolve())
    return str(official)


def _same(a, b):
    return os.path.normcase(str(Path(a).resolve())) == os.path.normcase(str(Path(b).resolve()))


def _lexsame(a, b):
    return os.path.normcase(os.path.abspath(a)) == os.path.normcase(os.path.abspath(b))


def _junction(link, target):
    result = subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(target)],
                            capture_output=True, text=True, errors="replace",
                            creationflags=0x08000000)
    if result.returncode or not link.is_junction():
        raise OSError((result.stderr or result.stdout or "mklink /J failed").strip())


def set_dir(value):
    """Switch caches without deleting existing data; return (ok, message)."""
    official = official_dir()
    try:
        raw = str(value).strip()
        if not raw or not Path(raw).is_absolute() or raw.startswith("\\\\"):
            return False, "请选择本机磁盘上的绝对路径。"
        if "%" in raw or "!" in raw:
            return False, "路径不能包含 % 或 !。"
        target = Path(raw).expanduser().absolute()
        if target == Path(target.anchor):
            return False, "不能直接选择磁盘根目录。"
        try:
            common = os.path.commonpath((str(official.absolute()), str(target.resolve())))
        except ValueError:  # Different drives cannot contain one another.
            common = None
        if common and (_lexsame(common, official) or _lexsame(common, target.resolve())):
            if not _lexsame(target, official):
                return False, "下载目录不能包含官方缓存目录，也不能放在官方缓存目录内。"
        if _lexsame(target, official):
            if official.is_junction():
                official.rmdir()
                backup = Path(_state().get("backup") or "")
                if backup.is_dir() and _same(backup.parent, official.parent):
                    backup.rename(official)
                else:
                    official.mkdir(parents=True, exist_ok=True)
            _save_state({})
            return True, "已使用游戏默认目录：" + str(official)
        if _same(selected_dir(), target) and official.is_junction():
            return True, "已在使用：" + str(target)
        if target.is_symlink() or target.is_junction():
            return False, "请选择普通文件夹，不要选择链接目录。"
        target.mkdir(parents=True, exist_ok=True)
        official.parent.mkdir(parents=True, exist_ok=True)
        previous = official.resolve() if official.is_junction() else None
        state = _state()
        backup = None
        if official.is_junction():
            official.rmdir()
        elif official.exists():
            backup = official.parent / ("Preload.backup-" + time.strftime("%Y%m%d-%H%M%S"))
            if backup.exists():
                return False, "备份路径已存在，请稍后重试。"
            official.rename(backup)
        try:
            _junction(official, target)
            if backup:
                state["backup"] = str(backup)
            state["selected"] = str(target)
            _save_state(state)
        except Exception:
            if official.is_junction():
                official.rmdir()
            if backup:
                backup.rename(official)
            elif previous:
                _junction(official, previous)
            raise
        note = ("；旧缓存保存在 " + str(backup)) if backup else ""
        return True, "下载路径已设为 " + str(target) + note
    except (OSError, ValueError) as exc:
        return False, "切换下载目录失败：" + str(exc)
