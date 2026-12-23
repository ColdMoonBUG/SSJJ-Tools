# -*- coding: utf-8 -*-
"""加速与资源统一页：通过选项卡整合「本地加速服务」与「大厅/战斗资源库」，消除重复目录配置。"""
from __future__ import annotations

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import (QCheckBox, QGridLayout, QHBoxLayout, QLabel,
                               QPushButton, QTabWidget, QVBoxLayout, QWidget)

import backend
from ui.pages.resources import ResourcesPage
from ui.widgets import Badge, Card, LogBox, ScrollPage, StatTile, dim, page_header


class AccelPage(ScrollPage):
    TITLE = "加速与资源"

    def __init__(self, app):
        super().__init__(app)
        self._busy = False
        self._refreshing = False
        self._last_log = None

        self.badge = Badge("检查中")
        self.root.addWidget(page_header(
            "加速与资源",
            "本地加速服务默认关闭；需要加快大厅加载或离线预载战斗资源时可按需开启。",
            extra=self.badge,
        ))

        self.tabs = QTabWidget()
        self.tabs.setObjectName("EnterpriseTabs")
        self.tabs.currentChanged.connect(self._on_tab_changed)

        # ========================================================== Tab 1: 本地加速服务
        tab_accel = QWidget()
        al = QVBoxLayout(tab_accel)
        al.setContentsMargins(0, 6, 0, 0)
        al.setSpacing(14)

        tiles = QHBoxLayout()
        tiles.setSpacing(12)
        self.tile_hit = StatTile("本地命中", "0", "\uE7FC")
        self.tile_rate = StatTile("命中率", "--", "\uE9D9")
        self.tile_miss = StatTile("回源请求", "0", "\uE774")
        self.tile_https = StatTile("HTTPS 处理", "0", "\uE8A7")
        for t in (self.tile_hit, self.tile_rate, self.tile_miss, self.tile_https):
            tiles.addWidget(t, 1)
        al.addLayout(tiles)

        info = Card("统一开关与状态", "一键托管本地加速服务、hosts 映射与可选 HTTPS 根证书；关闭后自动还原。")
        g = QGridLayout()
        g.setHorizontalSpacing(20)
        g.setVerticalSpacing(9)
        self.lb_hosts = QLabel("--")
        self.lb_ca = QLabel("--")
        self.lb_up = QLabel("--")
        self.lb_lib = QLabel("--")
        self.lb_save = QLabel("--")
        self.lb_bytes = QLabel("--")
        rows = (
            ("hosts 映射", self.lb_hosts),
            ("HTTPS 证书", self.lb_ca),
            ("回源节点", self.lb_up),
            ("本地资源库", self.lb_lib),
            ("运行期新存", self.lb_save),
            ("累计流量", self.lb_bytes),
        )
        for i, (k, v) in enumerate(rows):
            lab = dim(k)
            g.addWidget(lab, i // 2, (i % 2) * 2)
            g.addWidget(v, i // 2, (i % 2) * 2 + 1)
        g.setColumnStretch(1, 1)
        g.setColumnStretch(3, 1)
        info.add_layout(g)

        opt_row = QHBoxLayout()
        opt_row.setSpacing(10)
        self.chk_https = QCheckBox("同时加速 HTTPS 资源（开启时自动安装本地根证书，不需要可保持不勾选）")
        self.chk_https.setChecked(False)
        opt_row.addWidget(self.chk_https, 1)
        info.add_layout(opt_row)

        btns = QHBoxLayout()
        btns.setSpacing(8)
        self.btn_start = QPushButton("一键开启本地加速")
        self.btn_start.setObjectName("Primary")
        self.btn_stop = QPushButton("一键关闭并还原")
        self.btn_stop.setObjectName("Danger")
        self.btn_del_ca = QPushButton("卸载根证书")
        self.btn_refresh = QPushButton("刷新状态")
        self.btn_resources = QPushButton("管理资源预载库 →")
        for b in (self.btn_start, self.btn_stop, self.btn_del_ca, self.btn_refresh):
            btns.addWidget(b)
        btns.addStretch(1)
        btns.addWidget(self.btn_resources)
        self.btn_start.clicked.connect(self._start)
        self.btn_stop.clicked.connect(self._stop)
        self.btn_del_ca.clicked.connect(self._uninstall_ca)
        self.btn_refresh.clicked.connect(self.refresh)
        self.btn_resources.clicked.connect(self.show_resources_tab)
        info.add_layout(btns)
        al.addWidget(info)

        log_card = Card("本地加速运行日志")
        self.chk_auto = QCheckBox("自动刷新")
        self.chk_auto.setChecked(True)
        log_card.add_header_widget(self.chk_auto)
        open_btn = QPushButton("打开日志文件")
        open_btn.clicked.connect(lambda: backend.open_path(backend.C.LOG))
        log_card.add_header_widget(open_btn)
        self.log_view = LogBox()
        self.log_view.setMinimumHeight(180)
        log_card.add(self.log_view, 1)
        al.addWidget(log_card, 1)

        # ========================================================== Tab 2: 资源库与预载
        self.resources_page = ResourcesPage(app, embedded=True)
        self.tabs.addTab(tab_accel, "本地加速服务")
        self.tabs.addTab(self.resources_page, "大厅与战斗资源库")
        self.root.addWidget(self.tabs, 1)

        self.timer = QTimer(self)
        self.timer.setInterval(2000)
        self.timer.timeout.connect(self._tick)

    def show_resources_tab(self):
        self.tabs.setCurrentIndex(1)
        self.resources_page.refresh()

    def _on_tab_changed(self, index: int):
        if index == 1:
            self.resources_page.refresh()
        else:
            self.refresh()

    def on_show(self):
        self.timer.start()
        if self.tabs.currentIndex() == 1:
            self.resources_page.refresh()
        else:
            self.refresh()
            self._load_log()

    def on_hide(self):
        self.timer.stop()

    def _tick(self):
        if self.chk_auto.isChecked() and self.isVisible() and self.tabs.currentIndex() == 0:
            self.refresh()
            self._load_log()

    def _load_log(self):
        def job(_w):
            return backend.log_tail(200)

        def done(text):
            if text is not None and text != self._last_log:
                self._last_log = text
                self.log_view.set_text(text)

        self.run(job, on_done=done, quiet=True)

    def refresh(self):
        if self._refreshing:
            return
        self._refreshing = True

        def job(_w):
            running = backend.accel_running(timeout=0.3)
            stats = backend.accel_stats(running=running) if running else None
            _rows, n, b = backend.cache_stats(ttl=30)
            return {
                "running": running,
                "stats": stats or {},
                "n": n,
                "b": b,
                "up": backend.upstream_info(),
                "hosts": backend.hosts_marked(),
                "ca": backend.accel_ca_status(),
            }

        self.run(job, on_done=self._apply, quiet=True)

    def _apply(self, d):
        self._refreshing = False
        if not d:
            return
        running = d["running"]
        ca = d.get("ca") or {}
        ca_ok = bool(ca.get("ca_installed"))
        mitm_on = bool(ca.get("mitm_enabled"))
        self.badge.set_state(
            ("运行中（含 HTTPS）" if mitm_on else "运行中") if running else "已关闭",
            "ok" if running else "",
        )
        self.lb_hosts.setText("127.0.0.1 cdn.4399ssjj.com" if d["hosts"] else "未写入（官方直连）")
        self.lb_ca.setText("已安装（HTTPS 加速%s）" % ("开" if mitm_on else "关") if ca_ok else "未安装")
        up = d.get("up") or {}
        ip = up.get("ip") or "自动解析"
        rate = up.get("rate")
        self.lb_up.setText("%s%s" % (ip, (" · %.0f KB/s" % (rate / 1024)) if rate else ""))
        self.lb_lib.setText("%s / %d 个文件" % (backend.human(d["b"]), d["n"]))

        s = d.get("stats") or {}
        hit, miss = s.get("hit", 0), s.get("miss", 0)
        self.tile_hit.set(str(hit))
        self.tile_miss.set(str(miss))
        self.tile_rate.set(("%.1f%%" % (100.0 * hit / (hit + miss))) if hit + miss else "--")
        self.tile_https.set(str(s.get("https", 0) + s.get("https_mitm", 0)))
        self.lb_save.setText("%d 个 · %.1f MB" % (s.get("save", 0), s.get("saved_mb", 0.0)))
        self.lb_bytes.setText("%.1f MB" % (s.get("bytes", 0) / 1048576.0))

        self.btn_start.setEnabled(not self._busy)
        self.btn_stop.setEnabled(not self._busy and (running or bool(d.get("hosts")) or mitm_on))
        self.btn_del_ca.setEnabled(not self._busy and ca_ok)

    def _busy_op(self, fn, name):
        if self._busy:
            return
        self._busy = True
        for b in (self.btn_start, self.btn_stop, self.btn_del_ca):
            b.setEnabled(False)

        def job(_w):
            return fn()

        def done(res):
            self._busy = False
            if res:
                self.log_view.line("[*] " + str(res[1]))
                if hasattr(self.app, "notify"):
                    self.app.notify(str(res[1]))
            self.refresh()
            self._load_log()

        self.run(job, on_done=done)
        self.log_view.line("… %s" % name)

    def _start(self):
        with_https = self.chk_https.isChecked()
        self._busy_op(
            lambda: backend.accel_unified_enable(with_https=with_https),
            "一键开启本地加速" + ("（含 HTTPS 证书）" if with_https else ""),
        )

    def _stop(self):
        self._busy_op(backend.accel_unified_disable, "一键关闭并还原")

    def _uninstall_ca(self):
        self._busy_op(backend.accel_uninstall_ca, "卸载根证书")
