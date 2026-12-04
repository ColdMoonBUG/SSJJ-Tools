# -*- coding: utf-8 -*-
"""仪表盘与快速启动页：核心状态总览、一键启动游戏、快速登录与实时日志。"""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QCheckBox, QComboBox, QFrame, QGridLayout,
                               QHBoxLayout, QLabel, QLineEdit, QPushButton,
                               QVBoxLayout)

import backend
import oneclick
import quick_login
from ui.widgets import (Badge, Card, LogBox, ScrollPage, StatTile, dim,
                        page_header)


class DashboardPage(ScrollPage):
    TITLE = "快速启动"

    def __init__(self, app):
        super().__init__(app)
        self._busy = False
        self._profile_loaded = False

        # ---------------- Hero 横幅
        hero = QFrame()
        hero.setObjectName("Hero")
        hl = QVBoxLayout(hero)
        hl.setContentsMargins(24, 22, 24, 22)
        hl.setSpacing(10)

        top = QHBoxLayout()
        eyebrow = QLabel("SSJJ TOOLBOX  ·  v1.2.26 STABLE BASELINE")
        eyebrow.setObjectName("Eyebrow")
        top.addWidget(eyebrow)
        top.addStretch(1)
        self.badge_env = Badge("环境检查中…")
        self.badge_admin = Badge("权限检查中")
        top.addWidget(self.badge_env)
        top.addWidget(self.badge_admin)
        hl.addLayout(top)

        title = QLabel("生死狙击工具箱 v%s" % backend.app_version())
        title.setObjectName("HeroTitle")
        hl.addWidget(title)

        sub = dim("基于 v1.2.26 稳定基线重构 · 自动清理旧版残留与防多版本抢占 · 换肤规则进场生效、退出还原")
        sub.setWordWrap(True)
        hl.addWidget(sub)

        btn_row = QHBoxLayout()
        btn_row.setSpacing(10)
        self.btn_start_swap = QPushButton("应用换肤并启动游戏")
        self.btn_start_swap.setObjectName("Primary")
        self.btn_start_swap.setMinimumHeight(40)
        self.btn_start_swap.clicked.connect(lambda: self._launch(swap=True))

        self.btn_start_plain = QPushButton("仅启动官方客户端")
        self.btn_start_plain.setMinimumHeight(40)
        self.btn_start_plain.clicked.connect(lambda: self._launch(swap=False))

        self.btn_goto_skins = QPushButton("配置武器外观 →")
        self.btn_goto_skins.setMinimumHeight(40)
        self.btn_goto_skins.clicked.connect(lambda: self.app.goto("skins"))

        self.btn_restore = QPushButton("一键还原外观")
        self.btn_restore.setObjectName("Danger")
        self.btn_restore.setMinimumHeight(40)
        self.btn_restore.clicked.connect(self._restore)

        for b in (self.btn_start_swap, self.btn_start_plain, self.btn_goto_skins, self.btn_restore):
            btn_row.addWidget(b)
        btn_row.addStretch(1)
        hl.addLayout(btn_row)
        self.root.addWidget(hero)

        # ---------------- 四项核心指标卡片
        tiles = QHBoxLayout()
        tiles.setSpacing(12)
        self.tile_game = StatTile("游戏目录", "探测中", "\uE8B7")
        self.tile_proxy = StatTile("代理基线", "校验中", "\uE72E")
        self.tile_rules = StatTile("换肤规则", "0 条", "\uE790")
        self.tile_accel = StatTile("本地加速", "未开启", "\uE9D9")
        for t in (self.tile_game, self.tile_proxy, self.tile_rules, self.tile_accel):
            tiles.addWidget(t)
        self.root.addLayout(tiles)

        # ---------------- 快捷登录卡片
        acc = Card("快捷登录配置", "可选：填写 4399 账号与区服后，点「启动游戏」自动拉起并登录；留空则只打开官方启动器。",
                   glyph="\uE77B")
        g = QGridLayout()
        g.setHorizontalSpacing(12)
        g.setVerticalSpacing(10)

        self.cmb_server = QComboBox()
        for sv in quick_login.SERVERS:
            sname = sv[0] if isinstance(sv, (tuple, list)) else (sv.get("name") if isinstance(sv, dict) else str(sv))
            self.cmb_server.addItem(sname, sname)
        self.ed_user = QLineEdit()
        self.ed_user.setPlaceholderText("4399 账号（留空则直接打开官方登录器）")
        self.ed_pwd = QLineEdit()
        self.ed_pwd.setPlaceholderText("密码")
        self.ed_pwd.setEchoMode(QLineEdit.Password)

        g.addWidget(dim("目标区服"), 0, 0)
        g.addWidget(self.cmb_server, 0, 1)
        g.addWidget(dim("账号"), 0, 2)
        g.addWidget(self.ed_user, 0, 3)
        g.addWidget(dim("密码"), 1, 0)
        g.addWidget(self.ed_pwd, 1, 1, 1, 3)
        g.setColumnStretch(1, 1)
        g.setColumnStretch(3, 1)
        acc.add_layout(g)

        opt_row = QHBoxLayout()
        opt_row.setSpacing(10)
        self.chk_remember = QCheckBox("记住账号与密码（仅保存在本机）")
        self.chk_remember.setChecked(True)
        self.btn_save_acc = QPushButton("保存账号配置")
        self.btn_save_acc.clicked.connect(self._save_profile)
        self.lb_acc_hint = dim("", small=True)
        opt_row.addWidget(self.chk_remember)
        opt_row.addWidget(self.btn_save_acc)
        opt_row.addWidget(self.lb_acc_hint, 1)
        acc.add_layout(opt_row)
        self.root.addWidget(acc)

        # ---------------- 实时状态与事件日志
        log_card = Card("运行日志", "启动、代理校验与清理记录实时输出", glyph="\uE756")
        btn_clean = QPushButton("清理旧版残留")
        btn_clean.clicked.connect(self._quick_clean)
        btn_refresh = QPushButton("刷新状态")
        btn_refresh.clicked.connect(self.refresh)
        log_card.add_header_widget(btn_clean)
        log_card.add_header_widget(btn_refresh)
        self.log = LogBox()
        self.log.setMinimumHeight(150)
        self.log.setMaximumHeight(240)
        log_card.add(self.log)
        self.root.addWidget(log_card)

        self.root.addStretch(1)
        self._load_profile()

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
            self.lb_acc_hint.setText("账号配置已保存")
            self.app.notify("快捷登录配置已保存")
        except Exception as exc:
            self.lb_acc_hint.setText("保存失败：%s" % exc)

    def refresh(self):
        def job(_w):
            gd = backend.game_dir()
            installed = backend.game_installed()
            pstat = backend.proxy_status_table()
            env_scan = backend.environment_scan()
            rules_cfg = backend.skin_load_rules()
            accel_on = backend.accel_running(timeout=0.4)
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
            if not d:
                return
            self.badge_admin.set_state("管理员权限" if d["admin"] else "普通权限",
                                       "ok" if d["admin"] else "warn")
            env_clean = bool((d["env"] or {}).get("clean"))
            if env_clean:
                self.badge_env.set_state("环境干净 · 基线正常", "ok")
            else:
                n_iss = len(d["env"].get("abnormal_local", [])) + len(d["env"].get("battle_issues", []))
                self.badge_env.set_state("发现 %d 项旧版残留" % n_iss, "warn")

            self.tile_game.set_value("已识别" if d["installed"] else "未找到")
            self.tile_game.setToolTip(d["game_dir"])

            p = d["proxy"] or {}
            rows = p.get("rows") or []
            ok_cnt = sum(1 for r in rows if r.get("ok") and r.get("hid") != "-")
            if p.get("canon_ok") and rows and ok_cnt == len(rows):
                self.tile_proxy.set_value("%d/%d 一致" % (ok_cnt, len(rows)))
            elif not rows:
                self.tile_proxy.set_value("待进局生成")
            else:
                self.tile_proxy.set_value("%d/%d 待同步" % (ok_cnt, len(rows)))

            self.tile_rules.set_value("%d 条" % d["rules"])
            self.tile_accel.set_value("运行中" if d["accel"] else "未开启")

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
                self._emit("清理完成：本地异常 %d 文件 / %d 目录，战斗目录 %d 项"
                           % (len(loc.get("removed_files", [])),
                              len(loc.get("removed_dirs", [])),
                              len(bat.get("removed", []))))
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
        self._emit("=== %s ===" % ("应用换肤并启动游戏" if swap else "仅启动官方客户端"))

        def job(w):
            if swap:
                try:
                    backend.proxy_sync_now(emit=w.log.emit)
                except Exception as exc:
                    w.log.emit("[!] 代理同步提示：%s" % exc)
            else:
                # 「仅启动官方客户端」= 纯净启动：暂停巡检 → 移除注入 DLL → 清僵尸进程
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
