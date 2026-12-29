# -*- coding: utf-8 -*-
"""系统维护与设置页：旧版残留清理、代理基线校验表、游戏目录识别、软件更新与诊断导出。"""
from __future__ import annotations

import threading

from PySide6.QtCore import Qt, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (QAbstractItemView, QApplication, QDialog,
                               QFileDialog, QHBoxLayout, QHeaderView, QLabel,
                               QLineEdit, QProgressBar, QPushButton, QTableWidget,
                               QTableWidgetItem, QTabWidget, QVBoxLayout, QWidget)

import backend
from lanzou_update import FOLDER_PASSWORD, FOLDER_URL
from ui.diagnostic_export import choose_diagnostic_path
from ui.widgets import Badge, Card, ScrollPage, dim, page_header


class LanzouFolderDialog(QDialog):
    """自动用提取码解锁蓝奏云文件夹后，列出全部版本供用户自选下载。"""

    def __init__(self, files, parent=None):
        super().__init__(parent)
        self._files = list(files or [])
        self.setWindowTitle("蓝奏云更新目录（已自动解锁）")
        self.resize(640, 400)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(18, 16, 18, 16)
        lay.setSpacing(10)
        tip = dim("已自动使用密码 %s 解锁 %s，点击对应版本即可直接免密打开下载："
                  % (FOLDER_PASSWORD, FOLDER_URL))
        tip.setWordWrap(True)
        lay.addWidget(tip)

        self.table = QTableWidget(len(self._files), 4)
        self.table.setHorizontalHeaderLabels(["文件名", "大小", "上传时间", "操作"])
        self.table.verticalHeader().setVisible(False)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        hdr = self.table.horizontalHeader()
        hdr.setSectionResizeMode(0, QHeaderView.Stretch)
        hdr.setSectionResizeMode(1, QHeaderView.ResizeToContents)
        hdr.setSectionResizeMode(2, QHeaderView.ResizeToContents)
        hdr.setSectionResizeMode(3, QHeaderView.Fixed)
        self.table.setColumnWidth(3, 112)

        for row, entry in enumerate(self._files):
            self.table.setItem(row, 0, QTableWidgetItem(str(entry.get("name") or "")))
            self.table.setItem(row, 1, QTableWidgetItem(str(entry.get("size") or "")))
            self.table.setItem(row, 2, QTableWidgetItem(str(entry.get("time") or "")))
            btn = QPushButton("打开下载")
            btn.setObjectName("Primary")
            btn.setStyleSheet("padding: 4px 12px; min-height: 24px;")
            url = str(entry.get("url") or "")
            btn.clicked.connect(lambda _=False, u=url: self._open_file(u))
            self.table.setCellWidget(row, 3, btn)
            self.table.setRowHeight(row, 44)

        self.table.cellDoubleClicked.connect(self._on_double_click)
        lay.addWidget(self.table, 1)

        foot = QHBoxLayout()
        foot.setSpacing(8)
        btn_web = QPushButton("浏览器打开原目录（复制密码 %s）" % FOLDER_PASSWORD)
        btn_web.clicked.connect(self._open_raw_folder)
        btn_close = QPushButton("关闭")
        btn_close.clicked.connect(self.accept)
        foot.addWidget(btn_web)
        foot.addStretch(1)
        foot.addWidget(btn_close)
        lay.addLayout(foot)

    def _open_file(self, url):
        if url:
            QDesktopServices.openUrl(QUrl(url))

    def _on_double_click(self, row, _col):
        if 0 <= row < len(self._files):
            self._open_file(str(self._files[row].get("url") or ""))

    def _open_raw_folder(self):
        cb = QApplication.clipboard()
        if cb:
            cb.setText(FOLDER_PASSWORD)
        QDesktopServices.openUrl(QUrl(FOLDER_URL))


class HotUpdateDialog(QDialog):
    """GitHub 国内加速镜像热更新对话框：并发测速 + 断点续传 + 进度/速度/ETA + 校验后自动重启替换。"""

    _status_sig = Signal(dict)
    _done_sig = Signal(bool, str, str, str)

    def __init__(self, info, parent=None):
        super().__init__(parent)
        self._info = dict(info or {})
        self._cancel = threading.Event()
        self._finished = False
        self._script_path = ""
        ver = self._info.get("latest") or self._info.get("tag") or "最新版"
        src = str(self._info.get("source") or "")
        src_title = "蓝奏云高速直链" if src == "lanzou" else "GitHub 国内加速"
        self.setWindowTitle("热更新至 v%s（%s）" % (ver, src_title))
        self.setModal(True)
        self.resize(500, 210)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(20, 18, 20, 16)
        lay.setSpacing(12)

        self.lb_title = QLabel("正在准备下载 v%s…" % ver)
        self.lb_title.setStyleSheet("font-size: 14px; font-weight: 600;")
        lay.addWidget(self.lb_title)

        self.bar = QProgressBar()
        self.bar.setRange(0, 100)
        self.bar.setValue(0)
        self.bar.setTextVisible(True)
        self.bar.setMinimumHeight(20)
        lay.addWidget(self.bar)

        hint = (
            "正在实时解析蓝奏云直链并准备断点续传下载…"
            if src == "lanzou"
            else "正在并发测速中国大陆专属加速线路（gh-proxy.org / gh.catmak.name / hk.gh-proxy.org / gh-proxy.com）…"
        )
        self.lb_detail = dim(hint, small=True)
        self.lb_detail.setWordWrap(True)
        lay.addWidget(self.lb_detail)

        self.lb_mirrors = dim("", small=True)
        self.lb_mirrors.setWordWrap(True)
        lay.addWidget(self.lb_mirrors)

        btns = QHBoxLayout()
        btns.addStretch(1)
        self.btn_cancel = QPushButton("取消")
        self.btn_cancel.clicked.connect(self._on_cancel)
        btns.addWidget(self.btn_cancel)
        lay.addLayout(btns)

        self._status_sig.connect(self._on_status)
        self._done_sig.connect(self._on_done)
        threading.Thread(target=self._run_download, name="ssjj-hot-update", daemon=True).start()

    def _run_download(self):
        info = self._info
        url = str(info.get("download_url") or info.get("asset_url") or info.get("file_share_url") or "")
        name = str(info.get("asset_name") or "生死狙击工具箱.exe")
        size = int(info.get("asset_size") or 0)
        sha = str(info.get("asset_sha256") or "")
        src = str(info.get("source") or "")
        try:
            ok, msg, saved, script = backend.download_update(
                url, name,
                expected_size=size,
                expected_sha256=sha,
                cancel_event=self._cancel,
                status_cb=lambda payload: self._status_sig.emit(dict(payload)),
                source=src,
            )
            self._done_sig.emit(bool(ok), str(msg), str(saved), str(script))
        except Exception as exc:
            self._done_sig.emit(False, "热更新异常：%s" % exc, "", "")

    def _on_status(self, s):
        stage = s.get("stage") or "downloading"
        mirror = s.get("mirror") or ""
        pct = int(s.get("pct") or 0)
        got = float(s.get("got") or 0) / 1048576.0
        total = float(s.get("total") or 0) / 1048576.0
        speed = float(s.get("speed") or 0) / 1048576.0
        eta = float(s.get("eta") if s.get("eta") is not None else -1)
        if stage == "probing":
            if "蓝奏云" in mirror:
                self.lb_title.setText("正在解析蓝奏云高速直链…")
            else:
                self.lb_title.setText("正在并发测速中国大陆专属加速线路…")
            self.bar.setRange(0, 0)
            return
        if stage == "probed":
            stats = s.get("probe_stats") or []
            lines = []
            for idx, st in enumerate(stats):
                if st.get("ok"):
                    kb = float(st.get("speed_bps") or 0.0) / 1024.0
                    spd = ("%.2f MB/s" % (kb / 1024.0)) if kb >= 1024.0 else ("%.0f KB/s" % kb)
                    tag = " ← 已选最快" if idx == 0 else ""
                    lines.append("✓ %s：%dms · %s%s" % (st.get("name"), int(st.get("latency_ms") or 0), spd, tag))
                else:
                    lines.append("× %s：不可达" % st.get("name"))
            if lines:
                self.lb_mirrors.setText("\n".join(lines))
            self.lb_title.setText("测速完成，正在选用最快线路：%s" % (mirror or "国内加速"))
            return
        self.bar.setRange(0, 100)
        self.bar.setValue(pct)
        if stage == "verifying":
            self.lb_title.setText("下载完成，正在校验文件完整性…")
            self.lb_detail.setText("线路：%s · 已接收 %.1f MB" % (mirror, got))
        elif stage == "done":
            self.bar.setValue(100)
            self.lb_title.setText("热更新包校验通过！")
        else:
            eta_txt = ("剩余约 %d 秒" % int(eta)) if eta >= 0 else "计算中…"
            total_txt = ("%.1f MB" % total) if total > 0 else "未知大小"
            self.lb_title.setText("正在通过 %s 下载更新…" % (mirror or "镜像"))
            self.lb_detail.setText("%.1f / %s　·　%.2f MB/s　·　%s" % (got, total_txt, speed, eta_txt))

    def _on_done(self, ok, msg, saved, script):
        self._finished = True
        self._script_path = script
        if ok:
            self.bar.setRange(0, 100)
            self.bar.setValue(100)
            self.lb_title.setText("下载完成，即将重启完成热更新")
            self.lb_detail.setText(msg)
            self.btn_cancel.setText("完成")
            if script:
                backend.launch_update_script(script)
                self.accept()
                QApplication.instance().quit()
                return
            self.accept()
        else:
            self.bar.setRange(0, 100)
            self.lb_title.setText("热更新未完成")
            self.lb_detail.setText(msg)
            self.btn_cancel.setText("关闭")

    def _on_cancel(self):
        if not self._finished:
            self._cancel.set()
            self.btn_cancel.setEnabled(False)
            self.lb_title.setText("正在取消下载…")
        else:
            self.reject()


class SettingsPage(ScrollPage):
    TITLE = "系统维护"

    def __init__(self, app):
        super().__init__(app)
        self._busy = False
        self._refreshing = False
        self._drv_refreshing = False
        self._latest_info = None

        self.root.addWidget(page_header(
            "系统维护与设置",
            "环境残留自检、游戏目录管理、代理基线收敛、进程与内核驱动控制及脱敏诊断导出。"))

        self.tabs = QTabWidget()
        self.tabs.setObjectName("EnterpriseTabs")
        tab_env = QWidget()
        env_lay = QVBoxLayout(tab_env)
        env_lay.setContentsMargins(0, 6, 0, 0)
        env_lay.setSpacing(14)

        tab_sys = QWidget()
        sys_lay = QVBoxLayout(tab_sys)
        sys_lay.setContentsMargins(0, 6, 0, 0)
        sys_lay.setSpacing(14)

        # ---------------- 1. 环境自检与一键深度清理
        clean_card = Card("旧版残留清理与环境自检",
                          "清除历史版本遗留的异常开关、实验驱动、冲突 version.dll 与非基线代理，防止多版本互相覆盖。",
                          glyph="\uE74D")
        self.badge_clean = Badge("扫描中…")
        clean_card.add_header_widget(self.badge_clean)

        self.lb_clean_detail = dim("正在扫描本机环境…", small=True)
        self.lb_clean_detail.setWordWrap(True)
        clean_card.add(self.lb_clean_detail)

        rc = QHBoxLayout()
        rc.setSpacing(8)
        self.btn_scan = QPushButton("重新扫描")
        self.btn_scan.clicked.connect(self.refresh)
        self.btn_deep_clean = QPushButton("一键深度清理并修复基线")
        self.btn_deep_clean.setObjectName("Primary")
        self.btn_deep_clean.clicked.connect(self._deep_clean)
        rc.addWidget(self.btn_scan)
        rc.addWidget(self.btn_deep_clean)
        rc.addStretch(1)
        clean_card.add_layout(rc)
        env_lay.addWidget(clean_card)

        # ---------------- 2. 游戏安装目录自动识别
        gcard = Card("游戏安装目录",
                     "自动识别注册表、快捷方式与常见盘符中的 SSJJ-4399 目录；如安装位置特殊可手动指定。",
                     glyph="\uE8B7")
        self.badge_game = Badge("检查中")
        gcard.add_header_widget(self.badge_game)

        rg = QHBoxLayout()
        rg.setSpacing(8)
        self.ed_game_dir = QLineEdit(backend.game_dir())
        self.ed_game_dir.setReadOnly(True)
        self.btn_detect_game = QPushButton("重新自动识别")
        self.btn_detect_game.clicked.connect(self._redetect_game_dir)
        self.btn_browse_game = QPushButton("手动选择目录…")
        self.btn_browse_game.clicked.connect(self._browse_game_dir)
        rg.addWidget(self.ed_game_dir, 1)
        rg.addWidget(self.btn_detect_game)
        rg.addWidget(self.btn_browse_game)
        gcard.add_layout(rg)
        env_lay.addWidget(gcard)

        # ---------------- 3. 代理状态表（随包动态清单）
        pcard = Card("代理一致性管理（随包动态清单）",
                     "确保所有 battle\\*_64 目录仅存在与当前版本一致的 hid.dll，绝不残留双代理或旧版本。",
                     glyph="\uE72E")
        self.badge_proxy = Badge("校验中")
        pcard.add_header_widget(self.badge_proxy)

        self.tbl_proxy = QTableWidget(0, 4)
        self.tbl_proxy.setHorizontalHeaderLabels(["战斗目录", "hid.dll 摘要", "旧版冲突", "状态"])
        self.tbl_proxy.verticalHeader().setVisible(False)
        self.tbl_proxy.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.tbl_proxy.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.tbl_proxy.setMinimumHeight(110)
        ph = self.tbl_proxy.horizontalHeader()
        ph.setSectionResizeMode(0, QHeaderView.Stretch)
        ph.setSectionResizeMode(1, QHeaderView.ResizeToContents)
        ph.setSectionResizeMode(2, QHeaderView.ResizeToContents)
        ph.setSectionResizeMode(3, QHeaderView.ResizeToContents)
        pcard.add(self.tbl_proxy)

        rp = QHBoxLayout()
        rp.setSpacing(8)
        self.btn_proxy_sync = QPushButton("同步全部区服到当前版本")
        self.btn_proxy_sync.setObjectName("Primary")
        self.btn_proxy_sync.clicked.connect(self._proxy_sync)
        self.btn_proxy_clean = QPushButton("移除全部注入 DLL")
        self.btn_proxy_clean.setObjectName("Danger")
        self.btn_proxy_clean.clicked.connect(self._proxy_clean)
        rp.addWidget(self.btn_proxy_sync)
        rp.addWidget(self.btn_proxy_clean)
        rp.addStretch(1)
        pcard.add_layout(rp)
        env_lay.addWidget(pcard)
        env_lay.addStretch(1)

        # ---------------- 4. 战斗进程（僵尸/卡死检测与一键清理）
        zcard = Card("战斗进程", "战斗端异常退出会留下僵尸进程，导致大厅一直卡在加载界面",
                     glyph="\uE7B8")
        self.lb_proc = dim("读取中…", small=True)
        self.lb_proc.setWordWrap(True)
        self.lb_proc.setTextInteractionFlags(Qt.TextSelectableByMouse)
        zcard.add(self.lb_proc)
        rz = QHBoxLayout()
        rz.setSpacing(8)
        self.btn_proc_refresh = QPushButton("刷新")
        self.btn_proc_refresh.clicked.connect(self._proc_refresh)
        self.btn_proc_kill = QPushButton("清理僵尸进程")
        self.btn_proc_kill.setObjectName("Primary")
        self.btn_proc_kill.clicked.connect(self._proc_kill)
        rz.addWidget(self.btn_proc_refresh)
        rz.addWidget(self.btn_proc_kill)
        rz.addStretch(1)
        zcard.add_layout(rz)
        sys_lay.addWidget(zcard)

        # ---------------- 3.5 内核保护驱动（默认开启）
        dcard = Card("内核保护驱动", "挡住反作弊对战斗进程的读取，注入才不会被扫描到。默认开启",
                     glyph="\uE950")
        self.badge_drv = Badge("检查中")
        dcard.add_header_widget(self.badge_drv)
        self.lb_drv = dim("读取中…", small=True)
        self.lb_drv.setWordWrap(True)
        self.lb_drv.setTextInteractionFlags(Qt.TextSelectableByMouse)
        dcard.add(self.lb_drv)
        rd = QHBoxLayout()
        rd.setSpacing(8)
        self.btn_drv_load = QPushButton("加载驱动")
        self.btn_drv_load.setObjectName("Primary")
        self.btn_drv_load.clicked.connect(self._driver_load)
        self.btn_drv_unload = QPushButton("卸载驱动")
        self.btn_drv_unload.clicked.connect(self._driver_unload)
        self.btn_drv_refresh = QPushButton("刷新")
        self.btn_drv_refresh.clicked.connect(self._driver_refresh)
        rd.addWidget(self.btn_drv_load)
        rd.addWidget(self.btn_drv_unload)
        rd.addWidget(self.btn_drv_refresh)
        rd.addStretch(1)
        dcard.add_layout(rd)
        sys_lay.addWidget(dcard)

        # ---------------- 4. 软件更新 & 诊断导出 & 常用目录
        ucard = Card("软件更新与诊断", "默认走蓝奏云会员高速直链一键热更新（断点续传 + 自动重启替换），GitHub 自动兜底", glyph="\uE895")
        self.badge_upd = Badge("当前 v%s" % backend.app_version())
        ucard.add_header_widget(self.badge_upd)

        ru = QHBoxLayout()
        ru.setSpacing(8)
        self.btn_check_upd = QPushButton("检查更新")
        self.btn_check_upd.clicked.connect(self._check_update)
        self.btn_hot_upd = QPushButton("立即热更新")
        self.btn_hot_upd.setObjectName("Primary")
        self.btn_hot_upd.setEnabled(False)
        self.btn_hot_upd.clicked.connect(self._hot_update)
        self.btn_probe_mirrors = QPushButton("国内线路测速")
        self.btn_probe_mirrors.clicked.connect(self._probe_mirrors)
        self.btn_open_upd = QPushButton("蓝奏云目录")
        self.btn_open_upd.clicked.connect(self._open_update)
        self.btn_export = QPushButton("导出脱敏诊断日志")
        self.btn_export.clicked.connect(self._export_diagnostics)
        ru.addWidget(self.btn_check_upd)
        ru.addWidget(self.btn_hot_upd)
        ru.addWidget(self.btn_probe_mirrors)
        ru.addWidget(self.btn_open_upd)
        ru.addWidget(self.btn_export)
        ru.addStretch(1)
        ucard.add_layout(ru)

        _pwd_tip = (" · 提取码：%s" % FOLDER_PASSWORD) if FOLDER_PASSWORD else ""
        self.lb_upd_msg = dim("默认走蓝奏云会员直链热更新（自动解析直链 + 断点续传），失败时自动兜底 GitHub%s" % _pwd_tip, small=True)
        self.lb_upd_msg.setWordWrap(True)
        ucard.add(self.lb_upd_msg)

        rd = QHBoxLayout()
        rd.setSpacing(8)
        for label, getter in (
            ("打开游戏目录", backend.game_dir),
            ("打开大厅缓存", backend.lobby_cache_dir),
            ("打开战斗缓存", backend.battle_preload_dir),
            ("打开运行日志", lambda: backend.C.LOG),
        ):
            b = QPushButton(label)
            b.clicked.connect(lambda _=False, g=getter: backend.open_path(g()))
            rd.addWidget(b)
        rd.addStretch(1)
        ucard.add_layout(rd)
        sys_lay.addWidget(ucard)
        sys_lay.addStretch(1)

        self.tabs.addTab(tab_env, "环境体检与代理基线")
        self.tabs.addTab(tab_sys, "进程、驱动与软件更新")
        self.root.addWidget(self.tabs, 1)

        feedback = dim("反馈 QQ 群  193808764", small=True)
        feedback.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.root.addWidget(feedback)
        self.root.addStretch(1)

    def on_show(self):
        self.refresh()
        # 驱动状态刷新要等 MainWindow 的 _workers 就绪，所以放在 on_show 而不是 __init__
        try:
            self._driver_refresh()
        except Exception:
            pass

    def refresh(self):
        if self._refreshing:
            return
        self._refreshing = True

        def job(_w):
            return {
                "env": backend.environment_scan(),
                "proxy": backend.proxy_status_table(),
                "game_dir": backend.game_dir(),
                "installed": backend.game_installed(),
            }

        def done(d):
            self._refreshing = False
            if not d:
                return
            self.ed_game_dir.setText(d["game_dir"])
            self.badge_game.set_state("已识别" if d["installed"] else "未找到客户端",
                                      "ok" if d["installed"] else "bad")

            env = d["env"] or {}
            abn = env.get("abnormal_local") or []
            bis = env.get("battle_issues") or []
            if env.get("clean"):
                self.badge_clean.set_state("环境干净", "ok")
                self.lb_clean_detail.setText("未发现旧版异常开关、实验驱动或冲突 DLL 残留。")
            else:
                self.badge_clean.set_state("发现 %d 项残留" % (len(abn) + len(bis)), "warn")
                parts = []
                if abn:
                    parts.append("本地异常项：%s" % ", ".join(abn))
                if bis:
                    parts.append("战斗目录冲突：%s" % ", ".join(bis))
                self.lb_clean_detail.setText("  |  ".join(parts))

            p = d["proxy"] or {}
            ok = bool(p.get("canon_ok")) and bool(p.get("payload_ok"))
            self.badge_proxy.set_state("内置基线完整" if ok else "基线校验异常",
                                       "ok" if ok else "bad")
            rows = p.get("rows") or []
            self.tbl_proxy.setRowCount(len(rows))
            for i, r in enumerate(rows):
                conflict = []
                if r.get("version") and r.get("version") != "-":
                    conflict.append("version.dll")
                if r.get("leftover"):
                    conflict.append(".dat残留")
                st_txt = "基线一致" if (r.get("ok") and r.get("hid") != "-") else ("未部署" if r.get("hid") == "-" else "需修复")
                vals = (r.get("dir", ""), r.get("hid", "-"), ", ".join(conflict) or "无", st_txt)
                for col, val in enumerate(vals):
                    self.tbl_proxy.setItem(i, col, QTableWidgetItem(str(val)))
                self.tbl_proxy.setRowHeight(i, 32)

        self.app.run(job, on_done=done, quiet=True)

    def _deep_clean(self):
        def job(_w):
            return backend.environment_deep_clean(kill_others=False, resync_proxy=True)

        def done(_res):
            self.app.notify("已完成旧版残留清理并同步基线")
            self.refresh()

        self.app.run(job, on_done=done)

    def _redetect_game_dir(self):
        def job(_w):
            return backend.refresh_game_dir()

        def done(gd):
            self.app.notify("已重新识别游戏目录：%s" % gd)
            self.refresh()

        self.app.run(job, on_done=done)

    def _browse_game_dir(self):
        d = QFileDialog.getExistingDirectory(self, "选择 4399 生死狙击安装根目录", backend.game_dir())
        if not d:
            return
        try:
            gd = backend.set_game_dir(d)
            self.app.notify("游戏目录已更新：%s" % gd)
            self.refresh()
        except Exception as exc:
            self.app.notify("目录无效：%s" % exc)

    def _proxy_sync(self):
        self.app.run(lambda _w: backend.proxy_sync_now(),
                     on_done=lambda _r: (self.app.notify("已同步全部区服至当前版本代理"), self.refresh()))

    def _proxy_clean(self):
        self.app.run(lambda _w: backend.proxy_remove_all(),
                     on_done=lambda _r: (self.app.notify("已移除全部战斗目录注入 DLL"), self.refresh()))

    def _proc_refresh(self):
        """后台读取战斗进程状态，避免同步跑 PowerShell 卡住界面。"""
        self.lb_proc.setText("读取中…")

        def job(_w):
            return {"procs": backend.battle_processes(), "stale": backend.stale_battles()}

        def done(r):
            if not isinstance(r, dict):
                self.lb_proc.setText("读取失败")
                return
            procs, stale = r.get("procs") or [], r.get("stale") or []
            if not procs:
                self.lb_proc.setText("战斗端：未运行")
                return
            stale_ids = {p["pid"] for p in stale}
            lines = []
            for p in procs:
                alive = p.get("alive_s", -1)
                desc = ("存活 %ds · 线程 %d" % (alive, p.get("threads", -1))) if alive >= 0 \
                    else ("线程 %d（僵尸残留）" % p.get("threads", -1))
                if not p.get("responding"):
                    desc += " · 无响应"
                flag = "⚠️" if p["pid"] in stale_ids else "✅"
                lines.append("%s pid=%d  %s" % (flag, p["pid"], desc))
            head = "共 %d 个战斗进程，其中 %d 个僵尸/卡死" % (len(procs), len(stale))
            self.lb_proc.setText(head + "\n" + "\n".join(lines))

        self.app.run(job, on_done=done)

    def _proc_kill(self):
        def job(w):
            return backend.kill_stale_battles(emit=w.log.emit if hasattr(w, "log") else None)

        def done(killed):
            n = len(killed) if isinstance(killed, list) else 0
            self.app.notify("已结束 %d 个僵尸进程" % n if n else "没有需要清理的僵尸进程")
            self._proc_refresh()

        self.app.run(job, on_done=done)

    def _driver_refresh(self):
        if self._drv_refreshing:
            return
        self._drv_refreshing = True

        def job(_w):
            try:
                import risk.driver as drv
                st = drv.status()
            except Exception as exc:
                return {"error": repr(exc)}
            if "running" not in st:
                running = False
                try:
                    r = subprocess.run(["sc.exe", "query", drv.SERVICE_NAME],
                                       capture_output=True, text=True, encoding="gbk",
                                       errors="replace", timeout=4, creationflags=0x08000000)
                    running = "RUNNING" in (r.stdout or "")
                except Exception:
                    pass
                st["running"] = running
            return st

        def done(r):
            self._drv_refreshing = False
            if not isinstance(r, dict) or r.get("error"):
                self.lb_drv.setText("读取失败：%s" % (r or {}).get("error", "未知"))
                self.badge_drv.state("bad")
                return
            running = r.get("running")
            enabled = r.get("enabled")
            env = r.get("environment") or {}
            self.badge_drv.setText("运行中" if running else ("已启用·未加载" if enabled else "已关闭"))
            self.badge_drv.state("ok" if running else "warn")
            env_txt = ""
            env = r.get("environment") or {}
            if env:
                sb = "开" if env.get("secure_boot") else ("关" if env.get("secure_boot") is False else "未知")
                vbs = "开" if env.get("vbs_policy") else ("关" if env.get("vbs_policy") is False else "未知")
                adm = "是" if env.get("elevated") else ("否" if env.get("elevated") is False else "未知")
                env_txt = "\n环境：管理员=%s · Secure Boot=%s · VBS=%s" % (adm, sb, vbs)
                if running is False and (env.get("secure_boot") or env.get("vbs_policy")):
                    env_txt += "\n提示：系统代码完整性保护会拦截未签名驱动，工具箱已自动降级运行"
            drv_path = str(r.get("deployed_path") or "-")
            if not drv_path.isascii():
                drv_path += "（路径含中文，建议设置 SSJJ_DRIVER_DIR 为纯英文目录）"
            self.lb_drv.setText(
                "开关：%s　运行：%s\n驱动文件：%s（%s）\n服务名：%s%s"
                % ("开" if enabled else "关",
                   "运行中" if running else "未运行",
                   drv_path,
                   ("已部署" if r.get("deployed") else "未部署"),
                   "DsmFxHost", env_txt))

        self.app.run(job, on_done=done)

    def _driver_load(self):
        def job(_w):
            try:
                import risk.driver as drv
                drv.set_enabled(True)
                ok, msg = drv.load()
                return (ok, msg)
            except Exception as exc:
                return (False, repr(exc))

        def done(res):
            ok, msg = res if isinstance(res, tuple) else (False, "未知")
            self.app.notify(("驱动：%s" % msg)[:120])
            self._driver_refresh()

        self.app.run(job, on_done=done)

    def _driver_unload(self):
        def job(_w):
            try:
                import risk.driver as drv
                drv.set_enabled(False)
                ok, msg = drv.unload()
                return (ok, msg)
            except Exception as exc:
                return (False, repr(exc))

        def done(res):
            ok, msg = res if isinstance(res, tuple) else (False, "未知")
            self.app.notify(("驱动：%s" % msg)[:120])
            self._driver_refresh()

        self.app.run(job, on_done=done)

    def apply_update_info(self, info):
        self._latest_info = info
        if not isinstance(info, dict) or not info.get("ok"):
            self.badge_upd.set_state("检查失败", "warn")
            self.btn_hot_upd.setEnabled(False)
        elif info.get("has_update"):
            self.badge_upd.set_state("有新版 v%s" % (info.get("latest") or ""), "warn")
            has_dl = bool(info.get("download_url") or info.get("asset_url") or info.get("file_share_url"))
            self.btn_hot_upd.setEnabled(has_dl)
        else:
            self.badge_upd.set_state("已是最新", "ok")
            self.btn_hot_upd.setEnabled(False)

    def _check_update(self):
        self.lb_upd_msg.setText("正在通过蓝奏云会员直链检查更新…")
        self.btn_check_upd.setEnabled(False)

        def job(_w):
            return backend.check_update()

        def done(info):
            self.btn_check_upd.setEnabled(True)
            if not isinstance(info, dict) or not info.get("ok"):
                err = (info or {}).get("error") if isinstance(info, dict) else ""
                self.lb_upd_msg.setText("检查更新失败（%s），可点击「蓝奏云目录」。" % (err or "网络超时"))
                self.apply_update_info(info)
                return
            self.apply_update_info(info)
            src_label = "蓝奏云高速直链" if info.get("source") == "lanzou" else "GitHub 国内加速"
            if info.get("has_update"):
                sz_mb = (int(info.get("asset_size") or 0) / 1048576.0)
                sz_txt = (" · 约 %.1f MB" % sz_mb) if sz_mb > 0 else ""
                self.lb_upd_msg.setText(
                    "发现新版本 v%s（当前 v%s，来源：%s%s），点击「立即热更新」即可自动下载并重启替换。"
                    % (info.get("latest"), backend.app_version(), src_label, sz_txt)
                )
            else:
                self.lb_upd_msg.setText("当前已是最新版本 v%s（来源：%s）。" % (backend.app_version(), src_label))

        self.app.run(job, on_done=done)

    def _probe_mirrors(self):
        info = self._latest_info if isinstance(self._latest_info, dict) else {}
        url = str(info.get("download_url") or info.get("asset_url") or "")
        if not url:
            url = "https://github.com/ColdMoonBUG/SSJJ-Tools/releases/download/v2.3.1/SSJJ-Toolbox-Portable-v2.3.1.exe"
        self.btn_probe_mirrors.setEnabled(False)
        self.lb_upd_msg.setText("正在并发测速 4 条中国大陆专属加速线路…")

        def job(_w):
            return backend.probe_update_mirrors(url)

        def done(stats):
            self.btn_probe_mirrors.setEnabled(True)
            lines = []
            for idx, st in enumerate(stats or []):
                if st.get("ok"):
                    kb = float(st.get("speed_bps") or 0.0) / 1024.0
                    spd = ("%.2f MB/s" % (kb / 1024.0)) if kb >= 1024.0 else ("%.0f KB/s" % kb)
                    tag = "（最快）" if idx == 0 else ""
                    lines.append("✓ %s：%dms · %s%s" % (st.get("name"), int(st.get("latency_ms") or 0), spd, tag))
                else:
                    lines.append("× %s：不可达" % st.get("name"))
            self.lb_upd_msg.setText("\n".join(lines) if lines else "暂无可用线路")

        self.app.run(job, on_done=done)

    def _hot_update(self):
        info = self._latest_info
        if not isinstance(info, dict) or not (info.get("download_url") or info.get("asset_url") or info.get("file_share_url")):
            self.lb_upd_msg.setText("请先点击「检查更新」获取新版下载地址。")
            return
        dlg = HotUpdateDialog(info, self)
        dlg.exec()

    def _open_update(self):
        def job(_w):
            return backend.list_update_files()

        def done(res):
            files = res.get("files") if isinstance(res, dict) else None
            if files:
                LanzouFolderDialog(files, self).exec()
            else:
                QDesktopServices.openUrl(QUrl(FOLDER_URL))

        self.app.run(job, on_done=done)

    def _export_diagnostics(self):
        dst = choose_diagnostic_path(self)
        if not dst:
            return

        def job(_w):
            return backend.export_diagnostics(dst)

        def done(res):
            self.lb_upd_msg.setText("诊断日志已导出至：%s" % (res or dst))
            self.app.notify("诊断日志导出成功")

        self.app.run(job, on_done=done)
