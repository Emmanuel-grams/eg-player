"""The Visuals window (Music → Visuals, Ctrl+Shift+V): Lyrelight's own visuals (visuals.py) and MilkDrop (milkdrop.py), in a
window or across the screen. The controls float at the bottom and go when the mouse rests."""
from __future__ import annotations

from PySide6.QtCore import QEasingCurve, QEvent, QPropertyAnimation, QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QFont, QKeySequence, QPainter, QPainterPath, QPen, QShortcut
from PySide6.QtWidgets import (QButtonGroup, QComboBox, QFrame, QGraphicsOpacityEffect, QHBoxLayout, QLabel, QPushButton,
                               QSizePolicy, QVBoxLayout, QWidget)

from .. import access, theme
from ..fullscreen import Borderless
from . import milkdrop
from .ui import elide, font
from .visuals import MODES, Painted

ALL = MODES + (("milkdrop", "MilkDrop"),)
HIDE_AFTER = 2500
WARNING = ("MilkDrop's pictures move fast, and some flash. Lyrelight dims flashing lights in them, but it reacts after the first "
           "flashes and can miss some: it can't make MilkDrop safe for someone with photosensitive epilepsy.")
CALM = ("Less motion is on, and MilkDrop is all motion, so it waits until you ask for it. Bars, Wave, Rings and Stereo move "
        "gently.")


def seconds_wanted(qs) -> int:
    """How long a MilkDrop preset stays (Settings); 0: until another is asked for"""
    if not qs.value("music/milkdrop_change_on", True, type=bool):
        return 0
    return max(5, min(300, int(qs.value("music/milkdrop_change", milkdrop.SECONDS, type=int))))


def guard_wanted(qs) -> bool:
    return qs.value("music/milkdrop_guard", True, type=bool) or qs.value("access/flash", False, type=bool)


class Float(QFrame):
    """A rounded panel over the pictures"""

    def paintEvent(self, _e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        path = QPainterPath()
        path.addRoundedRect(QRectF(self.rect()).adjusted(.5, .5, -.5, -.5), 12, 12)
        c = QColor(theme.on_picture("PANEL_2"))
        c.setAlphaF(.94)
        p.fillPath(path, c)
        p.setPen(QPen(QColor(theme.on_picture("BORDER")), 1))
        p.drawPath(path)


class VisualsWindow(QWidget):
    def __init__(self, page):
        super().__init__(None, Qt.Window)
        self.page, self.qs, self.player = page, page.qs, page.player
        self.setWindowTitle("Visuals")
        self.setMinimumSize(480, 300)
        self.resize(1040, 640)
        # over the pictures: Dark's words and controls in every look
        theme.styled(self, lambda: (theme.dark_sheet() if theme.LIGHT and not theme.HIGH else "") + "VisualsWindow { background: #000000; }")
        self.setAttribute(Qt.WA_StyledBackground)
        self.mode = str(self.qs.value("music/visual", "bars"))
        if self.mode not in dict(ALL) or (self.mode == "milkdrop" and not milkdrop.available()):
            self.mode = "bars"
        self.shown_mode = ""
        self.quitting = False
        self.milk: milkdrop.MilkDropView | None = None
        self.presets: milkdrop.Presets | None = None
        self._calm_ok = False                    # MilkDrop asked for, although less motion is on
        self.box = QVBoxLayout(self)
        self.box.setContentsMargins(0, 0, 0, 0)
        self.box.setSpacing(0)
        self.painted = Painted(page, self.mode if self.mode != "milkdrop" else "bars")
        self.box.addWidget(self.painted)
        self.full = Borderless(self, self.box)
        self._watch(self.painted)
        self.setMouseTracking(True)

        # ---- the controls, floating at the bottom
        self.bar = Float(self)
        bl = QHBoxLayout(self.bar)
        bl.setContentsMargins(14, 8, 10, 8)
        bl.setSpacing(6)
        words = QVBoxLayout()
        words.setSpacing(0)
        self.song = QLabel()
        self.song.setFont(font(13, QFont.DemiBold))
        self.preset = QLabel()
        self.preset.setProperty("dim", True)
        self.preset.setFont(font(11))
        words.addWidget(self.song)
        words.addWidget(self.preset)
        holder = QWidget()
        holder.setLayout(words)
        holder.setFixedWidth(230)
        bl.addWidget(holder)
        self.group = QButtonGroup(self)
        self.group.setExclusive(True)
        self.buttons: dict[str, QPushButton] = {}
        for key, name in ALL:
            b = QPushButton(name)
            b.setObjectName("segment")             # the theme's look for one of a few, chosen
            b.setMinimumWidth(64)
            b.setCheckable(True)
            b.setFocusPolicy(Qt.NoFocus)
            b.setToolTip(f"{name} ({len(self.buttons) + 1})")
            if key == "milkdrop" and not milkdrop.available():
                b.setEnabled(False)
                b.setToolTip("MilkDrop isn't part of this copy of Lyrelight.")
            self.group.addButton(b)
            self.buttons[key] = b
            b.clicked.connect(lambda _c=False, k=key: self.choose(k))
            bl.addWidget(b)
        self.milk_bar = QWidget()
        ml = QHBoxLayout(self.milk_bar)
        ml.setContentsMargins(8, 0, 0, 0)
        ml.setSpacing(2)
        self.b_prev = theme.icon_button("step_back", "The preset before (Left)")
        self.b_next = theme.icon_button("step_fwd", "Another preset (Right)")
        self.b_keep = theme.icon_button("star", "Keep this preset: no changing by itself (K)", checkable=True)
        self.b_hide = theme.icon_button("delete", "Not this one: never show this preset again (Delete). Settings brings them back.")
        for b, f in ((self.b_prev, self.prev_preset), (self.b_next, self.next_preset), (self.b_hide, self.hide_preset)):
            b.clicked.connect(f)
            ml.addWidget(b)
        self.b_keep.toggled.connect(self.keep_preset)
        ml.insertWidget(2, self.b_keep)
        self.kinds = QComboBox()
        self.kinds.setToolTip("Which kind of presets")
        self.kinds.setFocusPolicy(Qt.NoFocus)
        self.kinds.activated.connect(self._kind)
        ml.addWidget(self.kinds)
        bl.addWidget(self.milk_bar)
        bl.addStretch(1)
        self.b_full = theme.icon_button("fullscreen", "Full screen (F11)")
        self.b_full.clicked.connect(self.toggle_full)
        bl.addWidget(self.b_full)
        for b in (self.b_prev, self.b_next, self.b_keep, self.b_hide, self.b_full):
            b.setAccessibleName(b.toolTip().split(" (")[0].split(":")[0])
        self._fade = QGraphicsOpacityEffect(self.bar)
        self._fade.setOpacity(1.0)
        self.bar.setGraphicsEffect(self._fade)
        self._anim = QPropertyAnimation(self._fade, b"opacity", self)
        self._anim.setDuration(167)
        self._anim.setEasingCurve(QEasingCurve.OutCubic)
        self._anim.finished.connect(lambda: self._fade.opacity() < .05 and self.bar.hide())
        self._rest = QTimer(self, singleShot=True, interval=HIDE_AFTER, timeout=self._rested)

        # ---- a card in the middle: the warning, or why MilkDrop can't be shown
        self.card = Float(self)
        cl = QVBoxLayout(self.card)
        cl.setContentsMargins(24, 20, 24, 18)
        cl.setSpacing(10)
        self.card_title = QLabel()
        self.card_title.setFont(font(15, QFont.DemiBold))
        self.card_text = QLabel()
        self.card_text.setWordWrap(True)
        self.card_text.setProperty("dim", True)
        cl.addWidget(self.card_title)
        cl.addWidget(self.card_text)
        row = QHBoxLayout()
        row.addStretch(1)
        self.card_no = QPushButton("Not now")
        self.card_yes = QPushButton("Show MilkDrop")
        self.card_yes.setProperty("accent", True)
        self.card_no.clicked.connect(self._card_no)
        self.card_yes.clicked.connect(self._card_yes)
        row.addWidget(self.card_no)
        row.addWidget(self.card_yes)
        cl.addLayout(row)
        self.card.setFixedWidth(460)
        self.card.hide()

        keys = [("Right", self.next_preset), ("Left", self.prev_preset), ("K", lambda: self.b_keep.toggle()),
                ("Delete", self.hide_preset), ("F11", self.toggle_full), ("F", self.toggle_full), ("Escape", self._escape),
                ("Space", lambda: self.player.toggle())]
        keys += [(str(i + 1), (lambda k=k: self.choose(k))) for i, (k, _) in enumerate(ALL)]
        for key, f in keys:
            QShortcut(QKeySequence(key), self, f)
        self.player.songChanged.connect(self._song)
        self._song()
        self.choose(self.mode)

    # ---- the pictures
    def _watch(self, w: QWidget):
        w.setMouseTracking(True)
        w.installEventFilter(self)

    def eventFilter(self, o, e):
        t = e.type()
        if t == QEvent.MouseMove:
            self._stir()
        elif t == QEvent.MouseButtonDblClick:
            self.toggle_full()
            return True
        return super().eventFilter(o, e)

    def mouseMoveEvent(self, e):
        self._stir()
        super().mouseMoveEvent(e)

    def choose(self, mode: str):
        if mode not in dict(ALL):
            return
        if mode == "milkdrop" and not milkdrop.available():
            return
        self.mode = mode
        self.qs.setValue("music/visual", mode)
        self.buttons[mode].setChecked(True)
        self.card.hide()
        if mode != "milkdrop":
            self._show_painted(mode)
        elif not self.qs.value("music/milkdrop_ok", False, type=bool):
            self._ask("Before MilkDrop starts", WARNING, "Show MilkDrop", True)
        elif access.calm() and not self._calm_ok:
            self._ask("Less motion is on", CALM, "Show MilkDrop", True)
        else:
            self._show_milk()
        self.milk_bar.setVisible(mode == "milkdrop")
        self._stir()

    def _show_painted(self, mode: str):
        self.painted.set_mode(mode)
        if self.milk is not None:
            self.milk.hide()
        self.painted.show()
        self.shown_mode = mode
        self.preset.setText("")

    def _show_milk(self):
        if self.milk is not None and self.milk.error:
            self._milk_failed(self.milk.error)
            return
        if self.milk is None:
            self.presets = milkdrop.Presets(self.qs)
            self.milk = milkdrop.MilkDropView(self.player, self.presets, guard_wanted(self.qs), seconds_wanted(self.qs))
            self.milk.failed.connect(self._milk_failed)
            self.milk.changed.connect(self._preset_changed)
            self._watch(self.milk)
            self.box.addWidget(self.milk)
            self._fill_kinds()
        self.painted.hide()
        self.milk.show()
        self.bar.raise_()
        self.card.raise_()
        self.shown_mode = "milkdrop"
        self.b_keep.setChecked(False)

    def _fill_kinds(self):
        self.kinds.clear()
        self.kinds.addItem("All kinds", "")
        if self.presets is not None and self.presets.open():
            for k in self.presets.kinds():
                self.kinds.addItem(k, k)
            i = self.kinds.findData(self.presets.kind)
            self.kinds.setCurrentIndex(max(0, i))

    def _kind(self, i: int):
        if self.presets is not None:
            self.presets.set_kind(self.kinds.itemData(i) or "")
            self.next_preset()

    def _milk_failed(self, why: str):
        self._ask("MilkDrop can't be shown", why, "", False)
        self.painted.set_mode("bars")
        if self.milk is not None:
            self.milk.hide()
        self.painted.show()
        self.shown_mode = "bars"

    def _preset_changed(self, name: str):
        self.preset.setText(elide(milkdrop.title_of(name), self.preset.font(), 230))
        self.preset.setToolTip(f"{milkdrop.title_of(name)}\n{milkdrop.kind_of(name)}")

    # ---- MilkDrop's presets
    def next_preset(self):
        if self.shown_mode == "milkdrop" and self.milk is not None:
            self.milk.next(smooth=False)
            self._stir()

    def prev_preset(self):
        if self.shown_mode == "milkdrop" and self.milk is not None:
            self.milk.previous()
            self._stir()

    def keep_preset(self, on: bool):
        if self.milk is not None:
            self.milk.set_seconds(0 if on else seconds_wanted(self.qs))
        self.b_keep.setText(theme.ICONS["star_on" if on else "star"] if theme.icon_families() else "Keep")

    def hide_preset(self):
        if self.shown_mode != "milkdrop" or self.presets is None:
            return
        name = self.presets.now()
        if name:
            self.presets.hide(name)
            self.page.tell(f"{milkdrop.title_of(name)} won't be shown again")
            self.next_preset()

    def apply_settings(self):
        """Settings changed: how long presets stay, and dimming"""
        if self.milk is not None and self.milk.error:       # it's tried afresh when it's next chosen
            self._drop_milk()
        if self.milk is not None:
            if not self.b_keep.isChecked():
                self.milk.set_seconds(seconds_wanted(self.qs))
            self.milk.set_guard(guard_wanted(self.qs))
        if self.presets is not None:
            self.presets.hidden = set(self.presets._list("music/milkdrop_hidden"))

    # ---- the card
    def _ask(self, title: str, text: str, yes: str, no: bool):
        self.card_title.setText(title)
        self.card_text.setText(text)
        self.card_yes.setVisible(bool(yes))
        self.card_yes.setText(yes or "")
        self.card_no.setText("Not now" if yes else "Close")
        self.card_no.setVisible(True)
        self.card.adjustSize()
        self.card.show()
        self.card.raise_()
        self._place()
        (self.card_yes if yes else self.card_no).setFocus()
        if self.shown_mode == "milkdrop" and self.milk is not None and yes:
            self.milk.hide()
            self.painted.show()
        if not self.painted.isVisible() and self.milk is None:
            self.painted.show()

    def _card_yes(self):
        self.card.hide()
        self.qs.setValue("music/milkdrop_ok", True)
        if access.calm():
            self._calm_ok = True
        self.choose("milkdrop")

    def _card_no(self):
        self.card.hide()
        if self.mode == "milkdrop" and self.shown_mode != "milkdrop":
            back = self.shown_mode or "bars"
            self.choose(back if back != "milkdrop" else "bars")

    # ---- full screen, and the controls coming and going
    def toggle_full(self):
        if self.full.active:
            self.full.leave()
        else:
            self.full.enter()
        self.b_full.setText(theme.ICONS["unfullscreen" if self.full.active else "fullscreen"] if theme.icon_families() else "Full")
        self.b_full.setToolTip("Leave full screen (F11)" if self.full.active else "Full screen (F11)")
        self._stir()

    def _escape(self):
        if self.card.isVisible():
            self._card_no()
        elif self.full.active:
            self.toggle_full()
        else:
            self.close()

    def _stir(self):
        self.unsetCursor()
        if not self.bar.isVisible() or self._fade.opacity() < 1:
            self._anim.stop()
            self.bar.show()
            self.bar.raise_()
            if access.calm():
                self._fade.setOpacity(1.0)
            else:
                self._anim.setStartValue(self._fade.opacity())
                self._anim.setEndValue(1.0)
                self._anim.start()
        self._rest.start()

    def _rested(self):
        if self.bar.underMouse() or self.card.isVisible():
            self._rest.start()
            return
        if self.full.active:
            self.setCursor(Qt.BlankCursor)
        if access.calm():
            self.bar.hide()
            return
        self._anim.stop()
        self._anim.setStartValue(self._fade.opacity())
        self._anim.setEndValue(0.0)
        self._anim.start()

    def _song(self):
        r = self.player.now()
        text = f"{r.title} — {r.artist}" if r is not None and r.artist else (r.title if r is not None else "Nothing playing")
        self.song.setText(elide(text, self.song.font(), 230))
        self.song.setToolTip(text)

    def _place(self):
        self.bar.adjustSize()
        w = min(self.width() - 32, max(self.bar.sizeHint().width(), 560))
        self.bar.setGeometry((self.width() - w) // 2, self.height() - self.bar.sizeHint().height() - 16, w,
                             self.bar.sizeHint().height())
        self.card.adjustSize()
        self.card.move((self.width() - self.card.width()) // 2, (self.height() - self.card.height()) // 2)

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self._place()

    def showEvent(self, e):
        super().showEvent(e)
        self._place()
        self._stir()
        if self.mode == "milkdrop" and self.shown_mode != "milkdrop" and not self.card.isVisible():
            self.choose("milkdrop")

    def closeEvent(self, e):
        """MilkDrop lets go of the graphics card when the window closes"""
        if self.full.active:
            self.full.leave()
        self._drop_milk()
        self.shown_mode = ""
        super().closeEvent(e)

    def _drop_milk(self):
        if self.milk is not None:
            self.milk.shutdown()
            self.milk.hide()
            self.box.removeWidget(self.milk)
            self.milk.deleteLater()
            self.milk = None
        if self.presets is not None:
            self.presets.close()
            self.presets = None
        if self.shown_mode == "milkdrop":
            self.shown_mode = ""
