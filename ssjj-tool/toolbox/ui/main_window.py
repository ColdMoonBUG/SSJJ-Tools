# -*- coding: utf-8 -*-
"""企业级桌面工具箱主窗口壳层：左侧分组导航栏 + 顶部健康状态栏 + 页面内容区 + 底部状态栏。"""
from __future__ import annotations

import threading
import time

from PySide6.QtCore import QEvent, QPointF, QRectF, QSize, Qt, QTimer
from PySide6.QtGui import (QColor, QIcon, QLinearGradient, QPainter, QPalette,
                           QPen, QPixmap)
from PySide6.QtWidgets import (QApplication, QButtonGroup, QFrame, QHBoxLayout,
                               QLabel, QPushButton, QScrollArea, QStackedWidget,
                               QVBoxLayout, QWidget)

import backend
from features.registry import default_registry
from ui.widgets import Badge, glyph_pixmap

NAV = tuple(
    (spec.title, spec.short_title, spec.key, spec.glyph)
    for spec in default_registry().nav_specs()
)


def _draw_logo_pixmap(size=64):
    """绘制企业级战术准星 Logo（2x 高清矢量）。"""
    dpr = 2.0
    pm = QPixmap(int(size * dpr), int(size * dpr))
    pm.setDevicePixelRatio(dpr)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing)

    grad = QLinearGradient(0, 0, size, size)
    grad.setColorAt(0.0, QColor("#149B9E"))
    grad.setColorAt(1.0, QColor("#0B2E36"))
    p.setBrush(grad)
    p.setPen(Qt.NoPen)
    r = size * 0.24
    p.drawRoundedRect(QRectF(0, 0, size, size), r, r)

    cx, cy = size / 2.0, size / 2.0
    ring_r = size * 0.26
    pen = QPen(QColor("#FFFFFF"))
    pen.setWidthF(max(1.6, size * 0.068))
    pen.setCapStyle(Qt.RoundCap)
    p.setPen(pen)
    p.setBrush(Qt.NoBrush)
    p.drawEllipse(QPointF(cx, cy), ring_r, ring_r)

    tick_in = ring_r * 0.58
    tick_out = ring_r * 1.42
    p.drawLine(QPointF(cx, cy - tick_out), QPointF(cx, cy - tick_in))
    p.drawLine(QPointF(cx, cy + tick_in), QPointF(cx, cy + tick_out))
    p.drawLine(QPointF(cx - tick_out, cy), QPointF(cx - tick_in, cy))
    p.drawLine(QPointF(cx + tick_in, cy), QPointF(cx + tick_out, cy))

    p.setPen(Qt.NoPen)
    p.setBrush(QColor("#99F6E4"))
    core_r = max(1.6, size * 0.065)
    p.drawEllipse(QPointF(cx, cy), core_r, core_r)
    p.end()
    return pm


class SideNavButton(QPushButton):
    def __init__(self, label: str, code: str, description: str = "", parent=None):
        super().__init__("  " + label, parent)
        self.setObjectName("SideNav")
        self.setCheckable(True)
        self.setCursor(Qt.PointingHandCursor)
        self.setMinimumHeight(36)
        self.setIconSize(QSize(16, 16))
        self.setAccessibleName(label)
        self.setToolTip(description or label)
        self._code = code
        self._update_icon()

    def _update_icon(self):
        palette = QApplication.palette()
        icon = QIcon()
        for state, role in ((QIcon.Off, QPalette.PlaceholderText), (QIcon.On, QPalette.Link)):
            icon.addPixmap(glyph_pixmap(self._code, palette.color(role), 16), QIcon.Normal, state)
        self.setIcon(icon)

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.PaletteChange and hasattr(self, "_code"):
            self._update_icon()


class MainWindow(QWidget):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("生死狙击工具箱")
        self.setWindowIcon(QIcon(_draw_logo_pixmap(64)))
        self.setObjectName("Shell")
        self.setMinimumSize(960, 620)
        available = self.screen().availableGeometry()
        self.resize(min(1260, available.width() - 32), min(820, available.height() - 60))

        self.registry = default_registry()

        shell = QHBoxLayout(self)
        shell.setContentsMargins(0, 0, 0, 0)
        shell.setSpacing(0)

        # ============================================================== 左侧导航栏
        sidebar = QFrame()
        sidebar.setObjectName("Sidebar")
        sidebar.setFixedWidth(224)
        side_lay = QVBoxLayout(sidebar)
        side_lay.setContentsMargins(12, 14, 12, 12)
        side_lay.setSpacing(6)

        # 品牌头
        brand = QHBoxLayout()
        brand.setContentsMargins(6, 2, 4, 8)
        brand.setSpacing(9)
        mark = QLabel()
        mark.setPixmap(_draw_logo_pixmap(28))
        brand.addWidget(mark)
        title_col = QVBoxLayout()
        title_col.setContentsMargins(0, 0, 0, 0)
        title_col.setSpacing(2)
        title = QLabel("生死狙击工具箱")
        title.setObjectName("AppTitle")
        title_col.addWidget(title)
        ver_row = QHBoxLayout()
        ver_row.setContentsMargins(0, 0, 0, 0)
        ver_row.setSpacing(6)
        version = QLabel("v" + backend.app_version().lstrip("vV"))
        version.setObjectName("VersionTag")
        ver_row.addWidget(version)
        ver_row.addStretch(1)
        title_col.addLayout(ver_row)
        brand.addLayout(title_col, 1)
        side_lay.addLayout(brand)

        # 分组导航滚动区
        nav_scroll = QScrollArea()
        nav_scroll.setWidgetResizable(True)
        nav_scroll.setFrameShape(QFrame.NoFrame)
        nav_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        nav_host = QWidget()
        nav_host.setObjectName("PageBody")
        nav_col = QVBoxLayout(nav_host)
        nav_col.setContentsMargins(0, 2, 0, 6)
        nav_col.setSpacing(2)

        self.nav_group = QButtonGroup(self)
        self.nav_group.setExclusive(True)
        self.nav_buttons: dict[str, SideNavButton] = {}
        for group_name, specs in self.registry.nav_groups():
            sec = QLabel(group_name)
            sec.setObjectName("NavSection")
            nav_col.addWidget(sec)
            for spec in specs:
                btn = SideNavButton(spec.title, spec.glyph, spec.description)
                btn.clicked.connect(lambda _=False, k=spec.key: self.goto(k))
                self.nav_group.addButton(btn)
                self.nav_buttons[spec.key] = btn
                nav_col.addWidget(btn)
        nav_col.addStretch(1)
        nav_scroll.setWidget(nav_host)
        side_lay.addWidget(nav_scroll, 1)

        # 侧栏底部主题与快捷维护
        side_div = QFrame()
        side_div.setObjectName("HLine")
        side_div.setFixedHeight(1)
        side_lay.addWidget(side_div)

        foot = QHBoxLayout()
        foot.setContentsMargins(2, 6, 2, 0)
        foot.setSpacing(6)
        self.btn_theme = None
        try:
            from ui import theme as _theme
            _ov = _theme.get_scheme_override()
            if not _ov:
                _hints = QApplication.instance().styleHints() if QApplication.instance() else None
                _ov = (
                    "dark"
                    if (_hints is not None and _hints.colorScheme() == Qt.ColorScheme.Dark)
                    else "light"
                )
            self.btn_theme = QPushButton("切换亮色" if _ov == "dark" else "切换暗色")
            self.btn_theme.setObjectName("Chip")
            self.btn_theme.setToolTip("切换亮色/暗色主题")
            self.btn_theme.clicked.connect(self._toggle_theme)
            foot.addWidget(self.btn_theme, 1)
        except Exception:
            self.btn_theme = None
        side_lay.addLayout(foot)
        shell.addWidget(sidebar)

        # ============================================================== 右侧工作区
        right = QWidget()
        body = QVBoxLayout(right)
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(0)

        # 顶部上下文 + 实时健康状态栏
        topbar = QFrame()
        topbar.setObjectName("TopBar")
        topbar.setFixedHeight(50)
        top = QHBoxLayout(topbar)
        top.setContentsMargins(22, 0, 22, 0)
        top.setSpacing(10)
        self.lb_page_cat = QLabel("工作台")
        self.lb_page_cat.setObjectName("TopCategory")
        self.lb_page_cat.setAlignment(Qt.AlignCenter)
        from PySide6.QtWidgets import QSizePolicy
        self.lb_page_cat.setSizePolicy(QSizePolicy.Maximum, QSizePolicy.Fixed)
        self.lb_page_title = QLabel("仪表盘与启动")
        self.lb_page_title.setObjectName("TopPageTitle")
        top.addWidget(self.lb_page_cat, 0, Qt.AlignVCenter)
        top.addWidget(self.lb_page_title, 0, Qt.AlignVCenter)
        top.addStretch(1)

        self.badge_admin_top = Badge("权限检查中")
        self.svc_dot = QLabel("\u25cf")
        self.svc_dot.setObjectName("Dot")
        self.lb_svc = QLabel("加速：检查中")
        self.lb_svc.setObjectName("SideSub")
        divider = QFrame()
        divider.setObjectName("StatusDivider")
        divider.setFixedSize(1, 14)
        self.lb_hosts = QLabel("hosts：检查中")
        self.lb_hosts.setObjectName("SideSub")
        divider2 = QFrame()
        divider2.setObjectName("StatusDivider")
        divider2.setFixedSize(1, 14)
        self.lb_bridge_top = QLabel("514桥：未启动")
        self.lb_bridge_top.setObjectName("SideSub")

        for w in (
            self.badge_admin_top,
            self.svc_dot,
            self.lb_svc,
            divider,
            self.lb_hosts,
            divider2,
            self.lb_bridge_top,
        ):
            top.addWidget(w)
        body.addWidget(topbar)

        # 页面栈（由 FeatureRegistry 统一装配；res 路由自动复用 accel 的资源库选项卡）
        self.stack = QStackedWidget()
        self.stack.setObjectName("Pages")
        self.pages = {}
        for spec in self.registry.all_specs():
            if spec.key == "res" and "accel" in self.pages and hasattr(self.pages["accel"], "resources_page"):
                self.pages["res"] = self.pages["accel"].resources_page
                continue
            page = spec.create_page(self)
            self.pages[spec.key] = page
            self.stack.addWidget(page)
        body.addWidget(self.stack, 1)

        # 轻提示条（Toast）
        self._toast = QLabel("")
        self._toast.setObjectName("ToastBar")
        self._toast.hide()
        self._toast_timer = QTimer(self)
        self._toast_timer.setSingleShot(True)
        self._toast_timer.timeout.connect(self._toast.hide)
        body.addWidget(self._toast)

        # 底部企业级状态栏
        status_bar = QFrame()
        status_bar.setObjectName("StatusBar")
        status_bar.setFixedHeight(28)
        sbl = QHBoxLayout(status_bar)
        sbl.setContentsMargins(18, 0, 18, 0)
        sbl.setSpacing(12)
        self.lb_footer_left = QLabel("生死狙击工具箱 v%s · 模块化架构就绪" % backend.app_version().lstrip("vV"))
        self.lb_footer_left.setObjectName("DimSmall")
        self.lb_footer_right = QLabel("数据目录：%s" % str(backend.DATA))
        self.lb_footer_right.setObjectName("DimSmall")
        sbl.addWidget(self.lb_footer_left)
        sbl.addStretch(1)
        sbl.addWidget(self.lb_footer_right)
        body.addWidget(status_bar)

        shell.addWidget(right, 1)

        self._current = None
        self._workers = []
        self.goto("dashboard")

        QTimer.singleShot(2500, self._auto_skin_sync)
        self.timer = QTimer(self)
        self.timer.setInterval(4000)
        self.timer.timeout.connect(self._poll)
        self.timer.start()
        self._poll()
        QTimer.singleShot(300, self._auto_restore)
        QTimer.singleShot(1500, self._auto_check_update)

    # ------------------------------------------------------------ 后台启动任务
    def _auto_check_update(self):
        def job(_w):
            return backend.check_update()

        def done(info):
            if not isinstance(info, dict) or not info.get("ok") or not info.get("has_update"):
                return
            tools_page = self.pages.get("tools")
            if tools_page and hasattr(tools_page, "apply_update_info"):
                tools_page.apply_update_info(info)
            from PySide6.QtWidgets import QMessageBox
            latest = info.get("latest") or info.get("tag") or "新版本"
            src_name = "蓝奏云备用" if info.get("source") == "lanzou" else "GitHub 国内加速"
            box = QMessageBox(self)
            box.setWindowTitle("发现新版本 v%s" % latest)
            box.setText("检测到新版本 v%s（当前 v%s，来源：%s）。是否立即热更新？" % (latest, backend.app_version(), src_name))
            hot_button = box.addButton("立即热更新", QMessageBox.AcceptRole)
            open_button = box.addButton("打开更新页", QMessageBox.ActionRole)
            box.addButton("稍后", QMessageBox.RejectRole)
            box.setDefaultButton(hot_button)
            box.exec()
            if box.clickedButton() is hot_button:
                self.goto("tools")
                if tools_page and hasattr(tools_page, "_hot_update"):
                    tools_page._hot_update()
            elif box.clickedButton() is open_button:
                self.goto("tools")
                if tools_page and hasattr(tools_page, "_open_update"):
                    tools_page._open_update()

        self.run(job, on_done=done, quiet=True)

    def _auto_restore(self):
        def job(_w):
            return backend.restore_on_startup()

        def done(_logs):
            self._poll()
            cur = self.pages.get(self._current)
            if cur and hasattr(cur, "refresh"):
                try:
                    cur.refresh()
                except Exception:
                    pass

        self.run(job, on_done=done, quiet=True)

    # ------------------------------------------------------------ 主题与导航
    def _toggle_theme(self):
        from ui import theme
        cur = theme.get_scheme_override()
        if not cur:
            cur = (
                "dark"
                if QApplication.instance().styleHints().colorScheme() == Qt.ColorScheme.Dark
                else "light"
            )
        nxt = "light" if cur == "dark" else "dark"
        theme.set_scheme_override(nxt)
        theme.apply_theme(QApplication.instance())
        if getattr(self, "btn_theme", None) is not None:
            self.btn_theme.setText("切换亮色" if nxt == "dark" else "切换暗色")

    def goto(self, key: str):
        if key not in self.pages:
            return
        # res 已融合为 accel 内的「资源库」选项卡，保留 goto("res") 100% 兼容
        if key == "res" and "accel" in self.pages and hasattr(self.pages["accel"], "show_resources_tab"):
            self._switch_to("accel")
            self.pages["accel"].show_resources_tab()
            return
        self._switch_to(key)

    def _switch_to(self, key: str):
        page = self.pages[key]
        nav_key = self.registry.nav_target_key(key)
        btn = self.nav_buttons.get(nav_key)
        spec = self.registry.get(key)
        if spec is not None:
            self.lb_page_cat.setText(spec.category)
            self.lb_page_title.setText(spec.title)
        if self._current == key:
            if btn:
                btn.setChecked(True)
            return
        if self._current is not None and self._current in self.pages:
            try:
                self.pages[self._current].on_hide()
            except Exception:
                pass
        self._current = key
        if btn:
            btn.setChecked(True)
        self.stack.setCurrentWidget(page)
        page.on_show()

    def _auto_skin_sync(self):
        def job(_w):
            return backend.skin_sync_auto()

        def done(res):
            if not isinstance(res, dict) or res.get("error"):
                return
            try:
                page = self.pages.get("skins")
                if page is not None:
                    page.refresh()
            except Exception:
                pass
            if res.get("skipped") == "unchanged":
                return
            if res.get("weapons") or res.get("skins"):
                self.notify(
                    "皮肤表已自动同步（%s）：武器 %s / 皮肤 %s"
                    % (res.get("channel_label") or res.get("source"), res.get("weapons"), res.get("skins"))
                )
            else:
                self.notify(
                    "皮肤表已自动同步：来源 %s · 新增 %s · 模型 %s"
                    % (res.get("source"), res.get("added"), res.get("models"))
                )

        self.run(job, on_done=done, quiet=True)

    def notify(self, text):
        msg = str(text or "").strip()
        if not msg:
            return
        self._toast.setText(msg)
        self._toast.show()
        self._toast_timer.start(3800)

    # ------------------------------------------------------------ 全局健康状态轮询
    def _poll(self):
        if getattr(self, "_polling", False):
            return
        self._polling = True

        def job(_w):
            bridge_state = "未启动"
            try:
                from features.adventure import get_service
                bb = get_service().bridge
                if bb is not None and bb.listening:
                    bridge_state = "已连接 %d" % bb.connected if bb.connected else "监听中"
            except Exception:
                pass
            return {
                "running": backend.accel_running(timeout=0.3),
                "admin": backend.is_admin(),
                "hosts": backend.hosts_marked(),
                "bridge": bridge_state,
            }

        def done(d):
            self._polling = False
            if not d:
                return
            running = bool(d["running"])
            self.badge_admin_top.set_state(
                "管理员模式" if d["admin"] else "普通权限",
                "ok" if d["admin"] else "warn",
            )
            self.svc_dot.setProperty("state", "ok" if running else "")
            self.svc_dot.style().unpolish(self.svc_dot)
            self.svc_dot.style().polish(self.svc_dot)
            self.lb_svc.setText("加速：运行中" if running else "加速：未运行")
            self.lb_hosts.setText("hosts：已接管" if d["hosts"] else "hosts：官方直连")
            self.lb_bridge_top.setText("514桥：%s" % d.get("bridge", "未启动"))

        self.run(job, on_done=done, quiet=True)

    def run(self, fn, on_done=None, on_error=None, quiet=False):
        from ui.widgets import Worker
        w = Worker(fn, self, quiet=quiet)
        if on_error is not None:
            w.error.connect(on_error)
        elif not quiet:
            w.error.connect(lambda exc: self.notify("后台任务失败：%s" % exc))
        if on_done is not None:
            w.done.connect(on_done)

        def _cleanup(_res, _w=w):
            try:
                self._workers.remove(_w)
            except ValueError:
                pass
            _w.deleteLater()

        w.done.connect(_cleanup)
        self._workers.append(w)
        w.start()
        return w

    # ------------------------------------------------------------ 优雅退出
    def closeEvent(self, ev):
        if getattr(self, "_closing", False):
            ev.accept()
            return
        try:
            import diagnostics
            diagnostics.record("窗口关闭，开始后台收尾")
        except Exception:
            pass
        self._closing = True
        self._shutdown_done = False
        self._shutdown_t0 = time.time()
        try:
            _app = QApplication.instance()
            if _app is not None:
                _app.setQuitOnLastWindowClosed(False)
        except Exception:
            pass
        self.hide()
        ev.accept()

        def work():
            try:
                backend.shutdown_all()
            except Exception as exc:
                try:
                    import diagnostics
                    diagnostics.record("后台收尾异常 %r" % exc)
                except Exception:
                    pass
            self._shutdown_done = True
            try:
                import diagnostics
                diagnostics.record("后台收尾完成")
            except Exception:
                pass
            try:
                _a = QApplication.instance()
                if _a is not None:
                    done = getattr(_a, "ssjj_shutdown_event", None)
                    if done is not None:
                        done.set()
            except Exception:
                pass

        threading.Thread(target=work, name="ssjj-shutdown", daemon=True).start()
        self._close_timer = QTimer(self)
        self._close_timer.timeout.connect(self._poll_shutdown)
        self._close_timer.start(150)

    def _poll_shutdown(self):
        if self._shutdown_done or (time.time() - self._shutdown_t0) > 12.0:
            try:
                self._close_timer.stop()
            except Exception:
                pass
            app = QApplication.instance()
            if app is not None:
                app.quit()

    def _elevate(self):
        backend.elevate()
        self.close()
