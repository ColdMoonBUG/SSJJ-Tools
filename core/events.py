r"""线程安全事件总线：解耦 services / features 与 UI 刷新。

用法::

    from core.events import bus
    bus.subscribe("adventure.status", on_status)
    bus.emit("adventure.status", {"connected": 1})
"""

from __future__ import annotations

import threading
from typing import Any, Callable

from .log import get_logger

EventHandler = Callable[[Any], None]
_log = get_logger("events")


class EventBus:
    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._handlers: dict[str, list[EventHandler]] = {}

    def subscribe(self, topic: str, handler: EventHandler) -> EventHandler:
        with self._lock:
            lst = self._handlers.setdefault(topic, [])
            if handler not in lst:
                lst.append(handler)
        return handler

    def unsubscribe(self, topic: str, handler: EventHandler) -> None:
        with self._lock:
            lst = self._handlers.get(topic)
            if lst and handler in lst:
                lst.remove(handler)
                if not lst:
                    self._handlers.pop(topic, None)

    def emit(self, topic: str, payload: Any = None) -> int:
        with self._lock:
            targets = list(self._handlers.get(topic, ())) + list(self._handlers.get("*", ()))
        delivered = 0
        for handler in targets:
            try:
                handler(payload)
                delivered += 1
            except Exception:  # noqa: BLE001 - 单个订阅者异常不应阻断总线
                _log.exception("event handler failed on topic=%s", topic)
        return delivered

    def clear(self, topic: str | None = None) -> None:
        with self._lock:
            if topic is None:
                self._handlers.clear()
            else:
                self._handlers.pop(topic, None)


bus = EventBus()
