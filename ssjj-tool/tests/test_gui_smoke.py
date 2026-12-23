# -*- coding: utf-8 -*-
"""主窗口全页面离屏冒烟回归测试：验证企业级侧栏导航、分组、选项卡联动、准星画布与主题切换。"""
from __future__ import annotations

import os
import time
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from ui.main_window import MainWindow
from ui.pages.aim import AimPage
from ui.pages.fps import FpsPage
from ui.widgets import CrosshairPreviewCanvas, Worker


class GuiSmokeRegressionTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_main_window_enterprise_sidebar_and_all_routes(self):
        with patch.object(MainWindow, "_poll", lambda self: None), \
             patch.object(MainWindow, "_auto_restore", lambda self: None), \
             patch.object(MainWindow, "_auto_check_update", lambda self: None), \
             patch.object(MainWindow, "_auto_skin_sync", lambda self: None):
            win = MainWindow()
            try:
                self.assertEqual(win._current, "dashboard")
                self.assertEqual(set(win.pages.keys()), set(win.registry.keys()))
                self.assertEqual(len(win.nav_buttons), 11)
                self.assertEqual(len(win.registry.nav_groups()), 4)

                # 遍历所有主路由
                for spec in win.registry.nav_specs():
                    win.goto(spec.key)
                    self.app.processEvents()
                    self.assertEqual(win._current, spec.key)
                    self.assertIs(win.stack.currentWidget(), win.pages[spec.key])
                    self.assertEqual(win.lb_page_title.text(), spec.title)
                    self.assertEqual(win.lb_page_cat.text(), spec.category)

                # 兼容路由 goto("res") 应切换到 accel 页的第 2 个选项卡（资源库）
                win.goto("res")
                self.app.processEvents()
                self.assertEqual(win._current, "accel")
                self.assertEqual(win.pages["accel"].tabs.currentIndex(), 1)

                # 外观页支持 CDN 数据源频道切换（测试服 s994 / 正式服 s3）
                skins_page = win.pages["skins"]
                ch_values = [
                    skins_page.cmb_sync_channel.itemData(i)
                    for i in range(skins_page.cmb_sync_channel.count())
                ]
                self.assertIn("s994", ch_values)
                self.assertIn("s3", ch_values)

                # 主题切换不应抛异常
                if win.btn_theme is not None:
                    win._toggle_theme()
                    win._toggle_theme()
                    self.app.processEvents()
            finally:
                win.timer.stop()
                win.deleteLater()
                self.app.processEvents()

    def test_aim_page_preview_canvas_and_no_grid_overlap(self):
        page = AimPage(object())
        try:
            self.assertIsInstance(page.preview, CrosshairPreviewCanvas)
            # 确认几何控件所在行互不重叠（cb_shape 在第 0 行，sp_spokes 在第 4 行）
            page.show()
            self.app.processEvents()
            r_shape = page.cb_shape.geometry()
            r_spokes = page.sp_spokes.geometry()
            self.assertFalse(r_shape.intersects(r_spokes), "cb_shape 与 sp_spokes 不应重叠")
            page._preset({"shape": "star", "spokes": 6, "length": 12}, "测试星形")
            self.assertEqual(page.cb_shape.currentData(), "star")
            self.assertEqual(page.sp_spokes.value(), 6)
        finally:
            page.deleteLater()
            self.app.processEvents()

    def test_fps_page_updates_anim_badge_on_apply(self):
        page = FpsPage(object())
        try:
            page._apply({
                "hall": {"name": "Lobby_test.swf", "official": 24, "override": 0, "renamed": False},
                "game": {"found": True, "limit": 144, "vsync": False, "running": False},
                "quality": {"found": True, "preset": "极高", "running": False},
                "anim": {"active": False},
            })
            self.assertEqual(page.badge_anim.text(), "官方默认")
            page._apply_anim_state({"active": True, "preset": "柔和"})
            self.assertIn("已启用", page.badge_anim.text())
        finally:
            page.deleteLater()
            self.app.processEvents()

    def test_worker_propagates_exceptions_via_error_signal(self):
        caught = []
        done_vals = []

        def boom(_w):
            raise ValueError("test-worker-failure")

        w = Worker(boom, quiet=True)
        w.error.connect(caught.append)
        w.done.connect(done_vals.append)
        w.start()
        deadline = time.monotonic() + 3.0
        while not done_vals and time.monotonic() < deadline:
            self.app.processEvents()
            time.sleep(0.02)
        self.assertEqual(len(caught), 1)
        self.assertIsInstance(caught[0], ValueError)
        self.assertIn("test-worker-failure", str(caught[0]))
        self.assertEqual(done_vals, [None])
        w.deleteLater()
        self.app.processEvents()


if __name__ == "__main__":
    unittest.main()
