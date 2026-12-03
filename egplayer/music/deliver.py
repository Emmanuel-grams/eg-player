"""Delivering: exporting songs as they're heard (or to a loudness target), and checking files for faults. No windows here: the
Deliver window (deliver_window.py) and the tests both use this.

Exporting renders each song with a second engine set up as the player is (equalizer, enhancements, loudness matching), into floats as
fast as it goes; the same code makes the sound as when it plays, so the two are the same to the bit. Then the level is set (a target
with a true-peak ceiling, by turning down or by a limiter at four times the rate), and FFmpeg writes the file: rate, bits, dither,
tags and cover, Broadcast WAV, and the notes as cue points."""
from __future__ import annotations

import datetime
import math
import os
import re
import shutil
import struct
import subprocess
import tempfile
import time
from array import array
from dataclasses import dataclass, field

from .. import paths
from . import engine as eng

FORMATS = {   # extension, encoder for 16 / 24 / 32 bits (lossless) or the lossy one
    "wav": (".wav", {16: "pcm_s16le", 24: "pcm_s24le", 32: "pcm_f32le"}),
    "flac": (".flac", {16: "flac", 24: "flac"}),
    "aiff": (".aiff", {16: "pcm_s16be", 24: "pcm_s24be"}),
    "mp3": (".mp3", "libmp3lame"),
    "aac": (".m4a", "aac"),
    "opus": (".opus", "libopus"),
}
LOSSY = ("mp3", "aac", "opus")
QUALITY = {"mp3": (("320", "320 kbps"), ("v0", "VBR, best (V0)"), ("192", "192 kbps")), "aac": (("256", "256 kbps"), ("320", "320 kbps"), ("192", "192 kbps")),
           "opus": (("160", "160 kbps"), ("256", "256 kbps"), ("128", "128 kbps"))}
DITHER = {"none": "", "tpdf": "triangular", "shaped": "shibata"}
TOKENS = ("title", "artist", "album", "track", "disc", "year", "genre", "file")
NO = re.compile(r'[<>:"/\\|?*\x00-\x1f]')


def ffmpeg() -> str:
    return str(paths.bin_dir() / "ffmpeg.exe")


def run(args: list[str], timeout: float = 3600) -> subprocess.CompletedProcess:
    return subprocess.run(args, capture_output=True, timeout=timeout, creationflags=0x08000000)


@dataclass
class Settings:
    fmt: str = "flac"
    rate: int = 0                 # 0: as the source
    bits: int = 24
    dither: str = "tpdf"
    quality: str = ""             # lossy: from QUALITY
    eq: bool = True
    fx: bool = True
    aids: bool = False            # balance, mono, crossfeed
    loudness: str = "heard"       # "as_is", "heard" (the player's loudness matching), "target"
    target: float = -14.0
    ceiling: float = -1.0
    limit: bool = False           # reach the target with a limiter, rather than turning down to stay under the ceiling
    album: bool = False           # one gain for all
    tags: bool = True
    bwf: bool = False
    description: str = ""
    originator: str = ""
    cues: bool = True
    pattern: str = "{artist} - {title}"
    folder: str = ""
    replace: bool = False


@dataclass
class Song:
    path: str
    title: str = ""
    artist: str = ""
    album: str = ""
    track: int | None = None
    disc: int | None = None
    year: int | None = None
    genre: str = ""
    begin: float = 0.0
    finish: float = 0.0
    sub: int = 0                  # which song of the file (a CUE sheet's)
    gain: float = 1.0             # linear: the player's loudness matching, when it's asked for
    notes: list = field(default_factory=list)       # (seconds, text, till)


@dataclass
class Result:
    song: Song
    path: str = ""
    error: str = ""
    lufs: float = 0.0
    tp: float = 0.0
    gain: float = 0.0             # dB applied after rendering
    note: str = ""
    backup: str = ""


def name_for(s: Song, pattern: str) -> str:
    """The new file's name, without its extension."""
    vals = {"title": s.title or os.path.splitext(os.path.basename(s.path))[0], "artist": s.artist or "", "album": s.album or "",
            "track": f"{s.track:02d}" if s.track else "", "disc": str(s.disc or ""), "year": str(s.year or ""), "genre": s.genre or "",
            "file": os.path.splitext(os.path.basename(s.path))[0]}
    out = re.sub(r"\{(\w+)(?::(\d+))?\}", lambda m: (vals.get(m.group(1), m.group(0)).zfill(int(m.group(2))) if m.group(2) else vals.get(m.group(1), m.group(0))), pattern)
    out = NO.sub("_", out).strip(" .-")
    out = re.sub(r"\s+", " ", out)
    out = re.sub(r"^[\s\-–]+|[\s\-–]+$", "", out)
    return (out or vals["file"])[:180]


# ---------------------------------------------------------------- rendering what's heard
def render(song: Song, configure, settings: Settings, raw: str, cancel=lambda: False) -> tuple[int, int]:
    """The song through an engine of its own into raw floats; returns (rate, frames). configure(engine) sets it up as the player."""
    if os.path.exists(raw):
        os.remove(raw)
    e = eng.Engine()
    try:
        e.output(eng.FILE, "", raw)
        code = getattr(configure, "__code__", None)
        configure(e, song) if code is not None and code.co_argcount >= 2 else configure(e)   # Remaster as for this song
        t0 = time.time()
        while e.poll().kind != eng.FILE and time.time() - t0 < 10:
            time.sleep(.005)
        gain = song.gain if settings.loudness == "heard" else 1.0
        e.play(song.path, 0.0, song.begin or 0.0, song.finish or 0.0, gain, 1, False)
        t0 = time.time()
        started = False
        while time.time() - t0 < 3600:
            if cancel():
                raise InterruptedError("stopped")
            st = e.poll()
            if st.errors:
                raise ValueError(st.error or "it can't be read")
            if st.playing:
                started = True
            if started and (st.ended or not st.playing):
                break
            time.sleep(.005)
        time.sleep(.05)
        rate = e.poll().out_rate or 48000
        frames = e.played()
        lat = e.poll().fx_lat
    finally:
        e.close()
    return rate, frames, lat


def read_raw(raw: str, skip: int, frames: int) -> array:
    """The music of a rendered file: after the look-ahead (and what the enhancements hold back), exactly as long as the song."""
    out = array("f")
    with open(raw, "rb") as f:
        f.seek(skip * 8)
        out.frombytes(f.read(frames * 8))
    return out


def measure(frames: array, rate: int) -> eng.MeterOut:
    m = eng.FileMeter(rate)
    m.feed(frames)
    o = m.read()
    m.close()
    return o


# ---------------------------------------------------------------- writing
def write(song: Song, frames: array, rate: int, gain_db: float, settings: Settings, out: str, limit_at: float | None = None):
    """frames (floats at rate) into `out`, turned by gain_db, limited at a true-peak ceiling if asked, in the chosen format."""
    fmt = settings.fmt
    ext, enc = FORMATS[fmt]
    to_rate = 48000 if fmt == "opus" else (settings.rate or rate)
    with tempfile.TemporaryDirectory() as tmp:
        src = os.path.join(tmp, "in.f32")
        with open(src, "wb") as f:
            frames.tofile(f)
        chain = [f"volume={gain_db:.6f}dB"] if abs(gain_db) > 1e-9 else []
        if limit_at is not None:      # a limiter at four times the rate, so peaks between the samples are caught too
            chain += [f"aresample={rate * 4}:resampler=soxr", f"alimiter=limit={10 ** (limit_at / 20):.6f}:attack=1:release=60:level=false:latency=true",
                      f"aresample={rate}:resampler=soxr"]
        bits = settings.bits if fmt not in LOSSY else 32
        sample = {16: "s16", 24: "s32", 32: "flt"}[bits] if fmt not in LOSSY else None
        if fmt == "aiff" and bits == 32:
            bits, sample = 24, "s32"
        swr = [f"osr={to_rate}", "resampler=soxr"]
        if sample:
            swr.append(f"osf={sample}")
            if bits == 16 and DITHER.get(settings.dither):
                swr.append(f"dither_method={DITHER[settings.dither]}")
        chain.append("aresample=" + ":".join(swr))
        args = [ffmpeg(), "-v", "error", "-nostdin", "-y", "-f", "f32le", "-ar", str(rate), "-ac", "2", "-i", src]
        tagged = settings.tags and os.path.exists(song.path)
        if tagged:
            args += ["-i", song.path, "-map_metadata", "1"]
        args += ["-map", "0:a", "-af", ",".join(chain)]
        if tagged and fmt in ("flac", "mp3", "aac"):
            args += ["-map", "1:v?", "-c:v", "copy", "-disposition:v", "attached_pic"]
        if fmt in LOSSY:
            q = settings.quality or QUALITY[fmt][0][0]
            args += ["-c:a", enc]
            args += ["-q:a", "0"] if q == "v0" else ["-b:a", f"{q}k"]
            if fmt == "mp3":
                args += ["-id3v2_version", "3"]
            if fmt == "aac":
                args += ["-movflags", "+faststart"]
        else:
            args += ["-c:a", enc[bits]]
            if fmt == "flac":
                args += ["-compression_level", "8"] + (["-sample_fmt", "s32", "-bits_per_raw_sample", "24"] if bits == 24 else ["-sample_fmt", "s16"])
        if fmt == "wav":
            args += ["-rf64", "auto"]
            if settings.bwf:
                now = datetime.datetime.now()
                args += ["-write_bext", "1", "-metadata", f"description={settings.description[:256]}", "-metadata", f"originator={settings.originator[:32]}",
                         "-metadata", f"originator_reference={paths.APP_NAME}{now:%Y%m%d%H%M%S}"[:32], "-metadata", f"origination_date={now:%Y-%m-%d}",
                         "-metadata", f"origination_time={now:%H:%M:%S}", "-metadata", f"coding_history=A=PCM,F={to_rate},W={bits},M=stereo,T={paths.APP_NAME}"]
        tmp_out = os.path.join(tmp, "out" + ext)
        args.append(tmp_out)
        p = run(args)
        if p.returncode != 0 or not os.path.exists(tmp_out):
            raise ValueError((p.stderr or b"").decode("utf-8", "replace").strip().splitlines()[-1:] or ["FFmpeg couldn't write it"])
        if fmt == "wav" and settings.cues and song.notes:
            add_cues(tmp_out, [(int(round(t * to_rate)), text) for t, text, _till in song.notes])
        shutil.move(tmp_out, out)


def add_cues(wav: str, cues: list[tuple[int, str]]):
    """Cue points and their labels, written into a WAV file after FFmpeg (it can't)."""
    if not cues:
        return
    with open(wav, "r+b") as f:
        head = f.read(12)
        if head[:4] not in (b"RIFF",) or head[8:12] != b"WAVE":
            return            # RF64: left as it is
        f.seek(0, 2)
        if f.tell() % 2:
            f.write(b"\0")
        cue = struct.pack("<I", len(cues))
        for i, (frame, _t) in enumerate(cues, 1):
            cue += struct.pack("<II4sIII", i, frame, b"data", 0, 0, frame)
        labels = b""
        for i, (_frame, text) in enumerate(cues, 1):
            t = (text or f"Note {i}").encode("utf-8")[:255] + b"\0"
            if len(t) % 2:
                t += b"\0"
            labels += b"labl" + struct.pack("<I", 4 + len(t.rstrip(b"\0")) + 1) + struct.pack("<I", i) + t
        lst = b"adtl" + labels
        f.write(b"cue " + struct.pack("<I", len(cue)) + cue)
        f.write(b"LIST" + struct.pack("<I", len(lst)) + lst)
        size = f.tell() - 8
        f.seek(4)
        f.write(struct.pack("<I", size))


def target_path(song: Song, settings: Settings) -> tuple[str, str]:
    """Where it goes, and where the original is kept first if it's replaced."""
    ext = FORMATS[settings.fmt][0]
    if settings.replace:
        out = os.path.splitext(song.path)[0] + ext
        return out, ""
    folder = settings.folder or os.path.join(os.path.expanduser("~"), "Music", f"{paths.APP_NAME} exports")
    os.makedirs(folder, exist_ok=True)
    base = name_for(song, settings.pattern)
    out = os.path.join(folder, base + ext)
    k = 2
    while os.path.exists(out) or os.path.normcase(os.path.abspath(out)) == os.path.normcase(os.path.abspath(song.path)):
        out = os.path.join(folder, f"{base} ({k}){ext}")
        k += 1
    return out, ""


def export(songs: list[Song], configure, settings: Settings, progress=lambda i, n, text: None, cancel=lambda: False) -> list[Result]:
    """Every song rendered, levelled and written. Originals are never overwritten, unless replacing them is asked for: then they're
    kept beside as "… (original).ext" first."""
    results = [Result(s) for s in songs]
    work = tempfile.mkdtemp(prefix="lyrelight-export-")
    rendered: list[tuple[array, int] | None] = [None] * len(songs)
    try:
        for i, s in enumerate(songs):
            if cancel():
                break
            progress(i, len(songs), f"Rendering {os.path.basename(s.path)}")
            try:
                raw = os.path.join(work, f"{i}.f32")
                rate, frames, lat = render(s, configure, settings, raw, cancel)
                data = read_raw(raw, eng.LOOK_AHEAD + lat, frames)
                os.remove(raw)
                rendered[i] = (data, rate)
            except Exception as e:
                results[i].error = str(e) or "it couldn't be rendered"
        # the level: as heard, or a target with a ceiling (for an album, one gain for all of them)
        gains = [0.0] * len(songs)
        limits: list[float | None] = [None] * len(songs)
        if settings.loudness == "target":
            ms = [measure(*r) if r else None for r in rendered]
            if settings.album:
                m = eng.FileMeter(next((r[1] for r in rendered if r), 48000))
                for r in rendered:
                    if r:
                        m.feed(r[0])
                whole = m.read()
                m.close()
                g = settings.target - whole.i
                top = max((max(x.tp_max) for x in ms if x), default=-200.0)
                if top + g > settings.ceiling and not settings.limit:
                    g = settings.ceiling - top
                gains = [g if r else 0.0 for r in rendered]
                if settings.limit:
                    limits = [settings.ceiling if r and max(x.tp_max) + g > settings.ceiling else None for r, x in zip(rendered, ms)]
            else:
                for i, (r, x) in enumerate(zip(rendered, ms)):
                    if not r or x is None or x.i < -100:
                        continue
                    g = settings.target - x.i
                    if max(x.tp_max) + g > settings.ceiling:
                        if settings.limit:
                            limits[i] = settings.ceiling
                        else:
                            g = settings.ceiling - max(x.tp_max)
                            results[i].note = f"turned down to stay under {settings.ceiling:g} dBTP: {x.i + g:.1f} LUFS instead of {settings.target:g}"
                    gains[i] = g
        for i, s in enumerate(songs):
            r = rendered[i]
            if r is None or cancel():
                continue
            progress(i, len(songs), f"Writing {os.path.basename(s.path)}")
            res = results[i]
            try:
                out, _ = target_path(s, settings)
                if settings.replace and os.path.exists(out):
                    stem, ext = os.path.splitext(out)
                    backup = f"{stem} (original){ext}"
                    k = 2
                    while os.path.exists(backup):
                        backup = f"{stem} (original {k}){ext}"
                        k += 1
                    shutil.copy2(out, backup)
                    res.backup = backup
                if settings.replace and os.path.normcase(out) != os.path.normcase(s.path) and os.path.exists(s.path):
                    pass      # another format beside it: the original stays as it is
                data, rate = r
                g, lim = gains[i], limits[i]
                write(s, data, rate, g, settings, out, lim)
                if lim is not None:          # limiting takes some loudness away: once more, a little louder, so the target is met
                    got = check_level(out)
                    if got and abs(got[0] - settings.target) > .15:
                        g += settings.target - got[0]
                        write(s, data, rate, g, settings, out, lim)
                got = check_level(out)
                if got:
                    res.lufs, res.tp = got
                    if lim is not None and got[1] > settings.ceiling + .05:     # the conversion back can raise a peak a little
                        write(s, data, rate, g, settings, out, lim - (got[1] - settings.ceiling) - .05)
                        res.lufs, res.tp = check_level(out) or got
                res.path, res.gain = out, g
            except Exception as e:
                res.error = str(e) or "it couldn't be written"
        progress(len(songs), len(songs), "Done")
    finally:
        shutil.rmtree(work, ignore_errors=True)
    return results


def check_level(path: str) -> tuple[float, float] | None:
    """Integrated loudness and true peak of a file, as decoded."""
    try:
        p = run([ffmpeg(), "-v", "error", "-nostdin", "-i", path, "-map", "a:0", "-ac", "2", "-f", "f32le", "-"])
        raw = p.stdout[: len(p.stdout) // 8 * 8]
        a = array("f")
        a.frombytes(raw)
        rate = rate_of(path)
        o = measure(a, rate)
        return o.i, max(o.tp_max)
    except Exception:
        return None


def rate_of(path: str) -> int:
    try:
        out = subprocess.run([str(paths.bin_dir() / "ffprobe.exe"), "-v", "error", "-select_streams", "a:0", "-show_entries", "stream=sample_rate",
                              "-of", "csv=p=0", path], capture_output=True, text=True, timeout=30, creationflags=0x08000000).stdout
        return int(out.strip().splitlines()[0])
    except (OSError, ValueError, IndexError, subprocess.SubprocessError):
        return 48000


# ---------------------------------------------------------------- checking
PROFILES = {
    "streaming": ("Streaming (−14 LUFS, −1 dBTP)", {"lufs": -14.0, "tol": 1.0, "tp": -1.0}),
    "apple": ("Apple Music (−16 LUFS, −1 dBTP)", {"lufs": -16.0, "tol": 1.0, "tp": -1.0}),
    "ebu": ("Broadcast, EBU R 128 (−23 LUFS ±0.5, −1 dBTP)", {"lufs": -23.0, "tol": .5, "tp": -1.0}),
    "atsc": ("US broadcast, ATSC A/85 (−24 LUFS ±2, −2 dBTP)", {"lufs": -24.0, "tol": 2.0, "tp": -2.0}),
    "cd": ("CD master (no clips, −0.3 dBTP)", {"tp": -0.3}),
    "faults": ("Only faults", {}),
}


@dataclass
class Report:
    path: str
    error: str = ""
    rate: int = 0
    codec: str = ""
    seconds: float = 0.0
    lufs: float = -200.0
    lra: float = 0.0
    tp: float = -200.0
    peak: float = -200.0
    check: eng.CheckOut | None = None
    top: float = 0.0                 # Hz: where the music stops, upwards
    findings: list = field(default_factory=list)    # (level: "fail" / "note", text)

    @property
    def verdict(self) -> str:
        if self.error:
            return "Couldn't be read"
        if any(k == "fail" for k, _ in self.findings):
            return "Fails"
        return "Notes" if self.findings else "Passes"


def probe(path: str) -> tuple[int, str, int]:
    """rate, codec, bits as the file says"""
    try:
        out = subprocess.run([str(paths.bin_dir() / "ffprobe.exe"), "-v", "error", "-select_streams", "a:0", "-show_entries",
                              "stream=sample_rate,codec_name,bits_per_raw_sample,bits_per_sample", "-of", "csv=p=0", path],
                             capture_output=True, text=True, timeout=30, creationflags=0x08000000).stdout.strip().splitlines()[0].split(",")
        nums = [int(x) for x in out[1:] if x.isdigit()]
        bits = max([n for n in nums[1:]] + [0]) if len(nums) > 1 else 0
        return int(out[1]), out[0], bits
    except (OSError, ValueError, IndexError, subprocess.SubprocessError):
        return 0, "", 0


LOSSLESS = ("flac", "alac", "wavpack", "ape", "tta", "mlp", "truehd", "tak")


def check_file(path: str, profile: str = "faults", cancel=lambda: False) -> Report:
    rep = Report(path)
    rate, codec, bits_said = probe(path)
    if not rate:
        rep.error = "no sound in it, or it can't be read"
        return rep
    rep.rate, rep.codec = rate, codec
    lossless = codec in LOSSLESS or codec.startswith("pcm_")
    try:
        p = subprocess.Popen([ffmpeg(), "-v", "error", "-nostdin", "-i", path, "-map", "a:0", "-ac", "2", "-f", "f32le", "-"],
                             stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, creationflags=0x08000000)
        m, c = eng.FileMeter(rate), eng.Checker(rate)
        spec, spec_n, total = None, 0, 0
        cols, low = 240, 20.0
        high = rate / 2
        want_every = rate * 8          # a look at the spectrum every 8 seconds
        since = want_every - rate * 2
        chunk = rate * 2 * 8
        tail = array("f")
        while True:
            if cancel():
                p.kill()
                raise InterruptedError("stopped")
            raw = p.stdout.read(chunk)
            if not raw:
                break
            a = array("f")
            a.frombytes(raw[: len(raw) // 8 * 8])
            m.feed(a)
            c.feed(a)
            total += len(a) // 2
            since += len(a) // 2
            tail = (tail + a)[-16384 * 2:]
            if since >= want_every and len(tail) >= 16384 * 2:
                since = 0
                got = eng.analyze_frames(tail, rate, eng.BOTH, 16384, eng.BLACKMAN_HARRIS, True, cols, low, high)
                if got:
                    pw = [10 ** (v / 10) for v in got[0]]
                    spec = pw if spec is None else [x + y for x, y in zip(spec, pw)]
                    spec_n += 1
        p.wait()
        o, k = m.read(), c.read()
        m.close()
        c.close()
    except InterruptedError:
        raise
    except Exception as e:
        rep.error = str(e) or "it can't be read"
        return rep
    if not total:
        rep.error = "no sound in it"
        return rep
    rep.seconds = total / rate
    rep.lufs, rep.lra, rep.tp = o.i, o.lra, max(o.tp_max)
    rep.peak = 20 * math.log10(max(k.peak[0], k.peak[1], 1e-12))
    rep.check = k
    f = rep.findings
    # the profile
    need = PROFILES.get(profile, PROFILES["faults"])[1]
    if "lufs" in need and rep.lufs > -150 and abs(rep.lufs - need["lufs"]) > need["tol"]:
        f.append(("fail", f"Loudness {rep.lufs:.1f} LUFS, wanted {need['lufs']:g} ±{need['tol']:g}"))
    if "tp" in need and rep.tp > need["tp"] + 0.05:
        f.append(("fail", f"True peak {rep.tp:+.1f} dBTP, at most {need['tp']:g} wanted"))
    # faults
    clips = k.clip_runs[0] + k.clip_runs[1]
    if clips:
        f.append(("fail", f"Clipped in {clips} place{'s' if clips > 1 else ''}, the first at {k.first_clip:.2f} s"))
    if k.dropouts:
        f.append(("fail", f"{k.dropouts} dropout{'s' if k.dropouts > 1 else ''} (digital silence in the music), the first at {k.first_dropout:.2f} s"))
    if k.clicks:
        f.append(("fail", f"{k.clicks} click{'s' if k.clicks > 1 else ''}, the first at {k.first_click:.2f} s"))
    dc = max(abs(k.dc[0]), abs(k.dc[1]))
    if dc > 0.005:
        f.append(("note", f"Offset from zero (DC): {20 * math.log10(dc):.0f} dBFS"))
    if k.lead > 2.0:
        f.append(("note", f"{k.lead:.1f} s of silence at the start"))
    if k.trail > 5.0:
        f.append(("note", f"{k.trail:.1f} s of silence at the end"))
    if k.negative > .05:
        f.append(("note", f"Left and right opposite in {k.negative * 100:.0f} % of it"))
    if k.mono_loss < -6:
        f.append(("note", f"In mono it loses {-k.mono_loss:.1f} dB"))
    if bits_said >= 24 and 0 < k.bits <= 16:
        f.append(("note", f"Says {bits_said} bits, but only {k.bits} are used"))
    # the spectrum: where it stops, and whether it stops like a lossy file or a lower rate did
    if spec is not None:
        spec = [x / spec_n for x in spec]
        db = [10 * math.log10(x + 1e-30) for x in spec]
        fq = [low * math.exp(math.log(high / low) * (i + .5) / cols) for i in range(cols)]
        ref = sorted(d for d, q in zip(db, fq) if 500 <= q <= 4000)
        if ref:
            r0 = ref[len(ref) // 2]
            top = next((fq[i] for i in range(cols - 1, -1, -1) if db[i] > r0 - 70), 0.0)
            rep.top = top
            j = next((i for i in range(cols) if fq[i] >= top), cols - 1)
            above = [d for d, q in zip(db, fq) if top * 1.06 < q < top * 1.3]
            cliff = bool(above) and db[max(0, j - 2)] - max(above) > 25
            if lossless and cliff and top < min(19500.0, high * .9):
                f.append(("note", f"Lossless, but its sound stops sharply at {top / 1000:.1f} kHz, as from a lossy file (MP3, AAC)"))
            if rate >= 88200 and cliff and top < 24500:
                f.append(("note", f"{rate / 1000:g} kHz, but nothing above {top / 1000:.1f} kHz: probably made from 44.1 or 48 kHz"))
    return rep


def report_csv(reports: list[Report], profile: str, who: str = "") -> str:
    import csv
    import io
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow([f"{paths.APP_NAME} file report", datetime.datetime.now().strftime("%Y-%m-%d %H:%M"), PROFILES.get(profile, ("", {}))[0], who])
    w.writerow(["file", "verdict", "length (s)", "rate", "codec", "integrated (LUFS)", "range (LU)", "true peak (dBTP)", "sample peak (dBFS)",
                "clipped", "dropouts", "clicks", "DC (dBFS)", "silence at start (s)", "silence at end (s)", "opposite (%)", "mono loss (dB)", "bits used",
                "top (Hz)", "findings"])
    for r in reports:
        k = r.check
        if k is None:
            w.writerow([r.path, r.verdict] + [""] * 17 + [r.error])
            continue
        dc = max(abs(k.dc[0]), abs(k.dc[1]))
        w.writerow([r.path, r.verdict, f"{r.seconds:.2f}", r.rate, r.codec, f"{r.lufs:.1f}", f"{r.lra:.1f}", f"{r.tp:.2f}", f"{r.peak:.2f}",
                    k.clip_runs[0] + k.clip_runs[1], k.dropouts, k.clicks, f"{20 * math.log10(dc):.1f}" if dc > 0 else "", f"{k.lead:.1f}", f"{k.trail:.1f}",
                    f"{k.negative * 100:.0f}", f"{k.mono_loss:.1f}", k.bits, f"{r.top:.0f}" if r.top else "", "; ".join(t for _, t in r.findings)])
    return buf.getvalue()


def report_html(reports: list[Report], profile: str, who: str = "") -> str:
    import html
    rows = []
    for r in reports:
        colour = {"Passes": "#1f7a3a", "Notes": "#8a6100", "Fails": "#b3261e"}.get(r.verdict, "#555")
        k = r.check
        cells = [html.escape(os.path.basename(r.path)), f'<b style="color:{colour}">{r.verdict}</b>']
        if k is None:
            cells += ["", "", "", html.escape(r.error)]
        else:
            cells += [f"{r.lufs:.1f}", f"{r.tp:+.1f}", f"{r.lra:.1f}", "<br>".join(html.escape(t) for _, t in r.findings) or "—"]
        rows.append("<tr>" + "".join(f"<td>{c}</td>" for c in cells) + "</tr>")
    ok = sum(r.verdict == "Passes" for r in reports)
    return (f"<h2>{paths.APP_NAME}: file report</h2><p>{html.escape(PROFILES.get(profile, ('', {}))[0])}<br>"
            f"{datetime.datetime.now():%d %B %Y, %H:%M}" + (f"<br>Checked by {html.escape(who)}" if who else "") +
            f"<br>{len(reports)} files: {ok} pass</p>"
            "<table border='1' cellspacing='0' cellpadding='4' width='100%'><tr><th>File</th><th>Verdict</th><th>LUFS</th><th>dBTP</th><th>LRA</th><th>Findings</th></tr>"
            + "".join(rows) + "</table><p style='color:#666;font-size:small'>Loudness by ITU-R BS.1770-4 / EBU R 128; true peak four times oversampled.</p>")
