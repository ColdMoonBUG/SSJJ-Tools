# -*- coding: utf-8 -*-
from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (QAbstractItemView, QApplication, QCheckBox, QDialog,
                               QGridLayout,
                               QHBoxLayout, QHeaderView, QLabel, QPushButton,
                               QTableWidget, QTableWidgetItem, QVBoxLayout)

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

class ToolsPage(ScrollPage):
    TITLE = "设置"

    def __init__(self, app):
        super().__init__(app)
        self._busy = False
        self._latest_info = None

        self.root.addWidget(page_header(
            "设置", "软件更新、诊断日志导出与常用目录。服务与 hosts 已全部整合至「本地加速」页。"))

        # ---------------- 软件更新
        upd = Card("软件更新", "更新统一在蓝奏云发布，检查后可直接打开最新文件", glyph="\uE895")
        self.badge_upd = Badge("当前 v%s" % backend.app_version())
        upd.add_header_widget(self.badge_upd)

        r_upd = QHBoxLayout()
        r_upd.setSpacing(8)
        self.btn_check_upd = QPushButton("检查更新")
        self.btn_check_upd.clicked.connect(self._check_update)
        self.btn_open_upd = QPushButton("打开更新")
        self.btn_open_upd.setObjectName("Primary")
        self.btn_open_upd.clicked.connect(self._open_update)
        r_upd.addWidget(self.btn_check_upd)
        r_upd.addWidget(self.btn_open_upd)
        r_upd.addStretch(1)
        upd.add_layout(r_upd)

        self.lb_upd_msg = dim("更新请前往蓝奏云；点击「检查更新」或「打开更新」。如需提取码：%s。" % FOLDER_PASSWORD, small=True)
        self.lb_upd_msg.setWordWrap(True)
        self.lb_upd_msg.setTextInteractionFlags(Qt.TextSelectableByMouse)
        upd.add(self.lb_upd_msg)
        self.root.addWidget(upd)

        # ---------------- 诊断日志导出
        diag = Card("诊断日志", "遇到进游戏卡住或闪退时，导出脱敏日志发到反馈群排查", glyph="\uE9F9")
        r_diag = QHBoxLayout()
        r_diag.setSpacing(8)
        self.btn_export = QPushButton("导出本次诊断日志")
        self.btn_export.setToolTip("选择保存位置，导出游戏、工具箱与 Windows 崩溃日志（自动脱敏）")
        self.btn_export.clicked.connect(self._export_diagnostics)
        r_diag.addWidget(self.btn_export)
        r_diag.addStretch(1)
        diag.add_layout(r_diag)

        self.lb_export_msg = dim("导出文件不含账号密码等私密信息，可放心发给开发者排查。", small=True)
        self.lb_export_msg.setWordWrap(True)
        self.lb_export_msg.setTextInteractionFlags(Qt.TextSelectableByMouse)
        diag.add(self.lb_export_msg)
        self.root.addWidget(diag)

        # ---------------- 注入组件管理（清理 / 重新部署） ----------------
        inj = Card("注入组件管理", "各战斗目录里的 hid.dll 必须是同一版本；"
                                  "残留的 version.dll 会造成双代理，一键可清",
                   glyph="\uE74D")
        self.lb_inject = dim("读取中…", small=True)
        self.lb_inject.setWordWrap(True)
        self.lb_inject.setTextInteractionFlags(Qt.TextSelectableByMouse)
        inj.add(self.lb_inject)
        r_inj = QHBoxLayout()
        r_inj.setSpacing(8)
        self.btn_inject_refresh = QPushButton("刷新状态")
        self.btn_inject_refresh.clicked.connect(self._inject_refresh)
        self.btn_inject_clean = QPushButton("清理全部注入 DLL")
        self.btn_inject_clean.clicked.connect(self._inject_clean)
        self.btn_inject_sync = QPushButton("重新部署代理")
        self.btn_inject_sync.clicked.connect(self._inject_sync)
        r_inj.addWidget(self.btn_inject_refresh)
        r_inj.addWidget(self.btn_inject_clean)
        r_inj.addWidget(self.btn_inject_sync)
        r_inj.addStretch(1)
        inj.add_layout(r_inj)
        self.root.addWidget(inj)
        self._inject_refresh()

        # ---------------- 内核驱动（过检测，驱动已从发行包移除则整卡不显示） ----------------
        try:
            import risk.driver as _drv
            _drv_available = _drv.source_path().is_file()
        except Exception:
            _drv_available = False
        if _drv_available:
            drv = Card("内核保护驱动", "加载内置反作弊绕过驱动（需管理员权限），默认关闭",
                       glyph="\uE950")
            self.chk_driver = QCheckBox("启用内核保护驱动（进游戏时自动加载）")
            try:
                self.chk_driver.setChecked(_drv.enabled())
            except Exception:
                pass
            self.chk_driver.toggled.connect(self._on_driver_toggled)
            drv.add(self.chk_driver)
            self.lb_driver = dim("状态：未加载", small=True)
            self.lb_driver.setWordWrap(True)
            drv.add(self.lb_driver)
            r_drv = QHBoxLayout()
            r_drv.setSpacing(8)
            self.btn_driver_load = QPushButton("立即加载")
            self.btn_driver_load.clicked.connect(self._driver_load_now)
            self.btn_driver_unload = QPushButton("卸载驱动")
            self.btn_driver_unload.clicked.connect(self._driver_unload_now)
            r_drv.addWidget(self.btn_driver_load)
            r_drv.addWidget(self.btn_driver_unload)
            r_drv.addStretch(1)
            drv.add_layout(r_drv)
            self.root.addWidget(drv)
            self._driver_refresh()

        # ---------------- 常用目录
        dirs = Card("目录", "一键直达", glyph="\uE8B7")
        r4 = QHBoxLayout()
        r4.setSpacing(8)
        for label, path in (
            ("游戏目录", backend.P.GAME_DIR),
            ("大厅资源库", backend.P.CACHE_DIR),
            ("战斗资源缓存", backend.battle_preload_dir()),
            ("运行日志", backend.C.LOG),
        ):
            b = QPushButton(label)
            b.clicked.connect(lambda _=False, p=path: backend.open_path(p))
            r4.addWidget(b)
        r4.addStretch(1)
        dirs.add_layout(r4)
        self.lb_data = QLabel("数据目录：%s" % backend.DATA)
        self.lb_data.setObjectName("DimSmall")
        self.lb_data.setTextInteractionFlags(Qt.TextSelectableByMouse)
        dirs.add(self.lb_data)
        self.root.addWidget(dirs)

        # ---------------- 关于
        about = Card("关于", glyph="\uE946")
        g = QGridLayout()
        g.setHorizontalSpacing(24)
        g.setVerticalSpacing(8)
        for i, (k, v) in enumerate((
            ("名称", "生死狙击工具箱"),
            ("版本", "v%s" % backend.app_version()),
            ("打包模式", "单文件便携 exe" if backend.IS_FROZEN else "源码运行"),
            ("BUG 反馈群", "QQ群：193808764"),
            ("更新地址", FOLDER_URL),
            ("源码仓库", "https://github.com/ColdMoonBUG/SSJJ-Tools"),
        )):
            lab = QLabel(k)
            lab.setObjectName("Dim")
            g.addWidget(lab, i, 0)
            val = QLabel(v)
            val.setWordWrap(True)
            val.setTextInteractionFlags(Qt.TextSelectableByMouse)
            g.addWidget(val, i, 1)
        g.setColumnStretch(1, 1)
        about.add_layout(g)
        self.root.addWidget(about)
        self.root.addStretch(1)

    # ------------------------------------------------------------ 状态
    def _driver_refresh(self):
        try:
            import risk.driver as drv
            st = drv.status()
            on = "已开启" if st["enabled"] else "未开启"
            dep = "已部署" if st["deployed"] else "未部署"
            self.lb_driver.setText("状态：%s · 驱动文件%s（%s）"
                                   % (on, dep, st["deployed_path"]))
        except Exception as exc:
            self.lb_driver.setText("状态：读取失败（%r）" % (exc,))

    def _on_driver_toggled(self, on):
        try:
            import risk.driver as drv
            drv.set_enabled(bool(on))
            if on:
                ok, msg = drv.load()
                self.lb_driver.setText(("[OK] " if ok else "[!] ") + msg)
            else:
                drv.unload()
                self.lb_driver.setText("状态：已关闭（驱动已卸载）")
        except Exception as exc:
            self.lb_driver.setText("操作失败：%r" % (exc,))

    def _driver_load_now(self):
        try:
            import risk.driver as drv
            drv.set_enabled(True)
            self.chk_driver.setChecked(True)
            ok, msg = drv.load()
            self.lb_driver.setText(("[OK] " if ok else "[!] ") + msg)
        except Exception as exc:
            self.lb_driver.setText("加载失败：%r" % (exc,))

    def _driver_unload_now(self):
        try:
            import risk.driver as drv
            drv.set_enabled(False)
            self.chk_driver.setChecked(False)
            ok, msg = drv.unload()
            self.lb_driver.setText(("[OK] " if ok else "[!] ") + msg)
        except Exception as exc:
            self.lb_driver.setText("卸载失败：%r" % (exc,))

    def _inject_refresh(self):
        try:
            import risk.proxy_sync as psync
            rows = psync.status_table()
            if not rows:
                self.lb_inject.setText("状态：没找到任何 battle 目录")
                return
            bad = [r for r in rows if not r["ok"] or r["leftover"]]
            deployed = [r for r in rows if r["hid"] != "-"]
            if not deployed and not bad:
                head = "✅ 全部干净：%d 个战斗目录均未部署 DLL" % len(rows)
                if getattr(psync, "suspended", lambda: False)():
                    head += "（部署已暂停）"
                self.lb_inject.setText(head)
                return
            lines = []
            for r in rows:
                name = r["dir"].rstrip("\\").split("\\")[-1]
                if r["hid"] == "-":
                    continue
                flag = "✅" if r["ok"] and not r["leftover"] else "⚠️"
                extra = []
                if r["version"] != "-":
                    extra.append("version.dll=%s" % r["version"])
                if r["leftover"]:
                    extra.append("有残留")
                lines.append("%s %s  hid=%s %s" % (flag, name, r["hid"], " ".join(extra)))
            clean = len(rows) - len(deployed)
            head = "基线 %s｜已部署 %d 个，未部署 %d 个，异常 %d 个" % (
                psync.CANON_MD5[:8], len(deployed), clean, len(bad))
            if getattr(psync, "suspended", lambda: False)():
                head += "｜部署已暂停"
            self.lb_inject.setText(head + "\n" + "\n".join(lines))
        except Exception as exc:
            self.lb_inject.setText("状态读取失败：%r" % (exc,))

    def _inject_clean(self):
        try:
            import risk.proxy_sync as psync
            res = psync.remove_all()
            self.lb_inject.setText("已清理 %d 个文件；现在三个区服目录都是纯净官方状态。\n"
                                   "要恢复功能，点「重新部署代理」。"
                                   % len(res.get("removed") or []))
        except Exception as exc:
            self.lb_inject.setText("清理失败：%r" % (exc,))

    def _inject_sync(self):
        try:
            import risk.proxy_sync as psync
            res = psync.sync_all(force=True)
            self._inject_refresh()
            if res.get("ok"):
                self.lb_inject.setText("已重新部署：修正 %d 个目录。\n%s"
                                       % (len(res.get("fixed") or []), self.lb_inject.text()))
            else:
                self.lb_inject.setText("部署失败：%s" % res.get("error"))
        except Exception as exc:
            self.lb_inject.setText("部署失败：%r" % (exc,))

    def on_show(self):
        self.refresh()

    def refresh(self):
        if not self._busy and self._latest_info is None:
            self.badge_upd.setText("当前 v%s" % backend.app_version())

    # ------------------------------------------------------------ 更新
    def apply_update_info(self, info):
        if not isinstance(info, dict):
            self.badge_upd.setText("检查失败")
            self.badge_upd.state("bad")
            self.lb_upd_msg.setText("检查更新异常，可点击「打开更新」前往蓝奏云（提取码：%s）。" % FOLDER_PASSWORD)
            return
        self._latest_info = info
        if not info.get("ok"):
            self.badge_upd.setText("检查失败")
            self.badge_upd.state("bad")
            self.lb_upd_msg.setText("%s；可点击「打开更新」前往蓝奏云（提取码：%s）。" %
                                    (info.get("error") or "无法连接蓝奏云", FOLDER_PASSWORD))
            return
        if info.get("has_update"):
            latest = info.get("latest") or info.get("tag")
            asset = info.get("asset_name") or ""
            sz_mb = (info.get("asset_size") or 0) / 1048576.0
            self.badge_upd.setText("发现新版本 v%s" % latest)
            self.badge_upd.state("ok")
            self.lb_upd_msg.setText("蓝奏云有 v%s（%s，约 %.1f MB），点击「打开更新」前往下载。" %
                                    (latest, asset, sz_mb))
        else:
            self.badge_upd.setText("已是最新 v%s" % backend.app_version())
            self.badge_upd.state("ok")
            self.lb_upd_msg.setText("当前已是最新版本（v%s）；点击「打开更新」可查看蓝奏云文件。" % backend.app_version())

    def _check_update(self):
        if self._busy:
            return
        self._busy = True
        self.btn_check_upd.setEnabled(False)
        self.badge_upd.setText("检查中…")
        self.badge_upd.state("")
        self.lb_upd_msg.setText("正在检查蓝奏云更新目录…")

        def job(_w):
            return backend.check_update()

        def done(info):
            self._busy = False
            self.btn_check_upd.setEnabled(True)
            self.apply_update_info(info)

        self.run(job, on_done=done)

    def _open_update(self):
        if self._busy:
            return
        self._busy = True
        self.btn_check_upd.setEnabled(False)
        self.btn_open_upd.setEnabled(False)
        self.lb_upd_msg.setText("正在自动解锁蓝奏云目录（密码 %s）…" % FOLDER_PASSWORD)

        def job(_worker):
            return backend.list_update_files()

        def done(result):
            self._busy = False
            self.btn_check_upd.setEnabled(True)
            self.btn_open_upd.setEnabled(True)
            ok, files, err = result or (False, [], "目录获取失败")
            if ok and files:
                self.lb_upd_msg.setText("已解锁蓝奏云目录，共 %d 个文件，请选择需要的版本下载。" % len(files))
                dlg = LanzouFolderDialog(files, self)
                dlg.exec()
                return
            cb = QApplication.clipboard()
            if cb:
                cb.setText(FOLDER_PASSWORD)
            if QDesktopServices.openUrl(QUrl(FOLDER_URL)):
                self.lb_upd_msg.setText(
                    "%s；已打开蓝奏云目录，提取码 %s 已复制到剪贴板，直接粘贴即可。"
                    % (err or "目录为空", FOLDER_PASSWORD))
            else:
                self.lb_upd_msg.setText("浏览器未能打开蓝奏云，请复制更新地址：%s（提取码：%s）。" %
                                        (FOLDER_URL, FOLDER_PASSWORD))

        self.run(job, on_done=done)

    # ------------------------------------------------------------ 诊断日志导出
    def _export_diagnostics(self):
        destination = choose_diagnostic_path(self)
        if not destination:
            return
        self.btn_export.setEnabled(False)
        self.lb_export_msg.setText("正在导出本次会话诊断日志…")

        def job(_w):
            try:
                return True, backend.export_diagnostics(destination)
            except Exception as exc:
                return False, repr(exc)

        def done(result):
            self.btn_export.setEnabled(True)
            ok, msg = result or (False, "导出未完成")
            self.lb_export_msg.setText(("诊断文件已保存：" if ok else "导出失败：") + str(msg))

        self.run(job, on_done=done)
