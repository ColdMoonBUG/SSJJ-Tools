# -*- coding: utf-8 -*-
"""第三方准星覆盖层：在游戏画面之上绘制可完全自定义的准星。

与「游戏内准星设置」的本质区别：
  - 游戏内只能改颜色/样式索引（4 色 × 少数样式，写死在客户端）；
  - 这里是**独立透明窗口**盖在游戏上，任意形状/角度/颜色/粗细/长度/间隙/描边/
    中心点/偏移，都由本工具绘制，与游戏客户端无关。

技术要点：
  - `WA_TranslucentBackground` + `FramelessWindowHint` + `WindowStaysOnTopHint`；
  - 通过 Win32 `WS_EX_LAYERED | WS_EX_TRANSPARENT | WS_EX_TOOLWINDOW` 保证
    **鼠标点击穿透**（不挡游戏操作、不进 Alt-Tab）；
  - 只在「目标进程在前台」时显示（避免桌面/浏览器上出现准星）。

配置存 `%LOCALAPPDATA%\\ssjj-toolbox\\crosshair_overlay.json`。
"""
from __future__ import annotations

import ctypes
import json
import os
import sys
import threading
import time
from pathlib import Path

try:
    import win32gui  # 可选，用于前台窗口判断
except ImportError:  # 没装 pywin32 时退回 ctypes
    win32gui = None  # type: ignore[assignment]

# ---------------- 配置

DEFAULT_CFG: dict = {
    "enabled": False,
    "shape": "cross",        # cross / dot / circle / t / star
    "spokes": 4,             # star 形状的线数
    "length": 10,            # 每条线长度（像素）
    "gap": 5,                # 中心到线起点的间隙
    "thickness": 2,          # 线宽
    "dot_size": 0,           # 中心点直径（0=不画）
    "circle_radius": 12,     # circle 形状半径
    "outline": 1,            # 黑色描边宽度（0=无描边）
    "color": [0, 255, 70],   # 准星颜色 RGB
    "alpha": 255,            # 0-255
    "offset_x": 0,
    "offset_y": 0,
    "screen_index": 0,
    "only_in_game": True,    # 只在游戏窗口前台时显示
}

GAME_TITLES = ("生死狙击", "SSJJ", "BattleClient")


def config_path() -> Path:
    root = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local")
    folder = root / "ssjj-toolbox"
    folder.mkdir(parents=True, exist_ok=True)
    return folder / "crosshair_overlay.json"


def load_config() -> dict:
    cfg = dict(DEFAULT_CFG)
    try:
        data = json.loads(config_path().read_text(encoding="utf-8"))
        if isinstance(data, dict):
            cfg.update({k: v for k, v in data.items() if k in DEFAULT_CFG})
    except Exception:  # noqa: BLE001
        pass
    return cfg


def save_config(cfg: dict) -> None:
    try:
        config_path().write_text(
            json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")
    except Exception:  # noqa: BLE001
        pass


# ---------------- 前台窗口判断

def _foreground_title() -> str:
    try:
        user32 = ctypes.windll.user32
        hwnd = user32.GetForegroundWindow()
        if not hwnd:
            return ""
        length = user32.GetWindowTextLengthW(hwnd)
        buf = ctypes.create_unicode_buffer(length + 2)
        user32.GetWindowTextW(hwnd, buf, length + 2)
        return buf.value or ""
    except Exception:  # noqa: BLE001
        return ""


def in_game_foreground() -> bool:
    title = _foreground_title()
    return any(t.lower() in title.lower() for t in GAME_TITLES)


# ---------------- 覆盖层窗口（延迟导入 Qt，便于无 GUI 环境导入本模块）

_overlay = None
_thread: threading.Thread | None = None


def _build_overlay_class():
    from PySide6.QtCore import QPointF, Qt, QTimer
    from PySide6.QtGui import QColor, QPainter, QPen
    from PySide6.QtWidgets import QApplication, QWidget

    class CrosshairOverlay(QWidget):
        def __init__(self, cfg: dict):
            flags = (Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint
                     | Qt.Tool | Qt.WindowTransparentForInput
                     | Qt.WindowDoesNotAcceptFocus)
            super().__init__(None, flags)
            self.cfg = cfg
            self.setAttribute(Qt.WA_TranslucentBackground, True)
            self.setAttribute(Qt.WA_TransparentForMouseEvents, True)
            self.setAttribute(Qt.WA_ShowWithoutActivating, True)
            self.setAttribute(Qt.WA_NoSystemBackground, True)
            self._apply_screen()
            self._make_click_through()

            self._timer = QTimer(self)
            self._timer.timeout.connect(self._tick)
            self._timer.start(500)

        # ---- 窗口
        def _apply_screen(self) -> None:
            screens = QApplication.screens()
            idx = int(self.cfg.get("screen_index") or 0)
            scr = screens[idx] if 0 <= idx < len(screens) else QApplication.primaryScreen()
            self.setGeometry(scr.geometry())

        def _make_click_through(self) -> None:
            try:
                GWL_EXSTYLE = -20
                WS_EX_LAYERED = 0x00080000
                WS_EX_TRANSPARENT = 0x00000020
                WS_EX_TOOLWINDOW = 0x00000080
                h = int(self.winId())
                user32 = ctypes.windll.user32
                cur = user32.GetWindowLongW(h, GWL_EXSTYLE)
                user32.SetWindowLongW(
                    h, GWL_EXSTYLE,
                    cur | WS_EX_LAYERED | WS_EX_TRANSPARENT | WS_EX_TOOLWINDOW)
            except Exception:  # noqa: BLE001
                pass

        def _tick(self) -> None:
            if not self.cfg.get("enabled"):
                self.hide()
                return
            want = True
            if self.cfg.get("only_in_game", True):
                want = in_game_foreground()
            if want and not self.isVisible():
                self.show()
                self._make_click_through()
                self.raise_()
            elif not want and self.isVisible():
                self.hide()
            self.update()

        # ---- 绘制
        def paintEvent(self, _ev) -> None:
            cfg = self.cfg
            if not cfg.get("enabled"):
                return
            p = QPainter(self)
            try:
                p.setRenderHint(QPainter.Antialiasing, True)
                r, g, b = (list(cfg.get("color") or [0, 255, 70]) + [0, 255, 70])[:3]
                alpha = int(cfg.get("alpha", 255))
                col = QColor(int(r), int(g), int(b), max(0, min(255, alpha)))
                out_col = QColor(0, 0, 0, max(0, min(255, alpha)))
                thick = max(1, int(cfg.get("thickness", 2)))
                outline = int(cfg.get("outline", 0))
                cx = self.width() // 2 + int(cfg.get("offset_x") or 0)
                cy = self.height() // 2 + int(cfg.get("offset_y") or 0)
                shape = str(cfg.get("shape") or "cross")
                length = max(1, int(cfg.get("length", 10)))
                gap = max(0, int(cfg.get("gap", 5)))

                def draw_line(x1, y1, x2, y2):
                    if outline > 0:
                        p.setPen(QPen(out_col, thick + outline * 2,
                                      Qt.SolidLine, Qt.FlatCap))
                        p.drawLine(QPointF(x1, y1), QPointF(x2, y2))
                    p.setPen(QPen(col, thick, Qt.SolidLine, Qt.FlatCap))
                    p.drawLine(QPointF(x1, y1), QPointF(x2, y2))

                import math
                if shape == "cross":
                    draw_line(cx - gap - length, cy, cx - gap, cy)
                    draw_line(cx + gap, cy, cx + gap + length, cy)
                    draw_line(cx, cy - gap - length, cx, cy - gap)
                    draw_line(cx, cy + gap, cx, cy + gap + length)
                elif shape == "t":
                    draw_line(cx - gap - length, cy, cx - gap, cy)
                    draw_line(cx + gap, cy, cx + gap + length, cy)
                    draw_line(cx, cy + gap, cx, cy + gap + length)
                elif shape == "star":
                    n = max(1, int(cfg.get("spokes", 4)))
                    for i in range(n):
                        ang = 2 * math.pi * i / n
                        dx, dy = math.cos(ang), math.sin(ang)
                        draw_line(cx + dx * gap, cy + dy * gap,
                                  cx + dx * (gap + length), cy + dy * (gap + length))
                elif shape == "circle":
                    rad = max(2, int(cfg.get("circle_radius", 12)))
                    if outline > 0:
                        p.setPen(QPen(out_col, thick + outline * 2))
                        p.drawEllipse(QPointF(cx, cy), rad, rad)
                    p.setPen(QPen(col, thick))
                    p.drawEllipse(QPointF(cx, cy), rad, rad)

                dot = int(cfg.get("dot_size", 0))
                if dot > 0 or shape == "dot":
                    d = max(2, dot if dot > 0 else 2)
                    if outline > 0:
                        p.setPen(Qt.NoPen)
                        p.setBrush(out_col)
                        p.drawEllipse(QPointF(cx, cy), d / 2 + outline, d / 2 + outline)
                    p.setPen(Qt.NoPen)
                    p.setBrush(col)
                    p.drawEllipse(QPointF(cx, cy), d / 2, d / 2)
            finally:
                p.end()

    return CrosshairOverlay


# ---------------- 对外接口

def start(cfg: dict | None = None) -> bool:
    """启动覆盖层。

    必须在 **Qt 主线程**调用（工具箱本身就是 QApplication，直接创建独立顶层窗口即可）。
    不要在新线程里建窗口——跨线程创建 QWidget 会导致崩溃。
    """
    global _overlay
    cfg = cfg or load_config()
    cfg["enabled"] = True
    save_config(cfg)

    if _overlay is None:
        cls = _build_overlay_class()
        _overlay = cls(cfg)
    else:
        _overlay.cfg.update(cfg)
        _overlay._apply_screen()
    _overlay.show()
    _overlay._make_click_through()
    _overlay.raise_()
    return True


def update(cfg: dict) -> None:
    """热更新配置（不重启线程）。"""
    save_config(cfg)
    if _overlay is not None:
        _overlay.cfg.update(cfg)
        _overlay._apply_screen()
        if cfg.get("enabled"):
            _overlay.show()
            _overlay._make_click_through()
        _overlay.update()


def stop() -> None:
    cfg = load_config()
    cfg["enabled"] = False
    save_config(cfg)
    if _overlay is not None:
        _overlay.cfg["enabled"] = False
        _overlay.hide()


def is_running() -> bool:
    return _overlay is not None and bool(_overlay.cfg.get("enabled"))
