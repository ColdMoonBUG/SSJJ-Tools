# -*- coding: utf-8 -*-
"""冒险模式页：统一通过 features.adventure 驱动 514 桥接、背包视图、RPC 操作与模型资产。"""
from __future__ import annotations

from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QHBoxLayout,
    QHeaderView,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QSpinBox,
    QTableWidget,
    QTableWidgetItem,
)

import backend
from core import ServiceResult
from features.adventure import get_service
from services.bridge.item_db import ITEM_TYPES
from ui.widgets import Badge, Card, ScrollPage, dim, page_header


class AdventurePage(ScrollPage):
    TITLE = "冒险模式"

    def __init__(self, app):
        super().__init__(app)
        self.svc = get_service()
        self.items: dict[str, dict] = {}

        self.root.addWidget(page_header(
            "冒险模式（514 大厅数据通道）",
            "先启 514 监听再注入微端：读取实时背包与中文物品名，支持一键装备、进战斗、开礼包、芯片分解/合成与模型资产查看。"
            "所有写操作均向游戏发送真实 RPC，由服务端裁决。",
        ))

        self.root.addWidget(self._build_status_card())
        self.root.addWidget(self._build_storage_card())
        self.root.addWidget(self._build_actions_card())
        self.root.addStretch(1)

    # ------------------------------------------------------------ UI 构建
    def _build_status_card(self):
        card = Card(
            "514 通道状态",
            "操作顺序：① 启动官方微端并登录大厅 → ② 点「启动并注入」→ ③ 看到连接数 ≥1 后点「刷新库存」。",
            glyph="\uE768",
        )
        self.badge_bridge = Badge("未启动")
        card.add_header_widget(self.badge_bridge)

        self.lb_status = dim("尚未检查", small=True)
        self.lb_status.setWordWrap(True)
        card.add(self.lb_status)

        self.lb_hint = dim("", small=True)
        self.lb_hint.setWordWrap(True)
        card.add(self.lb_hint)

        self.lb_assets = dim("模型索引：尚未统计", small=True)
        self.lb_assets.setWordWrap(True)
        card.add(self.lb_assets)

        row = QHBoxLayout()
        row.setSpacing(8)
        self.btn_inject = QPushButton("启动并注入")
        self.btn_inject.setObjectName("Primary")
        self.btn_inject.clicked.connect(self._start_and_inject)
        self.btn_refresh = QPushButton("刷新库存")
        self.btn_refresh.clicked.connect(lambda: self._load_storage(live=True))
        self.btn_status = QPushButton("检查状态")
        self.btn_status.clicked.connect(self._check_status)
        self.btn_offline = QPushButton("导入离线快照")
        self.btn_offline.setToolTip("从 C:\\mp_userdata.json 或 C:\\ar_login_frame.bin 导入库存用于离线查看")
        self.btn_offline.clicked.connect(self._load_offline)
        self.btn_stop = QPushButton("停止桥")
        self.btn_stop.clicked.connect(self._stop_bridge)
        for btn in (self.btn_inject, self.btn_refresh, self.btn_status, self.btn_offline, self.btn_stop):
            row.addWidget(btn)
        row.addStretch(1)
        card.add_layout(row)
        return card

    def _build_storage_card(self):
        card = Card(
            "背包库存",
            "自动按物品类型匹配中文名；支持按名称/tid 搜索、按分类筛选，选中行后可执行下方操作或查看模型资产。",
            glyph="\uE790",
        )
        self.badge_count = Badge("0 件")
        card.add_header_widget(self.badge_count)

        row = QHBoxLayout()
        row.setSpacing(8)
        self.ed_search = QLineEdit()
        self.ed_search.setPlaceholderText("搜索中文名 / tid")
        self.ed_search.textChanged.connect(self._refill_table)
        self.cmb_type = QComboBox()
        self.cmb_type.addItem("全部类型", 0)
        for tid, name in ITEM_TYPES.items():
            self.cmb_type.addItem(name, tid)
        self.cmb_type.currentIndexChanged.connect(self._refill_table)
        self.btn_assets = QPushButton("查看模型资产")
        self.btn_assets.clicked.connect(self._show_assets)
        row.addWidget(dim("搜索"))
        row.addWidget(self.ed_search, 1)
        row.addWidget(dim("类型"))
        row.addWidget(self.cmb_type)
        row.addWidget(self.btn_assets)
        card.add_layout(row)

        self.tbl = QTableWidget(0, 5)
        self.tbl.setHorizontalHeaderLabels(["名称", "tid", "类型", "数量", "装备位"])
        self.tbl.verticalHeader().setVisible(False)
        self.tbl.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.tbl.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.tbl.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.tbl.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        self.tbl.setMinimumHeight(260)
        card.add(self.tbl)

        self.lb_storage_msg = dim("", small=True)
        self.lb_storage_msg.setWordWrap(True)
        card.add(self.lb_storage_msg)
        return card

    def _build_actions_card(self):
        card = Card(
            "批量动作（RPC）",
            "只对表格中选中的行生效；已按游戏客户端协议对齐参数格式，最终结果以服务端回包为准。",
            glyph="\uE7FC",
        )

        # 参数行：背包号 / 槽位 / 礼包开启模式
        cfg_row = QHBoxLayout()
        cfg_row.setSpacing(10)
        cfg_row.addWidget(dim("装备背包号"))
        self.sp_bag = QSpinBox()
        self.sp_bag.setRange(0, 15)
        self.sp_bag.setValue(0)
        cfg_row.addWidget(self.sp_bag)

        cfg_row.addWidget(dim("进战斗槽位"))
        self.sp_slot = QSpinBox()
        self.sp_slot.setRange(0, 15)
        self.sp_slot.setValue(0)
        cfg_row.addWidget(self.sp_slot)

        self.chk_open_all = QCheckBox("开启所选礼包全部数量")
        self.chk_open_all.setChecked(False)
        cfg_row.addWidget(self.chk_open_all)
        cfg_row.addStretch(1)
        card.add_layout(cfg_row)

        row1 = QHBoxLayout()
        row1.setSpacing(8)
        self.btn_equip = QPushButton("一键装备所选")
        self.btn_equip.clicked.connect(self._equip_selected)
        self.btn_battle = QPushButton("带当前配置进战斗")
        self.btn_battle.clicked.connect(self._enter_battle)
        self.btn_open_pack = QPushButton("开启所选礼包")
        self.btn_open_pack.clicked.connect(self._open_packs)
        for btn in (self.btn_equip, self.btn_battle, self.btn_open_pack):
            row1.addWidget(btn)
        row1.addStretch(1)
        card.add_layout(row1)

        row2 = QHBoxLayout()
        row2.setSpacing(8)
        self.btn_chip_break = QPushButton("分解所选芯片")
        self.btn_chip_break.clicked.connect(self._decompose_chips)
        self.btn_chip_make = QPushButton("合成所选芯片（每3枚）")
        self.btn_chip_make.clicked.connect(self._restructure_chips)
        self.btn_export = QPushButton("导出库存 JSON")
        self.btn_export.clicked.connect(self._export)
        for btn in (self.btn_chip_break, self.btn_chip_make, self.btn_export):
            row2.addWidget(btn)
        row2.addStretch(1)
        card.add_layout(row2)

        self.lb_action_msg = dim("", small=True)
        self.lb_action_msg.setWordWrap(True)
        card.add(self.lb_action_msg)
        return card

    # ------------------------------------------------------------ 生命周期与状态
    def on_show(self):
        self._check_status()

    def _apply_status(self, res: ServiceResult | None):
        if not isinstance(res, ServiceResult) or not res.ok:
            err = res.summary if isinstance(res, ServiceResult) else "状态检查失败"
            self.lb_status.setText(err)
            self.badge_bridge.set_state("异常", "warn")
            return
        info = res.data or {}
        listening = bool(info.get("listening"))
        connected = int(info.get("connected") or 0)
        endpoints = info.get("endpoints") or []
        pid = info.get("process")
        injected = info.get("injected")
        cat = info.get("catalog") or {}
        assets = info.get("assets") or {}

        port_txt = "本机监听中" if listening else ("空闲" if info.get("port_free") else "被外部占用")
        inj_txt = "是" if injected else ("否" if pid else "-")
        text = (
            "DLL=%s · 514端口=%s · 连接数=%d · 端点=%d · 微端PID=%s · 已注入=%s · RPC send=%s/cb=%s"
            % (
                "就位" if info.get("payload_exists") else "缺失",
                port_txt,
                connected,
                len(endpoints),
                pid or "未运行",
                inj_txt,
                cat.get("send", 0),
                cat.get("callback", 0),
            )
        )
        if info.get("process_error") and not pid:
            text += " · %s" % info["process_error"]
        self.lb_status.setText(text)
        self.lb_hint.setText("提示：" + str(info.get("hint") or ""))
        self.lb_assets.setText(
            "模型索引：模型包 %d 个 · 已解析资产 %d 个（选中武器行点「查看模型资产」）"
            % (int(assets.get("model_bundles") or 0), int(assets.get("parsed_assets") or 0))
        )

        if connected > 0:
            self.badge_bridge.set_state("已连接 (%d)" % connected, "ok")
        elif listening:
            self.badge_bridge.set_state("监听中", "")
        elif injected:
            self.badge_bridge.set_state("已注入(待连)", "warn")
        else:
            self.badge_bridge.set_state("未启动", "")

    def _check_status(self):
        self.run(lambda _w: self.svc.get_status(), on_done=self._apply_status, quiet=True)

    def _start_and_inject(self):
        self.lb_hint.setText("正在启动 514 桥并注入微端，请稍候…")

        def done(res: ServiceResult | None):
            if isinstance(res, ServiceResult):
                self.lb_action_msg.setText(res.summary)
                self.app.notify(res.summary)
            else:
                self.lb_action_msg.setText("注入任务异常中止")
            self._check_status()

        self.run(lambda _w: self.svc.start_and_inject(), on_done=done)

    def _stop_bridge(self):
        def done(res: ServiceResult | None):
            if isinstance(res, ServiceResult):
                self.lb_action_msg.setText(res.summary)
                self.app.notify(res.summary)
            self._check_status()

        self.run(lambda _w: self.svc.stop(), on_done=done)

    def _apply_storage_result(self, res: ServiceResult | None):
        if not isinstance(res, ServiceResult):
            self.lb_storage_msg.setText("读取库存发生未知异常")
            self.app.notify("读取库存失败")
            return
        if not res.ok:
            self.lb_storage_msg.setText("刷新失败：" + res.summary)
            self.app.notify(res.summary)
            return
        payload = res.data or {}
        self.items = payload.get("items") or {}
        self._refill_table()
        self.lb_storage_msg.setText(res.summary)
        self.app.notify("已载入 %d 件库存物品" % len(self.items))

    def _load_storage(self, live=True):
        self.lb_storage_msg.setText("正在通过 514 桥请求实时库存…")
        self.run(lambda _w: self.svc.load_storage(live=live, timeout=12.0), on_done=self._apply_storage_result)

    def _load_offline(self):
        self.lb_storage_msg.setText("正在查找本地离线库存快照…")
        self.run(lambda _w: self.svc.load_offline_snapshot(), on_done=self._apply_storage_result)

    # ------------------------------------------------------------ 表格视图
    def _filtered(self):
        query = self.ed_search.text().strip().lower()
        want_type = self.cmb_type.currentData() or 0
        out = []
        for tid, item in self.items.items():
            if want_type and item.get("type") != want_type:
                continue
            name = str(item.get("name") or "")
            if query and query not in name.lower() and query not in str(tid):
                continue
            out.append((tid, item))
        out.sort(key=lambda kv: (kv[1].get("type") or 999, kv[1].get("name") or "", kv[0]))
        return out

    def _refill_table(self):
        rows = self._filtered()
        self.tbl.setRowCount(len(rows))
        for r, (tid, item) in enumerate(rows):
            name = item.get("name") or ("未命名 #%s" % tid)
            t_label = ITEM_TYPES.get(item.get("type"), str(item.get("type")))
            slots = []
            if isinstance(item.get("equip_pvp"), int) and item["equip_pvp"] > 0:
                slots.append("PVP:%d" % item["equip_pvp"])
            if isinstance(item.get("equip_rpg"), int) and item["equip_rpg"] > 0:
                slots.append("冒险:%d" % item["equip_rpg"])
            self.tbl.setItem(r, 0, QTableWidgetItem(name))
            self.tbl.setItem(r, 1, QTableWidgetItem(str(tid)))
            self.tbl.setItem(r, 2, QTableWidgetItem(t_label))
            self.tbl.setItem(r, 3, QTableWidgetItem(str(item.get("amount", 1))))
            self.tbl.setItem(r, 4, QTableWidgetItem(" / ".join(slots) if slots else "-"))
        self.badge_count.set_state("%d 件" % len(self.items))
        self.lb_storage_msg.setText(
            "显示 %d / %d 件；选中行后可使用下方 RPC 操作或查看模型资产。" % (len(rows), len(self.items))
        )

    def _selected(self) -> list[dict]:
        out = []
        sel = self.tbl.selectionModel()
        if sel is None:
            return out
        for index in sel.selectedRows():
            tid_item = self.tbl.item(index.row(), 1)
            if tid_item is None:
                continue
            item = self.items.get(tid_item.text())
            if item:
                out.append(item)
        return out

    # ------------------------------------------------------------ RPC 动作
    def _handle_action_result(self, res: ServiceResult | None):
        if isinstance(res, ServiceResult):
            self.lb_action_msg.setText(res.summary)
            self.app.notify(res.summary)
        else:
            self.lb_action_msg.setText("操作异常中止")

    def _equip_selected(self):
        chosen = self._selected()
        bag_id = int(self.sp_bag.value())
        self.run(lambda _w: self.svc.equip_items(chosen, bag_id=bag_id), on_done=self._handle_action_result)

    def _enter_battle(self):
        slot = int(self.sp_slot.value())
        self.run(lambda _w: self.svc.enter_battle(equip_slot=slot), on_done=self._handle_action_result)

    def _open_packs(self):
        chosen = self._selected()
        open_all = bool(self.chk_open_all.isChecked())
        self.run(lambda _w: self.svc.open_packs(chosen, open_all=open_all), on_done=self._handle_action_result)

    def _decompose_chips(self):
        chosen = self._selected()
        if not chosen:
            self.app.notify("请先选中要分解的芯片行")
            return
        reply = QMessageBox.question(
            self,
            "确认分解芯片",
            "即将对选中的 %d 条记录发送芯片分解 RPC，该操作由游戏服务端执行且不可撤销，是否继续？"
            % len(chosen),
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        )
        if reply != QMessageBox.Yes:
            return
        self.run(lambda _w: self.svc.decompose_chips(chosen), on_done=self._handle_action_result)

    def _restructure_chips(self):
        chosen = self._selected()
        if not chosen:
            self.app.notify("请先选中至少 3 枚芯片")
            return
        reply = QMessageBox.question(
            self,
            "确认合成芯片",
            "即将按每 3 枚一组对选中的芯片发送合成 RPC，该操作不可撤销，是否继续？",
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        )
        if reply != QMessageBox.Yes:
            return
        self.run(lambda _w: self.svc.restructure_chips(chosen), on_done=self._handle_action_result)

    def _show_assets(self):
        rows = self._selected()
        if not rows:
            self.app.notify("请先在背包表中选中一行")
            return
        self.run(lambda _w: self.svc.inspect_weapon_assets(rows[0]), on_done=self._handle_action_result)

    def _export(self):
        res = self.svc.export_storage(self.items)
        self._handle_action_result(res)
