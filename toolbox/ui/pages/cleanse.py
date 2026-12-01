# -*- coding: utf-8 -*-
"""Three independent battle visual cleanup switches."""
from PySide6.QtWidgets import QCheckBox

import backend
from ui.widgets import Card, ScrollPage, dim, page_header


class CleansePage(ScrollPage):
    TITLE = "画面净化"

    def __init__(self, app):
        super().__init__(app)
        self.root.addWidget(page_header(
            "画面净化", "按需隐藏遮挡视野的战斗显示。三个开关互相独立，默认全部关闭。"))

        card = Card("战斗画面", "只改变本机显示；改动在退出并重新启动战斗端后生效。", glyph="\uE790")
        self.switches = {}
        for key, label, tip in (
            ("bomb_sites", "隐藏 A/B 包点白色标记", "隐藏包点的世界范围和屏幕标记，保留下包区域判定。"),
            ("teammate_names", "隐藏队友头顶名字", "只隐藏队友角色头顶的名字，不修改 Tab 计分板与玩家资料。"),
            ("battle_loading_background", "隐藏战斗启动加载背景图", "只隐藏进入战斗时的背景图片，保留进度条和加载提示。"),
        ):
            checkbox = QCheckBox(label)
            checkbox.setToolTip(tip)
            checkbox.toggled.connect(lambda checked, option=key: self._save(option, checked))
            self.switches[key] = checkbox
            card.add(checkbox)
            card.add(dim(tip, small=True))
        self.root.addWidget(card)
        self.message = dim("勾选后先退出当前战斗端，再启动新的一局。", small=True)
        self.root.addWidget(self.message)
        self.root.addStretch(1)
        self.refresh()

    def on_show(self):
        self.refresh()

    def refresh(self):
        state = backend.visual_cleanse_state()
        for key, checkbox in self.switches.items():
            checkbox.blockSignals(True)
            checkbox.setChecked(bool(state.get(key, False)))
            checkbox.blockSignals(False)

    def _save(self, key, enabled):
        try:
            backend.visual_cleanse_set(key, enabled)
            self.message.setText("已保存。退出并重新启动战斗端后生效。")
        except (OSError, ValueError) as exc:
            self.message.setText("保存失败：%s" % exc)
            self.refresh()
