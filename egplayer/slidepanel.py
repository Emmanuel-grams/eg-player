"""A panel that slides in from the right over the video."""
from __future__ import annotations

from PySide6.QtCore import QEasingCurve, QEvent, QPoint, QPropertyAnimation, Qt, Signal
from PySide6.QtWidgets import QApplication, QFrame, QWidget

from . import access


class SlidePanel(QFrame):
    closed = Signal()
    opened = Signal()

    def __init__(self, viewer, name: str, width: int = 400):
        super().__init__(viewer)
        self.setObjectName(name)
        self.setAttribute(Qt.WA_StyledBackground)
        self.setCursor(Qt.ArrowCursor)
        self._wish = width
        self.is_open = False
        self._anim = QPropertyAnimation(self, b"pos", self)
        self._anim.setDuration(240)
        self._anim.setEasingCurve(QEasingCurve.OutCubic)
        self._anim.finished.connect(lambda: None if self.is_open else self.hide())
        viewer.installEventFilter(self)
        self.hide()

    def _geometry(self):
        v = self.parentWidget()
        self.setFixedSize(min(self._wish, max(260, int(v.width() * 0.42))), v.height())

    def toggle(self):
        self.close_panel() if self.is_open else self.open_panel()

    def open_panel(self):
        self.is_open = True
        self._geometry()
        v = self.parentWidget()
        if not self.isVisible():
            self.move(v.width(), 0)
        self.show()
        self.raise_()
        self.on_open()
        self._slide(v.width() - self.width())
        first = self._first()
        if first is not None:
            f = QApplication.focusWidget()
            if f is not None and f is not v and v.isAncestorOf(f):  # opened with the keyboard
                first.setFocus(Qt.TabFocusReason)
            else:
                QWidget.setTabOrder(v, first)  # Tab goes here next
        self.opened.emit()

    def _first(self) -> QWidget | None:
        return next((w for w in self.findChildren(QWidget) if w.focusPolicy() & Qt.TabFocus and w.isVisibleTo(self)), None)

    def close_panel(self):
        if self.is_open:
            self.is_open = False
            f = QApplication.focusWidget()
            if f is not None and self.isAncestorOf(f):
                self.parentWidget().setFocus()
            self._slide(self.parentWidget().width())
            self.closed.emit()

    def on_open(self):
        pass

    def _slide(self, x: int):
        self._anim.stop()
        if access.calm():
            self.move(x, 0)
            if not self.is_open:
                self.hide()
            return
        self._anim.setEndValue(QPoint(x, 0))
        self._anim.start()

    def eventFilter(self, obj, e):
        if e.type() == QEvent.Resize and self.isVisible():
            self._geometry()
            self._anim.stop()
            self.move(self.parentWidget().width() - (self.width() if self.is_open else 0), 0)
        return False

    # clicks on the panel must not reach the video underneath
    def mousePressEvent(self, e):
        e.accept()

    def mouseReleaseEvent(self, e):
        e.accept()

    def mouseDoubleClickEvent(self, e):
        e.accept()

    def wheelEvent(self, e):
        e.accept()
