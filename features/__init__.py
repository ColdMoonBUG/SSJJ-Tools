r"""features：工具箱业务模块层（一个功能一个模块，面向 UI 与 CLI 暴露稳定契约）。"""

from __future__ import annotations

from .registry import FeatureRegistry, ToolSpec, default_registry

__all__ = ["FeatureRegistry", "ToolSpec", "default_registry"]
