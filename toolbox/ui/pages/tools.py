# -*- coding: utf-8 -*-
from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QGridLayout, QHBoxLayout, QLabel, QPushButton

import backend
from lanzou_update import FOLDER_PASSWORD, FOLDER_URL
from ui.diagnostic_export import choose_diagnostic_path
from ui.widgets import Badge, Card, ScrollPage, dim, page_header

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
        self.lb_upd_msg.setText("正在解析蓝奏云最新文件链接…")

        def job(_worker):
            return backend.update_open_url(self._latest_info)

        def done(result):
            self._busy = False
            self.btn_check_upd.setEnabled(True)
            self.btn_open_upd.setEnabled(True)
            url, detail = result or (FOLDER_URL, "直链解析失败，已打开蓝奏云目录")
            if QDesktopServices.openUrl(QUrl(url)):
                self.lb_upd_msg.setText(detail)
            elif url != FOLDER_URL and QDesktopServices.openUrl(QUrl(FOLDER_URL)):
                self.lb_upd_msg.setText("直链无法打开，已打开蓝奏云目录（提取码：%s）。" % FOLDER_PASSWORD)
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
