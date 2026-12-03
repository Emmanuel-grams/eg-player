"""The accessibility settings. They work in the whole player, at once, and stay."""
from __future__ import annotations

from PySide6.QtCore import QPointF, QRectF, QSize, Qt, Signal
from PySide6.QtGui import (QColor, QFont, QFontDatabase, QFontMetricsF, QGuiApplication, QLinearGradient, QPainter,
                           QPainterPath, QPen)
from PySide6.QtWidgets import (QDialog, QHBoxLayout, QLabel, QListWidget, QMessageBox, QPushButton, QStackedWidget,
                               QVBoxLayout, QWidget)

from . import access, theme
from .form import Form

FONTS = (("", "Standard"), ("Segoe UI", "Segoe UI"), ("Arial", "Arial"), ("Verdana", "Verdana (wide)"), ("Tahoma", "Tahoma"),
         ("Trebuchet MS", "Trebuchet"), ("Georgia", "Georgia (with serifs)"), ("Times New Roman", "Times (with serifs)"),
         ("Consolas", "Consolas (even width)"), ("Courier New", "Courier (even width, serifs)"), ("Comic Sans MS", "Comic Sans (casual)"),
         ("Segoe Script", "Segoe Script (handwriting)"), ("Atkinson Hyperlegible", "Atkinson Hyperlegible"),
         ("OpenDyslexic", "OpenDyslexic"), ("Lexend", "Lexend"))
COLORS = (("#FFFFFF", "White"), ("#FFE34D", "Yellow"), ("#00FF00", "Green"), ("#00FFFF", "Cyan"), ("#B9E4FF", "Light blue"),
          ("#0000FF", "Blue"), ("#FF00FF", "Magenta"), ("#FF0000", "Red"), ("#C8C8C8", "Grey"), ("#000000", "Black"))
PAGES = ("Seeing", "Captions", "Hearing", "Spoken help", "Keyboard and time")


class CaptionPreview(QWidget):
    """What the captions will look like, over half a bright and half a dark picture."""

    TEXT = ("Captions will look", "like this.")

    def __init__(self, a: access.Access):
        super().__init__()
        self.a = a
        self.setMinimumHeight(150)
        self.setAccessibleName("Preview of the caption style")

    def paintEvent(self, _e):
        c = self.a.captions()
        p = QPainter(self)
        p.setRenderHints(QPainter.Antialiasing | QPainter.TextAntialiasing)
        W, H = self.width(), self.height()
        g = QLinearGradient(0, 0, W, H * 0.4)
        for at, col in ((0, "#0c1622"), (0.45, "#3b5a78"), (0.75, "#b9c9d6"), (1, "#f4f1e8")):
            g.setColorAt(at, QColor(col))
        frame = QPainterPath()
        frame.addRoundedRect(QRectF(0, 0, W, H), 6, 6)
        p.setClipPath(frame)
        p.fillRect(self.rect(), g)
        f = QFont(c["sub_font"] or "Segoe UI")
        f.setPixelSize(max(9, int(20 * c["sub_scale"] / 100)))
        f.setBold(bool(c["sub_bold"]))
        fm = QFontMetricsF(f)
        dark = c["sub_color"].upper() in ("#000000", "#0000FF")
        text, back = QColor(c["sub_color"]), QColor(c["sub_back"])
        text.setAlphaF(c["sub_opacity"] / 100)
        back.setAlphaF(c["sub_back_opacity"] / 100)
        bottom = H - 10 - (H - 40) * (100 - c["sub_pos"]) / 100
        for i, line in enumerate(reversed(self.TEXT)):
            w = fm.horizontalAdvance(line)
            base = QPointF((W - w) / 2, bottom - i * fm.height() * 1.05 - fm.descent())
            if c["sub_style"] == "box":
                p.fillRect(QRectF(base.x() - 6, base.y() - fm.ascent(), w + 12, fm.height()), back)
            shape = QPainterPath()
            shape.addText(base, f, line)
            if c["sub_style"] == "shadow":
                p.fillPath(shape.translated(2, 2), QColor(0, 0, 0, 170))
            if c["sub_style"] in ("outline", "shadow"):
                p.strokePath(shape, QPen(QColor("#ffffff" if dark else "#000000"), 3.0 if c["sub_style"] == "outline" else 1.8,
                                         Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
            p.fillPath(shape, text)
        p.end()


class ColourSample(QWidget):
    """Colours that are easily taken for each other, as they are and as they'll be."""

    PAIRS = ("#c83c28", "#7d8c28", "#e08a3c", "#5a9a46", "#b45082", "#6478a0", "#3c96c8", "#2fa08c")

    def __init__(self, a: access.Access):
        super().__init__()
        self.a = a
        self.setFixedHeight(52)
        self.setAccessibleName("Example colours before and after")

    def paintEvent(self, _e):
        p = QPainter(self)
        n, w = len(self.PAIRS), self.width() / len(self.PAIRS)
        kind, k = self.a["colour"], self.a["colour_strength"] / 100
        for i in range(n):
            c = QColor(self.PAIRS[i])
            p.fillRect(QRectF(i * w, 0, w - 2, 24), c)
            if kind != "off":
                c = QColor.fromRgbF(*access.shift_colour(kind, (c.redF(), c.greenF(), c.blueF()), k))
            p.fillRect(QRectF(i * w, 27, w - 2, 24), c)
        p.end()


class AccessPages:
    """The accessibility pages, for a Form with `a` (the settings) and a `testVoice` signal: in their own window and in Settings."""

    def _seeing(self):
        self._title("Size of text and buttons", "Automatic follows Windows (Settings, Accessibility, Text size).")
        self._choice("size", ("auto", "Automatic"), ("100", "100 %"), ("115", "115 %"), ("130", "130 %"))
        self._choice("size", ("150", "150 %"), ("175", "175 %"), ("200", "200 %"))
        self._title("High contrast", "Black, white and yellow, with clear borders. Automatic follows the contrast themes of Windows.")
        self._choice("contrast", ("auto", "Automatic"), ("off", "Off"), ("on", "On"))
        self._title("Less motion", "Pages, panels, menus and controls appear without fading, sliding or growing, lists don't glide, "
                                   "and videos in the media browser don't play while the pointer is on them. Automatic follows the "
                                   "animation setting of Windows. The same switch is under General, Animations.")
        self._choice("motion", ("auto", "Automatic"), ("off", "Off"), ("on", "On"))
        self._title("Colours in videos", "Moves colours that are hard to tell apart to ones that aren't. Above: as they are; below: as shown.")
        self.sample = ColourSample(self.a)
        self._box.addWidget(self.sample)
        self._choice("colour", ("off", "As they are"), ("deutan", "Green-weak"), ("protan", "Red-weak"))
        self._choice("colour", ("tritan", "Blue-weak"), ("grey", "Greyscale"))
        self._slider("colour_strength", "Strength", 10, 100, " %")
        self._title("Flashing lights")
        self._check("flash", "Dim flashing lights in videos",
                    "Smooths and darkens the picture while much of it flashes. It reacts after the first flashes and can miss some, "
                    "so it doesn't make a video safe for people with photosensitive epilepsy.")

    def _captions(self):
        self._own_style: list[QWidget] = []
        self.preview = CaptionPreview(self.a)
        self._box.addWidget(self.preview)
        self._check("sub_windows", "Use the caption style set in Windows", "Windows Settings, Accessibility, Captions.")
        self._title("Ready-made")
        self._segments((("standard", "Standard"), ("box", "White on black"), ("yellow", "Yellow on black"), ("large", "Large")),
                       lambda: self.a.caption_preset, self.a.use_captions)
        self._title("Letters")
        fams = set(QFontDatabase.families())
        self._own_style += [
            self._combo("sub_font", "Font", [(f, label) for f, label in FONTS if not f or f in fams]),
            self._slider("sub_scale", "Size", 50, 300, " %", 5),
            self._combo("sub_color", "Colour", COLORS),
            self._slider("sub_opacity", "Strength", 25, 100, " %", 5)]
        self._check("sub_bold", "Bold")
        self._title("Edge and background")
        self._choice("sub_style", ("outline", "Outline"), ("shadow", "Shadow"), ("box", "Box"), ("none", "Nothing"))
        self._own_style += [self._combo("sub_back", "Box colour", COLORS),
                            self._slider("sub_back_opacity", "Box strength", 0, 100, " %", 5)]
        self._title("Place")
        self._slider("sub_pos", "Height", 10, 100, " %", 5)
        self._check("sub_force", "Use this style for every subtitle", "Also for subtitles that bring their own fonts and colours, "
                    "as in anime; signs and songs may then be out of place.")

    def _hearing(self):
        self._title("Captions")
        self._check("subs_always", "Always show captions when a video has them")
        self._check("sdh", "Prefer captions for deaf and hard of hearing viewers", "They also name sounds, music and who speaks "
                    "(marked SDH or CC).")
        self._title("Loud sounds", "Takes down bangs, music and shouting. Works in the whole player.")
        self._choice("loud", ("off", "As they are"), ("soft", "Softer"), ("softer", "Much softer"))
        self._title("One ear")
        self._check("mono", "The same sound on both sides (mono)")
        self._slider("balance", "Left / right", -100, 100, "", 5)
        self._note("Clearer voices and Night mode are in movie mode under Enhancements (E), and can be used everywhere.")

    def _spoken(self):
        self._title("Audio description")
        self._check("described", "Play the described sound track when there is one", "A voice says what happens on screen.")
        self._title("Subtitles read aloud", "With the voice of Windows; nothing is sent anywhere.")
        self._check("speak", "Read subtitles aloud")
        self._slider("speak_rate", "Speed", -5, 8)
        self._slider("speak_volume", "Loudness", 10, 100, " %", 5)
        self._check("speak_duck", "Lower the film while reading")
        b = QPushButton("Hear the voice")
        b.setAutoDefault(False)
        b.clicked.connect(self.testVoice)
        self._box.addSpacing(6)
        self._box.addWidget(b, 0, Qt.AlignLeft)
        self._title("Screen readers", "Narrator, NVDA and JAWS read the buttons, sliders and messages of the player. Tab goes through "
                                      "the controls, F6 jumps between the parts of the window, Space or Return presses a button.")

    def _keyboard(self):
        self._title("Shortcuts")
        self._check("single_keys", "Shortcuts of a single letter or sign", "Turn this off if keys are pressed by accident or words "
                    "are spoken into the player. Space, the arrows, Esc, F-keys and Ctrl shortcuts keep working.")
        self._title("Skipping", "With the arrow keys and the buttons in movie mode.")
        self._choice("skip", (5, "5 s"), (10, "10 s"), (15, "15 s"), (30, "30 s"))
        self._title("Controls in movie mode stay")
        self._choice("hide", ("normal", "2 s"), ("5", "5 s"), ("10", "10 s"), ("always", "Always"))
        self._title("Time to decide", "For \"Up next\" and for messages on the screen.")
        self._choice("patience", ("normal", "Normal"), ("long", "Longer"), ("wait", "Wait for me"))
        self._note("\"Wait for me\" never starts the next video by itself, not even from the queue.")

    def _refresh_access(self):
        self.preview.update()
        self.sample.update()
        own = not self.a["sub_windows"]
        for w in self._own_style:
            w.setEnabled(own)


class AccessDialog(QDialog, AccessPages, Form):
    restartRequested = Signal()
    testVoice = Signal()
    _label_width = 110

    def __init__(self, a: access.Access, parent=None, scale: float = 1.0):
        super().__init__(parent)
        self.a = a
        self._scale = scale
        self._start_form(a)
        self.setWindowTitle("Accessibility")
        self.setWindowFlag(Qt.WindowContextHelpButtonHint, False)
        area = (parent.screen() if parent is not None else QGuiApplication.primaryScreen()).availableGeometry()
        self.resize(min(760, area.width() - 40), min(620, area.height() - 60))
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 10)
        body = QHBoxLayout()
        body.setSpacing(0)
        self.list = QListWidget()
        self.list.setObjectName("accessPages")
        self.list.setAccessibleName("Pages")
        self.list.setFixedWidth(160)
        self.list.addItems(PAGES)
        self.pages = QStackedWidget()
        for build in (self._seeing, self._captions, self._hearing, self._spoken, self._keyboard):
            self.pages.addWidget(self._page(build, "accessArea"))
        self.list.currentRowChanged.connect(self.pages.setCurrentIndex)
        self.list.setCurrentRow(0)
        body.addWidget(self.list)
        body.addWidget(self.pages, 1)
        lay.addLayout(body, 1)
        row = QHBoxLayout()
        row.setContentsMargins(12, 6, 12, 0)
        self.btn_reset = QPushButton("Reset everything here")
        self.btn_close = QPushButton("Close")
        self.btn_reset.setAutoDefault(False)
        self.btn_close.setDefault(True)
        self.lbl_restart = QLabel("The new size shows after a restart.")
        self.lbl_restart.setProperty("dim", True)
        self.btn_restart = QPushButton("Restart now")
        self.btn_restart.setAutoDefault(False)
        row.addWidget(self.btn_reset)
        row.addStretch(1)
        row.addWidget(self.lbl_restart)
        row.addWidget(self.btn_restart)
        row.addWidget(self.btn_close)
        lay.addLayout(row)
        self.btn_reset.clicked.connect(self._reset)
        self.btn_close.clicked.connect(self.close)
        self.btn_restart.clicked.connect(self.restartRequested)
        access.make_keyboard(self)
        a.changed.connect(lambda _k: self.refresh())
        self.refresh()

    def sizeHint(self):
        return QSize(760, 620)

    def show_page(self, name: str):
        self.list.setCurrentRow(PAGES.index(name))

    def _reset(self):
        if QMessageBox.question(self, "Accessibility", "Set everything on these pages back?") == QMessageBox.Yes:
            self.a.reset()

    def refresh(self):
        self.refresh_form()
        self._refresh_access()
        waiting = abs(access.wanted_scale(self.a.qs) - self._scale) > 0.01
        self.lbl_restart.setVisible(waiting)
        self.btn_restart.setVisible(waiting)
