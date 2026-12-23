r"""统一日志出口：一个文件 + 可选 stderr。

用法：``log = get_logger("skins"); log.info("...")``。
打包版（无控制台）只写文件，避免 print 到无效句柄。
"""

from __future__ import annotations

import datetime
import logging
import os
import pathlib
import sys

_STATE: dict[str, logging.Logger] = {}


def _log_path() -> pathlib.Path:
    try:
        from . import paths

        return paths.data_dir() / "toolbox.log"
    except Exception:
        return pathlib.Path("toolbox.log")


def get_logger(name: str = "toolbox", level: int = logging.INFO) -> logging.Logger:
    if name in _STATE:
        return _STATE[name]

    logger = logging.getLogger("ssjj." + name)
    logger.setLevel(level)
    logger.propagate = False

    fmt = logging.Formatter("%(asctime)s %(levelname)-5s %(name)s: %(message)s",
                            datefmt="%Y-%m-%d %H:%M:%S")

    path = _log_path()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        handler = logging.FileHandler(path, encoding="utf-8")
        handler.setFormatter(fmt)
        logger.addHandler(handler)
    except OSError:
        pass

    if sys.stderr is not None and not getattr(sys, "frozen", False):
        stream = logging.StreamHandler(sys.stderr)
        stream.setFormatter(fmt)
        logger.addHandler(stream)

    _STATE[name] = logger
    return logger


def rotate(max_bytes: int = 8 * 1024 * 1024) -> None:
    """日志超过阈值就改名（保留一代）。"""
    path = _log_path()
    try:
        if path.is_file() and path.stat().st_size > max_bytes:
            backup = path.with_suffix(path.suffix + ".1")
            os.replace(path, backup)
    except OSError:
        pass
