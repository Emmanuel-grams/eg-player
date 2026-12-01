"""Finds video files. Runs as its own low-priority process (Lyrelight.exe --scan-worker), so a scan of the whole
PC can't slow down playback or the window. No Qt in here: the worker must start fast.

The job arrives on stdin as one JSON line; results leave on stdout as JSON lines:
    {"at": folder, "n": videos so far}
    {"f": [[path, size, modified, added, cloud], ...]}
    {"end": {"done": [roots read completely], "missing": [roots that aren't there], "failed": [unreadable folders]}}
"""
from __future__ import annotations

import ctypes
import json
import os
import sys
import time

FLAG = "--scan-worker"

HIDDEN, REPARSE = 0x2, 0x400
CLOUD = 0x1000 | 0x40000 | 0x400000  # offline / recall on open / recall on access: reading it would download it

# Whole-PC scans leave these alone: Windows, installed programs, games, caches and developer folders
SKIP_AT_ROOT = {"windows", "programdata", "perflogs", "recovery", "msocache", "windows.old", "config.msi", "onedrivetemp"}
SKIP_PROGRAMS = {"program files", "program files (x86)", "xboxgames", "steamapps", "steamlibrary", "epic games", "riot games"}
SKIP_ANYWHERE = {"appdata", "node_modules", "site-packages", "__pycache__", "venv", "system volume information", "$recycle.bin"}
# A folder holding a program (an .exe with its .dll files) is skipped with everything in it: that's where game
# cutscenes and tutorial clips live. Folders with these names never count as one, however messy they are.
PERSONAL = {"downloads", "desktop", "documents", "videos", "movies", "pictures", "music", "recordings", "captures", "onedrive"}
GAME_ONLY = {"bik", "smk", "roq"}  # cutscene formats
SKIP_ALWAYS = {"system volume information", "$recycle.bin"}
# These endings also belong to other things (TypeScript, Go modules…), so the content decides
AMBIGUOUS = {"ts", "mts", "m2ts", "m2t", "tp", "trp", "mod", "tod"}
MIN_SIZE = 1024
MIN_SIZE_WHOLE = 64 * 1024  # on a whole-PC scan, smaller ones are interface animations and the like


def drives() -> list[str]:
    """Fixed and removable drives that are ready (no network, CD or Google Drive's streaming drive)."""
    k = ctypes.windll.kernel32
    mask, out = k.GetLogicalDrives(), []
    for i in range(26):
        root = f"{chr(65 + i)}:\\"
        if not mask >> i & 1 or k.GetDriveTypeW(root) not in (2, 3):
            continue
        label = ctypes.create_unicode_buffer(261)
        if k.GetVolumeInformationW(root, label, 261, None, None, None, None, 0) and label.value != "Google Drive":
            out.append(root)
    return out


def on_network(path: str) -> bool:
    root = os.path.splitdrive(path)[0]
    return root.startswith("\\\\") or ctypes.windll.kernel32.GetDriveTypeW(root + "\\") == 4


def looks_like_video(path: str) -> bool:
    try:
        with open(path, "rb") as f:
            b = f.read(400)
    except OSError:
        return False
    if len(b) < 400:
        return False
    return (b[0] == b[188] == 0x47) or (b[4] == b[196] == 0x47) or b[:4] == b"\0\0\1\xba"


def is_program(folder: str, entries) -> bool:
    exe = dll = 0
    for e in entries:
        end = e.name[-4:].lower()
        exe += end == ".exe"
        dll += end == ".dll"
    return bool(exe) and dll >= 2 and os.path.basename(folder).lower() not in PERSONAL


class Scan:
    def __init__(self, job: dict, emit):
        self.exts = set(job["exts"])
        self.recursive = [(r, bool(w)) for r, w in job.get("recursive", [])]
        self.flat = job.get("flat", [])
        self.programs = bool(job.get("programs"))  # whole-PC scans: look inside programs and games too
        self.roots = {os.path.normcase(r) for r, _ in self.recursive}
        self.emit = emit
        self.batch: list = []
        self.count = 0
        self.last = 0.0
        self.result = {"done": [], "missing": [], "failed": []}

    def run(self):
        for root, whole in self.recursive:
            if not os.path.isdir(root):
                self.result["missing"].append(root)
                continue
            self._walk(root, whole)
            self.result["done"].append(root)
        for folder in self.flat:
            self._folder(folder, False, None)
        self._flush()
        self.emit({"end": self.result})

    def _walk(self, root, whole):
        stack = [root]
        at_root = len(os.path.splitdrive(root)[1]) <= 1
        while stack:
            folder = stack.pop()
            subs: list[str] = []
            self._folder(folder, whole, subs, SKIP_AT_ROOT if at_root and folder == root else ())
            subs.reverse()  # alphabetical, depth first
            stack.extend(subs)

    def _folder(self, folder, whole, subs, skip_here=()):
        self._tick(folder)
        try:
            it = os.scandir(folder)
        except FileNotFoundError:
            return
        except OSError:
            self.result["failed"].append(folder)
            return
        entries = []
        with it:
            while True:
                try:
                    entries.append(next(it))
                except StopIteration:
                    break
                except OSError:
                    self.result["failed"].append(folder)
                    break
        if whole and not self.programs and self._is_program(folder, entries):
            return
        for e in entries:
            try:
                self._entry(e, whole, subs, skip_here)
            except OSError:
                pass

    def _is_program(self, folder, entries):
        return os.path.normcase(folder) not in self.roots and is_program(folder, entries)

    def _entry(self, e, whole, subs, skip_here):
        name = e.name
        if e.is_dir(follow_symlinks=False):
            if subs is None or e.is_junction():
                return
            low = name.lower()
            if low in SKIP_ALWAYS or os.path.normcase(e.path) in self.roots:
                return
            if whole and not self.programs and low in SKIP_PROGRAMS:
                return
            if whole and (low in SKIP_ANYWHERE or low in skip_here or low[0] in ".$"
                          or e.stat(follow_symlinks=False).st_file_attributes & HIDDEN):
                return
            subs.append(e.path)
            return
        ext = name.rpartition(".")[2].lower()
        if ext not in self.exts or e.is_symlink():
            return
        st = e.stat(follow_symlinks=False)
        cloud = bool(st.st_file_attributes & CLOUD)
        if whole and (st.st_file_attributes & HIDDEN or (ext in GAME_ONLY and not self.programs)):
            return
        if st.st_size < (MIN_SIZE_WHOLE if whole else MIN_SIZE):
            return
        if ext in AMBIGUOUS and (whole if cloud else not looks_like_video(e.path)):
            return
        added = getattr(st, "st_birthtime", 0) or st.st_ctime
        self.batch.append([e.path, st.st_size, int(st.st_mtime), int(added), cloud])
        self.count += 1

    def _tick(self, folder):
        now = time.monotonic()
        if now - self.last > 0.3 or len(self.batch) >= 400:
            self.last = now
            self._flush()
            self.emit({"at": folder, "n": self.count})

    def _flush(self):
        if self.batch:
            self.emit({"f": self.batch})
            self.batch = []


def worker_main() -> int:
    """Entry point of the worker process. It has no console, so stdin/stdout are opened from their handles."""
    import msvcrt
    k = ctypes.windll.kernel32
    k.GetStdHandle.restype = ctypes.c_void_p
    fin = os.fdopen(msvcrt.open_osfhandle(k.GetStdHandle(-10), os.O_RDONLY), "rb")
    fout = os.fdopen(msvcrt.open_osfhandle(k.GetStdHandle(-11), 0), "wb")
    job = json.loads(fin.readline())
    if job.get("background"):
        k.GetCurrentProcess.restype = ctypes.c_void_p
        k.SetPriorityClass(ctypes.c_void_p(k.GetCurrentProcess()), 0x00100000)  # low CPU and disk priority

    def emit(msg):
        fout.write(json.dumps(msg, ensure_ascii=True).encode("ascii") + b"\n")
        fout.flush()

    try:
        Scan(job, emit).run()
    except OSError:  # the app was closed
        return 1
    return 0


def worker_command() -> list[str]:
    if getattr(sys, "frozen", False):
        return [sys.executable, FLAG]
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    return [sys.executable, os.path.join(root, "run.pyw"), FLAG]
