"""Floating navigation material for the Qt Widgets window."""
import sys

from PySide6.QtCore import (QAbstractAnimation, QEasingCurve, QEvent, QObject, QPoint, QRect,
                            QRectF, QSettings, QSize, Qt, QTimer, QVariantAnimation, Signal)
from PySide6.QtGui import QColor, QLinearGradient, QPainter, QPainterPath, QPalette, QPen, QPixmap
from PySide6.QtWidgets import QApplication, QHBoxLayout, QWidget


class GlassPreferences(QObject):
    changed = Signal()

    def __init__(self, app):
        super().__init__(app)
        self._hints = app.styleHints()
        self._prefs = getattr(self._hints, "accessibility", lambda: None)()
        self._personalize = None
        if sys.platform == "win32":
            self._personalize = QSettings(
                r"HKEY_CURRENT_USER\Software\Microsoft\Windows\CurrentVersion\Themes\Personalize",
                QSettings.NativeFormat, self)
        self.opaque = False
        self.reduce_motion = False
        self.refresh()
        for key in ("contrastPreferenceChanged", "motionPreferenceChanged"):
            signal = getattr(self._prefs, key, None)
            if signal is not None:
                signal.connect(self.refresh)
        app.applicationStateChanged.connect(self.refresh)

    @classmethod
    def instance(cls):
        app = QApplication.instance()
        if not hasattr(app, "glass_preferences"):
            app.glass_preferences = cls(app)
        return app.glass_preferences

    def refresh(self, *_):
        contrast = getattr(self._prefs, "contrastPreference", lambda: None)()
        motion = getattr(self._prefs, "motionPreference", lambda: None)()
        transparency = self._personalize is None or self._personalize.value("EnableTransparency", 1, type=int)
        opaque = not transparency or getattr(contrast, "name", "") == "HighContrast"
        reduced = getattr(motion, "name", "") == "ReducedMotion"
        if (opaque, reduced) != (self.opaque, self.reduce_motion):
            self.opaque, self.reduce_motion = opaque, reduced
            self.changed.emit()


class GlassDock(QWidget):
    """Sample the sibling page stack so the dock never captures itself."""

    def __init__(self, stack):
        super().__init__(stack.parentWidget())
        self.stack = stack
        self.row = QHBoxLayout(self)
        self.row.setContentsMargins(17, 12, 17, 16)
        self.row.setSpacing(2)
        self._blur = QPixmap()
        self._sampling = False
        self._active = None
        self._sample_timer = QTimer(self, singleShot=True, interval=24)
        self._sample_timer.timeout.connect(self._sample)
        self._slide = QVariantAnimation(self, duration=210)
        self._slide.setEasingCurve(QEasingCurve.OutCubic)
        self._slide.valueChanged.connect(lambda _: self.update())
        self.prefs = GlassPreferences.instance()
        self.prefs.changed.connect(self._update_material)
        QApplication.instance().focusChanged.connect(self._reveal_focus)
        self.stack.installEventFilter(self)
        self.stack.currentChanged.connect(self._place)
        for index in range(self.stack.count()):
            page = self.stack.widget(index)
            page.body.installEventFilter(self)
            for bar in (page.scroll.verticalScrollBar(), page.scroll.horizontalScrollBar()):
                bar.valueChanged.connect(self.request_sample)
                bar.rangeChanged.connect(self.request_sample)

    def _update_material(self):
        if self.prefs.opaque:
            self._blur = QPixmap()
        if self.prefs.reduce_motion and self._active is not None:
            self._slide.stop()
        self.request_sample()
        self.update()

    def eventFilter(self, obj, event):
        if obj is self.stack and event.type() in (QEvent.Resize, QEvent.Move, QEvent.Show):
            self._place()
        elif event.type() == QEvent.LayoutRequest:
            self.request_sample()
        elif event.type() == QEvent.Paint and not self._sampling and self.isVisible():
            page = self.stack.currentWidget()
            if page and obj is page.body:
                area = QRect(obj.mapFromGlobal(self.mapToGlobal(QPoint())), self.size())
                if event.rect().intersects(area):
                    self.request_sample()
        return super().eventFilter(obj, event)

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() in (QEvent.FontChange, QEvent.StyleChange, QEvent.PaletteChange) and hasattr(self, "_slide"):
            self._place()

    def _place(self, *_):
        buttons = [self.row.itemAt(i).widget() for i in range(self.row.count())]
        full_width = self.sizeHint().width() + sum(b.full_text_extra_width() for b in buttons)
        compact = full_width > self.stack.width() - 16
        for button in buttons:
            button.set_compact(compact)
        self.row.activate()
        size = self.sizeHint()
        rect = self.stack.geometry()
        position = QPoint(rect.center().x() - size.width() // 2, rect.bottom() - size.height() - 7)
        if self.geometry() != QRect(position, size):
            self._slide.stop()
            self.setGeometry(QRect(position, size))
        self.row.activate()
        page = self.stack.currentWidget()
        if page is not None:
            margins = page.root.contentsMargins()
            clearance = size.height() + 22
            if margins.bottom() != clearance:
                margins.setBottom(clearance)
                page.root.setContentsMargins(margins)
        self.raise_()
        self.request_sample()

    def _reveal_focus(self, _old, widget):
        page = self.stack.currentWidget()
        if not widget or not page or not page.body.isAncestorOf(widget):
            return
        position = self.mapFromGlobal(widget.mapToGlobal(QPoint()))
        bounds = QRect(position, widget.size())
        if self.rect().intersects(bounds):
            bar = page.scroll.verticalScrollBar()
            bar.setValue(bar.value() + bounds.bottom() + 4)

    def select(self, button):
        if self._active is button:
            return
        start = self.selection_rect()
        self._active = button
        self._slide.stop()
        if not self.prefs.reduce_motion and not start.isEmpty() and self.isVisible():
            self._slide.setStartValue(start)
            self._slide.setEndValue(QRectF(button.geometry()))
            self._slide.start()
        self.update()

    def selection_rect(self):
        if self._slide.state() == QAbstractAnimation.Running:
            return self._slide.currentValue()
        return QRectF(self._active.geometry()) if self._active is not None else QRectF()

    def request_sample(self, *_):
        if not self.prefs.opaque and not self._sample_timer.isActive():
            self._sample_timer.start()

    def _sample(self):
        if self.prefs.opaque or not self.isVisible():
            return
        origin = self.stack.mapFromParent(self.pos())
        self._sampling = True
        try:
            shot = self.stack.grab(QRect(origin, self.size()))
        finally:
            self._sampling = False
        if not shot.isNull():
            # Downsample in logical pixels: the blur radius is stable at 100–200% DPI.
            small = QSize(max(2, self.width() // 10), max(2, self.height() // 10))
            blur = shot.scaled(small, Qt.IgnoreAspectRatio, Qt.SmoothTransformation)
            blur.setDevicePixelRatio(1)
            if self._blur.isNull() or blur.toImage() != self._blur.toImage():
                self._blur = blur
                self.update()

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform)
        rect = QRectF(self.rect()).adjusted(9, 5, -9, -9)
        radius = rect.height() / 2
        dark = self.palette().color(QPalette.Window).lightness() < 128
        path = QPainterPath()
        path.addRoundedRect(rect, radius, radius)
        p.setPen(Qt.NoPen)
        for offset in (6, 4, 2):
            spread = rect.adjusted(-offset, -offset / 2, offset, offset).translated(0, 2)
            p.setBrush(QColor(8, 28, 41, 10 if dark else 7))
            p.drawRoundedRect(spread, spread.height() / 2, spread.height() / 2)

        p.save()
        p.setClipPath(path)
        if self.prefs.opaque or self._blur.isNull():
            p.fillRect(rect, self.palette().color(QPalette.Base))
        else:
            # A slightly magnified perimeter bends the backdrop at the curved edge.
            p.drawPixmap(rect.adjusted(-12, -8, 12, 8), self._blur, QRectF(self._blur.rect()))
            core = rect.adjusted(3, 3, -3, -3)
            core_path = QPainterPath()
            core_path.addRoundedRect(core, core.height() / 2, core.height() / 2)
            p.save()
            p.setClipPath(core_path)
            p.drawPixmap(QRectF(self.rect()), self._blur, QRectF(self._blur.rect()))
            p.restore()
            wash = QLinearGradient(rect.topLeft(), rect.bottomLeft())
            if dark:
                wash.setColorAt(0, QColor(62, 77, 86, 210))
                wash.setColorAt(1, QColor(23, 34, 43, 218))
            else:
                wash.setColorAt(0, QColor(255, 255, 255, 211))
                wash.setColorAt(.53, QColor(233, 244, 248, 171))
                wash.setColorAt(1, QColor(210, 227, 232, 201))
            p.fillRect(rect, wash)
        p.restore()

        rim = QLinearGradient(rect.topLeft(), rect.bottomRight())
        rim.setColorAt(0, QColor(255, 255, 255, 170 if dark else 255))
        rim.setColorAt(.48, QColor(134, 162, 173, 130))
        rim.setColorAt(.75, QColor(255, 255, 255, 184))
        rim.setColorAt(1, QColor(132, 155, 163, 130))
        p.setBrush(Qt.NoBrush)
        p.setPen(QPen(self.palette().color(QPalette.WindowText), 1.5) if self.prefs.opaque else QPen(rim, 1.3))
        p.drawPath(path)

        active = self.selection_rect().adjusted(.7, .7, -.7, -.7)
        if not active.isEmpty():
            p.setBrush(self.palette().color(QPalette.Highlight))
            p.setPen(QPen(self.palette().color(QPalette.Link) if self.prefs.opaque else
                          QColor(145, 189, 191, 140 if dark else 130), 1))
            p.drawRoundedRect(active, active.height() / 2, active.height() / 2)
