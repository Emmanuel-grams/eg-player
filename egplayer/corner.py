"""The buttons for the menu, the screen saver and full screen: in the tabs' corners, and over a film that fills the screen."""
from __future__ import annotations

from PySide6.QtCore import QEasingCurve, QEvent, QPointF, QPropertyAnimation, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QFont, QFontMetricsF, QPainter, QPen
from PySide6.QtWidgets import QAbstractButton, QGraphicsOpacityEffect, QHBoxLayout, QWidget

from . import access, motion, theme

SAVER = ("saver", "Screen saver", "Screen saver (Shift+S): any key ends it")
FULL = ("fullscreen", "Full screen", "Full screen (F11)")
WINDOW = ("unfullscreen", "Exit full screen", "Back to the window (F11)")
SETTINGS = ("settings", "Settings", "All settings (Ctrl+,)")


def _mix(a: QColor, b: QColor, k: float) -> QColor:
    k = max(0.0, min(1.0, k))
    return QColor.fromRgbF(*(x + (y - x) * k for x, y in zip(a.getRgbF(), b.getRgbF())))


class MenuButton(QAbstractButton):
    """☰ before the page tabs: every menu is behind it (Alt and F10 open it too)."""

    def __init__(self):
        super().__init__()
        self.open = False
        self.setFocusPolicy(Qt.TabFocus)
        self.setAttribute(Qt.WA_Hover)
        self.setToolTip("Menu (Alt)")
        self.setAccessibleName("Menu")
        self._hot = motion.Value(self, self.update)

    def sizeHint(self) -> QSize:
        return QSize(36, 28)

    minimumSizeHint = sizeHint

    def set_open(self, on: bool):
        self.open = on
        self.update()

    def enterEvent(self, e):
        self._hot.to(1.0, motion.FASTER, motion.FADE)
        super().enterEvent(e)

    def leaveEvent(self, e):
        self._hot.to(0.0, motion.FAST, motion.FADE)
        super().leaveEvent(e)

    def paintEvent(self, _e):
        p = QPainter(self)
        p.setRenderHints(QPainter.Antialiasing | QPainter.TextAntialiasing)
        r = QRectF(self.rect()).adjusted(1, 1, -1, -1)
        held = self.open or self.isDown()
        k = 1.0 if held else self._hot.value
        if k > 0:
            back = QColor(theme.PRESSED if held else theme.HOVER)
            back.setAlphaF(k)
            p.setPen(Qt.NoPen)
            p.setBrush(back)
            p.drawRoundedRect(r, 6, 6)
        if self.hasFocus():
            p.setPen(QPen(QColor(theme.ACCENT if theme.HIGH else theme.pick("#ffffff", theme.FOCUS)), 2))
            p.setBrush(Qt.NoBrush)
            p.drawRoundedRect(r.adjusted(1, 1, -1, -1), 5, 5)
        ink = QColor(theme.ACCENT if held and theme.HIGH else theme.pick("#ffffff", theme.TEXT) if held else theme.TEXT)
        if theme.icon_families():
            p.setPen(ink)
            p.setFont(theme.icon_font(16))
            p.drawText(r, Qt.AlignCenter, theme.ICONS["menu"])
        else:
            p.setPen(QPen(ink, 1.6, Qt.SolidLine, Qt.RoundCap))
            c = r.center()
            for dy in (-5, 0, 5):
                p.drawLine(QPointF(c.x() - 7, c.y() + dy), QPointF(c.x() + 7, c.y() + dy))


class CornerButton(QAbstractButton):
    """A sign and what it means, as a pill; only the sign where there's little room. `clear`: over a picture."""

    def __init__(self, what: tuple, clear: bool = False, h: int = 24):
        super().__init__()
        self._clear, self._h = clear, h
        self.small = False
        self.setCursor(Qt.PointingHandCursor)
        self.setFocusPolicy(Qt.TabFocus)
        self.setAttribute(Qt.WA_Hover)
        self._hot = motion.Value(self, self.update)
        self.set(what)

    def enterEvent(self, e):
        self._hot.to(1.0, motion.FASTER, motion.FADE)
        super().enterEvent(e)

    def leaveEvent(self, e):
        self._hot.to(0.0, motion.FAST, motion.FADE)
        super().leaveEvent(e)

    def set(self, what: tuple):
        if getattr(self, "what", None) == what:
            return
        self.what = what
        self.setText(what[1])
        self.setToolTip(what[2])
        self.setAccessibleName(what[1])
        self.updateGeometry()
        self.update()

    def set_small(self, on: bool):
        if on != self.small:
            self.small = on
            self.updateGeometry()
            self.update()

    def _font(self) -> QFont:
        f = QFont(self.font())
        f.setPixelSize(round(min(14.0, self._h * .5)))
        f.setWeight(QFont.DemiBold)
        return f

    def sizeHint(self) -> QSize:
        if self.small:
            return QSize(round(self._h * 1.45), self._h)
        return QSize(round(self._h * 1.72 + QFontMetricsF(self._font()).horizontalAdvance(self.text())), self._h)

    minimumSizeHint = sizeHint

    def paintEvent(self, _e):
        p = QPainter(self)
        p.setRenderHints(QPainter.Antialiasing | QPainter.TextAntialiasing)
        k = self._hot.value if self.isEnabled() else 0.0
        h = self._h
        r = QRectF(self.rect()).adjusted(.75, .75, -.75, -.75)
        if self._clear:
            back = _mix(QColor(8, 9, 20, 180), QColor(8, 9, 20, 225), k)
            edge, ink = _mix(QColor(255, 255, 255, 60), QColor(255, 255, 255, 110), k), QColor("#ffffff")
        else:
            back, edge = _mix(QColor(theme.PANEL), QColor(theme.PANEL_2), k), _mix(QColor(theme.BORDER), QColor(theme.TEXT_DIM), k)
            ink = _mix(QColor(theme.TEXT), QColor(theme.pick("#ffffff", theme.TEXT)), k)
        if self.isDown():
            back, ink = QColor(theme.ACCENT), QColor(theme.ON_ACCENT)
        p.setPen(QPen(QColor("#ffffff" if self._clear else theme.pick("#ffffff", theme.FOCUS)), 2) if self.hasFocus()
                 else QPen(_mix(edge, QColor(theme.ACCENT), k), 1.2))
        p.setBrush(back)
        p.drawRoundedRect(r, r.height() / 2, r.height() / 2)
        p.setPen(ink)
        words = self.text()
        box = QRectF(self.rect()) if self.small else QRectF(h * .38, 0, h * .62, self.height())
        if theme.icon_families():
            p.setFont(theme.icon_font(round(min(17.0, h * .54))))
            p.drawText(box, Qt.AlignCenter, theme.ICONS.get(self.what[0], ""))
        if not self.small:
            p.setFont(self._font())
            p.drawText(QRectF(h * 1.22, 0, self.width() - h * 1.22, self.height()), Qt.AlignLeft | Qt.AlignVCenter, words)


class FilmCorner(QWidget):
    """Both buttons over a film in full screen; they come and go with the bar below."""

    saver, full = Signal(), Signal()

    def __init__(self, parent: QWidget):
        super().__init__(parent)
        self.btn_saver, self.btn_full = CornerButton(SAVER, True, 34), CornerButton(WINDOW, True, 34)
        l = QHBoxLayout(self)
        l.setContentsMargins(0, 0, 0, 0)
        l.setSpacing(8)
        l.addWidget(self.btn_saver)
        l.addWidget(self.btn_full)
        self.btn_saver.clicked.connect(self.saver)
        self.btn_full.clicked.connect(self.full)
        self._fx = QGraphicsOpacityEffect(self)
        self._fx.setOpacity(0.0)
        self.setGraphicsEffect(self._fx)
        self._anim = QPropertyAnimation(self._fx, b"opacity", self)
        self._anim.setDuration(180)
        self._anim.setEasingCurve(QEasingCurve.OutCubic)
        self._anim.finished.connect(lambda: self.wanted or self.hide())
        self.wanted = False
        parent.installEventFilter(self)
        access.make_keyboard(self)
        self.hide()

    def want(self, on: bool):
        if on == self.wanted:
            return
        self.wanted = on
        if on:
            self._place()
            self.show()
            self.raise_()
        self._anim.stop()
        if not motion.on():
            self._fx.setOpacity(1.0 if on else 0.0)
            self.setVisible(on)
            return
        self._anim.setDuration(motion.ms(motion.NORMAL if on else motion.FAST))
        self._anim.setEasingCurve(motion.curve(motion.FADE))
        self._anim.setEndValue(1.0 if on else 0.0)
        self._anim.start()

    def _place(self):
        w = self.parentWidget().width()
        for b in (self.btn_saver, self.btn_full):
            b.set_small(w < 620)
        self.adjustSize()
        self.move(w - self.width() - 18, 16)

    def eventFilter(self, o, e):
        if e.type() == QEvent.Resize and self.isVisible():
            self._place()
        return False
