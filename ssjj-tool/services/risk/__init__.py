r"""风险/代理/直播补丁服务适配器：统一包装底层 risk 包，供 features 层调用。"""

from __future__ import annotations

from typing import Any


def proxy_status_table() -> list[dict[str, Any]]:
    from risk import proxy_sync

    return proxy_sync.status_table()


def proxy_sync_all(force: bool = False, emit=None) -> dict[str, Any]:
    from risk import proxy_sync

    return proxy_sync.sync_all(force=force, emit=emit)


def proxy_remove_all(emit=None) -> dict[str, Any]:
    from risk import proxy_sync

    return proxy_sync.remove_all(emit=emit)


def proxy_start_watcher(interval: float = 6.0, emit=None):
    from risk import proxy_sync

    return proxy_sync.start_watcher(interval=interval, emit=emit)


def proxy_stop_watcher(timeout: float = 2.0) -> None:
    from risk import proxy_sync

    proxy_sync.stop_watcher(timeout=timeout)


def streamer_patch_status() -> dict[str, Any]:
    from risk import streamer_fix

    if hasattr(streamer_fix, "status"):
        return streamer_fix.status()
    return {}


def driver_enabled() -> bool:
    from risk import driver

    return bool(driver.enabled())


def driver_load() -> tuple[bool, str]:
    from risk import driver

    return driver.load()
