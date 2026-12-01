"""The media browser's video library: where to look, what was found, and details / thumbnails on demand."""
from __future__ import annotations

import json
import os
import subprocess
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass

from PySide6.QtCore import QObject, QSettings, QTimer, Signal
from PySide6.QtGui import QImage, QPainter

from . import defaultapp, media, paths, scanner, sources
from .positions import norm

THUMB_WIDTH = 384
FULL_SCAN_EVERY = 12 * 3600  # between automatic whole-PC scans; in between, only folders with videos are checked


def is_under(path: str, root: str) -> bool:
    """Both already passed through norm()."""
    return path == root or path.startswith(root if root.endswith("\\") else root + "\\")


@dataclass(slots=True)
class Video:
    path: str
    size: int
    mtime: int
    added: int
    cloud: bool = False     # online-only (OneDrive…): shown, but never read in the background
    duration: float = -1.0  # -1: not read yet, 0: unknown
    width: int = 0
    height: int = 0

    @property
    def name(self) -> str:
        return sources.full_name(self.path)

    @property
    def label(self) -> str:
        return sources.title(self.path)

    @property
    def folder(self) -> str:
        return os.path.dirname(self.path) if sources.is_file(self.path) else sources.place(self.path)


class Library(QObject):
    changed = Signal()               # videos were added or removed
    progress = Signal(str, int)      # folder being read, videos seen by this scan
    scanningChanged = Signal(bool)
    scanEnded = Signal(int, int)     # new, removed
    _loaded = Signal(object, float)
    _found = Signal(int, list)
    _ended = Signal(int, object)

    def __init__(self, qs: QSettings, parent=None):
        super().__init__(parent)
        self.qs = qs
        self.file = paths.data_dir() / "library.json"
        self.videos: dict[str, Video] = {}
        self.missing: set[str] = set()       # roots that aren't connected right now
        self.last_full = 0.0
        self.ready = False
        self.scanning = False
        self._proc: subprocess.Popen | None = None
        self._job = 0
        self._seen: set[str] = set()
        self._new = 0
        self._job_flat: set[str] = set()
        self._job_full = False
        self._dirty = False
        self._save_timer = QTimer(self, singleShot=True, interval=5000, timeout=self.save)
        self._changed_timer = QTimer(self, singleShot=True, interval=700, timeout=self.changed.emit)
        self._loaded.connect(self._on_loaded)
        self._found.connect(self._on_found)
        self._ended.connect(self._on_ended)
        threading.Thread(target=self._load, daemon=True).start()

    # ---------------------------------------------------------------- where to look
    @property
    def folders(self) -> list[str]:
        v = self.qs.value("library/folders", []) or []
        return [v] if isinstance(v, str) else list(v)

    @property
    def whole_pc(self) -> bool:
        return bool(self.qs.value("library/whole_pc", False, type=bool))

    @property
    def programs(self) -> bool:
        """Whole-PC scans also look inside installed programs and games."""
        return bool(self.qs.value("library/programs", False, type=bool))

    @property
    def configured(self) -> bool:
        return self.whole_pc or bool(self.folders)

    def set_sources(self, folders: list[str], whole_pc: bool, scan: bool = True, programs: bool | None = None):
        """Change where to look. Videos no longer covered leave the list; new places are scanned."""
        kept: list[str] = []
        for f in folders:
            f = os.path.abspath(f)
            if norm(f) not in [norm(k) for k in kept]:
                kept.append(f)
        self.qs.setValue("library/folders", kept)
        self.qs.setValue("library/whole_pc", whole_pc)
        if programs is not None:
            self.qs.setValue("library/programs", programs)
        if not whole_pc:
            roots = [norm(f) for f in kept]
            gone = [k for k in self.videos if not any(is_under(k, r) for r in roots)]
            for k in gone:
                del self.videos[k]
            if gone:
                self._touch()
            self.last_full = 0.0
        self.changed.emit()
        if scan:
            self.scan(full=True) if self.configured else self.stop()

    def add_folders(self, folders: list[str]):
        self.set_sources(self.folders + folders, self.whole_pc)

    # ---------------------------------------------------------------- scanning
    def refresh(self):
        """Automatic check at startup: light, unless the last whole-PC scan is old."""
        if self.configured and not self.scanning:
            self.scan(full=not self.whole_pc or time.time() - self.last_full > FULL_SCAN_EVERY, background=True)

    def scan(self, full: bool = True, background: bool = False):
        self.stop()
        roots: list[list] = []
        for f in self.folders:  # a folder inside another one is covered by it
            if not any(norm(f) != norm(o) and is_under(norm(f), norm(o)) for o in self.folders):
                roots.append([f, False])
        chosen = [norm(f) for f, _ in roots]
        flat: list[str] = []
        if self.whole_pc:
            if full:
                home = os.path.expanduser("~")
                for r in [home] + scanner.drives():  # your own folders first
                    if norm(r) not in chosen:
                        roots.append([r, True])
            else:
                known = {v.folder for v in self.videos.values()}
                flat = [f for f in known if not any(is_under(norm(f), r) for r in chosen)]
        if not roots and not flat:
            return
        self._job += 1
        self._job_full = self.whole_pc and full
        self._job_flat = {norm(f) for f in flat}
        self._seen, self._new = set(), 0
        job = {"exts": list(defaultapp.VIDEO_TYPES), "recursive": roots, "flat": flat, "background": background,
               "programs": self.programs}
        try:
            self._proc = subprocess.Popen(scanner.worker_command(), stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                          stderr=subprocess.DEVNULL,
                                          creationflags=media.CREATE_NO_WINDOW | media.BELOW_NORMAL)
        except OSError:
            return
        self.scanning = True
        self.scanningChanged.emit(True)
        threading.Thread(target=self._read, args=(self._proc, self._job, job), daemon=True).start()

    def stop(self):
        if self._proc is not None:
            self._job += 1  # results still on their way are ignored
            try:
                self._proc.kill()
            except OSError:
                pass
            self._proc = None
        if self.scanning:
            self.scanning = False
            self.scanningChanged.emit(False)

    def _read(self, proc, token, job):  # thread
        end = None
        try:
            proc.stdin.write(json.dumps(job).encode("ascii") + b"\n")
            proc.stdin.close()
            for line in proc.stdout:
                msg = json.loads(line)
                if "f" in msg:
                    self._found.emit(token, msg["f"])
                elif "at" in msg:
                    if token == self._job:
                        self.progress.emit(msg["at"], msg["n"])
                elif "end" in msg:
                    end = msg["end"]
        except (OSError, ValueError, RuntimeError):
            pass
        proc.stdout.close()
        proc.wait()
        try:
            self._ended.emit(token, end)
        except RuntimeError:  # the window is gone
            pass

    def _on_found(self, token, rows):
        if token != self._job:
            return
        added = False
        for path, size, mtime, born, cloud in rows:
            key = norm(path)
            self._seen.add(key)
            v = self.videos.get(key)
            if v is None:
                self.videos[key] = Video(path, size, mtime, born, cloud)
                self._new += 1
                added = True
            elif v.size != size or v.mtime != mtime or v.cloud != cloud:
                self.videos[key] = Video(path, size, mtime, born, cloud)
                added = True
        if added:
            self._touch()
            if not self._changed_timer.isActive():
                self._changed_timer.start()

    def _on_ended(self, token, end):
        if token != self._job:
            return
        self._proc = None
        removed = 0
        if end is not None:
            done = [norm(r) for r in end["done"]]
            failed = [norm(r) for r in end["failed"]]
            self.missing = {norm(r) for r in end["missing"]}
            drives = {norm(d) for d in scanner.drives()}
            for key in list(self.videos):
                if key in self._seen:
                    continue
                covered = any(is_under(key, r) for r in done) or os.path.dirname(key) in self._job_flat
                if not covered or any(is_under(key, r) for r in failed):
                    continue
                drive = os.path.splitdrive(key)[0] + "\\"
                if len(drive) == 3 and drive not in drives:  # an unplugged drive's videos come back with it
                    self.missing.add(drive)
                    continue
                del self.videos[key]
                removed += 1
            if self._job_full:
                for key in self.videos:
                    drive = os.path.splitdrive(key)[0] + "\\"
                    if len(drive) == 3 and drive not in drives:
                        self.missing.add(drive)
                self.last_full = time.time()
            self._touch()
        self._changed_timer.stop()
        self.scanning = False
        self.changed.emit()
        self.scanningChanged.emit(False)
        if end is not None:
            self.scanEnded.emit(self._new, removed)

    # ---------------------------------------------------------------- the list
    def available(self) -> list[Video]:
        if not self.missing:
            return list(self.videos.values())
        return [v for k, v in self.videos.items() if not any(is_under(k, r) for r in self.missing)]

    def forget(self, path: str):
        if self.videos.pop(norm(path), None) is not None:
            self._touch()
            self.changed.emit()

    def set_details(self, key: str, duration: float, width: int, height: int):
        v = self.videos.get(key)
        if v is not None and (v.duration, v.width, v.height) != (duration, width, height):
            v.duration, v.width, v.height = duration, width, height
            self._touch()

    # ---------------------------------------------------------------- storage
    def _load(self):  # thread
        videos, last = {}, 0.0
        try:
            data = json.loads(self.file.read_text(encoding="utf-8"))
            last = float(data.get("last_full", 0))
            for row in data["videos"]:
                v = Video(*row)
                videos[norm(v.path)] = v
        except (OSError, ValueError, KeyError, TypeError):
            pass
        try:
            self._loaded.emit(videos, last)
        except RuntimeError:
            pass

    def _on_loaded(self, videos, last):
        videos.update(self.videos)  # anything found meanwhile is newer
        self.videos = videos
        self.last_full = max(self.last_full, last)
        self.ready = True
        self.changed.emit()
        QTimer.singleShot(1500, self.refresh)

    def _touch(self):
        self._dirty = True
        if not self._save_timer.isActive():
            self._save_timer.start()

    def save(self):
        if not self._dirty or not self.ready:
            return
        self._dirty = False
        rows = [[v.path, v.size, v.mtime, v.added, v.cloud, round(v.duration, 3), v.width, v.height]
                for v in self.videos.values()]
        tmp = self.file.with_suffix(".tmp")
        try:
            tmp.write_text(json.dumps({"last_full": self.last_full, "videos": rows}, ensure_ascii=False,
                                      separators=(",", ":")), encoding="utf-8", errors="surrogatepass")
            os.replace(tmp, self.file)
        except OSError:
            self._dirty = True

    def shutdown(self):
        self.stop()
        self._save_timer.stop()
        self.save()


class Details(QObject):
    """Reads length / size and a thumbnail for the videos on screen, newest request first."""

    ready = Signal(str, float, int, int, object)  # key, duration, width, height, thumbnail (None: not asked for)

    def __init__(self, parent=None, workers: int = 2):
        super().__init__(parent)
        self._cond = threading.Condition()
        self._queue: list[tuple[str, Video, bool]] = []
        self._busy: set[str] = set()
        self._stop = False
        for _ in range(workers):
            threading.Thread(target=self._work, daemon=True).start()

    def want(self, videos: list[Video], lengths: list[Video] = ()):
        """Replaces the waiting requests; what's being read continues. `lengths` come after `videos`, without a
        thumbnail (to sort by length)."""
        with self._cond:
            self._queue = [(k, v, True) for v in videos if (k := norm(v.path)) not in self._busy]
            self._queue += [(k, v, False) for v in lengths if (k := norm(v.path)) not in self._busy]
            self._cond.notify_all()

    @property
    def waiting(self) -> int:
        return len(self._queue)

    def shutdown(self):
        with self._cond:
            self._stop = True
            self._queue = []
            self._cond.notify_all()

    def _work(self):  # thread
        while True:
            with self._cond:
                while not self._queue and not self._stop:
                    self._cond.wait()
                if self._stop:
                    return
                key, v, with_thumb = self._queue.pop(0)
                if key in self._busy:
                    continue
                self._busy.add(key)
            try:
                out = self._read(v, with_thumb)
            except Exception:  # one odd file must not end the thread
                out = (0.0, 0, 0, QImage())
            with self._cond:
                self._busy.discard(key)
                if self._stop:
                    return
            try:
                self.ready.emit(key, *out)
            except RuntimeError:
                return

    @staticmethod
    def _read(v: Video, with_thumb: bool):
        if v.duration < 0:
            info = media.probe(v.path, background=True)
            w, h = info.width, info.height
            if info.rotation in (90, 270):
                w, h = h, w
            dur = info.duration if info.ok else 0.0
        else:
            info = media.MediaInfo(path=v.path, duration=v.duration, has_video=v.width > 0)
            dur, w, h = v.duration, v.width, v.height
        if not with_thumb:
            return dur, w, h, None
        thumb = media.make_thumbnail(info, THUMB_WIDTH, background=True) if info.has_video else ""
        return dur, w, h, QImage(thumb) if thumb else QImage()


class Previews(QObject):
    """Frames from all over a video, for the preview under the mouse pointer. Only the latest request is worked on;
    finished ones are kept as one wide picture, so the next time they appear at once."""

    frame = Signal(str, int, object)  # key, index, QImage

    def __init__(self, parent=None, workers: int = 3):
        super().__init__(parent)
        self._pool = ThreadPoolExecutor(max_workers=workers, thread_name_prefix="preview")
        self._token = 0
        self._lock = threading.Lock()
        self._got: dict[int, dict[int, QImage]] = {}

    def want(self, v: Video):
        times = media.preview_times(v.duration)
        self._token += 1
        with self._lock:
            self._got = {self._token: {}}
        if times:
            self._pool.submit(self._begin, self._token, v, times)

    def cancel(self):
        self._token += 1

    def shutdown(self):
        self._token += 1
        self._pool.shutdown(wait=False, cancel_futures=True)

    def _send(self, token, key, i, img):
        if token == self._token and not img.isNull():
            try:
                self.frame.emit(key, i, img)
            except RuntimeError:
                pass

    def _begin(self, token, v, times):  # thread
        if token != self._token:
            return
        key, n = norm(v.path), len(times)
        strip = QImage(str(media.preview_file(v.path, v.duration)))
        if not strip.isNull() and strip.width() % n == 0:
            w = strip.width() // n
            for i in range(n):
                self._send(token, key, i, strip.copy(i * w, 0, w, strip.height()))
            return
        step = 3 if n >= 9 else 2  # spread out, so a few frames already show the whole video
        for i in sorted(range(n), key=lambda i: (i % step, i)):
            try:
                self._pool.submit(self._one, token, v, key, i, times)
            except RuntimeError:  # shutting down
                return

    def _one(self, token, v, key, i, times):  # thread
        if token != self._token:
            return
        img = media.preview_frame(v.path, times[i], v.duration)
        self._send(token, key, i, img)
        with self._lock:
            got = self._got.get(token)
            if got is None:
                return
            got[i] = img
            if len(got) < len(times):
                return
            images = [got[k] for k in range(len(times))]
        good = [im for im in images if not im.isNull()]
        if len(good) < len(images) or len({(im.width(), im.height()) for im in good}) != 1:
            return
        w, h = good[0].width(), good[0].height()
        strip = QImage(w * len(images), h, QImage.Format_RGB32)
        p = QPainter(strip)
        for k, im in enumerate(images):
            p.drawImage(k * w, 0, im)
        p.end()
        strip.save(str(media.preview_file(v.path, v.duration)), "JPG", 80)
