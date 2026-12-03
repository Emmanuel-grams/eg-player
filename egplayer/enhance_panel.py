"""The enhancements panel: sound, picture, comfort and subtitles, over the film."""
from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QButtonGroup, QComboBox, QHBoxLayout, QLabel, QPushButton, QStackedWidget, QVBoxLayout

from . import access, motion, theme
from .enhance import Enhance
from .form import Form
from .slidepanel import SlidePanel

SLEEP = ((0, "Off"), (15, "15"), (30, "30"), (45, "45"), (60, "60 min"), (-1, "End of video"))


class EnhancePanel(SlidePanel, Form):
    sleepChosen = Signal(int)
    accessRequested = Signal(str)  # which page
    equalizerRequested = Signal()

    def __init__(self, e: Enhance, a: access.Access, viewer):
        super().__init__(viewer, "enhancePanel", 420)
        self.e, self.a = e, a
        self._start_form(e)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(6, 14, 4, 8)
        lay.setSpacing(6)
        head = QHBoxLayout()
        head.setContentsMargins(12, 0, 8, 0)
        t = QLabel("Enhancements")
        t.setObjectName("queueTitle")
        head.addWidget(t)
        head.addStretch(1)
        self.btn_reset = theme.icon_button("undo", "Everything back to the original", 13)
        self.btn_close = theme.icon_button("close", "Close (E)", 12)
        head.addWidget(self.btn_reset)
        head.addWidget(self.btn_close)
        lay.addLayout(head)
        tabs = QHBoxLayout()
        tabs.setContentsMargins(10, 2, 10, 4)
        tabs.setSpacing(4)
        self.pages = motion.pages(QStackedWidget(), 6)
        group = QButtonGroup(self)
        for i, (name, build) in enumerate((("Sound", self._sound), ("Picture", self._picture), ("Comfort", self._comfort),
                                           ("Subtitles", self._subtitles))):
            b = QPushButton(name)
            b.setObjectName("segment")
            b.setCheckable(True)
            b.setChecked(i == 0)
            b.setFocusPolicy(Qt.NoFocus)
            group.addButton(b)
            b.clicked.connect(lambda _=False, k=i: self.pages.setCurrentIndex(k))
            tabs.addWidget(b, 1)
            self.pages.addWidget(self._page(build))
        lay.addLayout(tabs)
        lay.addWidget(self.pages, 1)
        self.where = QLabel()
        self.where.setProperty("dim", True)
        self.where.setWordWrap(True)
        self.where.setContentsMargins(14, 2, 14, 2)
        lay.addWidget(self.where)
        self.btn_reset.clicked.connect(e.reset)
        self.btn_close.clicked.connect(self.close_panel)
        e.changed.connect(lambda _k: self.refresh())
        a.changed.connect(lambda _k: self.refresh())
        access.make_keyboard(self)
        self.refresh()

    # ---------------------------------------------------------------- pages
    def _sound(self):
        self._title("Night mode", "Evens out loud and quiet, so you don't reach for the volume.")
        self._choice("night", ("off", "Off"), ("light", "Light"), ("strong", "Strong"))
        self._title("Clearer voices", "Lifts speech over music and effects.")
        self._choice("voices", ("off", "Off"), ("on", "Clear"), ("more", "Clearer"))
        self._title("Equalizer", "Ten bands, with presets. In the normal player too.")
        b = QPushButton("Open the equalizer…")
        b.setAutoDefault(False)
        b.setFocusPolicy(Qt.NoFocus)
        b.clicked.connect(self.equalizerRequested)
        self._box.addWidget(b)
        self._title("Headphones")
        self._check("headphones", "Softer stereo for headphones", "Lets a little of each side reach the other ear, as with loudspeakers.")
        self._title("Output")
        self.device = QComboBox()
        self.device.setFocusPolicy(Qt.NoFocus)
        self.device.setAccessibleName("Where the sound plays")
        self.device.activated.connect(lambda i: self.e.set("device", self.device.itemData(i)))
        self._box.addWidget(self.device)
        self._check("passthrough", "Surround sound untouched to a receiver (HDMI)", "Night mode and clearer voices can't work then.")

    def _picture(self):
        self._title("Look")
        self._segments((("original", "Original"), ("cinema", "Cinema"), ("bright", "Bright room")), lambda: self.e["preset"], self.e.use_preset)
        self._segments((("night", "Night"), ("restore", "Old video"), ("custom", "Custom")), lambda: self.e["preset"],
                       lambda v: self.e.use_preset(v) if v != "custom" else self.refresh())
        self._slider("brightness", "Brightness", -50, 50)
        self._slider("contrast", "Contrast", -50, 50)
        self._slider("saturation", "Colour", -100, 60)
        self._slider("gamma", "Shadows", -40, 40)
        self._slider("warmth", "Warmth", 0, 100)
        self._title("Smooth gradients", "Removes the bands in dark scenes and skies.")
        self._choice("deband", ("off", "Off"), ("light", "Light"), ("strong", "Strong"))
        self._title("Detail")
        self._slider("sharpen", "Sharpen", 0, 100)
        self._slider("grain", "Film grain", 0, 100)
        self._title("Shape", "Remove bars: cuts off black bars that are part of the video.")
        self._choice("fit", ("whole", "Whole picture"), ("bars", "Remove bars"), ("fill", "Fill screen"))
        self._title("Ambient glow", "The film's colours in the black bars.")
        self._slider("glow", "Glow", 0, 100)
        self._title("Smoother motion", "Experimental. Match fits the film to the screen's refresh; Smooth also blends frames. "
                                       "It switches itself off if the screen can't keep up.")
        self._choice("motion", ("off", "Off"), ("match", "Match"), ("smooth", "Smooth"))
        self._title("HDR films")
        self._choice("hdr", ("auto", "Automatic"), ("bright", "Brighter"), ("detail", "Highlights"))
        self._check("deinterlace", "Smooth out old TV and DVD recordings (deinterlace)")

    def _comfort(self):
        self._title("Dim the other monitors", "They light up again while the pointer is on them.")
        self._slider("dim", "Dim", 0, 95, " %")
        self._title("Sleep timer")
        self._segments(SLEEP[:4], lambda: self._sleep, self.sleepChosen.emit)
        self._segments(SLEEP[4:], lambda: self._sleep, self.sleepChosen.emit)
        self.sleep_left = QLabel()
        self.sleep_left.setProperty("dim", True)
        self._box.addWidget(self.sleep_left)
        self._title("Skip intros", "From the video's chapters, or by comparing the sound of neighbouring episodes.")
        self._choice("skip_intro", ("off", "Off"), ("button", "Button"), ("auto", "Automatic"))
        self._title("Skip credits")
        self._choice("skip_credits", ("off", "Off"), ("button", "Button"), ("auto", "Automatic"))
        self._title("Watching")
        self._check("smart_subs", "Subtitles when you need them", "Shown for a moment after skipping back, and while muted.")
        self._check("still", "Ask \"Are you still watching?\"", "After 3 videos and 90 minutes without touching anything.")
        self._check("remember_queue", "Remember the queue")
        self._check("media_controls", "Windows media controls and media keys", "The video shows in the volume menu and on the lock screen.")
        self._check("everywhere", "Use these in the normal player too", "Otherwise they work in movie mode only.")
        self._more("Accessibility settings…", "Seeing")

    def _more(self, text: str, page: str):
        b = QPushButton(text)
        b.setObjectName("linkButton")
        b.setCursor(Qt.PointingHandCursor)
        b.setFocusPolicy(Qt.NoFocus)
        b.clicked.connect(lambda: self.accessRequested.emit(page))
        self._box.addSpacing(8)
        self._box.addWidget(b, 0, Qt.AlignLeft)

    def _subtitles(self):
        self._settings = self.a  # they apply everywhere, so they're kept with the accessibility settings
        self._title("Style", "For ordinary subtitles and automatic captions.")
        self._choice("sub_style", ("outline", "Outline"), ("shadow", "Shadow"), ("box", "Box"), ("none", "Plain"))
        self._title("Colour")
        self._choice("sub_color", ("#FFFFFF", "White"), ("#FFE34D", "Yellow"), ("#B9E4FF", "Blue"), ("#C8C8C8", "Grey"))
        self._title("Size and height")
        self._slider("sub_scale", "Size", 50, 300, " %", 5)
        self._slider("sub_pos", "Height", 10, 100, " %", 5)
        self._more("Font, box and ready-made styles…", "Captions")
        self._note("Their timing is in the Subtitles menu.")
        self._settings = self.e

    # ---------------------------------------------------------------- state
    _sleep = 0

    def set_sleep(self, mode: int, left: float):
        self._sleep = mode
        self.sleep_left.setText(f"{int(left // 60) + 1} min left" if mode > 0 else "Stops when this video ends" if mode == -1 else "")
        for f in self._sync:
            f()

    def set_devices(self, devices: list[dict], current: str):
        self.device.blockSignals(True)
        self.device.clear()
        for d in devices:
            self.device.addItem(d.get("description") or d.get("name"), d.get("name"))
        i = self.device.findData(current)
        self.device.setCurrentIndex(max(0, i))
        self.device.blockSignals(False)

    def refresh(self):
        self.refresh_form()
        self.where.setText("" if self.e["everywhere"] else "Sound and picture changes work in movie mode. The normal player shows the original.")
