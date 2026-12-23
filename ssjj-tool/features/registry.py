r"""工具箱模块注册表：按企业级业务域统一声明全部功能模块、侧栏分组与路由。

业务域划分（4 大域 / 9 主模块 + 1 内嵌子视图路由兼容）：
  * 工作台     : 仪表盘与启动（dashboard）
  * 外观与体验 : 外观与换肤（skins）、直播与净化（streamer）、第三方准星（aim）
  * 大厅与玩法 : 冒险模式（adventure）、密码房助手（crack）
  * 性能与系统 : 帧率与画质（fps）、加速与资源（accel，内置资源库选项卡，兼容 res 路由）、系统维护（tools）
"""

from __future__ import annotations

import importlib
from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class ToolSpec:
    key: str
    title: str
    short_title: str
    glyph: str
    category: str
    page_module: str
    page_class: str
    description: str = ""
    nav_visible: bool = True
    nav_parent: str = ""

    def load_page_class(self) -> type[Any]:
        mod = importlib.import_module(self.page_module)
        return getattr(mod, self.page_class)

    def create_page(self, app: Any) -> Any:
        cls = self.load_page_class()
        return cls(app)


class FeatureRegistry:
    def __init__(self, specs: tuple[ToolSpec, ...] = ()) -> None:
        self._specs: dict[str, ToolSpec] = {}
        self._order: list[str] = []
        for spec in specs:
            self.register(spec)

    def register(self, spec: ToolSpec) -> None:
        if spec.key not in self._specs:
            self._order.append(spec.key)
        self._specs[spec.key] = spec

    def get(self, key: str) -> ToolSpec | None:
        return self._specs.get(key)

    def all_specs(self) -> list[ToolSpec]:
        return [self._specs[k] for k in self._order]

    def nav_specs(self) -> list[ToolSpec]:
        return [self._specs[k] for k in self._order if self._specs[k].nav_visible]

    def nav_groups(self) -> list[tuple[str, list[ToolSpec]]]:
        """按注册顺序返回 [(分组名, [ToolSpec, ...]), ...]，供左侧企业级导航栏渲染。"""
        groups: list[tuple[str, list[ToolSpec]]] = []
        idx: dict[str, int] = {}
        for spec in self.nav_specs():
            if spec.category not in idx:
                idx[spec.category] = len(groups)
                groups.append((spec.category, []))
            groups[idx[spec.category]][1].append(spec)
        return groups

    def nav_target_key(self, key: str) -> str:
        spec = self._specs.get(key)
        if spec and spec.nav_parent:
            return spec.nav_parent
        return key

    def keys(self) -> list[str]:
        return list(self._order)


BUILTIN_TOOLS: tuple[ToolSpec, ...] = (
    ToolSpec(
        key="dashboard",
        title="仪表盘与启动",
        short_title="启动",
        glyph="\uE80F",
        category="工作台",
        page_module="ui.pages.dashboard",
        page_class="DashboardPage",
        description="游戏运行状态总览、快捷登录与纯净/换肤双模式一键启动",
    ),
    ToolSpec(
        key="skins",
        title="外观与换肤",
        short_title="外观",
        glyph="\uE790",
        category="外观与体验",
        page_module="ui.pages.skins",
        page_class="SkinsPage",
        description="武器建模/官方涂装替换规则、皮肤目录同步与第三方自定义 Mod",
    ),
    ToolSpec(
        key="streamer",
        title="直播与净化",
        short_title="直播",
        glyph="\uE714",
        category="外观与体验",
        page_module="ui.pages.streamer",
        page_class="StreamerPage",
        description="大厅与局内隐私伪装（昵称/区服/战队/VIP）、战斗画面净化与对局发言屏蔽",
    ),
    ToolSpec(
        key="aim",
        title="第三方准星",
        short_title="准星",
        glyph="\uE9D9",
        category="外观与体验",
        page_module="ui.pages.aim",
        page_class="AimPage",
        description="独立透明叠层准星、实时矢量预览与竞技预设",
    ),
    ToolSpec(
        key="macro",
        title="宏功能",
        short_title="宏功能",
        glyph="\uE765",
        category="外观与体验",
        page_module="ui.pages.macro",
        page_class="MacroPage",
        description="瞬狙 / 连跳功能开关（本机输入模拟，不改动游戏数据）",
    ),
    ToolSpec(
        key="backgrounds",
        title="自定义背景",
        short_title="自定义背景",
        glyph="\uEB9F",
        category="外观与体验",
        page_module="ui.pages.backgrounds",
        page_class="BackgroundsPage",
        description="独立自定义启动器、大厅预加载与进战斗加载背景图（本地图片或 API 接口）",
    ),
    ToolSpec(
        key="adventure",
        title="冒险模式",
        short_title="冒险",
        glyph="\uE7C1",
        category="大厅与玩法",
        page_module="ui.pages.adventure",
        page_class="AdventurePage",
        description="514 大厅数据通道：一键启桥注入、中文背包、校验 RPC 与模型资产",
    ),
    ToolSpec(
        key="crack",
        title="密码房助手",
        short_title="密码房",
        glyph="\uE72E",
        category="大厅与玩法",
        page_module="ui.pages.crack",
        page_class="CrackPage",
        description="按频道浏览加密房间并在安全限速下进行密码测试",
    ),
    ToolSpec(
        key="fps",
        title="帧率与画质",
        short_title="帧率",
        glyph="\uE7FC",
        category="性能与系统",
        page_module="ui.pages.fps",
        page_class="FpsPage",
        description="战斗端帧率上限与画质预设、大厅 SWF 帧率与动效管理",
    ),
    ToolSpec(
        key="accel",
        title="加速与资源",
        short_title="加速",
        glyph="\uE896",
        category="性能与系统",
        page_module="ui.pages.accel",
        page_class="AccelPage",
        description="本地 CDN 加速服务、大厅缓存目录与战斗资源离线预载",
    ),
    ToolSpec(
        key="res",
        title="资源缓存库",
        short_title="资源",
        glyph="\uE8B7",
        category="性能与系统",
        page_module="ui.pages.resources",
        page_class="ResourcesPage",
        description="大厅资源覆盖率与战斗 AssetBundle 预载（已整合进加速与资源页）",
        nav_visible=False,
        nav_parent="accel",
    ),
    ToolSpec(
        key="tools",
        title="系统维护",
        short_title="维护",
        glyph="\uE713",
        category="性能与系统",
        page_module="ui.pages.settings",
        page_class="SettingsPage",
        description="环境体检、游戏目录识别、代理基线收敛、驱动管理、诊断导出与更新",
    ),
)

_DEFAULT_REGISTRY = FeatureRegistry(BUILTIN_TOOLS)


def default_registry() -> FeatureRegistry:
    return _DEFAULT_REGISTRY
