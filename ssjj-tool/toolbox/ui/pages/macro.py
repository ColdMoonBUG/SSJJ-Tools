# -*- coding: utf-8 -*-
"""宏功能页：瞬狙 / 连跳 功能开关 + 热键修改 + 触发模式。

界面只保留：总开关、每个功能的热键（可改）、触发模式（按下触发一次 / 按下触发循环 / 长按循环）与开关；
底层的宏引擎（macro_engine.dll）、内置宏定义与游戏内输入桥保持原样。
"""
from __future__ import annotations

from PySide6.QtCore import QEvent, QObject, QPointF, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QPainter, QPalette, QPen
from PySide6.QtWidgets import (
    QAbstractButton,
    QComboBox,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from core import lifecycle
import macro_engine as me
from ui.widgets import Badge, Card, InfoBanner, ScrollPage, dim, hline, page_header

_LIFECYCLE_REGISTERED = False

# 默认热键与触发模式（可在页面上修改并持久化）
STOP_VK = 0x1B  # Esc，急停（固定）
FEATURE_DEFAULTS = {
    "quickscope": {"vk": 0x76, "mods": 0, "mode": me.MODE_ONCE},  # F7
    "bhop": {"vk": 0x75, "mods": 0, "mode": me.MODE_HOLD},        # F6
}

# 触发模式（引擎 MODE_*）在页面上的文案
MODE_UI_LABELS = {
    me.MODE_ONCE: "按下触发一次",
    me.MODE_TOGGLE: "按下触发循环",
    me.MODE_HOLD: "长按循环",
}
MODE_ORDER = (me.MODE_ONCE, me.MODE_TOGGLE, me.MODE_HOLD)

MACRO_ID_QUICKSCOPE = 1
MACRO_ID_BHOP = 2


class _Bridge(QObject):
    """Thread-safe signal bridge from C++ DLL dispatcher thread to Qt GUI thread."""

    engine_event = Signal(int, int, int)


def _qt_key_to_vk(event) -> int:
    """Qt 按键事件 -> Win32 虚拟键码（与 macro_engine 的 _VK_NAMES 一致）。"""
    key = event.key()
    if Qt.Key_A <= key <= Qt.Key_Z:
        return int(key)                      # 0x41..0x5A
    if Qt.Key_0 <= key <= Qt.Key_9:
        return int(key)                      # 0x30..0x39
    if Qt.Key_F1 <= key <= Qt.Key_F24:
        return 0x70 + (int(key) - int(Qt.Key_F1))
    table = {
        Qt.Key_Space: 0x20,
        Qt.Key_Tab: 0x09,
        Qt.Key_Backtab: 0x09,
        Qt.Key_Return: 0x0D,
        Qt.Key_Enter: 0x0D,
        Qt.Key_Backspace: 0x08,
        Qt.Key_Insert: 0x2D,
        Qt.Key_Delete: 0x2E,
        Qt.Key_Home: 0x24,
        Qt.Key_End: 0x23,
        Qt.Key_PageUp: 0x21,
        Qt.Key_PageDown: 0x22,
        Qt.Key_Left: 0x25,
        Qt.Key_Up: 0x26,
        Qt.Key_Right: 0x27,
        Qt.Key_Down: 0x28,
        Qt.Key_CapsLock: 0x14,
        Qt.Key_NumLock: 0x90,
        Qt.Key_ScrollLock: 0x91,
        Qt.Key_Pause: 0x13,
        Qt.Key_Print: 0x2C,
        Qt.Key_Menu: 0x5D,
        Qt.Key_Semicolon: 0xBA,
        Qt.Key_Equal: 0xBB,
        Qt.Key_Comma: 0xBC,
        Qt.Key_Minus: 0xBD,
        Qt.Key_Period: 0xBE,
        Qt.Key_Slash: 0xBF,
        Qt.Key_QuoteLeft: 0xC0,
        Qt.Key_BracketLeft: 0xDB,
        Qt.Key_Backslash: 0xDC,
        Qt.Key_BracketRight: 0xDD,
        Qt.Key_Apostrophe: 0xDE,
    }
    return int(table.get(key, 0))


class HotkeyCaptureButton(QPushButton):
    """点击后进入录制状态，按下任意键（可带 Ctrl/Shift/Alt）即绑定；Esc 取消。"""

    hotkey_changed = Signal(int, int)

    def __init__(self, vk: int = 0, mods: int = 0, parent=None):
        super().__init__(parent)
        self._vk = int(vk or 0)
        self._mods = int(mods or 0)
        self._capturing = False
        self._swallow_click = False
        self.setFocusPolicy(Qt.StrongFocus)
        self.setMinimumWidth(132)
        self.setToolTip("点击后按下新热键；Esc 取消")
        self.clicked.connect(self._on_clicked)
        self._refresh_text()

    def hotkey(self) -> tuple[int, int]:
        return self._vk, self._mods

    def set_hotkey(self, vk: int, mods: int = 0) -> None:
        self._vk = int(vk or 0)
        self._mods = int(mods or 0)
        self._capturing = False
        self._refresh_text()

    def _refresh_text(self) -> None:
        self.setText("请按下新热键…" if self._capturing else me.format_hotkey(self._vk, self._mods))

    def _on_clicked(self, _checked: bool = False) -> None:
        if self._swallow_click:
            self._swallow_click = False
            return
        self._capturing = not self._capturing
        if self._capturing:
            self.setFocus(Qt.OtherFocusReason)
        self._refresh_text()

    def focusOutEvent(self, event) -> None:
        if self._capturing:
            self._capturing = False
            self._refresh_text()
        super().focusOutEvent(event)

    def keyPressEvent(self, event) -> None:
        if not self._capturing:
            super().keyPressEvent(event)
            return
        key = event.key()
        if key == Qt.Key_Escape:
            self._capturing = False
            self._refresh_text()
            event.accept()
            return
        # 单独的修饰键 / 锁定键不构成热键，等待主键
        if key in (
            Qt.Key_Shift, Qt.Key_Control, Qt.Key_Alt, Qt.Key_Meta, Qt.Key_AltGr,
            Qt.Key_CapsLock, Qt.Key_NumLock, Qt.Key_ScrollLock, Qt.Key_unknown,
        ):
            event.accept()
            return
        vk = _qt_key_to_vk(event)
        if not vk:
            event.accept()
            return
        mods = 0
        m = event.modifiers()
        if m & Qt.ControlModifier:
            mods |= me.MOD_BIT_CTRL
        if m & Qt.ShiftModifier:
            mods |= me.MOD_BIT_SHIFT
        if m & Qt.AltModifier:
            mods |= me.MOD_BIT_ALT
        if m & Qt.MetaModifier:
            mods |= me.MOD_BIT_WIN
        # Space/Enter 会触发按钮自身的 clicked，吞掉紧随其后的那一次点击。
        self._swallow_click = key in (Qt.Key_Space, Qt.Key_Return, Qt.Key_Enter)
        self._capturing = False
        self._vk, self._mods = vk, mods
        self._refresh_text()
        self.hotkey_changed.emit(vk, mods)
        event.accept()


class _Switch(QAbstractButton):
    """自绘开关：颜色取自当前调色板，亮/暗主题切换时自动重绘。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setCheckable(True)
        self.setCursor(Qt.PointingHandCursor)
        self.setFixedSize(52, 28)
        self.setFocusPolicy(Qt.StrongFocus)

    def sizeHint(self) -> QSize:
        return QSize(52, 28)

    def changeEvent(self, event) -> None:
        if event.type() in (QEvent.PaletteChange, QEvent.EnabledChange):
            self.update()
        super().changeEvent(event)

    def paintEvent(self, event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        w, h = float(self.width()), float(self.height())
        r = h / 2.0
        pal = self.palette()
        accent = pal.color(QPalette.Link)
        text_col = pal.color(QPalette.WindowText)
        off_track = QColor(text_col)
        off_track.setAlpha(70)
        knob = QColor(255, 255, 255, 242)

        p.setOpacity(1.0 if self.isEnabled() else 0.4)
        p.setPen(Qt.NoPen)
        p.setBrush(accent if self.isChecked() else off_track)
        p.drawRoundedRect(QRectF(0.0, 0.0, w, h), r, r)

        knob_r = r - 3.5
        cx = (w - r) if self.isChecked() else r
        p.setBrush(knob)
        p.drawEllipse(QPointF(cx, h / 2.0), knob_r, knob_r)

        if self.hasFocus():
            p.setOpacity(0.9)
            p.setBrush(Qt.NoBrush)
            p.setPen(QPen(accent, 1.5))
            p.drawRoundedRect(QRectF(1.0, 1.0, w - 2.0, h - 2.0), r - 1.0, r - 1.0)
        p.end()


class _FeatureRow(QWidget):
    """一行功能：标题 + 触发键提示 + 说明 + 右侧控件区（热键/模式）+ 开关。"""

    def __init__(self, title: str, desc: str, hint: str = "", parent=None):
        super().__init__(parent)
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 2, 0, 2)
        row.setSpacing(14)

        col = QVBoxLayout()
        col.setContentsMargins(0, 0, 0, 0)
        col.setSpacing(4)
        head = QHBoxLayout()
        head.setSpacing(8)
        self.title = QLabel(title)
        self.title.setStyleSheet("font-size: 11pt; font-weight: 700;")
        head.addWidget(self.title)
        if hint:
            head.addWidget(dim(hint, small=True))
        head.addStretch(1)
        col.addLayout(head)
        d = dim(desc, small=True)
        d.setWordWrap(True)
        col.addWidget(d)
        row.addLayout(col, 1)

        self.controls = QHBoxLayout()
        self.controls.setSpacing(8)
        row.addLayout(self.controls, 0)

        self.switch = _Switch()
        row.addWidget(self.switch, 0, Qt.AlignVCenter)


class MacroPage(ScrollPage):
    TITLE = "宏功能"

    def __init__(self, app):
        super().__init__(app)
        global _LIFECYCLE_REGISTERED
        if not _LIFECYCLE_REGISTERED:
            lifecycle.register("macro_engine", on_stop=me.shutdown_client, order=25)
            _LIFECYCLE_REGISTERED = True

        self._store = me.MacroStore()
        self.cfg = self._store.load()
        self._client = me.get_client()
        self._bridge = _Bridge(self)
        self._bridge.engine_event.connect(self._on_engine_event)
        self._engine_ready = False
        self._bridge_online = False
        self._loading = False

        feat = self.cfg.get("features") if isinstance(self.cfg.get("features"), dict) else {}
        self._qs = self._load_feature(feat.get("quickscope"), FEATURE_DEFAULTS["quickscope"])
        self._bhop = self._load_feature(feat.get("bhop"), FEATURE_DEFAULTS["bhop"])
        self._master_on = bool(self.cfg.get("macro_enabled", False))

        self.badge = Badge("未启用")
        self.root.addWidget(page_header(
            "宏功能",
            "打开开关即可在游戏内使用对应宏：本机键鼠输入模拟，不读写游戏内存、不修改任何游戏数据。",
            extra=self.badge,
        ))

        self.banner = InfoBanner("宏功能待命：打开下方开关即可启用；点击热键按钮可改键。", "info")
        self.root.addWidget(self.banner)

        switch_card = Card("功能开关", "总开关控制引擎监听；打开任一功能会自动开启总开关。热键点击即可录制新按键。", glyph="\uE765")
        self.row_master = _FeatureRow(
            "启用宏功能",
            "总开关。关闭后停止监听并立即释放所有绑定；打开后只响应下方已开启的功能。",
            "Esc 急停",
        )
        self.row_master.switch.toggled.connect(self._on_master_toggled)
        switch_card.add(self.row_master)
        switch_card.add(hline())

        # ---- 瞬狙 ----
        self.row_qs = _FeatureRow(
            "瞬狙",
            "触发后执行：右键开镜 → 左键开火 → Q×2 快速切枪 → 收镜（4ms/1ms 精确节奏，500ms 间隔）。",
        )
        self.btn_qs_hotkey = HotkeyCaptureButton(self._qs["vk"], self._qs["mods"])
        self.btn_qs_hotkey.hotkey_changed.connect(self._on_qs_hotkey_changed)
        self.cb_qs_mode = QComboBox()
        self.cb_qs_mode.setToolTip("按下触发一次：按一次执行一遍；按下触发循环：按一下循环、再按一下停止；长按循环：按住才循环")
        for mid in MODE_ORDER:
            self.cb_qs_mode.addItem(MODE_UI_LABELS[mid], mid)
        self._set_combo_data(self.cb_qs_mode, self._qs["mode"])
        self.cb_qs_mode.currentIndexChanged.connect(self._on_qs_mode_changed)
        self.row_qs.controls.addWidget(self.btn_qs_hotkey)
        self.row_qs.controls.addWidget(self.cb_qs_mode)
        self.row_qs.switch.toggled.connect(self._on_quickscope_toggled)
        switch_card.add(self.row_qs)
        switch_card.add(hline())

        # ---- 连跳 ----
        self.row_bhop = _FeatureRow(
            "连跳",
            "循环起跳：接入游戏内输入桥时按落地状态同步；未接桥时按固定节奏连点空格。",
        )
        self.btn_bhop_hotkey = HotkeyCaptureButton(self._bhop["vk"], self._bhop["mods"])
        self.btn_bhop_hotkey.hotkey_changed.connect(self._on_bhop_hotkey_changed)
        self.cb_bhop_mode = QComboBox()
        self.cb_bhop_mode.setToolTip("按下触发循环：按一下开始循环、再按一下停止；长按循环：按住才循环")
        for mid in MODE_ORDER:
            self.cb_bhop_mode.addItem(MODE_UI_LABELS[mid], mid)
        self._set_combo_data(self.cb_bhop_mode, self._bhop["mode"])
        self.cb_bhop_mode.currentIndexChanged.connect(self._on_bhop_mode_changed)
        self.row_bhop.controls.addWidget(self.btn_bhop_hotkey)
        self.row_bhop.controls.addWidget(self.cb_bhop_mode)
        self.row_bhop.switch.toggled.connect(self._on_bhop_toggled)
        switch_card.add(self.row_bhop)

        status_card = Card("运行状态", "只读状态，无需设置。")
        self.lb_engine_state = dim("引擎：初始化中…", small=True)
        self.lb_bridge_state = dim("游戏内输入桥：未连接（回退 SendInput）", small=True)
        self.lb_trigger_state = dim("", small=True)
        for lb in (self.lb_engine_state, self.lb_bridge_state, self.lb_trigger_state):
            lb.setWordWrap(True)
            status_card.add(lb)
        self._refresh_trigger_label()

        cols = self.responsive_columns(900)
        left = QVBoxLayout()
        left.addWidget(switch_card)
        left.addStretch(1)
        cols.addLayout(left, 7)
        right = QVBoxLayout()
        right.addWidget(status_card)
        right.addStretch(1)
        cols.addLayout(right, 3)
        self.root.addLayout(cols, 1)

        self._poll_timer = QTimer(self)
        self._poll_timer.setInterval(500)
        self._poll_timer.timeout.connect(self._poll_status)

        self._init_engine()

    # ------------------------------------------------------------ 配置读写
    @staticmethod
    def _load_feature(raw, defaults: dict) -> dict:
        d = dict(defaults)
        d["enabled"] = False
        if isinstance(raw, dict):
            vk = int(raw.get("vk") or 0)
            if vk:
                d["vk"] = vk
            d["mods"] = int(raw.get("mods") or 0)
            mode = raw.get("mode")
            if mode in (me.MODE_ONCE, me.MODE_HOLD, me.MODE_TOGGLE):
                d["mode"] = int(mode)
            d["enabled"] = bool(raw.get("enabled", False))
        elif isinstance(raw, bool):
            # 兼容 v2.3.5 的 features: {"quickscope": true} 布尔格式
            d["enabled"] = raw
        return d

    @staticmethod
    def _set_combo_data(combo: QComboBox, data: int) -> None:
        idx = combo.findData(int(data))
        combo.blockSignals(True)
        combo.setCurrentIndex(idx if idx >= 0 else 0)
        combo.blockSignals(False)

    def _save(self) -> None:
        self.cfg["macro_enabled"] = bool(self._master_on)
        self.cfg["features"] = {
            "quickscope": {
                "enabled": bool(self._qs["enabled"]),
                "vk": int(self._qs["vk"]),
                "mods": int(self._qs["mods"]),
                "mode": int(self._qs["mode"]),
            },
            "bhop": {
                "enabled": bool(self._bhop["enabled"]),
                "vk": int(self._bhop["vk"]),
                "mods": int(self._bhop["mods"]),
                "mode": int(self._bhop["mode"]),
            },
        }
        self._store.save(self.cfg)

    def _hotkey_text(self, cfg: dict) -> str:
        return me.format_hotkey(int(cfg["vk"]), int(cfg["mods"]))

    def _mode_text(self, cfg: dict) -> str:
        return MODE_UI_LABELS.get(int(cfg["mode"]), str(cfg["mode"]))

    def _refresh_trigger_label(self) -> None:
        self.lb_trigger_state.setText(
            "当前配置：瞬狙 %s（%s） · 连跳 %s（%s） · 急停 %s"
            % (
                self._hotkey_text(self._qs), self._mode_text(self._qs),
                self._hotkey_text(self._bhop), self._mode_text(self._bhop),
                me.vk_to_name(STOP_VK),
            )
        )

    # ------------------------------------------------------------ 引擎生命周期
    def _init_engine(self) -> None:
        self._loading = True
        self._apply_control_states()
        if not self._client.available:
            self._engine_ready = False
            self.banner.set_state("未找到 macro_engine.dll，无法启用宏功能。", "bad")
            self._set_controls_enabled(False)
            self._loading = False
            self._poll_status()
            return
        ok = self._client.init(
            on_event=lambda et, mid, det: self._bridge.engine_event.emit(et, mid, det),
        )
        self._engine_ready = ok
        if not ok:
            self.banner.set_state(self._client.last_error or "宏引擎初始化失败", "bad")
            self._set_controls_enabled(False)
            self._loading = False
            self._poll_status()
            return
        # 启动命名管道服务端（游戏内注入的输入桥会自动连上来），不限定目标窗口，Esc 急停。
        self._client.set_peer("ssjj-macro-peer")
        self._client.set_target_window("", "")
        self._client.set_stop_hotkey(STOP_VK, 0)
        self._bridge_online = self._client.bridge_connected()
        self._loading = False
        self._sync_engine()
        self._poll_status()

    def on_show(self) -> None:
        self._poll_timer.start()
        self._poll_status()

    def on_hide(self) -> None:
        st = self._client.get_status()
        if not st.get("recording") and not st.get("playing"):
            self._poll_timer.stop()

    def _apply_control_states(self) -> None:
        for row, on in (
            (self.row_master, self._master_on),
            (self.row_qs, self._qs["enabled"]),
            (self.row_bhop, self._bhop["enabled"]),
        ):
            row.switch.blockSignals(True)
            row.switch.setChecked(on)
            row.switch.blockSignals(False)

    def _set_controls_enabled(self, enabled: bool) -> None:
        for row in (self.row_master, self.row_qs, self.row_bhop):
            row.switch.setEnabled(enabled)
        for w in (self.btn_qs_hotkey, self.cb_qs_mode, self.btn_bhop_hotkey, self.cb_bhop_mode):
            w.setEnabled(enabled)

    def _sync_engine(self) -> None:
        if not self._engine_ready:
            return
        macros = []
        if self._qs["enabled"]:
            m = me.build_quickscope_macro(
                trigger_vk=int(self._qs["vk"]), trigger_mods=int(self._qs["mods"]), mode=int(self._qs["mode"])
            )
            m["runtime_id"] = MACRO_ID_QUICKSCOPE
            macros.append(m)
        if self._bhop["enabled"]:
            m = me.build_bhop_macro(
                trigger_vk=int(self._bhop["vk"]), trigger_mods=int(self._bhop["mods"]), mode=int(self._bhop["mode"])
            )
            m["runtime_id"] = MACRO_ID_BHOP
            macros.append(m)
        self._client.sync_bindings(macros)
        self._client.set_enabled(bool(self._master_on))

    # ------------------------------------------------------------ 开关回调
    def _set_master_silent(self, on: bool) -> None:
        self._master_on = bool(on)
        self.row_master.switch.blockSignals(True)
        self.row_master.switch.setChecked(self._master_on)
        self.row_master.switch.blockSignals(False)

    def _on_master_toggled(self, on: bool) -> None:
        if self._loading:
            return
        self._master_on = bool(on)
        self._save()
        self._sync_engine()
        if on:
            self.banner.set_state("宏功能已启用：按已开启功能的触发键即可使用。", "ok")
        else:
            self.banner.set_state("宏功能已关闭：已停止监听并释放所有绑定。", "info")
        self._poll_status()

    def _on_quickscope_toggled(self, on: bool) -> None:
        if self._loading:
            return
        self._qs["enabled"] = bool(on)
        if on and not self._master_on:
            self._set_master_silent(True)
        self._save()
        self._sync_engine()
        self.banner.set_state(
            "「瞬狙」已开启：%s（%s）。" % (self._hotkey_text(self._qs), self._mode_text(self._qs)) if on
            else "「瞬狙」已关闭。",
            "ok" if on else "info",
        )
        self._poll_status()

    def _on_bhop_toggled(self, on: bool) -> None:
        if self._loading:
            return
        self._bhop["enabled"] = bool(on)
        if on and not self._master_on:
            self._set_master_silent(True)
        self._save()
        self._sync_engine()
        if on:
            self.banner.set_state(
                "「连跳」已开启：%s（%s）。" % (self._hotkey_text(self._bhop), self._mode_text(self._bhop)),
                "ok",
            )
        else:
            self.banner.set_state("「连跳」已关闭。", "info")
        self._poll_status()

    # ------------------------------------------------------------ 热键 / 触发模式
    def _apply_hotkey(self, key: str, vk: int, mods: int) -> bool:
        other_key = "bhop" if key == "quickscope" else "quickscope"
        other = self._bhop if other_key == "bhop" else self._qs
        if int(other["vk"]) == int(vk) and int(other["mods"]) == int(mods):
            name = "连跳" if other_key == "bhop" else "瞬狙"
            btn = self.btn_qs_hotkey if key == "quickscope" else self.btn_bhop_hotkey
            cur = self._qs if key == "quickscope" else self._bhop
            btn.set_hotkey(int(cur["vk"]), int(cur["mods"]))
            self.banner.set_state(
                "热键 %s 与「%s」冲突，请换一个按键。" % (me.format_hotkey(vk, mods), name), "warn"
            )
            return False
        cur = self._qs if key == "quickscope" else self._bhop
        cur["vk"] = int(vk)
        cur["mods"] = int(mods)
        self._save()
        self._sync_engine()
        self._refresh_trigger_label()
        self.banner.set_state(
            "「%s」热键已改为 %s。" % ("瞬狙" if key == "quickscope" else "连跳", self._hotkey_text(cur)), "ok"
        )
        self._poll_status()
        return True

    def _on_qs_hotkey_changed(self, vk: int, mods: int) -> None:
        if self._loading:
            return
        self._apply_hotkey("quickscope", vk, mods)

    def _on_bhop_hotkey_changed(self, vk: int, mods: int) -> None:
        if self._loading:
            return
        self._apply_hotkey("bhop", vk, mods)

    def _apply_mode(self, key: str, mode: int) -> None:
        cur = self._qs if key == "quickscope" else self._bhop
        cur["mode"] = int(mode)
        self._save()
        self._sync_engine()
        self._refresh_trigger_label()
        self.banner.set_state(
            "「%s」触发模式：%s。" % ("瞬狙" if key == "quickscope" else "连跳", self._mode_text(cur)), "ok"
        )
        self._poll_status()

    def _on_qs_mode_changed(self, _idx: int) -> None:
        if self._loading:
            return
        self._apply_mode("quickscope", int(self.cb_qs_mode.currentData()))

    def _on_bhop_mode_changed(self, _idx: int) -> None:
        if self._loading:
            return
        self._apply_mode("bhop", int(self.cb_bhop_mode.currentData()))

    # ------------------------------------------------------------ 事件与状态
    def _on_engine_event(self, evt_type: int, _macro_id: int, detail: int) -> None:
        if evt_type == me.EVT_SINK_STATE_CHANGED:
            self._bridge_online = bool(detail)
            self._refresh_bridge_label()
            if detail:
                self.banner.set_state("游戏内输入桥已连接：连跳按落地状态同步起跳。", "ok")
            else:
                self.banner.set_state("游戏内输入桥已断开：已自动回退 SendInput 投递。", "warn")

    def _refresh_bridge_label(self) -> None:
        if not self._engine_ready:
            self.lb_bridge_state.setText("游戏内输入桥：引擎未就绪")
        elif self._bridge_online:
            self.lb_bridge_state.setText("游戏内输入桥：已连接（连跳按落地状态同步）")
        else:
            self.lb_bridge_state.setText("游戏内输入桥：未连接（回退 SendInput，连跳按固定节奏）")

    def _poll_status(self) -> None:
        if not self._engine_ready:
            self.badge.set_state("不可用", "bad")
            self.lb_engine_state.setText("引擎：不可用（缺少 macro_engine.dll 或初始化失败）")
            self._refresh_bridge_label()
            return
        st = self._client.get_status()
        enabled = bool(st.get("enabled"))
        active = [
            name for name, cfg in (("瞬狙", self._qs), ("连跳", self._bhop)) if cfg["enabled"]
        ]
        if st.get("playing"):
            self.badge.set_state("执行中", "warn")
        elif enabled and active:
            self.badge.set_state("运行中", "ok")
        elif enabled:
            self.badge.set_state("监听中", "ok")
        else:
            self.badge.set_state("未启用", "")
        self.lb_engine_state.setText(
            "引擎：%s　·　已开启功能：%s"
            % ("已启用" if enabled else "已停用", "、".join(active) if active else "无")
        )
        self._bridge_online = self._client.bridge_connected()
        self._refresh_bridge_label()
