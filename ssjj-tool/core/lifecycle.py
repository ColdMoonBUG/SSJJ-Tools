r"""应用生命周期管理器：统一注册后台服务，按序启动、逆序优雅关闭。

避免关闭窗口时遗漏 514 桥、代理巡检线程、加速守护或 hosts 还原。
"""

from __future__ import annotations

import threading
from dataclasses import dataclass
from typing import Callable

from .log import get_logger

HookFn = Callable[[], object]
_log = get_logger("lifecycle")


@dataclass
class _ServiceEntry:
    name: str
    order: int
    on_start: HookFn | None = None
    on_stop: HookFn | None = None


class LifecycleManager:
    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._entries: dict[str, _ServiceEntry] = {}

    def register(
        self,
        name: str,
        *,
        on_start: HookFn | None = None,
        on_stop: HookFn | None = None,
        order: int = 50,
    ) -> None:
        with self._lock:
            self._entries[name] = _ServiceEntry(
                name=name, order=order, on_start=on_start, on_stop=on_stop
            )

    def unregister(self, name: str) -> None:
        with self._lock:
            self._entries.pop(name, None)

    def registered_names(self) -> list[str]:
        with self._lock:
            return [e.name for e in sorted(self._entries.values(), key=lambda x: (x.order, x.name))]

    def start_all(self) -> list[tuple[str, bool, str]]:
        with self._lock:
            ordered = sorted(self._entries.values(), key=lambda x: (x.order, x.name))
        report: list[tuple[str, bool, str]] = []
        for entry in ordered:
            if entry.on_start is None:
                continue
            try:
                entry.on_start()
                report.append((entry.name, True, "started"))
            except Exception as exc:  # noqa: BLE001
                _log.exception("lifecycle start failed: %s", entry.name)
                report.append((entry.name, False, repr(exc)))
        return report

    def stop_all(self) -> list[tuple[str, bool, str]]:
        with self._lock:
            ordered = sorted(self._entries.values(), key=lambda x: (x.order, x.name), reverse=True)
        report: list[tuple[str, bool, str]] = []
        for entry in ordered:
            if entry.on_stop is None:
                continue
            try:
                entry.on_stop()
                report.append((entry.name, True, "stopped"))
            except Exception as exc:  # noqa: BLE001
                _log.exception("lifecycle stop failed: %s", entry.name)
                report.append((entry.name, False, repr(exc)))
        return report

    def clear(self) -> None:
        with self._lock:
            self._entries.clear()


lifecycle = LifecycleManager()


def register(
    name: str,
    *,
    on_start: HookFn | None = None,
    on_stop: HookFn | None = None,
    order: int = 50,
) -> None:
    lifecycle.register(name, on_start=on_start, on_stop=on_stop, order=order)


def unregister(name: str) -> None:
    lifecycle.unregister(name)


def registered_names() -> list[str]:
    return lifecycle.registered_names()


def start_all() -> list[tuple[str, bool, str]]:
    return lifecycle.start_all()


def stop_all() -> list[tuple[str, bool, str]]:
    return lifecycle.stop_all()


def clear() -> None:
    lifecycle.clear()
