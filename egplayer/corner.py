"""The buttons for the screen saver and full screen: in the tabs' corner, and over a film that fills the screen."""
from __future__ import annotations

from PySide6.QtCore import QEasingCurve, QEvent, QPropertyAnimation, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QFont, QFontMetricsF, QPainter, QPen
from PySide6.QtWidgets import QAbstractButton, QGraphicsOpacityEffect, QHBoxLayout, QWidget

from . import access, theme

SAVER = ("saver", "Screen saver", "Screen saver (Shift+S): any key ends it")
FULL = ("fullscreen", "Full screen", "Full screen (F11)")
WINDOW = ("unfullscreen", "Exit full screen", "Back to the window (F11)")


class CornerButton(QAbstractButton):
    """A sign and what it means, as a pill; only the sign where there's little room. `clear`: over a picture."""

    def __init__(self, what: tuple, clear: bool = False, h: int = 24):
        super().__init__()
        self._clear, self._h = clear, h
        self.small = False
        self.setCursor(Qt.PointingHandCursor)
        self.setFocusPolicy(Qt.TabFocus)
        self.setAttribute(Qt.WA_Hover)
        self.set(what)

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
        hot, h = self.underMouse() and self.isEnabled(), self._h
        r = QRectF(self.rect()).adjusted(.75, .75, -.75, -.75)
        if self._clear:
            back, edge, ink = QColor(8, 9, 20, 225 if hot else 180), QColor(255, 255, 255, 110 if hot else 60), QColor("#ffffff")
        else:
            back, edge, ink = QColor(theme.PANEL_2 if hot else theme.PANEL), QColor(theme.TEXT_DIM if hot else theme.BORDER), QColor("#ffffff" if hot else theme.TEXT)
        if self.isDown():
            back, ink = QColor(theme.ACCENT), QColor("#141414")
        p.setPen(QPen(QColor("#ffffff"), 2) if self.hasFocus() else QPen(QColor(theme.ACCENT) if hot else edge, 1.2))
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
        if access.calm():
            self._fx.setOpacity(1.0 if on else 0.0)
            self.setVisible(on)
            return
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
