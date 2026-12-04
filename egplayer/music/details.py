"""Everything there is to know about the song that plays: what's in the file, what was measured in its sound, all its tags."""
from __future__ import annotations

import html
import json
import math
import os
import re
import subprocess
import threading
import time

import mutagen
from PySide6.QtCore import QObject, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QFont, QGuiApplication, QImage, QPainter, QPixmap
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QPushButton, QTextBrowser, QToolButton, QVBoxLayout, QWidget

from .. import media, paths, theme
from . import tags
from .ui import clock, font

LONGEST = 3 * 3600    # seconds; a longer one isn't measured
VERSION = 1
FLAGS = media.CREATE_NO_WINDOW | media.BELOW_NORMAL
PARTS = (("file", "File"), ("sound", "Sound"), ("measured", "Measured"), ("tags", "Tags"), ("you", "You"))
LAYOUTS = {1: "mono", 2: "stereo", 3: "3.0", 4: "quad", 5: "5.0", 6: "5.1", 7: "6.1", 8: "7.1"}


def size_text(n: float) -> str:
    for unit in ("bytes", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n:,.0f} {unit}" if unit == "bytes" else f"{n:,.2f} {unit}"
        n /= 1024
    return ""


def when(t: float) -> str:
    return time.strftime("%d %b %Y, %H:%M", time.localtime(t)) if t and t > 0 else ""


def _plain(v) -> str:
    if isinstance(v, (list, tuple)):
        return "; ".join(_plain(x) for x in v)
    if isinstance(v, bytes):
        return f"{len(v):,} bytes"
    return str(v).replace("\x00", "; ").strip()


def raw_tags(f) -> list[tuple[str, str]]:
    """All of them, under the names they have in the file."""
    out: list[tuple[str, str]] = []
    t = getattr(f, "tags", None)
    if not t:
        return out
    try:
        items = list(t.items()) if hasattr(t, "items") else [x for x in t]
    except Exception:
        return out
    for k, v in items[:300]:
        k = str(k)
        if k.upper().startswith(("APIC", "COVR", "METADATA_BLOCK_PICTURE", "WM/PICTURE", "COVER ART")):
            data = getattr(v, "data", None)
            n = len(data) if data is not None else sum(len(x) for x in v) if isinstance(v, (list, tuple)) and v and isinstance(v[0], (bytes, str)) else 0
            out.append((k.split(":")[0], f"picture, {size_text(n)}" if n else "picture"))
            continue
        text = getattr(v, "text", v)
        s = _plain(text)
        if len(s) > 1500:
            s = s[:1500] + " …"
        if s:
            out.append((k, s))
    return sorted(out, key=lambda x: x[0].casefold())


def _probe(path: str) -> dict:
    cmd = [paths.ffprobe_exe(), "-v", "error", "-protocol_whitelist", "file", "-print_format", "json", "-show_format", "-show_streams", "-show_chapters", "file:" + path]
    try:
        r = subprocess.run(cmd, stdin=subprocess.DEVNULL, capture_output=True, timeout=20, creationflags=FLAGS)
        return json.loads(r.stdout.decode("utf-8", "replace") or "{}")
    except (OSError, ValueError, subprocess.SubprocessError):
        return {}


def gather(path: str, sub: int = 0, begin: float = 0.0, finish: float = 0.0) -> dict[str, list[tuple[str, str]]]:
    """What can be read without listening to it."""
    file: list[tuple[str, str]] = []
    sound: list[tuple[str, str]] = []
    out = {"file": file, "sound": sound, "tags": []}
    where = ("Folder", os.path.dirname(path).replace("\\", "\\\u200b"))   # may be broken after each part
    file.append(("Name", os.path.basename(path)))
    try:
        st = os.stat(path)
    except OSError as e:
        file += [("Note", e.strerror or "It can't be read."), where]
        return out
    file.append(("Size", f"{size_text(st.st_size)} ({st.st_size:,} bytes)" if st.st_size > 1024 else f"{st.st_size} bytes"))
    file += [("Created", when(getattr(st, "st_birthtime", st.st_ctime))), ("Changed", when(st.st_mtime))]
    if st.st_file_attributes & 0x441000:
        file += [("Note", "Online only: it isn't on this PC, and isn't read to show this."), where]
        return out
    d = _probe(path)
    fm = d.get("format", {})
    streams = d.get("streams", [])
    au = next((s for s in streams if s.get("codec_type") == "audio"), {})
    pics = [s for s in streams if s.get("codec_type") == "video"]
    if fm.get("format_long_name"):
        file.append(("Container", fm["format_long_name"]))
    try:
        f = mutagen.File(path)
    except Exception:
        f = None
    i = getattr(f, "info", None)
    n = lambda v: float(v) if v not in (None, "", "N/A") else 0.0
    try:
        rate, ch = int(n(au.get("sample_rate"))), int(n(au.get("channels")))
        dur = n(au.get("duration")) or n(fm.get("duration"))
        bits = int(n(au.get("bits_per_raw_sample"))) or int(n(au.get("bits_per_sample")))
        rate_avg = n(au.get("bit_rate")) or n(fm.get("bit_rate"))
    except ValueError:
        rate = ch = bits = 0
        dur = rate_avg = 0.0
    for p in pics[:4]:
        file.append(("Picture", f"{p.get('width', '?')} × {p.get('height', '?')}, {str(p.get('codec_name', '')).upper()}" + (f", {p['tags']['comment']}" if p.get("tags", {}).get("comment") else "")))
    others = [s for s in streams if s.get("codec_type") not in ("audio", "video")]
    tracks = sum(s.get("codec_type") == "audio" for s in streams)
    if tracks > 1:
        file.append(("Sound tracks", f"{tracks}, the first is played"))
    if others:
        file.append(("Also in it", ", ".join(str(s.get("codec_type")) for s in others)))
    if d.get("chapters"):
        file.append(("Chapters", str(len(d["chapters"]))))
    ft = {str(k).lower(): str(v) for k, v in {**(fm.get("tags") or {}), **(au.get("tags") or {})}.items()}
    enc = getattr(i, "encoder_info", "") or ft.get("encoder", "") or ft.get("encoded_by", "")
    if enc:
        file.append(("Made with", str(enc)))
    if getattr(i, "encoder_settings", ""):
        file.append(("Settings", str(i.encoder_settings)))
    side = [x for x in (os.path.splitext(path)[0] + e for e in (".lrc", ".txt", ".cue")) if os.path.exists(x)]
    if side:
        file.append(("Beside it", ", ".join(os.path.basename(x) for x in side)))
    # ---- the sound
    if au:
        name = str(au.get("codec_long_name") or au.get("codec_name") or "")
        sound.append(("Codec", name))
        if au.get("profile") and str(au["profile"]).lower() not in ("unknown", "-1"):
            sound.append(("Profile", str(au["profile"])))
        if rate:
            sound.append(("Sample rate", f"{rate:,} Hz, reaches to {rate / 2000:g} kHz"))
        lossless = str(au.get("codec_name", "")).startswith("pcm") or str(au.get("codec_name")) in ("flac", "alac", "ape", "wavpack", "tta", "tak", "truehd", "mlp", "dsd_lsbf", "dsd_msbf", "dsd_lsbf_planar", "dsd_msbf_planar")
        if bits:
            sound.append(("Bits per sample", f"{bits}, {6.02 * bits:.0f} dB from loudest to quietest"))
        elif not lossless:
            sound.append(("Bits per sample", "none of its own: it's made smaller by leaving things out"))
        if ch:
            sound.append(("Channels", f"{ch}, {au.get('channel_layout') or LAYOUTS.get(ch, '')}".rstrip(", ")))
        if dur:
            sound.append(("Length", f"{clock(dur)} ({dur:.3f} s)"))
            if rate:
                sound.append(("Samples", f"{round(dur * rate):,} in each channel"))
        if rate_avg:
            sound.append(("Bit rate", f"{rate_avg / 1000:,.0f} kbit/s on average"))
            if rate and ch:
                full = rate * ch * (bits or 16)
                sound.append(("Compared", f"{rate_avg / full * 100:.0f} % of {full / 1000:,.0f} kbit/s uncompressed ({bits or 16} bits)"))
        mode = getattr(i, "bitrate_mode", None)
        if mode is not None and "UNKNOWN" not in str(mode):
            sound.append(("Bit rate mode", {"CBR": "constant", "VBR": "variable", "ABR": "average"}.get(str(mode).rpartition(".")[2], str(mode))))
        if getattr(i, "layer", 0) and getattr(i, "version", 0):
            sound.append(("MPEG", f"version {i.version:g}, layer {i.layer}"))
        if getattr(i, "mode", None) in (0, 1, 2, 3) and getattr(i, "layer", 0):
            sound.append(("Stereo", ("stereo", "joint stereo", "two channels", "mono")[i.mode]))
        for a, t, u in (("min_blocksize", "Smallest block", "samples"), ("max_blocksize", "Largest block", "samples"), ("min_framesize", "Smallest frame", "bytes"), ("max_framesize", "Largest frame", "bytes")):
            v = getattr(i, a, 0)
            if v:
                sound.append((t, f"{v:,} {u}"))
        if getattr(i, "md5_signature", 0):
            sound.append(("MD5 of the sound", f"{i.md5_signature:032x}"))
        if getattr(f, "seektable", None):
            sound.append(("Seek points", f"{len(f.seektable.seekpoints):,}"))
        delay, pad = int(n(au.get("initial_padding"))) or int(n(au.get("start_pts"))) if str(au.get("start_pts", "")).lstrip("-").isdigit() else 0, int(n(au.get("trailing_padding")))
        if delay and delay > 0:
            sound.append(("Added in front", f"{delay:,} samples, left out when it's played"))
        if pad:
            sound.append(("Added at the end", f"{pad:,} samples, left out when it's played"))
        for s in au.get("side_data_list", []) or []:
            if s.get("side_data_type") == "Replay Gain":
                sound.append(("ReplayGain", ", ".join(f"{k.replace('_', ' ')} {v}" for k, v in s.items() if k != "side_data_type")))
        if au.get("bits_per_sample") and au.get("sample_fmt"):
            sound.append(("As stored", str(au["sample_fmt"])))
        elif au.get("sample_fmt"):
            sound.append(("Decoded as", str(au["sample_fmt"])))
        if sub:
            sound.append(("Part of the file", f"{clock(begin)} to {clock(finish) if finish else 'the end'}"))
    file.append(where)
    if f is not None:
        out["tags"] = raw_tags(f)
        if f.tags is not None and type(f.tags).__name__ not in ("dict",):
            kind = type(f.tags).__name__
            v = getattr(f.tags, "version", None)
            kind = f"ID3 {'.'.join(str(x) for x in v)}" if kind in ("ID3", "_WaveID3", "_IFFID3", "_DSFID3") and isinstance(v, tuple) else {"VCFLACDict": "Vorbis comments", "VComment": "Vorbis comments", "OggVCommentDict": "Vorbis comments", "OggOpusVComment": "Vorbis comments", "MP4Tags": "MP4 atoms", "APEv2": "APEv2", "ASFTags": "ASF"}.get(kind, kind.strip("_"))
            file.append(("Kind of tags", f"{kind}, {len(out['tags'])}"))
    return out


# ---------------------------------------------------------------------- measuring
def measure(path: str, begin: float, finish: float, rate: int, started=lambda p: None) -> tuple[dict, bytes] | None:
    """Listens to all of it once: (numbers, the picture of its frequencies as a grey JPEG)"""
    graph = ("[0:a:0]asplit=4[a][b][c][d];[a]astats[x];[b]aformat=channel_layouts=stereo,pan=stereo|c0=0.5*c0+0.5*c1|c1=0.5*c0-0.5*c1,astats[y];"
             "[c]ebur128=peak=true:framelog=quiet[z];[d]aformat=channel_layouts=stereo,showspectrumpic=s=1000x320:mode=combined:legend=0:saturation=0:color=intensity:scale=log:drange=115[p]")
    cmd = [paths.ffmpeg_exe(), "-nostdin", "-hide_banner", "-v", "info", "-nostats", "-protocol_whitelist", "file,pipe"]
    if begin:
        cmd += ["-ss", f"{begin:.6f}"]
    cmd += ["-i", "file:" + path]
    if finish:
        cmd += ["-t", f"{finish - begin:.6f}"]
    cmd += ["-filter_complex", graph, "-map", "[x]", "-f", "null", "-", "-map", "[y]", "-f", "null", "-", "-map", "[z]", "-f", "null", "-",
            "-map", "[p]", "-frames:v", "1", "-c:v", "mjpeg", "-q:v", "3", "-f", "image2pipe", "pipe:1"]
    if finish:
        cmd = [x for x in cmd]
    try:
        p = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, creationflags=FLAGS)
    except OSError:
        return None
    started(p)
    try:
        pic, err = p.communicate(timeout=1800)
    except subprocess.TimeoutExpired:
        p.kill()
        p.communicate()
        return None
    text = err.decode("utf-8", "replace")
    stats: list[dict] = []
    for m in re.finditer(r"\[Parsed_astats_\d+ @ ([0-9a-fx]+)\] (.*)", text):
        s = next((x for x in stats if x["id"] == m.group(1)), None)
        if s is None:
            s = {"id": m.group(1), "ch": [], "all": {}}
            stats.append(s)
        k, _, v = m.group(2).partition(":")
        if k == "Channel":
            s["ch"].append({})
        elif k.startswith("Overall"):
            s["over"] = True
        else:
            (s["all"] if s.get("over") else s["ch"][-1] if s["ch"] else {})[k.strip()] = v.strip()

    def num(v, d=None):
        try:
            x = float(v)
            return x if math.isfinite(x) else d
        except (TypeError, ValueError):
            return d
    if len(stats) < 2:
        return None
    # the order they end in isn't certain: the one whose channels are middle and sides has none of the file's own layout
    out: dict = {"v": VERSION}
    main = side = None
    for s in stats:
        idx = int(re.search(r"\[Parsed_astats_(\d+) @ " + re.escape(s["id"]), text).group(1))
        if idx <= 2:
            main = s
        else:
            side = s
    if main is None or side is None:
        return None
    a = main["all"]
    out["peak"], out["rms"] = num(a.get("Peak level dB")), num(a.get("RMS level dB"))
    out["loud"], out["quiet"] = num(a.get("RMS peak dB")), num(a.get("RMS trough dB", a.get("RMS through dB")))
    out["dc"] = num(a.get("DC offset"), 0.0)
    out["noise"] = num(a.get("Noise floor dB"))
    out["bits"] = a.get("Bit depth", "")
    out["samples"] = num(a.get("Number of samples"), 0)
    ch = main["ch"]
    out["channels"] = [(num(c.get("Peak level dB")), num(c.get("RMS level dB")), num(c.get("Crest factor")), num(c.get("Peak count"), 0), num(c.get("Flat factor"), 0)) for c in ch[:8]]
    if len(ch) >= 2 and len(side["ch"]) >= 2:
        lin = lambda v: 10 ** (v / 20) if v is not None else 0.0
        mid, sid = lin(num(side["ch"][0].get("RMS level dB"))), lin(num(side["ch"][1].get("RMS level dB")))
        l, r = lin(num(ch[0].get("RMS level dB"))), lin(num(ch[1].get("RMS level dB")))
        if l > 1e-9 and r > 1e-9:
            out["corr"] = max(-1.0, min(1.0, (mid * mid - sid * sid) / (l * r)))
            out["width"] = sid / mid if mid > 1e-9 else 9.9
            out["balance"] = 20 * math.log10(r / l)
    tail = text[text.rfind("Summary:"):]
    for k, pat in (("lufs", r"I:\s+(-?[\d.]+) LUFS"), ("lra", r"LRA:\s+(-?[\d.]+) LU"), ("lra_lo", r"LRA low:\s+(-?[\d.]+) LUFS"), ("lra_hi", r"LRA high:\s+(-?[\d.]+) LUFS"), ("tp", r"Peak:\s+(-?[\d.]+) dBFS")):
        m = re.search(pat, tail)
        if m:
            out[k] = float(m.group(1))
    out["rate"] = rate
    if pic:
        out["top"] = reach(pic, rate)
    return out, pic or b""


def reach(pic: bytes, rate: int) -> float:
    """How high the sound goes, in Hz: where the picture of its frequencies gets dark."""
    img = QImage.fromData(pic).convertToFormat(QImage.Format_Grayscale8)
    if img.isNull() or not rate:
        return 0.0
    h, w, bpl = img.height(), img.width(), img.bytesPerLine()
    b = bytes(img.constBits())
    rows = [sum(b[y * bpl:y * bpl + w:3]) / (w / 3) for y in range(h)]
    top = max(rows) or 1.0
    base = min(rows)
    for y in range(h):
        if rows[y] - base > max(5.0, (top - base) * .055):
            return (h - y) / h * rate / 2
    return 0.0


def words(m: dict, row) -> list[tuple[str, str]]:
    """What was measured, in words."""
    out: list[tuple[str, str]] = []
    db = lambda v: f"{v:+.1f} dB" if v is not None else "silence"
    if "lufs" in m and m["lufs"] > -69:
        out.append(("Loudness", f"{m['lufs']:.1f} LUFS" + (", very loud" if m["lufs"] > -9 else ", loud" if m["lufs"] > -12 else ", quiet" if m["lufs"] < -20 else "")))
    if "lra" in m:
        out.append(("Loudness range", f"{m['lra']:.1f} LU" + (f" ({m['lra_lo']:.0f} to {m['lra_hi']:.0f} LUFS)" if "lra_lo" in m and "lra_hi" in m else "")))
    if "tp" in m:
        out.append(("True peak", f"{m['tp']:+.1f} dBFS" + (", over full scale between the samples" if m["tp"] > 0 else "")))
    out.append(("Sample peak", db(m.get("peak"))))
    if m.get("rms") is not None:
        out.append(("RMS", f"{db(m['rms'])}, between {db(m.get('quiet'))} and {db(m.get('loud'))}"))
        if m.get("peak") is not None:
            c = m["peak"] - m["rms"]
            out.append(("Peak over RMS", f"{c:.1f} dB" + (", strongly compressed" if c < 8 else ", lively" if c > 16 else "")))
    if "tp" in m and "lufs" in m and m["lufs"] > -69:
        out.append(("Peak over loudness", f"{m['tp'] - m['lufs']:.1f} dB"))
    ch = m.get("channels") or []
    for n, c in zip(("Left", "Right", "Centre", "Bass", "Left back", "Right back", "Side L", "Side R") if len(ch) > 2 else ("Left", "Right") if len(ch) == 2 else ("The channel",), ch):
        out.append((n, f"peak {db(c[0])}, RMS {db(c[1])}"))
    clipped = sum((c[3] or 0) for c in ch if c[0] is not None and c[0] > -.02)
    if any((c[4] or 0) > 2 and c[0] is not None and c[0] > -.3 for c in ch):
        out.append(("Clipping", "yes: its loudest places are flat"))
    elif clipped > 20:
        out.append(("Clipping", f"maybe: {clipped:,.0f} samples at full scale"))
    else:
        out.append(("Clipping", "none"))
    if "corr" in m:
        c = m["corr"]
        out.append(("Left and right", f"{c:+.2f}, " + ("the same: mono" if c > .995 else "much alike" if c > .8 else "wide" if c > .2 else "very wide" if c > -.1 else "against each other: much is lost in mono")))
        out.append(("Sides to middle", f"{m['width'] * 100:.0f} %"))
        if abs(m.get("balance", 0)) > .05:
            out.append(("Balance", f"{abs(m['balance']):.1f} dB to the {'right' if m['balance'] > 0 else 'left'}"))
    if abs(m.get("dc", 0)) > .0005:
        out.append(("Offset from zero", f"{m['dc'] * 100:+.3f} %"))
    if m.get("bits"):
        used = m["bits"].split("/")
        if row is not None and row.lossless and len(used) >= 2 and used[0].isdigit() and row.bits:
            real = int(used[0])
            out.append(("Bits used", f"{real} of {row.bits}" + (", the rest is empty" if row.bits >= 24 and real <= 16 else "")))
    if m.get("top") and m.get("rate"):
        t, half = m["top"], m["rate"] / 2
        note = ""
        if row is not None and row.lossless and 14500 <= t < 17000 and half >= 22000:
            note = ", low for this kind of file: it may have been made from a lossy one"
        elif row is not None and row.lossless and half > 24500 and t < 24500:
            note = ", no more than at 48 kHz"
        out.append(("Reaches to", f"{t / 1000:.1f} kHz{note}"))
    if m.get("samples") and m.get("rate"):
        out.append(("Exact length", f"{m['samples'] / m['rate']:.4f} s"))
    return out


class Inspector(QObject):
    """Reads and measures in the background; only what's asked for last counts."""
    read = Signal(object, object)             # (path, sub), what gather() gives
    measured = Signal(object, object, object) # (path, sub), numbers or None, picture

    def __init__(self, lib, parent=None):
        super().__init__(parent)
        self.lib = lib
        self._cond = threading.Condition()
        self._want = None
        self._stop = False
        self._proc: subprocess.Popen | None = None
        self._thread: threading.Thread | None = None

    def want(self, row):
        if row is None:
            return
        with self._cond:
            self._want = (row.path, row.sub, row.begin or 0.0, row.finish or 0.0, row.duration or 0.0, row.rate or 0)
            self._cond.notify()
        p = self._proc
        if p is not None:  # another song is of no interest now
            try:
                p.kill()
            except OSError:
                pass
        if self._thread is None:
            self._thread = threading.Thread(target=self._work, daemon=True)
            self._thread.start()

    def shutdown(self):
        with self._cond:
            self._stop = True
            self._cond.notify_all()
        p = self._proc
        if p is not None:
            try:
                p.kill()
            except OSError:
                pass

    def _started(self, p):
        self._proc = p
        if self._stop or self._want is not None:
            p.kill()

    def _work(self):
        while True:
            with self._cond:
                while self._want is None and not self._stop:
                    self._cond.wait()
                if self._stop:
                    return
                (path, sub, begin, finish, duration, rate), self._want = self._want, None
            key = (path, sub)
            try:
                try:
                    got = gather(path, sub, begin, finish)
                except Exception as e:  # whatever a damaged file can do
                    got = {"file": [("Note", str(e)[:200])], "sound": [], "tags": []}
                self.read.emit(key, got)
                if self._want is not None or self._stop:
                    continue
                kept = self.lib.facts(path, sub)
                if kept is not None:
                    self.measured.emit(key, *kept)
                    continue
                online = False
                try:
                    online = bool(os.stat(path).st_file_attributes & 0x441000)
                except OSError:
                    online = True
                r = None
                if not online and 0 < duration < LONGEST:
                    r = measure(path, begin, finish, rate, self._started)
                    self._proc = None
                if self._want is None and not self._stop:
                    self.measured.emit(key, *(r or (None, b"")))
            except RuntimeError:  # the window is gone
                return


# ---------------------------------------------------------------------- showing
PALETTE = ((0, 6, 7, 16), (46, 26, 24, 74), (96, 88, 36, 128), (150, 190, 66, 96), (200, 255, 138, 74), (235, 255, 214, 130), (255, 255, 255, 240))


def coloured(pic: bytes) -> QImage:
    img = QImage.fromData(pic)
    if img.isNull():
        return img
    img = img.convertToFormat(QImage.Format_Grayscale8).convertToFormat(QImage.Format_Indexed8)
    table = []
    for i in range(256):
        for (a, *c0), (b, *c1) in zip(PALETTE, PALETTE[1:]):
            if a <= i <= b:
                k = (i - a) / (b - a)
                table.append(QColor(*[round(x + (y - x) * k) for x, y in zip(c0, c1)]).rgb())
                break
    grey = QImage.fromData(pic).convertToFormat(QImage.Format_Grayscale8)
    out = QImage(bytes(grey.constBits()), grey.width(), grey.height(), grey.bytesPerLine(), QImage.Format_Indexed8)
    out.setColorTable(table)
    return out.convertToFormat(QImage.Format_RGB32)


class SpectrumPicture(QWidget):
    """The whole song: time from left to right, frequencies from bottom to top. A click goes there."""
    sought = Signal(float)

    def __init__(self, player):
        super().__init__()
        self.player = player
        self.img = QImage()
        self.rate = 0
        self.top = 0.0
        self.note = ""
        self.setMinimumHeight(150)
        self.setCursor(Qt.PointingHandCursor)
        self.setAccessibleName("Picture of the song's frequencies")
        self.setAttribute(Qt.WA_OpaquePaintEvent)      # it fills all of itself: what's under it isn't painted with it
        self._x = None
        self._still: tuple | None = None
        player.positionChanged.connect(self._moved)

    def sizeHint(self):
        return QSize(280, 160)

    def set(self, img: QImage, rate: int, top: float, note: str = ""):
        self.img, self.rate, self.top, self.note = img, rate, top, note
        self._still = None
        self.update()

    def _moved(self, t: float):
        """The line of what's heard: only its strip is painted again, and only when it has moved a little"""
        d = self.player.duration
        if not self.isVisible() or not d or self.img.isNull():
            return
        x = self.width() * t / d
        if self._x is None or abs(x - self._x) * self.devicePixelRatioF() >= .25:
            a, b = sorted((x, x if self._x is None else self._x))
            self._x = x
            self.update(int(a) - 2, 0, int(b - a) + 5, self.height())

    def _picture(self) -> QPixmap:
        """The picture with its scale, drawn once for a size (it was scaled again for each move of the line)"""
        dpr = self.devicePixelRatioF()
        key = (self.width(), self.height(), dpr, self.img.cacheKey(), self.rate)
        if self._still is not None and self._still[0] == key:
            return self._still[1]
        pm = QPixmap(max(1, round(self.width() * dpr)), max(1, round(self.height() * dpr)))
        pm.setDevicePixelRatio(dpr)
        p = QPainter(pm)
        p.setRenderHint(QPainter.SmoothPixmapTransform)
        r = QRectF(self.rect())
        p.fillRect(r, QColor("#06070f"))
        p.drawImage(r, self.img)
        p.setFont(font(10.5, mono=True))
        half = self.rate / 2
        for k in (5, 10, 15, 20, 30, 40, 60, 80):
            if k * 1000 < half * .97:
                y = r.height() * (1 - k * 1000 / half)
                p.setPen(QColor(255, 255, 255, 26))
                p.drawLine(0, int(y), int(r.width()), int(y))
                p.setPen(QColor(255, 255, 255, 150))
                p.drawText(QRectF(3, y - 14, 60, 13), Qt.AlignVCenter, f"{k} kHz")
        p.end()
        self._still = (key, pm)
        return pm

    def mousePressEvent(self, e):
        d = self.player.duration
        if e.button() == Qt.LeftButton and d and not self.img.isNull():
            self.sought.emit(max(0.0, min(d, e.position().x() / max(1, self.width()) * d)))

    def paintEvent(self, _e):
        p = QPainter(self)
        p.setRenderHint(QPainter.SmoothPixmapTransform)
        r = QRectF(self.rect())
        p.fillRect(r, QColor("#06070f"))
        if self.img.isNull():
            p.setPen(QColor(theme.TEXT_DIM))
            p.drawText(r, Qt.AlignCenter, self.note)
            return
        p.drawPixmap(0, 0, self._picture())
        if self.player.duration:
            x = r.width() * self.player.pos / self.player.duration
            p.fillRect(QRectF(x - .75, 0, 1.5, r.height()), QColor(255, 255, 255, 200))


class DetailsPanel(QWidget):
    """The picture, and tables to read and copy."""

    def __init__(self, page):
        super().__init__()
        self.page, self.player = page, page.player
        self.key = None
        self.row = None
        self.data: dict[str, list[tuple[str, str]]] = {}
        self.facts: dict | None = None
        self.state = ""
        self.inspector = Inspector(page.lib, self)
        self.inspector.read.connect(self._on_read)
        self.inspector.measured.connect(self._on_measured)
        self.picture = SpectrumPicture(self.player)
        self.picture.sought.connect(self.player.seek)
        self.text = QTextBrowser()
        self.text.setAccessibleName("About the file")
        self.text.setFrameShape(QFrame.NoFrame)
        self.text.setOpenLinks(False)
        self.text.setFont(font(12.5))
        self.text.setStyleSheet("QTextBrowser { background: transparent; border: 0; }")
        self.tabs: dict[str, QToolButton] = {}
        bar = QHBoxLayout()
        bar.setContentsMargins(8, 6, 8, 2)
        bar.setSpacing(2)
        for k, t in (("", "All"),) + PARTS:
            b = QToolButton()
            b.setText(t)
            b.setCheckable(True)
            b.setAutoExclusive(True)
            theme.styled(b, lambda: f"QToolButton {{ border: 0; border-radius: 4px; padding: 4px 7px; color: {theme.TEXT_DIM}; background: transparent; }} QToolButton:checked {{ color: {theme.TEXT}; background: {theme.PANEL_2}; }}"
                            f"QToolButton:hover {{ color: {theme.TEXT}; }} QToolButton:focus {{ border: 1px solid {theme.ACCENT}; }}")
            b.clicked.connect(lambda _=False, k=k: self.show_part(k))
            self.tabs[k] = b
            bar.addWidget(b)
        bar.addStretch(1)
        self.part = str(page.qs.value("music/details", ""))
        if self.part not in self.tabs:
            self.part = ""
        self.tabs[self.part].setChecked(True)
        self.copy = QPushButton("Copy")
        self.copy.setToolTip("Copy all of it as text")
        self.copy.clicked.connect(lambda: QGuiApplication.clipboard().setText(self.plain()))
        low = QHBoxLayout()
        low.setContentsMargins(10, 2, 10, 6)
        self.info = QLabel("")
        self.info.setProperty("dim", True)
        low.addWidget(self.info, 1)
        low.addWidget(self.copy)
        l = QVBoxLayout(self)
        l.setContentsMargins(0, 0, 0, 0)
        l.setSpacing(2)
        l.addWidget(self.picture)
        l.addLayout(bar)
        l.addWidget(self.text, 1)
        l.addLayout(low)
        self.player.songChanged.connect(self.refresh)
        self.player.settingsChanged.connect(lambda k: k in ("rating", "fav") and self._fill())

    def showEvent(self, e):
        super().showEvent(e)
        self.refresh()

    def show_part(self, k: str):
        self.part = k
        self.page.qs.setValue("music/details", k)
        self._fill()

    def refresh(self):
        if not self.isVisible():
            return
        r = self.player.now()
        key = (r.path, r.sub) if r is not None else None
        if key != self.key:
            self.key, self.row, self.data, self.facts = key, r, {}, None
            self.state = "Reading…" if r is not None else ""
            self.picture.set(QImage(), 0, 0.0, "Listening to it…" if r is not None else "Nothing plays")
            self.inspector.want(r)
        self.row = r
        self._fill()

    def _on_read(self, key, data):
        if key == self.key:
            self.data, self.state = data, "Measuring…"
            self._fill()

    def _on_measured(self, key, facts, pic):
        if key != self.key:
            return
        self.facts, self.state = facts, ""
        if facts is not None:
            img = coloured(pic) if pic else QImage()
            self.picture.set(img, facts.get("rate") or 0, facts.get("top") or 0.0, "")
            if not facts.get("kept"):
                facts["kept"] = True
                try:
                    self.page.lib.set_facts(key[0], key[1], facts, pic)
                except Exception:
                    pass
        else:
            self.picture.set(QImage(), 0, 0.0, "It couldn't be measured")
        self._fill()

    def parts(self) -> list[tuple[str, list[tuple[str, str]]]]:
        r = self.row
        you: list[tuple[str, str]] = []
        if r is not None:
            you = [("Played", f"{r.plays or 0} times"), ("Last", when(r.last)), ("In the library since", when(r.added)), ("Rating", f"{r.rating or 0} of 5"), ("Favourite", "yes" if r.fav else "no")]
            if r.gain is not None:
                you.append(("ReplayGain", f"{r.gain:+.2f} dB" + (f", peak {r.peak:.4f}" if r.peak else "")))
            if r.album_gain is not None:
                you.append(("ReplayGain, album", f"{r.album_gain:+.2f} dB" + (f", peak {r.album_peak:.4f}" if r.album_peak else "")))
            if r.bpm:
                you.append(("Tempo", f"{r.bpm:g} BPM"))
            elif r.abpm:
                you.append(("Tempo", f"{r.abpm:.1f} BPM, worked out"))
            if r.mkey:
                you.append(("Key", r.mkey))
            elif r.akey:
                from .analysis import camelot, parse_key
                k = parse_key(r.akey)
                you.append(("Key", f"{r.akey} ({camelot(*k)}), worked out" if k else r.akey))
            if r.energy is not None:
                e = round(r.energy * 100)
                you.append(("Energy", f"{e} of 100, " + ("calm" if e < 30 else "steady" if e < 55 else "lively" if e < 75 else "very lively")))
            names = [n for (n,) in self.page.lib.db.execute("SELECT DISTINCT p.name FROM playlist_songs s JOIN playlists p ON p.id = s.playlist_id WHERE s.path=? AND s.sub=?", (r.path, r.sub)).fetchall()]
            if names:
                you.append(("In playlists", ", ".join(names[:8])))
        all_ = {"file": self.data.get("file", []), "sound": self.data.get("sound", []), "measured": words(self.facts, r) if self.facts else [], "tags": self.data.get("tags", []), "you": you}
        return [(t, [x for x in all_[k] if x[1] not in ("", None)]) for k, t in PARTS if not self.part or self.part == k]

    def plain(self) -> str:
        old, self.part = self.part, ""
        out = []
        for t, rows in self.parts():
            if rows:
                out += [t] + [f"  {a}: {b}".replace("\u200b", "") for a, b in rows] + [""]
        self.part = old
        return "\n".join(out)

    def _fill(self):
        if not self.isVisible():
            return
        if self.row is None:
            self.text.setHtml("")
            self.info.setText("")
            return
        at = self.text.verticalScrollBar().value()
        h = [f"<style>td {{ padding: 2px 8px 2px 0; vertical-align: top; }} .k {{ color: {theme.TEXT_DIM}; white-space: nowrap; }} .h {{ color: {theme.ACCENT}; font-weight: 600; padding-top: 8px; }}</style><table cellspacing=0 width=100%>"]
        n = 0
        for t, rows in self.parts():
            if rows:
                h.append(f"<tr><td class=h colspan=2>{t}</td></tr>")
                h += [f"<tr><td class=k width=33%>{html.escape(a)}</td><td>{html.escape(b)}</td></tr>" for a, b in rows]
                n += len(rows)
        self.text.setHtml("".join(h) + "</table>")
        self.text.verticalScrollBar().setValue(at)
        self.info.setText(self.state or f"{n} details")


__all__ = ["DetailsPanel", "Inspector", "gather", "measure", "words", "tags", "QFont"]
