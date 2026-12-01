"""Which parts of a settings file to take."""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtGui import QFontMetrics
from PySide6.QtWidgets import QCheckBox, QDialog, QHBoxLayout, QLabel, QPushButton, QVBoxLayout

from . import access
from .backup import Backup


class RestoreDialog(QDialog):
    def __init__(self, b: Backup, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Restore settings")
        self.setMinimumWidth(430)
        lay = QVBoxLayout(self)
        lay.setSpacing(8)
        t = QLabel(f"Settings saved {b.made}" if b.made else "Settings")
        t.setObjectName("enhanceTitle")
        lay.addWidget(t)
        plain = [k for k in b.settings if not k.startswith("library/")]
        folders = b.settings.get("library/folders") or []
        n_lists = sum(len(v) for v in b.lists.values())
        self.boxes: dict[str, QCheckBox] = {}
        for key, text, n in (("settings", f"Settings ({len(plain)}): replace the ones here", len(plain)),
                             ("folders", f"Where the media browser looks ({len(folders)} folder{'' if len(folders) == 1 else 's'}): replace",
                              len(folders) or ("library/whole_pc" in b.settings)),
                             ("positions", f"Where videos were stopped ({len(b.positions)}): add", len(b.positions)),
                             ("lists", f"Favourites and watch list ({n_lists}): add", n_lists),
                             ("queue", f"Queue ({len(b.queue)}): add", len(b.queue))):
            c = QCheckBox(text)
            c.setEnabled(bool(n))
            c.setChecked(bool(n) and key != "queue")
            lay.addWidget(c)
            self.boxes[key] = c
            for f in folders[:6] if key == "folders" else ():
                lab = QLabel(QFontMetrics(self.font()).elidedText(f, Qt.ElideMiddle, 420))
                lab.setProperty("dim", True)
                lab.setContentsMargins(22, 0, 0, 0)
                lay.addWidget(lab)
        n = b.left_out
        note = QLabel((f"{n} {'entry is' if n == 1 else 'entries are'} left out: unknown, damaged, or not safe to take from a file "
                       "(such as folders on other computers). " if n else "") + "EG Player starts anew afterwards.")
        note.setProperty("dim", True)
        note.setWordWrap(True)
        lay.addWidget(note)
        row = QHBoxLayout()
        row.addStretch(1)
        no, yes = QPushButton("Cancel"), QPushButton("Restore")
        yes.setProperty("accent", True)
        yes.setDefault(True)
        row.addWidget(no)
        row.addWidget(yes)
        lay.addLayout(row)
        no.clicked.connect(self.reject)
        yes.clicked.connect(self.accept)
        access.make_keyboard(self)

    def what(self) -> set[str]:
        return {k for k, c in self.boxes.items() if c.isChecked()}
