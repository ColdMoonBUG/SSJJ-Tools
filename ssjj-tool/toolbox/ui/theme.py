# -*- coding: utf-8 -*-
"""企业级桌面工具箱设计系统：语义色彩令牌、排版层级、侧栏导航与统一控件样式。"""
from __future__ import annotations

import os
import sys
from pathlib import Path
from string import Template

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QFont, QPalette


def artwork_dir() -> Path:
    if hasattr(sys, "_MEIPASS"):
        return Path(sys._MEIPASS) / "toolbox" / "data"
    return Path(__file__).resolve().parents[1] / "data"


LIGHT = dict(
    canvas="#F3F6F9",
    sidebar="#EAEFF4",
    topbar="#FFFFFF",
    surface="#FFFFFF",
    inset="#F7F9FB",
    text="#0F172A",
    secondary="#334155",
    muted="#64748B",
    line="#DCE4EC",
    control_line="#C4D0DC",
    hover="#E2EBF2",
    selected="#D4EFEF",
    nav_active_bg="#DCEFEF",
    accent="#0B6E72",
    primary="#0B6E72",
    primary_hover="#08595C",
    on_primary="#FFFFFF",
    success="#15803D",
    success_bg="#DCFCE7",
    warning="#B45309",
    warning_bg="#FEF3C7",
    danger="#BE123C",
    danger_bg="#FFE4E6",
    info="#0369A1",
    info_bg="#E0F2FE",
    disabled="#94A3B8",
)

DARK = dict(
    canvas="#0C1116",
    sidebar="#10171F",
    topbar="#121A23",
    surface="#16202B",
    inset="#101821",
    text="#F1F5F9",
    secondary="#CBD5E1",
    muted="#8FA3B8",
    line="#243242",
    control_line="#35485D",
    hover="#1D2A38",
    selected="#133A3F",
    nav_active_bg="#14373C",
    accent="#2DD4BF",
    primary="#14B8A6",
    primary_hover="#2DD4BF",
    on_primary="#052427",
    success="#4ADE80",
    success_bg="#123524",
    warning="#FBBF24",
    warning_bg="#3C2A12",
    danger="#FB7185",
    danger_bg="#3E1823",
    info="#38BDF8",
    info_bg="#102C42",
    disabled="#64748B",
)

# 兼容色常量
ACCENT = LIGHT["accent"]
ACCENT2 = "#3B82F6"
TEXT, TEXT2, TEXT3 = (LIGHT[k] for k in ("text", "secondary", "muted"))
OK, WARN, BAD = (LIGHT[k] for k in ("success", "warning", "danger"))

QSS = Template("""
QWidget#Shell, QStackedWidget#Pages, QDialog, QMessageBox {
    background: $canvas;
    color: $text;
}
QLabel { background: transparent; color: $text; }

/* ---------------- 左侧企业级导航栏 */
QFrame#Sidebar {
    background: $sidebar;
    border: none;
    border-right: 1px solid $line;
}
QLabel#AppTitle { color: $text; font-size: ${title_size}pt; font-weight: 700; }
QLabel#VersionTag {
    color: $accent; background: $nav_active_bg;
    border-radius: 5px; padding: 2px 6px;
    font-size: ${xs}pt; font-weight: 700;
}
QLabel#NavSection {
    color: $muted; font-size: ${xs}pt; font-weight: 700;
    padding: 8px 10px 3px 10px;
}
QPushButton#SideNav {
    color: $secondary; background: transparent;
    border: none; border-left: 3px solid transparent;
    border-radius: 7px; padding: 7px 12px;
    text-align: left; font-size: ${body}pt; font-weight: 500;
    min-height: 22px;
}
QPushButton#SideNav:hover:!checked {
    background: $hover; color: $text;
}
QPushButton#SideNav:checked {
    background: $nav_active_bg; color: $accent;
    border-left: 3px solid $accent; font-weight: 700;
}

/* ---------------- 顶部栏 & 底部状态栏 */
QFrame#TopBar {
    background: $topbar;
    border: none;
    border-bottom: 1px solid $line;
}
QLabel#TopPageTitle { color: $text; font-size: ${title_size}pt; font-weight: 700; }
QLabel#TopCategory {
    color: $muted; background: $inset; border: 1px solid $line;
    border-radius: 5px; padding: 2px 7px; font-size: ${xs}pt; font-weight: 600;
}
QFrame#StatusBar {
    background: $topbar;
    border: none;
    border-top: 1px solid $line;
}
QLabel#SideSub, QLabel#DimSmall, QLabel#CardSub {
    color: $muted; font-size: ${small}pt;
}
QLabel#Dim { color: $secondary; }
QLabel#H1 { color: $text; font-size: ${heading}pt; font-weight: 700; }
QLabel#H2, QLabel#CardTitle { color: $text; font-size: ${title_size}pt; font-weight: 600; }
QLabel#StatCap { color: $muted; font-size: ${small}pt; font-weight: 600; }
QLabel#StatValue { color: $text; font-size: ${value_size}pt; font-weight: 700; }
QLabel#Glyph { color: $accent; }
QLabel#Dot { color: $muted; font-size: 9pt; }
QLabel#Dot[state="ok"] { color: $success; }
QLabel#Dot[state="warn"] { color: $warning; }
QLabel#Dot[state="bad"] { color: $danger; }

/* ---------------- 卡片、指标块与提示条 */
QFrame#Card, QFrame#Tile {
    background: $surface;
    border: 1px solid $line;
    border-radius: 12px;
}
QFrame#IconBadge { background: $inset; border: 1px solid $line; border-radius: 7px; }
QFrame#HLine, QFrame#StatusDivider { background: $line; border: none; }

QLabel#Badge {
    color: $secondary; background: $inset; border: 1px solid $line;
    border-radius: 6px; padding: 3px 9px; font-size: ${small}pt; font-weight: 600;
}
QLabel#Badge[state="ok"] { color: $success; background: $success_bg; border-color: transparent; }
QLabel#Badge[state="warn"] { color: $warning; background: $warning_bg; border-color: transparent; }
QLabel#Badge[state="bad"] { color: $danger; background: $danger_bg; border-color: transparent; }
QLabel#Badge[state="info"] { color: $info; background: $info_bg; border-color: transparent; }

QFrame#InfoBanner {
    background: $info_bg; border: 1px solid $line;
    border-left: 3px solid $info; border-radius: 8px;
}
QFrame#InfoBanner[state="warn"] { background: $warning_bg; border-left-color: $warning; }
QFrame#InfoBanner[state="ok"] { background: $success_bg; border-left-color: $success; }
QFrame#InfoBanner[state="bad"] { background: $danger_bg; border-left-color: $danger; }

QLabel#ToastBar {
    background: $surface; color: $text;
    border-top: 1px solid $line; border-left: 4px solid $accent;
    padding: 8px 18px; font-weight: 600;
}

/* ---------------- 按钮规范 */
QPushButton {
    background: $inset; color: $text; border: 1px solid $control_line;
    border-radius: 8px; padding: 6px 14px; min-height: 20px; font-weight: 500;
}
QPushButton:hover { background: $hover; border-color: $accent; }
QPushButton:pressed { background: $selected; }
QPushButton#Primary {
    color: $on_primary; background: $primary; border-color: $primary; font-weight: 600;
}
QPushButton#Primary:hover { background: $primary_hover; border-color: $primary_hover; }
QPushButton#Danger { color: $danger; border-color: $line; background: $inset; }
QPushButton#Danger:hover { background: $danger_bg; border-color: $danger; }
QPushButton#Chip { padding: 3px 10px; border-radius: 6px; font-size: ${small}pt; }
QPushButton:focus, QPushButton#Danger:focus { border-color: $accent; }
QPushButton#Primary:focus { border: 2px solid $text; }
QPushButton:disabled, QPushButton#Primary:disabled, QPushButton#Danger:disabled {
    background: $inset; color: $disabled; border-color: $line;
}

/* ---------------- 仪表盘 Hero 横幅 */
QFrame#LaunchPanel {
    background: qlineargradient(x1:0, y1:0, x2:1, y2:1, stop:0 #0F202B, stop:0.6 #12343D, stop:1 #0B252E);
    border: 1px solid #1E444D; border-radius: 14px;
}
QLabel#LaunchTitle { font-size: ${display}pt; font-weight: 700; color: #FFFFFF; }
QLabel#LaunchContext { color: #CBDCE2; font-size: ${body}pt; }
QLabel#LaunchCaption { color: #5EEAD4; font-size: ${small}pt; font-weight: 700; }
QFrame#LaunchPanel QPushButton {
    background: rgba(255, 255, 255, 26); color: #F1F5F9;
    border: 1px solid rgba(255, 255, 255, 65); border-radius: 9px; padding: 7px 16px;
}
QFrame#LaunchPanel QPushButton:hover { background: rgba(255, 255, 255, 45); }
QFrame#LaunchPanel QPushButton#Primary {
    background: #2DD4BF; color: #05262A; border-color: #5EEAD4; font-weight: 700;
}
QFrame#LaunchPanel QPushButton#Primary:hover { background: #5EEAD4; }
QFrame#LaunchPanel QPushButton:disabled {
    background: rgba(148, 163, 184, 40); color: #94A3B8; border-color: rgba(148, 163, 184, 50);
}

/* ---------------- 选项卡（统一多视图页面） */
QTabWidget#EnterpriseTabs::pane {
    border: none; background: transparent; margin-top: 8px;
}
QTabBar::tab {
    background: transparent; color: $muted;
    border: none; border-bottom: 2px solid transparent;
    padding: 8px 18px; margin-right: 4px; font-weight: 600;
}
QTabBar::tab:hover { color: $text; }
QTabBar::tab:selected { color: $accent; border-bottom: 2px solid $accent; }

/* ---------------- 输入、下拉、表格与滚动条 */
QLineEdit, QComboBox, QSpinBox {
    color: $text; background: $inset; border: 1px solid $control_line;
    border-radius: 7px; min-height: 24px; padding: 4px 10px;
}
QComboBox, QSpinBox { padding-right: 20px; }
QComboBox::drop-down { width: 24px; border: none; }
QComboBox::down-arrow { image: url("${artwork}/chevron-down.svg"); width: 12px; height: 12px; }
QComboBox QLineEdit { border: none; padding: 0; min-height: 0; }
QLineEdit:focus, QComboBox:focus, QSpinBox:focus,
QPlainTextEdit:focus, QListWidget:focus, QTableWidget:focus { border: 1px solid $accent; }
QLineEdit:disabled, QComboBox:disabled, QSpinBox:disabled { color: $disabled; background: $inset; }

QCheckBox { spacing: 8px; padding: 3px; color: $text; }
QPlainTextEdit, QTextEdit, QListWidget, QTableWidget {
    background: $inset; color: $text; border: 1px solid $line; border-radius: 8px;
    selection-background-color: $selected; selection-color: $text;
}
QPlainTextEdit, QTextEdit {
    padding: 8px; font-family: "Cascadia Mono", Consolas, "Microsoft YaHei UI";
    font-size: ${small}pt;
}
QTableWidget { gridline-color: $line; alternate-background-color: $surface; }
QHeaderView::section {
    background: $surface; color: $secondary; padding: 6px 8px;
    border: none; border-bottom: 1px solid $line; font-size: ${small}pt; font-weight: 600;
}
QProgressBar {
    background: $inset; color: transparent; border: 1px solid $line;
    border-radius: 5px; max-height: 8px;
}
QProgressBar::chunk { background: $primary; border-radius: 4px; }
QScrollArea, QScrollArea > QWidget > QWidget, QWidget#PageBody { background: transparent; border: none; }
QScrollBar:vertical { background: transparent; width: 9px; margin: 2px; }
QScrollBar::handle:vertical { background: $control_line; border-radius: 4px; min-height: 28px; }
QScrollBar::handle:vertical:hover { background: $muted; }
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0; }
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical { background: transparent; }
QToolTip { background: $surface; color: $text; border: 1px solid $control_line; padding: 5px 8px; border-radius: 6px; }
""")


def _override_path() -> Path:
    base = Path(os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")) / "ssjj-toolbox"
    try:
        base.mkdir(parents=True, exist_ok=True)
    except Exception:
        pass
    return base / "theme.txt"


def get_scheme_override() -> str:
    try:
        return _override_path().read_text(encoding="utf-8").strip().lower()
    except Exception:
        return ""


def set_scheme_override(value: str) -> None:
    try:
        _override_path().write_text(value or "", encoding="utf-8")
    except Exception:
        pass


def _apply_scheme(app, scheme) -> None:
    _ov = get_scheme_override()
    if _ov == "dark":
        scheme = Qt.ColorScheme.Dark
    elif _ov == "light":
        scheme = Qt.ColorScheme.Light
    colors = DARK if scheme == Qt.ColorScheme.Dark else LIGHT
    palette = QPalette(app.style().standardPalette())
    roles = {
        "Window": "canvas",
        "WindowText": "text",
        "Base": "surface",
        "AlternateBase": "inset",
        "Text": "text",
        "Button": "surface",
        "ButtonText": "text",
        "PlaceholderText": "muted",
        "Highlight": "selected",
        "HighlightedText": "text",
        "Link": "accent",
        "ToolTipBase": "surface",
        "ToolTipText": "text",
    }
    for role, token in roles.items():
        palette.setColor(getattr(QPalette.ColorRole, role), QColor(colors[token]))
    for role in (QPalette.Text, QPalette.ButtonText, QPalette.WindowText):
        palette.setColor(QPalette.Disabled, role, QColor(colors["disabled"]))
    app.setPalette(palette)
    base = max(10.0, app.font().pointSizeF())
    app.setStyleSheet(
        QSS.substitute(
            colors,
            artwork=artwork_dir().as_posix(),
            xs=round(base * 0.82, 1),
            small=round(base * 0.88, 1),
            body=round(base * 0.96, 1),
            title_size=round(base * 1.12, 1),
            value_size=round(base * 1.4, 1),
            heading=round(base * 1.55, 1),
            display=round(base * 2.15, 1),
        )
    )


def apply_theme(app) -> None:
    app.setStyle("Fusion")
    font = app.font()
    font.setHintingPreference(QFont.PreferNoHinting)
    font.setPointSizeF(max(10.0, min(10.5, font.pointSizeF() if font.pointSizeF() > 0 else 10.0)))
    app.setFont(font)
    hints = app.styleHints()
    _apply_scheme(app, hints.colorScheme())
    hints.colorSchemeChanged.connect(lambda scheme: _apply_scheme(app, scheme))
