# -*- coding: utf-8 -*-
"""企业级通用 UI 组件库：卡片、KPI 指标块、状态徽章、信息提示条、后台 Worker、实时准星预览画布与页面骨架。"""
from __future__ import annotations

import math
import threading

from PySide6.QtCore import QEvent, QObject, QPointF, QRect, Qt, Signal
from PySide6.QtGui import (QColor, QFont, QIcon, QPainter, QPen, QPixmap,
                           QTextCursor)
from PySide6.QtWidgets import (QBoxLayout, QFrame, QHBoxLayout, QLabel,
                               QPlainTextEdit, QScrollArea, QSizePolicy,
                               QVBoxLayout, QWidget)

from ui.theme import TEXT2

GLYPH_FONT = "Segoe MDL2 Assets"


def glyph_pixmap(code, color=TEXT2, size=16):
    dpr = 2.0
    pm = QPixmap(int(size * dpr), int(size * dpr))
    pm.setDevicePixelRatio(dpr)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing)
    f = QFont(GLYPH_FONT)
    f.setPixelSize(size)
    p.setFont(f)
    p.setPen(QColor(color))
    p.drawText(QRect(0, 0, int(size), int(size)), Qt.AlignCenter, code)
    p.end()
    return pm


def glyph_icon(code, color=TEXT2, size=16):
    return QIcon(glyph_pixmap(code, color, size))


def glyph_label(code, color=None, size=15):
    lab = QLabel(code)
    lab.setObjectName("Glyph")
    font = QFont(GLYPH_FONT)
    font.setPixelSize(size)
    lab.setFont(font)
    lab.setAlignment(Qt.AlignCenter)
    if color:
        lab.setStyleSheet("color: %s;" % color)
    lab.setAttribute(Qt.WA_TransparentForMouseEvents)
    return lab


def icon_badge(code, color=None, box_size=28, glyph_size=14):
    box = QFrame()
    box.setObjectName("IconBadge")
    box.setFixedSize(box_size, box_size)
    lay = QHBoxLayout(box)
    lay.setContentsMargins(0, 0, 0, 0)
    lay.setAlignment(Qt.AlignCenter)
    lay.addWidget(glyph_label(code, color, glyph_size))
    return box


class Card(QFrame):
    def __init__(self, title=None, subtitle=None, glyph=None, parent=None):
        super().__init__(parent)
        self.setObjectName("Card")
        self._outer = QVBoxLayout(self)
        self._outer.setContentsMargins(18, 16, 18, 16)
        self._outer.setSpacing(12)
        self.header = None
        self._header_extra = None
        if title:
            row = QHBoxLayout()
            row.setSpacing(10)
            if glyph:
                row.addWidget(icon_badge(glyph), 0, Qt.AlignTop)
            title_box = QVBoxLayout()
            title_box.setContentsMargins(0, 0, 0, 0)
            title_box.setSpacing(2)
            self.header = QLabel(title)
            self.header.setObjectName("CardTitle")
            title_box.addWidget(self.header)
            if subtitle:
                sub = QLabel(subtitle)
                sub.setObjectName("CardSub")
                sub.setWordWrap(True)
                title_box.addWidget(sub)
            row.addLayout(title_box, 1)
            self._header_row = row
            self._outer.addLayout(row)
        else:
            self._header_row = None
        self.content = QVBoxLayout()
        self.content.setSpacing(10)
        self.content.setAlignment(Qt.AlignTop)
        self._outer.addLayout(self.content, 1)

    def add(self, widget, stretch=0):
        self.content.addWidget(widget, stretch)
        return widget

    def add_layout(self, layout):
        self.content.addLayout(layout)

    def add_header_widget(self, widget):
        if self._header_row is not None:
            self._header_row.addWidget(widget, 0, Qt.AlignVCenter)

    def add_stretch(self):
        self.content.addStretch(1)


class StatTile(QFrame):
    def __init__(self, caption, value="--", glyph=None, accent=None, parent=None):
        super().__init__(parent)
        self.setObjectName("Tile")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(14, 12, 14, 12)
        lay.setSpacing(6)
        head = QHBoxLayout()
        head.setSpacing(7)
        if glyph:
            head.addWidget(icon_badge(glyph, accent, 22, 13))
        self.cap = QLabel(caption)
        self.cap.setObjectName("StatCap")
        head.addWidget(self.cap)
        head.addStretch(1)
        lay.addLayout(head)
        self.value = QLabel(value)
        self.value.setObjectName("StatValue")
        lay.addWidget(self.value)

    def set(self, text):
        self.value.setText(str(text))

    def set_value(self, text):
        self.set(text)


class Badge(QLabel):
    def __init__(self, text="--", parent=None):
        super().__init__(text, parent)
        self.setObjectName("Badge")
        self.setAlignment(Qt.AlignCenter)
        self.setSizePolicy(QSizePolicy.Maximum, QSizePolicy.Fixed)

    def state(self, s):
        self.setProperty("state", s)
        self.style().unpolish(self)
        self.style().polish(self)

    def set_state(self, text, state=""):
        self.setText(str(text))
        self.state(state)


class InfoBanner(QFrame):
    """行内语义提示条（info / ok / warn / bad）。"""

    def __init__(self, text="", state="info", parent=None):
        super().__init__(parent)
        self.setObjectName("InfoBanner")
        lay = QHBoxLayout(self)
        lay.setContentsMargins(12, 8, 12, 8)
        lay.setSpacing(8)
        self.label = QLabel(text)
        self.label.setWordWrap(True)
        lay.addWidget(self.label, 1)
        self.set_state(text, state)

    def set_state(self, text, state="info"):
        self.label.setText(str(text))
        self.setProperty("state", state)
        self.style().unpolish(self)
        self.style().polish(self)


class CrosshairPreviewCanvas(QFrame):
    """第三方准星实时矢量预览画布（模拟深色游戏视野 + 中心刻度）。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMinimumSize(220, 180)
        self.setMaximumHeight(220)
        self._cfg: dict = {}

    def set_config(self, cfg: dict):
        self._cfg = dict(cfg or {})
        self.update()

    def paintEvent(self, _event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = self.rect().adjusted(1, 1, -1, -1)
        p.fillRect(r, QColor("#10171F"))
        # 细微战术网格背景
        p.setPen(QPen(QColor(255, 255, 255, 16), 1))
        step = 20
        for x in range(r.left() + step, r.right(), step):
            p.drawLine(x, r.top(), x, r.bottom())
        for y in range(r.top() + step, r.bottom(), step):
            p.drawLine(r.left(), y, r.right(), y)
        p.setPen(QPen(QColor("#263545"), 1))
        p.drawRoundedRect(r, 8, 8)

        cfg = self._cfg
        cx = r.center().x()
        cy = r.center().y()
        shape = str(cfg.get("shape") or "cross")
        length = int(cfg.get("length", 10))
        gap = int(cfg.get("gap", 5))
        thick = max(1, int(cfg.get("thickness", 2)))
        dot = max(0, int(cfg.get("dot_size", 0)))
        radius = max(2, int(cfg.get("circle_radius", 12)))
        outline = max(0, int(cfg.get("outline", 1)))
        spokes = max(1, int(cfg.get("spokes", 4)))
        alpha = max(0, min(255, int(cfg.get("alpha", 255))))
        col_raw = cfg.get("color") or [0, 255, 70]
        fg = QColor(int(col_raw[0]), int(col_raw[1]), int(col_raw[2]), alpha)
        bg = QColor(0, 0, 0, min(255, int(alpha * 0.9)))

        def draw_pass(color: QColor, extra: int):
            pen = QPen(color, thick + extra * 2)
            pen.setCapStyle(Qt.FlatCap)
            p.setPen(pen)
            p.setBrush(Qt.NoBrush)
            if shape == "cross":
                p.drawLine(QPointF(cx - gap - length, cy), QPointF(cx - gap, cy))
                p.drawLine(QPointF(cx + gap, cy), QPointF(cx + gap + length, cy))
                p.drawLine(QPointF(cx, cy - gap - length), QPointF(cx, cy - gap))
                p.drawLine(QPointF(cx, cy + gap), QPointF(cx, cy + gap + length))
            elif shape == "t":
                p.drawLine(QPointF(cx - gap - length, cy), QPointF(cx - gap, cy))
                p.drawLine(QPointF(cx + gap, cy), QPointF(cx + gap + length, cy))
                p.drawLine(QPointF(cx, cy + gap), QPointF(cx, cy + gap + length))
            elif shape == "circle":
                p.drawEllipse(QPointF(cx, cy), radius, radius)
            elif shape == "star":
                for i in range(spokes):
                    ang = -math.pi / 2 + (2 * math.pi * i / spokes)
                    dx, dy = math.cos(ang), math.sin(ang)
                    p.drawLine(
                        QPointF(cx + dx * gap, cy + dy * gap),
                        QPointF(cx + dx * (gap + length), cy + dy * (gap + length)),
                    )
            if shape == "dot" or dot > 0:
                d = max(2, dot if dot > 0 else thick + 2)
                p.setPen(Qt.NoPen)
                p.setBrush(color)
                p.drawEllipse(QPointF(cx, cy), d / 2.0 + extra, d / 2.0 + extra)

        if outline > 0:
            draw_pass(bg, outline)
        draw_pass(fg, 0)
        p.end()


class LogBox(QPlainTextEdit):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setReadOnly(True)
        self.setMaximumBlockCount(4000)
        self.setMinimumHeight(130)

    def line(self, text):
        self.appendPlainText(str(text))
        self._to_end()

    def append_line(self, text):
        self.line(text)

    def set_text(self, text):
        self.setPlainText(text or "")
        self._to_end()

    def _to_end(self):
        cursor = self.textCursor()
        cursor.movePosition(QTextCursor.End)
        self.setTextCursor(cursor)

    def clear_all(self):
        self.clear()


class Worker(QObject):
    log = Signal(str)
    progress = Signal(int, str)
    error = Signal(object)
    done = Signal(object)

    def __init__(self, fn, parent=None, quiet=False):
        super().__init__(parent)
        self.fn = fn
        self.quiet = bool(quiet)
        self._thread = None

    def start(self):
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def _run(self):
        if not self.quiet:
            try:
                import diagnostics
                diagnostics.record("后台任务开始 page=%s task=%s" % (
                    type(self.parent()).__name__, getattr(self.fn, "__name__", "?")))
            except Exception:
                pass
        try:
            result = self.fn(self)
        except Exception as exc:  # noqa: BLE001
            try:
                import diagnostics
                import traceback
                diagnostics.record("后台任务异常 " + traceback.format_exc())
            except Exception:
                pass
            self.log.emit("[错误] %r" % (exc,))
            self.error.emit(exc)
            result = None
        if not self.quiet:
            try:
                import diagnostics
                diagnostics.record("后台任务结束 page=%s task=%s" % (
                    type(self.parent()).__name__, getattr(self.fn, "__name__", "?")))
            except Exception:
                pass
        self.done.emit(result)


class Page(QWidget):
    """页面基类：后台任务统一从这里起。"""

    TITLE = ""

    def __init__(self, app, parent=None):
        super().__init__(parent)
        self.app = app
        self._workers = []

    def run(self, fn, on_done=None, log=None, progress=None, on_error=None, quiet=False):
        w = Worker(fn, self, quiet=quiet)
        if log is not None:
            w.log.connect(log)
        if progress is not None:
            w.progress.connect(progress)
        if on_error is not None:
            w.error.connect(on_error)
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

    def on_show(self):
        pass

    def on_hide(self):
        pass


class ScrollPage(Page):
    """带滚动容器的页面：统一企业级留白与响应式分栏。"""

    def __init__(self, app, parent=None):
        super().__init__(app, parent)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.NoFrame)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        self.body = QWidget()
        self.body.setObjectName("PageBody")
        self.root = QVBoxLayout(self.body)
        self.root.setContentsMargins(24, 20, 24, 24)
        self.root.setSpacing(14)
        self.scroll.setWidget(self.body)
        outer.addWidget(self.scroll)
        self._columns = []
        self.scroll.viewport().installEventFilter(self)

    def responsive_columns(self, min_width):
        layout = QHBoxLayout()
        layout.setSpacing(14)
        self._columns.append((layout, min_width))
        return layout

    def eventFilter(self, obj, event):
        if event.type() == QEvent.Resize and obj is self.scroll.viewport():
            for layout, min_width in self._columns:
                direction = (
                    QBoxLayout.LeftToRight
                    if event.size().width() >= min_width
                    else QBoxLayout.TopToBottom
                )
                if layout.direction() != direction:
                    layout.setDirection(direction)
        return super().eventFilter(obj, event)


def dim(text, small=False):
    lab = QLabel(text)
    lab.setObjectName("DimSmall" if small else "Dim")
    return lab


def hline():
    f = QFrame()
    f.setObjectName("HLine")
    f.setFixedHeight(1)
    return f


def page_header(title, subtitle=None, extra=None):
    box = QWidget()
    row = QHBoxLayout(box)
    row.setContentsMargins(0, 0, 0, 4)
    row.setSpacing(12)
    col = QVBoxLayout()
    col.setContentsMargins(0, 0, 0, 0)
    col.setSpacing(3)
    h1 = QLabel(title)
    h1.setObjectName("H1")
    col.addWidget(h1)
    if subtitle:
        sub = QLabel(subtitle)
        sub.setObjectName("Dim")
        sub.setWordWrap(True)
        col.addWidget(sub)
    row.addLayout(col, 1)
    if extra is not None:
        row.addWidget(extra, 0, Qt.AlignRight | Qt.AlignVCenter)
    return box
