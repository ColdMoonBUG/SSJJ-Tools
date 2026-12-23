# -*- coding: utf-8 -*-
"""外观与换肤页：武器皮肤/建模替换规则管理 + 第三方自定义 Mod。"""
from __future__ import annotations

import os
from PySide6.QtCore import QSize, Qt, QTimer
from PySide6.QtGui import QColor, QIcon, QPixmap
from PySide6.QtWidgets import (QAbstractItemView, QCheckBox, QColorDialog, QComboBox,
                               QDialog, QDoubleSpinBox, QFileDialog, QFrame,
                               QGridLayout, QHBoxLayout, QHeaderView, QLabel,
                               QLineEdit, QListView, QListWidget, QListWidgetItem,
                               QMenu, QPushButton, QScrollArea,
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
        self._spray_state = {}
        self._spray_pixmap_key = None
        self._refreshing = False
        self._ki_state = {}
        self._ki_catalog = []
        self._ki_slot_btns = {}
        self._ki_active_slot = "normal"
        self._ki_icon_cache = {}
        self._ki_gallery_sig = None
        self._ki_item_map = {}
        self._ki_search_timer = QTimer(self)
        self._ki_search_timer.setSingleShot(True)
        self._ki_search_timer.setInterval(120)
        self._ki_search_timer.timeout.connect(self._ki_render_gallery)
        self._role_sig = None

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
        self.lb_skin_sync = dim("皮肤表：读取中…", small=True)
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

        # 行 4：本地选项（独立开关：仅自己 / 击杀播报 / 专属徽标 / 三杀通报）
        r_opts = QHBoxLayout()
        r_opts.setSpacing(18)
        self.chk_self_only = QCheckBox("仅替换自己（不影响场景内其他玩家）")
        self.chk_self_only.setChecked(True)
        self.chk_self_only.toggled.connect(lambda on: self._opt_toggled("self_only", on))
        r_opts.addWidget(self.chk_self_only)
        r_opts.addStretch(1)
        look.add_layout(r_opts)

        r_kf = QHBoxLayout()
        r_kf.setSpacing(16)
        r_kf.addWidget(dim("局内播报：", small=True))
        self.chk_killfeed_sim = QCheckBox("本地模拟击杀播报")
        self.chk_killfeed_sim.setChecked(True)
        self.chk_killfeed_sim.setToolTip("右上角击杀提示替换为换肤后的武器 / 皮肤图标（纯本地显示）")
        self.chk_killfeed_sim.toggled.connect(lambda on: self._opt_toggled("killfeed_sim", on))

        self.chk_killfeed_badge = QCheckBox("专属徽标")
        self.chk_killfeed_badge.setChecked(True)
        self.chk_killfeed_badge.setToolTip("按目标传奇 / 英雄 / 皮肤品质点亮击杀条专属徽标（纯本地显示）")
        self.chk_killfeed_badge.toggled.connect(lambda on: self._opt_toggled("killfeed_badge", on))

        self.chk_killfeed_triple = QCheckBox("三杀通报")
        self.chk_killfeed_triple.setChecked(True)
        self.chk_killfeed_triple.setToolTip("三杀及以上连杀时在聊天栏本地播报换肤武器信息（零上行网络包）")
        self.chk_killfeed_triple.toggled.connect(lambda on: self._opt_toggled("killfeed_triple", on))

        r_kf.addWidget(self.chk_killfeed_sim)
        r_kf.addWidget(self.chk_killfeed_badge)
        r_kf.addWidget(self.chk_killfeed_triple)
        r_kf.addStretch(1)
        look.add_layout(r_kf)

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

        # ---------------- 自定义喷漆（局内本地替换）
        self.root.addWidget(self._build_spray_card())

        # ---------------- 击杀图标全解锁 & 官方图库 / 自定义击杀图标
        self.root.addWidget(self._build_kill_icon_card())

        # ---------------- 角色解锁 / 建模替换（含变异体）
        self.root.addWidget(self._build_role_card())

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
        if self._refreshing:
            return
        self._refreshing = True

        def job(_w):
            cat = backend.skin_catalog() or {"weapons": [], "skins": []}
            rules_cfg = backend.skin_load_rules() or {}
            mods = backend.custom_mods_list() or []
            try:
                sync_line = backend.skin_sync_line()
            except Exception:
                sync_line = ""
            try:
                spray_st = backend.spray_mod_load() or {}
            except Exception:
                spray_st = {}
            try:
                ki_st = backend.kill_icon_load() or {}
            except Exception:
                ki_st = {}
            try:
                ki_cat = list((backend.kill_icon_catalog() or {}).get("items") or [])
            except Exception:
                ki_cat = []
            try:
                role_st = backend.role_mod_status() or {}
            except Exception:
                role_st = {}
            try:
                role_cat = list((backend.role_mod_catalog() or {}).get("items") or [])
            except Exception:
                role_cat = []
            return {
                "cat": cat,
                "rules_cfg": rules_cfg,
                "mods": mods,
                "sync_line": sync_line,
                "spray_st": spray_st,
                "ki_st": ki_st,
                "ki_cat": ki_cat,
                "role_st": role_st,
                "role_cat": role_cat,
            }

        def done(d):
            self._refreshing = False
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
        kf_sim = bool(rcfg.get("killfeed_sim", True))
        for chk, val in (
            (self.chk_self_only, bool(rcfg.get("self_only", True))),
            (self.chk_killfeed_sim, kf_sim),
            (self.chk_killfeed_badge, bool(rcfg.get("killfeed_badge", kf_sim))),
            (self.chk_killfeed_triple, bool(rcfg.get("killfeed_triple", kf_sim))),
        ):
            chk.blockSignals(True)
            chk.setChecked(val)
            chk.blockSignals(False)

        self._rules = list(rcfg.get("rules") or [])
        self._render_rules()

        self._mods = list(d.get("mods") or [])
        self._render_mods()
        if d.get("sync_line") and getattr(self, "lb_skin_sync", None) is not None:
            self.lb_skin_sync.setText(d["sync_line"])
        self._apply_spray_state(d.get("spray_st") or {})
        self._ki_catalog = list(d.get("ki_cat") or [])
        self._apply_ki_state(d.get("ki_st") or {})
        self._ki_render_gallery()
        self._apply_role_state(d.get("role_st") or {}, d.get("role_cat") or [])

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
            cfg["killfeed_badge"] = self.chk_killfeed_badge.isChecked()
            cfg["killfeed_triple"] = self.chk_killfeed_triple.isChecked()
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
            if key in ("self_only", "killfeed_sim", "killfeed_badge", "killfeed_triple"):
                return backend.skin_set_options(**{key: on})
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

    # ---------------- 自定义喷漆（局内本地替换）
    def _build_spray_card(self):
        card = Card(
            "自定义喷漆（任意图片）",
            "将任意本地 PNG / JPG / WEBP / BMP / GIF 转为局内喷漆贴图（纯本地替换，零上行网络包，支持热更新）。",
            glyph="\uE790",
        )
        self.badge_spray = Badge("未启用")
        card.add_header_widget(self.badge_spray)

        body = QHBoxLayout()
        body.setSpacing(16)

        # 左侧预览框
        self.lb_spray_preview = QLabel("未选择\n图片")
        self.lb_spray_preview.setFixedSize(112, 112)
        self.lb_spray_preview.setAlignment(Qt.AlignCenter)
        self.lb_spray_preview.setStyleSheet(
            "background: #1a202c; border: 1px dashed #3d4859; border-radius: 10px; color: #7b8798; font-size: 12px;"
        )
        body.addWidget(self.lb_spray_preview)

        # 右侧控制区
        ctrl = QVBoxLayout()
        ctrl.setSpacing(8)

        r1 = QHBoxLayout()
        r1.setSpacing(16)
        self.chk_spray_enable = QCheckBox("启用自定义喷漆")
        self.chk_spray_enable.toggled.connect(lambda on: self._spray_opt("enabled", on))
        self.chk_spray_self = QCheckBox("仅替换自己的喷漆（取消勾选则替换所有人喷漆）")
        self.chk_spray_self.setChecked(True)
        self.chk_spray_self.toggled.connect(lambda on: self._spray_opt("self_only", on))
        self.chk_spray_hide_name = QCheckBox("隐藏喷漆下方昵称")
        self.chk_spray_hide_name.toggled.connect(lambda on: self._spray_opt("hide_name", on))
        self.chk_spray_aspect = QCheckBox("保持原图比例")
        self.chk_spray_aspect.setChecked(True)
        self.chk_spray_aspect.toggled.connect(lambda on: self._spray_opt("keep_aspect", on))
        r1.addWidget(self.chk_spray_enable)
        r1.addWidget(self.chk_spray_self)
        r1.addWidget(self.chk_spray_hide_name)
        r1.addWidget(self.chk_spray_aspect)
        r1.addStretch(1)
        ctrl.addLayout(r1)

        r2 = QHBoxLayout()
        r2.setSpacing(10)
        r2.addWidget(dim("透明度：", small=True))
        self.sld_spray_opacity = QSlider(Qt.Horizontal)
        self.sld_spray_opacity.setRange(20, 100)
        self.sld_spray_opacity.setValue(100)
        self.sld_spray_opacity.setFixedWidth(150)
        self.sld_spray_opacity.sliderReleased.connect(
            lambda: self._spray_opt("opacity", self.sld_spray_opacity.value())
        )
        self.lb_spray_opacity = dim("100%", small=True)
        self.lb_spray_opacity.setFixedWidth(38)
        self.sld_spray_opacity.valueChanged.connect(
            lambda v: self.lb_spray_opacity.setText("%d%%" % v)
        )
        r2.addWidget(self.sld_spray_opacity)
        r2.addWidget(self.lb_spray_opacity)

        r2.addSpacing(12)
        r2.addWidget(dim("分辨率：", small=True))
        self.cmb_spray_res = QComboBox()
        for sz in (256, 512, 1024):
            self.cmb_spray_res.addItem("%d × %d" % (sz, sz), sz)
        self.cmb_spray_res.setCurrentIndex(1)
        self.cmb_spray_res.currentIndexChanged.connect(
            lambda _i: self._spray_opt("resolution", self.cmb_spray_res.currentData())
        )
        r2.addWidget(self.cmb_spray_res)
        r2.addStretch(1)
        ctrl.addLayout(r2)

        r3 = QHBoxLayout()
        r3.setSpacing(8)
        self.btn_spray_pick = QPushButton("选择喷漆图片…")
        self.btn_spray_pick.clicked.connect(self._spray_pick_image)
        self.btn_spray_clear = QPushButton("清除并恢复默认")
        self.btn_spray_clear.setObjectName("Danger")
        self.btn_spray_clear.clicked.connect(self._spray_clear)
        self.lb_spray_info = dim("支持 PNG / JPG / WEBP / BMP / GIF（自动留 2px 透明防溢边）", small=True)
        r3.addWidget(self.btn_spray_pick)
        r3.addWidget(self.btn_spray_clear)
        r3.addWidget(self.lb_spray_info, 1)
        ctrl.addLayout(r3)

        r4 = QHBoxLayout()
        r4.setSpacing(8)
        self.ed_spray_url = QLineEdit()
        self.ed_spray_url.setPlaceholderText("或填入喷漆图片直链 / 图片 API 接口（https://...）")
        self.btn_spray_url = QPushButton("从接口拉取")
        self.btn_spray_url.clicked.connect(self._spray_fetch_url)
        r4.addWidget(self.ed_spray_url, 1)
        r4.addWidget(self.btn_spray_url)
        ctrl.addLayout(r4)

        body.addLayout(ctrl, 1)
        card.add_layout(body)
        return card

    def _load_spray_ui(self):
        try:
            st = backend.spray_mod_load() or {}
        except Exception:
            st = {}
        self._apply_spray_state(st)

    def _apply_spray_state(self, st):
        self._spray_state = dict(st or {})
        en = bool(st.get("enabled"))
        for chk, val in (
            (self.chk_spray_enable, en),
            (self.chk_spray_self, bool(st.get("self_only", True))),
            (self.chk_spray_hide_name, bool(st.get("hide_name", False))),
            (self.chk_spray_aspect, bool(st.get("keep_aspect", True))),
        ):
            chk.blockSignals(True)
            chk.setChecked(val)
            chk.blockSignals(False)
        op = int(st.get("opacity") or 100)
        self.sld_spray_opacity.blockSignals(True)
        self.sld_spray_opacity.setValue(op)
        self.sld_spray_opacity.blockSignals(False)
        self.lb_spray_opacity.setText("%d%%" % op)
        res = int(st.get("resolution") or 512)
        self.cmb_spray_res.blockSignals(True)
        idx = self.cmb_spray_res.findData(res)
        self.cmb_spray_res.setCurrentIndex(idx if idx >= 0 else 1)
        self.cmb_spray_res.blockSignals(False)

        img_path = str(st.get("image_path") or "")
        if img_path and os.path.isfile(img_path):
            try:
                key = (img_path, os.stat(img_path).st_mtime_ns)
            except OSError:
                key = None
            if key is not None and key != self._spray_pixmap_key:
                pm = QPixmap(img_path)
                if not pm.isNull():
                    self.lb_spray_preview.setPixmap(
                        pm.scaled(104, 104, Qt.KeepAspectRatio, Qt.SmoothTransformation)
                    )
                    self.lb_spray_preview.setText("")
                    self._spray_pixmap_key = key
            self.lb_spray_info.setText(
                "当前：%s（%d×%d，透明度 %d%%）" % (st.get("source_name") or os.path.basename(img_path), res, res, op)
            )
        else:
            self._spray_pixmap_key = None
            self.lb_spray_preview.setPixmap(QPixmap())
            self.lb_spray_preview.setText("未选择\n图片")
            self.lb_spray_info.setText("支持 PNG / JPG / WEBP / BMP / GIF（自动留 2px 透明防溢边）")
        self.badge_spray.set_state("已启用" if en and st.get("has_image") else ("待选图" if en else "未启用"),
                                   "ok" if en and st.get("has_image") else "")

    def _spray_opt(self, key, value):
        def job(_w):
            return backend.spray_mod_set_options(**{key: value})

        def done(res):
            if isinstance(res, tuple) and len(res) == 3:
                _ok, msg, st = res
                self._apply_spray_state(st)
                if msg:
                    self.app.notify(msg)

        self.app.run(job, on_done=done, quiet=True)

    def _spray_pick_image(self):
        p, _ = QFileDialog.getOpenFileName(
            self, "选择自定义喷漆图片", "",
            "图片文件 (*.png *.jpg *.jpeg *.webp *.bmp *.gif);;所有文件 (*.*)",
        )
        if not p:
            return
        keep_aspect = self.chk_spray_aspect.isChecked()
        opacity = self.sld_spray_opacity.value()
        res = self.cmb_spray_res.currentData() or 512

        def job(_w):
            return backend.spray_mod_import(p, keep_aspect=keep_aspect, opacity=opacity, resolution=res)

        def done(r):
            if isinstance(r, tuple) and len(r) == 3:
                ok, msg, st = r
                self._apply_spray_state(st)
                self.app.notify(msg)
                if not ok:
                    self.lb_spray_info.setText(msg)

        self.app.run(job, on_done=done)

    def _spray_fetch_url(self):
        url = (self.ed_spray_url.text() or "").strip()
        if not url:
            self.lb_spray_info.setText("请先输入图片直链或 API 接口地址")
            return
        self.btn_spray_url.setEnabled(False)
        self.lb_spray_info.setText("正在从图片接口拉取喷漆贴图…")

        def job(_w):
            return backend.spray_set_image_url(url, auto_enable=True)

        def done(r):
            self.btn_spray_url.setEnabled(True)
            if isinstance(r, tuple) and len(r) == 3:
                ok, msg, st = r
                self._apply_spray_state(st)
                self.lb_spray_info.setText(msg)
                self.app.notify(msg)

        self.app.run(job, on_done=done)

    def _spray_clear(self):
        def job(_w):
            return backend.spray_mod_clear()

        def done(r):
            if isinstance(r, tuple) and len(r) == 3:
                _ok, msg, st = r
                self._apply_spray_state(st)
                self.app.notify(msg)

        self.app.run(job, on_done=done)

    # ---------------- 击杀图标全解锁 & 统一图库（官方 + 自定义）
    def _build_kill_icon_card(self):
        card = Card(
            "击杀图标全解锁（官方 + 自定义统一图库）",
            "自定义上传的图片会直接加入下方图库（与官方 244 款图标同等使用）；先选中上方击杀类型槽位，再点击任意图标即可装备。",
            glyph="\uE7FC",
        )
        self.badge_ki = Badge("未启用")
        card.add_header_widget(self.badge_ki)

        # 行 1：主开关 + 上传自定义 + 同步/加载官方图库
        r1 = QHBoxLayout()
        r1.setSpacing(10)
        self.chk_ki_enable = QCheckBox("启用击杀图标替换 / 全解锁")
        self.chk_ki_enable.toggled.connect(lambda on: self._ki_opt("enabled", on))
        r1.addWidget(self.chk_ki_enable)
        r1.addStretch(1)

        self.btn_ki_custom_pick = QPushButton("上传自定义图标…")
        self.btn_ki_custom_pick.setObjectName("Chip")
        self.btn_ki_custom_pick.clicked.connect(self._ki_pick_custom_image)
        self.btn_ki_custom_url = QPushButton("从接口导入")
        self.btn_ki_custom_url.setObjectName("Chip")
        self.btn_ki_custom_url.clicked.connect(self._ki_import_custom_url)
        self.btn_ki_custom_del = QPushButton("删除选中自定义")
        self.btn_ki_custom_del.setObjectName("Danger")
        self.btn_ki_custom_del.clicked.connect(self._ki_delete_selected_custom)
        self.btn_ki_sync = QPushButton("同步官方图库")
        self.btn_ki_sync.setObjectName("Chip")
        self.btn_ki_sync.clicked.connect(self._ki_sync_catalog)
        self.btn_ki_load_imgs = QPushButton("加载全部预览图")
        self.btn_ki_load_imgs.setObjectName("Chip")
        self.btn_ki_load_imgs.clicked.connect(self._ki_load_visible_previews)
        r1.addWidget(self.btn_ki_custom_pick)
        r1.addWidget(self.btn_ki_custom_url)
        r1.addWidget(self.btn_ki_custom_del)
        r1.addWidget(self.btn_ki_sync)
        r1.addWidget(self.btn_ki_load_imgs)
        card.add_layout(r1)

        # 行 2：4 个槽位（点击选中要配置的击杀类别）
        slot_row = QHBoxLayout()
        slot_row.setSpacing(8)
        for slot_key, slot_label in (
            ("normal", "普通击杀"),
            ("headshot", "爆头击杀"),
            ("knife", "近战击杀"),
            ("special", "特殊击杀"),
        ):
            btn = QPushButton("%s：默认" % slot_label)
            btn.setCheckable(True)
            btn.setChecked(slot_key == self._ki_active_slot)
            btn.setIconSize(QSize(26, 26))
            btn.setMinimumHeight(38)
            btn.clicked.connect(lambda _c=False, k=slot_key: self._ki_select_slot(k))
            self._ki_slot_btns[slot_key] = (btn, slot_label)
            slot_row.addWidget(btn, 1)
        card.add_layout(slot_row)

        # 行 3：过滤与搜索
        flt = QHBoxLayout()
        flt.setSpacing(8)
        self.cmb_ki_kind = QComboBox()
        for label, val in (
            ("全部类型", ""),
            ("自定义图标", "__custom__"),
            ("普通击杀", "1"),
            ("爆头击杀", "2"),
            ("近战击杀", "3"),
            ("特殊击杀", "4"),
            ("全类型通用", "1|2|3|4"),
        ):
            self.cmb_ki_kind.addItem(label, val)
        self.cmb_ki_kind.currentIndexChanged.connect(lambda _i: self._ki_render_gallery())
        self.ed_ki_search = QLineEdit()
        self.ed_ki_search.setPlaceholderText("搜索击杀图标名称或代号（如 天神 / 狂鲨 / 马年 / 自定义）…")
        self.ed_ki_search.textChanged.connect(lambda _t: self._ki_search_timer.start())
        self.lb_ki_count = dim("0 款", small=True)
        flt.addWidget(self.cmb_ki_kind)
        flt.addWidget(self.ed_ki_search, 1)
        flt.addWidget(self.lb_ki_count)
        card.add_layout(flt)

        # 行 4：统一图库网格（自定义图标置顶 + 官方图标）
        self.lst_ki_gallery = QListWidget()
        self.lst_ki_gallery.setViewMode(QListView.IconMode)
        self.lst_ki_gallery.setIconSize(QSize(72, 72))
        self.lst_ki_gallery.setGridSize(QSize(112, 108))
        self.lst_ki_gallery.setResizeMode(QListView.Adjust)
        self.lst_ki_gallery.setMovement(QListView.Static)
        self.lst_ki_gallery.setWordWrap(True)
        self.lst_ki_gallery.setMinimumHeight(260)
        self.lst_ki_gallery.setMaximumHeight(340)
        self.lst_ki_gallery.setStyleSheet(
            "QListWidget { background: #141922; border: 1px solid #263041; border-radius: 10px; padding: 6px; }"
            "QListWidget::item { border-radius: 8px; padding: 4px; color: #dbe3ee; font-size: 11px; }"
            "QListWidget::item:hover { background: #222d3f; }"
            "QListWidget::item:selected { background: #1f4f82; color: #ffffff; }"
        )
        self.lst_ki_gallery.itemClicked.connect(self._ki_pick_gallery_item)
        card.add(self.lst_ki_gallery)

        self.lb_ki_status = dim(
            "提示：先点上方槽位（普通/爆头/近战/特殊），再点图库中任意官方或自定义图标即可装备到该槽位。",
            small=True,
        )
        self.lb_ki_status.setWordWrap(True)
        card.add(self.lb_ki_status)
        return card

    def _load_kill_icon_ui(self):
        try:
            st = backend.kill_icon_load() or {}
        except Exception:
            st = {}
        try:
            cat = backend.kill_icon_catalog() or {}
            self._ki_catalog = list(cat.get("items") or [])
        except Exception:
            self._ki_catalog = []
        self._apply_ki_state(st)
        self._ki_render_gallery()

    def _get_ki_icon(self, code):
        if not code:
            return QIcon(), False
        import kill_icon_mod as KM
        pp = KM.preview_path(code)
        try:
            mtime = pp.stat().st_mtime_ns
        except OSError:
            self._ki_icon_cache.pop(code, None)
            return QIcon(), False
        cached = self._ki_icon_cache.get(code)
        if cached is not None and cached[0] == mtime:
            return cached[1], True
        icon = QIcon(str(pp))
        self._ki_icon_cache[code] = (mtime, icon)
        return icon, True

    def _apply_ki_state(self, st):
        self._ki_state = dict(st or {})
        en = bool(st.get("enabled"))
        self.chk_ki_enable.blockSignals(True)
        self.chk_ki_enable.setChecked(en)
        self.chk_ki_enable.blockSignals(False)

        by_code = {it.get("code"): it for it in self._ki_catalog if it.get("code")}
        for sk, (btn, label) in self._ki_slot_btns.items():
            code = str(st.get(sk) or "")
            it = by_code.get(code)
            if it:
                prefix = "[自] " if it.get("is_custom") else ""
                disp = "%s%s" % (prefix, it.get("name") or code)
            else:
                disp = code or "默认"
            btn.setText("%s：%s" % (label, disp))
            icon, ok = self._get_ki_icon(code)
            btn.setIcon(icon if ok else QIcon())

        self.badge_ki.set_state("全解锁已开" if en else "未启用", "ok" if en else "")

    def _ki_select_slot(self, slot_key):
        self._ki_active_slot = slot_key
        for k, (btn, _label) in self._ki_slot_btns.items():
            btn.setChecked(k == slot_key)
        self.lb_ki_status.setText("当前正在配置槽位：%s（点击图库中任意官方或自定义图标即可应用）" % self._ki_slot_btns[slot_key][1])

    def _ki_filtered_items(self):
        kind_f = str(self.cmb_ki_kind.currentData() or "")
        q = (self.ed_ki_search.text() or "").strip().lower()
        out = []
        for it in self._ki_catalog:
            if kind_f == "__custom__":
                if not it.get("is_custom"):
                    continue
            elif kind_f and str(it.get("kind") or "") != kind_f:
                continue
            if q:
                hay = ("%s %s %s %s" % (
                    it.get("name") or "", it.get("code") or "",
                    it.get("weapon") or "", "自定义" if it.get("is_custom") else "",
                )).lower()
                if q not in hay:
                    continue
            out.append(it)
        return out

    def _update_ki_count_label(self, items, cached_cnt):
        custom_cnt = sum(1 for it in items if it.get("is_custom"))
        if custom_cnt:
            self.lb_ki_count.setText("%d 款（含自定义 %d · 已缓存 %d）" % (len(items), custom_cnt, cached_cnt))
        else:
            self.lb_ki_count.setText("%d 款（已缓存 %d）" % (len(items), cached_cnt))

    def _ki_refresh_icons(self, items=None):
        if items is None:
            items = self._ki_filtered_items()
        cached_cnt = 0
        self.lst_ki_gallery.setUpdatesEnabled(False)
        try:
            for it in items:
                code = str(it.get("code") or "")
                li = self._ki_item_map.get(code)
                icon, ok = self._get_ki_icon(code)
                if ok:
                    cached_cnt += 1
                    if li is not None:
                        cur = self._ki_icon_cache.get(code)
                        if li.data(Qt.UserRole + 1) != (cur[0] if cur else None):
                            li.setIcon(icon)
                            li.setData(Qt.UserRole + 1, cur[0] if cur else None)
                elif li is not None and li.data(Qt.UserRole + 1) is not None:
                    li.setIcon(QIcon())
                    li.setData(Qt.UserRole + 1, None)
        finally:
            self.lst_ki_gallery.setUpdatesEnabled(True)
        self._update_ki_count_label(items, cached_cnt)

    def _ki_render_gallery(self):
        kind_f = str(self.cmb_ki_kind.currentData() or "")
        q = (self.ed_ki_search.text() or "").strip().lower()
        items = self._ki_filtered_items()
        sig = (
            kind_f,
            q,
            tuple(
                (str(it.get("code") or ""), str(it.get("name") or ""), bool(it.get("is_custom")),
                 str(it.get("kind") or ""), int(it.get("quality") or 1))
                for it in items
            ),
        )
        if sig == self._ki_gallery_sig and len(self._ki_item_map) == len(items):
            self._ki_refresh_icons(items)
            return

        self._ki_gallery_sig = sig
        self._ki_item_map = {}
        qual_colors = {4: "#ffbb55", 3: "#c99bff", 2: "#66ccff", 1: "#dbe3ee"}
        cached_cnt = 0
        self.lst_ki_gallery.setUpdatesEnabled(False)
        try:
            self.lst_ki_gallery.clear()
            for it in items:
                code = str(it.get("code") or "")
                name = str(it.get("name") or code)
                is_cust = bool(it.get("is_custom"))
                ql = int(it.get("quality") or 1)
                label = ("[自] " + name) if is_cust else name
                li = QListWidgetItem(label)
                li.setData(Qt.UserRole, code)
                li.setToolTip("%s\n代号：%s\n类型：%s · 来源：%s" % (
                    name, code, it.get("kind_label") or "",
                    "自定义上传" if is_cust else (it.get("quality_label") or "官方"),
                ))
                li.setForeground(QColor("#52e5b7" if is_cust else qual_colors.get(ql, "#dbe3ee")))
                li.setTextAlignment(Qt.AlignHCenter | Qt.AlignTop)
                icon, ok = self._get_ki_icon(code)
                if ok:
                    cached_cnt += 1
                    li.setIcon(icon)
                    cur = self._ki_icon_cache.get(code)
                    li.setData(Qt.UserRole + 1, cur[0] if cur else None)
                self.lst_ki_gallery.addItem(li)
                self._ki_item_map[code] = li
        finally:
            self.lst_ki_gallery.setUpdatesEnabled(True)
        self._update_ki_count_label(items, cached_cnt)

    def _ki_load_visible_previews(self):
        import kill_icon_mod as KM
        if getattr(self, "_ki_loading", False):
            return
        all_with_url = [it for it in self._ki_filtered_items() if it.get("preview_url")]
        if not all_with_url:
            self.lb_ki_status.setText("当前筛选结果没有可下载的官方预览图（请先点「同步官方图库」）")
            return
        missing = [it for it in all_with_url if not KM.preview_path(str(it.get("code") or "")).is_file()]
        if not missing:
            self._ki_render_gallery()
            self.lb_ki_status.setText("当前筛选的全部 %d 款击杀图标预览图已加载完成" % len(all_with_url))
            return

        self._ki_loading = True
        self.btn_ki_load_imgs.setEnabled(False)
        batch_size = 32
        total_missing = len(missing)
        total_all = len(all_with_url)
        already = total_all - total_missing
        self._ki_batch_queue = [missing[i:i + batch_size] for i in range(0, total_missing, batch_size)]
        self._ki_batch_done = already
        self._ki_batch_total = total_all
        self._ki_run_next_preview_batch()

    def _ki_run_next_preview_batch(self):
        queue = getattr(self, "_ki_batch_queue", None) or []
        if not queue:
            self._ki_loading = False
            self.btn_ki_load_imgs.setEnabled(True)
            self._ki_render_gallery()
            self._apply_ki_state(self._ki_state)
            self.lb_ki_status.setText("全部击杀图标预览图已加载（%d / %d 款）" % (
                getattr(self, "_ki_batch_done", 0),
                getattr(self, "_ki_batch_total", 0),
            ))
            self.app.notify("击杀图标预览图已全部加载完成")
            return

        batch = queue.pop(0)
        self.lb_ki_status.setText("正在从 4399 CDN 拉取并解码击杀图标预览：%d / %d 款…" % (
            getattr(self, "_ki_batch_done", 0),
            getattr(self, "_ki_batch_total", 0),
        ))

        def job(_w):
            return backend.kill_icon_fetch_previews(batch, max_workers=10)

        def done(res):
            got = len(res) if isinstance(res, dict) else 0
            self._ki_batch_done = getattr(self, "_ki_batch_done", 0) + got
            self._ki_refresh_icons()
            self._apply_ki_state(self._ki_state)
            self._ki_run_next_preview_batch()

        self.app.run(job, on_done=done, quiet=True)

    def _ki_sync_catalog(self):
        ch = self.cmb_sync_channel.currentData() or "s994"
        self.btn_ki_sync.setEnabled(False)
        self.lb_ki_status.setText("正在从 4399 CDN (%s) 同步官方击杀图标目录…" % ch)

        def job(_w):
            return backend.kill_icon_sync_catalog(channel=ch)

        def done(res):
            self.btn_ki_sync.setEnabled(True)
            if isinstance(res, tuple) and len(res) == 3:
                ok, msg, cat = res
                self._ki_catalog = list((cat or {}).get("items") or [])
                self._ki_render_gallery()
                self._apply_ki_state(self._ki_state)
                self.lb_ki_status.setText(msg)
                self.app.notify(msg)
                if ok:
                    self._ki_load_visible_previews()

        self.app.run(job, on_done=done)

    def _ki_pick_gallery_item(self, item):
        code = str(item.data(Qt.UserRole) or "").strip()
        if not code:
            return
        slot = self._ki_active_slot
        kwargs = {slot: code, "enabled": True}

        def job(_w):
            return backend.kill_icon_save_options(**kwargs)

        def done(res):
            if isinstance(res, tuple) and len(res) == 3:
                _ok, _msg, st = res
                self._apply_ki_state(st)
                self.app.notify("已装备「%s」到%s" % (item.text(), self._ki_slot_btns[slot][1]))

        self.app.run(job, on_done=done, quiet=True)

    def _ki_opt(self, key, value):
        def job(_w):
            return backend.kill_icon_save_options(**{key: value})

        def done(res):
            if isinstance(res, tuple) and len(res) == 3:
                _ok, msg, st = res
                self._apply_ki_state(st)
                if msg:
                    self.app.notify(msg)

        self.app.run(job, on_done=done, quiet=True)

    def _ki_pick_custom_image(self):
        p, _ = QFileDialog.getOpenFileName(
            self, "上传自定义击杀图标到图库", "",
            "图片文件 (*.png *.jpg *.jpeg *.webp *.bmp *.gif);;所有文件 (*.*)",
        )
        if not p:
            return
        slot = self._ki_active_slot

        def job(_w):
            return backend.kill_icon_import_custom(p, slot=slot)

        def done(res):
            if isinstance(res, tuple) and len(res) == 4:
                _ok, msg, st, _item = res
                self._ki_catalog = list((backend.kill_icon_catalog() or {}).get("items") or [])
                self._apply_ki_state(st)
                self._ki_render_gallery()
                self.lb_ki_status.setText(msg)
                self.app.notify(msg)

        self.app.run(job, on_done=done)


    def _ki_import_custom_url(self):
        from PySide6.QtWidgets import QInputDialog
        url, ok = QInputDialog.getText(self, "从图片接口导入击杀图标", "请输入图片直链或 API 接口地址（http/https）：")
        url = (url or "").strip()
        if not ok or not url:
            return
        slot = self._ki_active_slot
        self.lb_ki_status.setText("正在从图片接口拉取击杀图标…")

        def job(_w):
            return backend.kill_icon_upload_url(url, slot=slot, name="接口图标")

        def done(res):
            if isinstance(res, tuple) and len(res) == 4:
                _ok, msg, st, _item = res
                self._ki_catalog = list((backend.kill_icon_catalog() or {}).get("items") or [])
                self._apply_ki_state(st)
                self._ki_render_gallery()
                self.lb_ki_status.setText(msg)
                self.app.notify(msg)

        self.app.run(job, on_done=done)

    def _ki_delete_selected_custom(self):
        item = self.lst_ki_gallery.currentItem()
        if not item:
            self.lb_ki_status.setText("请先在图库中选中要删除的自定义图标（标记为 [自]）")
            return
        code = str(item.data(Qt.UserRole) or "").strip()
        import kill_icon_mod as KM
        if not KM.is_custom_code(code):
            self.lb_ki_status.setText("官方图标不可删除，只能删除标记为 [自] 的自定义图标")
            return

        def job(_w):
            return backend.kill_icon_delete_custom(code)

        def done(res):
            if isinstance(res, tuple) and len(res) == 3:
                _ok, msg, st = res
                self._ki_icon_cache.pop(code, None)
                self._ki_catalog = list((backend.kill_icon_catalog() or {}).get("items") or [])
                self._apply_ki_state(st)
                self._ki_render_gallery()
                self.lb_ki_status.setText(msg)
                self.app.notify(msg)

        self.app.run(job, on_done=done)

    # ---------------------------------------------------------------- 角色解锁 / 建模替换（含变异体 / 他人 / 第三方）
    def _build_role_card(self):
        card = Card("角色解锁 / 建模替换（含变异体 / 他人 / 第三方）",
                    "支持官方全角色（含变异体）、切换作用对象（仅自己 / 仅他人 / 所有人）及导入第三方模型（.ab / .unity3d / .bundle / .fbx / .obj）。")
        self._role_items = []

        row1 = QHBoxLayout()
        row1.setSpacing(8)
        self.chk_role_enable = QCheckBox("启用角色建模替换")
        row1.addWidget(self.chk_role_enable)

        self.chk_role_hand = QCheckBox("同步替换手模")
        self.chk_role_hand.setChecked(True)
        row1.addWidget(self.chk_role_hand)

        self.cmb_role_target = QComboBox()
        for tkey, tlabel in (("self", "仅替换自己"), ("enemy", "仅对方阵营"), ("ally", "仅己方阵营"), ("others", "仅替换他人"), ("all", "替换所有人")):
            self.cmb_role_target.addItem(tlabel, tkey)
        row1.addWidget(self.cmb_role_target)

        self.cmb_role_group = QComboBox()
        for gid, label in ((-1, "全部角色"), (99, "第三方模型"), (3, "变异体"), (1, "风暴联盟"), (2, "雷霆战警"), (0, "通用 / 特殊")):
            self.cmb_role_group.addItem(label, gid)
        self.cmb_role_group.currentIndexChanged.connect(self._role_refill)
        row1.addWidget(self.cmb_role_group)

        self.ed_role_search = QLineEdit()
        self.ed_role_search.setPlaceholderText("搜索角色名 / 代码（如 魅影、疾风体）")
        self.ed_role_search.textChanged.connect(self._role_refill)
        row1.addWidget(self.ed_role_search, 1)
        card.add_layout(row1)

        row2 = QHBoxLayout()
        row2.setSpacing(8)
        self.cmb_role_pick = QComboBox()
        self.cmb_role_pick.setMinimumWidth(240)
        row2.addWidget(self.cmb_role_pick, 1)

        btn_apply = QPushButton("应用角色")
        btn_apply.clicked.connect(self._role_apply)
        row2.addWidget(btn_apply)

        btn_reset = QPushButton("还原默认")
        btn_reset.clicked.connect(self._role_reset)
        row2.addWidget(btn_reset)

        btn_import = QPushButton("导入第三方模型")
        btn_import.clicked.connect(self._role_import_custom)
        row2.addWidget(btn_import)

        btn_del = QPushButton("删除第三方")
        btn_del.clicked.connect(self._role_delete_custom)
        row2.addWidget(btn_del)

        btn_sync = QPushButton("同步官方库")
        btn_sync.clicked.connect(self._role_sync)
        row2.addWidget(btn_sync)
        card.add_layout(row2)

        self.lb_role_status = QLabel("角色库：加载中…")
        self.lb_role_status.setObjectName("Sub")
        self.lb_role_status.setWordWrap(True)
        card.add(self.lb_role_status)
        return card

    def _apply_role_state(self, st, items):
        cfg = (st or {}).get("config") or {}
        cur_mode = str(cfg.get("target_mode") or "self")
        cur_carrer = str(cfg.get("carrer") or "")
        cur_id = int(cfg.get("role_id") or 0)
        sig = (
            bool(cfg.get("enabled")),
            bool(cfg.get("replace_hand", True)),
            cur_mode,
            cur_carrer,
            cur_id,
            int((st or {}).get("custom_count") or 0),
            len(items),
            tuple(str(r.get("carrer") or r.get("id") or "") for r in items),
        )
        if sig == self._role_sig:
            return
        self._role_sig = sig
        self._role_items = list(items)

        self.chk_role_enable.setChecked(bool(cfg.get("enabled")))
        self.chk_role_hand.setChecked(bool(cfg.get("replace_hand", True)))
        idx_mode = self.cmb_role_target.findData(cur_mode)
        if idx_mode >= 0:
            self.cmb_role_target.setCurrentIndex(idx_mode)

        self._role_refill()
        for i in range(self.cmb_role_pick.count()):
            d = self.cmb_role_pick.itemData(i)
            if not isinstance(d, dict):
                continue
            if (cur_carrer and str(d.get("carrer") or "") == cur_carrer) or (
                cur_id > 0 and int(d.get("id") or 0) == cur_id
            ):
                self.cmb_role_pick.setCurrentIndex(i)
                break
        cur_name = cfg.get("role_name") or "未选择"
        mode_labels = {"self": "仅自己", "enemy": "仅对方阵营", "ally": "仅己方阵营", "others": "仅他人", "all": "所有人"}
        self.lb_role_status.setText(
            "角色库：%d 款（第三方 %d 款）｜当前：%s · %s（%s）" % (
                len(self._role_items),
                int((st or {}).get("custom_count") or 0),
                "已启用" if cfg.get("enabled") else "未启用",
                mode_labels.get(cur_mode, cur_mode),
                cur_name,
            )
        )

    def _role_refill(self):
        gid = self.cmb_role_group.currentData()
        q = (self.ed_role_search.text() or "").strip().lower()
        self.cmb_role_pick.clear()
        gtags = {0: "通用", 1: "风暴", 2: "雷霆", 3: "变异体", 99: "三方"}
        shown = 0
        for r in self._role_items:
            rg = int(r.get("group") or 0)
            if gid is not None and gid != -1 and rg != int(gid):
                continue
            name = str(r.get("name") or "")
            carrer = str(r.get("carrer") or "")
            if q and (q not in name.lower() and q not in carrer.lower()):
                continue
            tag = gtags.get(rg, "其它")
            self.cmb_role_pick.addItem("[%s] %s (%s)" % (tag, name, carrer or r.get("id")), r)
            shown += 1
        if shown == 0:
            self.cmb_role_pick.addItem("没有匹配的角色", None)

    def _role_apply(self):
        role = self.cmb_role_pick.currentData()
        if not isinstance(role, dict):
            self.lb_role_status.setText("请先选择一个有效角色")
            return
        en = bool(self.chk_role_enable.isChecked())
        tmode = str(self.cmb_role_target.currentData() or "self")
        rhand = bool(self.chk_role_hand.isChecked())
        _ok, msg, st = backend.role_mod_set(en, role, target_mode=tmode, replace_hand=rhand)
        self.lb_role_status.setText("角色库：%d 款（第三方 %d 款）｜%s" % (
            st.get("count", 0), int(st.get("custom_count") or 0), msg))
        self.app.notify(msg)

    def _role_reset(self):
        self.chk_role_enable.setChecked(False)
        tmode = str(self.cmb_role_target.currentData() or "self")
        _ok, msg, st = backend.role_mod_set(False, None, target_mode=tmode)
        self.lb_role_status.setText("角色库：%d 款（第三方 %d 款）｜%s" % (
            st.get("count", 0), int(st.get("custom_count") or 0), msg))
        self.app.notify(msg)

    def _role_import_custom(self):
        path, _ = QFileDialog.getOpenFileName(
            self, "选择第三方角色模型文件", "",
            "模型与资源包 (*.ab *.unity3d *.bundle *.fbx *.obj);;所有文件 (*.*)",
        )
        if not path:
            return
        ok, msg, st, item = backend.role_mod_import_custom(path)
        if ok:
            cat = backend.role_mod_catalog() or {}
            self._role_items = list(cat.get("items") or [])
            self._role_refill()
            if isinstance(item, dict):
                cc = str(item.get("carrer") or "")
                for i in range(self.cmb_role_pick.count()):
                    d = self.cmb_role_pick.itemData(i)
                    if isinstance(d, dict) and str(d.get("carrer") or "") == cc:
                        self.cmb_role_pick.setCurrentIndex(i)
                        break
        self.lb_role_status.setText("角色库：%d 款（第三方 %d 款）｜%s" % (
            st.get("count", 0), int(st.get("custom_count") or 0), msg))
        self.app.notify(msg)

    def _role_delete_custom(self):
        role = self.cmb_role_pick.currentData()
        if not isinstance(role, dict):
            self.lb_role_status.setText("请先选中一个标记为 [三方] 的第三方模型")
            return
        code = str(role.get("carrer") or "")
        import role_mod as RM
        if not RM.is_custom_code(code):
            self.lb_role_status.setText("官方角色不可删除，只能删除标记为 [三方] 的第三方模型")
            return
        _ok, msg, st = backend.role_mod_delete_custom(code)
        cat = backend.role_mod_catalog() or {}
        self._role_items = list(cat.get("items") or [])
        self._role_refill()
        self.lb_role_status.setText("角色库：%d 款（第三方 %d 款）｜%s" % (
            st.get("count", 0), int(st.get("custom_count") or 0), msg))
        self.app.notify(msg)

    def _role_sync(self):
        self.lb_role_status.setText("正在从 4399 CDN 同步官方角色库…")

        def job(_w):
            ch = backend.skin_sync_channel() or "s994"
            return backend.role_mod_sync(ch)

        def done(res):
            if isinstance(res, tuple) and len(res) == 4:
                _ok, msg, st, cat = res
                self._role_items = list((cat or {}).get("items") or [])
                self._role_refill()
                self.lb_role_status.setText("角色库：%d 款（第三方 %d 款）｜%s" % (
                    st.get("count", 0), int(st.get("custom_count") or 0), msg))
                self.app.notify(msg)

        self.app.run(job, on_done=done)
