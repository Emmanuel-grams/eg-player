"""The "Create captions" dialog: language, quality, and the one-time download of a speech model. Also for lyrics by listening
(the Music page), with the same models."""
from __future__ import annotations

import html
import os
import threading

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (QButtonGroup, QCheckBox, QComboBox, QDialog, QHBoxLayout, QLabel, QProgressBar,
                               QPushButton, QRadioButton, QVBoxLayout)

from . import captions, theme


def mb(n: int) -> str:
    return f"{n / 1e6:.0f} MB"


class CaptionsDialog(QDialog):
    _progress = Signal(object, object)
    _downloaded = Signal(str)

    def __init__(self, qs, path: str = "", parent=None, lyrics: str = ""):
        """path: the video to make captions for; empty when only setting up automatic captions. lyrics: for lyrics by listening
        instead, what they're for ("“Song”", "12 songs"); "translate" at its end: the translation line alone"""
        super().__init__(parent)
        self.qs = qs
        self.lyrics = lyrics
        self.setWindowTitle("Lyrics by listening" if lyrics else "Create captions")
        self.setMinimumWidth(500)
        self._cancel = threading.Event()
        self._downloading = False
        lay = QVBoxLayout(self)
        lay.setSpacing(10)
        what = f"for <b>{html.escape(os.path.basename(path))}</b>" if path else "for your videos"
        if lyrics:
            only_tr = lyrics.endswith(" translate")
            name = html.escape(lyrics[: -len(" translate")] if only_tr else lyrics)
            head = QLabel(f"Lyrelight listens to {name} and makes a translation line, in English, under the lyrics." if only_tr else
                          f"Lyrelight listens to {name} and writes the words it hears, or times the lyrics there are, line by line "
                          f"and word by word. It all happens on this PC: nothing is uploaded, and no song is changed: what's made "
                          f"is a draft, kept apart.")
        else:
            head = QLabel(f"Lyrelight listens to the sound and writes captions {what}. It all happens on this PC: "
                          f"nothing is uploaded.")
        head.setWordWrap(True)
        head.setTextFormat(Qt.RichText)
        lay.addWidget(head)

        row = QHBoxLayout()
        row.addWidget(QLabel("Language spoken"))
        self.lang = QComboBox()
        self.lang.addItem("Detect automatically", "auto")
        for code, name in sorted(captions.LANGUAGES.items(), key=lambda kv: kv[1]):
            self.lang.addItem(name, code)
        if lyrics:
            row.itemAt(0).widget().setText("Language sung")
            at = self.lang.findData(str(qs.value("music/lyrics_language", "auto")))
            self.lang.setCurrentIndex(max(0, at))
        row.addWidget(self.lang, 1)
        lay.addLayout(row)

        lay.addWidget(QLabel("Quality"))
        self.group = QButtonGroup(self)
        chosen = qs.value("captions/model", captions.default_model())
        self._radios: dict[str, QRadioButton] = {}
        for m in captions.MODELS.values():
            r = QRadioButton()
            r.setChecked(m.key == chosen)
            self.group.addButton(r)
            self._radios[m.key] = r
            r.toggled.connect(self._update)
            lay.addWidget(r)
        if not any(r.isChecked() for r in self._radios.values()):
            self._radios[captions.default_model()].setChecked(True)

        self.chk_translate = QCheckBox("Translate to English")
        self.chk_translate.setChecked(bool(qs.value("captions/translate", False, type=bool)))
        self.chk_beside = QCheckBox("Also save an .srt file next to the video, for other players")
        self.chk_beside.setChecked(bool(qs.value("captions/beside", False, type=bool)))
        self.chk_auto = QCheckBox("From now on, do this by itself for videos without subtitles")
        self.chk_auto.setChecked(bool(qs.value("captions/auto", False, type=bool)) or not path)
        for c in (self.chk_translate, self.chk_beside, self.chk_auto):
            lay.addWidget(c)
        self.chk_auto.setVisible(bool(path))
        if lyrics:
            self.chk_translate.setText("Also a translation line, in English, where it's sung in another language")
            self.chk_translate.setChecked(lyrics.endswith(" translate") or bool(qs.value("music/lyrics_translate", False, type=bool)))
            self.chk_translate.setVisible(not lyrics.endswith(" translate"))
            self.chk_beside.hide()
            self.chk_auto.hide()
        note = QLabel("Singing is harder to hear than speech, so some words can come out wrong: what's made is marked as a draft. "
                      "Lyrics there are stay as they are; only when each line and word is sung is worked out. The speech models "
                      "are the ones captions use." if lyrics else
                      "Captions appear while they're being made, so you can keep watching. It works best in English and "
                      "other widely spoken languages. Names, accents, music and several people talking at once can "
                      "come out wrong.")
        note.setProperty("dim", True)
        note.setWordWrap(True)
        lay.addWidget(note)
        self.bar = QProgressBar()
        self.bar.hide()
        lay.addWidget(self.bar)
        self.lbl = QLabel()
        self.lbl.setWordWrap(True)
        self.lbl.hide()
        lay.addWidget(self.lbl)
        bottom = QHBoxLayout()
        bottom.addStretch(1)
        self.btn_cancel = QPushButton("Cancel")
        self.btn_cancel.setAutoDefault(False)
        self.btn_ok = QPushButton()
        self.btn_ok.setDefault(True)
        bottom.addWidget(self.btn_cancel)
        bottom.addWidget(self.btn_ok)
        lay.addLayout(bottom)
        self.btn_cancel.clicked.connect(self.reject)
        self.btn_ok.clicked.connect(self._go)
        self._progress.connect(self._on_progress)
        self._downloaded.connect(self._on_downloaded)
        self._for_video = bool(path)
        self._update()

    @property
    def model(self) -> str:
        return next((k for k, r in self._radios.items() if r.isChecked()), captions.default_model())

    def _update(self, *_):
        for k, r in self._radios.items():
            m = captions.MODELS[k]
            have = "downloaded" if captions.has_model(k) else f"{mb(m.size)} download, once"
            r.setText(f"{m.label}: {m.note}  ({have})")
        m = captions.MODELS[self.model]
        self.chk_translate.setEnabled(m.translates and not self._downloading)
        self.chk_translate.setToolTip("" if m.translates else "The Best model can't translate; choose Fast or Balanced.")
        verb = "start" if self._for_video or self.lyrics else "turn on"
        self.btn_ok.setText(verb.capitalize() if captions.has_model(m.key) else f"Download {mb(m.size)} and {verb}")

    def _go(self):
        if captions.has_model(self.model):
            self._done()
            return
        self._downloading = True
        self._cancel.clear()
        for w in (*self._radios.values(), self.lang, self.chk_translate, self.chk_beside, self.chk_auto, self.btn_ok):
            w.setEnabled(False)
        self.lbl.hide()
        self.bar.setRange(0, 1000)
        self.bar.setValue(0)
        self.bar.show()
        threading.Thread(target=self._download, args=(self.model,), daemon=True).start()

    def _download(self, key):  # thread
        try:
            captions.download_model(key, lambda d, t: self._emit(self._progress, d, t), self._cancel)
            self._emit(self._downloaded, "")
        except captions.Cancelled:
            pass
        except Exception as e:
            self._emit(self._downloaded, str(e) or "The download failed.")

    def _emit(self, signal, *args):
        try:
            signal.emit(*args)
        except RuntimeError:  # the dialog is gone
            pass

    def _on_progress(self, done, total):
        if self._downloading:
            self.bar.setValue(int(1000 * done / total))
            self.bar.setFormat(f"Downloading the speech model   {mb(done)} of {mb(total)}")

    def _on_downloaded(self, err):
        if not self._downloading:
            return
        self._downloading = False
        self.bar.hide()
        for w in (*self._radios.values(), self.lang, self.chk_beside, self.chk_auto, self.btn_ok):
            w.setEnabled(True)
        self._update()
        if err:
            self.lbl.setText(err)
            theme.styled(self.lbl, lambda: f"color: {theme.BAD};")
            self.lbl.show()
        else:
            self._done()

    def _done(self):
        if self.lyrics:
            self.qs.setValue("captions/model", self.model)
            self.qs.setValue("music/lyrics_language", self.lang.currentData())
            if not self.lyrics.endswith(" translate"):
                self.qs.setValue("music/lyrics_translate", self.chk_translate.isChecked())
            self.accept()
            return
        self.qs.setValue("captions/model", self.model)
        self.qs.setValue("captions/translate", self.chk_translate.isChecked())
        self.qs.setValue("captions/beside", self.chk_beside.isChecked())
        self.qs.setValue("captions/auto", self.chk_auto.isChecked())
        self.accept()

    def reject(self):
        self._cancel.set()
        self._downloading = False
        super().reject()
