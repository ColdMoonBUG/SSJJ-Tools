# -*- coding: utf-8 -*-
"""外观与换肤页：武器皮肤/建模替换规则管理 + 第三方自定义 Mod。"""
from __future__ import annotations

import os
from PySide6.QtCore import Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (QAbstractItemView, QCheckBox, QColorDialog, QComboBox,
                               QDialog, QDoubleSpinBox, QFileDialog, QFrame,
                               QGridLayout, QHBoxLayout, QHeaderView, QLabel,
                               QLineEdit, QMenu, QPushButton, QScrollArea,
                               QSlider, QTableWidget, QTableWidgetItem,
                               QVBoxLayout, QWidget)

import backend
from catalog_order import new_arrival_codes, ordered_catalog
import oneclick
import skin_pack
import skin_swap
from ui.widgets import Badge, Card, ScrollPage, dim, page_header


class SkinsPage(ScrollPage):
    TITLE = "外观与换肤"

    def __init__(self, app):
        super().__init__(app)
        self._busy = False
        self._catalog = {"weapons": [], "skins": []}
        self._new_arrivals = set()
        self._skin_names = {}
        self._skins = []
        self._rules = []
        self._mods = []
        self._weapon_meta = {}
        self._skin_meta = {}
        self._dye_slots = [""] * skin_swap.DYE_SLOT_COUNT
        self._active_dye_slot = 0
        self._dye_slot_btns = []
        self._dye_clear_btns = []

        self.root.addWidget(page_header(
            "外观与换肤",
            "配置武器贴图与建模替换规则，支持第三方自定义 Mod。规则写入本地配置，进局生效、退出自动还原。"))

        # ---------------- 选外观卡片
        look = Card("添加替换规则", "选择原武器 → 可选替换建模 → 选择官方涂装 → 加入规则", glyph="\uE790")
        self.badge_look = Badge("加载目录中…")
        look.add_header_widget(self.badge_look)

        # 行 1：武器
        r1 = QHBoxLayout()
        r1.setSpacing(8)
        lb1 = QLabel("原武器")
        lb1.setFixedWidth(56)
        lb1.setObjectName("Dim")
        r1.addWidget(lb1)
        self.cmb_cat = QComboBox()
        self.cmb_cat.setFixedWidth(110)
        self.cmb_cat.currentIndexChanged.connect(self._refill_weapons)
        r1.addWidget(self.cmb_cat)
        self.ed_weapon_q = QLineEdit()
        self.ed_weapon_q.setPlaceholderText("搜武器（如 AK47 / ak47）")
        self.ed_weapon_q.setFixedWidth(210)
        self.ed_weapon_q.textChanged.connect(self._refill_weapons)
        r1.addWidget(self.ed_weapon_q)
        self.cmb_weapon = QComboBox()
        self.cmb_weapon.currentIndexChanged.connect(self._weapon_changed)
        r1.addWidget(self.cmb_weapon, 1)
        look.add_layout(r1)

        # 行 2：目标建模
        r2 = QHBoxLayout()
        r2.setSpacing(8)
        lb2 = QLabel("换建模")
        lb2.setFixedWidth(56)
        lb2.setObjectName("Dim")
        r2.addWidget(lb2)
        self.cmb_model_cat = QComboBox()
        self.cmb_model_cat.setFixedWidth(110)
        self.cmb_model_cat.currentIndexChanged.connect(self._refill_models)
        r2.addWidget(self.cmb_model_cat)
        self.ed_model_q = QLineEdit()
        self.ed_model_q.setPlaceholderText("搜建模（留空可不换建模）")
        self.ed_model_q.setFixedWidth(210)
        self.ed_model_q.textChanged.connect(self._refill_models)
        r2.addWidget(self.ed_model_q)
        self.cmb_model = QComboBox()
        self.cmb_model.addItem("保持原建模（只换皮肤）", "")
        self.cmb_model.currentIndexChanged.connect(self._model_changed)
        r2.addWidget(self.cmb_model, 1)
        look.add_layout(r2)

        # 行 3：皮肤
        r3 = QHBoxLayout()
        r3.setSpacing(8)
        lb3 = QLabel("换皮肤")
        lb3.setFixedWidth(56)
        lb3.setObjectName("Dim")
        r3.addWidget(lb3)
        self.ed_skin_q = QLineEdit()
        self.ed_skin_q.setPlaceholderText("筛选涂装（留空显示当前武器全部官方皮肤）")
        self.ed_skin_q.setFixedWidth(328)
        self.ed_skin_q.textChanged.connect(self._refill_skins)
        r3.addWidget(self.ed_skin_q)
        self.cmb_skin = QComboBox()
        r3.addWidget(self.cmb_skin, 1)
        self.btn_add_rule = QPushButton("加入规则")
        self.btn_add_rule.setObjectName("Primary")
        self.btn_add_rule.setMinimumHeight(34)
        self.btn_add_rule.clicked.connect(self._add_rule)
        r3.addWidget(self.btn_add_rule)
        look.add_layout(r3)

        # 行 3b：皮肤磨损度设置
        r_worn = QHBoxLayout()
        r_worn.setSpacing(8)
        self.chk_worn = QCheckBox("磨损度")
        self.chk_worn.setFixedWidth(74)
        self.chk_worn.setToolTip("覆盖局内皮肤磨损度（1 ~ 1,000,000，对应 0.000001 ~ 1.000000；需支持磨损度的皮肤）")
        self.chk_worn.toggled.connect(self._on_worn_toggled)
        r_worn.addWidget(self.chk_worn)

        self.cmb_worn_tier = QComboBox()
        self.cmb_worn_tier.setFixedWidth(132)
        self.cmb_worn_tier.addItem("极品崭新 0.000001", 1)
        for _lo, _hi, tname, rep in skin_swap.WORN_TIERS:
            self.cmb_worn_tier.addItem("%s %.4f" % (tname, rep / 1000000.0), rep)
        self.cmb_worn_tier.currentIndexChanged.connect(self._on_worn_tier_picked)
        r_worn.addWidget(self.cmb_worn_tier)

        self.sl_worn = QSlider(Qt.Horizontal)
        self.sl_worn.setRange(1, 1000000)
        self.sl_worn.setValue(1000)
        self.sl_worn.valueChanged.connect(self._on_worn_slider)
        r_worn.addWidget(self.sl_worn, 1)

        self.sp_worn = QDoubleSpinBox()
        self.sp_worn.setRange(0.000001, 1.000000)
        self.sp_worn.setDecimals(6)
        self.sp_worn.setSingleStep(0.01)
        self.sp_worn.setValue(0.001000)
        self.sp_worn.setFixedWidth(108)
        self.sp_worn.valueChanged.connect(self._on_worn_spin)
        r_worn.addWidget(self.sp_worn)

        self.lb_worn_tier = Badge("默认")
        r_worn.addWidget(self.lb_worn_tier)
        look.add_layout(r_worn)
        self._on_worn_toggled(False)

        # 行 3c：武器染色盘（官方 9 槽 DyeingPosType 协议，标准武器用前 4 槽 0|1|2|3）
        dye_box = QFrame()
        dye_box.setObjectName("PanelBox")
        dye_lay = QVBoxLayout(dye_box)
        dye_lay.setContentsMargins(10, 8, 10, 8)
        dye_lay.setSpacing(6)

        dye_top = QHBoxLayout()
        dye_top.setSpacing(8)
        self.chk_dye = QCheckBox("武器染色盘")
        self.chk_dye.setToolTip("自定义武器各染色槽位颜色（官方 9 槽 #RRGGBB 协议，武器主要槽位 0~3）")
        self.chk_dye.toggled.connect(self._on_dye_toggled)
        dye_top.addWidget(self.chk_dye)

        self.lb_dye_support = dim("选择武器查看官方染色支持", small=True)
        dye_top.addWidget(self.lb_dye_support, 1)

        self.cmb_dye_preset = QComboBox()
        self.cmb_dye_preset.setFixedWidth(138)
        self.cmb_dye_preset.addItem("快捷配色方案…", -1)
        for idx_p, (pname, _cols) in enumerate(skin_swap.DYE_PRESETS):
            self.cmb_dye_preset.addItem(pname, idx_p)
        self.cmb_dye_preset.currentIndexChanged.connect(self._on_dye_preset_picked)
        dye_top.addWidget(self.cmb_dye_preset)

        self.btn_dye_official = QPushButton("官方色卡")
        self.btn_dye_official.setObjectName("Chip")
        self.btn_dye_official.setToolTip("从 4399 官方 GameData 同步的 377 色卡中为当前选中槽位选色")
        self.btn_dye_official.clicked.connect(self._open_official_swatches)
        dye_top.addWidget(self.btn_dye_official)

        self.btn_dye_clear = QPushButton("清空染色")
        self.btn_dye_clear.setObjectName("Chip")
        self.btn_dye_clear.clicked.connect(self._clear_dye_slots)
        dye_top.addWidget(self.btn_dye_clear)
        dye_lay.addLayout(dye_top)

        # 槽位按钮行（主要1 / 主要2 / 主要3 / 标志 + 可选扩展槽位 次要1~3 / 灯光）
        self._dye_grid = QGridLayout()
        self._dye_grid.setHorizontalSpacing(6)
        self._dye_grid.setVerticalSpacing(4)
        for i, (slot_idx, slot_name) in enumerate(skin_swap.DYE_SLOTS):
            row_i, col_i = divmod(i, 4)
            cell = QHBoxLayout()
            cell.setSpacing(3)
            btn = QPushButton("%s: 默认" % slot_name)
            btn.setMinimumHeight(26)
            btn.setCursor(Qt.PointingHandCursor)
            btn.setToolTip("左键选色并设为当前槽位，右键清除该槽位")
            btn.clicked.connect(lambda _c=False, idx=slot_idx: self._pick_dye_slot(idx))
            btn.setContextMenuPolicy(Qt.CustomContextMenu)
            btn.customContextMenuRequested.connect(lambda _pos, idx=slot_idx: self._clear_single_dye_slot(idx))
            btn_x = QPushButton("×")
            btn_x.setFixedSize(22, 26)
            btn_x.setToolTip("清除「%s」染色" % slot_name)
            btn_x.clicked.connect(lambda _c=False, idx=slot_idx: self._clear_single_dye_slot(idx))
            cell.addWidget(btn, 1)
            cell.addWidget(btn_x)
            self._dye_slot_btns.append(btn)
            self._dye_clear_btns.append(btn_x)
            self._dye_grid.addLayout(cell, row_i, col_i)
        dye_lay.addLayout(self._dye_grid)

        # 常用快速色块条（点击直接涂抹当前激活槽位）
        quick_row = QHBoxLayout()
        quick_row.setSpacing(4)
        quick_row.addWidget(dim("快选色块:", small=True))
        self._quick_swatch_btns = []
        quick_colors = (
            "#ffffff", "#c7c7c7", "#1e1e24", "#ff3b30", "#ff6b6b", "#ff9f1c",
            "#ffd700", "#aeea5d", "#10b981", "#00f5d4", "#00d2ff", "#1e90ff",
            "#5b5ce6", "#8a2be2", "#ff2a85", "#ff8fab",
        )
        for hx in quick_colors:
            sw = QPushButton()
            sw.setFixedSize(20, 20)
            sw.setCursor(Qt.PointingHandCursor)
            sw.setToolTip("点击将当前槽位设为 %s" % hx)
            sw.setStyleSheet(
                "QPushButton { background: %s; border: 1px solid rgba(128,128,128,0.55); border-radius: 4px; }"
                "QPushButton:hover { border: 2px solid #ffffff; }" % hx
            )
            sw.clicked.connect(lambda _c=False, col=hx: self._apply_swatch_to_active_slot(col))
            quick_row.addWidget(sw)
            self._quick_swatch_btns.append(sw)
        quick_row.addStretch(1)
        dye_lay.addLayout(quick_row)

        look.add(dye_box)
        self._on_dye_toggled(False)
        self._refresh_dye_buttons()

        # 皮肤表同步状态 + 数据源切换（测试服 s994 / 正式服 s3）+ 手动立即刷新按钮
        sync_row = QHBoxLayout()
        sync_row.setSpacing(8)
        try:
            self.lb_skin_sync = dim(backend.skin_sync_line(), small=True)
        except Exception:
            self.lb_skin_sync = dim("皮肤表：等待同步", small=True)
        self.lb_skin_sync.setWordWrap(True)
        self.cmb_sync_channel = QComboBox()
        self.cmb_sync_channel.addItem("测试服 s994（最新）", "s994")
        self.cmb_sync_channel.addItem("正式服 s3", "s3")
        try:
            cur_ch = backend.skin_sync_channel()
            idx_ch = self.cmb_sync_channel.findData(cur_ch)
            if idx_ch >= 0:
                self.cmb_sync_channel.setCurrentIndex(idx_ch)
        except Exception:
            pass
        self.cmb_sync_channel.setFixedWidth(155)
        self.cmb_sync_channel.setToolTip("选择从 4399 CDN 实时拉取武器与皮肤数据的频道（测试服 s994 含最新皮肤）")
        self.btn_sync_skins = QPushButton("立即拉取最新皮肤")
        self.btn_sync_skins.setObjectName("Chip")
        self.btn_sync_skins.setToolTip("直连 4399 CDN 解析最新 res_config.xml 与 GameDataBin，立即更新武器与皮肤列表")
        self.btn_sync_skins.clicked.connect(self._force_skin_sync)
        sync_row.addWidget(self.lb_skin_sync, 1)
        sync_row.addWidget(self.cmb_sync_channel)
        sync_row.addWidget(self.btn_sync_skins)
        look.add_layout(sync_row)

        # 行 4：本地选项
        r_opts = QHBoxLayout()
        r_opts.setSpacing(18)
        self.chk_self_only = QCheckBox("仅替换自己（不影响场景内其他玩家）")
        self.chk_self_only.setChecked(True)
        self.chk_self_only.toggled.connect(lambda on: self._opt_toggled("self_only", on))
        self.chk_killfeed_sim = QCheckBox("本地模拟击杀播报 / 专属徽标 / 三杀通报")
        self.chk_killfeed_sim.setChecked(True)
        self.chk_killfeed_sim.toggled.connect(lambda on: self._opt_toggled("killfeed_sim", on))
        r_opts.addWidget(self.chk_self_only)
        r_opts.addWidget(self.chk_killfeed_sim)
        r_opts.addStretch(1)
        look.add_layout(r_opts)

        self.lb_hint = dim("", small=True)
        self.lb_hint.setWordWrap(True)
        look.add(self.lb_hint)
        self.root.addWidget(look)

        # ---------------- 当前规则表
        rcard = Card("当前生效规则", "双击任意一行可快速回填到上方编辑器", glyph="\uE8FD")
        self.badge_rules = Badge("0 条")
        rcard.add_header_widget(self.badge_rules)

        self.tbl = QTableWidget(0, 5)
        self.tbl.setHorizontalHeaderLabels(["方式", "原武器", "目标皮肤", "目标建模", "磨损 / 染色"])
        self.tbl.verticalHeader().setVisible(False)
        self.tbl.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.tbl.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.tbl.setSelectionMode(QAbstractItemView.SingleSelection)
        self.tbl.setAlternatingRowColors(True)
        self.tbl.setMinimumHeight(160)
        hh = self.tbl.horizontalHeader()
        hh.setSectionResizeMode(0, QHeaderView.Fixed)
        self.tbl.setColumnWidth(0, 108)
        for c in (1, 2, 3, 4):
            hh.setSectionResizeMode(c, QHeaderView.Stretch)
        self.tbl.cellDoubleClicked.connect(self._pick_row)
        rcard.add(self.tbl)

        rb = QHBoxLayout()
        rb.setSpacing(8)
        self.btn_del = QPushButton("删除选中")
        self.btn_del.clicked.connect(self._del_rule)
        self.btn_clear = QPushButton("清空全部")
        self.btn_clear.setObjectName("Danger")
        self.btn_clear.clicked.connect(self._clear_rules)
        self.btn_restore = QPushButton("还原全部外观")
        self.btn_restore.clicked.connect(self._restore_all)
        rb.addWidget(self.btn_del)
        rb.addWidget(self.btn_clear)
        rb.addStretch(1)
        rb.addWidget(self.btn_restore)
        rcard.add_layout(rb)
        self.root.addWidget(rcard)

        # ---------------- 第三方自定义 Mod
        mcard = Card("第三方自定义 Mod（贴图 / 模型）",
                     "导出官方武器贴图供 PS 改绘，或直接导入自定义贴图/模型 Mod 并单独控制开关。",
                     glyph="\uE74C")
        self.badge_mods = Badge("0 个")
        mcard.add_header_widget(self.badge_mods)

        self.tbl_mods = QTableWidget(0, 4)
        self.tbl_mods.setHorizontalHeaderLabels(["启用", "Mod 名称", "目标资源", "来源路径"])
        self.tbl_mods.verticalHeader().setVisible(False)
        self.tbl_mods.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.tbl_mods.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.tbl_mods.setSelectionMode(QAbstractItemView.SingleSelection)
        self.tbl_mods.setMinimumHeight(110)
        mh = self.tbl_mods.horizontalHeader()
        mh.setSectionResizeMode(0, QHeaderView.Fixed)
        self.tbl_mods.setColumnWidth(0, 64)
        mh.setSectionResizeMode(1, QHeaderView.ResizeToContents)
        mh.setSectionResizeMode(2, QHeaderView.ResizeToContents)
        mh.setSectionResizeMode(3, QHeaderView.Stretch)
        mcard.add(self.tbl_mods)

        mb = QHBoxLayout()
        mb.setSpacing(8)
        self.btn_export_uv = QPushButton("导出当前武器贴图")
        self.btn_export_uv.clicked.connect(self._export_uv)
        self.btn_import_mod = QPushButton("导入 Mod…")
        self.btn_import_mod.clicked.connect(self._import_mod_menu)
        self.btn_del_mod = QPushButton("删除选中 Mod")
        self.btn_del_mod.setObjectName("Danger")
        self.btn_del_mod.clicked.connect(self._delete_selected_mod)
        mb.addWidget(self.btn_export_uv)
        mb.addWidget(self.btn_import_mod)
        mb.addWidget(self.btn_del_mod)
        mb.addStretch(1)
        mcard.add_layout(mb)
        self.root.addWidget(mcard)

        self.root.addStretch(1)

    def on_show(self):
        self.refresh()

    def _force_skin_sync(self):
        ch = self.cmb_sync_channel.currentData() or "s994"
        self.btn_sync_skins.setEnabled(False)
        self.cmb_sync_channel.setEnabled(False)
        self.lb_skin_sync.setText("正在直连 4399 CDN (%s) 解析最新 GameDataBin…" % ch)

        def job(_w):
            return backend.skin_sync_auto(force=True, channel=ch)

        def done(res):
            self.btn_sync_skins.setEnabled(True)
            self.cmb_sync_channel.setEnabled(True)
            if isinstance(res, dict) and not res.get("error") and not res.get("cdn_error"):
                new_skins = res.get("new_skin_names") or []
                new_weapons = res.get("new_weapon_names") or []
                extra = ""
                if new_skins:
                    extra += " · 新皮肤：%s" % "、".join(new_skins[:5])
                if new_weapons:
                    extra += " · 新武器：%s" % "、".join(new_weapons[:4])
                if hasattr(self.app, "notify"):
                    self.app.notify(
                        "已同步 %s：武器 %s / 皮肤 %s%s"
                        % (
                            res.get("channel_label") or ch,
                            res.get("weapons") or 0,
                            res.get("skins") or 0,
                            extra,
                        )
                    )
            else:
                err = (res or {}).get("cdn_error") or (res or {}).get("error") or str(res)
                self.lb_skin_sync.setText("CDN 拉取失败：%s" % err)
                if hasattr(self.app, "notify"):
                    self.app.notify("皮肤表同步失败，请检查网络连接")
            self.refresh()

        self.app.run(job, on_done=done)

    def refresh(self):
        try:
            if getattr(self, "lb_skin_sync", None) is not None:
                self.lb_skin_sync.setText(backend.skin_sync_line())
        except Exception:
            pass

        def job(_w):
            cat = backend.skin_catalog() or {"weapons": [], "skins": []}
            rules_cfg = backend.skin_load_rules() or {}
            mods = backend.custom_mods_list() or []
            return {"cat": cat, "rules_cfg": rules_cfg, "mods": mods}

        def done(d):
            if not d:
                return
            self._apply(d)

        self.app.run(job, on_done=done, quiet=True)

    def _apply(self, d):
        raw_cat = d.get("cat") or {"weapons": [], "skins": []}
        self._catalog = ordered_catalog(raw_cat)
        for extra_k in ("worn_tiers", "dyeing_colors"):
            if extra_k in raw_cat:
                self._catalog[extra_k] = raw_cat[extra_k]
        self._new_arrivals = new_arrival_codes(self._catalog)
        self._weapon_meta = {
            str(w.get("code") or "").lower(): w
            for w in (self._catalog.get("weapons") or [])
            if w.get("code")
        }
        # code -> 中文名。同时注册去掉 skin_ 前缀的别名，
        # 因为 skin_pack 那边拼出来的 key 是 <weapon>_<variant>，不带 skin_ 前缀。
        self._skin_names = {}
        self._skin_meta = {}
        for s in (self._catalog.get("skins") or []):
            code = s.get("code")
            if not code:
                continue
            self._skin_meta[str(code).lower()] = s
            label = s.get("name") or code
            self._skin_names[code] = label
            if code.startswith("skin_"):
                self._skin_names[code[5:]] = label

        weapons = self._catalog.get("weapons") or []
        self.badge_look.set_state("%d 把武器" % len(weapons), "ok" if weapons else "warn")

        cats = []
        for w in weapons:
            c = w.get("cat") or "其他"
            if c not in cats:
                cats.append(c)

        for cmb in (self.cmb_cat, self.cmb_model_cat):
            cur = cmb.currentData()
            cmb.blockSignals(True)
            cmb.clear()
            cmb.addItem("全部分类", "")
            if self._new_arrivals:
                cmb.addItem("新上架", "__new__")
            for c in cats:
                cmb.addItem(c, c)
            idx = cmb.findData(cur)
            cmb.setCurrentIndex(idx if idx >= 0 else 0)
            cmb.blockSignals(False)

        self._refill_weapons()
        self._refill_models()

        rcfg = d.get("rules_cfg") or {}
        self.chk_self_only.blockSignals(True)
        self.chk_self_only.setChecked(bool(rcfg.get("self_only", True)))
        self.chk_self_only.blockSignals(False)
        self.chk_killfeed_sim.blockSignals(True)
        self.chk_killfeed_sim.setChecked(bool(rcfg.get("killfeed_sim", True)))
        self.chk_killfeed_sim.blockSignals(False)

        self._rules = list(rcfg.get("rules") or [])
        self._render_rules()

        self._mods = list(d.get("mods") or [])
        self._render_mods()

    def _filter_weapons(self, cat_val, query):
        q = (query or "").strip().lower()
        out = []
        for w in self._catalog.get("weapons") or []:
            code = w.get("code") or ""
            name = w.get("name") or code
            if cat_val == "__new__" and code not in self._new_arrivals:
                continue
            elif cat_val and cat_val != "__new__" and (w.get("cat") or "其他") != cat_val:
                continue
            if q and q not in code.lower() and q not in name.lower():
                continue
            out.append(w)
        return out

    def _refill_weapons(self):
        cur = self.cmb_weapon.currentData()
        items = self._filter_weapons(self.cmb_cat.currentData() or "", self.ed_weapon_q.text())
        self.cmb_weapon.blockSignals(True)
        self.cmb_weapon.clear()
        for w in items:
            code = w.get("code") or ""
            name = w.get("name") or code
            self.cmb_weapon.addItem("%s (%s)" % (name, code), code)
        idx = self.cmb_weapon.findData(cur)
        self.cmb_weapon.setCurrentIndex(idx if idx >= 0 else (0 if items else -1))
        self.cmb_weapon.blockSignals(False)
        self._weapon_changed()

    def _refill_models(self):
        cur = self.cmb_model.currentData()
        items = self._filter_weapons(self.cmb_model_cat.currentData() or "", self.ed_model_q.text())
        self.cmb_model.blockSignals(True)
        self.cmb_model.clear()
        self.cmb_model.addItem("保持原建模（只换皮肤）", "")
        for w in items:
            code = w.get("code") or ""
            name = w.get("name") or code
            self.cmb_model.addItem("%s (%s)" % (name, code), code)
        idx = self.cmb_model.findData(cur)
        self.cmb_model.setCurrentIndex(idx if idx >= 0 else 0)
        self.cmb_model.blockSignals(False)

    def _model_changed(self):
        self._weapon_changed()

    def _weapon_changed(self):
        target_code = self.cmb_model.currentData() or self.cmb_weapon.currentData() or ""
        skins = []
        if target_code:
            seen = set()
            for s in (self._catalog.get("skins") or []):
                # catalog 里的字段是 weapons（列表），旧代码读的是 weapon（单数），
                # 永远匹配不上 —— 导致这里一条都进不来，全靠下面 skin_pack 兜底，
                # 而兜底那步查不到中文名，于是下拉框里全是英文 code。
                codes = []
                single = s.get("weapon")
                if isinstance(single, str) and single:
                    codes.append(single)
                multi = s.get("weapons")
                if isinstance(multi, (list, tuple)):
                    codes.extend(str(x) for x in multi if x)
                if not any(c.lower() == target_code.lower() for c in codes):
                    continue
                sc = s.get("code") or ""
                short = sc
                for prefix in ("skin_" + target_code + "_", target_code + "_"):
                    if sc.lower().startswith(prefix.lower()):
                        short = sc[len(prefix):]
                        break
                if short and short not in seen:
                    seen.add(short)
                    # 规则里存的必须是完整皮肤 code（skin_xxx），载荷要用它拼 _ct/_t
                    # 后缀去查游戏皮肤表；存变体名（ele）会查不到，换肤直接失效。
                    skins.append((sc, s.get("name") or sc))
            try:
                for entry in skin_pack.available_skins(target_code) or []:
                    if isinstance(entry, (tuple, list)):
                        short = str(entry[0] or "")
                        bundle = str(entry[1] or "") if len(entry) > 1 else ""
                    else:
                        short = str(entry or "")
                        bundle = ""
                    if not short or short in seen:
                        continue
                    seen.add(short)
                    full = "%s_%s" % (target_code, short)
                    bname = bundle.rsplit("/", 1)[-1] if "/" in bundle else ""
                    # 优先用 catalog 里的完整 code，没有才退回 bundle 名或拼出来的形式
                    data = bname or full
                    for cand in (bname, "skin_" + full, full):
                        if cand and cand in self._skin_names:
                            data = cand
                            break
                    label = str(self._skin_names.get(data) or self._skin_names.get(full) or short)
                    skins.append((data, label))
            except Exception:
                pass
        self._skins = skins
        self._refill_skins()
        self._update_weapon_capability_hints(target_code)

    def _update_weapon_capability_hints(self, weapon_code):
        meta = self._weapon_meta.get(str(weapon_code or "").lower()) or {}
        if meta.get("inDyeing"):
            pos = meta.get("dyeingPos") or "0|1|2|3"
            self.lb_dye_support.setText("当前武器官方支持染色（槽位 %s）" % pos)
        elif weapon_code:
            self.lb_dye_support.setText("当前武器非官方染色列表（部分模型可尝试实验染色）")
        else:
            self.lb_dye_support.setText("选择武器查看官方染色支持")

    # ---------------- 皮肤磨损度交互
    def _on_worn_toggled(self, on):
        self.cmb_worn_tier.setEnabled(bool(on))
        self.sl_worn.setEnabled(bool(on))
        self.sp_worn.setEnabled(bool(on))
        self._update_worn_badge()

    def _on_worn_tier_picked(self, _idx):
        val = self.cmb_worn_tier.currentData()
        if val is None:
            return
        self._set_worn_value(int(val))

    def _on_worn_slider(self, val):
        self.sp_worn.blockSignals(True)
        self.sp_worn.setValue(val / 1000000.0)
        self.sp_worn.blockSignals(False)
        self._update_worn_badge()

    def _on_worn_spin(self, fval):
        iv = max(1, min(1000000, int(round(fval * 1000000))))
        self.sl_worn.blockSignals(True)
        self.sl_worn.setValue(iv)
        self.sl_worn.blockSignals(False)
        self._update_worn_badge()

    def _set_worn_value(self, iv):
        iv = max(1, min(1000000, int(iv)))
        self.sl_worn.blockSignals(True)
        self.sl_worn.setValue(iv)
        self.sl_worn.blockSignals(False)
        self.sp_worn.blockSignals(True)
        self.sp_worn.setValue(iv / 1000000.0)
        self.sp_worn.blockSignals(False)
        self._update_worn_badge()

    def _update_worn_badge(self):
        if not self.chk_worn.isChecked():
            self.lb_worn_tier.set_state("默认", "")
            return
        iv = self.sl_worn.value()
        tier = skin_swap.worn_tier_name(iv)
        tone = "ok" if iv < 150000 else ("warn" if iv < 450000 else "err")
        self.lb_worn_tier.set_state("%s" % tier, tone)

    # ---------------- 武器染色盘交互
    def _on_dye_toggled(self, on):
        enabled = bool(on)
        self.cmb_dye_preset.setEnabled(enabled)
        self.btn_dye_official.setEnabled(enabled)
        self.btn_dye_clear.setEnabled(enabled)
        for btn in self._dye_slot_btns:
            btn.setEnabled(enabled)
        for btn_x in self._dye_clear_btns:
            btn_x.setEnabled(enabled)
        for sw in self._quick_swatch_btns:
            sw.setEnabled(enabled)

    def _on_dye_preset_picked(self, _idx):
        pidx = self.cmb_dye_preset.currentData()
        if pidx is None or int(pidx) < 0:
            return
        _pname, cols = skin_swap.DYE_PRESETS[int(pidx)]
        self._dye_slots = [""] * skin_swap.DYE_SLOT_COUNT
        for i, col in enumerate(cols):
            if i < skin_swap.DYE_SLOT_COUNT:
                self._dye_slots[i] = col
        if not self.chk_dye.isChecked():
            self.chk_dye.setChecked(True)
        self._refresh_dye_buttons()

    def _pick_dye_slot(self, slot_idx):
        self._active_dye_slot = slot_idx
        cur_hex = self._dye_slots[slot_idx] if slot_idx < len(self._dye_slots) else ""
        init_color = QColor(cur_hex) if cur_hex else QColor("#38bdf8")
        chosen = QColorDialog.getColor(init_color, self, "选择武器染色槽位颜色")
        if chosen.isValid():
            self._dye_slots[slot_idx] = chosen.name().lower()
            if not self.chk_dye.isChecked():
                self.chk_dye.setChecked(True)
        self._refresh_dye_buttons()

    def _apply_swatch_to_active_slot(self, hex_color):
        idx = self._active_dye_slot
        if 0 <= idx < len(self._dye_slots):
            self._dye_slots[idx] = hex_color.lower()
            if not self.chk_dye.isChecked():
                self.chk_dye.setChecked(True)
            self._refresh_dye_buttons()

    def _clear_single_dye_slot(self, slot_idx):
        if 0 <= slot_idx < len(self._dye_slots):
            self._dye_slots[slot_idx] = ""
            self._refresh_dye_buttons()

    def _clear_dye_slots(self):
        self._dye_slots = [""] * skin_swap.DYE_SLOT_COUNT
        self.cmb_dye_preset.blockSignals(True)
        self.cmb_dye_preset.setCurrentIndex(0)
        self.cmb_dye_preset.blockSignals(False)
        self._refresh_dye_buttons()

    def _open_official_swatches(self):
        swatches = self._catalog.get("dyeing_colors") or []
        if not swatches:
            self.app.notify("当前未缓存官方色卡，请先点击「立即拉取最新皮肤」同步")
            return
        dlg = QDialog(self)
        slot_name = next((n for i, n in skin_swap.DYE_SLOTS if i == self._active_dye_slot), "主要1")
        dlg.setWindowTitle("官方染色色卡（%d 色）· 当前槽位：%s" % (len(swatches), slot_name))
        dlg.resize(580, 420)
        lay = QVBoxLayout(dlg)
        lay.addWidget(dim("点击任意官方色块即可应用到当前激活槽位「%s」" % slot_name, small=True))
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        inner = QWidget()
        grid = QGridLayout(inner)
        grid.setSpacing(4)
        cols_per_row = 12
        for i, item in enumerate(swatches):
            hx = str(item.get("color") or "").lower()
            if not hx:
                continue
            b = QPushButton()
            b.setFixedSize(36, 26)
            b.setCursor(Qt.PointingHandCursor)
            b.setToolTip("#%s  %s" % (item.get("name") or i, hx))
            b.setStyleSheet(
                "QPushButton { background: %s; border: 1px solid rgba(128,128,128,0.5); border-radius: 4px; }"
                "QPushButton:hover { border: 2px solid #ffffff; }" % hx
            )
            b.clicked.connect(lambda _c=False, c=hx: (self._apply_swatch_to_active_slot(c), dlg.accept()))
            grid.addWidget(b, i // cols_per_row, i % cols_per_row)
        scroll.setWidget(inner)
        lay.addWidget(scroll, 1)
        dlg.exec()

    def _refresh_dye_buttons(self):
        for i, (slot_idx, slot_name) in enumerate(skin_swap.DYE_SLOTS):
            btn = self._dye_slot_btns[i]
            hx = self._dye_slots[slot_idx] if slot_idx < len(self._dye_slots) else ""
            active_border = "2px solid #38bdf8" if slot_idx == self._active_dye_slot else "1px solid rgba(128,128,128,0.45)"
            if hx:
                qcol = QColor(hx)
                luma = 0.299 * qcol.red() + 0.587 * qcol.green() + 0.114 * qcol.blue()
                fg = "#111827" if luma > 150 else "#f8fafc"
                btn.setText("%s: %s" % (slot_name, hx.upper()))
                btn.setStyleSheet(
                    "QPushButton { background: %s; color: %s; border: %s; border-radius: 5px; font-weight: 600; padding: 2px 6px; }"
                    % (hx, fg, active_border)
                )
            else:
                btn.setText("%s: 默认" % slot_name)
                btn.setStyleSheet(
                    "QPushButton { border: %s; border-radius: 5px; padding: 2px 6px; }" % active_border
                )

    def _refill_skins(self):
        q = (self.ed_skin_q.text() or "").strip().lower()
        cur = self.cmb_skin.currentData()
        self.cmb_skin.blockSignals(True)
        self.cmb_skin.clear()
        self.cmb_skin.addItem("默认原皮（不换涂装）", "")
        for short, label in self._skins:
            if q and q not in short.lower() and q not in label.lower():
                continue
            self.cmb_skin.addItem(label, short)
        if self.cmb_skin.count() == 1 and not q:
            # 当前武器在本地数据里没有任何皮肤：说清楚是"没数据"而不是"坏了"
            self.cmb_skin.addItem("该武器暂无皮肤数据（可点「刷新皮肤表」或等待自动同步）", "__none__")
            self.cmb_skin.model().item(1).setEnabled(False)
        idx = self.cmb_skin.findData(cur)
        self.cmb_skin.setCurrentIndex(idx if idx >= 0 else (1 if self.cmb_skin.count() > 1 else 0))
        self.cmb_skin.blockSignals(False)

    def _weapon_label(self, code):
        if not code:
            return "-"
        for w in self._catalog.get("weapons") or []:
            if w.get("code") == code:
                return "%s (%s)" % (w.get("name") or code, code)
        return code

    def _skin_label(self, src, skin):
        """把规则里存的皮肤变体名（含 _ct/_t 阵营后缀）翻成中文名（如 磁暴 / 极皇）。"""
        if not skin:
            return "默认"
        base = skin[:-3] if skin.lower().endswith("_ct") else (skin[:-2] if skin.lower().endswith("_t") else skin)
        for full in ("%s_%s" % (src, skin), "skin_%s_%s" % (src, skin), skin, base):
            name = self._skin_names.get(full)
            if name:
                return name
        return skin

    def _render_rules(self):
        self.tbl.setRowCount(len(self._rules))
        for row, r in enumerate(self._rules):
            src = r.get("src") or r.get("weapon") or ""
            skin = r.get("skin") or r.get("dst_skin") or ""
            model = r.get("model") or r.get("dst_weapon") or ""
            worn = skin_swap.normalize_worn(r.get("worn", -1))
            dyeing = skin_swap.normalize_dyeing(r.get("dyeing", ""))
            modes = []
            if model:
                modes.append("换模")
            if skin:
                modes.append("换肤")
            if worn >= 0:
                modes.append("磨损")
            if dyeing:
                modes.append("染色")
            mode = "+".join(modes) or "换肤"
            extras = []
            if worn >= 0:
                extras.append(skin_swap.format_worn(worn))
            if dyeing:
                extras.append("染色:" + skin_swap.format_dyeing_summary(dyeing))
            extra_txt = " | ".join(extras) if extras else "默认"
            vals = (mode, self._weapon_label(src), self._skin_label(src, skin),
                    self._weapon_label(model) if model else "原建模", extra_txt)
            for col, val in enumerate(vals):
                self.tbl.setItem(row, col, QTableWidgetItem(str(val)))
            self.tbl.setRowHeight(row, 34)
        self.badge_rules.set_state("%d 条" % len(self._rules), "ok" if self._rules else "")

    def _pick_row(self, row, _col=0):
        if not (0 <= row < len(self._rules)):
            return
        r = self._rules[row]
        src = r.get("src") or r.get("weapon") or ""
        model = r.get("model") or r.get("dst_weapon") or ""
        skin = r.get("skin") or r.get("dst_skin") or ""
        worn = skin_swap.normalize_worn(r.get("worn", -1))
        dyeing = skin_swap.normalize_dyeing(r.get("dyeing", ""))
        self.cmb_cat.setCurrentIndex(0)
        self.ed_weapon_q.clear()
        idx = self.cmb_weapon.findData(src)
        if idx >= 0:
            self.cmb_weapon.setCurrentIndex(idx)
        self.cmb_model_cat.setCurrentIndex(0)
        self.ed_model_q.clear()
        midx = self.cmb_model.findData(model)
        self.cmb_model.setCurrentIndex(midx if midx >= 0 else 0)
        self.ed_skin_q.clear()
        sidx = self.cmb_skin.findData(skin)
        if sidx < 0 and skin:
            base = skin[:-3] if skin.lower().endswith("_ct") else (skin[:-2] if skin.lower().endswith("_t") else skin)
            sidx = self.cmb_skin.findData(base)
        if sidx >= 0:
            self.cmb_skin.setCurrentIndex(sidx)
        elif not skin:
            self.cmb_skin.setCurrentIndex(0)

        if worn >= 0:
            self.chk_worn.setChecked(True)
            self._set_worn_value(max(1, worn))
        else:
            self.chk_worn.setChecked(False)

        if dyeing:
            self._dye_slots = skin_swap.parse_dyeing(dyeing)
            self.chk_dye.setChecked(True)
        else:
            self._dye_slots = [""] * skin_swap.DYE_SLOT_COUNT
            self.chk_dye.setChecked(False)
        self._refresh_dye_buttons()

    def _add_rule(self):
        src = self.cmb_weapon.currentData() or ""
        model = self.cmb_model.currentData() or ""
        skin = self.cmb_skin.currentData() or ""
        if skin == "__none__":
            skin = ""
        worn = self.sl_worn.value() if self.chk_worn.isChecked() else -1
        dyeing = skin_swap.normalize_dyeing(self._dye_slots) if self.chk_dye.isChecked() else ""
        if not src:
            self.lb_hint.setText("请先选择一把原武器")
            return
        if not model and not skin and worn < 0 and not dyeing:
            self.lb_hint.setText("请至少配置一项：目标建模、目标皮肤、自定义磨损度或武器染色盘")
            return

        new_rule = {"src": src, "src_name": self._weapon_label(src).split(" (", 1)[0]}
        if model:
            new_rule["model"] = model
            new_rule["model_name"] = self._weapon_label(model).split(" (", 1)[0]
        if skin:
            new_rule["skin"] = skin
            new_rule["skin_name"] = self._skin_label(model or src, skin)
        if worn >= 0:
            new_rule["worn"] = worn
        if dyeing:
            new_rule["dyeing"] = dyeing

        rules = [r for r in self._rules if (r.get("src") or r.get("weapon")) != src]
        rules.append(new_rule)

        def job(_w):
            cfg = backend.skin_load_rules() or {}
            cfg["enabled"] = True
            cfg["rules"] = rules
            cfg["self_only"] = self.chk_self_only.isChecked()
            cfg["killfeed_sim"] = self.chk_killfeed_sim.isChecked()
            ok, msg = backend.skin_save_rules(cfg, allow_empty=False)
            saved = (backend.skin_load_rules() or {}).get("rules") or rules
            return ok, msg, saved

        def done(res):
            if isinstance(res, tuple) and len(res) == 3:
                _ok, _msg, saved = res
                self._rules = saved
            else:
                self._rules = rules
            self._render_rules()
            self.lb_hint.setText("已保存规则：%s" % self._weapon_label(src))
            self.app.notify("规则已保存（共 %d 条）" % len(self._rules))

        self.app.run(job, on_done=done)

    def _del_rule(self):
        row = self.tbl.currentRow()
        if not (0 <= row < len(self._rules)):
            self.lb_hint.setText("请先选中要删除的规则行")
            return
        target = self._rules[row]
        tsrc = str(target.get("src") or target.get("weapon") or "").strip().lower()
        tskin = str(target.get("skin") or target.get("dst_skin") or "").strip().lower()
        tmodel = str(target.get("model") or target.get("dst_weapon") or "").strip()
        drop_srcs = {tsrc}
        paired_drop = False
        if not tmodel and tskin:
            base_s = tskin[:-3] if tskin.endswith("_ct") else (tskin[:-2] if tskin.endswith("_t") else tskin)
            if base_s in skin_swap.dual_faction_skins():
                base_w = tsrc[:-3] if tsrc.endswith("_ct") else (tsrc[:-2] if tsrc.endswith("_t") else tsrc)
                drop_srcs |= {base_w, base_w + "_ct", base_w + "_t"}
                paired_drop = True
        rules = [
            r for i, r in enumerate(self._rules)
            if i != row and str(r.get("src") or r.get("weapon") or "").strip().lower() not in drop_srcs
        ]

        def job(_w):
            cfg = backend.skin_load_rules() or {}
            cfg["rules"] = rules
            cfg["enabled"] = bool(rules)
            ok, msg = backend.skin_save_rules(cfg, allow_empty=True)
            saved = (backend.skin_load_rules() or {}).get("rules") or []
            return ok, msg, saved

        def done(res):
            if isinstance(res, tuple) and len(res) == 3:
                _ok, _msg, saved = res
                self._rules = saved
            else:
                self._rules = rules
            self._render_rules()
            self.app.notify("已删除双阵营成对规则" if paired_drop else "已删除选中规则")

        self.app.run(job, on_done=done)

    def _clear_rules(self):
        def job(_w):
            cfg = backend.skin_load_rules() or {}
            cfg["rules"] = []
            cfg["enabled"] = False
            return backend.skin_save_rules(cfg, allow_empty=True)

        def done(_res):
            self._rules = []
            self._render_rules()
            self.app.notify("已清空全部规则")

        self.app.run(job, on_done=done)

    def _restore_all(self):
        def job(w):
            return oneclick.restore(emit=w.log.emit)

        def done(_res):
            self.app.notify("已还原外观配置")
            self.refresh()

        self.run(job, on_done=done)

    def _opt_toggled(self, key, on):
        def job(_w):
            if key == "self_only":
                return backend.skin_set_options(self_only=on)
            return backend.skin_set_options(killfeed_sim=on)

        self.app.run(job, on_done=lambda _r: self.app.notify("换肤选项已保存"), quiet=True)

    # ---------------- 自定义 Mod
    def _render_mods(self):
        self.tbl_mods.setRowCount(len(self._mods))
        for row, m in enumerate(self._mods):
            chk = QCheckBox()
            chk.setChecked(bool(m.get("enabled", True)))
            mid = m.get("id") or ""
            chk.toggled.connect(lambda on, _id=mid: self._toggle_mod(_id, on))
            self.tbl_mods.setCellWidget(row, 0, chk)
            self.tbl_mods.setItem(row, 1, QTableWidgetItem(str(m.get("name") or mid)))
            self.tbl_mods.setItem(row, 2, QTableWidgetItem(str(m.get("target") or "")))
            self.tbl_mods.setItem(row, 3, QTableWidgetItem(str(m.get("path") or "")))
            self.tbl_mods.setRowHeight(row, 34)
        self.badge_mods.set_state("%d 个" % len(self._mods), "ok" if self._mods else "")

    def _toggle_mod(self, mod_id, enabled):
        self.app.run(lambda _w: backend.custom_mods_toggle(mod_id, enabled),
                     on_done=lambda _r: self.app.notify("Mod 状态已更新"), quiet=True)

    def _delete_selected_mod(self):
        row = self.tbl_mods.currentRow()
        if not (0 <= row < len(self._mods)):
            return
        mid = self._mods[row].get("id") or ""
        if not mid:
            return
        self.app.run(lambda _w: backend.custom_mods_delete(mid),
                     on_done=lambda _r: (self.app.notify("已删除 Mod"), self.refresh()))

    def _export_uv(self):
        code = self.cmb_weapon.currentData() or ""
        if not code:
            self.lb_hint.setText("请先选择一把武器")
            return
        out_dir = QFileDialog.getExistingDirectory(self, "选择导出贴图目录")
        if not out_dir:
            return
        self.app.run(lambda _w: backend.custom_mods_export_textures(code, out_dir),
                     on_done=lambda r: self.app.notify("贴图导出完成" if r else "导出失败"))

    def _import_mod_menu(self):
        menu = QMenu(self)
        act_file = menu.addAction("选择 Mod 文件（贴图 / .bundle / .zip）")
        act_dir = menu.addAction("选择 Mod 文件夹")
        chosen = menu.exec(self.btn_import_mod.mapToGlobal(self.btn_import_mod.rect().bottomLeft()))
        if chosen is act_file:
            p, _ = QFileDialog.getOpenFileName(self, "选择 Mod 文件")
        elif chosen is act_dir:
            p = QFileDialog.getExistingDirectory(self, "选择 Mod 文件夹")
        else:
            return
        if not p:
            return
        code = self.cmb_weapon.currentData() or ""
        name = os.path.basename(p.rstrip("\\/"))
        self.app.run(lambda _w: backend.custom_mods_import(p, target_bundle=code, mod_name=name),
                     on_done=lambda _r: (self.app.notify("Mod 导入完成"), self.refresh()))
