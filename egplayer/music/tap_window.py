"""The window for timing a song's lyrics by tapping (tapping.py): the song plays in the music player; Space as each line begins,
or, word by word, as each word does."""
from __future__ import annotations

import html
import os

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QFont, QKeySequence, QShortcut
from PySide6.QtWidgets import (QAbstractItemView, QCheckBox, QDoubleSpinBox, QHBoxLayout, QHeaderView, QLabel, QMessageBox,
                               QPlainTextEdit, QPushButton, QStackedWidget, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget)

from .. import access, paths, theme
from . import lyrics as lyr
from . import tapping
from .ui import clock, font

HELP = ("Press Space as each line begins. Backspace takes the last one back and plays from a little before it; ← and → move the "
        "chosen line by a tenth of a second (with Shift, half a second); Enter plays from the chosen line. Blank lines are timed too: "
        "the lyrics clear there.")
HELP_WORDS = ("Press Space as each word begins: the word lit above is the one due. Backspace takes the last word back and plays from "
              "a little before it; ← and → move the chosen line with its words; Enter plays from the chosen line, to tap it again. "
              "Blank lines are tapped once: the lyrics clear there.")


def _stamp(t: float | None) -> str:
    return "—" if t is None else clock(t, True)


class TapWindow(QWidget):
    def __init__(self, page, row):
        super().__init__(None, Qt.Window)
        self.page, self.qs, self.pl = page, page.qs, page.player
        self.row = row
        self.quitting = False
        self._speed = None                # the speed before Slower, given back
        self.setWindowTitle(f"Time the lyrics — {paths.APP_NAME}")
        self.resize(760, 640)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(14, 12, 14, 12)
        lay.setSpacing(8)
        head = QLabel("Time the lyrics")
        head.setFont(font(15, QFont.DemiBold))
        self.song = QLabel("")
        self.song.setProperty("dim", True)
        top = QHBoxLayout()
        top.addWidget(head)
        top.addSpacing(8)
        top.addWidget(self.song, 1)
        lay.addLayout(top)

        self.stack = QStackedWidget()
        # the words, when there are none yet (or they're being changed)
        words = QWidget()
        w = QVBoxLayout(words)
        w.setContentsMargins(0, 0, 0, 0)
        note = QLabel("Paste or type the words, a line for each line that's sung. A blank line between verses.")
        note.setWordWrap(True)
        note.setProperty("dim", True)
        self.text = QPlainTextEdit()
        self.text.setAccessibleName("The words")
        self.text.setPlaceholderText("The words of the song…")
        use = QPushButton("Use these words")
        use.setProperty("accent", True)
        use.clicked.connect(self._use_words)
        b = QHBoxLayout()
        b.addStretch(1)
        b.addWidget(use)
        w.addWidget(note)
        w.addWidget(self.text, 1)
        w.addLayout(b)
        self.stack.addWidget(words)

        # the lines, timed as they're tapped
        timing = QWidget()
        t = QVBoxLayout(timing)
        t.setContentsMargins(0, 0, 0, 0)
        t.setSpacing(8)
        self.helpme = QLabel(HELP)
        self.helpme.setWordWrap(True)
        self.helpme.setProperty("dim", True)
        t.addWidget(self.helpme)
        self.due = QLabel("")                         # by word: the line being tapped, its next word lit
        self.due.setTextFormat(Qt.RichText)
        self.due.setWordWrap(True)
        self.due.setFont(font(20, QFont.DemiBold))
        self.due.setMinimumHeight(64)
        self.due.setAccessibleName("The word due")
        theme.styled(self.due, lambda: f"background: {theme.FIELD}; border-radius: 10px; padding: 10px 14px;")
        t.addWidget(self.due)
        self.table = QTableWidget(0, 3)
        self.table.setHorizontalHeaderLabels(["Begins", "Line", "Words"])
        h = self.table.horizontalHeader()
        h.setSectionResizeMode(0, QHeaderView.ResizeToContents)
        h.setSectionResizeMode(1, QHeaderView.Stretch)
        h.setSectionResizeMode(2, QHeaderView.ResizeToContents)
        self.table.verticalHeader().hide()
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.setFocusPolicy(Qt.NoFocus)          # Space, arrows and Backspace are the window's
        self.table.setAccessibleName("Lines")
        self.table.cellClicked.connect(lambda r, _c: self._choose(r))
        self.table.cellDoubleClicked.connect(lambda r, _c: self._play_line(r))
        t.addWidget(self.table, 1)
        keys = QHBoxLayout()
        self.btn_play = QPushButton("Play")
        self.btn_play.clicked.connect(self._toggle)
        self.btn_tap = QPushButton("Tap  (Space)")
        self.btn_tap.setProperty("accent", True)
        self.btn_tap.setMinimumWidth(150)
        self.btn_tap.clicked.connect(self.tap)
        self.btn_back = QPushButton("Back a line")
        self.btn_back.setToolTip("Backspace")
        self.btn_back.clicked.connect(self.back)
        self.btn_early = QPushButton("−0.1 s")
        self.btn_early.setAccessibleName("Earlier by a tenth of a second")
        self.btn_early.clicked.connect(lambda: self._nudge(-0.1))
        self.btn_late = QPushButton("+0.1 s")
        self.btn_late.setAccessibleName("Later by a tenth of a second")
        self.btn_late.clicked.connect(lambda: self._nudge(0.1))
        self.btn_from = QPushButton("Play from this line")
        self.btn_from.setToolTip("Enter")
        self.btn_from.clicked.connect(lambda: self._play_line(self._chosen()))
        for x in (self.btn_play, self.btn_tap, self.btn_back, self.btn_early, self.btn_late, self.btn_from):
            x.setFocusPolicy(Qt.NoFocus)
            keys.addWidget(x)
        keys.addStretch(1)
        t.addLayout(keys)
        opts = QHBoxLayout()
        self.by_word = QCheckBox("Word by word")
        self.by_word.setFocusPolicy(Qt.NoFocus)
        self.by_word.setToolTip("Each tap times the next word, for lyrics that light up word by word as they're sung")
        self.by_word.setChecked(self.qs.value("lyrics/tap_words", False, type=bool))
        self.by_word.toggled.connect(self._by_word)
        opts.addWidget(self.by_word)
        opts.addSpacing(16)
        self.slow = QCheckBox("Slower while timing (0.75x)")
        self.slow.setFocusPolicy(Qt.NoFocus)
        self.slow.toggled.connect(self._slower)
        opts.addWidget(self.slow)
        opts.addSpacing(16)
        opts.addWidget(QLabel("Taps count"))
        self.react = QDoubleSpinBox()
        self.react.setRange(0.0, 0.6)
        self.react.setSingleStep(0.05)
        self.react.setDecimals(2)
        self.react.setSuffix(" s early")
        self.react.setAccessibleName("How early taps count")
        self.react.setToolTip("The time it takes to react: a tap comes a little after the line began")
        self.react.setValue(float(self.qs.value("lyrics/react", tapping.REACT, type=float)))
        self.react.valueChanged.connect(lambda v: self.qs.setValue("lyrics/react", float(v)))
        opts.addWidget(self.react)
        opts.addStretch(1)
        t.addLayout(opts)
        self.stack.addWidget(timing)
        lay.addWidget(self.stack, 1)

        foot = QHBoxLayout()
        self.btn_over = QPushButton("Start over")
        self.btn_over.setToolTip("Every line untimed again")
        self.btn_over.clicked.connect(self._start_over)
        self.btn_words = QPushButton("Change the words…")
        self.btn_words.clicked.connect(self._edit_words)
        self.state = QLabel("")
        self.state.setProperty("dim", True)
        self.lrc = QCheckBox("Also save beside the song as .lrc")
        self.lrc.setToolTip("Other players find it there too. Without it, the times are kept in Lyrelight only.")
        self.lrc.setChecked(self.qs.value("lyrics/tap_lrc", False, type=bool))
        self.lrc.toggled.connect(lambda v: self.qs.setValue("lyrics/tap_lrc", bool(v)))
        self.btn_keep = QPushButton("Keep these times")
        self.btn_keep.clicked.connect(self.keep)
        for x in (self.btn_over, self.btn_words):
            foot.addWidget(x)
        foot.addSpacing(10)
        foot.addWidget(self.state, 1)
        foot.addWidget(self.lrc)
        foot.addWidget(self.btn_keep)
        lay.addLayout(foot)

        for k, f in ((Qt.Key_Space, self.tap), (Qt.Key_Backspace, self.back), (Qt.Key_Return, lambda: self._play_line(self._chosen())),
                     (Qt.Key_Enter, lambda: self._play_line(self._chosen())), (Qt.Key_Up, lambda: self._move(-1)),
                     (Qt.Key_Down, lambda: self._move(1)), (Qt.Key_Left, lambda: self._nudge(-0.1)), (Qt.Key_Right, lambda: self._nudge(0.1)),
                     (Qt.SHIFT | Qt.Key_Left, lambda: self._nudge(-0.5)), (Qt.SHIFT | Qt.Key_Right, lambda: self._nudge(0.5))):
            s = QShortcut(QKeySequence(k), timing)
            s.setContext(Qt.WidgetWithChildrenShortcut)
            s.activated.connect(f)
        QShortcut(QKeySequence("Ctrl+S"), self, self.keep)
        self.pl.positionChanged.connect(self._sung)
        self.pl.stateChanged.connect(self._state)
        self.pl.songChanged.connect(self._state)
        access.make_keyboard(self)
        self.stack.currentChanged.connect(lambda _i: self._show_due())
        self.load(row)
        self._by_word(self.by_word.isChecked())

    # ------------------------------------------------------------------ the song and its words
    def load(self, row):
        self.row = row
        self.song.setText(" — ".join(x for x in (row.title or os.path.basename(row.path), row.artist or "") if x))
        now = self.pl.now()
        ly = self.pl.lyrics if now is not None and (now.path, now.sub) == (row.path, row.sub) else lyr.find(row.path, row.sub or 0, row.title or "")
        texts = [x.text for x in ly.lines] if ly else []
        timed = bool(ly and ly.timed)
        self.tapper = tapping.Tapper(texts, [x.at for x in ly.lines] if timed else None, self.react.value(),
                                     [[t for t, _w in x.words] for x in ly.lines] if timed else None)
        self.tapper.set_by_word(self.by_word.isChecked())
        if texts:
            self._fill()
            self.stack.setCurrentIndex(1)
        else:
            self.text.clear()
            self.stack.setCurrentIndex(0)
        self._state()

    def _use_words(self):
        texts = tapping.texts_of(self.text.toPlainText())
        if not texts:
            self.text.setFocus()
            return
        old = {x: (t, w) for x, t, w in zip(self.tapper.texts, self.tapper.times, self.tapper.wtimes)}   # lines that stayed keep their times
        self.tapper = tapping.Tapper(texts, [old.get(x, (None, None))[0] for x in texts], self.react.value(),
                                     [old.get(x, (None, None))[1] for x in texts])
        self.tapper.set_by_word(self.by_word.isChecked())
        self.tapper.changed = True
        self._fill()
        self.stack.setCurrentIndex(1)
        self.setFocus()

    def _edit_words(self):
        self.text.setPlainText("\n".join(self.tapper.texts))
        self.stack.setCurrentIndex(0)
        self.text.setFocus()

    def _fill(self):
        tp = self.tapper
        self.table.setRowCount(len(tp))
        for i, x in enumerate(tp.texts):
            a = QTableWidgetItem(_stamp(tp.times[i]))
            a.setTextAlignment(int(Qt.AlignRight | Qt.AlignVCenter))
            a.setFont(font(12, mono=True))
            b = QTableWidgetItem(x or "(a pause: the lyrics clear)")
            if not x:
                b.setForeground(QColor(theme.TEXT_DIM))
            c = QTableWidgetItem("")
            c.setTextAlignment(int(Qt.AlignRight | Qt.AlignVCenter))
            self.table.setItem(i, 0, a)
            self.table.setItem(i, 1, b)
            self.table.setItem(i, 2, c)
        self._marks()

    def _marks(self):
        """The line due (chosen), lines out of order in red, how many are timed"""
        tp = self.tapper
        wrong = set(tp.wrong())
        for i in range(len(tp)):
            a = self.table.item(i, 0)
            if a is None:
                continue
            a.setText(_stamp(tp.times[i]))
            a.setForeground(QColor(theme.BAD) if i in wrong else QColor(theme.TEXT if tp.times[i] is not None else theme.TEXT_DIM))
            c = self.table.item(i, 2)
            n = len(tp.wtimes[i])
            if c is not None:
                c.setText(f"{tp.words_timed(i)} of {n}" if n else "")
        if tp.at < len(tp):
            self.table.selectRow(tp.at)
            self.table.scrollToItem(self.table.item(tp.at, 1), QAbstractItemView.PositionAtCenter)
        else:
            self.table.clearSelection()
        n = sum(t is not None for t in tp.times)
        self.state.setText(f"{n} of {len(tp)} lines timed" + (f", {len(wrong)} before the line above" if wrong else "")
                           + (". Every line is timed." if tp.done and len(tp) else ""))
        self._show_due()

    def _show_due(self):
        """By word: the line being tapped, the words tapped in it, the one due lit, the rest still to come"""
        tp = self.tapper
        on = tp.by_word and self.stack.currentIndex() == 1
        self.due.setVisible(on)
        self.table.setColumnHidden(2, not tp.by_word)
        if not on:
            return
        if tp.at >= len(tp):
            self.due.setText(f"<span style='color:{theme.TEXT_DIM}'>Every word is tapped.</span>")
            return
        ws = tp.words(tp.at)
        if not ws:
            self.due.setText(f"<span style='color:{theme.TEXT_DIM}'>(a pause: the lyrics clear)</span>")
            return
        bits = []
        for j, w in enumerate(ws):
            w = html.escape(w)
            if j < tp.wat:
                bits.append(f"<span style='color:{theme.TEXT}'>{w}</span>")
            elif j == tp.wat:
                bits.append(f"<span style='color:{theme.ACCENT}; text-decoration: underline'>{w}</span>")
            else:
                bits.append(f"<span style='color:{theme.TEXT_DIM}'>{w}</span>")
        self.due.setText(" ".join(bits))

    def _by_word(self, on: bool):
        self.qs.setValue("lyrics/tap_words", bool(on))
        self.tapper.set_by_word(on)
        self.helpme.setText(HELP_WORDS if on else HELP)
        self.btn_back.setText("Back a word" if on else "Back a line")
        self._marks()

    # ------------------------------------------------------------------ tapping
    def _here(self) -> bool:
        r = self.pl.now()
        return r is not None and (r.path, r.sub) == (self.row.path, self.row.sub)

    def _toggle(self):
        if not self._here():
            self._play_from(0.0)
            return
        self.pl.toggle()

    def _play_from(self, t: float):
        """The song from t seconds (it's started if it isn't the one playing: put first in the queue, which stays)"""
        pl = self.pl
        if not self._here():
            at = next((i for i, r in enumerate(pl.queue.items) if (r.path, r.sub) == (self.row.path, self.row.sub)), -1)
            if at < 0:
                pl.add([self.row], soon=True, chosen=True)
                at = next((i for i, r in enumerate(pl.queue.items) if (r.path, r.sub) == (self.row.path, self.row.sub)), -1)
            if at < 0:
                return
            pl._begin(at, t)
            return
        pl.seek(t)
        if not pl.playing or pl.paused:
            pl.set_paused(False)

    def tap(self):
        if self.stack.currentIndex() != 1 or not self._here() or not self.pl.playing or self.pl.paused:
            if self.stack.currentIndex() == 1 and not (self._here() and self.pl.playing):
                self.state.setText("Play the song first (the Play button), then tap as each line begins.")
            return
        self.tapper.react = self.react.value() * self.pl.speed    # in the song's seconds
        if self.tapper.tap(self.pl.pos) >= 0:
            self._marks()

    def back(self):
        if self.stack.currentIndex() != 1:
            return
        t = self.tapper.back()
        self._marks()
        if self._here() and self.pl.playing:
            self.pl.seek(t)

    def _chosen(self) -> int:
        r = self.table.currentRow()
        return r if r >= 0 else self.tapper.at

    def _choose(self, i: int):
        self.tapper.choose(i)
        self._marks()

    def _move(self, d: int):
        self._choose(max(0, min(len(self.tapper) - 1, self._chosen() + d)))

    def _nudge(self, dt: float):
        i = self._chosen()
        self.tapper.nudge(i, dt)
        self._marks()
        self.table.selectRow(i)

    def _play_line(self, i: int):
        if 0 <= i < len(self.tapper):
            self.tapper.choose(i)
            self._play_from(self.tapper.from_here(i))
            self._marks()

    def _start_over(self):
        if any(t is not None for t in self.tapper.times) and QMessageBox.question(
                self, "Start over", "Untime every line?") != QMessageBox.Yes:
            return
        self.tapper.clear()
        self._marks()
        if self._here():
            self.pl.seek(0.0)

    def _slower(self, on: bool):
        pl = self.pl
        if on:
            self._speed = pl.speed
            pl.set_tempo(0.75, pl.pitch)
        elif self._speed is not None:
            pl.set_tempo(self._speed, pl.pitch)
            self._speed = None

    # ------------------------------------------------------------------ the player
    def _state(self, *_a):
        here = self._here()
        pl = self.pl
        self.btn_play.setText("Pause" if here and pl.playing and not pl.paused else "Play")
        on = here and pl.playing and not pl.paused
        self.btn_tap.setEnabled(on)
        if not here and pl.now() is not None:
            self.state.setText("Another song is playing: Play starts this one again.")

    def _sung(self, t: float):
        """The line being sung, marked by its time (once some are timed)"""
        if not self._here() or self.stack.currentIndex() != 1:
            return
        tp = self.tapper
        cur = -1
        for i, x in enumerate(tp.times):
            if x is not None and x <= t + 0.05:
                cur = i
        for i in range(len(tp)):
            b = self.table.item(i, 1)
            if b is not None:
                f = b.font()
                if f.bold() != (i == cur):
                    f.setBold(i == cur)
                    b.setFont(f)

    # ------------------------------------------------------------------ keeping
    def keep(self) -> bool:
        tp = self.tapper
        if not len(tp) or not any(t is not None for t in tp.times):
            self.state.setText("Nothing is timed yet.")
            return False
        lines, guessed = tp.lines(self.row.duration or 0.0)
        if guessed and QMessageBox.question(self, "Keep these times", f"{guessed} lines aren't timed: they're put evenly between the "
                                            "ones around them (and their words, if some were tapped, likewise). Keep them like "
                                            "that?") != QMessageBox.Yes:
            return False
        r = self.row
        lyr.save_draft(r.path, r.sub or 0, lines=lines, made="tapped")
        tp.changed = False
        self.pl.reload_lyrics()
        if self.lrc.isChecked():
            self.page.save_lyrics(r)
        else:
            self.page.tell("The times are kept in Lyrelight. Save beside the song as .lrc, in the lyrics' menu, for other players.")
        return True

    def closeEvent(self, e):
        if self.tapper.changed and not self.quitting and len(self.tapper):
            a = QMessageBox.question(self, "Time the lyrics", "Keep the times you tapped?",
                                     QMessageBox.Save | QMessageBox.Discard | QMessageBox.Cancel)
            if a == QMessageBox.Cancel or a == QMessageBox.Save and not self.keep():
                e.ignore()
                return
        if self.slow.isChecked():
            self.slow.setChecked(False)
        super().closeEvent(e)
