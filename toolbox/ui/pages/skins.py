# -*- coding: utf-8 -*-
"""外观与换肤页：武器皮肤/建模替换规则管理 + 第三方自定义 Mod。"""
from __future__ import annotations

import os
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QAbstractItemView, QCheckBox, QComboBox,
                               QFileDialog, QHBoxLayout, QHeaderView, QLabel,
                               QLineEdit, QMenu, QPushButton, QTableWidget,
                               QTableWidgetItem)

import backend
from catalog_order import new_arrival_codes, ordered_catalog
import oneclick
import skin_pack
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

        self.tbl = QTableWidget(0, 4)
        self.tbl.setHorizontalHeaderLabels(["方式", "原武器", "目标皮肤", "目标建模"])
        self.tbl.verticalHeader().setVisible(False)
        self.tbl.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.tbl.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.tbl.setSelectionMode(QAbstractItemView.SingleSelection)
        self.tbl.setAlternatingRowColors(True)
        self.tbl.setMinimumHeight(160)
        hh = self.tbl.horizontalHeader()
        hh.setSectionResizeMode(0, QHeaderView.Fixed)
        self.tbl.setColumnWidth(0, 90)
        for c in (1, 2, 3):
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

    def refresh(self):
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
        self._new_arrivals = new_arrival_codes(self._catalog)
        # code -> 中文名。同时注册去掉 skin_ 前缀的别名，
        # 因为 skin_pack 那边拼出来的 key 是 <weapon>_<variant>，不带 skin_ 前缀。
        self._skin_names = {}
        for s in (self._catalog.get("skins") or []):
            code = s.get("code")
            if not code:
                continue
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
                for short in skin_pack.available_skins(target_code) or []:
                    if short not in seen:
                        seen.add(short)
                        full = "%s_%s" % (target_code, short)
                        # 优先用 catalog 里的完整 code，没有才退回拼出来的形式
                        data = full
                        for cand in ("skin_" + full, full):
                            if cand in self._skin_names:
                                data = cand
                                break
                        label = self._skin_names.get(data) or self._skin_names.get(full) or short
                        skins.append((data, label))
            except Exception:
                pass
        self._skins = skins
        self._refill_skins()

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
        """把规则里存的皮肤变体名（如 ele）翻成中文名（磁暴）。"""
        if not skin:
            return "默认"
        for full in ("%s_%s" % (src, skin), "skin_%s_%s" % (src, skin), skin):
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
            mode = "换模+换肤" if (model and skin) else ("换模" if model else "换肤")
            vals = (mode, self._weapon_label(src), self._skin_label(src, skin),
                self._weapon_label(model) if model else "原建模")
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
        if sidx >= 0:
            self.cmb_skin.setCurrentIndex(sidx)

    def _add_rule(self):
        src = self.cmb_weapon.currentData() or ""
        model = self.cmb_model.currentData() or ""
        skin = self.cmb_skin.currentData() or ""
        if not src:
            self.lb_hint.setText("请先选择一把原武器")
            return
        if not model and not skin:
            self.lb_hint.setText("请至少选择一项目标建模或目标皮肤")
            return

        new_rule = {"src": src}
        if model:
            new_rule["model"] = model
        if skin:
            new_rule["skin"] = skin

        rules = [r for r in self._rules if (r.get("src") or r.get("weapon")) != src]
        rules.append(new_rule)

        def job(_w):
            cfg = backend.skin_load_rules() or {}
            cfg["enabled"] = True
            cfg["rules"] = rules
            cfg["self_only"] = self.chk_self_only.isChecked()
            cfg["killfeed_sim"] = self.chk_killfeed_sim.isChecked()
            return backend.skin_save_rules(cfg, allow_empty=False)

        def done(_res):
            self._rules = rules
            self._render_rules()
            self.lb_hint.setText("已保存规则：%s" % self._weapon_label(src))
            self.app.notify("规则已保存（共 %d 条）" % len(rules))

        self.app.run(job, on_done=done)

    def _del_rule(self):
        row = self.tbl.currentRow()
        if not (0 <= row < len(self._rules)):
            self.lb_hint.setText("请先选中要删除的规则行")
            return
        rules = [r for i, r in enumerate(self._rules) if i != row]

        def job(_w):
            cfg = backend.skin_load_rules() or {}
            cfg["rules"] = rules
            cfg["enabled"] = bool(rules)
            return backend.skin_save_rules(cfg, allow_empty=True)

        def done(_res):
            self._rules = rules
            self._render_rules()
            self.app.notify("已删除选中规则")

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
