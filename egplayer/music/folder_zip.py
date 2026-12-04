"""A folder of music in one zip: right-click a folder (the Library's list of folders, the Stage's map) and choose Export as a zip.

Every song in the folder and its subfolders is exported as the Export window is set (Music → Deliver: format, loudness,
enhancements, tags, names; deliver.py), one at a time, and goes into the zip at once: a folder of any size needs room for only one
exported song beside the zip. Or, as chosen in Settings, the files go in as they are, with the covers and lyrics beside them. Its
subfolders stay subfolders. Nothing outside the zip is changed, and the zip has a name of its own (….zip.part) until it's whole.

The work (make) has no windows, so the tests use it as it is; Zipper runs it in the background, one folder after another, and
ZipStrip shows how far it is, at the bottom of the Music tab."""
from __future__ import annotations

import errno
import os
import posixpath
import shutil
import tempfile
import threading
import zipfile
from dataclasses import dataclass, field, replace

from PySide6.QtCore import QObject, Qt, QTimer, Signal
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QProgressBar, QPushButton, QSizePolicy, QVBoxLayout

from .. import paths, theme

KEY = "music/zip_what"
WHAT = (("heard", "As you hear it"), ("as_is", "The files as they are"))
PACKED = (".wav", ".aif", ".aiff", ".lrc", ".txt", ".cue")     # worth squeezing; the other kinds of sound and pictures already are
BESIDE = (".lrc", ".cue")                                     # the files as they are: a song's lyrics and cue sheet go with it
COVERS = (".jpg", ".jpeg", ".png", ".webp", ".bmp", ".gif")   # … and the pictures in its folder
NO = '<>:"/\\|?*'


def what(qs) -> str:
    v = str(qs.value(KEY, "heard"))
    return v if v in dict(WHAT) else "heard"


def safe(name: str) -> str:
    """A name that can be a file's"""
    out = "".join("_" if c in NO or ord(c) < 32 else c for c in name).strip(" .")
    return out[:120] or "Music"


def saved_settings(qs):
    """The Export window's settings as it last had them (deliver_window.py keeps them under music/export_*), with its defaults"""
    from . import deliver as dv
    g = lambda k, d, t: qs.value("music/export_" + k, d, type=t)
    fmt = g("fmt", "flac", str)
    fmt = fmt if fmt in dv.FORMATS else "flac"
    kinds = [v for v, _ in dv.QUALITY.get(fmt, ())]
    quality = g("quality", "", str)
    if kinds and quality not in kinds:
        quality = kinds[0]
    loud = g("loudness", "heard", str)
    return dv.Settings(fmt=fmt, rate=g("rate", 0, int), bits=g("bits", 24, int), dither=g("dither", "tpdf", str), quality=quality if kinds else "",
                       eq=g("eq", True, bool), fx=g("fx", True, bool), aids=g("aids", False, bool),
                       loudness=loud if loud in ("heard", "as_is", "target") else "heard", target=g("target", -14.0, float),
                       ceiling=g("ceiling", -1.0, float), limit=g("limit", False, bool), album=g("album", False, bool), tags=g("tags", True, bool),
                       bwf=g("bwf", False, bool), description=g("desc", "", str), originator=g("origin", "", str), cues=g("cues", True, bool),
                       pattern=g("pattern", "", str) or "{artist} - {title}", folder="", replace=False)


def song_of(lib, player, row):
    """A library row as the exporter takes it (as deliver_window.song_of makes it)"""
    from . import deliver as dv
    notes = [(at, text, till) for _id, at, till, text in lib.notes(row.path)]
    return dv.Song(row.path, title=row.title or "", artist=row.artist or "", album=getattr(row, "album", "") or "", track=row.track, disc=row.disc,
                   year=row.year, genre=row.genre or "", begin=row.begin or 0.0, finish=row.finish or 0.0, sub=row.sub or 0,
                   gain=player.gain(row), notes=notes)


def base_of(folder: str, dirs: list[str]) -> str:
    """Where the zip's folders begin: the folder itself, or, where it stands for alike folders beside it too, where they meet"""
    f = os.path.normpath(folder)
    key = os.path.normcase(f).rstrip("\\") + "\\"
    if all((os.path.normcase(os.path.normpath(d)).rstrip("\\") + "\\").startswith(key) for d in dirs):
        return f
    try:
        return os.path.commonpath([f] + [os.path.normpath(d) for d in dirs])
    except ValueError:      # on another drive: each by its own name
        return ""


def rel_of(d: str, base: str) -> str:
    """A song's folder in the zip, with "/" ("" at the top)"""
    if not base:
        return safe(os.path.basename(os.path.normpath(d)))
    r = os.path.relpath(os.path.normpath(d), base)
    return "" if r == "." else "/".join(safe(p) for p in r.split(os.sep))


def plan(folder: str, paths_: list[str]) -> tuple[str, list[str]]:
    """(the zip's top folder, each song's folder in it)"""
    dirs = [os.path.dirname(p) for p in paths_]
    base = base_of(folder, dirs)
    return safe(os.path.basename(os.path.normpath(folder)) or folder), [rel_of(d, base) for d in dirs]


@dataclass
class Job:
    folder: str                   # as the library shows it
    zip: str                      # where the zip goes
    what: str                     # "heard" or "as_is"
    songs: list                   # (deliver.Song, its folder in the zip)
    root: str = ""                # the zip's top folder
    settings: object = None       # deliver.Settings, for "heard"
    configure: object = None      # (engine, song) -> None: an engine set up as the player is

    @property
    def name(self) -> str:
        return os.path.basename(os.path.normpath(self.folder)) or self.folder


@dataclass
class Outcome:
    job: Job
    path: str = ""                # the zip, once it's whole
    songs: int = 0                # songs in it
    failed: list = field(default_factory=list)      # (file name, why)
    stopped: bool = False
    error: str = ""               # why there's no zip


def why(e: OSError) -> str:
    if e.errno == errno.ENOSPC or getattr(e, "winerror", 0) in (39, 112):
        return "there's no room left on the drive"
    if isinstance(e, PermissionError):
        return "Lyrelight may not write there"
    return (e.strerror or str(e) or "it couldn't be written").rstrip(".")


def size(n: int) -> str:
    return f"{n / 1e9:,.1f} GB" if n >= 1e9 else f"{max(n, 0) / 1e6:,.1f} MB"


def _full(e: OSError) -> bool:
    return e.errno == errno.ENOSPC or getattr(e, "winerror", 0) in (39, 112)


class _Zip:
    """The zip being written, under a name of its own; each name in it once"""

    def __init__(self, path: str):
        self.path, self.part = path, path + ".part"
        self.z = zipfile.ZipFile(self.part, "w", allowZip64=True, strict_timestamps=False)
        self.names: set[str] = set()

    def add(self, src: str, arc: str) -> str:
        stem, ext = posixpath.splitext(arc)
        k = 2
        while arc.lower() in self.names:
            arc = f"{stem} ({k}){ext}"
            k += 1
        self.names.add(arc.lower())
        if ext.lower() in PACKED:
            self.z.write(src, arc, zipfile.ZIP_DEFLATED, 6)
        else:
            self.z.write(src, arc, zipfile.ZIP_STORED)
        return arc

    def finish(self, keep: bool):
        try:
            self.z.close()
        finally:
            if keep:
                os.replace(self.part, self.path)
            else:
                try:
                    os.remove(self.part)
                except OSError:
                    pass


def _arc(root: str, rel: str, name: str) -> str:
    return "/".join(x for x in (root, rel, name) if x)


def make(job: Job, progress=lambda done, total, text: None, cancel=lambda: False) -> Outcome:
    """The zip, written. progress(songs done, songs, what now); cancel() -> True: stop, and leave no zip."""
    out = Outcome(job)
    songs, total = job.songs, len(job.songs)
    if not songs:
        out.error = "there's no music in it"
        return out
    folder = os.path.dirname(os.path.abspath(job.zip))
    if job.what == "as_is":       # the room it needs is known: said before anything is written
        need = 0
        for p in dict.fromkeys(s.path for s, _ in songs):
            try:
                need += os.path.getsize(p)
            except OSError:
                pass
        try:
            free = shutil.disk_usage(folder).free
        except OSError:
            free = None
        if free is not None and need > free:
            out.error = f"it needs {size(need)}, and the drive has {size(free)} free"
            return out
    try:
        z = _Zip(job.zip)
    except OSError as e:
        out.error = why(e)
        return out
    work = ""
    keep = False
    try:
        if job.what == "as_is":
            _as_is(job, z, out, progress, cancel)
        else:
            work = tempfile.mkdtemp(prefix="lyrelight-zip-")
            _heard(job, z, out, work, progress, cancel)
        out.stopped = out.stopped or cancel()
        keep = not out.stopped and out.songs > 0
        if not keep and not out.stopped:
            out.error = "none of its songs could be exported" + (f": {out.failed[0][1]}" if out.failed else "")
        if keep:
            progress(total, total, "Finishing the zip")
        z.finish(keep)
        if keep:
            out.path = job.zip
    except OSError as e:
        out.error = why(e)
        try:
            z.finish(False)
        except OSError:
            pass
    except BaseException:
        try:
            z.finish(False)
        except OSError:
            pass
        raise
    finally:
        if work:
            shutil.rmtree(work, ignore_errors=True)
    return out


def _as_is(job: Job, z: _Zip, out: Outcome, progress, cancel):
    seen, folders = set(), {}
    for i, (s, rel) in enumerate(job.songs):
        if cancel():
            out.stopped = True
            return
        k = os.path.normcase(os.path.abspath(s.path))
        if k in seen:            # the songs of one file (a cue sheet's): the file once
            continue
        seen.add(k)
        progress(i, len(job.songs), f"Adding {os.path.basename(s.path)}")
        try:
            z.add(s.path, _arc(job.root, rel, os.path.basename(s.path)))
            out.songs += 1
        except OSError as e:
            if _full(e):
                raise
            out.failed.append((os.path.basename(s.path), "it isn't there" if isinstance(e, FileNotFoundError) else
                               (e.strerror or str(e) or "it couldn't be read").rstrip(".")))
            continue
        stem = os.path.splitext(os.path.abspath(s.path))[0]
        for ext in BESIDE:
            if os.path.isfile(stem + ext) and os.path.normcase(stem + ext) not in seen:
                seen.add(os.path.normcase(stem + ext))
                _quietly(z, stem + ext, _arc(job.root, rel, os.path.basename(stem + ext)))
        folders.setdefault(os.path.normcase(os.path.dirname(os.path.abspath(s.path))), (os.path.dirname(os.path.abspath(s.path)), rel))
    for d, rel in folders.values():          # the covers in each of its folders
        try:
            names = sorted(os.listdir(d))
        except OSError:
            continue
        for n in names:
            p = os.path.join(d, n)
            if os.path.splitext(n)[1].lower() in COVERS and os.path.isfile(p):
                if cancel():
                    out.stopped = True
                    return
                _quietly(z, p, _arc(job.root, rel, n))


def _quietly(z: _Zip, src: str, arc: str):
    """What goes with the songs: added where it can be"""
    try:
        z.add(src, arc)
    except OSError as e:
        if _full(e):
            raise


def _heard(job: Job, z: _Zip, out: Outcome, work: str, progress, cancel):
    from . import deliver as dv
    st = replace(job.settings, folder=work, replace=False)
    total = len(job.songs)
    # one at a time, so only one song is ever held; with one gain for all as an album, an album at a time (its songs in one folder)
    batches: list[list] = []
    if st.loudness == "target" and st.album:
        by: dict[tuple, list] = {}
        for s, rel in job.songs:
            by.setdefault((rel, (s.album or "").casefold()), []).append((s, rel))
        batches = list(by.values())
    else:
        batches = [[x] for x in job.songs]
    done = 0
    for batch in batches:
        if cancel():
            out.stopped = True
            return
        res = dv.export([s for s, _ in batch], job.configure, st, lambda i, n, t, d=done: t != "Done" and progress(d + min(i, n - 1), total, t), cancel)
        for (s, rel), r in zip(batch, res):
            if r.path:
                try:
                    z.add(r.path, _arc(job.root, rel, os.path.basename(r.path)))
                    out.songs += 1
                finally:
                    try:
                        os.remove(r.path)
                    except OSError:
                        pass
            elif r.error:
                out.failed.append((os.path.basename(s.path), r.error))
        done += len(batch)


# ---------------------------------------------------------------------- in the background
class Zipper(QObject):
    """Folders zipped one after another, in the background"""
    progressed = Signal(object, int, int, str)      # job, songs done, songs, what now
    finished = Signal(object)                       # Outcome
    _ended = Signal(object)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.waiting: list[Job] = []
        self.job: Job | None = None
        self._cancel = False
        self._thread: threading.Thread | None = None
        self._ended.connect(self._on_ended)

    def add(self, job: Job):
        self.waiting.append(job)
        if self.job is None:
            self._next()

    def stop(self):
        """The folder being zipped, and those waiting: no zip of any of them"""
        self.waiting.clear()
        self._cancel = True

    def shutdown(self, wait: float = 3.0):
        self.stop()
        t = self._thread
        if t is not None and t.is_alive():
            t.join(wait)

    def _next(self):
        if not self.waiting:
            self.job = None
            return
        job = self.job = self.waiting.pop(0)
        self._cancel = False

        def work():
            try:
                out = make(job, lambda d, n, t: self.progressed.emit(job, d, n, t), lambda: self._cancel)
            except Exception as e:      # whatever it was, the Music tab goes on
                out = Outcome(job, error=str(e) or type(e).__name__)
            self._ended.emit(out)
        self._thread = threading.Thread(target=work, name="folder zip", daemon=True)
        self._thread.start()

    def _on_ended(self, out: Outcome):
        self.finished.emit(out)
        self._next()


class ZipStrip(QFrame):
    """How far the zip is, with Stop; then where it is, with Show in folder. At the bottom of the Music tab, over what's there."""

    def __init__(self, page, zipper: Zipper):
        from .ui import Elided, button
        super().__init__(page)
        self.page, self.zipper = page, zipper
        self.setObjectName("zipStrip")
        self.setAttribute(Qt.WA_StyledBackground)
        theme.styled(self, lambda: f"QFrame#zipStrip {{ background: {theme.PANEL_2}; border: 1px solid {theme.BORDER}; border-radius: 10px; }}")
        self.text = Elided("")
        self.detail = QLabel("")         # a place: shortened in the middle, where its name is
        self.detail.setTextFormat(Qt.PlainText)
        self.detail.setProperty("dim", True)
        self.detail.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self._detail = ""
        self.bar = QProgressBar()
        self.bar.setTextVisible(False)
        self.bar.setFixedHeight(4)
        self.bar.setAccessibleName("How far the zip is")
        self.btn_stop = QPushButton("Stop")
        self.btn_stop.setAccessibleName("Stop exporting the folder")
        self.btn_stop.setToolTip("No zip is made of it, nor of the folders waiting")
        self.btn_show = QPushButton("Show in folder")
        self.btn_close = button("close", "Close", 30, 11, "TEXT_DIM")
        for b in (self.btn_stop, self.btn_show):
            b.setAutoDefault(False)
        for b in (self.btn_stop, self.btn_show, self.btn_close):
            b.setFocusPolicy(Qt.TabFocus)
        self.btn_stop.clicked.connect(zipper.stop)
        self.btn_show.clicked.connect(lambda: self._zip and page.show_file(self._zip))
        self.btn_close.clicked.connect(self.hide)
        words = QVBoxLayout()
        words.setSpacing(2)
        words.addWidget(self.text)
        words.addWidget(self.detail)
        words.addWidget(self.bar)
        row = QHBoxLayout(self)
        row.setContentsMargins(16, 10, 10, 10)
        row.setSpacing(10)
        row.addLayout(words, 1)
        row.addWidget(self.btn_stop)
        row.addWidget(self.btn_show)
        row.addWidget(self.btn_close)
        self._zip = ""
        self._hide = QTimer(self, singleShot=True, interval=20000, timeout=self.hide)
        zipper.progressed.connect(self._on_progress)
        zipper.finished.connect(self._on_finished)
        self.hide()

    def place(self):
        p = self.page
        w = min(620, max(320, p.width() - 40))
        self.setFixedWidth(w)
        self.adjustSize()
        self.move((p.width() - w) // 2, max(10, p.height() - 158 - self.height()))
        self._fit()

    def set_detail(self, text: str):
        self._detail = text
        self._fit()

    def _fit(self):
        self.detail.setText(self.detail.fontMetrics().elidedText(self._detail, Qt.ElideMiddle, max(20, self.detail.width())))

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self._fit()

    def _working(self, on: bool):
        self.btn_stop.setVisible(on)
        self.bar.setVisible(on)
        self.btn_show.setVisible(not on and bool(self._zip))

    def _on_progress(self, job: Job, done: int, total: int, text: str):
        more = len(self.zipper.waiting)
        doing = "Zipping “{}”" if job.what == "as_is" else "Exporting “{}” as a zip"
        self.text.setText(doing.format(job.name) + f": {min(done, total)} of {total}" + (f" · {more} more waiting" if more else ""))
        self.set_detail(text)
        self.detail.setToolTip("")
        self.bar.setRange(0, max(1, total))
        self.bar.setValue(min(done, total))
        self._zip = ""
        self._working(True)
        self._hide.stop()
        if not self.isVisible():
            self.place()
            self.show()
            self.raise_()

    def _on_finished(self, out: Outcome):
        name = os.path.basename(out.job.zip)
        if out.path:
            self._zip = out.path
            self.text.setText(f"“{name}” is ready: {out.songs:,} {'song' if out.songs == 1 else 'songs'}")
            bad = out.failed
            self.set_detail(f"{len(bad)} couldn't be: {bad[0][0]}, {bad[0][1]}" + (" …" if len(bad) > 1 else "") if bad else
                            f"In {os.path.dirname(out.path)}")
            self.detail.setToolTip("\n".join(f"{a}: {b}" for a, b in bad) if bad else out.path)
        else:
            self._zip = ""
            self.text.setText(f"“{out.job.name}” was stopped: no zip was made" if out.stopped else f"“{out.job.name}” couldn't be exported")
            self.set_detail("" if out.stopped else out.error[:1].upper() + out.error[1:] + ".")
            self.detail.setToolTip("")
        self._working(False)
        self.place()
        self.show()
        self.raise_()
        if self.page.isVisible():      # seen: it goes after a while. Not seen (another tab): it waits to be.
            self._hide.start()


def start_dir(qs) -> str:
    """Where the save box opens: where the last zip went, or where exports go"""
    for d in (str(qs.value("music/zip_folder", "") or ""), str(qs.value("music/export_folder", "") or ""),
              os.path.join(os.path.expanduser("~"), "Music", f"{paths.APP_NAME} exports"), os.path.join(os.path.expanduser("~"), "Music")):
        if d and os.path.isdir(d):
            return d
    return os.path.expanduser("~")
