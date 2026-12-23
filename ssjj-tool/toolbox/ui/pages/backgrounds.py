# -*- coding: utf-8 -*-
"""自定义背景独立页：启动器背景图 / 大厅预加载背景图 / 进战斗加载背景图。"""
from __future__ import annotations

from PySide6.QtWidgets import (
    QCheckBox,
    QFileDialog,
    QHBoxLayout,
    QLineEdit,
    QPushButton,
)

import backend
from ui.widgets import Card, ScrollPage, dim, page_header


class BackgroundsPage(ScrollPage):
    TITLE = "自定义背景"

    def __init__(self, app):
        super().__init__(app)
        self._refreshing = False

        self.root.addWidget(page_header(
            "自定义背景图",
            "独立管理启动器、大厅预加载与进战斗加载三处背景图；均支持本地图片与 HTTPS 图片接口，关闭或恢复默认可 100% 还原。",
        ))

        self._controls = {}
        self._status_labels = {}

        specs = (
            (
                "launcher",
                "启动器背景图（WDlauncher / MicroClient）",
                "写入 res.zip (background-4399.png) 与 MicroClient64 皮肤底图，并自动同步两处 md5cache 校验清单。",
                "\uE770",
            ),
            (
                "lobby",
                "大厅预加载背景图（AirLobbyPreloader / preloaderui）",
                "纯本地替换 Lobby\\AirLobbyPreloader.swf 与 preloaderui.swf 内嵌大图，同步 Lobby md5cache 与外框缓存。",
                "\uE80F",
            ),
            (
                "loading",
                "进战斗加载背景图（Unity BattleLoading）",
                "局内直接挂接 BattleLoadingViewModel.Start 替换 Back / RpgBack（无需改包），同时同步 res.zip 战斗加载图与 sign_*.xml。",
                "\uE7FC",
            ),
        )

        for slot, title, desc, glyph in specs:
            card = Card(title, desc, glyph=glyph)
            r1 = QHBoxLayout()
            r1.setSpacing(8)
            chk = QCheckBox("启用此背景图")
            chk.toggled.connect(lambda on, s=slot: self._toggle(s, on))
            r1.addWidget(chk)
            r1.addStretch(1)
            btn_pick = QPushButton("选择本地图片…")
            btn_pick.setObjectName("Primary")
            btn_pick.clicked.connect(lambda _c=False, s=slot: self._pick_local(s))
            btn_clear = QPushButton("恢复默认")
            btn_clear.setObjectName("Danger")
            btn_clear.clicked.connect(lambda _c=False, s=slot: self._clear(s))
            r1.addWidget(btn_pick)
            r1.addWidget(btn_clear)
            card.add_layout(r1)

            r2 = QHBoxLayout()
            r2.setSpacing(8)
            ed = QLineEdit()
            ed.setPlaceholderText("本地图片路径，或填入图片直链 / 图片 API 接口（https://...）")
            btn_url = QPushButton("从接口拉取")
            btn_url.clicked.connect(lambda _c=False, s=slot: self._fetch_url(s))
            r2.addWidget(ed, 1)
            r2.addWidget(btn_url)
            card.add_layout(r2)

            lb = dim("当前：未设置（使用游戏默认背景）", small=True)
            lb.setWordWrap(True)
            card.add(lb)

            self._controls[slot] = (chk, ed)
            self._status_labels[slot] = lb
            self.root.addWidget(card)

        self.root.addStretch(1)

    def on_show(self):
        self.refresh()

    def refresh(self, force_text=False):
        if self._refreshing and not force_text:
            return
        self._refreshing = True

        def job(_w):
            return backend.bg_mod_load() or {}

        def done(cfg):
            self._refreshing = False
            self._apply_cfg(cfg or {}, force_text=force_text)

        self.app.run(job, on_done=done, quiet=True)

    def _apply_cfg(self, cfg, force_text=False):
        for slot in ("launcher", "lobby", "loading"):
            item = cfg.get(slot) or {}
            chk, ed = self._controls[slot]
            lb = self._status_labels[slot]
            chk.blockSignals(True)
            chk.setChecked(bool(item.get("enabled")))
            chk.blockSignals(False)
            display_val = str(
                item.get("image_url")
                or item.get("source_path")
                or item.get("image_path")
                or ""
            )
            if force_text or not ed.hasFocus():
                ed.setText(display_val)
            if item.get("image_path"):
                cnt = int(item.get("applied_count") or 0)
                st_txt = "已启用" if item.get("enabled") else "已关闭（已还原默认）"
                extra = " · 已同步 %d 处文件" % cnt if (item.get("enabled") and cnt > 0) else ""
                lb.setText("当前：%s%s｜来源：%s" % (st_txt, extra, item.get("source_name") or display_val))
            else:
                lb.setText("当前：未设置（使用游戏默认背景）")

    def _toggle(self, slot, enabled):
        _ok, msg, _cfg = backend.bg_mod_set_enabled(slot, enabled)
        self._status_labels[slot].setText(msg)
        self.app.notify(msg)
        self.refresh(force_text=False)

    def _pick_local(self, slot):
        p, _ = QFileDialog.getOpenFileName(
            self, "选择背景图片", "",
            "图片文件 (*.png *.jpg *.jpeg *.webp *.bmp *.gif);;所有文件 (*.*)",
        )
        if not p:
            return
        _ok, msg, _cfg = backend.bg_mod_set_local(slot, p)
        self.refresh(force_text=True)
        self._status_labels[slot].setText(msg)
        self.app.notify(msg)

    def _fetch_url(self, slot):
        _chk, ed = self._controls[slot]
        url = (ed.text() or "").strip()
        if not url:
            self._status_labels[slot].setText("请先输入图片直链或 API 接口地址")
            return
        self._status_labels[slot].setText("正在从接口拉取背景图…")

        def job(_w):
            return backend.bg_mod_set_url(slot, url)

        def done(res):
            if isinstance(res, tuple) and len(res) == 3:
                _ok, msg, _cfg = res
                self.refresh(force_text=True)
                self._status_labels[slot].setText(msg)
                self.app.notify(msg)

        self.app.run(job, on_done=done)

    def _clear(self, slot):
        _ok, msg, _cfg = backend.bg_mod_clear(slot)
        self.refresh(force_text=True)
        self._status_labels[slot].setText(msg)
        self.app.notify(msg)
