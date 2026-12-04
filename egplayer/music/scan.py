"""Finds music and reads its tags. Runs as its own low-priority process (Lyrelight.exe --music-scan): a scan can't slow the
window down, and a file that makes the tag reader crash or hang is remembered and left out the next time.

The job arrives on stdin as one JSON line:
    {"db", "covers", "folders": folders of music, "full": read everything anew, "background": with low priority,
     "whole": look everywhere else too, "leave": not inside programs, games and Windows, "light": elsewhere, only where something was found}
A line "stop" after it ends the scan early, with what was found kept. Progress leaves on stdout as JSON lines:
    {"at": folder, "n": files so far, "new": songs read}      {"batch": songs}      {"end": {...}}
"""
from __future__ import annotations

import ctypes
import hashlib
import json
import os
import sys
import threading
import time
from collections import deque
from concurrent.futures import ThreadPoolExecutor

from .. import scanner

FLAG = "--music-scan"
SKIP = {"system volume information", "$recycle.bin", "node_modules", "__pycache__", "appdata"}
CLOUD = 0x1000 | 0x40000 | 0x400000  # reading it would download it
MIN_SIZE = 45           # less than the head of a sound
# How a file was found: "" in a folder of music, PC elsewhere, IN in a program, a game or Windows, NOT elsewhere and no sound.
# With ONLINE after it, it isn't on this PC (OneDrive and the like): known by its name, not read.
PC, IN, NOT, ONLINE = "pc", "in", "no", "~"
NEVER = {"$recycle.bin", "system volume information", "winsxs", "avast! sandbox"}   # deleted; not to be read; copies of files that are elsewhere, too
# Right below a drive: more folders of games and their mods. Only there, or albums named after games would count as theirs.
GAMES = {"games", "mods", "ubisoft", "ubisoft game launcher", "gog galaxy", "battle.net", "battle net", "roms", "emulators"}
GAME_ENDS = (" games", " mods", "modding")


class Scan:
    def __init__(self, job: dict, emit):
        from . import db, tags
        self.tags, self.dbm = tags, db
        tags.WORKS_FROM_TITLES = bool(job.get("titles", True))
        self.emit = emit
        self.lib = db.Library(job["db"], job.get("least", db.LEAST), job.get("share", db.alike.SHARE), job.get("small", db.SMALL))
        self.folders = [f for f in job["folders"] if isinstance(f, str)]
        self.covers = job.get("covers", "")
        self.full = bool(job.get("full"))
        self.whole, self.leave, self.light = bool(job.get("whole")), bool(job.get("leave")), bool(job.get("light"))
        self.stopping = False
        self.roots: set[str] = set()
        self.n = self.new = 0
        self.last = 0.0
        self.cache: dict = {}
        self.seen: set[str] = set()
        self.missing: list[str] = []
        self.failed: list[str] = []
        self.todo: list = []
        self.asked: deque = deque()     # files FFmpeg is asked about, several at a time
        self.pool = ThreadPoolExecutor(max(2, min(8, (os.cpu_count() or 4) // 2)))
        # the file that was being read when the process ended unexpectedly, if it did
        self.mark = job["db"] + ".reading"
        self.bad = self._bad()

    def _bad(self) -> dict[str, float]:
        bad: dict[str, float] = {}
        r = self.lib.db.execute("SELECT v FROM meta WHERE k='bad'").fetchone()
        try:
            bad = json.loads(r[0]) if r else {}
        except ValueError:
            pass
        try:
            with open(self.mark, encoding="utf-8") as f:
                p = f.read()
            os.remove(self.mark)
            if p and os.path.exists(p):
                bad[p] = os.path.getmtime(p)
                self.lib.db.execute("INSERT OR REPLACE INTO meta VALUES('bad', ?)", (json.dumps(dict(list(bad.items())[-500:])),))
        except OSError:
            pass
        return bad

    def run(self):
        known = self.lib.known()
        slash = lambda p: os.path.normcase(os.path.abspath(p)).rstrip("\\") + "\\"
        own = [f for f in self.folders if not any(slash(f) != slash(o) and slash(f).startswith(slash(o)) for o in self.folders)]
        self.roots = {os.path.normcase(os.path.abspath(f)) for f in self.folders}
        for root in own:
            if not os.path.isdir(root):
                self.missing.append(root)
            else:
                self._walk(root, known)
        flat: set[str] = set()
        if self.whole and not self.stopping:
            mine = tuple(slash(f) for f in own)
            if self.light:
                places = {os.path.normcase(d): (d, how) for d, how in ((os.path.dirname(p), k[3][:2]) for p, k in known.items()) if how in (PC, IN)}
                flat = {d for d in places if not (d + "\\").startswith(mine)}
                for d in sorted(flat):
                    if self.stopping:
                        break
                    self._folder(places[d][0], None, known, places[d][1])
            else:
                home = os.path.expanduser("~")
                todo = [r for r in [home] + scanner.drives() if not slash(r).startswith(mine)]  # your own folders first
                self.roots |= {os.path.normcase(os.path.abspath(r)) for r in todo}
                for root in todo:
                    if self.new and not self.stopping:  # something to look at while the rest is searched
                        self._settle()
                    self._walk(root, known, PC)
        self._answers(0)
        self._flush(True)
        self.pool.shutdown(wait=False, cancel_futures=True)
        gone = 0
        if not self.stopping:
            gone = self._gone(known, [slash(r) for r in own], flat)
        self.lib.tidy()
        if self.covers:
            self._covers(3.0 if self.stopping else 0.0)
        s, a, d = self.lib.counts()
        n = self.lib.sounds()
        self.lib.close()
        self.emit({"end": {"songs": s, "albums": a, "sounds": n, "new": self.new, "gone": gone, "missing": self.missing, "failed": len(self.failed), "roots": len(own) - len(self.missing),
                           "stopped": self.stopping}})

    def _settle(self):
        self._answers(0)
        self._flush()
        self.lib.tidy()
        self.cache.clear()  # albums without songs have gone
        if self.covers:
            self._covers(20.0)
        self.emit({"batch": self.new})

    def _gone(self, known, own, flat) -> int:
        """Forgets what isn't there any more: only where it could be looked for."""
        gone = 0
        for r in own:  # pulled out meanwhile
            if not os.path.isdir(r) and r not in [os.path.normcase(os.path.abspath(m)).rstrip("\\") + "\\" for m in self.missing]:
                self.missing.append(r)
        away = tuple(os.path.normcase(os.path.abspath(r)).rstrip("\\") + "\\" for r in self.missing)
        failed = tuple(os.path.normcase(f).rstrip("\\") + "\\" for f in self.failed)
        here = {os.path.normcase(d) for d in scanner.drives()}
        own = tuple(own)
        db = self.lib.db
        db.execute("BEGIN")
        for p, k in known.items():
            key = os.path.normcase(p)
            if key in self.seen or key.startswith(away) or key.startswith(failed):
                continue
            if self.whole and not key.startswith(own) and k[3].rstrip(ONLINE):  # found by a scan of the whole PC
                if self.light and os.path.dirname(key) not in flat:
                    continue
                drive = os.path.splitdrive(key)[0] + "\\"
                if len(drive) == 3 and drive not in here:  # an unplugged drive's songs come back with it
                    continue
            elif self.whole and self.light and not key.startswith(own):
                if os.path.exists(p):  # was in a folder of music; the next whole scan says what becomes of it
                    continue
            self.lib.drop(p)
            gone += k[3] != NOT
        db.execute("COMMIT")
        return gone

    def _walk(self, root, known, how=""):
        root = os.path.abspath(root)
        stack = [(root, how)]
        depth = 0
        at_root = len(os.path.splitdrive(root)[1]) <= 1
        while stack and depth < (5000000 if how else 200000) and not self.stopping:
            depth += 1
            folder, h = stack.pop()
            subs: list[tuple[str, str]] = []
            self._folder(folder, subs, known, h, at_root and folder == root)
            subs.sort(key=lambda x: x[0].casefold(), reverse=True)
            stack.extend(subs)

    def _enter(self, e, how, at_root) -> str | None:
        """How what's in this folder counts, or None: it isn't looked into."""
        low = e.name.lower()
        if e.is_junction() or low in NEVER:
            return None
        if not how:
            return None if low in SKIP else ""
        if os.path.normcase(e.path) in self.roots:
            return None
        if how == IN or low in scanner.SKIP_ANYWHERE or low[0] in ".$" or low in scanner.SKIP_PROGRAMS or low == "my games" or at_root and (
                low in scanner.SKIP_AT_ROOT or low in GAMES or low.endswith(GAME_ENDS)) or e.stat(follow_symlinks=False).st_file_attributes & scanner.HIDDEN:
            return None if self.leave else IN
        return PC

    def _folder(self, folder, subs, known, how="", at_root=False):
        now = time.monotonic()
        if now - self.last > 0.25:
            self.last = now
            self.emit({"at": folder, "n": self.n, "new": self.new})
        try:
            with os.scandir(folder) as it:
                entries = list(it)
        except FileNotFoundError:
            return
        except OSError:
            self.failed.append(folder)
            return
        if how and os.path.normcase(folder) not in self.roots and scanner.is_program(folder, entries):
            if self.leave:
                return
            how = IN
        music, cues = [], []
        for e in entries:
            try:
                if e.is_dir(follow_symlinks=False):
                    inside = self._enter(e, how, at_root) if subs is not None else None
                    if inside is not None:
                        subs.append((e.path, inside))
                    continue
                ext = e.name.rpartition(".")[2].lower()
                if ext == "cue":
                    cues.append(e)
                elif ext in self.tags.TYPES:
                    if how and e.is_symlink():  # the file itself is somewhere else
                        continue
                    st = e.stat()
                    if how and self.leave and st.st_file_attributes & scanner.HIDDEN:
                        continue
                    if st.st_size >= MIN_SIZE:
                        music.append((e.path, st.st_mtime, st.st_size, bool(st.st_file_attributes & CLOUD)))
            except OSError:
                pass
        if not music:
            return
        sheets = self._cues(folder, cues)
        for path, mtime, size, online in sorted(music, key=lambda x: x[0].casefold()):
            if self.stopping:
                return
            self.seen.add(os.path.normcase(path))
            cue, stamp = sheets.get(os.path.normcase(path), (None, 0.0))
            k = known.get(path)
            so = how + (ONLINE if online else "")
            if k and not self.full and abs(k[0] - mtime) < 0.01 and k[1] == size and abs((k[2] or 0) - stamp) < 0.01 and (k[3] == so or k[3] == NOT and how and not online):
                self.n += k[3] != NOT
                continue
            if online:
                self._online(path, mtime, size, stamp, so)
            else:
                self._read(path, mtime, size, cue, stamp, how)
            now = time.monotonic()
            if now - self.last > 0.25:  # a folder with ten thousand of them
                self.last = now
                self.emit({"at": folder, "n": self.n, "new": self.new})

    def _cues(self, folder, cues) -> dict:
        out = {}
        for e in cues:
            try:
                if e.stat().st_size > 1 << 20:
                    continue
                with open(e.path, "rb") as f:
                    c = self.tags.parse_cue(self.tags.decode(f.read()))
                stamp = e.stat().st_mtime
            except (OSError, ValueError):
                continue
            files = [(n, t) for n, t in c["files"] if len(t) > 1]
            for name, tracks in files:
                base = os.path.basename(name.replace("/", "\\"))
                p = os.path.join(folder, base)
                if not os.path.isfile(p):  # the sheet often still names the .wav it was made from
                    stem = os.path.splitext(base)[0]
                    p = next((os.path.join(folder, stem + "." + x) for x in self.tags.TYPES if os.path.isfile(os.path.join(folder, stem + "." + x))), "")
                if p:
                    out[os.path.normcase(p)] = ((c, tracks), stamp)
        return out

    def _online(self, path, mtime, size, stamp, how):
        """Reading it would download it: it's listed by its name."""
        s = self.tags.Song(path=path, codec=path.rpartition(".")[2].upper())
        s.title, s.track = self.tags._guess(path)
        self.n += 1
        self.new += 1
        self._add([s], path, mtime, size, stamp, how)

    def _read(self, path, mtime, size, cue, stamp, how=""):
        ext = path.rpartition(".")[2].lower()
        if ext in self.tags.MORE and not self.tags.begins_like_sound(path):
            self._add([], path, mtime, size, stamp, NOT)
            return
        if abs(self.bad.get(path, -1) - mtime) < 0.01:
            s = self.tags.Song(path=path, error="The tags can't be read.")
            s.title, s.track = self.tags._guess(path)
            if how:
                self._ask(s, path, mtime, size, cue, stamp, how, True)
                return
        elif ext in self.tags.MORE:
            s = self.tags.Song(path=path)
            s.title, s.track = self.tags._guess(path)
            self._ask(s, path, mtime, size, cue, stamp, how, True)
            return
        else:
            try:
                with open(self.mark, "w", encoding="utf-8", errors="replace") as f:
                    f.write(path)
            except OSError:
                pass
            s = self.tags.read(path)
            if s.duration <= 0:  # endings such as .dsf or .mpc belong to other things, too
                self._ask(s, path, mtime, size, cue, stamp, how, bool(how))
                return
        self._take(s, path, mtime, size, cue, stamp, how)

    def _ask(self, s, path, mtime, size, cue, stamp, how, must):
        self.asked.append((self.pool.submit(self.tags.probe, s), s, path, mtime, size, cue, stamp, how, must))
        self._answers(48)

    def _answers(self, most):
        """Takes what FFmpeg says, until no more than this many are waiting."""
        while self.asked and (len(self.asked) > most or self.asked[0][0].done()):
            f, s, path, mtime, size, cue, stamp, how, must = self.asked.popleft()
            if self.stopping and not f.done():
                f.cancel()
                continue  # found the next time
            now = time.monotonic()
            if now - self.last > 0.25:
                self.last = now
                self.emit({"at": os.path.dirname(path), "n": self.n, "new": self.new})
            if f.result() or not must:
                self._take(s, path, mtime, size, cue, stamp, how)
            else:
                self._add([], path, mtime, size, stamp, NOT)

    def _take(self, s, path, mtime, size, cue, stamp, how):
        self.n += 1
        songs = [s]
        if cue is None and s.cue:
            c = self.tags.parse_cue(s.cue)
            ts = [t for _, tr in c["files"] for t in tr]
            cue = (c, ts) if ts else None
        if cue is not None:
            songs = self.tags.cue_songs(s, *cue) or songs
        self._add(songs, path, mtime, size, stamp, how)
        self.new += len(songs)

    def _add(self, songs, path, mtime, size, stamp, how):
        self.todo.append((songs, path, mtime, size, stamp, how))
        if len(self.todo) >= 200:
            self._flush()

    def _flush(self, last=False):
        if self.todo:
            db, now = self.lib.db, time.time()
            db.execute("BEGIN IMMEDIATE")
            for songs, path, mtime, size, stamp, how in self.todo:
                # too short for music: not kept at all (a book's short parts are kept: its opening credits)
                songs = [s for s in songs if s.sub or not 0 < s.duration < self.lib.least or self.lib.is_book(s)]
                keep = [s.sub for s in songs]
                self.lib.drop_books(path, keep)
                for sid, sub in db.execute("SELECT id, sub FROM songs WHERE path=?", (path,)).fetchall():
                    if sub not in keep:
                        db.execute("DELETE FROM song_artists WHERE song_id=?", (sid,))
                        db.execute("DELETE FROM song_genres WHERE song_id=?", (sid,))
                        db.execute("DELETE FROM credits WHERE song_id=?", (sid,))
                        db.execute("DELETE FROM songs WHERE id=?", (sid,))
                self.lib.put(songs, mtime, size, now, self.cache, how[:2] in (PC, IN), how[:2] == IN)
                db.execute("INSERT OR REPLACE INTO files VALUES(?,?,?,?,?)", (path, mtime, size, stamp, how))
            db.execute("COMMIT")
            self.todo = []
            self.emit({"batch": self.new})
        if last:
            try:
                os.remove(self.mark)
            except OSError:
                pass

    def _covers(self, most: float = 0.0):
        """The covers of albums that have none yet, as they are; the window makes the small ones. most: seconds."""
        os.makedirs(self.covers, exist_ok=True)
        end = time.monotonic() + most
        rows = self.lib.db.execute("SELECT a.id, min(s.path) FROM albums a JOIN songs s ON s.album_id = a.id WHERE a.cover='' GROUP BY a.id").fetchall()
        names: dict[str, str] = {}
        for i, (aid, path) in enumerate(rows):
            if most and time.monotonic() > end:
                break
            folder = os.path.dirname(path)
            try:
                if os.stat(path).st_file_attributes & CLOUD:  # not for a picture
                    continue
            except OSError:
                continue
            data = self.tags.picture(path)
            ext = "img"
            if data is None:
                if folder not in names:
                    names[folder] = self.tags.folder_picture(folder) or self.tags.folder_picture(self.dbm.album_folder(path))
                if names[folder]:
                    try:
                        if os.path.getsize(names[folder]) <= self.tags.MAX_PICTURE:
                            with open(names[folder], "rb") as f:
                                data = f.read()
                    except OSError:
                        data = None
            if not data:
                self.lib.db.execute("UPDATE albums SET cover='-' WHERE id=?", (aid,))
                continue
            name = hashlib.sha1(data).hexdigest()[:24] + "." + ext
            p = os.path.join(self.covers, name)
            if not os.path.exists(p):
                try:
                    with open(p + ".tmp", "wb") as f:
                        f.write(data)
                    os.replace(p + ".tmp", p)
                except OSError:
                    continue
            self.lib.db.execute("UPDATE albums SET cover=? WHERE id=?", (name, aid))
            if i % 25 == 24:
                self.emit({"covers": i + 1})


def worker_main() -> int:
    import msvcrt
    k = ctypes.windll.kernel32
    k.GetStdHandle.restype = ctypes.c_void_p
    fin = msvcrt.open_osfhandle(k.GetStdHandle(-10), os.O_RDONLY)
    fout = os.fdopen(msvcrt.open_osfhandle(k.GetStdHandle(-11), 0), "wb")
    text = b""
    while b"\n" not in text:
        b = os.read(fin, 1 << 16)
        if not b:
            break
        text += b
    line, _, text = text.partition(b"\n")
    if not line.strip():  # the window was closed again at once
        return 1
    job = json.loads(line)
    if job.get("background"):
        k.GetCurrentProcess.restype = ctypes.c_void_p
        k.SetPriorityClass(ctypes.c_void_p(k.GetCurrentProcess()), 0x00100000)

    def emit(msg):
        fout.write(json.dumps(msg, ensure_ascii=True).encode("ascii") + b"\n")
        fout.flush()

    try:
        s = Scan(job, emit)

        def listen(rest=text):  # straight from the handle: nothing is left locked when the process ends
            try:
                while b"stop" not in rest:
                    b = os.read(fin, 64)
                    if not b:
                        return
                    rest = (rest + b)[-64:]
            except OSError:
                return
            s.stopping = True
        threading.Thread(target=listen, daemon=True).start()
        s.run()
    except OSError:
        return 1
    return 0


def worker_command() -> list[str]:
    if getattr(sys, "frozen", False):
        return [sys.executable, FLAG]
    root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    return [sys.executable, os.path.join(root, "run.pyw"), FLAG]
