"""'Make Lyrelight the default' guide: opens its page in Windows Settings and tracks the types as they change."""
from __future__ import annotations

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QBrush, QColor, QGuiApplication
from PySide6.QtWidgets import (QDialog, QHBoxLayout, QHeaderView, QLabel, QProgressBar, QPushButton, QTreeWidget,
                               QTreeWidgetItem, QVBoxLayout)

from . import defaultapp, theme



class DefaultPlayerDialog(QDialog):
    def __init__(self, parent=None, auto: bool = False):
        """auto: start right away (the user ticked the installer's checkbox)."""
        super().__init__(parent)
        self.setWindowTitle("Default video player")
        self.setWindowFlag(Qt.WindowStaysOnTopHint, True)  # stays readable next to Windows Settings
        self.setWindowFlag(Qt.WindowContextHelpButtonHint, False)
        self.resize(430, 620)
        lay = QVBoxLayout(self)
        lay.setSpacing(9)
        self.head = QLabel()
        self.head.setWordWrap(True)
        lay.addWidget(self.head)
        self.bar = QProgressBar()
        self.bar.setRange(0, len(defaultapp.VIDEO_TYPES))
        self.bar.setFormat("%v of %m video types")
        lay.addWidget(self.bar)
        self.help = QLabel()
        self.help.setWordWrap(True)
        self.help.setTextFormat(Qt.RichText)
        lay.addWidget(self.help)

        self.tree = QTreeWidget()
        self.tree.setColumnCount(2)
        self.tree.setHeaderLabels(["Type", "Opens with"])
        self.tree.setRootIsDecorated(False)
        self.tree.setSelectionMode(QTreeWidget.NoSelection)
        self.tree.setFocusPolicy(Qt.NoFocus)
        self.tree.header().setSectionResizeMode(0, QHeaderView.ResizeToContents)
        self.items: dict[str, QTreeWidgetItem] = {}
        for title, exts in (("Most common", defaultapp.COMMON),
                            ("Other video types", defaultapp.VIDEO_TYPES[len(defaultapp.COMMON):])):
            group = QTreeWidgetItem([title])
            f = group.font(0)
            f.setBold(True)
            group.setFont(0, f)
            group.setFlags(Qt.ItemIsEnabled)
            self.tree.addTopLevelItem(group)
            group.setFirstColumnSpanned(True)
            for e in exts:
                it = QTreeWidgetItem([f".{e}", ""])
                group.addChild(it)
                self.items[e] = it
            group.setExpanded(True)
        lay.addWidget(self.tree, 1)

        row = QHBoxLayout()
        self.btn_go = QPushButton("Make default")
        self.btn_go.setProperty("accent", True)
        self.btn_close = QPushButton("Close")
        for b in (self.btn_go, self.btn_close):
            b.setAutoDefault(False)
        row.addStretch(1)
        row.addWidget(self.btn_close)
        row.addWidget(self.btn_go)
        lay.addLayout(row)
        self.btn_go.clicked.connect(self.start)
        self.btn_close.clicked.connect(self.accept)

        self._started = False
        self._timer = QTimer(self, interval=1500, timeout=self.refresh)
        self._timer.start()
        self.refresh()
        self._place()
        if auto:
            QTimer.singleShot(600, self.start)

    def _place(self):
        """Top right of the screen, so Windows Settings stays visible beside it."""
        scr = self.parentWidget().screen() if self.parentWidget() else QGuiApplication.primaryScreen()
        g = scr.availableGeometry()
        self.resize(self.width(), min(self.height(), g.height() - 80))
        self.move(g.right() - self.width() - 24, g.top() + 40)

    def start(self):
        self._started = True
        self.refresh()
        if self._pending():
            defaultapp.open_settings()

    def _pending(self) -> list[str]:
        return [e for e, ok in self._state.items() if not ok]

    def refresh(self):
        self._state = {}
        for e, it in self.items.items():
            ok = self._state[e] = defaultapp.is_ours(e)
            it.setText(0, f"{'✓' if ok else '  '}  .{e}")
            it.setText(1, "Lyrelight" if ok else defaultapp.app_name(e) or "—")
            brush = QBrush(QColor(theme.pick("#7fc99a", theme.GOOD))) if ok else QBrush(QColor(theme.TEXT_DIM))
            it.setForeground(0, brush)
            it.setForeground(1, brush)
        done = sum(self._state.values())
        self.bar.setValue(done)
        left = len(self._pending())
        left_common = [e for e in defaultapp.COMMON if not self._state[e]]
        big = "<span style='font-size:15px; font-weight:600'>{}</span>"
        if not left:
            self.head.setText(big.format("Lyrelight is your default video player"))
            self.help.setText("Every video type opens with Lyrelight.")
        elif not left_common:
            self.head.setText(big.format("Lyrelight is your default video player"))
            self.help.setText(f"All the common types are done. The other {left} are optional.")
        else:
            self.head.setText(big.format("Make Lyrelight your default video player"))
            if self._started:
                self.help.setText(
                    "Windows only lets <b>you</b> change default apps. On the Settings page that opened, click the app "
                    "shown under <b>.{}</b>, choose <b>Lyrelight</b>, then <b>Set default</b>. Do the same for the other "
                    "types not ticked below; this list updates as you go. The common types are enough for almost every "
                    "video.".format(left_common[0]))
            else:
                self.help.setText(
                    "Windows only lets <b>you</b> change default apps. <b>Make default</b> opens Lyrelight's page in "
                    "Windows Settings, and this list shows which types are done.")
        self.btn_go.setText("Open Windows Settings" if self._started else "Make default")
        self.btn_go.setVisible(bool(left))
