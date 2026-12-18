# -*- coding: utf-8 -*-
"""第三方准星编辑器：带实时矢量预览画布、修复重叠网格、支持竞技预设与生命周期清理。"""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (QComboBox, QGridLayout, QHBoxLayout, QLabel,
                               QPushButton, QSlider, QSpinBox, QVBoxLayout)

from core import lifecycle
import overlay_crosshair as ov
from ui.widgets import (Badge, Card, CrosshairPreviewCanvas, ScrollPage, dim,
                        page_header)

_LIFECYCLE_REGISTERED = False


class AimPage(ScrollPage):
    TITLE = "第三方准星"

    def __init__(self, app):
        super().__init__(app)
        global _LIFECYCLE_REGISTERED
        if not _LIFECYCLE_REGISTERED:
            lifecycle.register("crosshair_overlay", on_stop=ov.stop, order=30)
            _LIFECYCLE_REGISTERED = True

        self.cfg = ov.load_config()
        self._building = True

        self.badge = Badge("已停止")
        self.root.addWidget(page_header(
            "第三方准星",
            "独立透明窗口叠层绘制（鼠标完全穿透、不修改游戏内存），提供实时矢量预览与竞技预设。",
            extra=self.badge,
        ))

        cols = self.responsive_columns(920)

        # ========================================================== 左栏：实时预览 + 开关 + 预设
        left = QVBoxLayout()
        left.setSpacing(14)

        preview_card = Card("实时预览与开关", "调整右侧参数时实时重绘预览；启用后切入游戏即可显示。", glyph="\uE9D9")
        self.preview = CrosshairPreviewCanvas()
        preview_card.add(self.preview)

        row0 = QHBoxLayout()
        row0.setSpacing(8)
        self.btn_on = QPushButton("启动准星")
        self.btn_on.setObjectName("Primary")
        self.btn_on.clicked.connect(self._start)
        self.btn_off = QPushButton("关闭准星")
        self.btn_off.setObjectName("Danger")
        self.btn_off.clicked.connect(self._stop)
        self.chk_game_only = QComboBox()
        self.chk_game_only.addItem("仅游戏前台显示", 1)
        self.chk_game_only.addItem("桌面与游戏始终显示", 0)
        self.chk_game_only.currentIndexChanged.connect(self._apply)
        row0.addWidget(self.btn_on)
        row0.addWidget(self.btn_off)
        row0.addWidget(self.chk_game_only, 1)
        preview_card.add_layout(row0)

        self.lb_msg = dim("提示：修改参数会自动保存并实时同步到覆盖层。", small=True)
        self.lb_msg.setWordWrap(True)
        preview_card.add(self.lb_msg)
        left.addWidget(preview_card)

        preset_card = Card("快速竞技预设", "一键切换常用 FPS 竞技准星样式。")
        prow = QGridLayout()
        prow.setHorizontalSpacing(8)
        prow.setVerticalSpacing(8)
        presets = (
            ("经典绿十字", {"shape": "cross", "color": [0, 255, 70], "length": 10, "gap": 5, "thickness": 2, "outline": 1, "dot_size": 0}),
            ("细线中心点", {"shape": "cross", "color": [0, 255, 70], "length": 6, "gap": 4, "thickness": 1, "outline": 0, "dot_size": 2}),
            ("狙击红点", {"shape": "dot", "color": [255, 60, 60], "dot_size": 6, "thickness": 2, "outline": 1}),
            ("战术圆环", {"shape": "circle", "color": [0, 255, 70], "circle_radius": 10, "thickness": 2, "outline": 1, "dot_size": 2}),
            ("T 型压枪", {"shape": "t", "color": [255, 220, 40], "length": 10, "gap": 4, "thickness": 2, "outline": 1, "dot_size": 0}),
            ("青色星形", {"shape": "star", "color": [0, 217, 255], "spokes": 6, "length": 8, "gap": 4, "thickness": 2, "outline": 1, "dot_size": 0}),
        )
        for i, (label, preset) in enumerate(presets):
            btn = QPushButton(label)
            btn.clicked.connect(lambda _=False, p=preset, n=label: self._preset(p, n))
            prow.addWidget(btn, i // 3, i % 3)
        preset_card.add_layout(prow)
        left.addWidget(preset_card)
        left.addStretch(1)
        cols.addLayout(left, 5)

        # ========================================================== 右栏：几何 + 颜色 + 偏移
        right = QVBoxLayout()
        right.setSpacing(14)

        geom_card = Card("几何形状与尺寸", "选择基础样式并精细调整线长、间隙、线宽与黑描边。")
        g1 = QGridLayout()
        g1.setHorizontalSpacing(14)
        g1.setVerticalSpacing(10)

        self.cb_shape = QComboBox()
        for key, name in (
            ("cross", "十字准星"),
            ("dot", "中心圆点"),
            ("circle", "战术圆环"),
            ("t", "T 型准星"),
            ("star", "星形（自定义线数）"),
        ):
            self.cb_shape.addItem(name, key)
        self.cb_shape.currentIndexChanged.connect(self._on_shape_ui_changed)
        g1.addWidget(dim("准星样式"), 0, 0)
        g1.addWidget(self.cb_shape, 0, 1, 1, 3)

        # 严格从第 1 行起按 (row, col) 整齐排布，彻底消除重叠！
        self.sp_length = self._spin_at(g1, 1, 0, "线长", 1, 100)
        self.sp_gap = self._spin_at(g1, 1, 2, "中心间隙", 0, 50)
        self.sp_thick = self._spin_at(g1, 2, 0, "线宽", 1, 12)
        self.sp_outline = self._spin_at(g1, 2, 2, "黑色描边", 0, 6)
        self.sp_dot = self._spin_at(g1, 3, 0, "中心点直径", 0, 24)
        self.sp_circle = self._spin_at(g1, 3, 2, "圆环半径", 2, 80)
        self.sp_spokes = self._spin_at(g1, 4, 0, "星形线数", 1, 12)
        g1.setColumnStretch(1, 1)
        g1.setColumnStretch(3, 1)
        geom_card.add_layout(g1)
        right.addWidget(geom_card)

        color_card = Card("颜色与透明度", "支持完整 RGB 调色与 Alpha 不透明度控制。")
        g2 = QGridLayout()
        g2.setHorizontalSpacing(12)
        g2.setVerticalSpacing(8)
        self.sl_r, self.lb_r = self._slider(g2, 0, "红 R")
        self.sl_g, self.lb_g = self._slider(g2, 1, "绿 G")
        self.sl_b, self.lb_b = self._slider(g2, 2, "蓝 B")
        self.sl_alpha, self.lb_alpha = self._slider(g2, 3, "透明度")
        self.sw_color = QLabel("")
        self.sw_color.setFixedSize(72, 22)
        g2.addWidget(dim("色块"), 4, 0)
        g2.addWidget(self.sw_color, 4, 1, Qt.AlignLeft)
        g2.setColumnStretch(1, 1)
        color_card.add_layout(g2)
        right.addWidget(color_card)

        pos_card = Card("屏幕中心微调（像素偏移）", "适配特殊分辨率或窗口边框导致的像素偏差。")
        g3 = QGridLayout()
        g3.setHorizontalSpacing(14)
        g3.setVerticalSpacing(8)
        self.sp_ox = self._spin_at(g3, 0, 0, "水平偏移 X", -400, 400)
        self.sp_oy = self._spin_at(g3, 0, 2, "垂直偏移 Y", -400, 400)
        btn_reset_pos = QPushButton("归零")
        btn_reset_pos.clicked.connect(self._reset_offset)
        g3.addWidget(btn_reset_pos, 0, 4)
        g3.setColumnStretch(1, 1)
        g3.setColumnStretch(3, 1)
        pos_card.add_layout(g3)
        right.addWidget(pos_card)
        right.addStretch(1)
        cols.addLayout(right, 6)

        self.root.addLayout(cols)
        self.root.addStretch(1)

        self._load_into_ui()
        self._building = False
        self._sync_badge()

    def _spin_at(self, grid: QGridLayout, row: int, col: int, label: str, lo: int, hi: int) -> QSpinBox:
        sp = QSpinBox()
        sp.setRange(lo, hi)
        sp.setMinimumWidth(84)
        sp.valueChanged.connect(self._apply)
        grid.addWidget(dim(label), row, col)
        grid.addWidget(sp, row, col + 1)
        return sp

    def _slider(self, grid: QGridLayout, row: int, label: str, maximum: int = 255):
        sl = QSlider(Qt.Horizontal)
        sl.setRange(0, maximum)
        val_lb = dim("0", small=True)
        val_lb.setFixedWidth(34)
        val_lb.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        sl.valueChanged.connect(lambda v, lb=val_lb: lb.setText(str(v)))
        sl.valueChanged.connect(self._apply)
        grid.addWidget(dim(label), row, 0)
        grid.addWidget(sl, row, 1)
        grid.addWidget(val_lb, row, 2)
        return sl, val_lb

    def _load_into_ui(self) -> None:
        prev = self._building
        self._building = True
        try:
            c = self.cfg
            idx = self.cb_shape.findData(str(c.get("shape") or "cross"))
            if idx >= 0:
                self.cb_shape.setCurrentIndex(idx)
            self.sp_spokes.setValue(int(c.get("spokes", 4)))
            self.sp_length.setValue(int(c.get("length", 10)))
            self.sp_gap.setValue(int(c.get("gap", 5)))
            self.sp_thick.setValue(int(c.get("thickness", 2)))
            self.sp_dot.setValue(int(c.get("dot_size", 0)))
            self.sp_circle.setValue(int(c.get("circle_radius", 12)))
            self.sp_outline.setValue(int(c.get("outline", 1)))
            self.sl_alpha.setValue(int(c.get("alpha", 255)))
            col = list(c.get("color") or [0, 255, 70])
            self.sl_r.setValue(int(col[0]))
            self.sl_g.setValue(int(col[1]))
            self.sl_b.setValue(int(col[2]))
            self.sp_ox.setValue(int(c.get("offset_x", 0)))
            self.sp_oy.setValue(int(c.get("offset_y", 0)))
            gi = self.chk_game_only.findData(1 if c.get("only_in_game", True) else 0)
            if gi >= 0:
                self.chk_game_only.setCurrentIndex(gi)
            self._update_swatch()
            self._shape_changed()
            self.preview.set_config(self.cfg)
        finally:
            self._building = prev

    def _collect(self) -> dict:
        self.cfg.update({
            "shape": self.cb_shape.currentData() or "cross",
            "spokes": self.sp_spokes.value(),
            "length": self.sp_length.value(),
            "gap": self.sp_gap.value(),
            "thickness": self.sp_thick.value(),
            "dot_size": self.sp_dot.value(),
            "circle_radius": self.sp_circle.value(),
            "outline": self.sp_outline.value(),
            "alpha": self.sl_alpha.value(),
            "color": [self.sl_r.value(), self.sl_g.value(), self.sl_b.value()],
            "offset_x": self.sp_ox.value(),
            "offset_y": self.sp_oy.value(),
            "only_in_game": bool(self.chk_game_only.currentData()),
        })
        return self.cfg

    def _update_swatch(self) -> None:
        c = QColor(self.sl_r.value(), self.sl_g.value(), self.sl_b.value())
        self.sw_color.setStyleSheet(
            "background:%s;border:1px solid #35485D;border-radius:4px;" % c.name()
        )

    def _shape_changed(self) -> None:
        shape = self.cb_shape.currentData()
        self.sp_spokes.setEnabled(shape == "star")
        self.sp_circle.setEnabled(shape == "circle")

    def _on_shape_ui_changed(self) -> None:
        self._shape_changed()
        self._apply()

    def _sync_badge(self) -> None:
        on = bool(self.cfg.get("enabled"))
        self.badge.set_state("运行中" if on else "已停止", "ok" if on else "")

    def _apply(self) -> None:
        if self._building:
            return
        cfg = self._collect()
        self._update_swatch()
        self.preview.set_config(cfg)
        ov.update(cfg)
        self._sync_badge()
        self.lb_msg.setText("已实时更新并保存配置。")

    def _reset_offset(self) -> None:
        self._building = True
        self.sp_ox.setValue(0)
        self.sp_oy.setValue(0)
        self._building = False
        self._apply()

    def _preset(self, preset: dict, label: str = "") -> None:
        self.cfg.update(preset)
        self._load_into_ui()
        self._apply()
        self.lb_msg.setText("已套用预设：%s" % (label or "自定义"))

    def _start(self) -> None:
        cfg = self._collect()
        cfg["enabled"] = True
        ov.start(cfg)
        self.preview.set_config(cfg)
        self._sync_badge()
        self.lb_msg.setText("准星叠层已启动，切入游戏窗口即可显示（鼠标完全穿透）。")
        if hasattr(self.app, "notify"):
            self.app.notify("第三方准星已启动")

    def _stop(self) -> None:
        ov.stop()
        self.cfg["enabled"] = False
        self._sync_badge()
        self.lb_msg.setText("准星叠层已关闭。")
        if hasattr(self.app, "notify"):
            self.app.notify("第三方准星已关闭")
