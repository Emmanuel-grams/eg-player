"""Dark, Resolve-inspired look: Fusion palette, stylesheet and icon-font helpers."""
from __future__ import annotations

from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QColor, QFont, QFontDatabase, QIcon, QPainter, QPalette, QPen, QPixmap
from PySide6.QtWidgets import QApplication, QStyle, QStyleOptionToolButton, QStylePainter, QToolButton

BG = "#151517"
PANEL = "#1d1d20"
PANEL_2 = "#242428"
BORDER = "#2f2f34"
TEXT = "#d8d8dc"
TEXT_DIM = "#8b8b93"
ACCENT = "#ff7a3d"
ACCENT_2 = "#3d8bff"
PLAYHEAD = "#ff4d3d"
VIDEO_CLIP = "#3b5f9a"
AUDIO_CLIP = "#2f7d56"
HIGH = False  # high contrast
_NAMES = ("BG", "PANEL", "PANEL_2", "BORDER", "TEXT", "TEXT_DIM", "ACCENT", "ACCENT_2", "PLAYHEAD")
_NORMAL = {k: globals()[k] for k in _NAMES}
_HIGH = {"BG": "#000000", "PANEL": "#000000", "PANEL_2": "#1c1c1c", "BORDER": "#d0d0d0", "TEXT": "#ffffff", "TEXT_DIM": "#f0f0f0",
         "ACCENT": "#ffd400", "ACCENT_2": "#6ec6ff", "PLAYHEAD": "#ffd400"}

# Segoe Fluent Icons (Win 11) / Segoe MDL2 Assets (Win 10) share these code points.
ICONS = {
    "play": "", "pause": "",
    "step_back": "", "step_fwd": "", "volume": "", "mute": "",
    "fullscreen": "", "unfullscreen": "", "zoom_in": "", "zoom_out": "",
    "camera": "", "cut": "", "delete": "", "undo": "", "redo": "",
    "export": "", "save": "", "open": "", "folder": "", "loop": "",
    "fit": "", "info": "", "add": "", "edit": "", "settings": "",
    "video": "", "grid": "", "pixel": "", "append": "", "insert": "",
    "speed": "", "mark_in": "", "mark_out": "", "playlist": "",
    "cloud": "", "broken": "", "library": "", "check": "",
    "close": "", "shuffle": "", "repeat": "", "repeat_one": "", "movie": "",
    "back": "", "cc": "", "replay": "",
    "note": "\uec4f", "saver": "\ue7f4", "star": "\ue734", "star_on": "\ue735", "later": "\ue823",
    "enhance": "", "mini": "", "chapters": "", "moon": "",
}

_icon_family: list[str] | None = None


def icon_families() -> list[str]:
    global _icon_family
    if _icon_family is None:
        fams = set(QFontDatabase.families())
        _icon_family = [f for f in ("Segoe Fluent Icons", "Segoe MDL2 Assets") if f in fams]
    return _icon_family


def icon_font(size: int = 12) -> QFont:
    f = QFont()
    fams = icon_families()
    if fams:
        f.setFamilies(fams)
    f.setPixelSize(size)
    return f


def icon_button(name: str, tooltip: str = "", size: int = 15, checkable: bool = False,
                text_fallback: str = "") -> QToolButton:
    b = QToolButton()
    if icon_families():
        b.setText(ICONS.get(name, "?"))
        b.setFont(icon_font(size))
    else:
        b.setText(text_fallback or name)
    b.setToolTip(tooltip)
    b.setCheckable(checkable)
    b.setAutoRaise(True)
    b.setFocusPolicy(b.focusPolicy().NoFocus)
    b.setProperty("iconbtn", True)
    return b


class _EdgeButton(QToolButton):
    """An arrow to a line: to the very start or end of the video. (The signs with a triangle mean another video.)"""

    def __init__(self, end: bool):
        super().__init__()
        self._end = end

    def paintEvent(self, _e):
        opt = QStyleOptionToolButton()
        self.initStyleOption(opt)
        opt.text = ""  # it's only there for the size
        p = QStylePainter(self)
        p.drawComplexControl(QStyle.CC_ToolButton, opt)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(QPen(QColor(TEXT), 1.25, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        p.translate(QPointF(self.rect().center()) + QPointF(0.5, 0.5))
        if not self._end:
            p.scale(-1, 1)
        p.drawLine(QPointF(6.5, -5.5), QPointF(6.5, 5.5))
        p.drawLine(QPointF(-6.5, 0), QPointF(3.5, 0))
        p.drawPolyline([QPointF(-0.2, -3.8), QPointF(3.6, 0), QPointF(-0.2, 3.8)])


def edge_button(end: bool, tooltip: str) -> QToolButton:
    b = _EdgeButton(end)
    b.setText(ICONS["step_fwd"] if icon_families() else ">|")
    b.setFont(icon_font(15))
    b.setToolTip(tooltip)
    b.setAutoRaise(True)
    b.setFocusPolicy(Qt.NoFocus)
    b.setProperty("iconbtn", True)
    return b


def glyph_icon(name: str, size: int = 16) -> QIcon:
    """An icon-font glyph as a QIcon (dim, and bright when selected), for tabs."""
    icon = QIcon()
    if not icon_families():
        return icon
    for mode, color in ((QIcon.Normal, TEXT_DIM), (QIcon.Selected, ACCENT)):
        pm = QPixmap(size * 3, size * 3)
        pm.fill(Qt.transparent)
        p = QPainter(pm)
        p.setRenderHint(QPainter.TextAntialiasing)
        p.setFont(icon_font(size * 3))
        p.setPen(QColor(color))
        p.drawText(pm.rect(), Qt.AlignCenter, ICONS[name])
        p.end()
        icon.addPixmap(pm, QIcon.Normal, QIcon.On if mode == QIcon.Selected else QIcon.Off)
    return icon


def set_button_icon(b: QToolButton, name: str) -> None:
    if icon_families():
        b.setText(ICONS.get(name, "?"))


def set_contrast(app: QApplication, high: bool) -> bool:
    """Returns whether anything changed."""
    global HIGH
    if high == HIGH:
        return False
    HIGH = high
    globals().update(_HIGH if high else _NORMAL)
    apply_theme(app)
    return True


def apply_theme(app: QApplication) -> None:
    app.setStyle("Fusion")
    pal = QPalette()
    c = QColor
    pal.setColor(QPalette.Window, c(BG))
    pal.setColor(QPalette.WindowText, c(TEXT))
    pal.setColor(QPalette.Base, c("#111113"))
    pal.setColor(QPalette.AlternateBase, c(PANEL))
    pal.setColor(QPalette.ToolTipBase, c(PANEL_2))
    pal.setColor(QPalette.ToolTipText, c(TEXT))
    pal.setColor(QPalette.Text, c(TEXT))
    pal.setColor(QPalette.Button, c(PANEL_2))
    pal.setColor(QPalette.ButtonText, c(TEXT))
    pal.setColor(QPalette.BrightText, c("#ffffff"))
    pal.setColor(QPalette.Highlight, c(ACCENT))
    pal.setColor(QPalette.HighlightedText, c("#111111"))
    pal.setColor(QPalette.Link, c(ACCENT_2))
    pal.setColor(QPalette.PlaceholderText, c(TEXT_DIM))
    for role in (QPalette.WindowText, QPalette.Text, QPalette.ButtonText):
        pal.setColor(QPalette.Disabled, role, c("#5a5a60"))
    app.setPalette(pal)
    f = app.font()
    f.setFamily("Segoe UI")
    f.setPointSizeF(9.0)
    app.setFont(f)
    app.setStyleSheet(stylesheet())


def stylesheet() -> str:
    return _base() + (_high() if HIGH else "")


def _base() -> str:
    return f"""
QMainWindow, QDialog {{ background: {BG}; }}
QWidget {{ color: {TEXT}; }}
QToolTip {{ background: {PANEL_2}; color: {TEXT}; border: 1px solid {BORDER}; padding: 4px; }}
QMenuBar {{ background: {BG}; border-bottom: 1px solid {BORDER}; }}
QMenuBar::item {{ padding: 4px 10px; background: transparent; }}
QMenuBar::item:selected {{ background: {PANEL_2}; }}
QMenu {{ background: {PANEL}; border: 1px solid {BORDER}; padding: 4px; }}
QMenu::item {{ padding: 5px 26px 5px 22px; border-radius: 3px; }}
QMenu::item:selected {{ background: {ACCENT}; color: #111; }}
QMenu::separator {{ height: 1px; background: {BORDER}; margin: 4px 6px; }}
QToolButton {{ border: 2px solid transparent; border-radius: 4px; padding: 2px 4px; background: transparent; }}
QToolButton:focus {{ border-color: {TEXT if not HIGH else ACCENT}; }}
QToolButton:hover {{ background: {PANEL_2}; }}
QToolButton:pressed {{ background: #34343a; }}
QToolButton:checked {{ background: #3a2a22; color: {ACCENT}; }}
QToolButton::menu-indicator {{ image: none; width: 0; }}
QPushButton {{ background: {PANEL_2}; border: 1px solid {BORDER}; border-radius: 4px; padding: 5px 14px; }}
QPushButton:hover {{ border-color: #4a4a52; }}
QPushButton:pressed {{ background: #2e2e34; }}
QPushButton:focus {{ border: 2px solid #f4f4f6; padding: 4px 13px; }}
QCheckBox:focus, QRadioButton:focus {{ color: #ffffff; text-decoration: underline; }}
QPushButton:default, QPushButton[accent="true"] {{ background: {ACCENT}; color: #141414; border: 1px solid {ACCENT}; font-weight: 600; }}
QPushButton:default:focus, QPushButton[accent="true"]:focus {{ border: 2px solid #ffffff; }}
QPushButton:disabled {{ color: #5a5a60; }}
QLineEdit, QSpinBox, QDoubleSpinBox, QComboBox, QPlainTextEdit {{
    background: #111113; border: 1px solid {BORDER}; border-radius: 4px; padding: 3px 6px;
    selection-background-color: {ACCENT}; selection-color: #111;
}}
QLineEdit:focus, QSpinBox:focus, QDoubleSpinBox:focus, QComboBox:focus {{ border-color: {ACCENT}; }}
QComboBox QAbstractItemView {{ background: {PANEL}; border: 1px solid {BORDER}; selection-background-color: {ACCENT}; }}
QSpinBox::up-button, QDoubleSpinBox::up-button, QSpinBox::down-button, QDoubleSpinBox::down-button {{ width: 14px; }}
QSlider::groove:horizontal {{ height: 4px; background: #34343a; border-radius: 2px; }}
QSlider::sub-page:horizontal {{ background: {ACCENT}; border-radius: 2px; }}
QSlider::handle:horizontal {{ background: #e6e6ea; width: 12px; height: 12px; margin: -4px 0; border-radius: 6px; }}
QSlider::handle:horizontal:hover {{ background: #ffffff; }}
QSlider::groove:vertical {{ width: 4px; background: #34343a; border-radius: 2px; }}
QSlider::add-page:vertical {{ background: {ACCENT}; border-radius: 2px; }}
QSlider::handle:vertical {{ background: #e6e6ea; width: 14px; height: 14px; margin: 0 -5px; border-radius: 7px; }}
QSlider::handle:vertical:hover {{ background: #ffffff; }}
QSlider::handle:vertical:focus {{ background: #ffffff; border: 2px solid {ACCENT}; }}
QSlider::handle:horizontal:focus {{ background: #ffffff; border: 2px solid {ACCENT}; width: 14px; height: 14px; margin: -7px 0; border-radius: 9px; }}
QGroupBox {{ border: 1px solid {BORDER}; border-radius: 6px; margin-top: 14px; padding: 8px 6px 6px 6px; }}
QGroupBox::title {{ subcontrol-origin: margin; left: 10px; padding: 0 4px; color: {TEXT_DIM}; }}
QSplitter::handle {{ background: {BG}; }}
QSplitter::handle:horizontal {{ width: 4px; }}
QSplitter::handle:vertical {{ height: 4px; }}
QSplitter::handle:hover {{ background: {ACCENT}; }}
QScrollBar:horizontal {{ height: 10px; background: transparent; }}
QScrollBar:vertical {{ width: 10px; background: transparent; }}
QScrollBar::handle {{ background: #3a3a40; border-radius: 4px; min-width: 24px; min-height: 24px; }}
QScrollBar::handle:hover {{ background: #4a4a52; }}
QScrollBar::add-line, QScrollBar::sub-line {{ width: 0; height: 0; }}
QScrollBar::add-page, QScrollBar::sub-page {{ background: transparent; }}
QListWidget {{ background: #111113; border: none; outline: none; }}
QListWidget::item {{ border-radius: 4px; padding: 4px; color: {TEXT}; }}
QListWidget::item:selected {{ background: #3a2a22; border: 1px solid {ACCENT}; }}
QListWidget::item:hover {{ background: {PANEL_2}; }}
QProgressBar {{ background: #111113; border: 1px solid {BORDER}; border-radius: 4px; text-align: center; height: 18px; }}
QProgressBar::chunk {{ background: {ACCENT}; border-radius: 3px; }}
QStatusBar {{ background: {BG}; color: {TEXT_DIM}; border-top: 1px solid {BORDER}; }}
QCheckBox::indicator {{ width: 14px; height: 14px; border: 1px solid #55555c; border-radius: 3px; background: #111113; }}
QCheckBox::indicator:checked {{ background: {ACCENT}; border-color: {ACCENT}; }}
QRadioButton::indicator {{ width: 12px; height: 12px; border: 1px solid #66666e; border-radius: 7px; background: #111113; }}
QRadioButton::indicator:checked {{ border: 4px solid {ACCENT}; width: 6px; height: 6px; background: #141414; }}
QLabel[panelTitle="true"] {{ color: {TEXT_DIM}; font-weight: 600; letter-spacing: 1px; padding: 6px 8px; }}
QFrame[panel="true"] {{ background: {PANEL}; border: 1px solid {BORDER}; border-radius: 6px; }}
QLabel[timecode="true"] {{ font-family: Consolas, 'Cascadia Mono', monospace; font-size: 13px; color: #f0f0f0; }}
QLabel[dim="true"] {{ color: {TEXT_DIM}; }}
QTabBar#pageTabs {{ background: {BG}; border-bottom: 1px solid {BORDER}; }}
QTabBar#pageTabs::tab {{ background: transparent; color: {TEXT_DIM}; padding: 7px 16px 6px 12px; border: none;
    border-bottom: 2px solid transparent; font-weight: 600; }}
QTabBar#pageTabs::tab:hover {{ color: {TEXT}; background: {PANEL}; }}
QTabBar#pageTabs::tab:selected {{ color: {TEXT}; border-bottom: 2px solid {ACCENT}; }}
QWidget#browserSide {{ background: {PANEL}; border-right: 1px solid {BORDER}; }}
QTreeWidget#browserTree {{ background: transparent; border: none; outline: none; show-decoration-selected: 0; }}
QTreeWidget#eqTree {{ background: #111113; border: 1px solid {BORDER}; border-radius: 4px; outline: none; show-decoration-selected: 0; }}
QTreeWidget#browserTree::item, QTreeWidget#eqTree::item {{ padding: 4px 2px; border-radius: 4px; }}
QTreeWidget#eqTree::item {{ border-radius: 0; }}
QTreeWidget#browserTree::item:hover, QTreeWidget#eqTree::item:hover {{ background: {PANEL_2}; }}
QTreeWidget#browserTree::item:selected, QTreeWidget#eqTree::item:selected {{ background: #3a2a22; color: {ACCENT}; }}
QListView#browserGrid {{ background: {BG}; border: none; outline: none; }}
QLabel#browserTitle {{ font-size: 17px; font-weight: 600; }}
QLabel#welcomeTitle {{ font-size: 24px; font-weight: 600; padding-top: 10px; }}
QPushButton#welcomeButton {{ padding: 10px 26px; font-size: 14px; }}
QFrame#upNext {{ background: rgba(18, 18, 20, 235); border: 1px solid #3a3a40; border-radius: 8px; }}
QFrame#upNext QLabel {{ background: transparent; }}
QLabel#upNextName {{ font-size: 14px; font-weight: 600; }}
QFrame#queuePanel {{ background: rgba(14, 14, 16, 242); border-left: 1px solid #2b2b30; }}
QFrame#queuePanel QLabel {{ background: transparent; }}
QLabel#queueTitle {{ font-size: 16px; font-weight: 600; background: transparent; }}
QFrame#enhancePanel {{ background: rgba(14, 14, 16, 246); border-left: 1px solid #2b2b30; }}
QFrame#enhancePanel QLabel, QScrollArea#enhanceArea, QScrollArea#enhanceArea > QWidget > QWidget {{ background: transparent; }}
QLabel#enhanceTitle {{ font-weight: 600; font-size: 13px; }}
QPushButton#segment {{ padding: 5px 4px; background: #1d1d21; border: 1px solid {BORDER}; }}
QPushButton#segment:focus {{ border: 2px solid #f4f4f6; padding: 4px 3px; }}
QPushButton#segment:hover {{ border-color: #4a4a52; }}
QPushButton#segment:checked {{ background: #3a2a22; color: {ACCENT}; border-color: {ACCENT}; }}
QPushButton#segment:checked:focus {{ border-color: #f4f4f6; }}
QPushButton#skipButton {{ background: rgba(20, 20, 22, 225); color: #ffffff; border: 1px solid rgba(255, 255, 255, 130);
    border-radius: 5px; padding: 10px 24px; font-size: 14px; font-weight: 600; }}
QPushButton#skipButton:hover {{ background: #ffffff; color: #111111; }}
QListWidget#queueList, QListWidget#tracksList {{ background: transparent; }}
QListWidget#queueList::item, QListWidget#queueList::item:selected, QListWidget#queueList::item:hover {{ background: transparent; border: none; padding: 0; }}
QFrame#tracksPanel {{ background: rgba(16, 16, 18, 240); border: 1px solid #3a3a40; border-radius: 10px; }}
QListWidget#tracksList::item {{ padding: 6px 8px; font-size: 13px; }}
QListWidget#tracksList::item:selected {{ background: transparent; border: none; color: {TEXT}; }}
QPushButton#movieToggle:checked {{ background: #3a2a22; color: {ACCENT}; border-color: {ACCENT}; }}
QToolButton#captionBadge {{ color: {ACCENT}; padding: 1px 6px; }}
QPushButton#linkButton {{ background: transparent; border: none; color: {ACCENT_2}; padding: 4px; }}
QPushButton#linkButton:hover {{ color: #7ab0ff; }}
QPushButton#linkButton:focus {{ border: 2px solid #f4f4f6; padding: 2px; }}
QListWidget#accessPages {{ background: {PANEL}; border-right: 1px solid {BORDER}; font-size: 13px; }}
QListWidget#accessPages::item {{ padding: 9px 12px; }}
QScrollArea#accessArea, QScrollArea#accessArea > QWidget > QWidget {{ background: transparent; }}
"""


def _high() -> str:
    """Laid over the normal look: black, white and yellow, with borders around everything."""
    return f"""
QPushButton, QLineEdit, QSpinBox, QDoubleSpinBox, QComboBox, QPlainTextEdit {{ background: #000000; color: #ffffff; border: 2px solid #ffffff; }}
QPushButton {{ padding: 4px 13px; }}
QPushButton:hover {{ border-color: {ACCENT}; color: {ACCENT}; }}
QPushButton:focus, QLineEdit:focus, QSpinBox:focus, QDoubleSpinBox:focus, QComboBox:focus {{ border: 3px solid {ACCENT}; }}
QPushButton:focus {{ padding: 3px 12px; }}
QPushButton:default, QPushButton[accent="true"] {{ background: {ACCENT}; color: #000000; border: 2px solid {ACCENT}; }}
QPushButton:default:focus, QPushButton[accent="true"]:focus {{ border: 3px solid #ffffff; }}
QPushButton:disabled {{ color: #a0a0a0; border-color: #a0a0a0; }}
QPushButton#segment {{ background: #000000; border: 2px solid #ffffff; padding: 4px 3px; }}
QPushButton#segment:checked, QPushButton#movieToggle:checked {{ background: {ACCENT}; color: #000000; border: 2px solid {ACCENT}; font-weight: 700; }}
QPushButton#segment:focus, QPushButton#segment:checked:focus {{ border: 3px solid #6ec6ff; padding: 3px 2px; }}
QPushButton#linkButton {{ text-decoration: underline; border: none; }}
QToolButton:hover {{ background: #000000; border: 2px solid #ffffff; }}
QToolButton:focus {{ border: 2px solid {ACCENT}; }}
QToolButton:checked {{ background: {ACCENT}; color: #000000; }}
QMenu, QToolTip {{ background: #000000; border: 2px solid #ffffff; color: #ffffff; }}
QMenu::item:disabled {{ color: #a0a0a0; }}
QSlider::groove:horizontal {{ background: #808080; height: 6px; }}
QSlider::handle:horizontal {{ background: #ffffff; width: 16px; height: 16px; margin: -5px 0; border-radius: 8px; }}
QCheckBox::indicator, QRadioButton::indicator {{ border: 2px solid #ffffff; background: #000000; width: 16px; height: 16px; }}
QCheckBox::indicator:checked {{ background: {ACCENT}; border: 2px solid {ACCENT}; }}
QScrollBar::handle {{ background: #ffffff; }}
QListWidget, QTreeWidget#browserTree, QTreeWidget#eqTree {{ background: #000000; }}
QListWidget::item:selected, QTreeWidget#browserTree::item:selected, QTreeWidget#eqTree::item:selected {{ background: #000000; color: {ACCENT}; border: 2px solid {ACCENT}; }}
QTabBar#pageTabs::tab:selected {{ color: {ACCENT}; border-bottom: 3px solid {ACCENT}; }}
QGroupBox, QFrame[panel="true"] {{ border: 2px solid #ffffff; }}
QFrame#upNext, QFrame#tracksPanel {{ background: #000000; border: 2px solid #ffffff; }}
QFrame#queuePanel, QFrame#enhancePanel {{ background: #000000; border-left: 2px solid #ffffff; }}
QPushButton#skipButton {{ background: #000000; border: 2px solid #ffffff; }}
QLabel[dim="true"], QStatusBar, QLabel[panelTitle="true"] {{ color: #f0f0f0; }}
"""
