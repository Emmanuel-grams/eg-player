"""Media probing (ffprobe), thumbnails and audio waveform peaks, computed off the UI thread."""
from __future__ import annotations

import hashlib
import json
import os
import subprocess
import threading
from array import array
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass, field
from pathlib import Path

from PySide6.QtCore import QObject, Signal
from PySide6.QtGui import QImage

from . import paths

CREATE_NO_WINDOW = 0x08000000 if os.name == "nt" else 0
BELOW_NORMAL = 0x00004000 if os.name == "nt" else 0
LOCAL_ONLY = ["-protocol_whitelist", "file"]  # a file found by scanning must not make FFmpeg open network addresses
WAVE_RATE = 100  # peak buckets per second of audio


def _run(args: list[str], timeout: float | None = None, binary: bool = False, low: bool = False):
    return subprocess.run(args, capture_output=True, timeout=timeout,
                          creationflags=CREATE_NO_WINDOW | (BELOW_NORMAL if low else 0), text=not binary,
                          encoding=None if binary else "utf-8", errors=None if binary else "replace")


def _fraction(s: str | None) -> float:
    if not s or s in ("0/0", "N/A"):
        return 0.0
    try:
        if "/" in s:
            a, b = s.split("/", 1)
            b = float(b)
            x = float(a) / b if b else 0.0
        else:
            x = float(s)
    except (ValueError, OverflowError):
        return 0.0
    return x if abs(x) < 1e9 else 0.0  # what damaged files claim ("not a number" too)


@dataclass
class MediaInfo:
    path: str
    name: str = ""
    duration: float = 0.0
    fps: float = 0.0
    width: int = 0
    height: int = 0
    sar: float = 1.0
    rotation: int = 0
    vcodec: str = ""
    pix_fmt: str = ""
    color_space: str = ""
    color_range: str = ""
    acodec: str = ""
    sample_rate: int = 0
    channels: int = 0
    bitrate: int = 0
    size_bytes: int = 0
    container: str = ""
    has_video: bool = False
    has_audio: bool = False
    error: str = ""
    thumb: str = ""
    extra: dict = field(default_factory=dict)

    @property
    def ok(self) -> bool:
        return not self.error and (self.has_video or self.has_audio)

    def to_dict(self) -> dict:
        d = asdict(self)
        d.pop("extra", None)
        return d


def probe(path: str, background: bool = False) -> MediaInfo:
    """background: for the media browser - low priority, and only the file itself is read."""
    info = MediaInfo(path=path, name=Path(path).name)
    try:
        info.size_bytes = os.path.getsize(path)
    except OSError:
        pass
    try:
        r = _run([paths.ffprobe_exe(), "-v", "error", *(LOCAL_ONLY if background else []), "-print_format", "json",
                  "-show_format", "-show_streams", path], timeout=20 if background else 60, low=background)
    except (OSError, subprocess.TimeoutExpired) as e:
        info.error = f"ffprobe failed: {e}"
        return info
    if r.returncode != 0:
        info.error = ((r.stderr or "").strip().splitlines() or ["Unsupported file"])[-1]
        return info
    try:
        data = json.loads(r.stdout or "{}")
    except json.JSONDecodeError:
        info.error = "Could not read media information"
        return info
    fmt = data.get("format", {})
    info.container = fmt.get("format_long_name") or fmt.get("format_name", "")
    info.duration = _fraction(fmt.get("duration"))
    try:
        info.bitrate = int(fmt.get("bit_rate") or 0)
    except ValueError:
        pass
    for st in data.get("streams", []):
        ctype = st.get("codec_type")
        disp = st.get("disposition", {}) or {}
        if ctype == "video" and not info.has_video and not disp.get("attached_pic"):
            info.has_video = True
            info.vcodec = st.get("codec_name", "")
            info.width = int(st.get("width") or 0)
            info.height = int(st.get("height") or 0)
            info.pix_fmt = st.get("pix_fmt", "")
            info.color_space = st.get("color_space", "") or ""
            info.color_range = st.get("color_range", "") or ("pc" if info.pix_fmt.startswith("yuvj") else "")
            fps = _fraction(st.get("avg_frame_rate"))
            rfps = _fraction(st.get("r_frame_rate"))
            if fps <= 0 or fps > 1000:
                fps = rfps
            if rfps and fps and abs(rfps - fps) / rfps < 0.01:
                fps = rfps  # prefer the exact rational rate (e.g. 24000/1001)
            info.fps = fps if 0 < fps <= 1000 else 0.0
            sar = st.get("sample_aspect_ratio")
            if sar and sar not in ("0:1", "1:1", "N/A") and ":" in sar:
                a, b = sar.split(":", 1)
                try:
                    info.sar = float(a) / float(b) if float(b) else 1.0
                except ValueError:
                    pass
            for sd in st.get("side_data_list", []) or []:
                if "rotation" in sd:
                    try:
                        info.rotation = int(round(float(sd["rotation"]))) % 360
                    except (TypeError, ValueError):
                        pass
            if not info.duration:
                info.duration = _fraction(st.get("duration"))
        elif ctype == "audio" and not info.has_audio:
            info.has_audio = True
            info.acodec = st.get("codec_name", "")
            info.sample_rate = int(st.get("sample_rate") or 0)
            info.channels = int(st.get("channels") or 0)
            if not info.duration:
                info.duration = _fraction(st.get("duration"))
    if not info.has_video and not info.has_audio:
        info.error = "No playable video or audio streams"
    if info.has_video and info.fps <= 0:
        info.fps = 30.0
    return info


def _cache_key(path: str, extra: str = "") -> str:
    try:
        st = os.stat(path)
        sig = f"{os.path.abspath(path)}|{st.st_size}|{st.st_mtime_ns}|{extra}"
    except OSError:
        sig = f"{path}|{extra}"
    return hashlib.sha1(sig.encode("utf-8", "replace")).hexdigest()[:20]


def thumbnail_file(path: str, width: int) -> Path:
    return paths.cache_dir() / f"{_cache_key(path, f'thumb{width}')}.jpg"


def make_thumbnail(info: MediaInfo, width: int = 192, background: bool = False) -> str:
    if not info.has_video:
        return ""
    out = thumbnail_file(info.path, width)
    if out.exists() and out.stat().st_size > 0:
        return str(out)
    t = min(max(info.duration * 0.1, 0.0), 10.0) if info.duration else 0.0
    # the media browser moves on from a black frame (a fade-in, a title card…) to a later one
    times = (t, info.duration * 0.3, info.duration * 0.6, 0.0) if background and info.duration > 2 else (t, 0.0)
    for n, ss in enumerate(times):
        try:
            _run([paths.ffmpeg_exe(), "-hide_banner", "-loglevel", "error", "-y",
                  *([*LOCAL_ONLY, "-noaccurate_seek"] if background else []), "-ss", f"{ss:.3f}",
                  "-i", info.path, "-map", "0:V:0", "-frames:v", "1",
                  "-vf", _card_scale(width) if background else f"scale={width}:-2:flags=bicubic",
                  "-q:v", "3", str(out)], timeout=20 if background else 60, low=background)
        except (OSError, subprocess.TimeoutExpired):
            continue
        if out.exists() and out.stat().st_size > 0 and (not background or n == len(times) - 1 or not _is_black(out)):
            return str(out)
    return ""


def preview_times(duration: float) -> list[float]:
    """Moments spread evenly over a video, for the media browser's hover preview."""
    n = 4 if duration < 10 else 6 if duration < 60 else 9 if duration < 600 else 12
    return [(i + 0.5) * duration / n for i in range(n)] if duration > 1 else []


def preview_file(path: str, duration: float) -> Path:
    return paths.cache_dir() / f"{_cache_key(path, f'preview{duration:.0f}')}.jpg"


def preview_frame(path: str, t: float, duration: float, width: int = 320) -> QImage:
    """One frame as a picture. In longer videos it's the nearest keyframe, which takes a fraction of the time."""
    try:
        r = _run([paths.ffmpeg_exe(), "-hide_banner", "-loglevel", "error", "-nostdin", *LOCAL_ONLY, "-threads", "2",
                  *(["-noaccurate_seek"] if duration > 120 else []), "-ss", f"{t:.3f}", "-i", path, "-map", "0:V:0",
                  "-frames:v", "1", "-vf", _card_scale(width), "-f", "image2pipe", "-c:v", "mjpeg", "-q:v", "4", "pipe:1"],
                 timeout=15, binary=True, low=True)
    except (OSError, subprocess.TimeoutExpired):
        return QImage()
    return QImage.fromData(r.stdout) if r.stdout else QImage()


def _card_scale(width: int) -> str:
    """Scales to fit a 16:9 card of this width, with square pixels."""
    return (f"scale=w='trunc(min({width},{width}*iw*sar/(ih*16/9))/2)*2':h='trunc(ow*ih/(iw*sar)/2)*2':flags=bicubic,"
            f"setsar=1")


def _is_black(picture: Path | QImage) -> bool:
    img = picture if isinstance(picture, QImage) else QImage(str(picture))
    img = img.scaled(24, 14).convertToFormat(QImage.Format_Grayscale8)
    values = [img.pixelColor(x, y).red() for y in range(0, img.height(), 2) for x in range(0, img.width(), 2)]
    return bool(values) and max(values) < 40


def make_waveform(info: MediaInfo) -> bytes:
    """Return peak amplitudes (0..255), WAVE_RATE values per second of source audio."""
    if not info.has_audio or info.duration <= 0:
        return b""
    out = paths.cache_dir() / f"{_cache_key(info.path, 'wave2')}.peaks"
    if out.exists() and out.stat().st_size > 0:
        return out.read_bytes()
    rate = 8000 if info.duration < 1800 else 2000
    per = rate // WAVE_RATE
    try:
        proc = subprocess.Popen([paths.ffmpeg_exe(), "-hide_banner", "-loglevel", "error", "-i", info.path,
                                 "-vn", "-sn", "-map", "0:a:0", "-ac", "1", "-ar", str(rate), "-f", "s16le", "-"],
                                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, creationflags=CREATE_NO_WINDOW)
    except OSError:
        return b""
    peaks = bytearray()
    chunk_bytes = per * 2 * 4096
    leftover = b""
    assert proc.stdout is not None
    while True:
        buf = proc.stdout.read(chunk_bytes)
        if not buf:
            break
        buf = leftover + buf
        usable = len(buf) - (len(buf) % (per * 2))
        leftover = buf[usable:]
        a = array("h")
        a.frombytes(buf[:usable])
        for i in range(0, len(a), per):
            seg = a[i:i + per]
            m = max(max(seg), -min(seg))
            peaks.append(min(255, m >> 7))
    proc.wait()
    # normalise so quiet recordings still show a readable shape
    if peaks:
        top = max(peaks) or 1
        if top < 200:
            scale = 230.0 / top
            peaks = bytearray(min(255, int(p * scale)) for p in peaks)
        try:
            out.write_bytes(bytes(peaks))
        except OSError:
            pass
    return bytes(peaks)


class MediaManager(QObject):
    """Caches MediaInfo per path and produces thumbnails/waveforms in a thread pool."""

    probed = Signal(str, object)        # path, MediaInfo
    thumbReady = Signal(str, str)       # path, thumb file
    waveReady = Signal(str, bytes)      # path, peaks

    def __init__(self, parent=None):
        super().__init__(parent)
        self._pool = ThreadPoolExecutor(max_workers=3, thread_name_prefix="media")
        self._lock = threading.Lock()
        self.infos: dict[str, MediaInfo] = {}
        self.waves: dict[str, bytes] = {}
        self._pending: set[str] = set()

    def get(self, path: str) -> MediaInfo | None:
        return self.infos.get(os.path.normcase(os.path.abspath(path)))

    def probe_sync(self, path: str) -> MediaInfo:
        key = os.path.normcase(os.path.abspath(path))
        if key in self.infos:
            return self.infos[key]
        info = probe(path)
        self.infos[key] = info
        return info

    def request(self, path: str) -> None:
        key = os.path.normcase(os.path.abspath(path))
        with self._lock:
            if key in self._pending:
                return
            self._pending.add(key)
        self._pool.submit(self._work, path, key)

    def _work(self, path: str, key: str) -> None:
        info = self.infos.get(key) or probe(path)
        self.infos[key] = info
        self.probed.emit(path, info)
        if not info.ok:
            return
        thumb = make_thumbnail(info)
        if thumb:
            info.thumb = thumb
            self.thumbReady.emit(path, thumb)
        peaks = make_waveform(info)
        if peaks:
            self.waves[key] = peaks
            self.waveReady.emit(path, peaks)

    def wave(self, path: str) -> bytes:
        return self.waves.get(os.path.normcase(os.path.abspath(path)), b"")

    def shutdown(self) -> None:
        self._pool.shutdown(wait=False, cancel_futures=True)
