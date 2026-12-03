"""Lyrics by listening, for the Music page: songs asked for wait their turn and are listened to one at a time, on a thread of
their own, at low priority (listen.py does the listening). What's made is a draft, kept in Lyrelight's folder (lyrics.py)."""
from __future__ import annotations

import threading
from dataclasses import dataclass

from PySide6.QtCore import QObject, Signal

from .. import captions
from . import listen
from . import lyrics as lyr

MODES = ("auto", "write", "time", "translate")


@dataclass
class Job:
    path: str
    sub: int
    title: str
    begin: float
    finish: float
    length: float
    mode: str          # auto: lyrics written where there are none, timed where they aren't; or write, time, translate
    model: str
    language: str      # "auto" or a language whisper knows
    translate: bool    # also the translation line (in English), where the song isn't
    again: bool = False  # auto: also songs that have a draft


def job_for(row, mode: str, model: str, language: str = "auto", translate: bool = False, again: bool = False) -> Job:
    return Job(row.path, row.sub or 0, row.title or "", row.begin or 0.0, row.finish or 0.0, row.duration or 0.0, mode, model,
               language or "auto", translate, again)


class LyricsWork(QObject):
    progress = Signal(object, float)     # (job, 0-1)
    done = Signal(object, str, bool)     # (job, what happened, in words; whether something was made)
    finished = Signal(int, int)          # the last of them: (made, not made)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._lock = threading.Lock()
        self._queue: list[Job] = []
        self._current: Job | None = None
        self._listener: listen.Listener | None = None
        self._thread: threading.Thread | None = None
        self._made = self._failed = 0
        self._quit = False

    # ---- asked for, on the GUI thread
    @property
    def current(self) -> Job | None:
        return self._current

    def waiting(self) -> int:
        with self._lock:
            return len(self._queue)

    def busy(self, path: str, sub: int = 0) -> bool:
        with self._lock:
            return any(j.path == path and j.sub == sub for j in self._queue + ([self._current] if self._current else []))

    def add(self, jobs: list[Job]):
        with self._lock:
            have = {(j.path, j.sub, j.mode) for j in self._queue}
            self._queue += [j for j in jobs if (j.path, j.sub, j.mode) not in have]
            start = self._thread is None
            if start:
                self._made = self._failed = 0
                self._thread = threading.Thread(target=self._run, daemon=True, name="lyrics")
        if start:
            self._thread.start()

    def stop(self):
        """Everything asked for, and what's being listened to now"""
        with self._lock:
            self._queue.clear()
            li = self._listener
        if li is not None:
            li.cancel()

    def shutdown(self):
        self._quit = True
        self.stop()

    # ---- the thread
    def _emit(self, signal, *args):
        if self._quit:
            return
        try:
            signal.emit(*args)
        except RuntimeError:  # gone
            pass

    def _run(self):
        while True:
            with self._lock:
                if not self._queue or self._quit:
                    self._current = None
                    self._listener = None
                    self._thread = None
                    made, failed = self._made, self._failed
                    break
                job = self._queue.pop(0)
                self._current = job
            try:
                text, made_one = self._do(job)
            except listen.Cancelled:
                text, made_one = "Stopped.", False
            except (listen.ListenError, OSError, ValueError) as e:
                text, made_one = str(e) or "It couldn't be listened to.", False
            except Exception as e:  # noqa: BLE001: one song's trouble shouldn't stop the rest
                text, made_one = f"It couldn't be listened to ({type(e).__name__}).", False
            with self._lock:
                if made_one:
                    self._made += 1
                elif text != "skip":
                    self._failed += 1
            self._emit(self.done, job, text, made_one)
        self._emit(self.finished, made, failed)

    def _listener_for(self, model: str, language: str, vad: bool, part: tuple[float, float], job: Job) -> listen.Listener:
        a, b = part
        li = listen.Listener(model, language, vad, report=lambda f: self._emit(self.progress, job, a + (b - a) * f))
        with self._lock:
            self._listener = li
        if self._quit:
            li.cancel()
        return li

    def _do(self, job: Job) -> tuple[str, bool]:
        there = lyr._find(job.path, job.sub, job.title)   # lyrics there are, not counting a draft
        d = lyr.load_draft(job.path, job.sub) or {}
        mode = job.mode
        if mode == "auto":
            if there.timed or d.get("lines") and not job.again:
                return "skip", False
            mode = "time" if there else "write"
        if mode == "time" and (not there or there.timed):
            mode = "write"
        if not captions.has_model(job.model):
            raise listen.ListenError("The speech model isn't on this PC.")
        tr_model = job.model if captions.MODELS[job.model].translates else next(
            (k for k in ("balanced", "fast") if captions.has_model(k)), "")
        want_tr = mode == "translate" or job.translate
        words_part = (0.0, 0.65 if want_tr else 1.0)
        li = self._listener_for(job.model, job.language, False, words_part, job)
        pcm = li.sound(job.path, job.begin, job.finish)
        language = str(d.get("language") or "") or (job.language if job.language != "auto" else "")
        said = []
        if mode != "translate":
            heard = li.hear(job.path, job.begin, job.finish, pcm=pcm)
            language = heard.language or language
            if mode == "time":
                lines, frac = listen.timed(listen.plain_lines(there), heard)
                if frac < 0.15:
                    raise listen.ListenError("Too few of the lyrics' words were heard to time them: are they this song's?")
                lyr.save_draft(job.path, job.sub, lines=lines, made="timed", heard=round(frac, 3), language=language,
                               model=job.model, length=job.length)
                said.append(f"timed ({frac:.0%} of the words heard)")
            else:
                lines = listen.written(heard)
                if not any(x.text for x in lines):
                    raise listen.ListenError("No words were heard in this song.")
                lyr.save_draft(job.path, job.sub, lines=lines, made="written", language=language, model=job.model,
                               length=job.length)
                said.append(f"written, {sum(1 for x in lines if x.text)} lines")
        if want_tr:
            if language == "en":
                said.append("no translation: it's in English")
            elif not tr_model:
                said.append("no translation: the Best speech model can't translate (Fast or Balanced can)")
            else:
                li2 = self._listener_for(tr_model, language or "auto", True, (words_part[1], 1.0), job)
                heard = li2.hear(job.path, job.begin, job.finish, translate=True, pcm=pcm)
                if heard.language == "en" and not language:   # only now known: English already
                    said.append("no translation: it's in English")
                elif heard.segments:
                    lyr.save_draft(job.path, job.sub, translation=heard.segments, language=language or heard.language,
                                   tr_model=tr_model)
                    said.append("the translation line made")
                else:
                    said.append("no translation: nothing was heard to translate")
        if not said:
            return "skip", False
        text = ("Lyrics " if mode != "translate" else "") + "; ".join(said) + "."
        return text[0].upper() + text[1:], mode != "translate" or "the translation line made" in said
