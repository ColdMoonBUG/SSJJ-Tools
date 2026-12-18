r"""游戏目录 / 帧率 / 画质 / 本地 CDN / 清理服务适配器。"""

from __future__ import annotations

import pathlib
from typing import Any

from core import paths


def game_dir() -> pathlib.Path:
    return paths.game_dir()


def battle_dir() -> pathlib.Path:
    return paths.battle_dir()


def lobby_dir() -> pathlib.Path:
    return paths.lobby_dir()


def scan_environment(**kwargs: Any) -> dict[str, Any]:
    import cleanup

    return cleanup.scan_environment(**kwargs)


def clean_local_abnormal(**kwargs: Any) -> dict[str, Any]:
    import cleanup

    return cleanup.clean_local_abnormal_files(**kwargs)


def clean_battle_leftovers(**kwargs: Any) -> dict[str, Any]:
    import cleanup

    return cleanup.clean_battle_leftovers(**kwargs)
