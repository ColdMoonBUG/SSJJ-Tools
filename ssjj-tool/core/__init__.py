r"""core：工具箱底层基础设施（零上层依赖，仅依赖标准库）。

模块划分：
  * paths     —— 统一路径解析（数据 / 游戏 / 战斗端 / 缓存 / 随包资产）
  * store     —— 原子 JSON 状态读写
  * log       —— 统一日志出口与轮转
  * result    —— 统一业务返回对象 ServiceResult
  * events    —— 线程安全事件总线 EventBus
  * lifecycle —— 后台服务启动/关闭生命周期注册表
"""

from __future__ import annotations

from . import events, lifecycle, log, paths, result, store
from .events import EventBus, bus
from .lifecycle import LifecycleManager
from .log import get_logger
from .result import ServiceResult

__all__ = [
    "paths",
    "store",
    "log",
    "events",
    "result",
    "lifecycle",
    "get_logger",
    "ServiceResult",
    "EventBus",
    "bus",
    "LifecycleManager",
]
