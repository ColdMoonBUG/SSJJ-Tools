# -*- coding: utf-8 -*-
"""仪表盘与启动页：核心运行指标总览、双模式一键启动、快捷登录档案与实时操作日志。"""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QCheckBox, QComboBox, QFrame, QGridLayout,
                               QHBoxLayout, QLabel, QLineEdit, QPushButton,
                               QVBoxLayout)

import backend
import oneclick
import quick_login
from ui.widgets import Badge, Card, LogBox, ScrollPage, StatTile, dim, glyph_icon


class DashboardPage(ScrollPage):
    TITLE = "仪表盘与启动"

    def __init__(self, app):
        super().__init__(app)
        self._busy = False
        self._profile_loaded = False
        self._refreshing = False

        # ========================================================== 1. Hero 启动横幅
        hero = QFrame()
        hero.setObjectName("LaunchPanel")
        hl = QVBoxLayout(hero)
        hl.setContentsMargins(24, 20, 24, 20)
        hl.setSpacing(10)

        top_row = QHBoxLayout()
        top_row.setSpacing(10)
        cap = QLabel("工作台 · 一键启动中心")
        cap.setObjectName("LaunchCaption")
        top_row.addWidget(cap)
        top_row.addStretch(1)
        self.badge_env = Badge("环境检测中")
        self.badge_admin = Badge("权限检测中")
        top_row.addWidget(self.badge_env)
        top_row.addWidget(self.badge_admin)
        hl.addLayout(top_row)

        title = QLabel("生死狙击")
        title.setObjectName("LaunchTitle")
        hl.addWidget(title)

        self.launch_context = QLabel("通过官方启动器登录")
        self.launch_context.setObjectName("LaunchContext")
        hl.addWidget(self.launch_context)

        act = QHBoxLayout()
        act.setSpacing(10)
        self.btn_start_swap = QPushButton("带换肤启动游戏")
        self.btn_start_swap.setObjectName("Primary")
        self.btn_start_swap.setIcon(glyph_icon("\uE768", "#05262A", 14))
        self.btn_start_swap.setToolTip("自动同步当前版本代理并启动游戏，使外观替换与直播伪装生效")
        self.btn_start_swap.clicked.connect(lambda: self._launch(swap=True))

        self.btn_start_plain = QPushButton("纯净官方启动")
        self.btn_start_plain.setToolTip("暂停巡检、移除所有注入 DLL 并清理僵尸进程，以原版纯净方式启动")
        self.btn_start_plain.clicked.connect(lambda: self._launch(swap=False))

        self.btn_goto_skins = QPushButton("配置外观规则")
        self.btn_goto_skins.clicked.connect(lambda: self.app.goto("skins"))

        self.btn_restore = QPushButton("一键还原外观")
        self.btn_restore.clicked.connect(self._restore)

        for btn in (self.btn_start_swap, self.btn_start_plain, self.btn_goto_skins, self.btn_restore):
            act.addWidget(btn)
        act.addStretch(1)
        hl.addLayout(act)
        self.root.addWidget(hero)

        # ========================================================== 2. 4 个核心 KPI 指标块
        kpi_row = QHBoxLayout()
        kpi_row.setSpacing(12)
        self.tile_game = StatTile("游戏安装目录", "探测中", "\uE8B7")
        self.tile_proxy = StatTile("代理基线状态", "校验中", "\uE72E")
        self.tile_rules = StatTile("外观替换规则", "0 条", "\uE790")
        self.tile_accel = StatTile("本地 CDN 加速", "检查中", "\uE896")
        for tile in (self.tile_game, self.tile_proxy, self.tile_rules, self.tile_accel):
            kpi_row.addWidget(tile, 1)
        self.root.addLayout(kpi_row)

        # ========================================================== 3. 快捷登录 + 实时操作日志
        cols = self.responsive_columns(860)

        acc = Card(
            "快捷登录档案",
            "保存区服与 4399 账号后，启动游戏或使用密码房助手将自动复用；留空则由官方启动器登录。",
            glyph="\uE77B",
        )
        btn_refresh = QPushButton("刷新状态")
        btn_refresh.clicked.connect(self.refresh)
        acc.add_header_widget(btn_refresh)

        g = QGridLayout()
        g.setHorizontalSpacing(12)
        g.setVerticalSpacing(8)
        self.cmb_server = QComboBox()
        for sv in quick_login.SERVERS:
            sname = sv[0] if isinstance(sv, (tuple, list)) else (sv.get("name") if isinstance(sv, dict) else str(sv))
            self.cmb_server.addItem(sname, sname)
        self.ed_user = QLineEdit()
        self.ed_user.setPlaceholderText("4399 账号（可选）")
        self.ed_pwd = QLineEdit()
        self.ed_pwd.setPlaceholderText("密码（DPAPI 本机加密）")
        self.ed_pwd.setEchoMode(QLineEdit.Password)

        g.addWidget(dim("目标区服", small=True), 0, 0)
        g.addWidget(self.cmb_server, 0, 1)
        g.addWidget(dim("4399 账号", small=True), 1, 0)
        g.addWidget(self.ed_user, 1, 1)
        g.addWidget(dim("登录密码", small=True), 2, 0)
        g.addWidget(self.ed_pwd, 2, 1)
        g.setColumnStretch(1, 1)
        acc.add_layout(g)

        opt_row = QHBoxLayout()
        opt_row.setSpacing(10)
        self.chk_remember = QCheckBox("记住账号与密码（仅本机加密保存）")
        self.chk_remember.setChecked(True)
        self.btn_save_acc = QPushButton("保存配置")
        self.btn_save_acc.setObjectName("Primary")
        self.btn_save_acc.clicked.connect(self._save_profile)
        opt_row.addWidget(self.chk_remember, 1)
        opt_row.addWidget(self.btn_save_acc)
        acc.add_layout(opt_row)

        self.lb_acc_hint = dim("", small=True)
        acc.add(self.lb_acc_hint)
        cols.addWidget(acc, 5)

        log_card = Card("启动与维护日志", "展示代理同步、启动流程及快速清理的实时输出。", glyph="\uE756")
        btn_clean = QPushButton("清理旧版残留")
        btn_clean.clicked.connect(self._quick_clean)
        btn_clear_log = QPushButton("清空")
        log_card.add_header_widget(btn_clean)
        log_card.add_header_widget(btn_clear_log)
        self.log = LogBox()
        self.log.setPlaceholderText("点击上方「带换肤启动游戏」或「纯净官方启动」后，可在此查看执行记录。")
        self.log.setMinimumHeight(175)
        btn_clear_log.clicked.connect(self.log.clear_all)
        log_card.add(self.log, 1)
        cols.addWidget(log_card, 6)

        self.root.addLayout(cols)
        self.root.addStretch(1)

        self._load_profile()
        self.ed_user.textChanged.connect(self._update_launch_context)
        self.ed_pwd.textChanged.connect(self._update_launch_context)
        self.cmb_server.currentTextChanged.connect(self._update_launch_context)
        self._update_launch_context()

    def _update_launch_context(self):
        if self.ed_user.text().strip() and self.ed_pwd.text():
            self.launch_context.setText(
                "已配置快捷登录档案 · 目标区服：%s（账号：%s）"
                % (self.cmb_server.currentText(), self.ed_user.text().strip())
            )
        else:
            self.launch_context.setText("未填写账号密码 · 启动时将直接拉起官方启动器手动登录")

    def on_show(self):
        self.refresh()

    def _emit(self, text):
        self.log.append_line(str(text))

    def _set_busy(self, busy):
        self._busy = busy
        for b in (self.btn_start_swap, self.btn_start_plain, self.btn_restore):
            b.setEnabled(not busy)

    def _load_profile(self):
        if self._profile_loaded:
            return
        self._profile_loaded = True
        try:
            prof = backend.quick_login_load() or {}
            self.ed_user.setText(str(prof.get("username") or ""))
            self.ed_pwd.setText(str(prof.get("password") or ""))
            self.chk_remember.setChecked(bool(prof.get("remember", True)))
            sv = str(prof.get("server") or "")
            if sv:
                idx = self.cmb_server.findData(sv)
                if idx >= 0:
                    self.cmb_server.setCurrentIndex(idx)
        except Exception:
            pass

    def _save_profile(self):
        try:
            backend.quick_login_save(
                self.ed_user.text().strip(),
                self.ed_pwd.text(),
                self.cmb_server.currentData() or self.cmb_server.currentText(),
                remember=self.chk_remember.isChecked(),
            )
            self.lb_acc_hint.setText("已保存账号与目标区服配置")
            self.app.notify("快捷登录档案已保存")
        except Exception as exc:
            self.lb_acc_hint.setText("保存失败：%s" % exc)

    def refresh(self):
        if self._refreshing:
            return
        self._refreshing = True

        def job(_w):
            gd = backend.game_dir()
            installed = backend.game_installed()
            pstat = backend.proxy_status_table()
            env_scan = backend.environment_scan()
            rules_cfg = backend.skin_load_rules()
            accel_on = backend.accel_running(timeout=0.3)
            return {
                "game_dir": gd,
                "installed": installed,
                "proxy": pstat,
                "env": env_scan,
                "rules": len(rules_cfg.get("rules") or []),
                "accel": accel_on,
                "admin": backend.is_admin(),
            }

        def done(d):
            self._refreshing = False
            if not d:
                return
            self.badge_admin.set_state(
                "管理员权限" if d["admin"] else "普通权限（建议提权）",
                "ok" if d["admin"] else "warn",
            )
            env_clean = bool((d["env"] or {}).get("clean"))
            if env_clean:
                self.badge_env.set_state("环境干净 · 基线正常", "ok")
            else:
                n_iss = len(d["env"].get("abnormal_local", [])) + len(d["env"].get("battle_issues", []))
                self.badge_env.set_state("发现 %d 项旧版残留" % n_iss, "warn")

            self.tile_game.set("已识别" if d["installed"] else "未找到目录")
            self.tile_game.setToolTip(d["game_dir"])

            p = d["proxy"] or {}
            rows = p.get("rows") or []
            ok_cnt = sum(1 for r in rows if r.get("ok") and r.get("hid") != "-")
            if p.get("canon_ok") and rows and ok_cnt == len(rows):
                self.tile_proxy.set("%d/%d 基线一致" % (ok_cnt, len(rows)))
            elif not rows:
                self.tile_proxy.set("待进局生成")
            else:
                self.tile_proxy.set("%d/%d 待同步" % (ok_cnt, len(rows)))

            self.tile_rules.set("%d 条" % d["rules"])
            self.btn_goto_skins.setText("外观规则 (%d)" % d["rules"])
            self.tile_accel.set("运行中" if d["accel"] else "未开启")

        self.app.run(job, on_done=done, quiet=True)

    def _quick_clean(self):
        if self._busy:
            return
        self._set_busy(True)
        self._emit("=== 开始深度清理旧版残留与冲突 DLL ===")

        def job(w):
            return backend.environment_deep_clean(emit=w.log.emit, kill_others=False, resync_proxy=True)

        def done(res):
            self._set_busy(False)
            if res:
                loc = res.get("local") or {}
                bat = res.get("battle") or {}
                self._emit(
                    "清理完成：本地异常 %d 文件 / %d 目录，战斗目录 %d 项"
                    % (
                        len(loc.get("removed_files", [])),
                        len(loc.get("removed_dirs", [])),
                        len(bat.get("removed", [])),
                    )
                )
                self.app.notify("环境清理并同步基线完成")
            self.refresh()

        self.run(job, on_done=done, log=self._emit)

    def _launch(self, swap=True):
        if self._busy:
            return
        self._set_busy(True)
        user = self.ed_user.text().strip()
        pwd = self.ed_pwd.text()
        server = self.cmb_server.currentData() or self.cmb_server.currentText()
        remember = self.chk_remember.isChecked()
        self._emit("=== %s ===" % ("带换肤启动游戏" if swap else "纯净官方启动"))

        def job(w):
            if swap:
                try:
                    backend.proxy_sync_now(emit=w.log.emit)
                except Exception as exc:
                    w.log.emit("[!] 代理同步提示：%s" % exc)
            else:
                try:
                    backend.prepare_clean_launch(emit=w.log.emit)
                except Exception as exc:
                    w.log.emit("[!] 纯净启动准备失败: %r" % (exc,))
            if user and pwd:
                backend.quick_login_save(user, pwd, server, remember=remember)
                return backend.quick_login_launch(user, pwd, server, with_accel=False, emit=w.log.emit)
            ok, msg = backend.launch_game()
            w.log.emit(msg)
            return ok, msg

        def done(res):
            self._set_busy(False)
            if isinstance(res, tuple) and len(res) >= 2:
                ok, msg = res[0], res[1]
                self.app.notify(str(msg) if ok else "启动失败：" + str(msg))
            self.refresh()

        self.run(job, on_done=done, log=self._emit)

    def _restore(self):
        if self._busy:
            return
        self._set_busy(True)
        self._emit("=== 一键还原外观 ===")

        def job(w):
            return oneclick.restore(emit=w.log.emit)

        def done(res):
            self._set_busy(False)
            self._emit("还原完成" if res else "还原操作已结束")
            self.app.notify("已还原外观配置")
            self.refresh()

        self.run(job, on_done=done, log=self._emit)
